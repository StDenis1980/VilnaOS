# SPDX-License-Identifier: GPL-3.0-or-later
"""The Sandro window's look by level (design wave 2) and the shared styles."""

from pathlib import Path

import pytest

from sandro import style
from sandro.dialog import (
    SETTLE_SECONDS,
    Settle,
    SettledInput,
    default_choice,
    needs_acknowledgement,
    risk_label,
    risk_level,
    shown_choices,
    spoken_question,
)

REPO = Path(__file__).resolve().parents[2]


def question(level="R2", choices=("once", "session", "always"), taint=()):
    return {"level": level, "choices": list(choices), "taint_sources": list(taint)}


def test_level_is_shown_and_unknown_is_strictest():
    assert risk_level(question("r3")) == "R3"
    assert risk_level(question("R9")) == "R4"
    assert risk_level({}) == "R4"


def test_an_r4_change_that_can_be_undone_does_not_say_it_cannot():
    # A return of the system to a saved state: the chip said "cannot be
    # undone" above "Can be undone." (laptop, 2026-11-26).
    assert "cannot" not in risk_label({**question("R4"), "undoable": True})
    assert "cannot" in risk_label(question("R4"))
    assert risk_label({**question("R2"), "undoable": True}) != risk_label(question("R4"))


def test_choices_come_from_sandro_unchanged_for_plain_questions():
    assert shown_choices(question("R2")) == ["once", "session", "always"]
    assert shown_choices(question("R3", ("once", "session"))) == ["once", "session"]
    assert shown_choices(question("R2", ("once", "forever"))) == ["once"]


def test_suspicious_content_and_r4_leave_only_allow_once():
    assert shown_choices(question("R2", taint=("web:example.net",))) == ["once"]
    assert shown_choices(question("R4", ("once", "always"))) == ["once"]


def test_always_allow_only_up_to_r2():
    assert "always" in shown_choices(question("R1"))
    assert "always" in shown_choices(question("R2"))
    assert shown_choices(question("R3")) == ["once", "session"]


def test_every_level_has_a_shape_as_well_as_a_colour():
    from sandro.dialog import RISK_ICONS, RISK_LABELS

    assert set(RISK_ICONS) == set(RISK_LABELS)
    assert len(set(RISK_ICONS.values())) == len(RISK_ICONS)
    assert all(name.endswith("-symbolic") for name in RISK_ICONS.values())


def test_only_r4_waits_for_the_tick():
    assert needs_acknowledgement(question("R4"))
    assert not needs_acknowledgement(question("R3"))


@pytest.mark.parametrize("name", style.STYLE_FILES)
def test_styles_ship_and_match_the_design_source(name):
    shipped = style.stylesheet(name)
    assert "@define-color vilna_" in shipped
    source = REPO / "docs" / "design" / "style" / name
    if source.exists():  # only in a checkout of the whole repository
        assert shipped == source.read_text(encoding="utf-8"), (
            f"copy docs/design/style/{name} to sandro/src/sandro/data/style/"
        )


def test_missing_style_is_empty_not_an_error():
    assert style.stylesheet("nope.css") == ""


def test_enter_presses_the_safest_button_for_the_level():
    plain = {"choices": ["once", "session", "always"]}
    assert default_choice({**plain, "level": "R1"}) == "once"
    assert default_choice({**plain, "level": "R2"}) == "once"
    assert default_choice({**plain, "level": "R3"}) == "deny"
    assert default_choice({**plain, "level": "R4"}) == "deny"
    assert default_choice({**plain, "level": "??"}) == "deny"  # shown as R4
    tainted = {**plain, "level": "R2", "taint_sources": ["web"]}
    assert default_choice(tainted) == "deny"
    assert default_choice({"level": "R2", "choices": ["session"]}) == "deny"


def test_risk_icons_ship_and_match_the_design_source():
    """Each level's shield is in data/icons, the same file as in the Vilna icon theme."""
    from sandro.dialog import RISK_ICONS

    icons = Path(style.icon_dir() or "") / "hicolor" / "symbolic" / "apps"
    theme = REPO / "docs" / "design" / "icons" / "system" / "Vilna" / "symbolic" / "status"
    for name in RISK_ICONS.values():
        shipped = icons / f"{name}.svg"
        assert shipped.is_file(), f"{name}.svg missing from {icons}/"
        source = theme / f"{name}.svg"
        if source.exists():  # only in a checkout of the whole repository
            assert shipped.read_bytes() == source.read_bytes(), (
                f"copy {source.relative_to(REPO)} to {icons}/"
            )


def test_the_sandro_sign_ships_and_matches_the_design_source():
    """The requester line of the dialog has Dmytro Sizmin's symbolic sign."""
    icons = Path(style.icon_dir() or "") / "hicolor" / "symbolic" / "apps"
    shipped = icons / "sandro-symbolic.svg"
    assert shipped.is_file(), f"sandro-symbolic.svg missing from {icons}/"
    source = REPO / "docs" / "design" / "sandro" / "svg" / "sandro-symbolic.svg"
    if source.exists():  # only in a checkout of the whole repository
        assert shipped.read_bytes() == source.read_bytes(), (
            f"copy {source.relative_to(REPO)} to {icons}/"
        )


