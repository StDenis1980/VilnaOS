# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for gloxi.toolpick: BM25 selection of the eight program functions."""

from __future__ import annotations

import math
import time
import tomllib
from pathlib import Path

import pytest

from gloxi.toolpick import (
    LANGUAGES,
    MIN_ENTER,
    PICKER_BM25,
    PICKER_STEMS,
    PICKERS,
    PREVIOUS_WEIGHT,
    STICKY_RATIO,
    STOPWORDS,
    ToolPick,
    apply,
    clear_example_cache,
    clearly_better,
    examples_path,
    load_examples,
    scores,
    support_hits,
)
from gloxi.tools import MAX_PROGRAM_FUNCTIONS, FileTools, ProgramOperation, _fold, _has

# Gloxi's 15 languages (ADR 0009). Names and places are invented.
HELLO = {
    "uk": "Привіт",
    "en": "Hello",
    "es": "Hola",
    "pl": "Cześć",
    "de": "Hallo",
    "fr": "Bonjour",
    "it": "Ciao",
    "ro": "Salut",
    "cs": "Ahoj",
    "lt": "Labas",
    "ca": "Hola",
    "ca@valencia": "Hola",
    "gl": "Ola",
    "eu": "Kaixo",
    "pt": "Olá",
}
THANKS = {
    "uk": "Дякую",
    "en": "Thanks",
    "es": "Gracias",
    "pl": "Dziękuję",
    "de": "Danke",
    "fr": "Merci",
    "it": "Grazie",
    "ro": "Mulțumesc",
    "cs": "Díky",
    "lt": "Ačiū",
    "ca": "Gràcies",
    "ca@valencia": "Gràcies",
    "gl": "Grazas",
    "eu": "Eskerrik asko",
    "pt": "Obrigado",
}
THANKS_LONG = {
    "uk": "Щиро дякую за допомогу",
    "en": "Thank you for the help",
    "es": "Muchas gracias por la ayuda",
    "pl": "Dziękuję bardzo za pomoc",
    "de": "Vielen Dank für die Hilfe",
    "fr": "Merci beaucoup pour l'aide",
    "it": "Grazie tante per l'aiuto",
    "ro": "Mulțumesc frumos pentru ajutor",
    "cs": "Děkuji moc za pomoc",
    "lt": "Labai ačiū už pagalbą",
    "ca": "Moltes gràcies per l'ajuda",
    "ca@valencia": "Moltes gràcies per l'ajuda",
    "gl": "Moitas grazas pola axuda",
    "eu": "Mila esker laguntzagatik",
    "pt": "Muito obrigado pela ajuda",
}

SCHEMA = {"type": "object", "properties": {}, "required": []}


class Listing:
    """A stand-in for the security layer that only returns a fixed program list."""

    def __init__(self, listed: list[dict]) -> None:
        self.listed = listed

    def tools(self) -> list[dict]:
        return self.listed

    def request_action(self, **kwargs: object) -> dict:
        raise RuntimeError("the picker tests do not call programs")

    def close(self) -> None:
        return None


def operation(name: str, summary: str, description: str = "") -> dict:
    return {
        "name": name,
        "summary": summary,
        "server_description": description,
        "input_schema": SCHEMA,
    }


def tool(tool_id: str, description: str, *ops: dict) -> dict:
    return {"tool": tool_id, "description": description, "operations": list(ops)}


