# SPDX-License-Identifier: GPL-3.0-or-later
"""Wake phrase matching without a greeting, with punctuation and with decomposed accents (D345).

Only text is tested; every sentence is invented.
"""

from __future__ import annotations

import unicodedata

import pytest
from test_voice_wake_corpus import CASES

from gloxi.voice.wake import GREETINGS, NAMES, match


@pytest.mark.parametrize(
    "text",
    [
        "Gloxi, open the calendar",
        "GLOXI? Who is at the door?",
        "Gloxi 2",
        "Gloxi + 5",
        "«Глоксі» відповідає без мережі.",
        "Gloxi... is only a name",
        "Gloxi stores files on this computer",
    ],
)
def test_name_without_greeting_and_with_more_content_does_not_wake(text: str):
    assert match(text) is None


@pytest.mark.parametrize("name", NAMES)
def test_every_name_alone_still_wakes(name: str):
    assert match(name) == ""


@pytest.mark.parametrize("greeting", sorted(GREETINGS))
def test_every_greeting_still_returns_the_command(greeting: str):
    assert match(f"{greeting} Gloxi, open the calendar") == "open the calendar"


@pytest.mark.parametrize(
    "tail",
    [")", "]", "”", "’", "؟", "。", "！", '?\u2026"', " ? ? "],
)
def test_punctuation_only_tail_is_a_bare_call(tail: str):
    assert match("Gloxi " + tail) == ""
    assert match("Hey Gloxi " + tail) == ""


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('Hey, "Gloxi", open the calendar', "open the calendar"),
        ('"Hey Gloxi" open the calendar', "open the calendar"),
        ("(Hey Gloxi) open the calendar", "open the calendar"),
        ("Hey «Глоксі», відкрий календар", "відкрий календар"),
        ("Hey „Gloxi“, öffne den Kalender", "öffne den Kalender"),
        ("Hey Gloxi\u2026 open the calendar", "open the calendar"),
        ("Hey Gloxi? ¿qué hora es?", "¿qué hora es?"),
        ('Hey "Gloxi" "good morning"', '"good morning"'),
    ],
)
def test_closing_punctuation_is_not_part_of_the_command(text: str, expected: str):
    assert match(text) == expected


@pytest.mark.parametrize(
    "command",
    [
        "¿qué hora es?",
        "¡abre el calendario!",
        '"good morning"',
        "«добрий ранок»",
        "(the second one)",
        "+ 5",
        "€5 is how much?",
        "відкрий мій календар",
    ],
)
def test_punctuation_that_starts_the_command_is_kept(command: str):
    assert match("Hey Gloxi, " + command) == command


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("He\u0301y Glo\u0301xi, open the calendar", "open the calendar"),
        ("Приві\u0301т, Гло\u0301ксі? ", ""),
        ("Hey Gloksy\u0301", ""),
        ("Гей, Глокси\u0301, постав таймер", "постав таймер"),
        (
            "Hey Glo\u0301xi, відкрий mi\u0301 календар",
            "відкрий mi\u0301 календар",
        ),
    ],
)
def test_decomposed_and_composed_wake_phrases_agree(text: str, expected: str):
    for form in ("NFC", "NFD"):
        actual = match(unicodedata.normalize(form, text))
        # The command keeps the Unicode form in which it was written.
        assert actual == unicodedata.normalize(form, expected)


@pytest.mark.parametrize(
    "text",
    [
        "Please tell Glo\u0301xi hello",
        "Hey Glo\u200bxi",
        "Hey Gl\u043e\u0301xi",
        "Hey, 'Glo\u0301xi'",
        "He\u0301y, hey Gloxi",
        "The coffee is ready, let's eat.",
        "Сьогодні гарний день для прогулянки.",
        "Mañana vamos al mercado.",
    ],
)
def test_ordinary_text_and_invalid_names_still_do_not_wake(text: str):
    assert match(text) is None


@pytest.mark.parametrize("form", ["NFC", "NFD"])
def test_false_trigger_corpus_in_both_normal_forms(form: str):
    # W1 remains outside this change: only that single phrase may still wake.
    remaining = {"Hey, Glocks are not allowed in the park."}
    woken = {
        case["text"]
        for case in CASES
        if match(unicodedata.normalize(form, case["text"])) is not None
    }
    assert woken <= remaining, sorted(woken - remaining)
