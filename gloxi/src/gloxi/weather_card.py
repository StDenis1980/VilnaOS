# SPDX-License-Identifier: GPL-3.0-or-later
"""The data of Gloxi's weather card, and the day a weather question asks about.

The side panel draws the card (shell-extension/.../weatherCard.js): the conditions on the
front, the days on the back with the asked day in the middle. Every number comes from the
forecast program; the model writes none of them.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

from gloxi.calc_dates import MONTHS, WEEKDAYS
from gloxi.calc_words import _fold

# Days Open-Meteo forecasts, today included.
DAYS = 16

_WEEKDAY = {_fold(w): i for names in WEEKDAYS.values() for i, w in enumerate(names.split())}
# Ukrainian "в неділю", "у п'ятницю".
_WEEKDAY.update(
    {_fold(w): i for w, i in (("середу", 2), ("п'ятницю", 4), ("суботу", 5), ("неділю", 6))}
)
_WORD = re.compile(r"[^\W\d_]+(?:['’ʼ][^\W\d_]+)*")
# "27 грудня", "27th of December", "december 27"; "27-го", "on the 27th".
_DAY_MONTH = re.compile(
    r"(?<![\d.:-])(\d{1,2})(?:-?(?:го|е|st|nd|rd|th)\b|\.)?\s+(?:of\s+|de\s+)?([^\W\d_]+)"
)
_MONTH_DAY = re.compile(r"\b([^\W\d_]+)\s+(\d{1,2})(?![\d.:-])")
_ORDINAL = re.compile(r"(?<![\d.:-])(\d{1,2})(?:-?го\b|(?:st|nd|rd|th)\b)")
# "На вихідних" is the coming Saturday, "через тиждень" the day a week from now.
_WEEKEND = re.compile(r"\b(?:вихідн\w*|weekend)\b")
_IN_A_WEEK = re.compile(r"\b(?:через тиждень|in a week|in one week)\b")
_WEEK = re.compile(r"\b(?:тиждень|тижні|тижня|week)\b")


def week_named(message: str) -> bool:
    """A whole week, not one day of it: "а на наступному тижні?"."""
    low = message.lower()
    return bool(_WEEK.search(low)) and not _IN_A_WEEK.search(low)


# What may stand beside the day in a follow-up with no "and": "в суботу?", "on the 27th?".
_BESIDE_WORDS = (
    "на в у через о on the of next this in one a наступному наступний наступного цьому цей "
    "тиждень тижні тижня week вихідні вихідних вихідними weekend завтра післязавтра сьогодні "
    "today tomorrow day after"
)
_BESIDE = frozenset(_fold(w) for w in _BESIDE_WORDS.split())
_TOKEN = re.compile(r"\d+(?:-?(?:го|е|st|nd|rd|th))?|[^\W\d_]+(?:['’ʼ-][^\W\d_]+)*")


def only_a_day(message: str) -> bool:
    """Whether the message is a day and nothing else: "Купити молоко завтра" is not."""
    words = [_fold(w) for w in _TOKEN.findall(message.lower())]
    return bool(words) and all(
        w[0].isdigit() or w in _BESIDE or w in MONTHS or w in _WEEKDAY for w in words
    )


def _date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _named(text: str, today: date) -> date | None:
    for pattern, day_at, month_at in ((_DAY_MONTH, 1, 2), (_MONTH_DAY, 2, 1)):
        for found in pattern.finditer(text):
            month = MONTHS.get(found.group(month_at))
            if month:
                year = today.year if month >= today.month else today.year + 1
                return _date(year, month, int(found.group(day_at)))
    ordinal = _ORDINAL.search(text)
    if ordinal:
        day = int(ordinal.group(1))
        for month_start in (
            today.replace(day=1),
            (today.replace(day=28) + timedelta(days=4)).replace(day=1),
        ):
            found = _date(month_start.year, month_start.month, day)
            if found and found >= today:
                return found
    for word in _WORD.findall(text):
        weekday = _WEEKDAY.get(word)
        if weekday is not None:
            return today + timedelta(days=(weekday - today.weekday()) % 7)
    return None


def named_day(message: str, today: date) -> date | None:
    """The date or weekday the message names, whether or not the forecast reaches it."""
    low = message.lower()
    if _IN_A_WEEK.search(low):
        return today + timedelta(days=7)
    if _WEEKEND.search(low):
        saturday = today + timedelta(days=(5 - today.weekday()) % 7)
        return today if today.weekday() == 6 else saturday
    return _named(_fold(message), today)


def days_until(message: str, today: date) -> int:
    """Days from today to the date or weekday the message names, within the forecast; or 0."""
    found = named_day(message, today)
    if found is None:
        return 0
    ahead = (found - today).days
    return ahead if 0 < ahead < DAYS else 0


def _number(value: Any) -> float | None:
    return value if isinstance(value, int | float) and not isinstance(value, bool) else None


def card(result: dict[str, Any], place: str, ahead: int) -> dict[str, Any] | None:
    """The card for a forecast answer; None when it has too little to show.

    ``ahead`` is the asked day (0: today, with the conditions now).
    """
    days = [d for d in result.get("days") or [] if isinstance(d, dict)][:DAYS]
    if ahead >= len(days):
        return None
    listed = []
    for day in days:
        high, low = _number(day.get("temperature_max_c")), _number(day.get("temperature_min_c"))
        code = _number(day.get("weather_code"))
        if high is None or low is None or code is None:
            return None
        listed.append(
            {
                "date": str(day.get("date") or "")[:10],
                "code": int(code),
                "high": round(high),
                "low": round(low),
                "rain": _number(day.get("rain_chance_percent")),
            }
        )
    asked = days[ahead]
    if ahead:
        now = {
            "temp": asked.get("temperature_max_c"),
            "code": asked.get("weather_code"),
            "feels": asked.get("feels_like_max_c"),
            "wind": asked.get("wind_kmh"),
            "precip": asked.get("precipitation_mm"),
        }
        source = asked
    else:
        source = result.get("current")
        if not isinstance(source, dict):
            return None
        now = {
            "temp": source.get("temperature_c"),
            "code": source.get("weather_code"),
            "feels": source.get("feels_like_c"),
            "wind": source.get("wind_kmh"),
            "precip": source.get("precipitation_mm"),
        }
    now.update(
        humidity=source.get("humidity_percent"),
        gusts=source.get("gusts_kmh"),
        windDirection=source.get("wind_direction"),
    )
    if _number(now["temp"]) is None or _number(now["code"]) is None:
        return None
    for key in ("temp", "feels", "wind", "gusts", "humidity", "windDirection"):
        value = _number(now[key])
        now[key] = None if value is None else round(value)
    now.update(
        code=int(now["code"]),
        day=bool(ahead or source.get("is_day", 1)),
        high=listed[ahead]["high"],
        low=listed[ahead]["low"],
    )
    return {
        "place": place,
        "date": listed[ahead]["date"] if ahead else None,
        "now": now,
        "days": listed,
    }
