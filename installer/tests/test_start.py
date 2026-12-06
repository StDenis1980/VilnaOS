# SPDX-License-Identifier: GPL-3.0-or-later
import json
import re
import stat
from pathlib import Path

import pytest

from vilna_installer import start

SRC = Path(__file__).parent.parent / "src" / "vilna_installer"


def test_the_main_languages_of_adr_0009():
    assert start.CODES == (
        "uk",
        "en",
        "es",
        "pl",
        "de",
        "fr",
        "it",
        "ro",
        "cs",
        "lt",
        "ca",
        "ca@valencia",
        "gl",
        "eu",
        "pt",
    )
    assert len({lang.name for lang in start.LANGUAGES}) == 15


@pytest.mark.parametrize("code", [c for c in start.CODES if c != "en"])
def test_every_text_is_translated(code):
    catalog = start.catalog(code)
    missing = [t for t in start.TEXTS if t not in catalog]
    assert missing == []
    assert start.Texts(code)(start.RELEASE_CHIP).count("Blavet") == 1


@pytest.mark.parametrize("code", [c for c in start.CODES if c not in ("en", "uk")])
def test_every_language_has_every_ukrainian_text_with_its_placeholders(code):
    """ADR 0009: all main languages from the alpha; uk.po is the list of texts."""
    catalog = start.catalog(code)
    for msgid in start.catalog("uk"):
        assert msgid in catalog, msgid
        assert sorted(re.findall(r"\{\w*\}", msgid)) == sorted(
            re.findall(r"\{\w*\}", catalog[msgid])
        ), msgid


def test_english_is_the_msgid_and_unknown_texts_stay_english():
    assert start.Texts("en")(start.WELCOME) == "Welcome to Vilna"
    assert start.Texts("uk")("Something new") == "Something new"


def test_the_texts_used_by_the_window_are_the_known_ones():
    used = set(re.findall(r"_\(start\.([A-Z_]+)\)", (SRC / "welcome.py").read_text()))
    assert used <= {
        "WELCOME",
        "RELEASE_CHIP",
        "LEAD",
        "SCREEN_READER",
        "WITHOUT",
        "WITH_GLOXI",
        "TITLE",
        "OTHER",
        "SEARCH",
        "QUIT_TITLE",
        "QUIT_BODY",
        "QUIT_STAY",
        "QUIT_QUIT",
    }
    assert len(used) == len(start.TEXTS)


@pytest.mark.parametrize(
    ("env", "code"),
    [
        ({"LANG": "uk_UA.UTF-8"}, "uk"),
        ({"LANGUAGE": "ro:en", "LANG": "pl_PL.UTF-8"}, "ro"),
        ({"LANG": "ja_JP.UTF-8"}, "en"),
        ({"LANG": "C.UTF-8"}, "en"),
        ({}, "en"),
    ],
)
def test_default_language(env, code):
    assert start.default_language(env) == code


@pytest.mark.parametrize(
    ("language", "expected"),
    [("uk", "uk"), ("pt_BR.UTF-8", "pt_BR"), ("sr_RS@latin", "sr_RS"), ("", None)],
)
def test_gtk_speaks_the_language_chosen_in_the_installer(language, expected):
    """«Show Password» stayed English in an English live session (VM, Build12.26)."""
    env = {"LANG": "en_US.UTF-8"}
    start.gtk_language(language, env)
    assert env.get("LANGUAGE") == expected
    assert env["LANG"] == "en_US.UTF-8"  # the locale itself (numbers, dates) is the session's


def test_plan_starts_unconfirmed_and_rejects_unknown_languages(tmp_path):
    plan = start.start_plan("lt", True, False)
    assert plan == {
        "version": 1,
        "ui": {
            "language": "lt",
            "locale": "lt_LT.UTF-8",
            "translated": True,
            "screen_reader": True,
        },
        "assistant": False,
        "confirmed_by_user": False,
    }
    with pytest.raises(ValueError, match="one of uk"):
        start.start_plan("xx", False, True)
    path = tmp_path / "run" / "plan.json"
    start.write_plan(plan, path)
    assert json.loads(path.read_text()) == plan
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert list(path.parent.iterdir()) == [path]


def test_the_blavet_marks_ship_with_the_package():
    """Copies of Dmytro Sizmin's Blavet sign (docs/design/blavet, CC-BY-SA-4.0)."""
    design = SRC.parents[2] / "docs" / "design" / "blavet" / "svg"
    for variant in ("light", "dark"):
        svg = (SRC / "data" / f"blavet-mark-{variant}.svg").read_text()
        assert "<svg" in svg and "c2pa" not in svg.lower()
        source = design / f"blavet-mark-{variant}-bg.svg"
        if source.is_file():  # in a checkout, not in the package tarball
            assert svg == source.read_text(), f"copy {source.name} again"


