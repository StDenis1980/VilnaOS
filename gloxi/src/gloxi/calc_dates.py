# SPDX-License-Identifier: GPL-3.0-or-later
"""Short date questions with ISO dates, answered by ``date_math`` and not by the model.

iapc, 2026-12-20 (Qwen3 4B, ``calc-date``): with ``own`` the model got 25-26 of 30 date
questions right and without it 0; the weekday in four languages and "45 days after" in
Lithuanian were wrong. The plain forms are read here, in the ten main languages:

* the day of the week of a date ("What day of the week is 2027-03-14?"),
* the days between two dates,
* N days after / before a date,
* N days or weeks from today or ago ("Яка дата буде через 45 днів?"): the model took the
  right date from ``date_math`` and named the wrong weekday (KLX, 22.12.2026). Every word
  of such a message must be a known one, so a reminder "in 45 days" still goes to the model.

The rules are strict like those of ``calc_words``: the message is short, has the ISO
date or dates and at most one other number, a question cue and one of the words below.
Anything else returns None and goes to the model as before.
"""

from __future__ import annotations

import re
from datetime import date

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


def _words(*texts: str) -> frozenset[str]:
    return frozenset(_TOKEN.findall(_fold(" ".join(texts))))


# "In N days" and "N days ago": the words that give the direction from today.
LATER = _words("через in from dentro en za dans tra fra peste po")
EARLIER = _words("тому назад ago hace temu vor fa před prieš")
# Two words that are "ago" only as a phrase: "il y a 10 jours", "acum 10 zile".
_EARLIER_PHRASE = re.compile(r"(?<!\w)(?:il y a|acum(?= \d))(?!\w)")
# The unit right after the number.
IN_DAYS = _words(
    "день дні днів дня day days día días dzień dni tag tage tagen jour jours giorno giorni"
    " zi zile den dny dní dnů diena dienas dienų dienos"
)
IN_WEEKS = _words(
    "тиждень тижні тижнів week weeks semana semanas tydzień tygodnie tygodni woche wochen"
    " semaine semaines settimana settimane săptămână săptămâni týden týdny týdnů"
    " savaitė savaitės savaičių savaitę savaites"
)
# Besides the unit, one of these must be there: the question is about a date or a day.
ABOUT = _words(
    "дата дату число день date day fecha día data dzień datum tag wochentag jour giorno zi"
    " den diena dieną"
)
# Every other word of the message must be one of these.
FILLER_TODAY = (
    LATER
    | EARLIER
    | ABOUT
    | _words(
        "яка який яке буде була було тижня від сьогодні скажи мені будь ласка а",
        "what which will it be was is of the week now today on me tell please and",
        "qué que cuál será fue es el la semana a partir de hoy dime por favor y",
        "jaka jaki który będzie była jest to tygodnia od dzisiaj dziś powiedz mi proszę",
        "welches welcher welche ist war wird es sein ein haben wir heute ab sag mir bitte und",
        "quelle quel sera était est ce on serons nous aujourd hui dis moi s'il te plaît dans et",
        "che quale sarà era è il settimana da oggi dimmi per favore e",
        "ce care va fi este fost săptămânii azi spune mi te rog și",
        "jaké jaký bude bylo byl týdne ode dneška dnes řekni mi prosím",
        "kokia kuri bus buvo yra savaitės nuo šiandien pasakyk man prašau ir",
    )
)


def from_today(message: str, today: date, lang: str = "en") -> str | None:
    """The answer for "what date is it in N days" counted from ``today``, or None."""
    from gloxi.calc_block import LABEL

    if not message or len(message) > 200 or "\n" in message.strip():
        return None
    text = _digits_for_words(_fold(message.strip()))
    if text is None or len(text.split()) > MAX_WORDS:
        return None
    text, phrased = _EARLIER_PHRASE.subn(" ", text)
    found = re.findall(r"(?<![\w.,:/-])(\d{1,4})\s+(?:de\s+)?([^\W\d_]+)", text)
    if len(found) != 1 or len(re.findall(r"\d", text)) != len(found[0][0]):
        return None
    number, unit = found[0]
    if unit not in IN_DAYS | IN_WEEKS:
        return None
    rest = _TOKEN.findall(text)
    rest.remove(unit)
    said = set(rest)
    later, earlier = bool(said & LATER), bool(said & EARLIER) or bool(phrased)
    if later == earlier or said - FILLER_TODAY or not said & ABOUT:
        return None
    count = int(number) * (7 if unit in IN_WEEKS else 1)
    result = date_math(today.isoformat(), "subtract" if earlier else "add", days=count)
    names = WEEKDAYS.get(lang, WEEKDAYS["en"]).split()
    weekday = names[_ENGLISH_DAYS.index(result["weekday"])]
    label = LABEL.get(lang, LABEL["en"])
    days_word = DAYS_WORD.get(lang, DAYS_WORD["en"])
    sign = "-" if earlier else "+"
    return f"{label}: {today.isoformat()} {sign} {count} {days_word} = {result['date']} ({weekday})"
