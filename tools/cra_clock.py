#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Reporting deadlines of the CRA (Article 14) from the time an event became known (D185).

An event is an actively exploited vulnerability or a severe incident. From the moment we
became aware of it the clock runs:
    early warning    24 hours after awareness
    notification     72 hours after awareness
    final report     vulnerability: 14 days after a fix became available
                     incident: one calendar month after the incident notification
The lengths are read from a TOML table (by default ``tools/cra_clock.toml`` next to this
script), so they can be changed without touching the code. The day Article 14 starts to
apply is read from the same table and is always shown with the note to check it with a
lawyer.

Commands:
    deadlines --kind K --aware T [--fix T] [--notified T] [--sent STEP]...
    next EVENT [--events FILE]
    list [--events FILE]

All arithmetic is in UTC. An input time may carry an offset ("Z", "+02:00") or be a local
time with an IANA zone (`--tz Europe/Madrid`, or `timezone` in the events file). A local
time that does not exist (the spring clock change) or exists twice (the autumn clock
change) is refused unless it says which offset it has. Without an offset and without a
zone a time is read as UTC.

The events file (TOML) lists events:
    version = 1
    [[events]]
    id = "example-vuln-1"
    kind = "vulnerability"            # vulnerability | incident
    aware = "2026-10-24T23:59:00"     # ISO 8601; offset optional
    timezone = "Europe/Madrid"        # optional, for times without an offset
    fix_available = "2026-10-27T10:00:00Z"   # optional
    notified = "2026-10-26T09:00:00Z"        # optional, incidents: when notified
    sent = ["early_warning"]          # optional: steps already submitted

The tool only reads files. It sends nothing, writes nothing and uses no network. It gives
deadline guidance only, not legal advice. Input files are untrusted: what is printed from
them goes through shown().

