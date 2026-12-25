# SPDX-License-Identifier: GPL-3.0-or-later
"""The day, time and repeat a message names, computed by rules and not by the model.

The model is weak at calendar arithmetic (G153; KLX 22.12.2026: the right date with the
wrong weekday). The secretary still asks the model what to remind of or what the event is,
and takes *when* from here whenever these rules can read it. The words of 14 languages are
in ``data/when_words.toml``.

The rules are strict, because a wrong date is worse than the model's guess:

* one day only; "Tuesday and Thursday", "before Friday", "not on Monday" are left alone;
* a form that can be read two ways is asked about (``ask``), never guessed;
* what is not understood stays ``None`` and the model's answer is used as before.

Policy for the ambiguous forms:

* a weekday, also with "next", is the nearest one still to come; said on that very day it is
  today when the time is still ahead, else in a week. "... next week" is in the next ISO week
  (weeks start on Monday);
* numeric dates are day, month, year; in English both orders exist, so "03/04" is asked about;
* German "in 8 Tagen" is asked about: a week or eight days;
* an hour from 1 to 6 with no part of the day ("at 3") is asked about: night or afternoon.
  Written as "03:00", and every other hour, it is read on the 24-hour clock;
* the reply always shows the computed date with its weekday.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from functools import cache
from pathlib import Path

from gloxi.calc_words import _digits_for_words, _fold
from gloxi.own.dates import DateError, date_math
from gloxi.when_say import SAY

MAX_CHARS = 200
MAX_MINUTES = 7 * 24 * 60
_UNITS = ("minute", "hour", "day", "week", "month")
REPEATS = ("daily", "weekdays", "weekends", "weekly", "fortnightly", "monthly", "yearly")
_BYDAY = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")


@dataclass(frozen=True)
class When:
    """What the message says about time. Unsaid parts are ``None`` or empty.

    ``ask`` names why the person has to say it again: "which" (two readings), "hour" (night or
    afternoon),
    "weekday" (the weekday is not that of the date), "invalid" (no such day) or "past".
    ``repeat`` is "daily", "weekdays" or "weekends"; any other repeat is only in ``rrule``.
    ``every`` is "weekly", "fortnightly", "monthly" or "yearly" when such a repeat is clear
    enough to set as a reminder, and ``day`` is then its first day. ``need`` is what was not
    said for it: "month_day" or "year_date"; "no_end" when the repeat was given an end, which
    no reminder has.
    """

    day: date | None = None
    clock: time | None = None
    minutes: int | None = None
    repeat: str = ""
    rrule: str = ""
    ask: str = ""
    candidates: tuple[date, ...] = ()
    every: str = ""
    need: str = ""


@cache
def _data() -> dict[str, dict]:
    path = Path(__file__).parent / "data" / "when_words.toml"
    return tomllib.loads(path.read_text(encoding="utf-8"))


@cache
def _words(lang: str, key: str) -> str:
    """The fragment for ``key``, folded; "(?!)" (never matches) when the language has none."""
    value = _data()[lang].get(key, "")
    return f"(?:{_fold_pattern(value)})" if value else "(?!)"


@cache
def _list(lang: str, key: str) -> tuple[str, ...]:
    return tuple(f"(?:{_fold_pattern(v)})" for v in _data()[lang][key])


def _fold_pattern(pattern: str) -> str:
    # Folding lowers case, which would turn \W into \w: the data uses only lower-case escapes.
    return _fold(pattern)


def _bounded(fragment: str) -> str:
    return rf"(?<![\w'])(?:{fragment})(?![\w])"


class _Text:
    """The folded message; a matched expression is blanked so it is not read twice."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.used = 0

    def take(self, pattern: str) -> list[re.Match[str]]:
        found = list(re.finditer(pattern, self.text))
        for match in found:
            start, end = match.span()
            self.used += end - start
            self.text = self.text[:start] + " " * (end - start) + self.text[end:]
        return found


@dataclass
class _Reading:
    when: When | None
    used: int
    unsure: bool = False


