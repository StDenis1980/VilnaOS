# SPDX-License-Identifier: GPL-3.0-or-later
"""First-run talk about VPN (docs/adr/0027-vpn-proton-mullvad.md, section 2).

"Do you want even more protection with a VPN?" (DNS is already
encrypted, ADR 0027 section 5.) Proton VPN is offered first (it has a
free plan), Mullvad for the most anonymity. Gloxi never sees the person's
account: it only opens the provider's own app, or Proton's sign-up page,
and the person signs in there. When a tunnel is up, Gloxi offers the kill
switch of Vilna (Sandro tool ``org.vilna.mcp.vpn``, R2).

Like the backup talk it is a fixed script, not the model: the choices must
be the same for everyone. If the person says "later", Gloxi asks once more
after a week, then never again; they can always ask with ``/vpn``.

The classic installer wizard asks the same question (ADR 0027 section 2) and
leaves the answer in this talk's state: ``{"status": "chosen", "choice": …}``
for a provider, so the first start goes straight to it instead of asking
again, and ``declined`` for «Skip».

After the one-time set-up ``/vpn`` is the control: :meth:`VpnIntro.manage`
lists the VPNs this computer can bring up (NetworkManager profiles, Mullvad) and
connects or disconnects one through the Sandro tool, each step confirmed by
Sandro (connect R2, disconnect R3). Gloxi still never sees a password or key:
the profile or the provider's app was set up by the person.

The wizard writes that file in the person's home. In Vilna the talk runs in
gloxid (ADR 0025), as gloxi-<uid> with its own state and no access to the
home (``ProtectHome=yes``), so the window hands the choice on: it reads
:func:`installer_choice` in the person's session, sends it with
``chat.offer_intro``, gloxid takes it over with :meth:`VpnIntro.adopt` and
the window marks the person's file ``handed`` (:func:`mark_handed`).
"""

from __future__ import annotations

import contextlib
import json
import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from gettext import gettext as _
from pathlib import Path
from typing import Any

from gloxi.backup_intro import IntroStopped, Request, Turn, _pick

VPN_TOOL = "org.vilna.mcp.vpn"
REMIND_AFTER = 7 * 86400
# More VPN profiles than anybody keeps; the menu stays short.
MAX_TUNNELS = 6

# The providers' own apps. The window launches only these (LAUNCHABLE, checked
# again by gui/window.py and gui/remote.py), trying each desktop file id in
# turn: Tumbleweed's package names Proton's file proton-vpn.desktop, upstream's
# RPM proton.vpn.app.gtk.desktop. Mullvad's RPM: mullvad-vpn.desktop.
PROTON_APP = "proton-vpn"
MULLVAD_APP = "mullvad-vpn"
DESKTOP_IDS = {
    PROTON_APP: ("proton-vpn", "proton.vpn.app.gtk"),
    MULLVAD_APP: ("mullvad-vpn",),
}
PROTON_SIGNUP = "https://protonvpn.com/free-vpn"
LAUNCHABLE = frozenset(DESKTOP_IDS)
# What the installer wizard may have chosen, in the order of the four choices.
CHOSEN = ("proton", "proton_signup", "mullvad")


def state_path() -> Path:
    value = os.environ.get("XDG_STATE_HOME")
    base = Path(value) if value and os.path.isabs(value) else Path.home() / ".local/state"
    return base / "gloxi" / "vpn-intro.json"