The command line works only with VILNA_CRA_CLOCK=1 (off by default); --help works always.
Exit code: 0 deadlines computed and none is overdue, 1 something is overdue, or the input
has errors, 2 wrong call, switched off, or a file or time that cannot be read.
"""

from __future__ import annotations

import argparse
import calendar
import datetime
import gettext
import json
import os
import re
import stat
import sys
import tomllib
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
except ImportError:  # pragma: no cover - Python before 3.9
    ZoneInfo = None  # type: ignore[assignment,misc]

    class ZoneInfoNotFoundError(Exception):  # type: ignore[no-redef]
        pass


__all__ = [
    "Config",
    "Event",
    "InputError",
    "Problem",
    "add_months",
    "compute",
    "load_config",
    "load_events",
    "main",
    "parse_time",
]

ENV_FLAG = "VILNA_CRA_CLOCK"
DOMAIN = "vilna-cra-clock"
HERE = Path(__file__).resolve().parent
DEFAULT_CONFIG = HERE / "cra_clock.toml"
DEFAULT_EVENTS = HERE / "cra_events.toml"

UTC = datetime.UTC
KINDS = ("vulnerability", "incident")
STEPS = ("early_warning", "notification", "final_report")
LANGUAGES = (
    "uk", "en", "es", "pl", "de", "fr", "it", "ro",
    "cs", "lt", "ca", "ca@valencia", "gl", "eu", "pt",
)  # fmt: skip

MAX_CONFIG_BYTES = 64 * 1024
MAX_EVENTS_BYTES = 1024 * 1024
MAX_LINE = 4 * 1024
MAX_DEPTH = 4
MAX_EVENTS = 1000
MAX_TIME = 64
MAX_ID = 64
MAX_PROBLEMS = 500
MAX_SHOWN = 60
MIN_YEAR = 2000
MAX_YEAR = 2100
MAX_HOURS = 24 * 366
MAX_DAYS = 3660
MAX_MONTHS = 120

ERROR, WARNING = "error", "warning"


def N_(text: str) -> str:
    """Marks a sentence for gettext without translating it."""
    return text


M: dict[str, str] = {
    # input errors (exit 2)
    "bad_utf8": N_("the file is not UTF-8."),
    "bom": N_("the file starts with a byte order mark."),
    "nul": N_("the file contains a NUL byte."),
    "too_big": N_("the file is larger than {limit} bytes."),
    "long_line": N_("line {line} is longer than {limit} bytes."),
    "deep": N_("arrays or inline tables are nested deeper than {limit}."),
    "bad_toml": N_("line {line}: the file is not valid TOML: {why}"),
    "duplicate": N_("line {line}: a key or table is written twice."),
    "too_nested": N_("the file is nested too deeply to read."),
    "missing": N_("the file does not exist."),
    "denied": N_("the file cannot be opened (no permission)."),
    "not_regular": N_("the file is not a regular file."),
    "cannot_read": N_("the file cannot be read: {why}"),
    "bad_stdin": N_("standard input cannot be read: {why}"),
    "no_zoneinfo": N_("zoneinfo is not available in this Python."),
    "unknown_zone": N_("unknown time zone {zone} (no time zone data for it)."),
    "bad_time": N_("{what} is not a date and time like 2026-10-24T23:59:00+02:00."),
    "not_a_moment": N_("{what} is not a real date and time."),
    "year_range": N_("{what} is outside the years {lo} to {hi}."),
    "nonexistent": N_(
        "{what}: this local time does not exist in {zone} (the clock moved forward); "
        "give the offset."
    ),
    "ambiguous": N_(
        "{what}: this local time exists twice in {zone} (the clock moved back); "
        "give the offset, for example +02:00 or +01:00."
    ),
    "offset_zone": N_("{what}: the offset {offset} is not the offset of {zone} at that time."),
    "no_tzdata": N_("no time zone data on this system; only UTC and fixed offsets can be used."),
    # problems in files (exit 1)
    "not_table": N_("{where}: must be a table."),
    "missing_version": N_("version is missing; it must be 1."),
    "bad_version": N_("version must be the integer 1."),
    "unknown_key": N_("{where}: unknown key."),
    "missing_key": N_("{where}: {key} is missing."),
    "not_int": N_("{where}: {key} must be a positive integer."),
    "out_of_range": N_("{where}: {key} must be from 1 to {limit}."),
    "not_string": N_("{where}: {key} must be a string."),
    "bad_date": N_("{where}: {key} must be a date YYYY-MM-DD as a string."),
    "too_many_events": N_("more than {limit} events."),
    "events_not_array": N_("events must be a list of tables ([[events]])."),
    "bad_id": N_("{where}: id must be 1 to {limit} ASCII letters, digits, '.', '_' or '-'."),
    "duplicate_id": N_("{where}: id {id} is used twice."),
    "bad_kind": N_("{where}: kind must be vulnerability or incident."),
    "lookalike_kind": N_("{where}: kind looks like {kind} but is written differently."),
    "bad_sent": N_("{where}: sent must be a list of early_warning, notification, final_report."),
    "fix_for_incident": N_("{where}: fix_available is only used for a vulnerability; ignored."),
    "notified_for_vuln": N_("{where}: notified is only used for an incident; ignored."),
    "fix_before_aware": N_("{where}: the fix became available before we became aware."),
    "notified_before_aware": N_("{where}: the notification is earlier than awareness."),
    "final_without_fix": N_(
        "{where}: the final report is marked as sent, but no fix date is given."
    ),
    "no_fix": N_(
        "{where}: no fix is available yet; the final report is due 14 days after a fix "
        "becomes available."
    ),
    "month_from_due": N_(
        "{where}: the time of the notification is not recorded; the month is counted from "
        "the notification deadline."
    ),
    "sent_out_of_order": N_("{where}: {step} is marked as sent, but {earlier} is not."),
    "before_applies": N_(
        "{where}: awareness is before {date}, the start of application in the config; "
        "check the date with a lawyer."
    ),
    "aware_in_future": N_("{where}: awareness is in the future."),
    "event_bad_time": N_("{where}: {why}"),
    "more_problems": N_("{count} more problems are not listed."),
    # output
    "title": N_("CRA Article 14 reporting deadlines (UTC)"),
    "event_line": N_("Event: {id} ({kind})"),
    "kind_vulnerability": N_("actively exploited vulnerability"),
    "kind_incident": N_("severe incident"),
    "aware_line": N_("Aware: {utc}"),
    "aware_local": N_("Aware: {utc} ({local} {zone})"),
    "now_line": N_("Now:   {utc}"),
    "fix_line": N_("Fix available: {utc}"),
    "notified_line": N_("Notification submitted: {utc}"),
    "col_step": N_("step"),
    "col_due": N_("due (UTC)"),
    "col_left": N_("time left"),
    "col_state": N_("state"),
    "step_early_warning": N_("early warning"),
    "step_notification": N_("notification"),
    "step_final_report": N_("final report"),
    "state_open": N_("open"),
    "state_overdue": N_("OVERDUE"),
    "state_sent": N_("sent"),
    "state_unknown": N_("not known yet"),
    "left": N_("{days} d {hours} h {minutes} min left"),
    "late": N_("overdue by {days} d {hours} h {minutes} min"),
    "next_step": N_("Next to send: {step}, due {due} ({left})."),
    "next_overdue": N_("Next to send: {step}, OVERDUE since {due} ({late})."),
    "next_unknown": N_(
        "Next to send: {step}; its deadline is not known until a fix becomes available."
    ),
    "all_sent": N_("All reports are marked as sent."),
    "what_early_warning": N_(
        "What to send: early warning: that it happened and, if known, which EU countries "
        "are affected."
    ),
    "what_notification": N_(
        "What to send: notification: the product, the nature of the vulnerability or "
        "incident, measures taken, what users can do."
    ),
    "what_final_report": N_(
        "What to send: final report: description, severity, details of the fix or update."
    ),
    "where_send": N_(
        "Where: the coordinating CSIRT and ENISA, through the single reporting platform."
    ),
    "applies": N_(
        "Article 14 applies from {date} (from the config); check the date with a lawyer."
    ),
    "applies_unknown": N_(
        "The start of application is not set in the config; check it with a lawyer."
    ),
    "not_advice": N_("Deadline guidance only, not legal advice. Nothing is sent by this tool."),
    "list_title": N_("Events"),
    "switched_off": N_("The CRA clock is switched off. Set VILNA_CRA_CLOCK=1 to use it."),
    "bad_lang": N_("--lang must be one of the 15 languages."),
    "unknown_event": N_("no event with id {id}."),
    "no_events_file": N_("no events file: give --events FILE."),
    "need_kind": N_("--kind is required (vulnerability or incident)."),
    "need_aware": N_("--aware is required."),
    "bad_now": N_("--now: {why}"),
    "config_errors": N_("The deadline table has errors; no deadline is computed."),
}


class Translator:
    """gettext of the domain; without a catalogue the English key is used."""

    def __init__(self, lang: str | None = None, localedir: str | None = None) -> None:
        try:
            self._t: gettext.NullTranslations = gettext.translation(
                DOMAIN,
                localedir=localedir,
                languages=[lang] if lang else None,
                fallback=True,
            )
        except (OSError, ValueError):
            self._t = gettext.NullTranslations()

    def __call__(self, text: str) -> str:
        got = self._t.gettext(text)
        if not isinstance(got, str):
            return text
        # A translation is data too: it must keep the same placeholders.
        if sorted(_PLACEHOLDER.findall(got)) != sorted(_PLACEHOLDER.findall(text)):
            return text
        return got


_PLACEHOLDER = re.compile(r"\{[a-z_]+\}")
ENGLISH = Translator()


class InputError(Exception):
    """The input cannot be read or parsed at all. Exit code 2."""

    def __init__(self, key: str, **params: Any) -> None:
        super().__init__(key)
        self.key = key
        self.params = params


@dataclass(frozen=True)
class Problem:
    where: str
    code: str
    severity: str = ERROR
    params: Mapping[str, Any] = field(default_factory=dict)


class Problems:
    def __init__(self) -> None:
        self.items: list[Problem] = []
        self.dropped = 0

    def add(self, where: str, code: str, severity: str = ERROR, **params: Any) -> None:
        if len(self.items) >= MAX_PROBLEMS:
            self.dropped += 1
            return
        self.items.append(Problem(where, code, severity, params))

    @property
    def errors(self) -> int:
        return sum(1 for p in self.items if p.severity == ERROR)

    @property
    def warnings(self) -> int:
        return sum(1 for p in self.items if p.severity != ERROR) + (1 if self.dropped else 0)


# --- showing values from the input -------------------------------------------------------

_HIDDEN_CATEGORIES = ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp")


def shown(value: Any, limit: int = MAX_SHOWN) -> str:
    """A value from the input, safe to print: no control, hidden or bidi characters, short."""
    text = value if isinstance(value, str) else str(value)
    out = []
    for ch in text[: limit + 1]:
        if unicodedata.category(ch) in _HIDDEN_CATEGORIES:
            out.append(f"\\u{ord(ch):04x}" if ord(ch) <= 0xFFFF else f"\\U{ord(ch):08x}")
        else:
            out.append(ch)
    s = "".join(out)
    if len(text) > limit:
        s = s[:limit] + "..."
    return s


def _fill(key: str, params: Mapping[str, Any], t: Translator) -> str:
    safe = {k: (shown(v, 200) if isinstance(v, str) else v) for k, v in params.items()}
    try:
        return t(M.get(key, key)).format(**safe)
    except (KeyError, IndexError, ValueError):
        return M.get(key, key)


def format_problem(p: Problem, t: Translator = ENGLISH, path: str | None = None) -> str:
    params = dict(p.params)
    params["where"] = p.where
    where = f"{shown(path, 300)}: " if path else ""
    return f"{where}{p.severity}: [{p.code}] {_fill(p.code, params, t)}"


def format_input_error(e: InputError, t: Translator = ENGLISH) -> str:
    return _fill(e.key, e.params, t)


# --- reading files -----------------------------------------------------------------------


def _open_regular(path: str) -> int:
    """Open a regular file without following a link and without blocking on a FIFO."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    flags |= getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        raise InputError("missing") from None
    except PermissionError:
        raise InputError("denied") from None
    except OSError as e:
        if getattr(e, "errno", None) in (40, 62):  # ELOOP: a symbolic link
            raise InputError("not_regular") from None
        raise InputError("cannot_read", why=type(e).__name__) from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise InputError("not_regular")
    except BaseException:
        os.close(fd)
        raise
    return fd


