# SPDX-License-Identifier: GPL-3.0-or-later
"""Short date questions with ISO dates, answered by ``date_math`` and not by the model.

iapc, 2026-12-20 (Qwen3 4B, ``calc-date``): with ``own`` the model got 25-26 of 30 date
questions right and without it 0; the weekday in four languages and "45 days after" in
Lithuanian were wrong. The plain forms are read here, in the ten main languages:

* the day of the week of a date ("What day of the week is 2027-03-14?"),
* the days between two dates,
* N days after / before a date.

The rules are strict like those of ``calc_words``: the message is short, has the ISO
date or dates and at most one other number, a question cue and one of the words below.
Anything else returns None and goes to the model as before.
"""

from __future__ import annotations

import re

from gloxi.calc_words import ASK, MAX_WORDS, _digits_for_words, _fold, _numbers, _stems
from gloxi.own.dates import DateError, date_math

_ISO = re.compile(r"(?<![\d-])\d{4}-\d{2}-\d{2}(?![\d-])")
# "Answer as YYYY-MM-DD." in any language: four letters, two, two.
_FORMAT = re.compile(r"[^\W\d_]{4}-[^\W\d_]{2}-[^\W\d_]{2}")
_TOKEN = re.compile(r"[^\W\d_]+")

WEEK = _stems(
    "тижня", "week", "semana", "tygodnia", "woche", "semaine", "settimana", "săptămânii",
    "týdnu", "savaitės",
)  # fmt: skip
BETWEEN = frozenset(
    _stems("між", "between", "entre", "między", "zwischen", "tra", "între", "mezi", "tarp")
)
DAYS = _stems("дн", "day", "día", "dni", "tage", "jour", "giorni", "zile", "dní", "dien")
AFTER = frozenset(_stems("після", "after", "después", "po", "nach", "après", "dopo", "după"))
BEFORE = frozenset(
    _stems(
        "до",
        "перед",
        "before",
        "antes",
        "przed",
        "vor",
        "avant",
        "prima",
        "înainte",
        "před",
        "prieš",
    )
)

DAYS_WORD = {
    "uk": "дн.", "en": "days", "es": "días", "pl": "dni", "de": "Tage", "fr": "jours",
    "it": "giorni", "ro": "zile", "cs": "dní", "lt": "d.",
}  # fmt: skip
WEEKDAYS = {
    "en": "Monday Tuesday Wednesday Thursday Friday Saturday Sunday",
    "uk": "понеділок вівторок середа четвер п'ятниця субота неділя",
    "es": "lunes martes miércoles jueves viernes sábado domingo",
    "pl": "poniedziałek wtorek środa czwartek piątek sobota niedziela",
    "de": "Montag Dienstag Mittwoch Donnerstag Freitag Samstag Sonntag",
    "fr": "lundi mardi mercredi jeudi vendredi samedi dimanche",
    "it": "lunedì martedì mercoledì giovedì venerdì sabato domenica",
    "ro": "luni marți miercuri joi vineri sâmbătă duminică",
    "cs": "pondělí úterý středa čtvrtek pátek sobota neděle",
    "lt": (
        "pirmadienis antradienis trečiadienis ketvirtadienis penktadienis šeštadienis"
        " sekmadienis"
    ),
}  # fmt: skip
_ENGLISH_DAYS = WEEKDAYS["en"].split()


def _valid(iso: str) -> bool:
    try:
        date_math(iso, "weekday")
    except DateError:
        return False
    return True


def answer(message: str, lang: str = "en") -> str | None:
    """The fixed answer for a plain date question, or None (the model then answers)."""
    from gloxi.calc_block import LABEL

    if not message or len(message) > 200:
        return None
    text = _digits_for_words(_fold(message))
    if text is None or "\n" in text or len(text.split()) > MAX_WORDS + 6:
        return None
    dates = _ISO.findall(text)
    if not 1 <= len(dates) <= 2 or not all(_valid(d) for d in dates):
        return None
    if "?" in text:
        head, _, tail = text.partition("?")
        if tail.strip() and not _FORMAT.search(tail):
            return None  # "... Write only the date." is an instruction the fixed line would ignore
    else:
        head = text
        if not text.lstrip("¿¡ ").startswith(ASK):
            return None
        later = re.split(r"(?<=[.!])\s+", text)[1:]
        if later and not _FORMAT.search(" ".join(later)):
            return None
    rest = _ISO.sub(" ", head)
    tokens = _TOKEN.findall(rest)
    nums = _numbers(rest)
    if nums is None or any(pct for _, pct in nums):
        return None
    label = LABEL.get(lang, LABEL["en"])
    days_word = DAYS_WORD.get(lang, DAYS_WORD["en"])
    if len(dates) == 1 and not nums and any(k in rest for k in WEEK):
        weekday = date_math(dates[0], "weekday")["weekday"]
        names = WEEKDAYS.get(lang, WEEKDAYS["en"]).split()
        shown = names[_ENGLISH_DAYS.index(weekday)]
        return f"{label}: {dates[0]} = {shown}"
    if len(dates) == 2 and not nums and BETWEEN & set(tokens):
        first, second = sorted(dates)
        days = date_math(first, "diff", other=second)["days"]
        return f"{label}: {first} → {second} = {days} {days_word}"
    if len(dates) == 1 and len(nums) == 1 and "." not in nums[0][0]:
        after, before = AFTER & set(tokens), BEFORE & set(tokens)
        if any(t.startswith(DAYS) for t in tokens) and bool(after) != bool(before):
            count = int(nums[0][0])
            op = "add" if after else "subtract"
            result = date_math(dates[0], op, days=count)["date"]
            sign = "+" if after else "-"
            return f"{label}: {dates[0]} {sign} {count} {days_word} = {result}"
    return None