# Enough real Vilna operations that stems and examples apply, and more than eight.
LISTED = [
    tool(
        "org.vilna.mcp.settings",
        "Appearance, night light, notifications and sound of the desktop",
        operation("get", "See the desktop settings"),
        operation("set_color_scheme", "Switch between the light and the dark style"),
        operation("set_night_light", "Change night light"),
        operation("set_volume", "Change the volume"),
        operation("set_mute", "Mute or unmute the sound"),
        operation("set_do_not_disturb", "Turn Do Not Disturb on or off"),
        operation("restore", "Undo an earlier change to the settings"),
    ),
    tool(
        "org.vilna.mcp.mail",
        "The person's mail: read, write drafts, send",
        operation("list_messages", "List messages in a folder"),
        operation("search_messages", "Search the mail"),
        operation("read_message", "Read a message"),
        operation("save_draft", "Save a message as a draft without sending it"),
        operation("send", "Send a message"),
    ),
    tool(
        "org.vilna.mcp.calendar",
        "The person's calendars",
        operation("list_events", "Read the calendar"),
        operation("create_event", "Add an event to the calendar"),
        operation("search_events", "Search the calendar"),
        operation("update_event", "Change an event in the calendar"),
    ),
    tool(
        "org.vilna.mcp.system",
        "Saved states of the system, and a return to one of them",
        operation("list_snapshots", "See the saved states of the system"),
        operation("rollback", "Return the whole system to a saved state, after a restart"),
    ),
    tool(
        "org.vilna.mcp.apps",
        "Find, install, update and remove Flatpak apps",
        operation("install", "Install an app for everybody on this computer"),
        operation("list_installed", "See the installed apps"),
        operation("search", "Look for apps on Flathub and in Vilna's repository"),
    ),
    tool(
        "org.vilna.mcp.launcher",
        "Open installed apps",
        operation("launch", "Open an installed app"),
    ),
    tool(
        "org.vilna.mcp.vpn",
        "The VPN kill switch and the encrypted DNS of this computer",
        operation("status", "See the state of the VPN kill switch and the DNS"),
        operation("killswitch_on", "Turn on the VPN kill switch"),
    ),
]


def make_tools(listed: list[dict] | None = None) -> FileTools:
    listing = Listing(list(listed if listed is not None else LISTED))
    return FileTools(lambda: listing, (Path("/home/person/Documents"),), home=Path("/home/person"))


def ops_of(listed: list[dict] | None = None) -> dict[str, ProgramOperation]:
    tools = make_tools(listed)
    tools.offered()
    return dict(tools._programs)


def picker_of(listed: list[dict] | None = None, **kwargs: object) -> ToolPick:
    return ToolPick(ops_of(listed), **kwargs)


def names(picked: list[ProgramOperation]) -> list[str]:
    return [item.function for item in picked]


# -- examples file --------------------------------------------------------------


def test_examples_file_has_three_phrases_in_each_of_fifteen_languages():
    raw = tomllib.loads(examples_path().read_text(encoding="utf-8"))
    assert examples_path().name == "program_examples.toml"
    ops = 0
    for tool_id, entry in raw.items():
        assert isinstance(tool_id, str) and tool_id.startswith("org.vilna.")
        for name, block in entry["operations"].items():
            ops += 1
            for lang in LANGUAGES:
                rows = block[lang]
                assert len(rows) == 3, f"{tool_id} {name}/{lang}"
                assert all(isinstance(s, str) and s.strip() for s in rows)
    assert ops == 89
    loaded = load_examples()
    assert len(loaded) == 89
    for phrases in loaded.values():
        assert len(phrases) >= 15


def test_examples_file_does_not_use_the_security_layer_name():
    text = examples_path().read_text(encoding="utf-8")
    assert "Sandro" not in text
    assert "sandro" not in text.casefold()


# -- interface ------------------------------------------------------------------


def test_programs_has_the_same_shape_as_file_tools():
    ops = ops_of()
    assert len(ops) > MAX_PROGRAM_FUNCTIONS
    pick = ToolPick(ops)
    warm = pick.programs()
    assert len(warm) == MAX_PROGRAM_FUNCTIONS
    assert all(isinstance(item, ProgramOperation) for item in warm)
    assert names(warm) == list(ops)[:MAX_PROGRAM_FUNCTIONS]
    again = pick.programs()
    assert names(again) == names(warm)


def test_fewer_than_eight_operations_are_all_offered():
    listed = [
        tool(
            "org.vilna.mcp.launcher",
            "Open installed apps",
            operation("launch", "Open an installed app"),
        ),
        tool(
            "org.vilna.mcp.system",
            "Saved states of the system, and a return to one of them",
            operation("rollback", "Return the whole system to a saved state, after a restart"),
        ),
    ]
    pick = picker_of(listed)
    got = names(pick.programs("Увімкни темну тему"))
    assert got == ["launcher_launch", "system_rollback"]


