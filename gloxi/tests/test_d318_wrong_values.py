# SPDX-License-Identifier: GPL-3.0-or-later
"""D318: the wrong date and time values of the D312 phrases are gone, and nothing new is wrong.

The 21 phrases that ``test_dates_d312.py`` marks as strict xfails with a "wrong ..."
reason are checked again here, as they are and inside a reminder request. The other
cases guard the neighbourhood of the fix: forms close to the fixed ones must either be
read correctly or left to the model (None), never given a wrong day, time or length.
Some misses of D312 (left for D319) are checked to be still unread, so that they stay
strict xfails.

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

# The 21 wrong values of D312, with the reading the rules must give now.
FIXED: list[tuple[str, str, dict | None]] = [
    ("uk", "середа — це канал", None),
    ("es", "el viernes pasado", None),
    ("es", "el miércoles pasado", None),
    ("es", "a las cuatro y media", {"time": "04:30", "ask": "hour"}),
    ("es", "a las seis y media", {"time": "06:30"}),
    ("es", "a las nueve y media", {"time": "09:30"}),
    ("es", "a las seis menos cuarto", {"time": "05:45", "ask": "hour"}),
    ("es", "a las siete y cuarto", {"time": "07:15"}),
    ("es", "a las doce de la noche", {"time": "00:00"}),
    ("es", "dentro de hora y media", {"minutes": 90}),
    ("es", "mañana a las seis y media", {"day": "2026-12-25", "time": "06:30"}),
    ("es", "después del lunes", None),
    ("es", "antes del sábado", None),
    ("es", "en Semana Santa", None),
    ("es", "el domingo hice la compra", None),
    ("ca", "divendres passat", None),
    ("ca", "dimecres passat", None),
    ("ca", "d'aquí a una hora i mitja", {"minutes": 90}),
    ("ca", "diumenge vaig fer la compra", None),
    ("en", "in an hour and a half", {"minutes": 90}),
    ("en", "on Sunday I did the shopping", None),
]

# Neighbours of the fix: the correct reading, or None when the model should decide.
# A tuple of readings means any of them is acceptable, but nothing else.
NEARBY: list[tuple[str, str, object]] = [
    # Spanish clock fractions
    ("es", "a las cinco y media", {"time": "05:30", "ask": "hour"}),
    ("es", "a las siete y media", {"time": "07:30"}),
    ("es", "a las ocho y cuarto", {"time": "08:15"}),
    ("es", "a las seis y cuarto", {"time": "06:15"}),
    ("es", "a las diez menos cuarto", {"time": "09:45"}),
    ("es", "a las doce menos cuarto", {"time": "11:45"}),
    ("es", "a las seis y media de la tarde", {"time": "18:30"}),
    ("es", "a las seis y media de la mañana", {"time": "06:30"}),
    ("es", "a las seis menos cuarto de la tarde", {"time": "17:45"}),
    ("es", "a las siete menos cuarto de la tarde", {"time": "18:45"}),
    ("es", "a las ocho y media de la noche", {"time": "20:30"}),
    ("es", "a las doce y media de la noche", {"time": "00:30"}),
    ("es", "a las doce menos cuarto de la noche", {"time": "23:45"}),
    ("es", "a las doce y media", {"time": "12:30"}),
    ("es", "a las 6 y media", {"time": "06:30"}),
    ("es", "a las 4 y media", {"time": "04:30", "ask": "hour"}),
    ("es", "la reunión es a las seis y media", {"time": "06:30"}),
    ("es", "pasado mañana a las seis y media", {"day": "2026-12-26", "time": "06:30"}),
    ("es", "a las seis y media y a las siete", None),
    ("es", "a las seis y media y cuarto", None),
    ("es", "a las 18:30 y media", ({"time": "18:30"}, None)),
    ("es", "seis y media", (None, {"time": "06:30"})),
    ("es", "a las diez de la noche", {"time": "22:00"}),
    ("es", "a las once y media", (None, {"time": "11:30"})),
    ("es", "en media hora", (None, {"minutes": 30})),
    # "and a half" after a length of time
    ("es", "dentro de una hora y media", {"minutes": 90}),
    ("es", "dentro de dos horas y media", {"minutes": 150}),
    ("es", "dentro de hora y media y media", None),
    ("en", "in two hours and a half", (None, {"minutes": 150})),
    ("en", "in an hour and a half and a half", None),
    ("en", "in a week and a half", None),
    ("es", "dentro de 10 minutos y media", {"minutes": 10}),
    ("en", "in 10 minutes and a half", {"minutes": 10}),
    ("ca", "d'aquí a 10 minuts i mitja", {"minutes": 10}),
    # "pasado" / "passat"
    ("es", "pasado mañana", {"day": "2026-12-26"}),
    ("es", "pasado mañana por la tarde", {"day": "2026-12-26"}),
    ("ca", "demà passat", {"day": "2026-12-26"}),
    ("ca", "demà passat a les 7", {"day": "2026-12-26", "time": "07:00"}),
    ("es", "el pasado viernes", None),
    ("es", "el viernes pasado a las 5", None),
    ("es", "quedamos el viernes pasado", None),
    ("es", "el viernes pasado por la tarde", None),
    ("ca", "dilluns passat", None),
    ("ca", "divendres passat al matí", None),
    ("es", "la semana pasada", None),
    ("en", "last Tuesday", None),
    # "del" after a guard word
    ("es", "un día antes del 15 de marzo", {"day": "2027-03-14"}),
    ("es", "antes del 15 de marzo", None),
    ("es", "después de lunes", None),
    ("es", "hasta el sábado", None),
    ("ca", "després del dilluns", None),
    ("ca", "abans del dissabte", None),
    ("ca", "després de dilluns", None),
    # Semana Santa
    ("es", "en semana", {"day": "2026-12-31"}),
    ("es", "dentro de una semana", {"day": "2026-12-31"}),
    ("es", "en semana santa nos vamos", None),
    ("es", "la semana santa", None),
    # stories in the past tense
    ("es", "el domingo fui al cine", None),
    ("es", "el lunes fue festivo", None),
    ("ca", "diumenge va venir la mare", None),
    ("ca", "el diumenge van tancar la botiga", None),
    ("en", "on Sunday I went shopping", None),
    ("en", "on Monday I was ill", None),
    ("en", "Friday was a holiday", None),
    ("en", "on Sunday we did the shopping", None),
    # not past: these keep their day
    ("es", "el martes va a llover", {"day": "2026-12-29"}),
    ("es", "el viernes viene Ana", {"day": "2026-12-25"}),
    ("es", "mañana va a llover", {"day": "2026-12-25"}),
    ("es", "el domingo que viene", {"day": "2026-12-27"}),
    ("ca", "divendres vaig al metge", {"day": "2026-12-25"}),
    ("ca", "demà vaig al metge", {"day": "2026-12-25"}),
    ("ca", "dilluns vaig a treballar", {"day": "2026-12-28"}),
    # Ukrainian definitions
    ("uk", "понеділок — це день тижня", None),
    ("uk", "середа - це канал", None),
    ("uk", "у середу — зустріч", {"day": "2026-12-30"}),
    ("uk", "в середу це зробити", {"day": "2026-12-30"}),
]

# Misses of D312 that D319 deals with: the phrase is still not read at all.
MISSES: list[tuple[str, str]] = [
    ("es", "a las once y media"),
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


@pytest.mark.parametrize(("lang", "phrase", "expect"), FIXED, ids=[f"{c[0]}-{c[1]}" for c in FIXED])
def test_a_wrong_value_of_d312_is_fixed(lang, phrase, expect):
    for form in _forms(lang, phrase):
        assert _matches(expect, _seen(when_words.read(form, NOW, lang))), form


@pytest.mark.parametrize(
    ("lang", "phrase", "expect"), NEARBY, ids=[f"{c[0]}-{c[1]}" for c in NEARBY]
)
def test_a_neighbour_is_right_or_left_to_the_model(lang, phrase, expect):
    options = expect if isinstance(expect, tuple) else (expect,)
    for form in _forms(lang, phrase):
        got = _seen(when_words.read(form, NOW, lang))
        assert any(_matches(option, got) for option in options), (form, got)


@pytest.mark.parametrize(("lang", "phrase"), MISSES, ids=[f"{c[0]}-{c[1]}" for c in MISSES])
def test_a_miss_of_d312_is_still_a_miss(lang, phrase):
    """Not a check of the right value: only that the rules still do not read the phrase."""
    assert when_words.read(phrase, NOW, lang) is None


@pytest.mark.parametrize(
    "text",
    ["", "y media " * 25, "a las seis " + "y media " * 20, "del " * 50, "pasado " * 28],
)
def test_hostile_text_never_raises(text):
    when_words.read(text[: when_words.MAX_CHARS], NOW, "es")