def read_bytes(path: str, limit: int) -> bytes:
    if path == "-":
        return _read_stdin(limit)
    fd = _open_regular(path)
    try:
        chunks = []
        total = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise InputError("too_big", limit=limit)
            chunks.append(chunk)
        return b"".join(chunks)
    except OSError as e:
        raise InputError("cannot_read", why=type(e).__name__) from None
    finally:
        os.close(fd)


def _read_stdin(limit: int) -> bytes:
    try:
        data = sys.stdin.buffer.read(limit + 1)
    except (OSError, ValueError, AttributeError) as e:
        raise InputError("bad_stdin", why=type(e).__name__) from None
    if len(data) > limit:
        raise InputError("too_big", limit=limit)
    return data


def _nesting(text: str) -> int:
    """Deepest [ or { nesting in values, ignoring strings and comments."""
    depth = best = 0
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch == "#":
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        if ch in "\"'":
            quote = text[i : i + 3] if text[i : i + 3] in ('"""', "'''") else ch
            j = i + len(quote)
            while j < n:
                if text[j] == "\\" and quote[0] == '"':
                    j += 2
                    continue
                if text.startswith(quote, j):
                    j += len(quote)
                    break
                if text[j] == "\n" and len(quote) == 1:
                    break
                j += 1
            i = j
            continue
        if ch in "[{":
            # A table header starts a line; its brackets are not nesting of a value.
            if ch == "[" and text[text.rfind("\n", 0, i) + 1 : i].strip() == "":
                i += 1
                continue
            depth += 1
            best = max(best, depth)
        elif ch in "]}":
            depth = max(0, depth - 1)
        i += 1
    return best


_LINE_IN_ERROR = re.compile(r"\(at line (\d+)|\(line (\d+) column \d+\)")


def _error_line(message: str) -> int:
    m = _LINE_IN_ERROR.search(message)
    if not m:
        return 0
    return int(m.group(1) or m.group(2))


def parse_toml(data: bytes, limit: int) -> dict[str, Any]:
    """Bytes to a TOML document. Raises InputError when it cannot be parsed."""
    if len(data) > limit:
        raise InputError("too_big", limit=limit)
    if data.startswith(b"\xef\xbb\xbf"):
        raise InputError("bom")
    if b"\x00" in data:
        raise InputError("nul")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise InputError("bad_utf8") from None
    for number, line in enumerate(text.split("\n"), 1):
        if len(line.encode("utf-8")) > MAX_LINE:
            raise InputError("long_line", line=number, limit=MAX_LINE)
    if _nesting(text) > MAX_DEPTH:
        raise InputError("deep", limit=MAX_DEPTH)
    try:
        return tomllib.loads(text)
    except RecursionError:
        raise InputError("too_nested") from None
    except tomllib.TOMLDecodeError as e:
        message = str(e)
        line = _error_line(message)
        if "twice" in message or "overwrite" in message or "duplicate" in message.lower():
            raise InputError("duplicate", line=line) from None
        raise InputError("bad_toml", line=line, why=message) from None
    except (ValueError, TypeError, MemoryError) as e:
        # e.g. an integer with more digits than Python converts
        raise InputError("bad_toml", line=0, why=type(e).__name__) from None


