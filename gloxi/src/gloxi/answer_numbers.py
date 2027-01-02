# SPDX-License-Identifier: GPL-3.0-or-later
"""Extra grounding for the number check of :mod:`gloxi.answer_check`.

``gloxi.number_check`` flags every count, total, date and percentage in an
answer that does not appear literally in the person's query or in the tool
results. Some correct answers state such a value in another form: the length
of a returned list ("Hay 3 archivos" for three files), a date written with the
month name while the result has an ISO timestamp ("18 March 2027" for
"2027-03-18T10:00:00"), a clock time, a size converted from bytes, a share
written as a percentage, a duration, a number of days between two dates, the
result of a calculation the person asked for, or the numbers of a list.

This module runs the existing check and then drops a finding only when one of
those explanations holds. It never adds a finding. It is used only when
``GLOXI_NUMBER_CHECK`` is on (see :func:`gloxi.number_check.enabled`); with the
flag off nothing here runs. Deterministic, offline, standard library only.
"""

from __future__ import annotations

import contextlib
import datetime
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from gloxi import number_check
from gloxi.number_check import NumberFinding

MAX_DEPTH = 32
MAX_NODES = 20_000
MAX_TEXT = 200_000

_DATETIME_RE = re.compile(
    r"(?<![A-Za-z0-9_])(\d{4})-(\d{2})-(\d{2})[T ](\d{1,2}):(\d{2})(?::(\d{2}))?"
)
_CLOCK_RE = re.compile(r"(?<![\d:])(\d{1,2}):(\d{2})(?::(\d{2}))?(?!\d)")
_MARKER_RE = re.compile(r"(?:^|[\s:;.!?])(\d{1,3})[.)](?=\s+[^\W\d_])", re.MULTILINE)

_BYTE_UNITS: dict[str, Decimal] = {
    "b": Decimal(1),
    "byte": Decimal(1),
    "bytes": Decimal(1),
    "kb": Decimal(1000),
    "kib": Decimal(1024),
    "mb": Decimal(1000) ** 2,
    "mib": Decimal(1024) ** 2,
    "gb": Decimal(1000) ** 3,
    "gib": Decimal(1024) ** 3,
    "tb": Decimal(1000) ** 4,
    "tib": Decimal(1024) ** 4,
    "кб": Decimal(1000),
    "кіб": Decimal(1024),
    "мб": Decimal(1000) ** 2,
    "міб": Decimal(1024) ** 2,
    "гб": Decimal(1000) ** 3,
    "гіб": Decimal(1024) ** 3,
}
_UNIT_AFTER_RE = re.compile(r"[ \t\u00a0]*([^\W\d_]+)")

_MINUTE_WORDS = frozenset(
    {"minute", "minutes", "min", "mins", "хвилина", "хвилини", "хвилин", "хв", "minuto", "minutos"}
)
_SECOND_WORDS = frozenset(
    {"second", "seconds", "sec", "secs", "секунда", "секунди", "секунд", "segundo", "segundos"}
)
_HOUR_WORDS = frozenset(
    {"hour", "hours", "hr", "hrs", "година", "години", "годин", "год", "hora", "horas"}
)
_DAY_WORDS = frozenset(
    {"day", "days", "день", "дні", "днів", "доба", "доби", "día", "dias", "días", "dia"}
)
_PERCENT_KEY_RE = re.compile(r"percent|pct|ratio|fraction|progress|level|share|usage", re.I)
_BYTE_KEY_RE = re.compile(r"byte|size", re.I)
_SIZED_KEY_RE = re.compile(r"_(kb|kib|mb|mib|gb|gib|tb|tib)$", re.I)
_USED_KEY_RE = re.compile(r"used|usage", re.I)
_TOTAL_KEY_RE = re.compile(r"total|capacity|size", re.I)
_FREE_KEY_RE = re.compile(r"free|available|avail", re.I)
_SECOND_KEY_RE = re.compile(r"second|duration|elapsed|_secs?$", re.I)


@dataclass
class _Facts:
    """Values derived from the sources that may explain a restated number."""

    lengths: set[Decimal] = field(default_factory=set)
    dates: set[datetime.date] = field(default_factory=set)
    clocks: set[tuple[int, int]] = field(default_factory=set)
    byte_sizes: set[Decimal] = field(default_factory=set)
    fractions: set[Decimal] = field(default_factory=set)
    seconds: set[Decimal] = field(default_factory=set)
    sized: set[tuple[Decimal, Decimal]] = field(default_factory=set)
    shares: set[Decimal] = field(default_factory=set)
    numbers: set[Decimal] = field(default_factory=set)
    scalars: int = 0
    nodes: int = 0


def _dec(value: Any) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float, Decimal)):
        try:
            d = Decimal(str(value))
        except InvalidOperation:
            return None
        return d if d.is_finite() else None
    return None


