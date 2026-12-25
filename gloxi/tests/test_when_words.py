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


@pytest.mark.parametrize(
    ("lang", "text", "every", "day"),
    [  # now is Thursday 24.12.2026, 10:00
        ("uk", "щопонеділка о 9", "weekly", "2026-12-28"),
        ("uk", "по понеділках о 9", "weekly", "2026-12-28"),
        ("en", "on Mondays at 9", "weekly", "2026-12-28"),
        ("en", "every week, on Monday at 9", "weekly", "2026-12-28"),
        ("en", "every week at 18:00", "weekly", "2026-12-24"),
        ("en", "every two weeks on Friday at 9", "fortnightly", "2026-12-25"),
        ("uk", "кожні два тижні в п'ятницю о 9", "fortnightly", "2026-12-25"),
        ("de", "montags um 9 Uhr", "weekly", "2026-12-28"),
        ("es", "los lunes a las 9", "weekly", "2026-12-28"),
        ("fr", "tous les lundis à 9 heures", "weekly", "2026-12-28"),
        ("eu", "astelehenero 9etan", "weekly", "2026-12-28"),
        ("en", "on the 5th of every month at 9", "monthly", "2027-01-05"),
        ("uk", "щомісяця 31-го о 9", "monthly", "2026-12-31"),
        ("es", "el día 1 de cada mes a las 9", "monthly", "2027-01-01"),
        ("cs", "každý měsíc 5. v 9", "monthly", "2027-01-05"),
        ("en", "every month on the 5th, pay the 2 bills", "monthly", "2027-01-05"),
        ("en", "every year on 5 March", "yearly", "2027-03-05"),
    ],
)
def test_a_repeat_with_a_certain_first_day_can_be_set(lang, text, every, day):
    found = when_words.read(text, NOW, lang)
    assert found and (found.every, str(found.day), found.ask) == (every, day, "")


@pytest.mark.parametrize(
    ("lang", "text", "need"),
    [
        ("en", "every Monday and Wednesday at 9", ""),
        ("uk", "щопонеділка і щосереди о 9", ""),
        ("en", "every 3 weeks at 9", ""),
        ("en", "every 2 months at 9", ""),
        ("en", "the last Friday of every month", ""),
        ("en", "every month at 9", "month_day"),
        ("en", "every year at 9", "year_date"),
        ("en", "every Monday in 2 weeks", ""),
        ("uk", "щопонеділка через 2 тижні", ""),
        ("en", "every month in 2 weeks on the 5th", ""),
        ("en", "every Monday at 9 until March", "no_end"),
        ("en", "every day at 9 until 5 March", "no_end"),
        ("en", "every month for 3 months on the 5th", "no_end"),
        ("uk", "щопонеділка о 9 до березня", "no_end"),
        ("uk", "щодня о 9 протягом 2 тижнів", "no_end"),
        ("de", "jeden Montag um 9 Uhr bis März", "no_end"),
        ("es", "cada lunes a las 9, 5 veces", "no_end"),
        ("en", "every week for the next month", "no_end"),
        ("en", "every Monday at 9 for a month", "no_end"),
        ("uk", "щопонеділка протягом місяця", "no_end"),
        ("de", "jeden Montag um 9 Uhr bis Ende Mai", "no_end"),
        ("es", "cada lunes a las 9 hasta el 5 de marzo", "no_end"),
        ("cs", "každý měsíc v 9.", "month_day"),
    ],
)
def test_a_repeat_that_is_not_certain_is_not_set(lang, text, need):
    found = when_words.read(text, NOW, lang)
    assert found and found.rrule and not (found.repeat or found.every)
    assert found.need == need


def test_a_word_for_until_that_names_no_end_leaves_the_repeat():
    found = when_words.read("щопонеділка о 9 подзвонити до банку", NOW, "uk")
    assert found and found.every == "weekly"


@pytest.mark.parametrize(
    ("lang", "text"),
    [  # a number in what to remind of is no end of the repeat
        ("uk", "щодня о 9 нагадуй пити по 2 таблетки"),
        ("uk", "щодня нагадуй пити по 1 таблетці о 8"),
        ("uk", "щодня о 8 віджатися по 20 разів"),
        ("uk", "щодня о 9 пити воду протягом дня"),
        ("en", "every day at 9 remind me to drink up to 2 litres of water"),
        ("en", "every day at 8 do 10 push-ups 3 times"),
        ("pl", "codziennie o 9 przypomnij wypić do 2 litrów wody"),
        ("es", "cada día a las 9 beber hasta 2 litros de agua"),
        ("de", "jeden Tag um 9 Uhr bis zu 2 Liter trinken"),
    ],
)
def test_a_number_in_the_task_leaves_the_daily_repeat(lang, text):
    found = when_words.read(text, NOW, lang)
    assert found and (found.repeat, found.need) == ("daily", "")