# --- time --------------------------------------------------------------------------------

# ASCII digits only: [0-9], not \d, so lookalike digits (full-width, Arabic-Indic) are refused.
_TIME = re.compile(
    r"(?P<y>[0-9]{4})-(?P<mo>[0-9]{2})-(?P<d>[0-9]{2})"
    r"(?:[T ](?P<h>[0-9]{2}):(?P<mi>[0-9]{2})(?::(?P<s>[0-9]{2})(?:\.(?P<f>[0-9]{1,6}))?)?"
    r"(?P<z>Z|z|[+-][0-9]{2}:[0-9]{2})?)?"
)
_DATE = re.compile(r"(?P<y>[0-9]{4})-(?P<mo>[0-9]{2})-(?P<d>[0-9]{2})")
_ZONE = re.compile(r"[A-Za-z][A-Za-z0-9_+\-/]{0,63}")

# Used only when the system has no time zone data: fixed rules would be wrong, so named
# zones other than UTC are refused with a clear message.
_UTC_NAMES = ("UTC", "Etc/UTC", "GMT", "Etc/GMT", "Z")


def get_zone(name: str) -> datetime.tzinfo:
    if not isinstance(name, str) or not _ZONE.fullmatch(name) or ".." in name:
        raise InputError("unknown_zone", zone=name if isinstance(name, str) else "?")
    if name in _UTC_NAMES:
        return UTC
    if ZoneInfo is None:
        raise InputError("no_zoneinfo")
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        if not _have_tzdata():
            raise InputError("no_tzdata") from None
        raise InputError("unknown_zone", zone=name) from None


def _have_tzdata() -> bool:
    for base in ("/usr/share/zoneinfo", "/usr/lib/zoneinfo", "/etc/zoneinfo"):
        if os.path.isdir(os.path.join(base, "Europe")):
            return True
    try:
        import tzdata  # noqa: F401  (optional, not a dependency)

        return True
    except ImportError:
        return False


def _offset_text(delta: datetime.timedelta) -> str:
    total = int(delta.total_seconds())
    sign = "+" if total >= 0 else "-"
    total = abs(total)
    return f"{sign}{total // 3600:02d}:{(total % 3600) // 60:02d}"


def parse_time(
    value: Any, tz: str | None = None, what: str = "the time"
) -> tuple[datetime.datetime, str | None]:
    """An ISO 8601 time to an aware UTC datetime, and the zone used for display (or None).

    Raises InputError. A date without a time means 00:00.
    """
    if isinstance(value, datetime.datetime):
        if not MIN_YEAR <= value.year <= MAX_YEAR:
            raise InputError("year_range", what=what, lo=MIN_YEAR, hi=MAX_YEAR)
        if value.tzinfo is None:
            value = value.isoformat()
        else:
            return value.astimezone(UTC), None
    elif isinstance(value, datetime.date):
        value = value.isoformat()
    if not isinstance(value, str):
        raise InputError("bad_time", what=what)
    if len(value) > MAX_TIME:
        raise InputError("bad_time", what=what)
    m = _TIME.fullmatch(value)
    if not m:
        raise InputError("bad_time", what=what)
    y, mo, d = int(m["y"]), int(m["mo"]), int(m["d"])
    h = int(m["h"] or 0)
    mi = int(m["mi"] or 0)
    s = int(m["s"] or 0)
    micro = int((m["f"] or "0").ljust(6, "0"))
    if not MIN_YEAR <= y <= MAX_YEAR:
        raise InputError("year_range", what=what, lo=MIN_YEAR, hi=MAX_YEAR)
    try:
        naive = datetime.datetime(y, mo, d, h, mi, s, micro)
    except ValueError:
        raise InputError("not_a_moment", what=what) from None
    z = m["z"]
    zone = get_zone(tz) if tz is not None else None
    if z is not None:
        if z in ("Z", "z"):
            off = datetime.timedelta(0)
        else:
            oh, om = int(z[1:3]), int(z[4:6])
            if oh > 23 or om > 59:
                raise InputError("bad_time", what=what)
            off = datetime.timedelta(hours=oh, minutes=om)
            if z[0] == "-":
                off = -off
        try:
            return naive.replace(tzinfo=datetime.timezone(off)).astimezone(UTC), tz
        except (OverflowError, ValueError):
            raise InputError("year_range", what=what, lo=MIN_YEAR, hi=MAX_YEAR) from None
    if zone is None or zone is UTC:
        return naive.replace(tzinfo=UTC), tz
    first = naive.replace(tzinfo=zone, fold=0)
    second = naive.replace(tzinfo=zone, fold=1)
    back_first = first.astimezone(UTC).astimezone(zone).replace(tzinfo=None)
    back_second = second.astimezone(UTC).astimezone(zone).replace(tzinfo=None)
    if back_first != naive and back_second != naive:
        raise InputError("nonexistent", what=what, zone=tz)
    if first.utcoffset() != second.utcoffset() and back_first == naive and back_second == naive:
        raise InputError("ambiguous", what=what, zone=tz)
    chosen = first if back_first == naive else second
    return chosen.astimezone(UTC), tz


def parse_date(value: Any) -> datetime.date | None:
    if isinstance(value, datetime.datetime):
        return None
    if isinstance(value, datetime.date):
        d = value
    elif isinstance(value, str) and _DATE.fullmatch(value):
        try:
            d = datetime.date(int(value[0:4]), int(value[5:7]), int(value[8:10]))
        except ValueError:
            return None
    else:
        return None
    if not MIN_YEAR <= d.year <= MAX_YEAR:
        return None
    return d