def _add_date(facts: _Facts, year: int, month: int, day: int) -> None:
    with contextlib.suppress(ValueError):
        facts.dates.add(datetime.date(year, month, day))


def _add_date_tokens(facts: _Facts, text: str, lang: str = "en") -> None:
    for tok in number_check.extract_tokens(text, lang=lang)[0]:
        if tok.kind != "date":
            continue
        for canon in (tok.canonical, *tok.alt_canonicals):
            if len(canon) == 10 and canon[4] == "-":
                with contextlib.suppress(ValueError):
                    facts.dates.add(datetime.date.fromisoformat(canon))
        if tok.value is not None:
            facts.numbers.add(tok.value)
    for tok in number_check.extract_tokens(text, lang=lang)[0]:
        if tok.value is not None:
            facts.numbers.add(tok.value)


def _scan_text(facts: _Facts, text: str) -> None:
    text = text[:MAX_TEXT]
    for m in _DATETIME_RE.finditer(text):
        _add_date(facts, int(m.group(1)), int(m.group(2)), int(m.group(3)))
        hour, minute = int(m.group(4)), int(m.group(5))
        if hour < 24 and minute < 60:
            facts.clocks.add((hour, minute))
    for m in _CLOCK_RE.finditer(text):
        hour, minute = int(m.group(1)), int(m.group(2))
        if hour < 24 and minute < 60:
            facts.clocks.add((hour, minute))
    _add_date_tokens(facts, text)
    stripped = text.strip()
    if stripped[:1] in "{[":
        with contextlib.suppress(ValueError, RecursionError):
            _walk(facts, json.loads(stripped), None, 0)


def _shares(facts: _Facts, mapping: dict[Any, Any]) -> None:
    """used/total, free/total and used/(used+free) of sibling numeric fields."""
    nums = {k: _dec(v) for k, v in mapping.items() if isinstance(k, str) and _dec(v) is not None}
    used = [v for k, v in nums.items() if _USED_KEY_RE.search(k)]
    total = [v for k, v in nums.items() if _TOTAL_KEY_RE.search(k) and not _USED_KEY_RE.search(k)]
    free = [v for k, v in nums.items() if _FREE_KEY_RE.search(k)]
    for u in used:
        for t in total:
            if t > 0 and 0 <= u <= t:
                facts.shares.add(u / t * 100)
        for f in free:
            if u + f > 0 and u >= 0 and f >= 0:
                facts.shares.add(u / (u + f) * 100)
    for f in free:
        for t in total:
            if t > 0 and 0 <= f <= t:
                facts.shares.add((t - f) / t * 100)


def _walk(facts: _Facts, value: Any, key: str | None, depth: int, in_list: bool = False) -> None:
    if depth > MAX_DEPTH or facts.nodes > MAX_NODES:
        return
    facts.nodes += 1
    if isinstance(value, str):
        _scan_text(facts, value)
        return
    number = _dec(value)
    if number is not None:
        facts.numbers.add(number)
        if not in_list:
            facts.scalars += 1
        if key and _BYTE_KEY_RE.search(key) and number >= 0:
            facts.byte_sizes.add(number)
        if key and _SECOND_KEY_RE.search(key) and number >= 0:
            facts.seconds.add(number)
        if key and number >= 0:
            m = _SIZED_KEY_RE.search(key)
            if m:
                facts.sized.add((number, _BYTE_UNITS[m.group(1).lower()]))
        if Decimal(0) <= number <= Decimal(1) and (key is None or _PERCENT_KEY_RE.search(key)):
            facts.fractions.add(number)
        return
    if isinstance(value, dict):
        _shares(facts, value)
        for k, v in value.items():
            _walk(facts, v, k if isinstance(k, str) else None, depth + 1, in_list)
        return
    if isinstance(value, (list, tuple)):
        facts.lengths.add(Decimal(len(value)))
        for item in value:
            _walk(facts, item, key, depth + 1, True)


def _collect(user_text: str, outcomes: Sequence[Any] | None) -> _Facts:
    facts = _Facts()
    if isinstance(user_text, str) and user_text:
        _scan_text(facts, user_text)
    for outcome in outcomes or ():
        if isinstance(outcome, (str, dict, list, tuple, int, float)):
            _walk(facts, outcome, None, 0)
            continue
        for attr in ("result", "for_model", "message", "arguments"):
            part = getattr(outcome, attr, None)
            if part is not None:
                _walk(facts, part, None, 0)
    return facts


def _close(a: Decimal, b: Decimal) -> bool:
    """Equal, or ``a`` is ``b`` rounded to the decimals written in ``a``."""
    if a == b:
        return True
    exp = a.as_tuple().exponent
    if not isinstance(exp, int) or exp > 0:
        return False
    try:
        return b.quantize(Decimal(1).scaleb(exp)) == a
    except InvalidOperation:
        return False


def _word_after(text: str, end: int) -> str:
    m = _UNIT_AFTER_RE.match(text, end)
    return m.group(1).casefold() if m else ""