SUPPORTED_SAMPLE = """\
de_AT.UTF-8 UTF-8
de_AT ISO-8859-1
pt_BR.UTF-8 UTF-8
pt_BR ISO-8859-1
sr_RS@latin UTF-8
uk_UA.UTF-8 UTF-8
crh_UA UTF-8
ja_JP.EUC-JP EUC-JP
not a line
"""


def test_supported_utf8_locales_are_normalized():
    assert start.parse_supported(SUPPORTED_SAMPLE) == [
        "de_AT.UTF-8",
        "pt_BR.UTF-8",
        "sr_RS.UTF-8@latin",
        "uk_UA.UTF-8",
        "crh_UA.UTF-8",
    ]
    assert start.normalize_locale("pt_PT.utf8") == "pt_PT.UTF-8"
    assert start.normalize_locale("C.utf8") is None
    assert start.normalize_locale("ja_JP.eucjp") is None


def test_system_locales_falls_back_to_locale_a(tmp_path):
    supported = tmp_path / "SUPPORTED"
    supported.write_text(SUPPORTED_SAMPLE)
    assert "pt_BR.UTF-8" in start.system_locales(supported)
    # Without the file, `locale -a`: at least it does not fail.
    assert isinstance(start.system_locales(tmp_path / "missing"), list)


def test_other_languages_leave_out_the_ten_and_sort_by_own_name():
    names = {"pt_BR.UTF-8": "Português (Brasil)", "de_AT.UTF-8": "Deutsch (Österreich)"}
    rows = start.other_languages(
        ["uk_UA.UTF-8", "pt_BR.UTF-8", "de_AT.UTF-8", "crh_UA.UTF-8", "bad"], names.get
    )
    assert rows == [
        ("crh_UA.UTF-8", "crh_UA.UTF-8"),  # no name known: the locale itself
        ("de_AT.UTF-8", "Deutsch (Österreich)"),
        ("pt_BR.UTF-8", "Português (Brasil)"),
    ]


def test_plan_for_another_language_says_it_is_not_translated():
    plan = start.start_plan("nl", False, True, locale="nl_NL.UTF-8")
    assert plan["ui"] == {
        "language": "nl",
        "locale": "nl_NL.UTF-8",
        "translated": False,
        "screen_reader": False,
    }
    # A region of one of the main languages keeps its translation.
    assert start.start_plan("de", False, True, locale="de_AT.UTF-8")["ui"]["translated"]
    with pytest.raises(ValueError, match="not in language"):
        start.start_plan("nl", False, True, locale="de_AT.UTF-8")
    with pytest.raises(ValueError, match="not a UTF-8 locale"):
        start.start_plan("nl", False, True, locale="nl_NL.ISO-8859-1")


def test_the_menu_entry_is_named_in_the_main_languages():
    desktop = (
        SRC.parent.parent / "data" / "io.github.stdenis1980.VilnaInstaller.desktop"
    ).read_text(encoding="utf-8")
    entry = dict(
        line.split("=", 1)
        for line in desktop.splitlines()
        if "=" in line and not line.startswith("#")
    )
    assert entry["Exec"] == "vilna-installer"
    assert entry["Icon"] == "vilna-installer"
    for key in ("Name", "Comment"):
        assert entry[key]
        for code in start.CODES:
            if code != "en":
                assert entry.get(f"{key}[{code}]"), f"{key}[{code}]"


def test_euro_is_the_same_utf8_locale():
    assert start.normalize_locale("pt_PT.UTF-8@euro") == "pt_PT.UTF-8"
    assert start.parse_supported("pt_PT.UTF-8@euro UTF-8\npt_PT.UTF-8 UTF-8\n") == [
        "pt_PT.UTF-8",
        "pt_PT.UTF-8",
    ]


def test_the_wallpaper_loses_the_corner_with_the_vilna_mark():
    # The mark in the 3840x2160 wallpapers: x 130-250, y 1940-2070.
    x, y, width, height = start.wallpaper_crop(3840, 2160)
    assert (x, y) == (461, 0)
    assert x > 250 and y + height < 1940
    assert abs(width / height - 16 / 9) < 0.01
    assert start.wallpaper_crop(1, 1) == (0, 0, 1, 1)


def test_a_row_chosen_right_after_the_dialog_opens_does_not_count():
    assert not start.pick_allowed(1_000_000, 1_000_000 + 200_000)
    assert start.pick_allowed(1_000_000, 1_000_000 + start.PICK_GUARD_MS * 1000)