def add_months(moment: datetime.datetime, months: int) -> datetime.datetime:
    """Calendar months later, in UTC; the day is cut to the end of the target month."""
    total = moment.month - 1 + months
    year = moment.year + total // 12
    month = total % 12 + 1
    day = min(moment.day, calendar.monthrange(year, month)[1])
    return moment.replace(year=year, month=month, day=day)


def fmt(moment: datetime.datetime | None) -> str:
    if moment is None:
        return "-"
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# --- config ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Config:
    applies_from: datetime.date | None = None
    early_warning_hours: int = 24
    notification_hours: int = 72
    final_vulnerability_days: int = 14
    final_incident_months: int = 1


DEFAULT_CONFIG_VALUES = Config()

_CONFIG_TABLES: dict[str, tuple[str, int]] = {
    "early_warning": ("hours", MAX_HOURS),
    "notification": ("hours", MAX_HOURS),
    "final_vulnerability": ("days", MAX_DAYS),
    "final_incident": ("months", MAX_MONTHS),
}


def check_config(doc: Mapping[str, Any], probs: Problems) -> Config:
    for key in doc:
        if key not in ("version", "applies_from", *_CONFIG_TABLES):
            probs.add(shown(key), "unknown_key")
    if "version" not in doc:
        probs.add("version", "missing_version")
    elif type(doc["version"]) is not int or doc["version"] != 1:
        probs.add("version", "bad_version")
    applies = None
    if "applies_from" in doc:
        raw = doc["applies_from"]
        applies = parse_date(raw) if isinstance(raw, (str, datetime.date)) else None
        if applies is None:
            probs.add("applies_from", "bad_date", key="applies_from")
    values: dict[str, int] = {}
    for table, (key, limit) in _CONFIG_TABLES.items():
        values[table] = getattr(DEFAULT_CONFIG_VALUES, f"{table}_{key}")
        if table not in doc:
            continue
        body = doc[table]
        if not isinstance(body, Mapping):
            probs.add(table, "not_table")
            continue
        for k in body:
            if k != key:
                probs.add(f"{table}.{shown(k)}", "unknown_key")
        if key not in body:
            probs.add(table, "missing_key", key=key)
            continue
        v = body[key]
        if type(v) is not int:
            probs.add(table, "not_int", key=key)
        elif not 1 <= v <= limit:
            probs.add(table, "out_of_range", key=key, limit=limit)
        else:
            values[table] = v
    if values["notification"] < values["early_warning"]:
        probs.add("notification.hours", "out_of_range", key="hours", limit=values["early_warning"])
    return Config(
        applies_from=applies,
        early_warning_hours=values["early_warning"],
        notification_hours=values["notification"],
        final_vulnerability_days=values["final_vulnerability"],
        final_incident_months=values["final_incident"],
    )


def load_config(path: str) -> tuple[Config, Problems]:
    doc = parse_toml(read_bytes(path, MAX_CONFIG_BYTES), MAX_CONFIG_BYTES)
    probs = Problems()
    return check_config(doc, probs), probs


# --- events ------------------------------------------------------------------------------


@dataclass
class Event:
    id: str
    kind: str
    aware: datetime.datetime
    zone: str | None = None
    fix: datetime.datetime | None = None
    notified: datetime.datetime | None = None
    sent: tuple[str, ...] = ()


_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_EVENT_KEYS = ("id", "kind", "aware", "timezone", "fix_available", "notified", "sent")


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    return "".join(ch for ch in text if unicodedata.category(ch) != "Cf").strip().lower()


def _event_time(
    body: Mapping[str, Any], key: str, zone: str | None, where: str, probs: Problems
) -> datetime.datetime | None:
    if key not in body:
        return None
    try:
        return parse_time(body[key], zone, what=key)[0]
    except InputError as e:
        probs.add(where, "event_bad_time", why=format_input_error(e))
        return None


def check_events(
    doc: Mapping[str, Any], probs: Problems, command_line: bool = False
) -> list[Event]:
    for key in doc:
        if key not in ("version", "events"):
            probs.add(shown(key), "unknown_key")
    if "version" not in doc:
        probs.add("version", "missing_version")
    elif type(doc["version"]) is not int or doc["version"] != 1:
        probs.add("version", "bad_version")
    raw = doc.get("events", [])
    if not isinstance(raw, list):
        probs.add("events", "events_not_array")
        return []
    if len(raw) > MAX_EVENTS:
        probs.add("events", "too_many_events", limit=MAX_EVENTS)
        return []
    events: list[Event] = []
    seen: set[str] = set()
    for n, body in enumerate(raw, 1):
        where = "command line" if command_line else f"events[{n}]"
        before = probs.errors
        if not isinstance(body, Mapping):
            probs.add(where, "not_table")
            continue
        for k in body:
            if k not in _EVENT_KEYS:
                probs.add(f"{where}: {shown(k)}", "unknown_key")
        ident = body.get("id")
        if not isinstance(ident, str) or not _ID.fullmatch(ident):
            probs.add(where, "bad_id", limit=MAX_ID)
            ident = f"event-{n}"
        elif ident in seen:
            probs.add(where, "duplicate_id", id=ident)
        else:
            seen.add(ident)
        kind = body.get("kind")
        if not isinstance(kind, str) or kind not in KINDS:
            like = None
            if isinstance(kind, str):
                like = next((k for k in KINDS if _fold(kind) == k), None)
            if like:
                probs.add(where, "lookalike_kind", kind=like)
            else:
                probs.add(where, "bad_kind")
            kind = ""
        zone = body.get("timezone")
        if zone is not None:
            if not isinstance(zone, str):
                probs.add(where, "not_string", key="timezone")
                zone = None
            else:
                try:
                    get_zone(zone)
                except InputError as e:
                    probs.add(where, "event_bad_time", why=format_input_error(e))
                    zone = None
        if "aware" not in body:
            probs.add(where, "missing_key", key="aware")
            aware = None
        else:
            aware = _event_time(body, "aware", zone, where, probs)
        fix = _event_time(body, "fix_available", zone, where, probs)
        notified = _event_time(body, "notified", zone, where, probs)
        sent: tuple[str, ...] = ()
        if "sent" in body:
            raw_sent = body["sent"]
            if not isinstance(raw_sent, list) or any(
                not isinstance(s, str) or s not in STEPS for s in raw_sent
            ):
                probs.add(where, "bad_sent")
            else:
                sent = tuple(dict.fromkeys(raw_sent))
        if aware is not None:
            if fix is not None and fix < aware:
                probs.add(where, "fix_before_aware")
            if notified is not None and notified < aware:
                probs.add(where, "notified_before_aware")
        if probs.errors == before and aware is not None and kind:
            events.append(Event(ident, kind, aware, zone, fix, notified, sent))
    return events


