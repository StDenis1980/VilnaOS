#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Grants calendar: a TOML list of grant deadlines to an iCalendar file (D191).

The TOML file lists public grant programmes: id, programme, link, deadline (date,
time, time zone), kind (LOI | application | decision | report), status (draft |
submitted | rejected | waiting) and a note. The tool writes an iCalendar file
(RFC 5545) with its own code, without libraries, and checks the calendar.

Reminders (VALARM) never fall on Shabbat at the chosen place: from Friday sunset
to Saturday sunset. Sunset is an APPROXIMATION computed offline with the NOAA
solar formula from latitude, longitude and the place's time zone; it can differ
from the real sunset by a few minutes, and it ignores the height of the horizon
and the weather. A safety margin (30 minutes by default) is added before Friday
sunset and after Saturday sunset. A reminder that would fall in that window is
moved earlier, to just before the window starts. Deadlines themselves are never
moved; a deadline on Shabbat is marked "attention: Shabbat".
The default place is Valencia, Spain (39.4699 N, 0.3763 W, Europe/Madrid).

Checks: a deadline in the past whose status is draft gives a warning; two
deadlines on the same day give a warning; every deadline is shown in its own
time zone and in the place's time zone (for example PT and CET).

Run: VILNA_GRANTS_CALENDAR=1 python3 tools/grants_calendar.py [FILE.toml] [--check]
Exit code: 0 no warnings, 1 warnings found, 2 wrong call, switched off, or the
input cannot be read.
"""

from __future__ import annotations

import argparse
import datetime as dt
import gettext
import math
import os
import re
import stat
import sys
import tomllib
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

sys.dont_write_bytecode = True
DOMAIN = "grants_calendar"
ENV_FLAG = "VILNA_GRANTS_CALENDAR"

MAX_BYTES = 1024 * 1024
MAX_ENTRIES = 2000
MAX_TEXT = 500
MAX_REMINDERS = 10
MAX_MARGIN = 240
DEFAULT_MARGIN = 30
DEFAULT_REMINDERS = (7, 1)
DEFAULT_LAT = 39.4699
DEFAULT_LON = -0.3763
DEFAULT_TZ = "Europe/Madrid"
DEFAULT_PLACE = "Valencia"
HERE = Path(__file__).resolve().parent
DEFAULT_FILE = HERE / "grants_calendar.toml"

KINDS = {
    "loi": "LOI",
    "LOI": "LOI",
    "application": "application",
    "заявка": "application",
    "solicitud": "application",
    "decision": "decision",
    "рішення": "decision",
    "decisión": "decision",
    "report": "report",
    "звіт": "report",
    "informe": "report",
}
STATUSES = {
    "draft": "draft",
    "чернетка": "draft",
    "borrador": "draft",
    "submitted": "submitted",
    "подано": "submitted",
    "enviada": "submitted",
    "rejected": "rejected",
    "відхилено": "rejected",
    "rechazada": "rejected",
    "waiting": "waiting",
    "чекаємо": "waiting",
    "en espera": "waiting",
}
ZONE_ALIASES = {
    "PT": "America/Los_Angeles",
    "PST": "America/Los_Angeles",
    "PDT": "America/Los_Angeles",
    "CET": "Europe/Madrid",
    "CEST": "Europe/Madrid",
    "UTC": "UTC",
    "GMT": "UTC",
}
FIELDS = frozenset({"id", "program", "url", "date", "time", "timezone", "kind", "status", "note"})
TOP = frozenset({"calendar", "grant"})
CAL_FIELDS = frozenset(
    {"place", "latitude", "longitude", "timezone", "margin_minutes", "remind_days"}
)


def N_(text: str) -> str:
    """Marks a sentence for gettext without translating it."""
    return text


M: dict[str, str] = {
    "switched_off": N_(
        "The grants calendar is switched off. Set VILNA_GRANTS_CALENDAR=1 to use it."
    ),
    "missing": N_("@path@: no such file."),
    "denied": N_("@path@: permission denied."),
    "not_regular": N_("@path@: not a regular file (a link, a folder or a device)."),
    "cannot_read": N_("@path@: cannot read (@why@)."),
    "too_big": N_("@path@: larger than the limit of @limit@ bytes."),
    "not_utf8": N_("@path@: not valid UTF-8."),
    "nul": N_("@path@: contains NUL bytes."),
    "bad_toml": N_("@path@: not valid TOML (@why@)."),
    "bad_shape": N_("@path@: @why@."),
    "too_many": N_("@path@: more than @limit@ grants."),
    "bad_entry": N_("@path@: grant @line@: @why@."),
    "bad_place": N_(
        "The place needs a latitude from -66 to 66, a longitude from -180 to 180 "
        "and a known time zone."
    ),
    "bad_margin": N_("--margin must be from 0 to @limit@ minutes."),
    "bad_remind": N_("--remind must be a list of 0 to @limit@ whole days from 0 to 365."),
    "bad_today": N_("--today must be a date YYYY-MM-DD."),
    "two_modes": N_("--check and --stdout cannot be used together."),
    "cannot_write": N_("@path@: cannot write (@why@)."),
}
M = {k: re.sub(r"@([a-z_]+)@", r"{\1}", v) for k, v in M.items()}
_PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")


class Translator:
    """gettext of the domain; without a catalogue the English key is used."""

    def __init__(self, lang: str | None = None, localedir: str | None = None) -> None:
        try:
            self._t: gettext.NullTranslations = gettext.translation(
                DOMAIN, localedir=localedir, languages=[lang] if lang else None, fallback=True
            )
        except (OSError, ValueError):
            self._t = gettext.NullTranslations()

    def __call__(self, text: str) -> str:
        got = self._t.gettext(text)
        if not isinstance(got, str):
            return text
        if sorted(_PLACEHOLDER.findall(got)) != sorted(_PLACEHOLDER.findall(text)):
            return text
        return got


class InputError(Exception):
    """The input cannot be read; the exit code is 2."""

    def __init__(self, key: str, **values: object) -> None:
        super().__init__(key)
        self.key = key
        self.values = values

    def text(self, t: Translator) -> str:
        template = t(M[self.key])
        values = {
            k: shown(str(v)) if k in ("path", "why", "value") else v for k, v in self.values.items()
        }
        try:
            return template.format(**values)
        except (KeyError, IndexError, ValueError):
            return M[self.key].format(**values)


def enabled(env: dict[str, str] | None = None) -> bool:
    env = os.environ if env is None else env
    return env.get(ENV_FLAG, "").strip().lower() in ("1", "true", "yes", "on")


_HIDDEN = frozenset({"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"})


def shown(value: object, limit: int = 120) -> str:
    """Text safe for a terminal: hidden characters as \\uXXXX."""
    text = value if isinstance(value, str) else str(value)
    out = []
    for ch in text:
        if ch != " " and (unicodedata.category(ch) in _HIDDEN or not ch.isprintable()):
            code = ord(ch)
            out.append(f"\\u{code:04x}" if code <= 0xFFFF else f"\\U{code:08x}")
        else:
            out.append(ch)
    result = "".join(out)
    return result[:limit] + "..." if len(result) > limit else result


# --- reading -----------------------------------------------------------------------------


def read_regular(path: str, limit: int = MAX_BYTES) -> bytes:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    flags |= getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        raise InputError("missing", path=path) from None
    except PermissionError:
        raise InputError("denied", path=path) from None
    except OSError as e:
        if getattr(e, "errno", None) in (40, 62):
            raise InputError("not_regular", path=path) from None
        raise InputError("cannot_read", path=path, why=type(e).__name__) from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise InputError("not_regular", path=path)
        if st.st_size > limit:
            raise InputError("too_big", path=path, limit=limit)
        chunks = []
        total = 0
        while True:
            chunk = os.read(fd, 1 << 16)
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise InputError("too_big", path=path, limit=limit)
            chunks.append(chunk)
        return b"".join(chunks)
    except OSError as e:
        raise InputError("cannot_read", path=path, why=type(e).__name__) from None
    finally:
        os.close(fd)


# --- the calendar ------------------------------------------------------------------------


@dataclass
class Place:
    name: str = DEFAULT_PLACE
    lat: float = DEFAULT_LAT
    lon: float = DEFAULT_LON
    tz: str = DEFAULT_TZ


@dataclass
class Grant:
    id: str
    program: str
    url: str
    date: dt.date
    time: dt.time | None
    tz_label: str
    zone: ZoneInfo
    kind: str
    status: str
    note: str
    index: int

    def local(self) -> dt.datetime:
        """The deadline as an aware datetime in its own zone; 23:59 when no time is given."""
        t = self.time if self.time is not None else dt.time(23, 59)
        return dt.datetime.combine(self.date, t, tzinfo=self.zone)


def zone_of(label: str) -> ZoneInfo:
    text = label.strip()
    name = ZONE_ALIASES.get(text.upper(), text) if len(text) <= 4 else text
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError("unknown time zone") from None


def text_field(rec: dict, key: str, required: bool, limit: int = MAX_TEXT) -> str:
    value = rec.get(key)
    if value is None:
        if required:
            raise ValueError(f"no {key}")
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{key} is not text")
    value = value.strip()
    if required and not value:
        raise ValueError(f"{key} is empty")
    if len(value) > limit:
        raise ValueError(f"{key} is longer than {limit} characters")
    return value


def parse_grant(rec: object, index: int) -> Grant:
    if not isinstance(rec, dict):
        raise ValueError("not a table")
    for key in rec:
        if key not in FIELDS:
            raise ValueError(f"unknown field {shown(key, 40)}")
    gid = text_field(rec, "id", True, 80)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", gid):
        raise ValueError("id must be letters, digits, dot, dash or underscore")
    program = text_field(rec, "program", True)
    url = text_field(rec, "url", False, 300)
    if url.casefold() == "unknown":
        url = ""
    if url and not re.fullmatch(r"https://[^\s<>\"\\]+", url):
        raise ValueError("url must start with https:// and have no spaces")
    date = rec.get("date")
    if isinstance(date, dt.datetime):
        raise ValueError("date must be a date without a time")
    if isinstance(date, str):
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date.strip()):
            raise ValueError("date must be YYYY-MM-DD or unknown")
        try:
            date = dt.date.fromisoformat(date.strip())
        except ValueError:
            raise ValueError("date is not a real date") from None
    if not isinstance(date, dt.date):
        raise ValueError("no date")
    time = rec.get("time")
    if isinstance(time, str):
        text = time.strip()
        if text.casefold() in ("", "unknown"):
            time = None
        elif re.fullmatch(r"\d{2}:\d{2}", text):
            try:
                time = dt.time.fromisoformat(text)
            except ValueError:
                raise ValueError("time is not a real time") from None
        else:
            raise ValueError("time must be HH:MM or unknown")
    elif time is not None and not isinstance(time, dt.time):
        raise ValueError("time must be HH:MM or unknown")
    tz_label = text_field(rec, "timezone", True, 60)
    tz_unknown = tz_label.casefold() == "unknown"
    if tz_unknown:
        tz_label = "UTC"
    try:
        zone = zone_of(tz_label)
    except ValueError:
        raise ValueError(f"unknown time zone {shown(tz_label, 40)}") from None
    kind_raw = text_field(rec, "kind", True, 40)
    kind = KINDS.get(kind_raw) or KINDS.get(kind_raw.casefold())
    if kind is None:
        raise ValueError("kind must be LOI, application, decision or report")
    status_raw = text_field(rec, "status", True, 40)
    status = STATUSES.get(status_raw.casefold())
    if status is None:
        raise ValueError("status must be draft, submitted, rejected or waiting")
    note = text_field(rec, "note", False)
    if tz_unknown:
        tz_label = "UTC (zone unknown)"
    return Grant(gid, program, url, date, time, tz_label, zone, kind, status, note, index)


def number(value: object, lo: float, hi: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("not a number")
    value = float(value)
    if not math.isfinite(value) or not lo <= value <= hi:
        raise ValueError("out of range")
    return value


def check_remind(value: object) -> list[int] | None:
    if not isinstance(value, list) or len(value) > MAX_REMINDERS:
        return None
    out = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, int) or not 0 <= item <= 365:
            return None
        out.append(item)
    return sorted(set(out), reverse=True)


def parse_calendar(data: dict) -> tuple[Place, int | None, list[int] | None]:
    cal = data.get("calendar", {})
    if not isinstance(cal, dict):
        raise ValueError("calendar is not a table")
    for key in cal:
        if key not in CAL_FIELDS:
            raise ValueError(f"unknown field calendar.{shown(key, 40)}")
    place = Place()
    if "place" in cal:
        place.name = text_field(cal, "place", True, 80)
    try:
        if "latitude" in cal:
            place.lat = number(cal["latitude"], -66, 66)
        if "longitude" in cal:
            place.lon = number(cal["longitude"], -180, 180)
    except ValueError:
        raise ValueError("latitude or longitude is out of range") from None
    if "timezone" in cal:
        tz = text_field(cal, "timezone", True, 60)
        try:
            zone_of(tz)
        except ValueError:
            raise ValueError("unknown time zone of the place") from None
        place.tz = tz
    margin = None
    if "margin_minutes" in cal:
        m = cal["margin_minutes"]
        if isinstance(m, bool) or not isinstance(m, int) or not 0 <= m <= MAX_MARGIN:
            raise ValueError("margin_minutes must be a whole number from 0 to 240")
        margin = m
    remind = None
    if "remind_days" in cal:
        remind = check_remind(cal["remind_days"])
        if remind is None:
            raise ValueError("remind_days must be a list of whole days from 0 to 365")
    return place, margin, remind


def load(path: str) -> tuple[list[Grant], list[str], Place, int | None, list[int] | None]:
    raw = read_regular(path)
    if b"\x00" in raw:
        raise InputError("nul", path=path)
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise InputError("not_utf8", path=path) from None
    try:
        data = tomllib.loads(text)
    except (tomllib.TOMLDecodeError, RecursionError, ValueError) as e:
        raise InputError("bad_toml", path=path, why=str(e)[:100] or type(e).__name__) from None
    for key in data:
        if key not in TOP:
            raise InputError("bad_shape", path=path, why=f"unknown top-level key {shown(key, 40)}")
    try:
        place, margin, remind = parse_calendar(data)
    except ValueError as e:
        raise InputError("bad_shape", path=path, why=str(e)) from None
    items = data.get("grant", [])
    if not isinstance(items, list):
        raise InputError("bad_shape", path=path, why="grant is not a list of tables")
    if len(items) > MAX_ENTRIES:
        raise InputError("too_many", path=path, limit=MAX_ENTRIES)
    grants: list[Grant] = []
    skipped: list[str] = []
    seen: set[str] = set()
    for i, rec in enumerate(items, 1):
        if (
            isinstance(rec, dict)
            and isinstance(rec.get("date"), str)
            and rec["date"].strip().casefold() == "unknown"
        ):
            skipped.append(shown(str(rec.get("id", i)), 80))
            continue
        try:
            g = parse_grant(rec, i)
        except ValueError as e:
            raise InputError("bad_entry", path=path, line=i, why=str(e)) from None
        if g.id in seen:
            raise InputError("bad_entry", path=path, line=i, why=f"id {g.id} is used twice")
        seen.add(g.id)
        grants.append(g)
    return grants, skipped, place, margin, remind


# --- sunset and Shabbat ------------------------------------------------------------------


def sunset_utc_minutes(day: dt.date, lat: float, lon: float) -> float | None:
    """Minutes after 00:00 UTC of sunset on the day (NOAA approximation); None if there is none."""
    n = day.timetuple().tm_yday
    gamma = 2 * math.pi / 365 * (n - 1)
    eqtime = 229.18 * (
        0.000075
        + 0.001868 * math.cos(gamma)
        - 0.032077 * math.sin(gamma)
        - 0.014615 * math.cos(2 * gamma)
        - 0.040849 * math.sin(2 * gamma)
    )
    decl = (
        0.006918
        - 0.399912 * math.cos(gamma)
        + 0.070257 * math.sin(gamma)
        - 0.006758 * math.cos(2 * gamma)
        + 0.000907 * math.sin(2 * gamma)
        - 0.002697 * math.cos(3 * gamma)
        + 0.00148 * math.sin(3 * gamma)
    )
    lat_r = math.radians(lat)
    cos_ha = math.cos(math.radians(90.833)) / (math.cos(lat_r) * math.cos(decl)) - math.tan(
        lat_r
    ) * math.tan(decl)
    if not -1 <= cos_ha <= 1:
        return None
    ha = math.degrees(math.acos(cos_ha))
    return 720 - 4 * (lon - ha) - eqtime


def sunset_local(day: dt.date, place: Place) -> dt.datetime | None:
    minutes = sunset_utc_minutes(day, place.lat, place.lon)
    if minutes is None:
        return None
    base = dt.datetime.combine(day, dt.time(0), tzinfo=dt.UTC)
    return (base + dt.timedelta(minutes=minutes)).astimezone(ZoneInfo(place.tz))


def shabbat_window(
    friday: dt.date, place: Place, margin: int
) -> tuple[dt.datetime, dt.datetime] | None:
    """Start and end of Shabbat that begins on the Friday, with the safety margin."""
    start = sunset_local(friday, place)
    end = sunset_local(friday + dt.timedelta(days=1), place)
    if start is None or end is None:
        return None
    delta = dt.timedelta(minutes=margin)
    return start - delta, end + delta


def in_shabbat(
    moment: dt.datetime, place: Place, margin: int
) -> tuple[dt.datetime, dt.datetime] | None:
    """The Shabbat window (aware, place zone) that contains the moment, or None."""
    local = moment.astimezone(ZoneInfo(place.tz))
    day = local.date()
    for back in range(0, 3):
        d = day - dt.timedelta(days=back)
        if d.weekday() == 4:
            window = shabbat_window(d, place, margin)
            if window and window[0] <= local <= window[1]:
                return window
    return None


def move_before_shabbat(moment: dt.datetime, place: Place, margin: int) -> tuple[dt.datetime, bool]:
    moved = False
    for _ in range(60):
        window = in_shabbat(moment, place, margin)
        if window is None:
            return moment, moved
        moment = window[0] - dt.timedelta(minutes=1)
        moved = True
    return moment, moved


# --- checks ------------------------------------------------------------------------------


@dataclass
class Report:
    warnings: list[str] = field(default_factory=list)
    moved: list[str] = field(default_factory=list)


def fmt(moment: dt.datetime) -> str:
    return moment.strftime("%Y-%m-%d %H:%M")


def both_zones(g: Grant, place: Place) -> str:
    own = g.local()
    other = own.astimezone(ZoneInfo(place.tz))
    own_label = g.tz_label
    other_label = other.tzname() or place.tz
    text = f"{fmt(own)} {own_label}"
    if own.utcoffset() != other.utcoffset() or own_label != other_label:
        text += f" ({fmt(other)} {other_label}, {place.name})"
    if g.time is None:
        text += ", time unknown"
    return text


def check(grants: list[Grant], today: dt.date, place: Place, margin: int) -> Report:
    rep = Report()
    for g in grants:
        if g.status == "draft" and g.date < today:
            rep.warnings.append(
                f"{g.id}: the deadline {g.date} is in the past and the status is draft"
            )
    by_day: dict[dt.date, list[str]] = {}
    for g in grants:
        by_day.setdefault(g.date, []).append(g.id)
    for day in sorted(by_day):
        if len(by_day[day]) > 1:
            rep.warnings.append(
                f"{day}: {len(by_day[day])} deadlines on the same day: " + ", ".join(by_day[day])
            )
    for g in grants:
        if in_shabbat(g.local(), place, margin) is not None:
            rep.warnings.append(
                f"{g.id}: attention: Shabbat, the deadline {both_zones(g, place)} "
                "falls on Shabbat (the deadline is not moved)"
            )
    return rep


# --- iCalendar ---------------------------------------------------------------------------


def ics_escape(text: str) -> str:
    out = []
    for ch in text:
        if ch == "\n":
            out.append("\\n")
            continue
        if (
            ch != " "
            and ch != "\t"
            and (unicodedata.category(ch) in _HIDDEN or not ch.isprintable())
        ):
            continue
        if ch in "\\;,":
            out.append("\\" + ch)
        else:
            out.append(ch)
    return "".join(out)


def fold(line: str) -> list[str]:
    """Folds a content line at 75 octets without splitting a character."""
    out = []
    current = ""
    size = 0
    for ch in line:
        n = len(ch.encode("utf-8"))
        if size + n > 75:
            out.append(current)
            current = " "
            size = 1
        current += ch
        size += n
    out.append(current)
    return out


def utc_stamp(moment: dt.datetime) -> str:
    return moment.astimezone(dt.UTC).strftime("%Y%m%dT%H%M%SZ")


def build_ics(
    grants: list[Grant],
    place: Place,
    margin: int,
    remind: list[int],
    stamp: dt.datetime,
    rep: Report,
) -> str:
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//VilnaOS//grants_calendar//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "X-WR-CALNAME:Grants calendar",
    ]
    for g in sorted(grants, key=lambda x: (x.local(), x.id)):
        start = g.local()
        summary = f"{g.program}: {g.kind}"
        shabbat = in_shabbat(start, place, margin) is not None
        if shabbat:
            summary += " (attention: Shabbat)"
        desc = [f"Deadline: {both_zones(g, place)}", f"Status: {g.status}"]
        if g.url:
            desc.append(f"Link: {g.url}")
        if g.note:
            desc.append(g.note)
        if shabbat:
            desc.append("attention: Shabbat")
        lines += [
            "BEGIN:VEVENT",
            f"UID:{ics_escape(g.id)}.grants-calendar",
            f"DTSTAMP:{utc_stamp(stamp)}",
        ]
        if g.time is None:
            lines += [
                f"DTSTART;VALUE=DATE:{g.date.strftime('%Y%m%d')}",
                f"DTEND;VALUE=DATE:{(g.date + dt.timedelta(days=1)).strftime('%Y%m%d')}",
            ]
        else:
            lines += [
                f"DTSTART:{utc_stamp(start)}",
                f"DTEND:{utc_stamp(start + dt.timedelta(minutes=30))}",
            ]
        lines += [
            f"SUMMARY:{ics_escape(summary)}",
            f"DESCRIPTION:{ics_escape(chr(10).join(desc))}",
        ]
        if g.url:
            lines.append(f"URL:{g.url}")
        lines.append(f"CATEGORIES:{ics_escape(g.kind)},{ics_escape(g.status)}")
        for days in remind:
            wanted = start - dt.timedelta(days=days)
            when, moved = move_before_shabbat(wanted, place, margin)
            text = f"Reminder: {g.program} ({g.kind}), deadline {both_zones(g, place)}"
            if moved:
                text += "; moved before Shabbat"
                rep.moved.append(
                    f"{g.id}: reminder {days} day(s) before moved from "
                    f"{fmt(wanted.astimezone(ZoneInfo(place.tz)))} to "
                    f"{fmt(when.astimezone(ZoneInfo(place.tz)))} ({place.name})"
                )
            lines += [
                "BEGIN:VALARM",
                "ACTION:DISPLAY",
                f"DESCRIPTION:{ics_escape(text)}",
                f"TRIGGER;VALUE=DATE-TIME:{utc_stamp(when)}",
                "END:VALARM",
            ]
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    out = []
    for line in lines:
        out.extend(fold(line))
    return "\r\n".join(out) + "\r\n"


def render_check(
    grants: list[Grant],
    skipped: list[str],
    rep: Report,
    place: Place,
    margin: int,
    today: dt.date,
) -> str:
    lines = [
        f"Grants calendar: {len(grants)} deadlines, place {shown(place.name)} "
        f"({place.lat}, {place.lon}, {place.tz}), Shabbat margin {margin} min, today {today}"
    ]
    for g in sorted(grants, key=lambda x: (x.local(), x.id)):
        mark = " [attention: Shabbat]" if in_shabbat(g.local(), place, margin) else ""
        lines.append(
            f"{g.id}\t{g.kind}\t{g.status}\t{both_zones(g, place)}\t{shown(g.program)}{mark}"
        )
    for s in skipped:
        lines.append(f"skipped\t{s}: date unknown")
    for w in rep.warnings:
        lines.append("warning\t" + w)
    for m in rep.moved:
        lines.append("moved\t" + m)
    lines.append(f"{len(rep.warnings)} warning(s)")
    return "\n".join(lines) + "\n"


# --- command line ------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="grants_calendar.py",
        description="Grants calendar from TOML to iCalendar, with reminders kept out of Shabbat. "
        "Switched off unless VILNA_GRANTS_CALENDAR=1. Sunset is an offline approximation.",
    )
    p.add_argument("file", nargs="?", help="the TOML calendar (default: grants_calendar.toml)")
    p.add_argument("-o", "--output", help="write the ICS to this file instead of grants.ics")
    p.add_argument("--stdout", action="store_true", help="write the ICS to standard output")
    p.add_argument("--check", action="store_true", help="only check and list, write no ICS")
    p.add_argument("--today", help="the date used for 'in the past' (YYYY-MM-DD, default: today)")
    p.add_argument("--lat", type=float, help="latitude of the place")
    p.add_argument("--lon", type=float, help="longitude of the place, east positive")
    p.add_argument("--tz", help="time zone of the place")
    p.add_argument("--place", help="name of the place")
    p.add_argument("--margin", type=int, help="safety margin around Shabbat, minutes (default 30)")
    p.add_argument("--remind", help="days before the deadline for reminders, e.g. 7,1")
    p.add_argument("--localedir", help="where the gettext catalogues are")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as e:
        return 0 if e.code == 0 else 2
    t = Translator(None, args.localedir)
    if not enabled():
        print(f"{DOMAIN}: {t(M['switched_off'])}", file=sys.stderr)
        return 2
    try:
        if args.check and args.stdout:
            raise InputError("two_modes")
        path = args.file if args.file is not None else str(DEFAULT_FILE)
        grants, skipped, place, margin, remind = load(path)
        if args.lat is not None:
            place.lat = args.lat
        if args.lon is not None:
            place.lon = args.lon
        if args.tz is not None:
            place.tz = args.tz
        if args.place is not None:
            place.name = args.place
        try:
            place.lat = number(place.lat, -66, 66)
            place.lon = number(place.lon, -180, 180)
            zone_of(place.tz)
        except ValueError:
            raise InputError("bad_place") from None
        if args.margin is not None:
            margin = args.margin
        if margin is None:
            margin = DEFAULT_MARGIN
        if not 0 <= margin <= MAX_MARGIN:
            raise InputError("bad_margin", limit=MAX_MARGIN)
        if args.remind is not None:
            parts = [p.strip() for p in args.remind.split(",") if p.strip()]
            try:
                remind = check_remind([int(p) for p in parts])
            except ValueError:
                remind = None
            if remind is None or not parts:
                raise InputError("bad_remind", limit=MAX_REMINDERS)
        if remind is None:
            remind = list(DEFAULT_REMINDERS)
        if args.today is not None:
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", args.today):
                raise InputError("bad_today")
            try:
                today = dt.date.fromisoformat(args.today)
            except ValueError:
                raise InputError("bad_today") from None
        else:
            today = dt.datetime.now(ZoneInfo(place.tz)).date()
    except InputError as err:
        print(f"{DOMAIN}: {err.text(t)}", file=sys.stderr)
        return 2
    except (OSError, ValueError, RecursionError) as err:
        print(f"{DOMAIN}: cannot read ({type(err).__name__}).", file=sys.stderr)
        return 2
    rep = check(grants, today, place, margin)
    ics = build_ics(grants, place, margin, remind, dt.datetime.now(dt.UTC), rep)
    if not args.check:
        if args.stdout:
            sys.stdout.write(ics)
        else:
            out = args.output or "grants.ics"
            try:
                Path(out).write_text(ics, encoding="utf-8", newline="")
            except OSError as e:
                err = InputError("cannot_write", path=out, why=type(e).__name__)
                print(f"{DOMAIN}: {err.text(t)}", file=sys.stderr)
                return 2
    report = render_check(grants, skipped, rep, place, margin, today)
    if args.stdout and not args.check:
        sys.stderr.write(report)
    else:
        sys.stdout.write(report)
    return 1 if rep.warnings else 0


if __name__ == "__main__":
    sys.exit(main())
