# SPDX-License-Identifier: GPL-3.0-or-later
"""The first-run talk about a VPN (docs/adr/0027-vpn-proton-mullvad.md, section 2)."""

from __future__ import annotations

import io
import json

import pytest

from gloxi.cli import run_intro
from gloxi.vpn_intro import (
    LAUNCHABLE,
    MULLVAD_APP,
    PROTON_APP,
    PROTON_SIGNUP,
    REMIND_AFTER,
    VPN_TOOL,
    VpnIntro,
)


class FakeSandro:
    """Answers like Sandro with the VPN tool (vilna-netguard) behind it."""

    def __init__(self, enabled=False, tunnels=(0,), deny=(), profiles=()):
        self.calls = []
        self.args = []
        # VPN profiles NetworkManager keeps: {name: connected?}
        self.profiles = dict(profiles)
        self.enabled = enabled
        self.tunnels = list(tunnels)
        self.deny = set(deny)

    def __call__(self, operation, arguments, reason, resources):
        self.calls.append(operation)
        self.args.append(arguments)
        assert reason  # always a reason for the Sandro window
        if operation in self.deny:
            return {"decision": "denied", "code": "denied_user", "message": "the user said no"}
        result = {"ok": True}
        if operation == "status":
            tunnels = self.tunnels.pop(0) if len(self.tunnels) > 1 else self.tunnels[0]
            result = {"enabled": self.enabled, "tunnels": tunnels}
        elif operation == "killswitch_on":
            self.enabled = True
        elif operation == "list_tunnels":
            result = {
                "tunnels": [
                    {"name": n, "active": a, "kind": "networkmanager"}
                    for n, a in self.profiles.items()
                ],
                "killswitch": self.enabled,
            }
        elif operation in ("connect", "disconnect"):
            self.profiles[arguments["tunnel"]] = operation == "connect"
            result = {"tunnel": arguments["tunnel"], "killswitch": self.enabled}
        return {"decision": "allowed", "code": "allowed", "result": result}


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture
def make(tmp_path):
    def make(**kw):
        sandro = FakeSandro(**kw)
        clock = Clock()
        return VpnIntro(sandro, path=tmp_path / "vpn.json", clock=clock), sandro, clock

    return make


def talk(intro, *answers):
    turns = [intro.start()]
    for a in answers:
        turns.append(intro.answer(a))
    return turns


def test_proton_sign_in_then_kill_switch(make):
    intro, sandro, _ = make(tunnels=(0, 1))
    first, opened, connected, end = talk(intro, "1", "1", "1")
    assert "already protected" in first.text and "even more protection" in first.text
    assert len(first.choices) == 4 and "Proton" in first.choices[0]
    assert opened.launch == PROTON_APP and opened.open_uri is None
    assert "not here" in opened.text  # the password goes only to Proton's app
    assert "kill switch" in connected.text
    assert end.done and "kill switch is on" in end.text
    assert "Connect at startup" in end.text
    assert sandro.calls == ["status", "status", "killswitch_on"]
    assert not intro.active and not intro.due()


def test_free_proton_account_opens_the_sign_up_page(make):
    intro, _, _ = make()
    turn = talk(intro, "2")[-1]
    assert turn.open_uri == PROTON_SIGNUP and turn.launch == PROTON_APP
    assert "Proton Drive" not in turn.text  # ADR 0027: Drive is never offered


def test_mullvad(make):
    intro, sandro, _ = make(tunnels=(0, 1))
    _, opened, _, end = talk(intro, "3", "1", "2")
    assert opened.launch == MULLVAD_APP and opened.open_uri is None
    assert "account number" in opened.text
    assert "stays off" in end.text and "Auto-connect" in end.text
    assert "killswitch_on" not in sandro.calls
    assert sandro.calls[:2] == ["status", "start_provider"]


def test_mullvad_service_refused(make):
    intro, _, _ = make(deny={"start_provider"})
    end = talk(intro, "3")[-1]
    assert end.done and end.launch is None and "the user said no" in end.text


def test_not_connected_yet_asks_again(make):
    intro, _, _ = make(tunnels=(0, 0, 1))
    turns = talk(intro, "1", "1", "1")
    assert "do not see a VPN connection" in turns[2].text
    assert turns[2].choices and intro.active
    assert "kill switch" in turns[3].text