def load_events(path: str) -> tuple[list[Event], Problems]:
    doc = parse_toml(read_bytes(path, MAX_EVENTS_BYTES), MAX_EVENTS_BYTES)
    probs = Problems()
    return check_events(doc, probs), probs


# --- deadlines ---------------------------------------------------------------------------


@dataclass
class Step:
    name: str
    due: datetime.datetime | None
    sent: bool
    state: str = ""
    left: datetime.timedelta | None = None


@dataclass
class Result:
    event: Event
    now: datetime.datetime
    steps: list[Step]
    problems: Problems

    @property
    def overdue(self) -> bool:
        return any(s.state == "overdue" for s in self.steps)

    def next_step(self) -> Step | None:
        for s in self.steps:
            if not s.sent:
                return s
        return None


def compute(event: Event, config: Config, now: datetime.datetime) -> Result:
    probs = Problems()
    where = event.id
    aware = event.aware
    early = aware + datetime.timedelta(hours=config.early_warning_hours)
    notif = aware + datetime.timedelta(hours=config.notification_hours)
    final: datetime.datetime | None
    if event.kind == "vulnerability":
        if event.notified is not None:
            probs.add(where, "notified_for_vuln", WARNING)
        if event.fix is None:
            final = None
            if "final_report" in event.sent:
                probs.add(where, "final_without_fix", WARNING)
            else:
                probs.add(where, "no_fix", WARNING)
        else:
            final = event.fix + datetime.timedelta(days=config.final_vulnerability_days)
        if event.fix is not None and event.fix < aware:
            probs.add(where, "fix_before_aware")
    else:
        if event.fix is not None:
            probs.add(where, "fix_for_incident", WARNING)
        if event.notified is not None:
            if event.notified < aware:
                probs.add(where, "notified_before_aware")
            base = event.notified
        else:
            base = notif
            probs.add(where, "month_from_due", WARNING)
        final = add_months(base, config.final_incident_months)
    if config.applies_from is not None and aware.date() < config.applies_from:
        probs.add(where, "before_applies", WARNING, date=config.applies_from.isoformat())
    if aware > now:
        probs.add(where, "aware_in_future", WARNING)
    steps = []
    for name, due in zip(STEPS, (early, notif, final), strict=True):
        sent = name in event.sent
        step = Step(name, due, sent)
        if due is None:
            step.state = "sent" if sent else "unknown"
        else:
            step.left = due - now
            # Exactly at the deadline the step is still open: "within 24 hours".
            if sent:
                step.state = "sent"
            else:
                step.state = "overdue" if now > due else "open"
        steps.append(step)
    for i, s in enumerate(steps):
        if s.sent:
            for earlier in steps[:i]:
                if not earlier.sent:
                    probs.add(
                        where, "sent_out_of_order", WARNING, step=s.name, earlier=earlier.name
                    )
                    break
    return Result(event, now, steps, probs)