def test_apply_matches_toolpick_programs():
    ops = ops_of()
    pick = ToolPick(ops)
    first = names(pick.programs("Увімкни темну тему"))
    chosen, asked, queries, previous = apply(ops, None, chosen=[], asked={}, queries=0)
    chosen, asked, queries, previous = apply(
        ops,
        "Увімкни темну тему",
        chosen=chosen,
        asked=asked,
        queries=queries,
        previous=previous,
    )
    assert chosen == first
    assert queries == 1
    assert previous == "Увімкни темну тему"
    assert asked


# -- ranking --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("query", "wanted"),
    [
        ("Увімкни темну тему", "settings_set_color_scheme"),
        ("Turn on dark mode", "settings_set_color_scheme"),
        ("Зроби тихіше", "settings_set_volume"),
        ("Turn the volume down", "settings_set_volume"),
        ("Яка зараз гучність?", "settings_get"),
        ("What is the volume right now?", "settings_get"),
        ("Покажи нові листи", "mail_list_messages"),
        ("What's in the inbox?", "mail_list_messages"),
        ("Знайди лист від Марти", "mail_search_messages"),
        ("Додай зустріч з Мартою завтра о десятій", "calendar_create_event"),
        ("What's in my calendar tomorrow?", "calendar_list_events"),
        ("Поверни систему, як було до оновлення", "system_rollback"),
        ("Встанови Firefox", "apps_install"),
        ("Install the Calculator app", "apps_install"),
        ("Відкрий Калькулятор", "launcher_launch"),
        ("Open Calculator", "launcher_launch"),
        ("Чи увімкнений VPN?", "vpn_status"),
        ("Turn on the VPN kill switch", "vpn_killswitch_on"),
        ("Увімкни нічне світло", "settings_set_night_light"),
        ("Activa el modo oscuro", "settings_set_color_scheme"),
        ("Włącz ciemny motyw", "settings_set_color_scheme"),
        ("Gai iluna aktibatu", "settings_set_color_scheme"),
    ],
)
def test_needed_function_is_among_the_eight(query: str, wanted: str):
    pick = picker_of()
    pick.programs()
    got = names(pick.programs(query))
    assert wanted in got
    ranked = scores(ops_of(), query)
    # "What is the volume" is close between get and set_volume; being offered
    # is the contract of the picker. Other wordings should rank first.
    if wanted != "settings_get":
        assert ranked[wanted] == max(ranked.values())
    else:
        top = sorted(ranked.values(), reverse=True)[:2]
        assert ranked[wanted] in top


def test_scores_are_deterministic():
    ops = ops_of()
    query = "Постав гучність на 30 відсотків"
    first = scores(ops, query)
    second = scores(ops, query)
    assert first == second
    assert all(isinstance(v, float) and math.isfinite(v) for v in first.values())


def test_an_operation_stem_outranks_a_program_stem_alone():
    ops = ops_of()
    ranked = scores(ops, "прочитай лист від Марти")
    assert ranked["mail_read_message"] > ranked["mail_send"]
    assert ranked["mail_read_message"] >= ranked["mail_list_messages"]


# -- previous message -----------------------------------------------------------


def test_previous_message_counts_with_a_lower_weight():
    ops = ops_of()
    query = "тихіше"
    previous = "Яка зараз гучність?"
    alone = scores(ops, query, previous="")
    both = scores(ops, query, previous=previous)
    earlier = scores(ops, previous, previous="")
    assert both["settings_get"] > alone["settings_get"]
    expected = alone["settings_set_volume"] + PREVIOUS_WEIGHT * earlier["settings_set_volume"]
    assert both["settings_set_volume"] == pytest.approx(expected)
    assert both["settings_set_volume"] > both["settings_get"]
    assert PREVIOUS_WEIGHT < 1
    assert both["settings_get"] < earlier["settings_get"]


def test_a_follow_up_still_offers_the_function_the_first_message_needed():
    pick = picker_of()
    pick.programs()
    first = names(pick.programs("Увімкни темну тему"))
    assert "settings_set_color_scheme" in first
    second = names(pick.programs("а тепер навпаки"))
    assert "settings_set_color_scheme" in second
    quieter = names(pick.programs("тихіше"))
    assert "settings_set_volume" in quieter