def test_already_connected_goes_straight_to_the_kill_switch(make):
    intro, _, _ = make(tunnels=(2,))
    first, end = talk(intro, "1")
    assert "Shall I turn on the kill switch" in first.text
    # Gloxi does not know the provider, so no app-specific advice.
    assert end.done and "Connect at startup" not in end.text and "Auto-connect" not in end.text


def test_kill_switch_already_on_asks_nothing(make):
    intro, sandro, _ = make(enabled=True, tunnels=(1,))
    assert intro.start() is None
    assert not intro.due()
    assert sandro.calls == ["status"]


def test_later_asks_once_more_after_a_week(make, tmp_path):
    intro, _, clock = make()
    assert talk(intro, "4")[-1].done
    assert not intro.due()
    clock.now += REMIND_AFTER
    assert intro.due()
    assert talk(intro, "4")[-1].done
    clock.now += 10 * REMIND_AFTER
    assert not intro.due()  # the reminder was the last time
    assert json.loads((tmp_path / "vpn.json").read_text())["status"] == "declined"
    assert intro.start() is not None  # /vpn still works


def test_later_while_waiting_for_the_app(make):
    intro, _, clock = make()
    end = talk(intro, "1", "2")[-1]
    assert end.done and "/vpn" in end.text
    clock.now += REMIND_AFTER
    assert intro.due()


def test_a_denial_ends_the_talk_politely(make):
    intro, _, _ = make(tunnels=(0, 1), deny={"killswitch_on"})
    end = talk(intro, "1", "1", "1")[-1]
    assert end.done and "the user said no" in end.text and "/vpn" in end.text
    assert not intro.active


def test_sandro_not_running_does_not_count_as_asked(tmp_path):
    def broken(*a):
        raise OSError("no socket")

    intro = VpnIntro(broken, path=tmp_path / "vpn.json")
    turn = intro.start()
    assert turn.done and "Sandro" in turn.text
    assert intro.due()


def test_bad_answers_ask_again(make):
    intro, _, _ = make()
    intro.start()
    assert "1 to 4" in intro.answer("maybe").text
    assert intro.active


def test_only_the_providers_apps_can_be_launched():
    assert {PROTON_APP, MULLVAD_APP} == LAUNCHABLE
    assert PROTON_SIGNUP.startswith("https://")


def test_every_operation_is_in_the_sandro_manifest():
    pytest.importorskip("sandro")
    from sandro.manifest import ManifestRegistry

    manifest = ManifestRegistry.builtin().get(VPN_TOOL)
    assert manifest is not None
    for operation in ("status", "killswitch_on", "start_provider"):
        assert manifest.operation(operation) is not None


def test_terminal(make):
    intro, _, _ = make()
    answers = iter(["2", "2"])
    opened = []
    out = io.StringIO()
    run_intro(intro, lambda prompt: next(answers), out, opened.append)
    text = out.getvalue()
    assert "Gloxi: Your connection is already protected" in text
    assert opened == [PROTON_SIGNUP]
    assert PROTON_APP in text


@pytest.mark.parametrize(
    ("choice", "launch", "uri", "first_call"),
    [
        ("proton", PROTON_APP, None, None),
        ("proton_signup", PROTON_APP, PROTON_SIGNUP, None),
        ("mullvad", MULLVAD_APP, None, "start_provider"),
    ],
)
def test_the_choice_of_the_installer_wizard_goes_straight_to_the_provider(
    make, choice, launch, uri, first_call
):
    """ADR 0027 section 2: the wizard asked already, so the first start does not ask again."""
    intro, sandro, _ = make(tunnels=(0, 1))
    intro.path.write_text(json.dumps({"status": "chosen", "choice": choice}))
    assert intro.chosen() == choice and intro.due()
    first = intro.start()
    assert first.text.startswith("You chose this while installing Vilna.")
    assert first.launch == launch and first.open_uri == uri
    assert first.choices and "already protected" not in first.text
    assert sandro.calls == ["status"] + ([first_call] if first_call else [])
    assert intro.chosen() == choice  # not carried out until the talk ends
    connected = intro.answer("1")
    assert "kill switch" in connected.text
    end = intro.answer("1")
    assert end.done and sandro.enabled
    assert intro.chosen() is None and not intro.due()


def test_skip_in_the_installer_wizard_means_no_question(make):
    intro, _, clock = make()
    intro.path.write_text(json.dumps({"status": "declined", "time": clock.now}))
    assert intro.chosen() is None and not intro.due()
    clock.now += 10 * REMIND_AFTER
    assert not intro.due()  # /vpn still works


