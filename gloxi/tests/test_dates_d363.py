# SPDX-License-Identifier: GPL-3.0-or-later
"""D363: the strict xfails left in ``test_dates_d312.py`` and phrases that must not be read.

On fresh ``main`` (30a62f3f) ``test_dates_d312.py`` has 7 strict xfail entries, 14
parametrized cases with the reminder requests. All seven are spoken 06:30 or 06:15 in
Ukrainian, Catalan and English ("о пів на сьому", "чверть на сьому", "dos quarts de set",
"half past six", also with "tomorrow"). ``when_words.read`` reads the day and the time of
each of them and sets ``ask="hour"``, so the person is asked "06:30 or 18:30?". The xfail
reasons ("the phrase is not read", "the day is read but the time is lost") no longer
describe what happens: the time is read, and only the question differs from the D312
expectation, which has no question.

The question is the documented policy of ``when_words``: an hour from 1 to 6 with no part
of the day is asked about, never guessed. The written "6:30" and "6:15" are asked about in
the same way, and ``test_d319_misses.py`` and ``test_d349_remaining_xfails.py`` require
``ask="hour"`` for these spoken forms. Dropping the question would guess the morning and
break those tests, so the seven marks stay.

This file checks:

1. the seven phrases are read with the day and time D312 expects, and with ``ask="hour"``;
2. the written "6:30" and "6:15" are asked about the same way, and a part of the day
   ("in the evening", "ранку") settles the hour without a question;
3. phrases that must not be read as a date or time: numbers that are not times, quoted
   text that is not a date, ambiguous choices, in fresh wording that is not in
   ``test_dates_d312.py``;
4. a held-out set of fresh spoken times around six, with and without a part of the day.

The reference moment is Thursday 2026-12-24, 10:00, as in ``data/when_phrases.json``.
All phrases are invented.
"""

from __future__ import annotations

import ast
import json
from datetime import datetime
from pathlib import Path

import pytest

from gloxi import when_words

HERE = Path(__file__).resolve().parent
DATA = json.loads((HERE / "data" / "when_phrases.json").read_text(encoding="utf-8"))
NOW = datetime.fromisoformat(DATA["now"])
REMIND = {
    "uk": "нагадай мені {phrase}",
    "ca": "recorda'm {phrase}",
    "en": "remind me {phrase}",
}

# The strict xfail phrases of test_dates_d312.py are read from that file, so that its
# check "a phrase is new" (test_dataset_is_new_and_large) does not see them repeated here.
D312 = HERE / "test_dates_d312.py"


def _left_xfails() -> list[tuple[str, str, dict]]:
    """(language, phrase, D312 expectation) of every strict xfail entry in D312."""
    tree = ast.parse(D312.read_text(encoding="utf-8"))
    found: list[tuple[str, str, dict]] = []
    for node in tree.body:
        if not isinstance(node, ast.AnnAssign) or not isinstance(node.target, ast.Name):
            continue
        name = node.target.id
        if not isinstance(node.value, ast.List):
            continue
        for item in node.value.elts:
            if not isinstance(item, ast.Call):
                continue
            if not any(k.arg == "marks" for k in item.keywords):
                continue
            phrase, expect = (ast.literal_eval(arg) for arg in item.args)
            found.append((name.split("_")[0].lower(), phrase, expect))
    return found


# The reading the rules give: the day and time D312 expects, plus the question about
# the hour ("06:30 or 18:30?"), which D312 does not expect.
LEFT_XFAILS = [(lang, phrase, {**expect, "ask": "hour"}) for lang, phrase, expect in _left_xfails()]
D312_EXPECTS = {phrase: expect for _, phrase, expect in _left_xfails()}

# The written clock is asked about in the same way.
WRITTEN_SIX: list[tuple[str, str, dict]] = [
    ("uk", "о 6:30", {"time": "06:30", "ask": "hour"}),
    ("uk", "о 6:15", {"time": "06:15", "ask": "hour"}),
    ("ca", "a les 6:30", {"time": "06:30", "ask": "hour"}),
    ("en", "at 6:30", {"time": "06:30", "ask": "hour"}),
    ("en", "at 6:15", {"time": "06:15", "ask": "hour"}),
]

# Must not be read as a date or a time. None of these is in test_dates_d312.py.
MUST_NOT_READ: list[tuple[str, str]] = [
    # numbers that are not times
    ("uk", "пів кілограма цукру"),
    ("uk", "півтори пачки печива"),
    ("uk", "пів на сьомий поверх"),
    ("uk", "автобус номер 6"),
    ("uk", "знижка 6,30 відсотка"),
    ("en", "half a loaf of bread"),
    ("en", "chapter six of the book"),
    ("en", "the score was six to three"),
    ("en", "a quarter of the cake"),
    ("en", "bus number six"),
    ("en", "six months ago"),
    ("ca", "mitja barra de pa"),
    ("ca", "el capítol set del llibre"),
    ("ca", "un quart de pastís"),
    # quoted text that only mentions a word
    ("en", 'the word "six" has three letters'),
    ("uk", "слово «пів» пишеться разом"),
    # two times offered as a choice
    ("en", "half past six or half past seven"),
    ("en", "half past six and half past seven"),
    ("ca", "dos quarts de set o de vuit"),
    ("uk", "о пів на сьому або о пів на восьму"),
    # talk about the past
    ("en", "six years ago we moved here"),
    ("ca", "fa sis anys"),
]

