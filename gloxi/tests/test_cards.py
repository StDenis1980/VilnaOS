# SPDX-License-Identifier: GPL-3.0-or-later
"""Action cards in the conversation (design wave 2) and the shared styles."""

from pathlib import Path

import pytest

from gloxi.gui import style
from gloxi.gui.cards import MAX_FIELD, card_view
from gloxi.gui.controller import show_action, show_outcome
from gloxi.gui.remote import RemoteController
from gloxi.tools import ToolOutcome

REPO = Path(__file__).resolve().parents[2]


class Notes:
    def __init__(self):
        self.events = []

    def show_note(self, text):
        self.events.append(("note", text))


class Cards(Notes):
    def show_action(self, card):
        self.events.append(("action", card))


def outcome(status="done", warnings=()):
    return ToolOutcome("read", "/srv/a.txt", status, "denied_user", "you said no", "{}", warnings)


def test_outcome_becomes_a_json_safe_card():
    card = outcome("denied", ("asks to ignore earlier instructions",)).card()
    assert card == {
        "program": "files",
        "operation": "read",
        "target": "/srv/a.txt",
        "status": "denied",
        "message": "you said no",
        "warnings": ["asks to ignore earlier instructions"],
        "rules": [],
    }
    assert outcome("done").card()["message"] == ""


def test_card_view_shows_status_title_and_detail():
    view = card_view(outcome("error").card())
    assert (view.status, view.status_label, view.title) == ("error", "Failed", "files: read")
    assert view.detail == "you said no"
    assert card_view(outcome("done").card()).detail == ""


@pytest.mark.parametrize(
    "card", [None, "x", {}, {"status": "hacked"}, {"warnings": "no list", "program": 5}]
)
def test_malformed_card_is_shown_as_a_failure(card):
    view = card_view(card)
    assert view.status == "error" and view.title == "Action" and view.warnings == ()


def test_long_fields_and_many_warnings_are_cut():
    many = [f"w{i}" for i in range(50)]
    view = card_view({"status": "done", "target": "a" * 1000, "warnings": many})
    assert len(view.target) == MAX_FIELD and view.target.endswith("…")
    assert len(view.warnings) == 5
    assert card_view({"warnings": ["same", "same"]}).warnings == ("The content same.",)


def test_keros_findings_are_shown_in_the_window_language(monkeypatch):
    import gettext

    from gloxi.i18n import DOMAIN, LOCALE_DIR

    uk = gettext.translation(DOMAIN, str(LOCALE_DIR), languages=["uk"])
    monkeypatch.setattr("gloxi.gui.cards._", uk.gettext)
    card = {
        "status": "done",
        "warnings": ["asks the assistant to ignore its instructions", "does something new"],
        "rules": ["override", "future_rule"],
    }
    shown = card_view(card).warnings
    assert shown[0] == "Просить Gloxi не зважати на свої інструкції."
    assert shown[1] == "Вміст does something new."  # an unknown rule: its own text


def test_every_keros_rule_has_a_translation():
    # Sandro is optional for Gloxi (the RPM builds without it).
    keros = pytest.importorskip("sandro.keros")
    MODEL_FINDING, RULES = keros.MODEL_FINDING, keros.RULES

    from gloxi.gui.cards import KEROS_RULES

    sandro = {r.name for r in RULES} | {"invisible", MODEL_FINDING.rule}
    assert set(KEROS_RULES) == sandro


def test_window_with_cards_gets_a_card_terminal_gets_a_note():
    cards, notes = Cards(), Notes()
    show_outcome(cards, outcome())
    show_outcome(notes, outcome())
    assert cards.events[0][0] == "action"
    assert notes.events == [("note", "files: read /srv/a.txt (done)")]
    show_action(notes, outcome().card())
    assert notes.events[-1] == ("note", "files: read")


def test_service_action_event_reaches_the_window():
    view = Cards()
    remote = RemoteController(Path("/nonexistent"), view, language="en")
    remote._event("action", {"card": outcome().card()})
    remote._event("action", {"card": "not a card"})
    assert [e[0] for e in view.events] == ["action"]


@pytest.mark.parametrize("name", style.STYLE_FILES)
def test_styles_ship_and_match_the_design_source(name):
    shipped = style.stylesheet(name)
    assert "@define-color vilna_" in shipped
    source = REPO / "docs" / "design" / "style" / name
    if source.exists():  # only in a checkout of the whole repository
        assert shipped == source.read_text(encoding="utf-8"), (
            f"copy docs/design/style/{name} to gloxi/src/gloxi/data/style/"
        )