def test_the_model_is_woken_without_waiting_or_asking():
    calls = []
    assert start.wake_model(lambda cmd, **kw: calls.append((cmd, kw)))
    [(cmd, kw)] = calls
    assert cmd[:2] == ["systemctl", "start"]
    assert "--no-block" in cmd and "--no-ask-password" in cmd
    assert cmd[-1] == "vilna-llm.service"
    assert kw["check"] is False


def test_no_systemctl_is_no_crash():
    def missing(cmd, **kw):
        raise FileNotFoundError(cmd[0])

    assert not start.wake_model(missing)


def test_a_log_line_says_the_seconds_since_boot():
    lines = []
    start.log("chat window presented", out=lines.append)
    assert len(lines) == 1
    prefix, event = lines[0].split(" after boot: ")
    assert event == "chat window presented"
    assert prefix.startswith("vilna-installer: ") and prefix.endswith(" s")
    assert float(prefix.removeprefix("vilna-installer: ").removesuffix(" s")) >= 0


def test_the_live_clock_follows_the_plans_time_zone(tmp_path, monkeypatch):
    monkeypatch.setattr(start, "_live_zone", {})
    (tmp_path / "Europe").mkdir()
    (tmp_path / "Europe" / "Kyiv").write_text("TZif")
    calls = []
    plan = {"locale": {"timezone": "Europe/Kyiv"}}
    run = lambda cmd, **kw: calls.append((cmd, kw))  # noqa: E731
    assert start.follow_time_zone(plan, run, zoneinfo=tmp_path)
    [(cmd, kw)] = calls
    assert cmd == ["timedatectl", "--no-ask-password", "set-timezone", "Europe/Kyiv"]
    assert kw["check"] is False
    # The same zone again: no second call on every turn of the conversation.
    assert not start.follow_time_zone(plan, run, zoneinfo=tmp_path)
    assert len(calls) == 1


@pytest.mark.parametrize(
    "plan",
    [
        {},
        {"locale": {}},
        {"locale": {"timezone": "Mars/Olympus"}},
        {"locale": {"timezone": "../../etc/passwd"}},
        {"locale": {"timezone": 3}},
        "not a plan",
    ],
)
def test_no_zone_or_an_unknown_one_leaves_the_clock(tmp_path, monkeypatch, plan):
    monkeypatch.setattr(start, "_live_zone", {})
    calls = []
    assert not start.follow_time_zone(plan, lambda cmd, **kw: calls.append(cmd), zoneinfo=tmp_path)
    assert calls == []


def test_no_timedatectl_is_no_crash(tmp_path, monkeypatch):
    monkeypatch.setattr(start, "_live_zone", {})
    (tmp_path / "UTC").write_text("TZif")

    def missing(cmd, **kw):
        raise FileNotFoundError(cmd[0])

    assert not start.follow_time_zone({"locale": {"timezone": "UTC"}}, missing, zoneinfo=tmp_path)


def test_the_chosen_languages_layout_comes_first_and_us_stays():
    assert start.session_input_sources([("xkb", "us")], "uk") == [("xkb", "ua"), ("xkb", "us")]
    assert start.session_input_sources([], "uk") == [("xkb", "ua"), ("xkb", "us")]
    assert start.session_input_sources([("xkb", "us"), ("xkb", "ua")], "uk") == [
        ("xkb", "ua"),
        ("xkb", "us"),
    ]


def test_nothing_changes_when_the_layout_is_already_first_or_unknown():
    assert start.session_input_sources([("xkb", "us")], "en") is None
    assert start.session_input_sources([("xkb", "ua"), ("xkb", "us")], "uk") is None
    assert start.session_input_sources([("xkb", "us")], "eo") is None


def test_english_alone_needs_no_second_layout():
    assert start.session_input_sources([], "en") == [("xkb", "us")]


def test_the_first_screen_asks_before_it_closes():
    """VM test Build15.30: Alt+F4 closed the welcome window without a word."""
    text = (SRC / "welcome.py").read_text()
    assert 'self.connect("close-request", self._on_close_request)' in text
    assert "self.leaving" in text and "AlertDialog" in text


def test_the_live_session_takes_the_country_of_the_chosen_language():
    """VM test Build15.30: the weather card showed Washington on a Ukrainian screen."""
    assert start.session_region("", "uk") == "uk_UA.UTF-8"
    assert start.session_region("", "ca@valencia") == "ca_ES.UTF-8@valencia"
    # What is set already stays, and an unknown language changes nothing.
    assert start.session_region("pl_PL.UTF-8", "uk") is None
    assert start.session_region("", "ja") is None