# -- stickiness and greetings ---------------------------------------------------


def test_warmup_stays_on_hello_and_thanks_in_every_language():
    ops = ops_of()
    for lang in LANGUAGES:
        pick = ToolPick(ops)
        warm = names(pick.programs())
        assert names(pick.programs(HELLO[lang])) == warm
        pick = ToolPick(ops)
        warm = names(pick.programs())
        assert names(pick.programs(THANKS[lang])) == warm
        pick = ToolPick(ops)
        warm = names(pick.programs())
        assert names(pick.programs(THANKS_LONG[lang])) == warm


def test_hello_has_no_support_on_any_operation():
    ops = ops_of()
    for lang in LANGUAGES:
        hits = support_hits(ops, HELLO[lang])
        assert not any(hits.values()), lang
        hits = support_hits(ops, THANKS[lang])
        assert not any(hits.values()), lang
        hits = support_hits(ops, THANKS_LONG[lang])
        assert not any(hits.values()), lang


def test_a_message_that_needs_nothing_new_keeps_the_set():
    pick = picker_of()
    warm = names(pick.programs())
    for text in ["Hello, what can you do?", "Привіт", "Thanks", "Дякую"]:
        assert names(pick.programs(text)) == warm
    darkened = names(pick.programs("Увімкни темну тему"))
    assert "settings_set_color_scheme" in darkened
    assert names(pick.programs("Дякую")) == darkened
    assert names(pick.programs("Що ще вмієш?")) == darkened


def test_a_new_function_enters_only_when_it_is_clearly_better():
    assert clearly_better(MIN_ENTER, 0.0) is True
    assert clearly_better(0.0, 0.0) is False
    assert clearly_better(MIN_ENTER / 2, 0.0) is False
    assert clearly_better(1.0, 1.0) is False
    assert clearly_better(1.0 * STICKY_RATIO, 1.0) is True
    almost = 1.0 * STICKY_RATIO - 0.01
    if almost < 1.0 + MIN_ENTER:
        assert clearly_better(almost, 1.0) is False


def test_an_asked_function_keeps_its_place_longer_than_the_rest():
    pick = picker_of()
    pick.programs()
    first = names(pick.programs("Увімкни темну тему"))
    assert "settings_set_color_scheme" in first
    pick.programs("Увімкни темну тему")
    second = names(pick.programs("Покажи нові листи"))
    assert "settings_set_color_scheme" in second
    assert "mail_list_messages" in second
    # The functions already offered stay in their slots; new ones take a
    # weaker member's place, as FileTools.programs does (Build14.13).
    kept = [i for i, (a, b) in enumerate(zip(first, second, strict=True)) if a == b]
    assert kept
    assert second.index("settings_set_color_scheme") == first.index("settings_set_color_scheme")


def test_reset_starts_from_the_first_functions_again():
    pick = picker_of()
    warm = names(pick.programs())
    changed = names(pick.programs("Встанови Firefox"))
    assert changed != warm
    pick.reset()
    assert names(pick.programs()) == warm


# -- robustness -----------------------------------------------------------------