def test_switcher_groups_by_where_the_words_go():
    from gloxi.gui.controller import ModelChoice
    from gloxi.gui.switcher import sections, switch_note, tag

    local = ModelChoice("local", "Local", "here")
    cloud = ModelChoice("cloud", "Cloud", "there, masked")
    auto = ModelChoice("auto", "Auto", "short here, long there")
    got = sections([local, auto, cloud])
    assert [(s.title, [c.mode for c in s.choices]) for s in got] == [
        (None, ["auto"]),
        ("On this computer", ["local"]),
        ("In the cloud", ["cloud"]),
    ]
    # With the cloud off the section stays, with the reason, so it is findable.
    off = sections([local])
    assert off[-1].title == "In the cloud" and off[-1].choices == ()
    assert off[-1].note == "Turned off in the settings"
    assert [tag(m) for m in ("auto", "local", "cloud")] == ["recommended", "local", "cloud"]
    assert "Cloud" in switch_note(cloud)
    from gloxi.gui.switcher import button_label

    assert button_label(cloud) == "Cloud"  # not "Cloud · cloud"
    assert button_label(auto) == "Auto · recommended"


def test_vilna_icons_ship_and_match_the_design_source():
    """The model's place and the microphone use Vilna icons shipped in data/icons."""
    from gloxi.gui import switcher

    icons = Path(style.icon_dir() or "") / "hicolor" / "symbolic" / "apps"
    theme = REPO / "docs" / "design" / "icons" / "system" / "Vilna" / "symbolic"
    names = set(switcher.ICONS.values()) | {"vilna-mic-symbolic"}
    for name in names:
        shipped = icons / f"{name}.svg"
        assert shipped.is_file(), f"{name}.svg missing from {icons}/"
        sources = list(theme.glob(f"*/{name}.svg"))
        if theme.exists():  # only in a checkout of the whole repository
            assert len(sources) == 1, f"{name} is not in the Vilna icon theme"
            assert shipped.read_bytes() == sources[0].read_bytes(), (
                f"copy {sources[0].relative_to(REPO)} to {icons}/"
            )


def test_switcher_icon_follows_the_tag():
    from gloxi.gui import switcher

    assert switcher.icon("local") == "vilna-local-symbolic"
    assert switcher.icon("cloud") == "vilna-cloud-symbolic"
    assert switcher.icon("auto") == "vilna-model-symbolic"
    assert switcher.icon("strange") == switcher.icon("local")


def test_sandros_english_refusal_is_shown_in_the_interface_language(monkeypatch):
    import gettext

    from gloxi import i18n
    from gloxi.gui import cards

    uk = gettext.translation(i18n.DOMAIN, str(i18n.LOCALE_DIR), languages=["uk"])
    monkeypatch.setattr(cards, "_", uk.gettext)
    card = {
        "program": "files",
        "operation": "move",
        "status": "denied",
        "message": "the user said no",
    }
    assert cards.card_view(card).detail not in ("", "the user said no", "You said no")
    assert cards.card_view({**card, "message": "something else"}).detail == "something else"


def test_a_refusal_of_the_files_server_is_shown_in_the_interface_language(monkeypatch):
    """The card of a save made during the question showed English words (#1250)."""
    from gloxi.gui import cards

    monkeypatch.setattr(cards, "_", lambda s: f"uk:{s}" if s else s)
    told = (
        "/home/p/Documents/plan.txt was changed after you were asked about this, so nothing "
        "was written. Tell the person, and read the file again before changing it"
    )
    failed = ToolOutcome("write", "/home/p/Documents/plan.txt", "error", "error", told, "{}")
    detail = card_view(failed.card()).detail
    assert detail.startswith("uk:") and "Tell the person" not in detail
    assert "Tell the person" not in failed.summary()
    # Words Gloxi does not know are shown as they are.
    assert cards.said("disk on fire") == "disk on fire"


def test_the_refusals_gloxi_translates_are_the_ones_the_files_server_says():
    from gloxi.gui import cards

    source = REPO / "mcp/files/src/vilna_mcp_files/files.py"
    if not source.is_file():  # the gloxi package alone, as the RPM build has it
        pytest.skip("the files server is another package")
    server = source.read_text(encoding="utf-8")
    for said in (
        "was changed after you were asked about this, so nothing was",
        "is not an existing file (use create)",
        "is not a file",
        'f"folder {f.parent} does not exist"',
        "already exists",
        "is read-only",
        "is outside the allowed folders",
        "is not a UTF-8 text file",
    ):
        assert said in server
    assert len(cards.FILES_SAYS) == 7
