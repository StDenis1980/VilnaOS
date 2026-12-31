# SPDX-License-Identifier: GPL-3.0-or-later
"""D349: remaining strict xfails in the D312/D318/D319/D320 date and number suites.

On ``main`` (after Wave 19, #1068):

* ``test_d318_wrong_values.py``, ``test_d319_misses.py`` and ``test_numbers_d320.py``
  already have zero strict xfails; ``own/when.py`` and ``numbers.py`` have zero xfails;
* ``test_dates_d312.py`` has 8 strict xfail entries (16 parametrized cases):
  - 1 genuine miss: Spanish ``"a las once y media"`` (blocked by a pre-merge lookahead
    in ``_d319_spoken`` that is no longer needed now that D318 clock fractions are in);
  - 7 spoken 06:30 / 06:15 phrases in uk, ca and en where ``when_words.read`` already
    reads the day and time and sets ``ask="hour"`` ("06:30 or 18:30?"), matching the
    documented 1..6 ambiguity policy and ``test_d319_misses.py``.

This file checks:

1. Spanish ``"a las once"`` with the supported clock fractions (``y media``, ``y cuarto``,
   ``menos cuarto``), parts of the day, and dates;
2. Unsupported Spanish minute tails (``y diez``, ``menos cinco``, ``menos media``,
   ``y pico``, ``y algo``) are left to the model (``None``) rather than silently dropping
   the minutes;
3. Valid neighbours after ``"a las once"`` / ``"a las 11"`` keep working;
4. All 7 spoken 06:30 / 06:15 phrases keep ``ask="hour"`` when bare and drop it when a
   part of the day is given;
5. Hostile repeated inputs never raise.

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

# Spanish "a las once" with clock fractions (cleared by the D349 diff).
ONCE_FRACTIONS: list[tuple[str, dict]] = [
    ("a las once y media", {"time": "11:30"}),
    ("a las once y cuarto", {"time": "11:15"}),
    ("a las once menos cuarto", {"time": "10:45"}),
    ("a las once y media de la noche", {"time": "23:30"}),
    ("a las once y media de la mañana", {"time": "11:30"}),
    ("a las once y cuarto de la noche", {"time": "23:15"}),
    ("a las once menos cuarto de la noche", {"time": "22:45"}),
    ("mañana a las once y media", {"day": "2026-12-25", "time": "11:30"}),
    ("el 15 de marzo a las once y cuarto", {"day": "2027-03-15", "time": "11:15"}),
]

# Unsupported Spanish minute tails: must be left to the model (None), never drop minutes.
UNSUPPORTED_ES_TAILS: list[str] = [
    "a las once y diez",
    "a las once menos diez",
    "a las once y cinco",
    "a las once menos cinco",
    "a las once y veinte",
    "a las once menos veinte",
    "a las once y veinticinco",
    "a las once menos media",
    "a las once y once",
    "a las once y pico",
    "a las once y algo",
    "a las 11 y diez",
    "a las 11 menos cinco",
    "a las 11 y 20",
    "a las 11 y pico",
    "a las 11 y algo",
    "a las seis y diez",
    "a las siete menos cinco",
    "a las once y media y cuarto",
    "a las once menos cuarto y media",
]

# Valid Spanish neighbours that must keep their reading.
VALID_ES_NEIGHBOURS: list[tuple[str, dict]] = [
    ("a las once", {"time": "11:00"}),
    ("a las once de la noche", {"time": "23:00"}),
    ("a las once de la mañana", {"time": "11:00"}),
    ("a las once en punto", {"time": "11:00"}),
    ("a las once y te llamo", {"time": "11:00"}),
    ("a las 11 y te llamo", {"time": "11:00"}),
    ("a las once y mañana", {"day": "2026-12-25", "time": "11:00"}),
]

# The 7 spoken 06:30 / 06:15 phrases kept as strict xfails in test_dates_d312.py:
# ambiguous without a part of the day (must ask "06:30 or 18:30?"), resolved with one.
AMBIGUOUS_SIX: list[tuple[str, str, dict]] = [
    ("uk", "о пів на сьому", {"time": "06:30", "ask": "hour"}),
    ("uk", "чверть на сьому", {"time": "06:15", "ask": "hour"}),
    ("uk", "завтра о пів на сьому", {"day": "2026-12-25", "time": "06:30", "ask": "hour"}),
    ("ca", "dos quarts de set", {"time": "06:30", "ask": "hour"}),
    ("ca", "demà a dos quarts de set", {"day": "2026-12-25", "time": "06:30", "ask": "hour"}),
    ("en", "half past six", {"time": "06:30", "ask": "hour"}),
    ("en", "tomorrow at half past six", {"day": "2026-12-25", "time": "06:30", "ask": "hour"}),
]

DISAMBIGUATED_SIX: list[tuple[str, str, dict]] = [
    ("uk", "о пів на сьому ранку", {"time": "06:30"}),
    ("uk", "о пів на сьому вечора", {"time": "18:30"}),
    ("uk", "чверть на сьому ранку", {"time": "06:15"}),
    ("uk", "чверть на сьому вечора", {"time": "18:15"}),
    ("uk", "завтра о пів на сьому вечора", {"day": "2026-12-25", "time": "18:30"}),
    ("ca", "dos quarts de set del matí", {"time": "06:30"}),
    ("ca", "dos quarts de set de la tarda", {"time": "18:30"}),
    ("en", "half past six in the morning", {"time": "06:30"}),
    ("en", "half past six in the evening", {"time": "18:30"}),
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


@pytest.mark.parametrize(("phrase", "expect"), ONCE_FRACTIONS, ids=[c[0] for c in ONCE_FRACTIONS])
def test_spanish_once_with_clock_fraction_is_read(phrase, expect):
    for form in _forms("es", phrase):
        got = _seen(when_words.read(form, NOW, "es"))
        assert _matches(expect, got), (form, got)


@pytest.mark.parametrize("phrase", UNSUPPORTED_ES_TAILS, ids=UNSUPPORTED_ES_TAILS)
def test_unsupported_spanish_minute_tail_is_left_to_model(phrase):
    for form in _forms("es", phrase):
        got = _seen(when_words.read(form, NOW, "es"))
        assert got is None, (form, got)


@pytest.mark.parametrize(
    ("phrase", "expect"), VALID_ES_NEIGHBOURS, ids=[c[0] for c in VALID_ES_NEIGHBOURS]
)
def test_valid_spanish_once_neighbour_keeps_its_reading(phrase, expect):
    for form in _forms("es", phrase):
        got = _seen(when_words.read(form, NOW, "es"))
        assert _matches(expect, got), (form, got)


@pytest.mark.parametrize(
    ("lang", "phrase", "expect"), AMBIGUOUS_SIX, ids=[f"{c[0]}-{c[1]}" for c in AMBIGUOUS_SIX]
)
def test_spoken_six_thirty_and_six_fifteen_ask_about_hour(lang, phrase, expect):
    for form in _forms(lang, phrase):
        got = _seen(when_words.read(form, NOW, lang))
        assert _matches(expect, got), (form, got)


@pytest.mark.parametrize(
    ("lang", "phrase", "expect"),
    DISAMBIGUATED_SIX,
    ids=[f"{c[0]}-{c[1]}" for c in DISAMBIGUATED_SIX],
)
def test_spoken_six_with_part_of_day_does_not_ask(lang, phrase, expect):
    for form in _forms(lang, phrase):
        got = _seen(when_words.read(form, NOW, lang))
        assert _matches(expect, got), (form, got)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "a las once y media " * 12,
        "a las once menos cinco " * 10,
        "a las once " + "y diez " * 25,
        "a las 11 " + "y pico " * 25,
    ],
)
def test_hostile_spanish_clock_input_never_raises(text):
    when_words.read(text[: when_words.MAX_CHARS], NOW, "es")