@dataclass
class VpnIntro:
    request: Request
    path: Path = field(default_factory=state_path)
    clock: Callable[[], float] = time.time
    step: str = "idle"
    _provider: str = ""
    _last: Turn | None = None
    _items: list[tuple[str, str]] = field(default_factory=list)
    _kinds: dict[str, str] = field(default_factory=dict)
    _killswitch: bool = False
    close: Callable[[], None] = lambda: None

    # -- when to ask ----------------------------------------------------------

    def _state(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _save(self, status: str) -> None:
        old = self._state()
        data = {"status": status, "time": self.clock()}
        if status == "later" and old.get("status") == "later":
            data["status"] = "declined"  # the reminder was the last time
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(data), encoding="utf-8")

    def chosen(self) -> str | None:
        """The provider the person chose in the installer wizard, not carried out yet."""
        st = self._state()
        choice = st.get("choice")
        return choice if st.get("status") == "chosen" and choice in CHOSEN else None

    def due(self) -> bool:
        """Ask now? The first time, and once more a week after "later"."""
        st = self._state()
        if not st or self.chosen():
            return True
        if st.get("status") == "later":
            return self.clock() - float(st.get("time", 0)) >= REMIND_AFTER
        return False

    def adopt(self, choice: Any) -> bool:
        """Take over the wizard's choice handed on by the person's window.

        Only into an empty state: a talk that has started or ended here wins
        over the wizard's file. True if the choice was taken.
        """
        if choice not in CHOSEN or self.path.exists():
            return False
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps({"status": "chosen", "choice": choice}), "utf-8")
        except OSError:
            return False
        return True

    @property
    def active(self) -> bool:
        return self.step not in ("idle", "end")

    # -- the talk ----------------------------------------------------------------

    def start(self) -> Turn | None:
        """Begin the talk. None if the kill switch is already on (nothing to ask)."""
        try:
            status = self._call(
                "status", {}, _("Gloxi checks whether a VPN protects this computer")
            )
        except IntroStopped as e:
            return self._stop(str(e), save=False)
        if status.get("enabled"):
            self._save("done")
            self.step = "end"
            return None
        if status.get("tunnels"):
            self._provider = "connected"
            return self._ask_killswitch()
        choice = self.chosen()
        if choice:
            # Asked already in the installer: go straight to the provider.
            try:
                turn = self._on_choose(str(CHOSEN.index(choice) + 1))
            except IntroStopped as e:
                return self._stop(str(e))
            self._last = replace(
                turn, text=_("You chose this while installing Vilna.") + " " + turn.text
            )
            return self._last
        self._last = self._choose_turn()
        return self._last

    def _choose_turn(self) -> Turn:
        self.step = "choose"
        return Turn(
            _(
                "Your connection is already protected: Vilna encrypts DNS, so the network "
                "you are on does not see which sites you look up. Do you want even more "
                "protection with a VPN? It also hides the rest of your traffic from that "
                "network (a cafe, a hotel) and your address from websites. The VPN provider "
                "sees where you go, so I only suggest proven ones."
            ),
            (
                _("Sign in to Proton VPN"),
                _("Create a free Proton account (5 countries, 1 device)"),
                _("I have a Mullvad account number or code"),
                _("Later"),
            ),
        )

    # -- /vpn: connect and disconnect ---------------------------------------------

    def manage(self) -> Turn | None:
        """``/vpn``: list the VPNs and offer to connect or disconnect one.

        With no VPN to manage yet this is the set-up talk (:meth:`start`).
        """
        try:
            tunnels = self._tunnels()
            status = self._call(
                "status", {}, _("Gloxi checks whether a VPN protects this computer")
            )
        except IntroStopped as e:
            return self._stop(str(e), save=False)
        if not tunnels:
            if status.get("enabled"):
                self.step = "end"
                return Turn(
                    _(
                        "The kill switch is on, but there is no VPN on this computer that I "
                        "can connect. Add one in the Proton VPN or Mullvad app, or as a "
                        "WireGuard connection in the network settings, and type /vpn again."
                    ),
                    done=True,
                )
            return self.start()
        self._items = []
        self._killswitch = bool(status.get("enabled"))
        self._kinds = {t["name"]: t["kind"] for t in tunnels}
        lines = []
        choices = []
        for t in tunnels:
            if t["active"]:
                lines.append(_("{name}: connected").format(name=t["name"]))
                self._items.append(("disconnect", t["name"]))
                choices.append(_("Disconnect {name}").format(name=t["name"]))
            else:
                lines.append(_("{name}: not connected").format(name=t["name"]))
                self._items.append(("connect", t["name"]))
                choices.append(_("Connect {name}").format(name=t["name"]))
        lines.append(
            _("The kill switch is on.") if status.get("enabled") else _("The kill switch is off.")
        )
        self._items.append(("setup", ""))
        choices.append(_("Set up another VPN"))
        self._items.append(("close", ""))
        choices.append(_("Nothing"))
        self.step = "manage"
        self._last = Turn("\n".join(lines), tuple(choices))
        return self._last

    def _tunnels(self) -> list[dict[str, Any]]:
        result = self._call("list_tunnels", {}, _("Gloxi checks which VPNs can be connected"))
        found = []
        for t in result.get("tunnels") or []:
            if isinstance(t, dict) and isinstance(t.get("name"), str) and t["name"]:
                found.append(
                    {
                        "name": t["name"],
                        "active": bool(t.get("active")),
                        "kind": str(t.get("kind", "")),
                    }
                )
        return found[:MAX_TUNNELS]

    def _on_manage(self, text: str) -> Turn:
        pick = _pick(text, len(self._items))
        if pick is None:
            return _again(len(self._items))
        action, name = self._items[pick - 1]
        if action == "close":
            self.step = "end"
            return Turn(_("All right."), done=True)
        if action == "setup":
            return self._choose_turn()
        if action == "connect" and self._killswitch and self._kinds.get(name) != "mullvad":
            # A new tunnel cannot reach its server through the kill switch: say so
            # before Sandro asks the person anything.
            self.step = "end"
            return Turn(
                _(
                    "The kill switch is on and blocks a new connection to {name}. Ask me to "
                    "turn the kill switch off first, then connect again, or connect from the "
                    "Mullvad app."
                ).format(name=name),
                done=True,
            )
        try:
            if action == "connect":
                self._call(
                    "connect",
                    {"tunnel": name},
                    _("Connect the VPN {name}").format(name=name),
                )
                after = {t["name"]: t["active"] for t in self._tunnels()}
                status = self._call("status", {}, _("Gloxi checks whether the VPN is connected"))
            else:
                result = self._call(
                    "disconnect",
                    {"tunnel": name},
                    _("Disconnect the VPN {name}").format(name=name),
                )
                self.step = "end"
                text = _("The VPN {name} is disconnected.").format(name=name)
                if result.get("killswitch"):
                    text += " " + _(
                        "The kill switch is on, so the internet stays blocked until a VPN is "
                        "connected again. To use the internet without a VPN, ask me to turn "
                        "the kill switch off."
                    )
                return Turn(text, done=True)
        except IntroStopped as e:
            self.step = "end"
            return Turn(_("I could not do that: {why}.").format(why=e), done=True)
        if not after.get(name):
            self.step = "end"
            return Turn(
                _(
                    "I asked for the connection, but {name} is not connected yet. Wait a few "
                    "seconds and type /vpn to check."
                ).format(name=name),
                done=True,
            )
        self._provider = "connected"
        if status.get("enabled"):
            self.step = "end"
            return Turn(_("The VPN {name} is connected.").format(name=name), done=True)
        turn = self._ask_killswitch()
        return replace(
            turn, text=_("The VPN {name} is connected.").format(name=name) + " " + turn.text
        )

    def answer(self, text: str) -> Turn:
        handler = getattr(self, f"_on_{self.step}", None)
        if handler is None:
            return Turn(_("We are not talking about a VPN now."), done=True)
        try:
            turn = handler(text.strip())
        except IntroStopped as e:
            turn = self._stop(str(e))
        if turn.choices or turn.done:
            self._last = turn
        return turn

    def _on_choose(self, text: str) -> Turn:
        pick = _pick(text, 4)
        if pick is None:
            return _again(4)
        if pick == 4:
            self._save("later")
            self.step = "end"
            return Turn(
                _("All right. I will ask once more in a week. You can also type /vpn any time."),
                done=True,
            )
        self.step = "wait"
        if pick == 3:
            self._provider = "mullvad"
            # Mullvad's app needs its service, off until now (ADR 0027).
            self._call(
                "start_provider",
                {"provider": "mullvad"},
                _("Start Mullvad VPN and keep its service on after a restart"),
            )
            return Turn(
                _(
                    "I am opening the Mullvad app. Enter your account number or activation "
                    "code there, not here: I do not see it and do not keep it. Then press "
                    "Connect and tell me when it is connected."
                ),
                (_("Connected"), _("Later")),
                launch=MULLVAD_APP,
            )
        self._provider = "proton"
        if pick == 2:
            return Turn(
                _(
                    "I am opening Proton's sign-up page. You can create the account with a "
                    "Proton address, without another email. Then sign in in the Proton VPN "
                    "app that I open next, press Connect and tell me when it is connected."
                ),
                (_("Connected"), _("Later")),
                open_uri=PROTON_SIGNUP,
                launch=PROTON_APP,
            )
        return Turn(
            _(
                "I am opening the Proton VPN app. Sign in there, not here: I do not see your "
                "password. Then press Connect and tell me when it is connected."
            ),
            (_("Connected"), _("Later")),
            launch=PROTON_APP,
        )

    def _on_wait(self, text: str) -> Turn:
        pick = _pick(text, 2)
        if pick is None:
            return _again(2)
        if pick == 2:
            self._save("later")
            self.step = "end"
            return Turn(
                _("All right. Type /vpn when you want to go on."),
                done=True,
            )
        status = self._call("status", {}, _("Gloxi checks whether the VPN is connected"))
        if not status.get("tunnels"):
            return Turn(
                _(
                    "I do not see a VPN connection yet. Press Connect in the app, wait a "
                    "few seconds and tell me again."
                ),
                (_("Connected"), _("Later")),
            )
        return self._ask_killswitch()

    def _ask_killswitch(self) -> Turn:
        self.step = "killswitch"
        return Turn(
            _(
                "The VPN is connected. Shall I turn on the kill switch? Then nothing leaves "
                "this computer outside the VPN: if the VPN drops, the internet stops until it "
                "is back. Turning it off later always asks you first."
            ),
            (_("Yes, recommended"), _("No")),
        )

    def _on_killswitch(self, text: str) -> Turn:
        pick = _pick(text, 2)
        if pick is None:
            return _again(2)
        lines: list[str] = []
        if pick == 1:
            self._call("killswitch_on", {}, _("Turn on the VPN kill switch"))
            lines.append(_("The kill switch is on."))
        else:
            lines.append(_("The kill switch stays off. You can turn it on any time: type /vpn."))
        if self._provider == "proton":
            lines.append(
                _(
                    "One more step in the Proton VPN app: in its settings turn on "
                    "“Connect at startup”, so the VPN comes up by itself."
                )
            )
        elif self._provider == "mullvad":
            lines.append(
                _(
                    "One more step in the Mullvad app: in its settings turn on "
                    "“Auto-connect”, so the VPN comes up by itself."
                )
            )
        self._save("done")
        self.step = "end"
        return Turn("\n".join(lines), done=True)

    # -- helpers -----------------------------------------------------------------

    def _call(self, operation: str, arguments: dict, reason: str) -> dict[str, Any]:
        try:
            answer = self.request(operation, arguments, reason, [])
        except Exception as e:  # Sandro is not running, the socket broke
            raise IntroStopped(_("Sandro, the permission service, is not available")) from e
        if not isinstance(answer, dict):
            raise IntroStopped(_("Sandro sent an answer Gloxi does not understand"))
        if answer.get("decision") != "allowed" or answer.get("code") != "allowed":
            raise IntroStopped(str(answer.get("message") or answer.get("code") or "denied"))
        result = answer.get("result")
        return result if isinstance(result, dict) else {}

    def _stop(self, why: str, *, save: bool = True) -> Turn:
        if save:
            self._save("later")
        self.step = "end"
        return Turn(
            _("I could not continue: {why}. We can go on later: type /vpn.").format(why=why),
            done=True,
        )