def test_missing_examples_file_still_picks_by_stems(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    missing = tmp_path / "nope.toml"
    clear_example_cache()
    monkeypatch.setattr("gloxi.toolpick._examples_path", lambda: missing)
    clear_example_cache()
    try:
        assert load_examples(missing) == {}
        pick = picker_of(examples={})
        pick.programs()
        got = names(pick.programs("Увімкни темну тему"))
        assert "settings_set_color_scheme" in got
    finally:
        clear_example_cache()


def test_a_corrupt_examples_file_is_ignored(tmp_path: Path):
    path = tmp_path / "broken.toml"
    path.write_text("this is not = toml [[[", encoding="utf-8")
    assert load_examples(path) == {}


def test_a_huge_query_returns_in_bounded_time():
    pick = picker_of()
    pick.programs()
    text = ("темна тема " * 20000) + "Увімкни темну тему"
    assert len(text) > 80_000
    start = time.monotonic()
    got = names(pick.programs(text))
    elapsed = time.monotonic() - start
    assert elapsed < 2.0
    assert "settings_set_color_scheme" in got


def test_empty_and_punctuation_queries_do_not_move_the_set():
    pick = picker_of()
    warm = names(pick.programs())
    for text in ["", "   ", "...", "???", "\n\t", "123"]:
        assert names(pick.programs(text)) == warm


def test_bidi_marks_do_not_break_scoring():
    pick = picker_of()
    pick.programs()
    text = "\u200eУвімкни\u200f темну тему"
    got = names(pick.programs(text))
    assert "settings_set_color_scheme" in got


def test_folding_matches_the_one_file_tools_uses():
    assert _fold("Răspunde") == _fold("raspunde")
    assert _has({"temnu"}, "темн") is False
    assert _has({"темну"}, "темн") is True
    assert _has({"hoy"}, "hoy$") is True
    assert _has({"hoyes"}, "hoy$") is False


def test_support_ignores_a_description_only_whisper():
    listed = LISTED + [
        tool(
            "org.example.helper",
            "A program that offers help with invoices",
            operation("assist", "Offer help with the help files"),
        )
    ]
    ops = ops_of(listed)
    assert "helper_assist" in ops
    assert ops["helper_assist"].stems == ()
    hits = support_hits(ops, "Thank you for the help", examples={})
    assert hits["helper_assist"] is False
    pick = ToolPick(ops, examples={})
    warm = names(pick.programs())
    assert names(pick.programs("Thank you for the help")) == warm


def test_picker_name_constants_are_the_config_values():
    assert PICKERS == (PICKER_STEMS, PICKER_BM25)
    assert PICKER_STEMS == "stems"
    assert PICKER_BM25 == "bm25"


def test_examples_boost_an_operation_that_has_no_stems_yet():
    ops = ops_of()
    assert ops["apps_install"].stems == ()
    assert ops["apps_install"].program_stems == ()
    ranked = scores(ops, "Install Firefox")
    assert ranked["apps_install"] == max(ranked.values())
    hits = support_hits(ops, "Install Firefox")
    assert hits["apps_install"] is True
    hits_bare = support_hits(ops, "Install Firefox", examples={})
    assert hits_bare["apps_install"] is False


def test_description_words_are_not_enough_to_evict_when_stems_exist():
    pick = picker_of()
    warm = names(pick.programs())
    assert names(pick.programs("Tell me about the desktop")) == warm
    assert names(pick.programs("the desktop of the computer")) == warm


def test_stopwords_are_folded_and_exclude_the():
    assert _fold("the") in STOPWORDS
    assert _fold("для") in STOPWORDS
    assert _fold("por") in STOPWORDS
    assert "firefox" not in STOPWORDS
    assert "темну" not in STOPWORDS


def test_a_good_afternoon_greeting_does_not_move_the_set():
    pick = picker_of()
    warm = names(pick.programs())
    assert names(pick.programs("Boa tarde")) == warm
    assert names(pick.programs("Dă-mi o glumă scurtă")) == warm
    assert names(pick.programs("Good afternoon")) == warm


def test_the_best_newcomer_comes_first_among_the_places_that_changed():
    # Small models tend to call the first fitting function in the list, so of
    # the functions that enter in one step the best-ranked is listed first.
    ops = ops_of()
    start, asked, queries, previous = apply(ops, None, chosen=[], asked={}, queries=0)
    query = "Поверни систему до знімка"
    chosen, *_ = apply(ops, query, chosen=start, asked=asked, queries=queries, previous=previous)
    entered = [name for name in chosen if name not in start]
    assert len(entered) >= 2
    ranked = scores(ops, query)
    assert entered == sorted(entered, key=lambda name: -ranked[name])


def test_dividing_does_not_ask_for_the_calendar_but_events_still_do():
    # "поділити" starts with the letters of "поді(я)": it moved seven calendar functions
    # into the set and made the model read the whole list again (iapc, 2026-12-20).
    ops = ops_of()
    hits = support_hits(ops, "Скільки буде 7 поділити на 16?")
    assert not [f for f, h in hits.items() if h and f.startswith("calendar_")]
    for query in ("Які події в мене завтра?", "Додай подію на п'ятницю"):
        hits = support_hits(ops, query)
        assert any(h for f, h in hits.items() if f.startswith("calendar_")), query
