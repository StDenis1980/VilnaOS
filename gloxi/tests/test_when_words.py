# SPDX-License-Identifier: GPL-3.0-or-later
"""The date phrases of ``data/when_phrases.json`` against the rules of ``gloxi.when_words``.

Each case has the number of its phrase type in the G153 list of 200, a language, the
phrase and what the rules must read from it; ``null`` means the rules must leave it to
the model. The phrases are written from grammar, not checked by native speakers.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

from gloxi import when_say, when_words

DATA = json.loads(
    (Path(__file__).parent / "data" / "when_phrases.json").read_text(encoding="utf-8")
)
NOW = datetime.fromisoformat(DATA["now"])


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
    }
    return {k: v for k, v in seen.items() if v not in ("", None)}


@pytest.mark.parametrize(
    "case", DATA["cases"], ids=lambda c: f"{c['lang']}-{c['type']}-{c['text']}"
)
def test_phrase(case):
    assert _seen(when_words.read(case["text"], NOW, case["lang"])) == case["expect"]


@pytest.mark.parametrize(
    "case", DATA["cases"], ids=lambda c: f"{c['lang']}-{c['type']}-{c['text']}"
)
def test_the_reply_language_never_brings_a_different_day(case):
    """The secretary may take the message for another language: then less, never else."""
    found = when_words.read(case["text"], NOW, "en")
    if found and found.day and not found.ask and case["expect"] and "day" in case["expect"]:
        assert found.day.isoformat() == case["expect"]["day"]


def test_every_language_of_the_secretary_has_its_words_and_sentences():
    from gloxi import secretary

    assert {k.split("@")[0] for k in secretary.SAY} <= set(when_words._data()) == set(when_say.SAY)


def test_a_weekday_said_on_that_day_is_today_only_while_its_time_is_ahead():
    later = when_words.read("Thursday at 18:00", NOW, "en")
    passed = when_words.read("Thursday at 09:00", NOW, "en")
    assert later and passed
    assert later.day == NOW.date()
    assert (passed.day - NOW.date()).days == 7


@pytest.mark.parametrize(
    "text",
    [
        "",
        "1" * 5000,
        "в " * 90 + "9",
        "in 99999 days",
        "in 9999 months",
        "99.99.9999",
        "tomorrow " * 20,
        "\x00 \u202e tomorrow",
    ],
)
def test_hostile_text_never_raises(text):
    when_words.read(text, NOW, "en")