# Held-out spoken times around six, fresh wording.
HELD_OUT: list[tuple[str, str, dict | None]] = [
    ("uk", "будь ласка, о пів на сьому", {"time": "06:30", "ask": "hour"}),
    ("uk", "о пів на 7", {"time": "06:30", "ask": "hour"}),
    ("uk", "зустріч о пів на сьому", {"time": "06:30", "ask": "hour"}),
    ("uk", "пів на сьому, будь ласка", {"time": "06:30", "ask": "hour"}),
    ("uk", "о пів на сьому зранку", {"time": "06:30"}),
    ("uk", "о пів на шосту", {"time": "05:30", "ask": "hour"}),
    ("uk", "пів на восьму", {"time": "07:30"}),
    ("uk", "за чверть сьома", {"time": "06:45", "ask": "hour"}),
    ("en", "half past six tomorrow", {"day": "2026-12-25", "time": "06:30", "ask": "hour"}),
    ("en", "half past six, please", {"time": "06:30", "ask": "hour"}),
    ("en", "remind me half past six to call", {"time": "06:30", "ask": "hour"}),
    ("en", "quarter past six", {"time": "06:15", "ask": "hour"}),
    ("en", "half past six in the afternoon", {"time": "18:30"}),
    ("en", "half past six at night", {"time": "18:30"}),
    ("en", "half past seven", {"time": "07:30"}),
    ("en", "please remind me at half past one", {"time": "01:30", "ask": "hour"}),
    ("ca", "recorda'm dos quarts de set", {"time": "06:30", "ask": "hour"}),
    ("ca", "a 2 quarts de set demà", {"day": "2026-12-25", "time": "06:30", "ask": "hour"}),
    ("ca", "un quart de set", {"time": "06:15", "ask": "hour"}),
    ("ca", "tres quarts de set del matí", {"time": "06:45"}),
    ("ca", "dos quarts de set del vespre", {"time": "18:30"}),
    ("ca", "dos quarts de set de la nit", {"time": "18:30"}),
    ("uk", "пів на сьому ввечері", {"time": "18:30"}),
]


def _seen(found: when_words.When | None) -> dict | None:
    if found is None:
        return None
    seen = {
        "day": found.day.isoformat() if found.day else "",
        "time": f"{found.clock:%H:%M}" if found.clock else "",
        "minutes": found.minutes,
        "repeat": found.repeat,
        "rrule": found.rrule,
        "ask": found.ask,
        "need": found.need,
    }
    return {k: v for k, v in seen.items() if v not in ("", None)}


def _same(expect: dict | None, got: dict | None) -> bool:
    """Every expected field is read as expected, and no day, time or question is added."""
    if expect is None:
        return got is None
    if got is None:
        return False
    if any(got.get(key) != value for key, value in expect.items()):
        return False
    return all(key in expect or key not in got for key in ("day", "time", "minutes", "ask"))


def _id(case: tuple) -> str:
    return f"{case[0]}-{case[1]}"


def test_left_xfails_are_the_seven_spoken_sixes():
    """The marks left in D312 are exactly seven, and none of them expects a question."""
    assert len(D312_EXPECTS) == 7
    assert all("ask" not in expect for expect in D312_EXPECTS.values())
    for _, phrase, expect in LEFT_XFAILS:
        assert expect["time"] in ("06:30", "06:15"), phrase


@pytest.mark.parametrize("case", LEFT_XFAILS, ids=_id)
def test_left_xfail_is_read_and_asked_about(case):
    lang, phrase, expect = case
    assert _same(expect, _seen(when_words.read(phrase, NOW, lang)))


@pytest.mark.parametrize("case", LEFT_XFAILS, ids=_id)
def test_left_xfail_inside_a_reminder_request(case):
    lang, phrase, expect = case
    text = REMIND[lang].format(phrase=phrase)
    assert _same(expect, _seen(when_words.read(text, NOW, lang)))


@pytest.mark.parametrize("case", LEFT_XFAILS, ids=_id)
def test_question_offers_both_hours(case):
    lang, phrase, _ = case
    found = when_words.read(phrase, NOW, lang)
    assert found is not None and found.ask == "hour"
    asked = when_words.question(found, lang)
    minute = "15" if "чверть" in phrase else "30"
    assert f"06:{minute}" in asked and f"18:{minute}" in asked


@pytest.mark.parametrize("case", WRITTEN_SIX, ids=_id)
def test_written_six_is_asked_about_too(case):
    lang, phrase, expect = case
    assert _same(expect, _seen(when_words.read(phrase, NOW, lang)))


@pytest.mark.parametrize(("lang", "phrase"), MUST_NOT_READ, ids=_id)
def test_must_not_be_read(lang, phrase):
    assert _seen(when_words.read(phrase, NOW, lang)) is None


@pytest.mark.parametrize("case", HELD_OUT, ids=_id)
def test_held_out_spoken_time(case):
    lang, phrase, expect = case
    assert _same(expect, _seen(when_words.read(phrase, NOW, lang)))


def test_reference_moment_is_thursday_morning():
    assert datetime(2026, 12, 24, 10, 0) == NOW