def _again(n: int) -> Turn:
    return Turn(_("Choose a number from 1 to {n}.").format(n=n))


def installer_choice(path: Path | None = None) -> str | None:
    """The provider the wizard left in this user's own state, not handed on yet."""
    path = state_path() if path is None else path
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("status") != "chosen":
        return None
    choice = data.get("choice")
    return choice if choice in CHOSEN else None


def mark_handed(choice: str, path: Path | None = None) -> None:
    """The window gave the wizard's choice to gloxid: do not send it again."""
    path = state_path() if path is None else path
    with contextlib.suppress(OSError):
        path.write_text(json.dumps({"status": "handed", "choice": choice}), encoding="utf-8")


def vpn_intro(enabled: bool) -> VpnIntro | None:
    """The talk wired to the real Sandro, or None if tools are off or Sandro is missing.

    The Flatpak has no VPN tool (the kill switch is part of Vilna), so no talk there.
    """
    from gloxi.sandro_local import in_flatpak

    if not enabled or in_flatpak():
        return None
    try:
        from sandro.client import SandroClient
        from sandro.config import ConfigError, socket_path
    except ImportError:
        return None
    try:
        sock = socket_path()
    except ConfigError:
        return None
    if not sock.exists():
        return None
    client: list[Any] = []

    def close() -> None:
        while client:
            client.pop().close()

    def request(operation: str, arguments: dict, reason: str, resources: list) -> dict:
        if not client:
            client.append(SandroClient.connect(sock))
        return client[0].request_action(
            tool=VPN_TOOL,
            operation=operation,
            reason=reason,
            resources=resources,
            arguments=arguments,
        )

    return VpnIntro(request, close=close)
