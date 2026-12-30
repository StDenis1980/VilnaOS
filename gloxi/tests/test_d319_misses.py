# SPDX-License-Identifier: GPL-3.0-or-later
"""D319: the date and time phrases that ``test_dates_d312.py`` marks as misses are read.

Each cleared miss is checked as it is and inside a reminder request. The other cases
guard the neighbourhood of the new patterns: a phrase close to a cleared one must be
read correctly or left to the model (None), never given a wrong day, time or length.
The spoken forms of 6:30 and 6:15 are asked about (``ask="hour"``), as the written
"6:30" and "6:15" are; D312 expects them without the question, so they stay strict
xfails there and are checked here with the question.

The reference moment is Thursday 2026-12-24, 10:00, as in ``data/when_phrases.json``.
All phrases are invented.
"""

from __future__ import annotations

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
    "es": "recuérdame {phrase}",
    "ca": "recorda'm {phrase}",
    "en": "remind me {phrase}",
}
REQUEST_STARTS = ("нагадай", "recuérdame", "recorda'm", "remind me")

# The misses of D312 that the D319 patterns read as D312 expects.
CLEARED: list[tuple[str, str, dict]] = [
    ("uk", "позавчора вранці", {"day": "2026-12-22", "ask": "past"}),
    ("uk", "нагадай позавчора", {"day": "2026-12-22", "ask": "past"}),
    ("uk", "через 5 діб", {"day": "2026-12-29"}),
    ("uk", "о пів на п'яту", {"time": "04:30", "ask": "hour"}),
    ("uk", "пів на десяту", {"time": "09:30"}),
    ("uk", "о пів на дванадцяту", {"time": "11:30"}),
    ("uk", "за чверть шоста", {"time": "05:45", "ask": "hour"}),
    ("uk", "рівно опівночі", {"time": "00:00"}),
    ("uk", "через півтори години", {"minutes": 90}),
    ("uk", "через пів години", {"minutes": 30}),
    ("es", "anteayer", {"day": "2026-12-22", "ask": "past"}),
    ("es", "antes de ayer por la tarde", {"day": "2026-12-22", "ask": "past"}),
    ("es", "el primero de enero", {"day": "2027-01-01"}),
    ("es", "a las once de la noche", {"time": "23:00"}),
    ("es", "a medianoche", {"time": "00:00"}),
    ("es", "en media hora", {"minutes": 30}),
    ("ca", "abans-d'ahir", {"day": "2026-12-22", "ask": "past"}),
    ("ca", "despús-ahir", {"day": "2026-12-22", "ask": "past"}),
    ("ca", "en cinc dies", {"day": "2026-12-29"}),
    ("ca", "d'aquí a dues setmanes", {"day": "2027-01-07"}),
    ("ca", "el primer de gener", {"day": "2027-01-01"}),
    ("ca", "dos quarts de cinc", {"time": "04:30", "ask": "hour"}),
    ("ca", "dos quarts de deu", {"time": "09:30"}),
    ("ca", "dos quarts de dotze", {"time": "11:30"}),
    ("ca", "tres quarts de sis", {"time": "05:45", "ask": "hour"}),
    ("ca", "un quart de vuit", {"time": "07:15"}),
    ("ca", "a les nou del matí", {"time": "09:00"}),
    ("ca", "a les vuit del vespre", {"time": "20:00"}),
    ("ca", "a les set del matí", {"time": "07:00"}),
    ("ca", "a les deu de la nit", {"time": "22:00"}),
    ("ca", "a les sis de la tarda", {"time": "18:00"}),
    ("ca", "a les dotze de la nit", {"time": "00:00"}),
    ("ca", "a mitjanit", {"time": "00:00"}),
    ("ca", "al migdia", {"time": "12:00"}),
    ("ca", "d'aquí a mitja hora", {"minutes": 30}),
    ("ca", "demà al migdia", {"day": "2026-12-25", "time": "12:00"}),
    ("ca", "els divendres", {"day": "2026-12-25", "rrule": "FREQ=WEEKLY;BYDAY=FR"}),
    ("en", "the day before yesterday", {"day": "2026-12-22", "ask": "past"}),
    ("en", "yesterday evening", {"day": "2026-12-23", "ask": "past"}),
    ("en", "two weeks from now", {"day": "2027-01-07"}),
    ("en", "a fortnight from Friday", {"day": "2027-01-08"}),
    ("en", "three days from now", {"day": "2026-12-27"}),
    ("en", "a week from tomorrow", {"day": "2027-01-01"}),
    ("en", "the 2nd of January 2027", {"day": "2027-01-02"}),
    ("en", "15th of March", {"day": "2027-03-15"}),
    ("en", "half past four", {"time": "04:30", "ask": "hour"}),
    ("en", "half past nine", {"time": "09:30"}),
    ("en", "half past eleven", {"time": "11:30"}),
    ("en", "quarter to six", {"time": "05:45", "ask": "hour"}),
    ("en", "quarter past seven", {"time": "07:15"}),
    ("en", "9 in the morning", {"time": "09:00"}),
    ("en", "8 in the evening", {"time": "20:00"}),
    ("en", "11 at night", {"time": "23:00"}),
    ("en", "12 at night", {"time": "00:00"}),
    ("en", "at midnight", {"time": "00:00"}),
    ("en", "in half an hour", {"minutes": 30}),
]

