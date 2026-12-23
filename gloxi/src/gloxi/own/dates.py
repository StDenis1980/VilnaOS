# SPDX-License-Identifier: GPL-3.0-or-later
"""Date arithmetic from an ISO date and structured fields, not free text.

The model reads the person's language and fills the fields; this module only
counts. Months of a date at the end of a month land on the last day of the
target month (31 January plus one month is 28 or 29 February).
"""

from __future__ import annotations

from calendar import monthrange
from datetime import date, timedelta
from typing import Any

# datetime.date supports year 1..9999; refuse a result outside that.
_MIN = date.min
_MAX = date.max

OPS = ("add", "subtract", "next_weekday", "this_weekday", "diff", "weekday")
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
# ISO weekday: Monday is 1, Sunday is 7 — the same as datetime.date.isoweekday().
_WEEKDAY_INDEX = {name: i + 1 for i, name in enumerate(WEEKDAYS)}
# A field the model may set: int fields accept an unambiguous digit string.
_INT_FIELDS = ("days", "weeks", "months")
_ALL_FIELDS = frozenset({"base", "op", "days", "weeks", "months", "weekday", "other"})


class DateError(ValueError):
    """The request is refused; ``str(err)`` is the message for the model."""


def date_math(
    base: str,
    op: str,
    *,
    days: int | None = None,
    weeks: int | None = None,
    months: int | None = None,
    weekday: str | None = None,
    other: str | None = None,
) -> dict[str, Any]:
    """Carry out ``op`` on the ISO date ``base``.

    Returns a dict with ``status`` ``done`` and, depending on the operation,
    ``date``, ``weekday``, and for ``diff`` also ``days``, ``start`` and
    ``end``. Raises ``DateError`` on a bad request.
    """
    start = _iso(base, "base")
    action = _op(op)
    if action in ("add", "subtract"):
        d, w, m = days, weeks, months
        if d is None and w is None and m is None:
            raise DateError("add and subtract need days, weeks or months")
        sign = 1 if action == "add" else -1
        result = _shift(
            start, sign * _int(d, "days"), sign * _int(w, "weeks"), sign * _int(m, "months")
        )
        return _day(result)
    if action == "weekday":
        _unused(days=days, weeks=weeks, months=months, weekday=weekday, other=other)
        return _day(start)
    if action in ("this_weekday", "next_weekday"):
        _unused(days=days, weeks=weeks, months=months, other=other)
        wanted = _weekday(weekday)
        result = (
            _this_weekday(start, wanted)
            if action == "this_weekday"
            else _next_weekday(start, wanted)
        )
        return _day(result)
    # diff
    _unused(days=days, weeks=weeks, months=months, weekday=weekday)
    if other is None:
        raise DateError("diff needs 'other', an ISO date")
    end = _iso(other, "other")
    delta = (end - start).days
    return {
        "status": "done",
        "days": delta,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "message": str(delta),
    }


def date_math_report(**fields: Any) -> dict[str, Any]:
    """A JSON-safe result from the fields the model sent; never raises."""
    try:
        cleaned = _fields(fields)
        return date_math(
            cleaned.pop("base"),
            cleaned.pop("op"),
            **cleaned,
        )
    except DateError as exc:
        return {"status": "error", "message": str(exc)}


def _fields(fields: dict[str, Any]) -> dict[str, Any]:
    unknown = [k for k in fields if k not in _ALL_FIELDS]
    if unknown:
        raise DateError(f"unknown field: {unknown[0]}")
    if "base" not in fields or "op" not in fields:
        raise DateError("base and op are required")
    out: dict[str, Any] = {"base": fields["base"], "op": fields["op"]}
    for name in _INT_FIELDS:
        if name in fields and fields[name] is not None:
            out[name] = _int(fields[name], name)
    if "weekday" in fields and fields["weekday"] is not None:
        out["weekday"] = fields["weekday"]
    if "other" in fields and fields["other"] is not None:
        out["other"] = fields["other"]
    return out