def _span(delta: datetime.timedelta) -> dict[str, int]:
    total = int(abs(delta).total_seconds()) // 60
    return {"days": total // 1440, "hours": (total % 1440) // 60, "minutes": total % 60}


def _left_text(step: Step, t: Translator) -> str:
    if step.left is None:
        return "-"
    if step.left < datetime.timedelta(0):
        return t(M["late"]).format(**_span(step.left))
    return t(M["left"]).format(**_span(step.left))


def _local(event: Event) -> tuple[str, str] | None:
    if not event.zone or event.zone in _UTC_NAMES:
        return None
    try:
        zone = get_zone(event.zone)
    except InputError:
        return None
    local = event.aware.astimezone(zone)
    off = local.utcoffset() or datetime.timedelta(0)
    return local.strftime("%Y-%m-%dT%H:%M:%S") + _offset_text(off), event.zone


def render(result: Result, config: Config, t: Translator = ENGLISH) -> str:
    e = result.event
    out = [t(M["title"])]
    out.append(t(M["event_line"]).format(id=shown(e.id), kind=t(M["kind_" + e.kind])))
    local = _local(e)
    if local:
        out.append(
            t(M["aware_local"]).format(utc=fmt(e.aware), local=local[0], zone=shown(local[1]))
        )
    else:
        out.append(t(M["aware_line"]).format(utc=fmt(e.aware)))
    out.append(t(M["now_line"]).format(utc=fmt(result.now)))
    if e.kind == "vulnerability" and e.fix is not None:
        out.append(t(M["fix_line"]).format(utc=fmt(e.fix)))
    if e.kind == "incident" and e.notified is not None:
        out.append(t(M["notified_line"]).format(utc=fmt(e.notified)))
    rows = [(t(M["col_step"]), t(M["col_due"]), t(M["col_left"]), t(M["col_state"]))]
    for s in result.steps:
        rows.append(
            (
                t(M["step_" + s.name]),
                fmt(s.due) if s.due is not None else "-",
                _left_text(s, t) if not s.sent else "-",
                t(M["state_" + s.state]),
            )
        )
    widths = [max(len(r[i]) for r in rows) for i in range(4)]
    for r in rows:
        out.append("  ".join(r[i].ljust(widths[i]) for i in range(4)).rstrip())
    nxt = result.next_step()
    if nxt is None:
        out.append(t(M["all_sent"]))
    elif nxt.due is None:
        out.append(t(M["next_unknown"]).format(step=t(M["step_" + nxt.name])))
    elif nxt.state == "overdue":
        out.append(
            t(M["next_overdue"]).format(
                step=t(M["step_" + nxt.name]), due=fmt(nxt.due), late=_left_text(nxt, t)
            )
        )
    else:
        out.append(
            t(M["next_step"]).format(
                step=t(M["step_" + nxt.name]), due=fmt(nxt.due), left=_left_text(nxt, t)
            )
        )
    if nxt is not None:
        out.append(t(M["what_" + nxt.name]))
        out.append(t(M["where_send"]))
    if config.applies_from is not None:
        out.append(t(M["applies"]).format(date=config.applies_from.isoformat()))
    else:
        out.append(t(M["applies_unknown"]))
    out.append(t(M["not_advice"]))
    return "\n".join(out) + "\n"


def result_json(result: Result, config: Config) -> dict[str, Any]:
    e = result.event
    nxt = result.next_step()
    return {
        "id": e.id,
        "kind": e.kind,
        "aware_utc": fmt(e.aware),
        "timezone": e.zone,
        "fix_available_utc": fmt(e.fix) if e.fix is not None else None,
        "notified_utc": fmt(e.notified) if e.notified is not None else None,
        "now_utc": fmt(result.now),
        "steps": [
            {
                "step": s.name,
                "due_utc": fmt(s.due) if s.due is not None else None,
                "state": s.state,
                "sent": s.sent,
                "seconds_left": int(s.left.total_seconds()) if s.left is not None else None,
            }
            for s in result.steps
        ],
        "next": nxt.name if nxt is not None else None,
        "applies_from": config.applies_from.isoformat() if config.applies_from else None,
        "legal_advice": False,
    }


def problem_json(p: Problem, t: Translator) -> dict[str, Any]:
    return {
        "where": p.where,
        "code": p.code,
        "severity": p.severity,
        "message": _fill(p.code, {**p.params, "where": p.where}, t),
    }


# --- command line ------------------------------------------------------------------------


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Any:
        self.print_usage(sys.stderr)
        print(f"{shown(self.prog, 80)}: error: {shown(message, 300)}", file=sys.stderr)
        raise SystemExit(2)


def _flag_on(env: Mapping[str, str]) -> bool:
    return env.get(ENV_FLAG, "").strip().lower() in ("1", "true", "yes", "on")


HELP_NOTE = (
    "Deadline guidance only, not legal advice. The tool sends nothing. "
    "Switched off unless VILNA_CRA_CLOCK=1."
)


def build_parser() -> argparse.ArgumentParser:
    p = _Parser(
        prog="cra_clock.py",
        description=(
            "CRA Article 14 reporting deadlines (early warning 24 h, notification 72 h, "
            "final report 14 days after a fix or one month for an incident), counted in UTC. "
            + HELP_NOTE
        ),
    )
    sub = p.add_subparsers(dest="command", metavar="{deadlines,next,list}")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", help="deadline table (default: tools/cra_clock.toml)")
    common.add_argument("--now", help="the current time, for checks (default: the system clock)")
    common.add_argument("--json", action="store_true", help="machine-readable output")
    common.add_argument("--lang", help="language of the messages, one of the 15")
    common.add_argument("--localedir", help="where the gettext catalogues are")
    common.add_argument("--strict", action="store_true", help="warnings also give exit code 1")

    d = sub.add_parser(
        "deadlines", parents=[common], help="deadlines of one event given on the command line"
    )
    d.add_argument("--kind", help="vulnerability or incident")
    d.add_argument("--aware", help="when we became aware (ISO 8601)")
    d.add_argument("--tz", help="IANA zone of times without an offset, e.g. Europe/Madrid")
    d.add_argument("--fix", help="vulnerability: when a fix became available")
    d.add_argument("--notified", help="incident: when the notification was submitted")
    d.add_argument(
        "--sent", action="append", default=[], choices=STEPS, help="a step already submitted"
    )
    d.add_argument("--id", default="event", help="a name for the event")

    n = sub.add_parser(
        "next", parents=[common], help="what to send next for an event in the events file"
    )
    n.add_argument("event", help="the id of the event")
    n.add_argument("--events", help="events file (default: tools/cra_events.toml)")

    ls = sub.add_parser(
        "list", parents=[common], help="the events in the events file and their next step"
    )
    ls.add_argument("--events", help="events file (default: tools/cra_events.toml)")
    return p


def _system_now() -> datetime.datetime:
    return datetime.datetime.now(UTC)


def _fail(message: str, t: Translator, as_json: bool, code: int, key: str = "") -> int:
    if as_json:
        print(
            json.dumps(
                {"ok": False, "exit": code, "error": key, "message": message},
                ensure_ascii=False,
            )
        )
    else:
        print(message, file=sys.stderr)
    return code


def _report_problems(
    problems: Problems, t: Translator, as_json: bool, path: str | None, code: int = 1
) -> None:
    if as_json:
        print(
            json.dumps(
                {
                    "ok": False,
                    "exit": code,
                    "problems": [problem_json(p, t) for p in problems.items],
                    "errors": problems.errors,
                    "warnings": problems.warnings,
                },
                ensure_ascii=False,
                indent=1,
            )
        )
    else:
        for p in problems.items:
            print(format_problem(p, t, path), file=sys.stderr)


def _malformed(problems: Problems) -> bool:
    """A command-line time or zone that cannot be read is a usage error (exit 2)."""
    words = (
        "not a date",
        "not a real",
        "outside the years",
        "unknown time zone",
        "no time zone data",
        "does not exist",
        "exists twice",
        "is not the offset",
    )
    return any(
        p.code == "event_bad_time" and any(w in str(p.params.get("why", "")) for w in words)
        for p in problems.items
    ) or any(p.code in ("bad_kind", "lookalike_kind", "bad_id") for p in problems.items)


def main(
    argv: Sequence[str] | None = None,
    env: Mapping[str, str] | None = None,
    now: datetime.datetime | None = None,
) -> int:
    env = os.environ if env is None else env
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    try:
        args = parser.parse_args(raw_argv)
    except SystemExit as e:
        return 0 if e.code == 0 else 2
    wants_help = "-h" in raw_argv or "--help" in raw_argv
    t = ENGLISH
    lang = getattr(args, "lang", None)
    if lang is not None:
        if lang not in LANGUAGES:
            print(ENGLISH(M["bad_lang"]), file=sys.stderr)
            return 2
        t = Translator(lang, args.localedir)
    if wants_help:
        return 0
    if not _flag_on(env):
        print(t(M["switched_off"]), file=sys.stderr)
        return 2
    if args.command is None:
        parser.print_usage(sys.stderr)
        print(
            "cra_clock.py: error: a command is required: deadlines, next or list",
            file=sys.stderr,
        )
        return 2
    as_json = bool(args.json)

    # now
    if args.now is not None:
        try:
            current = parse_time(args.now, None, what="--now")[0]
        except InputError as e:
            return _fail(t(M["bad_now"]).format(why=format_input_error(e, t)), t, as_json, 2, e.key)
    else:
        current = now if now is not None else _system_now()
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)
    current = current.astimezone(UTC)

    # config
    config_path = args.config if args.config is not None else str(DEFAULT_CONFIG)
    try:
        config, cprobs = load_config(config_path)
    except InputError as e:
        return _fail(f"{shown(config_path, 300)}: {format_input_error(e, t)}", t, as_json, 2, e.key)
    problems = Problems()
    for p in cprobs.items:
        problems.add(p.where, p.code, p.severity, **dict(p.params))
    if cprobs.errors:
        _report_problems(problems, t, as_json, config_path)
        if not as_json:
            print(t(M["config_errors"]), file=sys.stderr)
        return 1

    events: list[Event] = []
    source: str | None = None
    if args.command == "deadlines":
        if args.kind is None:
            return _fail(t(M["need_kind"]), t, as_json, 2, "need_kind")
        if args.aware is None:
            return _fail(t(M["need_aware"]), t, as_json, 2, "need_aware")
        body: dict[str, Any] = {"id": args.id, "kind": args.kind, "aware": args.aware}
        if args.tz is not None:
            body["timezone"] = args.tz
        if args.fix is not None:
            body["fix_available"] = args.fix
        if args.notified is not None:
            body["notified"] = args.notified
        if args.sent:
            body["sent"] = list(args.sent)
        events = check_events({"version": 1, "events": [body]}, problems, command_line=True)
        if problems.errors:
            code = 2 if _malformed(problems) else 1
            _report_problems(problems, t, as_json, None, code)
            return code
    else:
        events_path = args.events if args.events is not None else str(DEFAULT_EVENTS)
        source = events_path
        if args.events is None and not DEFAULT_EVENTS.exists():
            return _fail(t(M["no_events_file"]), t, as_json, 2, "no_events_file")
        try:
            loaded, eprobs = load_events(events_path)
        except InputError as e:
            return _fail(
                f"{shown(events_path, 300)}: {format_input_error(e, t)}", t, as_json, 2, e.key
            )
        for p in eprobs.items:
            problems.add(p.where, p.code, p.severity, **dict(p.params))
        if eprobs.errors:
            _report_problems(problems, t, as_json, events_path)
            return 1
        if args.command == "next":
            if len(args.event) > MAX_ID or not _ID.fullmatch(args.event):
                return _fail(
                    t(M["unknown_event"]).format(id=shown(args.event)),
                    t,
                    as_json,
                    2,
                    "unknown_event",
                )
            events = [e for e in loaded if e.id == args.event]
            if not events:
                return _fail(
                    t(M["unknown_event"]).format(id=shown(args.event)),
                    t,
                    as_json,
                    2,
                    "unknown_event",
                )
        else:
            events = loaded

    results = [compute(e, config, current) for e in events]
    for r in results:
        for p in r.problems.items:
            problems.add(p.where, p.code, p.severity, **dict(p.params))
    errors = problems.errors
    warnings = problems.warnings
    overdue = any(r.overdue for r in results)
    bad = bool(errors or overdue or (args.strict and warnings))
    code = 1 if bad else 0
    if as_json:
        print(
            json.dumps(
                {
                    "ok": not bad,
                    "exit": code,
                    "events": [result_json(r, config) for r in results],
                    "problems": [problem_json(p, t) for p in problems.items],
                    "errors": errors,
                    "warnings": warnings,
                },
                ensure_ascii=False,
                indent=1,
            )
        )
    else:
        for p in problems.items:
            print(format_problem(p, t, source), file=sys.stderr)
        if problems.dropped:
            print(t(M["more_problems"]).format(count=problems.dropped), file=sys.stderr)
        for r in results:
            sys.stdout.write(render(r, config, t))
        if args.command == "list" and not results:
            print(t(M["list_title"]) + ": 0")
    return code


if __name__ == "__main__":
    sys.exit(main())