# Spoken 6:30 and 6:15: read, and asked about as the written "6:30" is.
ASKED: list[tuple[str, str, dict]] = [
    ("uk", "о пів на сьому", {"time": "06:30", "ask": "hour"}),
    ("uk", "чверть на сьому", {"time": "06:15", "ask": "hour"}),
    ("uk", "завтра о пів на сьому", {"day": "2026-12-25", "time": "06:30", "ask": "hour"}),
    ("ca", "dos quarts de set", {"time": "06:30", "ask": "hour"}),
    ("ca", "demà a dos quarts de set", {"day": "2026-12-25", "time": "06:30", "ask": "hour"}),
    ("en", "half past six", {"time": "06:30", "ask": "hour"}),
    ("en", "tomorrow at half past six", {"day": "2026-12-25", "time": "06:30", "ask": "hour"}),
]

# Neighbours: the correct reading, or None when the model should decide.
# A tuple of readings means any of them is acceptable, but nothing else.
NEARBY: list[tuple[str, str, object]] = [
    # past days
    ("uk", "позавчора", {"day": "2026-12-22", "ask": "past"}),
    ("uk", "не позавчора", None),
    ("uk", "позавчора або вчора", None),
    ("en", "yesterday", {"day": "2026-12-23", "ask": "past"}),
    ("en", "yesterday morning", {"day": "2026-12-23", "ask": "past"}),
    ("en", "not yesterday", None),
    ("en", "before yesterday", None),
    ("en", "day before yesterday", {"day": "2026-12-22", "ask": "past"}),
    ("es", "anteayer por la mañana", {"day": "2026-12-22", "ask": "past"}),
    ("es", "antes de ayer", {"day": "2026-12-22", "ask": "past"}),
    ("es", "ayer", None),
    ("ca", "ahir", None),
    # "діб"
    ("uk", "5 діб тому", None),
    ("uk", "через 5 діб о 9", {"day": "2026-12-29", "time": "09:00"}),
    # half and one and a half hours
    ("uk", "через півтори доби", None),
    ("uk", "пів години тому", None),
    ("en", "half an hour ago", None),
    ("en", "in half an hour or so", None),
    ("es", "dentro de media hora", {"minutes": 30}),
    ("es", "media hora antes", None),
    # Ukrainian spoken clock
    ("uk", "о пів на першу", {"time": "00:30"}),
    ("uk", "о пів на другу", {"time": "01:30", "ask": "hour"}),
    ("uk", "пів на шосту ввечері", {"time": "17:30"}),
    ("uk", "о пів на сьому вечора", {"time": "18:30"}),
    ("uk", "за чверть перша", {"time": "12:45"}),
    ("uk", "за чверть дванадцята", {"time": "11:45"}),
    ("uk", "чверть на першу", {"time": "12:15"}),
    ("uk", "чверть на дванадцяту", {"time": "11:15"}),
    ("uk", "за чверть шоста ранку", {"time": "05:45"}),
    ("uk", "чверть години", None),
    # midnight and noon, also after a guard word
    ("uk", "опівночі", {"time": "00:00"}),
    ("uk", "після опівночі", None),
    ("uk", "до опівночі", None),
    ("en", "midnight", {"time": "00:00"}),
    ("en", "before midnight", None),
    ("en", "after midnight", None),
    ("es", "antes de medianoche", None),
    ("ca", "migdia", {"time": "12:00"}),
    ("ca", "abans del migdia", None),
    ("ca", "després de mitjanit", None),
    ("ca", "a les dotze del migdia", {"time": "12:00"}),
    # English spoken clock
    ("en", "half past twelve", {"time": "12:30"}),
    ("en", "half past one", {"time": "01:30", "ask": "hour"}),
    ("en", "half past 6", {"time": "06:30", "ask": "hour"}),
    ("en", "half past six pm", None),
    ("en", "half past six in the evening", {"time": "18:30"}),
    ("en", "half past six or seven", None),
    ("en", "quarter to one", {"time": "12:45"}),
    ("en", "quarter to twelve", {"time": "11:45"}),
    ("en", "quarter past twelve", {"time": "12:15"}),
    ("en", "a quarter past seven", {"time": "07:15"}),
    ("en", "quarter to six in the evening", {"time": "17:45"}),
    ("en", "6 in the morning", {"time": "06:00"}),
    ("en", "5 in the evening", {"time": "17:00"}),
    ("en", "1 at night", {"time": "01:00"}),
    ("en", "12 in the morning", {"time": "00:00"}),
    ("en", "room 9 in the morning", None),
    # English "from" and ordinal dates
    ("en", "two weeks from monday", {"day": "2027-01-11"}),
    ("en", "a week from friday", {"day": "2027-01-01"}),
    ("en", "3 days from tomorrow", {"day": "2026-12-28"}),
    ("en", "a fortnight from now", {"day": "2027-01-07"}),
    ("en", "two weeks from now on friday", {"day": "2026-12-25"}),
    ("en", "from now on", None),
    ("en", "32nd of March", {"ask": "invalid"}),
    ("en", "the 3rd of May", {"day": "2027-05-03"}),
    ("en", "2nd of January 2020", {"day": "2020-01-02", "ask": "past"}),
    # Catalan quarters, hours in words, numbers and repeats
    ("ca", "dos quarts de una", {"time": "12:30"}),
    ("ca", "dos quarts d'una", None),
    ("ca", "un quart de una", {"time": "12:15"}),
    ("ca", "quatre quarts de set", None),
    ("ca", "dos quarts de 7", {"time": "06:30", "ask": "hour"}),
    ("ca", "a 2 quarts de set", {"time": "06:30", "ask": "hour"}),
    ("ca", "dos quarts de set del matí", {"time": "06:30"}),
    ("ca", "dos quarts de vuit del vespre", {"time": "19:30"}),
    ("ca", "tres quarts de set", {"time": "06:45", "ask": "hour"}),
    ("ca", "un quart de vuit de la tarda", {"time": "19:15"}),
    ("ca", "a la una", {"time": "01:00", "ask": "hour"}),
    ("ca", "a les set", {"time": "07:00"}),
    ("ca", "set dies", None),
    ("ca", "en set dies", {"day": "2026-12-31"}),
    ("ca", "d'aquí a un dia", {"day": "2026-12-25"}),
    ("ca", "en una hora", {"minutes": 60}),
    ("ca", "el primer de gener de 2020", {"day": "2020-01-01", "ask": "past"}),
    ("ca", "el primer dia", None),
    ("ca", "els dissabtes", {"day": "2026-12-26", "rrule": "FREQ=WEEKLY;BYDAY=SA"}),
    (
        "ca",
        "els diumenges a les 10",
        {"day": "2026-12-27", "time": "10:00", "rrule": "FREQ=WEEKLY;BYDAY=SU"},
    ),
    ("ca", "no els divendres", None),
    ("ca", "cada divendres", {"day": "2026-12-25", "rrule": "FREQ=WEEKLY;BYDAY=FR"}),
    # Spanish
    ("es", "a las once", {"time": "11:00"}),
    ("es", "a las once de la mañana", {"time": "11:00"}),
    ("es", "once", None),
    ("es", "el primero de enero de 2020", {"day": "2020-01-01", "ask": "past"}),
    ("es", "el primero de mayo", {"day": "2027-05-01"}),
    ("es", "primero", None),
    # D318 leftovers: wrong values now left to the model
    ("en", "in a week and a half", None),
    ("en", "Sunday past", None),
    ("uk", "середа це канал", None),
    ("uk", "в середу це зробити", {"day": "2026-12-30"}),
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


def _matches(expect: dict | None, got: dict | None) -> bool:
    """Every expected field is read as expected, and no day, time or question is added."""
    if expect is None:
        return got is None
    if got is None:
        return False
    if any(got.get(key) != value for key, value in expect.items()):
        return False
    return all(key in expect or key not in got for key in ("day", "time", "minutes", "ask"))


def _forms(lang: str, phrase: str) -> list[str]:
    if phrase.lower().startswith(REQUEST_STARTS):
        return [phrase]
    return [phrase, REMIND[lang].format(phrase=phrase)]


def _check(lang: str, phrase: str, expect: object) -> None:
    options = expect if isinstance(expect, tuple) else (expect,)
    for form in _forms(lang, phrase):
        got = _seen(when_words.read(form, NOW, lang))
        assert any(_matches(option, got) for option in options), (form, got)


@pytest.mark.parametrize(
    ("lang", "phrase", "expect"), CLEARED, ids=[f"{c[0]}-{c[1]}" for c in CLEARED]
)
def test_a_miss_of_d312_is_read(lang, phrase, expect):
    _check(lang, phrase, expect)


@pytest.mark.parametrize(("lang", "phrase", "expect"), ASKED, ids=[f"{c[0]}-{c[1]}" for c in ASKED])
def test_a_spoken_six_thirty_is_asked_about(lang, phrase, expect):
    _check(lang, phrase, expect)


@pytest.mark.parametrize(
    ("lang", "phrase", "expect"), NEARBY, ids=[f"{c[0]}-{c[1]}" for c in NEARBY]
)
def test_a_neighbour_is_right_or_left_to_the_model(lang, phrase, expect):
    _check(lang, phrase, expect)


# Spanish "a las once y media" is read only together with the D318 clock fractions;
# on main it stays unread rather than losing the half hour.
def test_eleven_and_a_half_is_not_read_without_the_half():
    got = _seen(when_words.read("a las once y media", NOW, "es"))
    assert got in (None, {"time": "11:30"}), got


@pytest.mark.parametrize(
    "text",
    [
        "",
        "half past " * 20,
        "quarter to six " * 12,
        "позавчора " * 18,
        "dos quarts de set " * 10,
        "midnight " * 22,
        "2 weeks from now " * 11,
    ],
)
def test_hostile_text_never_raises(text):
    for lang in ("uk", "es", "ca", "en"):
        when_words.read(text[: when_words.MAX_CHARS], NOW, lang)