def _iso(raw: object, field: str) -> date:
    if not isinstance(raw, str):
        raise DateError(f"'{field}' must be an ISO date, YYYY-MM-DD")
    text = raw.strip()
    # Exactly a calendar date: no time, no timezone, no other separators.
    if not _is_iso(text):
        raise DateError(f"'{field}' must be an ISO date, YYYY-MM-DD")
    try:
        year, month, day = (int(p) for p in text.split("-"))
        return date(year, month, day)
    except ValueError:
        raise DateError(f"'{field}' is not a valid calendar date") from None


def _is_iso(text: str) -> bool:
    """True when ``text`` is the form YYYY-MM-DD, including a year with zeros."""
    if len(text) != 10 or text[4] != "-" or text[7] != "-":
        return False
    return text.isascii() and text[:4].isdigit() and text[5:7].isdigit() and text[8:10].isdigit()


def _op(raw: object) -> str:
    if not isinstance(raw, str):
        raise DateError(f"op must be one of: {', '.join(OPS)}")
    action = raw.strip().lower()
    if action not in OPS:
        raise DateError(f"op must be one of: {', '.join(OPS)}")
    return action


def _weekday(raw: object) -> int:
    if not isinstance(raw, str):
        raise DateError("weekday must be monday..sunday")
    name = raw.strip().lower()
    if name not in _WEEKDAY_INDEX:
        raise DateError("weekday must be monday..sunday")
    return _WEEKDAY_INDEX[name]


def _int(raw: object, field: str) -> int:
    if raw is None:
        return 0
    if isinstance(raw, bool):
        raise DateError(f"'{field}' must be a whole number")
    if isinstance(raw, int):
        value = raw
    elif isinstance(raw, str):
        text = raw.strip()
        if text.startswith("+"):
            text = text[1:]
        if not text or not _signed_digits(text):
            raise DateError(f"'{field}' must be a whole number")
        try:
            value = int(text, 10)
        except ValueError:
            raise DateError(f"'{field}' must be a whole number") from None
    else:
        raise DateError(f"'{field}' must be a whole number")
    # A year shift of millions would overflow date; catch it later in _shift.
    if abs(value) > 1_000_000:
        raise DateError(f"'{field}' is too large")
    return value


def _signed_digits(text: str) -> bool:
    if text[0] == "-":
        text = text[1:]
    return bool(text) and text.isascii() and text.isdigit()


def _unused(**fields: object) -> None:
    for name, value in fields.items():
        if value is not None:
            raise DateError(f"'{name}' is not used with this op")


def _shift(start: date, days: int, weeks: int, months: int) -> date:
    try:
        result = _add_months(start, months)
        result = result + timedelta(days=days + weeks * 7)
    except OverflowError:
        raise DateError("the date is outside the years 1 to 9999") from None
    if result < _MIN or result > _MAX:
        raise DateError("the date is outside the years 1 to 9999")
    return result


def _add_months(start: date, months: int) -> date:
    if months == 0:
        return start
    # Year and month are 0-based for the division, then 1-based again.
    total = (start.year - 1) * 12 + (start.month - 1) + months
    year, month0 = divmod(total, 12)
    year += 1
    month = month0 + 1
    if year < _MIN.year or year > _MAX.year:
        raise DateError("the date is outside the years 1 to 9999")
    last = monthrange(year, month)[1]
    return date(year, month, min(start.day, last))


def _this_weekday(start: date, wanted: int) -> date:
    """The given weekday in the same ISO week as ``start`` (Monday..Sunday)."""
    try:
        return start + timedelta(days=wanted - start.isoweekday())
    except OverflowError:
        raise DateError("the date is outside the years 1 to 9999") from None


def _next_weekday(start: date, wanted: int) -> date:
    """The first occurrence of ``wanted`` strictly after ``start``."""
    ahead = wanted - start.isoweekday()
    if ahead <= 0:
        ahead += 7
    try:
        return start + timedelta(days=ahead)
    except OverflowError:
        raise DateError("the date is outside the years 1 to 9999") from None


def _day(value: date) -> dict[str, Any]:
    name = WEEKDAYS[value.isoweekday() - 1].capitalize()
    iso = value.isoformat()
    return {
        "status": "done",
        "date": iso,
        "weekday": name,
        "message": f"{iso} ({name})",
    }