def test_an_unknown_choice_is_asked_about_as_usual(make):
    intro, _, _ = make()
    intro.path.write_text(json.dumps({"status": "chosen", "choice": "nordvpn"}))
    assert intro.chosen() is None
    assert "already protected" in intro.start().text


def test_a_refused_provider_service_from_the_wizard_choice_stops_kindly(make):
    intro, _, _ = make(deny=("start_provider",))
    intro.path.write_text(json.dumps({"status": "chosen", "choice": "mullvad"}))
    turn = intro.start()
    assert turn.done and "/vpn" in turn.text
    assert intro.chosen() is None  # saved as "later": one reminder in a week


def test_gloxid_adopts_a_handed_choice_only_into_an_empty_state(make, tmp_path):
    from gloxi.vpn_intro import installer_choice, mark_handed

    intro, _, _ = make()
    assert not intro.adopt("nordvpn") and not intro.path.exists()
    assert intro.adopt("proton_signup") and intro.chosen() == "proton_signup"
    assert not intro.adopt("mullvad") and intro.chosen() == "proton_signup"

    home = tmp_path / "home.json"
    assert installer_choice(home) is None  # no file
    home.write_text('{"status": "chosen", "choice": "mullvad"}')
    assert installer_choice(home) == "mullvad"
    mark_handed("mullvad", home)
    assert installer_choice(home) is None
    home.write_text('{"status": "chosen", "choice": "x"}')
    assert installer_choice(home) is None
    home.write_text("[]")
    assert installer_choice(home) is None


# -- /vpn once a VPN is set up: connect and disconnect -----------------------------


def test_vpn_command_lists_and_connects_a_profile(make):
    intro, sandro, _ = make(profiles={"Work VPN": False, "home": True})
    menu = intro.manage()
    assert "Work VPN: not connected" in menu.text and "home: connected" in menu.text
    assert "kill switch is off" in menu.text
    assert any("Connect Work VPN" in c for c in menu.choices)
    assert any("Disconnect home" in c for c in menu.choices)
    turn = intro.answer("1")
    assert sandro.calls.count("connect") == 1
    assert sandro.args[sandro.calls.index("connect")] == {"tunnel": "Work VPN"}
    # connected and no kill switch yet: the usual offer follows
    assert "Work VPN is connected" in turn.text and "kill switch" in turn.text
    assert intro.step == "killswitch"


def test_vpn_command_disconnects_and_warns_when_the_kill_switch_blocks(make):
    intro, sandro, _ = make(enabled=True, profiles={"home": True})
    menu = intro.manage()
    assert "kill switch is on" in menu.text
    turn = intro.answer("1")
    assert turn.done and "home is disconnected" in turn.text
    assert "blocked" in turn.text
    assert sandro.profiles["home"] is False


def test_a_refused_connection_says_why_and_changes_nothing(make):
    intro, sandro, _ = make(profiles={"home": False}, deny={"connect"})
    intro.manage()
    turn = intro.answer("1")
    assert turn.done and "the user said no" in turn.text
    assert sandro.profiles["home"] is False
    # asking again later is not blocked by a "later" mark
    assert intro.due() is True


def test_vpn_command_without_a_profile_is_the_set_up_talk(make):
    intro, _, _ = make()
    turn = intro.manage()
    assert len(turn.choices) == 4 and "Proton" in turn.choices[0]
    assert intro.step == "choose"


def test_vpn_command_can_start_the_set_up_from_the_menu(make):
    intro, _, _ = make(profiles={"home": False})
    menu = intro.manage()
    setup = intro.answer(str(len(menu.choices) - 1))
    assert len(setup.choices) == 4 and intro.step == "choose"


def test_vpn_command_only_takes_numbers_from_the_menu(make):
    intro, sandro, _ = make(profiles={"home": False})
    intro.manage()
    for bad in ("0", "9", "connect", ""):
        assert "Choose a number" in intro.answer(bad).text
    assert "connect" not in sandro.calls


def test_a_new_tunnel_is_not_asked_for_while_the_kill_switch_blocks_it(make):
    intro, sandro, _ = make(enabled=True, profiles={"home": False})
    intro.manage()
    turn = intro.answer("1")
    assert turn.done and "kill switch" in turn.text and "home" in turn.text
    assert "connect" not in sandro.calls  # Sandro asked the person nothing