def _add(today: date, unit: str, count: int) -> date | None:
    fields = {"day": "days", "week": "weeks", "month": "months"}
    try:
        result = date_math(
            today.isoformat(), "add" if count >= 0 else "subtract", **{fields[unit]: abs(count)}
        )
    except DateError:
        return None
    return date.fromisoformat(result["date"])


def _make(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _next_of(today: date, month: int, day: int) -> date | None:
    for year in range(today.year, today.year + 9):  # 29 February may be years away
        found = _make(year, month, day)
        if found and found >= today:
            return found
    return None


def _count(lang: str, raw: str | None) -> int:
    if raw is None or re.fullmatch(_words(lang, "one"), raw.strip()):
        return 1
    return int(raw)


def _number_of(lang: str) -> str:
    return rf"(?:(\d{{1,4}}|{_words(lang, 'one')})\s+)"


def _offset(lang: str, text: _Text) -> tuple[str, int] | None:
    """ "N units before": the unit and N, taken out of the text."""
    data = _data()[lang]
    if "off_post" not in data:
        return None
    pre = rf"{_words(lang, 'off_pre')}\s+" if "off_pre" in data else ""
    for unit, words in zip(_UNITS[2:], _list(lang, "units")[2:], strict=True):
        pattern = rf"(?<!\w){pre}{_number_of(lang)}?{words}\s+{_words(lang, 'off_post')}(?!\w)"
        found = text.take(pattern)
        if found:
            return unit, _count(lang, found[0].group(1))
    return None


def _offsets_in(lang: str, text: _Text, today: date) -> tuple[list[int], list[date], bool]:
    """ "In N units" and its likes: minutes, days, and whether something went wrong."""
    data = _data()[lang]
    minutes: list[int] = []
    days: list[date] = []
    bad = False
    for unit, words in zip(_UNITS, _list(lang, "units"), strict=True):
        if "in_pre" in data:
            pattern = rf"(?<!\w){_words(lang, 'in_pre')}\s+{_number_of(lang)}?{words}(?!\w)"
        else:
            pattern = (
                rf"(?<![\w.])(\d{{1,4}}|{_words(lang, 'one')})\s+{words}\s+"
                rf"{_words(lang, 'in_post')}(?!\w)"
            )
        for match in text.take(pattern):
            count = _count(lang, match.group(1))
            if unit in ("minute", "hour"):
                total = count * (60 if unit == "hour" else 1)
                if 0 < total <= MAX_MINUTES:
                    minutes.append(total)
                else:
                    bad = True
            else:
                found = _add(today, unit, count)
                if found and count > 0:
                    days.append(found)
                else:
                    bad = True
    return minutes, days, bad


def _week_or(lang: str, folded: str, today: date) -> tuple[date, ...]:
    """The two readings of German "in 8 Tagen", or nothing."""
    count = _data()[lang].get("week_or")
    if not count:
        return ()
    day_words = _list(lang, "units")[2]
    if not re.search(rf"(?<!\w){_words(lang, 'in_pre')}\s+{count}\s+{day_words}(?!\w)", folded):
        return ()
    week, days = (_add(today, "day", n) for n in (count - 1, count))
    return (week, days) if week and days else ()


def _calendar_dates(
    lang: str, text: _Text, today: date
) -> tuple[list[date], str, tuple[date, ...]]:
    """ISO, numeric and "day month" dates; then why to ask and between what."""
    days: list[date] = []
    ask = ""
    candidates: tuple[date, ...] = ()

    for match in text.take(r"(?<![\d.-])(\d{4})-(\d{2})-(\d{2})(?![\d-])"):
        found = _make(*(int(g) for g in match.groups()))
        if found:
            days.append(found)
        else:
            ask = "invalid"

    month_first = bool(_data()[lang].get("month_first"))
    for number, name in enumerate(_list(lang, "months"), 1):
        if month_first:
            pattern = rf"(?<!\w){name}\s+(\d{{1,2}})(?:ean|an|a)?(?!\w)(?:\s+(\d{{4}}))?"
        else:
            suffix = r"(?:st|nd|rd|th|-?го|\.|º)?"
            between = rf"(?:\s+{_words(lang, 'day_pre')}\s*|\s*)"
            pattern = (
                rf"(?<![\d.:])(\d{{1,2}}){suffix}(?:\s+{_words(lang, 'day_post')})?{between}"
                rf"(?<![^\W\d_]){name}(?!\w)(?:\s+(?:{_words(lang, 'day_pre')}\s*)?(\d{{4}}))?"
            )
        matches = [(m, 1, 2) for m in text.take(pattern)]
        if lang in ("en", "lt"):  # "March 15", "kovo 15"
            other = (
                rf"(?<!\w){name}\s+(\d{{1,2}})(?:st|nd|rd|th)?(?![\w:])"
                rf"(?:,?\s+(\d{{4}}))?(?:\s+{_words(lang, 'day_post')})?"
            )
            matches += [(m, 1, 2) for m in text.take(other)]
        for match, day_at, year_at in matches:
            day_of, year = int(match.group(day_at)), match.group(year_at)
            found = _make(int(year), number, day_of) if year else _next_of(today, number, day_of)
            if found:
                days.append(found)
            else:
                ask = "invalid"

    numeric = r"(?<![\d.:/-])(\d{1,2})([./])(\d{1,2})(?:\2(\d{4}|\d{2}))?(?![\d]|[./:]\d)"
    for match in list(re.finditer(numeric, text.text)):
        first, sep, second, year = match.groups()
        first, second = int(first), int(second)
        # "14.30" after "at" or before "uhr" is a time.
        before = text.text[: match.start()].rstrip()
        after = text.text[match.end() :].lstrip()
        clock_like = (
            sep == "."
            and year is None
            and (
                second > 12
                or re.search(rf"(?<!\w){_words(lang, 'at')}$", before)
                or re.match(rf"{_words(lang, 'hour_post')}(?!\w)", after)
            )
        )
        # "3.5 kg" and "1/2 cup" are amounts: without a year the month has two digits
        # ("15.03"), or the German way ends with a dot ("15.3.").
        amount = (
            year is None
            and len(match.group(3)) == 1
            and not (sep == "." and text.text[match.end() :].startswith("."))
        )
        if clock_like or amount:
            continue
        full_year = None if year is None else int(year) + (2000 if len(year) == 2 else 0)

        def build(day_of: int, month: int, known: int | None = full_year) -> date | None:
            return _make(known, month, day_of) if known else _next_of(today, month, day_of)

        found = build(first, second)
        swapped = build(second, first) if lang == "en" else None
        if found and swapped and found != swapped:
            ask, candidates = "which", (found, swapped)
        elif found or swapped:
            days.append(found or swapped)  # type: ignore[arg-type]
        else:
            ask = "invalid"
        start, end = match.span()
        text.used += end - start
        text.text = text.text[:start] + " " * (end - start) + text.text[end:]
    return days, ask, candidates


def _repeat(lang: str, text: _Text) -> tuple[str, str, int | None]:
    """The repeat named: what the reminders know, the RRULE, and the weekday it is on."""
    for key, repeat, rrule in (
        ("weekdays_repeat", "weekdays", "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR"),
        ("weekends_repeat", "weekends", "FREQ=WEEKLY;BYDAY=SA,SU"),
    ):
        if text.take(_bounded(_words(lang, key))):
            return repeat, rrule, None

    # "every N weeks": two weeks can be set, any other N cannot.
    number = rf"(?<!\w){_words(lang, 'every_n')}\s+(\d{{1,3}})\s+"
    for unit, words in zip(_UNITS, _list(lang, "units"), strict=True):
        for match in text.take(rf"{number}{words}(?!\w)"):
            count = int(match.group(1))
            if unit == "week" and count == 2:
                return "", "FREQ=WEEKLY;INTERVAL=2", None
            return "", "FREQ=OTHER", None

    named: list[tuple[int, str]] = []
    for index, name in enumerate(_list(lang, "weekdays")):
        for key, interval in (("other", ";INTERVAL=2"), ("every", "")):
            if not _data()[lang].get(key):
                continue
            # "що" is joined to its word in Ukrainian: "щовівторка".
            joint = r"\s*" if lang == "uk" else r"\s+"
            if text.take(rf"(?<!\w){_words(lang, key)}{joint}{name}(?!\w)"):
                named.append((index, interval))
    # "on Mondays", "tous les lundis": a form of the day that says "every" by itself.
    if _data()[lang].get("every_forms"):
        for index, name in enumerate(_list(lang, "every_forms")):
            if text.take(_bounded(name)):
                named.append((index, ""))
    if len({index for index, _ in named}) > 1:
        return "", "FREQ=OTHER", None
    if named:
        index, interval = named[0]
        text.take(_bounded(_words(lang, "weekly")))  # "every week, every Monday"
        return "", f"FREQ=WEEKLY{interval};BYDAY={_BYDAY[index]}", index

    for key, rrule in (
        ("daily", "FREQ=DAILY"),
        ("monthly", "FREQ=MONTHLY"),
        ("yearly", "FREQ=YEARLY"),
        ("weekly", "FREQ=WEEKLY"),
    ):
        if text.take(_bounded(_words(lang, key))):
            return ("daily" if key == "daily" else ""), rrule, None
    return "", "", None


def _month_days(lang: str, text: _Text) -> set[int]:
    """The days of the month named without the month: "on the 5th", "5-го числа"."""
    found: set[int] = set()
    for pattern in _data()[lang].get("monthday", []):
        fragment = _fold_pattern(pattern).replace("{n}", r"(\d{1,2})")
        for match in text.take(rf"(?<![\w.:])(?:{fragment})(?![\w:]|\.\d)"):
            found.add(int(next(g for g in match.groups() if g)))
    return found


def _first_of_month(today: date, day_of: int, clock: time | None, now: datetime) -> date | None:
    """The first month from this one that has the day still ahead."""
    month = today.replace(day=1)
    for _ in range(3):
        found = _make(month.year, month.month, day_of)
        if found and (found > today or (found == today and clock and clock > now.time())):
            return found
        month = (month + timedelta(days=32)).replace(day=1)
    return None


def _bounded_repeat(lang: str, folded: str, daily: bool) -> bool:
    """Whether the repeat is to stop: "until March", "for a month", "5 times".

    A number alone is no end: "drink up to 2 litres every day" is what to remind of.
    """
    data = _data()[lang]
    if data.get("until") and re.search(_bounded(_words(lang, "until")), folded):
        return True
    if data.get("until_before"):
        # "до", "bis": an end only when a month, a date or "the end" follows.
        ends = "|".join((*_list(lang, "months"), _words(lang, "until_end")))
        pattern = (
            rf"(?<!\w){_words(lang, 'until_before')}\s+"
            rf"(?:(?:\S{{1,6}}\s+){{0,3}}(?:{ends})(?!\w)|\d{{1,2}}[./]\d{{1,2}})"
        )
        if re.search(pattern, folded):
            return True
    # "20 times" each day is the task itself; beside a weekly or longer repeat it is an end.
    if not daily and re.search(rf"\d+\s+{_words(lang, 'times')}(?!\w)", folded):
        return True
    if not data.get("span"):
        return False
    span, fill = _words(lang, "span"), _words(lang, "span_fill")
    days, longer = _words(lang, "span_days"), _words(lang, "span_long")
    # "During the day" is no end, so days need their number; a week or a month does not.
    length = rf"(?:\d+\s+{days}|(?:(?:{fill}|\d+)\s+){{0,3}}{longer})"
    pattern = rf"(?<!\w)(?:{span}\s+{length}(?!\w)|\d+\s+(?:{days}|{longer})\s+{span}(?!\w))"
    return bool(re.search(pattern, folded))


def _part_of_day(lang: str, text: _Text) -> str:
    found = [k for k in ("night", "pm", "am") if text.take(_bounded(_words(lang, k)))]
    if not found:
        return ""
    return found[0] if len(found) == 1 else "mixed"


def _clock(lang: str, text: _Text) -> tuple[list[time], bool, bool]:
    """The clock times named, whether one may be night or afternoon, and whether one could
    not be read."""
    at = _words(lang, "at")
    post = _words(lang, "hour_post")
    has_at = bool(_data()[lang].get("at"))
    # hour, minute, fixed: am/pm already applied, or written as on a 24-hour clock ("03:00")
    times: list[tuple[int, int, bool]] = []

    # "8 pm", "8:30am" in any language.
    for match in text.take(r"(?<![\w.:])(1[0-2]|0?[1-9])(?:[:.]([0-5]\d))?\s?([ap])\.?m\.?(?!\w)"):
        hour = int(match.group(1)) % 12 + (12 if match.group(3) == "p" else 0)
        times.append((hour, int(match.group(2) or 0), True))

    half = _data()[lang].get("half")
    if half:
        lead = rf"(?:{at}\s+)?" if has_at else ""
        for match in text.take(rf"(?<!\w){lead}{_words(lang, 'half')}\s+(\d{{1,2}})(?!\w)"):
            hour = int(match.group(1))
            if 1 <= hour <= 24:
                times.append((hour - 1, 30, False))
    unread = bool(half and re.search(_bounded(_words(lang, "half")), text.text))

    prefix = rf"(?:(?<!\w){at}\s*)" if has_at else "(?!)"
    hm = r"([01]?\d|2[0-3])(?:\s?[:h.]\s?([0-5]\d))"
    patterns = (
        rf"{prefix}(?<![\d.:]){hm}(?:\s?(?:{post}))?(?!\w)",
        rf"(?<![\d.:]){hm}\s?(?:{post})(?!\w)",
        r"(?<![\d.:/])([01]?\d|2[0-3]):([0-5]\d)(?![\d:])",
        rf"{prefix}(?<![\d.:])([01]?\d|2[0-3])()(?:\s?(?:{post}))?(?![\w:.]\d)(?!\w)",
        rf"(?<![\d.:])([01]?\d|2[0-3])()\s?(?:{post})(?!\w)",
    )
    for pattern in patterns:
        for match in text.take(pattern):
            written = match.group(1)
            times.append((int(written), int(match.group(2) or 0), written.startswith("0")))
    for word, hour in (("noon|опівдні|полудень|mediodia|mittag|midi|mezzogiorno", 12),):
        if text.take(_bounded(_fold(word))):
            times.append((hour, 0, True))

    part = _part_of_day(lang, text)
    out: list[time] = []
    either = False
    for hour, minute, fixed in times:
        either = either or (not fixed and not part and 1 <= hour <= 6)
        if not fixed:
            if part == "pm" and hour < 12:
                hour += 12
            elif part == "am" and hour == 12:
                hour = 0
            elif part == "night":
                if hour == 12:
                    hour = 0
                elif 6 <= hour < 12:
                    hour += 12
            elif part == "mixed":
                unread = True
        out.append(time(hour, minute))
    return out, either, unread


def _read(lang: str, folded: str, now: datetime) -> _Reading:
    today = now.date()
    text = _Text(folded)
    unsure = bool(re.search(_bounded(_words(lang, "anywhere")), folded))

    # "in the morning" and "de la mañana" hold words that also name a day.
    morning_words = _Text(folded)
    morning_words.take(_bounded(_words(lang, "after")))
    part_spans = [
        m.span()
        for key in ("am", "pm", "night")
        for m in re.finditer(_bounded(_words(lang, key)), morning_words.text)
    ]

    repeat, rrule, every_day = _repeat(lang, text)
    endless = not (rrule and _bounded_repeat(lang, folded, bool(repeat)))
    month_days = _month_days(lang, text) if rrule == "FREQ=MONTHLY" else set()
    offset = _offset(lang, text)
    minutes, days, bad = _offsets_in(lang, text, today)
    # What is read already ("a week before", "po 3 dienų") holds no guard word, and neither
    # does "the day after tomorrow".
    after_words = _Text(text.text)
    after_words.take(_bounded(_words(lang, "after")))
    guarded = after_words.text
    unsure = unsure or bad
    doubled = _week_or(lang, folded, today)
    dates, ask, candidates = _calendar_dates(lang, text, today)
    if doubled:
        ask, candidates = "which", doubled
    # "In a few days": a length of time the rules could not count.
    data = _data()[lang]
    if "in_pre" in data:
        rest = "|".join(_list(lang, "units"))
        if re.search(
            rf"(?<!\w){_words(lang, 'in_pre')}\s+(?:\S+\s+){{0,2}}(?:{rest})(?!\w)", text.text
        ):
            unsure = True

    next_week = bool(text.take(_bounded(_words(lang, "next_week"))))

    # Keep the words that name a part of the day away from the day words.
    hidden = text.text
    for start, end in part_spans:
        hidden = hidden[:start] + " " * (end - start) + hidden[end:]
    day_text = _Text(hidden)
    relative = 0
    for key, ahead in (("after", 2), ("tomorrow", 1), ("today", 0)):
        for _ in day_text.take(_bounded(_words(lang, key))):
            found = _add(today, "day", ahead)
            if found:
                days.append(found)
                relative += 1
    weekdays: list[int] = []
    for index, name in enumerate(_list(lang, "weekdays")):
        if day_text.take(_bounded(name)):
            weekdays.append(index)
    text.used += day_text.used
    # Blank in the working text what was read as a day, but keep the parts of the day.
    text.text = "".join(
        " " if seen == " " and not any(s <= i < e for s, e in part_spans) else char
        for i, (char, seen) in enumerate(zip(text.text, day_text.text, strict=True))
    )

    # A word right before a date that turns it round: "before Friday", "не в понеділок".
    guard = _words(lang, "guard")
    for match in re.finditer(rf"(?<!\w){guard}\s+(?:\w{{1,3}}\s+)?(\S+)", guarded):
        start = match.start(1)
        if start < len(day_text.text) and hidden[start] != " " and day_text.text[start] == " ":
            unsure = True
        read_as_day = start < len(guarded) and guarded[start] != " " and hidden[start] == " "
        if read_as_day and not any(s <= start < e for s, e in part_spans):
            unsure = True

    clocks, either, unread = _clock(lang, text)
    unsure = unsure or unread
    if len(set(clocks)) > 1:
        unsure = True
    clock = clocks[0] if clocks else None

    day: date | None = None
    distinct = sorted(set(days + dates))
    if len(distinct) > 1 or len(set(weekdays)) > 1 or len(set(minutes)) > 1:
        unsure = True
    elif distinct:
        day = distinct[0]
        if weekdays and day.weekday() != weekdays[0]:
            if dates:
                ask, candidates = "weekday", (day,)
            else:
                unsure = True  # "the Sunday recipe tomorrow": which of the two is meant
    elif weekdays:
        wanted = weekdays[0]
        if next_week:
            day = today + timedelta(days=7 - today.weekday() + wanted)
        else:
            ahead = (wanted - today.weekday()) % 7
            if ahead == 0 and not (clock and clock > now.time()):
                ahead = 7
            day = today + timedelta(days=ahead)
    elif every_day is not None:
        ahead = (every_day - today.weekday()) % 7
        if ahead == 0 and clock and clock <= now.time():
            ahead = 7
        day = today + timedelta(days=ahead)
    elif next_week:
        unsure = True  # which day of that week is not said

    # A weekly or longer repeat is set only when its first day is certain.
    every, need = "", ""
    if rrule.startswith("FREQ=WEEKLY") and not repeat:
        # "every Monday in 2 weeks": the day counted may not be a Monday.
        other_days = every_day is not None and (days or dates or weekdays)
        if not other_days and not relative:
            every = "fortnightly" if "INTERVAL=2" in rrule else "weekly"
            if every_day is None and day is None:
                day = today if clock and clock > now.time() else today + timedelta(days=7)
    elif rrule == "FREQ=MONTHLY" and not weekdays and len(month_days) < 2:
        if month_days and not (dates or days):
            day = _first_of_month(today, month_days.pop(), clock, now)
            every = "monthly" if day else ""
        elif dates and not (month_days or days):
            every = "monthly"
        elif not (dates or days):
            need = "month_day"
    elif rrule == "FREQ=YEARLY" and not weekdays:
        if dates:
            every = "yearly"
        else:
            need = "year_date"
    if unsure or ask or minutes:
        every = ""
    if not endless:
        repeat, every, need = "", "", "no_end"

    if offset and not unsure and not ask:
        unit, count = offset
        day = _add(day, unit, -count) if day else None
        unsure = day is None

    if ask == "which":
        day, unsure = None, False
    gone = day and (day < today or (day == today and clock and clock <= now.time() and dates))
    if gone and not ask:
        ask, candidates = "past", (day,)
    if minutes and (day or clock):
        unsure = True
    if either and not ask:
        ask = "hour"

    when = When(
        day=day,
        clock=clock,
        minutes=minutes[0] if minutes else None,
        repeat=repeat,
        rrule=rrule,
        ask=ask,
        candidates=candidates,
        every=every,
        need=need,
    )
    return _Reading(None if when == When() else when, text.used, unsure)


def read(message: str, now: datetime, lang: str | None = None) -> When | None:
    """What ``message`` says about time, counted from ``now``; None when it is not certain.

    ``lang`` is the language of the reply. It only decides ties and whether a numeric date
    can be month first; the words of all the languages are tried.
    """
    if not isinstance(message, str) or not message or len(message) > MAX_CHARS:
        return None
    folded = _fold(message)
    if len(folded) > MAX_CHARS:
        return None
    now = now.replace(tzinfo=None)
    folded = _digits_for_words(folded) or folded  # "in two days", "через три дні"
    readings = {name: _read(name, folded, now) for name in _data()}
    best = max(r.used for r in readings.values())
    if best == 0:
        return None
    top = {name: r for name, r in readings.items() if r.used == best}
    if lang in top:
        chosen = top[lang]
    elif any(r.unsure for r in top.values()) or len({r.when for r in top.values()}) != 1:
        return None
    else:
        chosen = next(iter(top.values()))
    if not chosen.unsure:
        return chosen.when
    # A repeat nothing here can set must be said so, even when the rest is unclear:
    # otherwise one single reminder would pass for "every month".
    if chosen.when and chosen.when.rrule and not chosen.when.repeat:
        need = "no_end" if chosen.when.need == "no_end" else ""
        return When(rrule=chosen.when.rrule, need=need)
    return None


def weekday_name(day: date, lang: str) -> str:
    return SAY.get(lang.split("@")[0], SAY["en"])["days"].split(",")[day.weekday()]


def question(when: When, lang: str) -> str:
    """What to tell the person when ``when.ask`` is set."""
    say = SAY.get(lang.split("@")[0], SAY["en"])
    shown = [f"{d:%d.%m.%Y} ({weekday_name(d, lang)})" for d in when.candidates]
    if when.ask == "which" and len(shown) == 2:
        return say["which"].format(first=shown[0], second=shown[1])
    if when.ask in ("weekday", "past") and shown:
        return say[when.ask].format(date=shown[0])
    if when.ask == "hour" and when.clock:
        later = when.clock.replace(hour=when.clock.hour + 12)
        return say["hour"].format(first=f"{when.clock:%H:%M}", second=f"{later:%H:%M}")
    return say["invalid"]


def no_repeat(lang: str, need: str = "") -> str:
    """Why a repeat was not set: what was not said for it, or that it cannot be done."""
    return SAY.get(lang.split("@")[0], SAY["en"])[need or "no_repeat"]


def repeats(repeat: str, lang: str) -> str:
    """The line that says how often a reminder rings."""
    say = SAY.get(lang.split("@")[0], SAY["en"])
    return say["repeats"].format(how=say["kinds"].split("|")[REPEATS.index(repeat)])


__all__ = ["REPEATS", "SAY", "When", "no_repeat", "question", "read", "repeats", "weekday_name"]