def test_the_undo_reason_is_shown_in_the_interface_language_and_the_models_words_are_not_touched():
    from sandro import dialog, i18n

    i18n.use(["uk"])
    try:
        assert dialog.shown_reason("Undo action a1b2") != "Undo action a1b2"
        assert "a1b2" in dialog.shown_reason("Undo action a1b2")
    finally:
        i18n.use([])
    assert dialog.shown_reason("Undo action a1b2 and then delete everything") == (
        "Undo action a1b2 and then delete everything"
    )


def _colours(*names):
    """The @define-color values of the shared styles; later files win."""
    import re

    found = {}
    for name in names:
        for key, value in re.findall(
            r"@define-color (vilna_\w+) (#[0-9A-Fa-f]{6});", style.stylesheet(name)
        ):
            found[key] = value
    return found


def _rgb(hex_colour):
    return tuple(int(hex_colour[i : i + 2], 16) / 255 for i in (1, 3, 5))


def _luminance(rgb):
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def _ratio(a, b):
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


@pytest.mark.parametrize(
    "files, surface",
    [
        (("vilna.css",), (1.0, 1.0, 1.0)),
        (("vilna.css", "vilna-dark.css"), (0x24 / 255,) * 3),
    ],
    ids=["light", "dark"],
)
def test_every_chip_text_reads_on_its_ground_in_both_themes(files, surface):
    import re

    css = style.stylesheet("vilna.css")
    colours = _colours(*files)
    for level in "01234":
        rule = re.search(rf"\.vilna-risk\.r{level} \{{([^}}]*)\}}", css).group(1)
        ground = re.search(r"background: alpha\(@(\w+), ([\d.]+)\)", rule)
        if ground:
            base, alpha = _rgb(colours[ground.group(1)]), float(ground.group(2))
            seen = tuple(alpha * b + (1 - alpha) * s for b, s in zip(base, surface, strict=True))
        else:  # solid ground
            seen = _rgb(colours[re.search(r"background: @(\w+)", rule).group(1)])
        found = re.search(r"color: (?:@(\w+)|(#[0-9a-fA-F]{6}))", rule)
        text = colours[found.group(1)] if found.group(1) else found.group(2)
        assert _ratio(_rgb(text), seen) >= 4.5, f"R{level} in {files}"


def test_risk_shape_files_match_the_icon_theme():
    from sandro.dialog import RISK_ICONS

    theme = REPO / "docs" / "design" / "icons" / "system" / "Vilna" / "symbolic" / "status"
    shipped = Path(style.icon_dir()) / "hicolor" / "symbolic" / "apps"
    for name in RISK_ICONS.values():
        assert (shipped / f"{name}.svg").is_file()
        if theme.exists():  # only in a checkout of the whole repository
            assert (shipped / f"{name}.svg").read_text() == (theme / f"{name}.svg").read_text()


def test_the_levels_differ_by_how_many_rhombi_are_solid():
    # Without colour the chip must still say the level: the number of solid
    # shapes in the icon grows with it (R0 none ... R4 all four).
    shipped = Path(style.icon_dir()) / "hicolor" / "symbolic" / "apps"
    solid = []
    for level in "01234":
        path = (shipped / f"vilna-risk-{level}-symbolic.svg").read_text()
        d = path.split('d="')[1].split('"')[0]
        # An outline rhombus is drawn with a second, inner subpath.
        solid.append(4 - (d.count("M") - 4))
    assert solid == sorted(solid) and len(set(solid)) == 5, solid


def test_an_r3_change_that_can_be_undone_is_not_called_hard_to_undo():
    assert risk_label({**question("R3"), "undoable": True}) != risk_label(question("R3"))


def test_a_press_counts_only_after_the_window_settled():
    now = [0.0]
    settle = Settle(lambda: now[0])
    gate = SettledInput(settle)
    button = object()
    gate.pointer_pressed(button)  # the click that was already on its way
    assert gate.was_early(button) and not gate.allows(button)
    now[0] += SETTLE_SECONDS
    gate.pointer_pressed(button)
    assert not gate.was_early(button) and gate.allows(button)


def test_typing_does_not_answer():
    now = [0.0]
    settle = Settle(lambda: now[0])
    assert settle.swallows("Return") and settle.swallows("space")
    for _ in range(5):  # words keep coming, long after the window appeared
        now[0] += SETTLE_SECONDS / 2
        assert not settle.swallows("a")
        assert settle.swallows("space")
    now[0] += SETTLE_SECONDS
    assert not settle.swallows("Tab") and not settle.swallows("Shift_L")
    assert not settle.swallows("Return")


def test_enter_on_a_focus_the_window_set_asks_for_tab():
    now = [SETTLE_SECONDS]
    gate = SettledInput(Settle(lambda: now[0]))
    button = object()
    gate.focus_entered(button)  # the window's own grab_focus
    gate.key_pressed(button, "Return")
    assert not gate.allows(button) and gate.needs_tab(button)
    gate.window_key("Tab")
    gate.focus_entered(button)
    gate.key_pressed(button, "Return")
    assert gate.allows(button) and not gate.needs_tab(button)


def test_the_screen_reader_gets_the_question_first():
    said = spoken_question("Change a file", ["Gloxi's reason: fix a date.", "Can be undone."])
    assert said == "Change a file. Gloxi's reason: fix a date. Can be undone."