def _clock_part(text: str, span: tuple[int, int]) -> tuple[int, int] | None:
    """If the span is the hour or minute of a clock time, return that time."""
    start, end = span
    m = re.match(r":(\d{2})(?!\d)", text[end : end + 3])
    if m:
        hour = text[start:end]
        if hour.isdigit():
            return int(hour), int(m.group(1))
    m = re.search(r"(?<!\d)(\d{1,2}):$", text[max(0, start - 3) : start])
    if m:
        minute = text[start:end]
        if minute.isdigit():
            return int(m.group(1)), int(minute)
    return None


def _date_of(tok: Any) -> list[datetime.date]:
    out: list[datetime.date] = []
    if tok.kind != "date":
        return out
    for canon in (tok.canonical, *tok.alt_canonicals):
        if len(canon) == 10 and canon[4] == "-":
            with contextlib.suppress(ValueError):
                out.append(datetime.date.fromisoformat(canon))
    return out


def _explained(
    finding: NumberFinding,
    text: str,
    facts: _Facts,
    answer_dates: set[datetime.date],
    markers: list[tuple[int, int]],
    tokens: list[Any],
) -> bool:
    start, end = finding.span
    if any(a <= start and end <= b for a, b in markers):
        return True
    here = [t for t in tokens if t.span == finding.span]

    if finding.kind == number_check.UNGROUNDED_DATE:
        return any(d in facts.dates for t in here for d in _date_of(t))

    if finding.kind not in (number_check.UNGROUNDED_NUMBER, number_check.UNGROUNDED_PERCENT):
        return False

    value: Decimal | None = here[0].value if here else None
    alts: tuple[Decimal, ...] = here[0].alt_values if here else ()
    if value is None:
        try:
            value = Decimal(finding.canonical.rstrip("%"))
        except InvalidOperation:
            return False
    values = (value, *alts)

    if finding.kind == number_check.UNGROUNDED_PERCENT:
        if any(_close(v, f * 100) for v in values for f in facts.fractions):
            return True
        return any(_close(v, s) for v in values for s in facts.shares)

    clock = _clock_part(text, finding.span)
    if clock is not None and clock in facts.clocks:
        return True

    # A list length explains a count only when the results carry no number of
    # their own; otherwise "7 unread" could be excused by an unrelated list.
    if (
        facts.scalars == 0
        and value == value.to_integral_value()
        and any(v in facts.lengths for v in values)
    ):
        return True

    word = _word_after(text, end)
    if word in _BYTE_UNITS:
        factor = _BYTE_UNITS[word]
        if any(_close(v, size / factor) for v in values for size in facts.byte_sizes):
            return True
        if any(_close(v, size * unit / factor) for v in values for size, unit in facts.sized):
            return True
    if word in _MINUTE_WORDS and any(
        v == s // 60 or _close(v, s / 60) for v in values for s in facts.seconds
    ):
        return True
    if word in _SECOND_WORDS and any(v == s % 60 for v in values for s in facts.seconds):
        return True
    if word in _HOUR_WORDS and any(_close(v, s / 3600) for v in values for s in facts.seconds):
        return True
    if word in _DAY_WORDS:
        pool = sorted(facts.dates | answer_dates)
        for i, a in enumerate(pool):
            for b in pool[i + 1 :]:
                diff = Decimal((b - a).days)
                if any(v == diff for v in values):
                    return True

    # The result of a percentage the person asked about: "15% of 200 is 30".
    sentence_start = max(text.rfind(".", 0, start), text.rfind("\n", 0, start)) + 1
    before = [t for t in tokens if sentence_start <= t.span[0] < start and t.value is not None]
    pcts = [t.value for t in before if t.kind == "percent"]
    bases = [t.value for t in before if t.kind in ("number", "money")]
    for p in pcts:
        for b in bases:
            if (
                p in facts.numbers
                and b in facts.numbers
                and any(_close(v, p * b / 100) for v in values)
            ):
                return True
    return False


def check_numbers(
    answer: str,
    *,
    user_text: str = "",
    outcomes: Sequence[Any] | None = None,
    lang: str = "en",
) -> tuple[NumberFinding, ...]:
    """Findings of :func:`gloxi.number_check.check_numbers` minus explained ones.

    Does not look at the flag; the caller decides whether to run it.
    """
    text = answer if isinstance(answer, str) else ""
    base = number_check.check_numbers(text, user_text=user_text, outcomes=outcomes, lang=lang)
    if not base.findings:
        return ()
    tokens = list(number_check.extract_tokens(text, lang=lang)[0])
    facts = _collect(user_text if isinstance(user_text, str) else "", outcomes)
    markers = [m.span(1) for m in _MARKER_RE.finditer(text[:MAX_TEXT])]
    dates: set[datetime.date] = {d for t in tokens for d in _date_of(t)}
    return tuple(f for f in base.findings if not _explained(f, text, facts, dates, markers, tokens))
