#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Explain out-of-memory stops recorded in the system journal (D337).

Reads a recorded journalctl output (JSON lines from journalctl -o json, the
export format, or the plain short / short-iso format) from a local file and
explains in plain Ukrainian (uk), English (en) or Spanish (es) which program
was stopped because memory ran out, when, why, and what to do.

Recognised records:
  * kernel: "<comm> invoked oom-killer", "oom-kill:constraint=...",
    "Out of memory: Killed process N (comm)" and the cgroup variant
    "Memory cgroup out of memory: Killed process N (comm)";
  * systemd-oomd: "Killed <cgroup> due to memory pressure ..." /
    "... due to swap used ..." and "Killed N process(es) in unit ...";
  * systemd units: "<unit>: Failed with result 'oom-kill'." and
    "<unit>: A process of this unit has been killed by the OOM killer."

Privacy: the report never copies raw journal text. A program is named only
when its process name, unit or scope is on a fixed list of known programs and
Vilna services; anything else is shown as "a program". User names, UIDs,
home paths, user slice ids, host names, command lines and file names from
arguments are therefore never printed, in text, in --json or in errors.

Strictly read-only and offline: never runs journalctl or any other command,
never uses the network and never needs root.

Stdlib only, Python 3.11+.
Switched off by default unless VILNA_OOM_REPORT=1 or --enable.

Exit codes:
    0 - report generated, no out-of-memory stop found
    1 - report generated, at least one out-of-memory stop found
    2 - usage error, feature flag off, or unreadable/invalid/oversized input
"""

from __future__ import annotations

import argparse
import datetime as dt
import errno
import json
import os
import re
import stat
import sys
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True

ENV_FLAG = "VILNA_OOM_REPORT"
SCHEMA_VERSION = 1

SUPPORTED_LANGS = ("uk", "en", "es")
DEFAULT_LANG = "en"

MAX_FILE_BYTES = 8 * 1024 * 1024  # 8 MiB per journal file
MAX_LINES = 200_000
MAX_LINE_CHARS = 16_384
MAX_JSON_DEPTH = 16
MAX_EVENTS = 10_000  # stops kept in the report; the rest are only counted
MAX_GROUPS_SHOWN = 200

# Records closer than this belong to one time window (episode).
WINDOW_SECONDS = 300
# A unit result this close to a kill of the same program is the same stop.
UNIT_MERGE_SECONDS = 120
# An "invoked oom-killer" or "oom-kill:" line this close to a kill belongs to it.
DETAIL_MERGE_SECONDS = 60
# A kernel kill and an oomd kill of the same program this close are one stop.
CROSS_MERGE_SECONDS = 10
# The same kill logged again (same pid) within this time is one stop.
DUPLICATE_SECONDS = 5

OOMD_KILL_ID = "d989611b15e44c9dbf31e3c81256e4ed"

GENERIC = "generic"

# ---------------------------------------------------------------------------
# Known programs: only these names are ever shown
# ---------------------------------------------------------------------------

# key -> (display name, kind) with kind in app | service | desktop | system
KNOWN: dict[str, tuple[str, str]] = {
    "firefox": ("Firefox", "app"),
    "org.mozilla.firefox": ("Firefox", "app"),
    "chromium": ("Chromium", "app"),
    "org.chromium.chromium": ("Chromium", "app"),
    "chrome": ("Google Chrome", "app"),
    "google-chrome": ("Google Chrome", "app"),
    "com.google.chrome": ("Google Chrome", "app"),
    "thunderbird": ("Thunderbird", "app"),
    "org.mozilla.thunderbird": ("Thunderbird", "app"),
    "libreoffice": ("LibreOffice", "app"),
    "soffice.bin": ("LibreOffice", "app"),
    "org.libreoffice.libreoffice": ("LibreOffice", "app"),
    "nautilus": ("Files", "app"),
    "org.gnome.nautilus": ("Files", "app"),
    "gnome-text-editor": ("Text Editor", "app"),
    "org.gnome.texteditor": ("Text Editor", "app"),
    "gnome-calculator": ("Calculator", "app"),
    "org.gnome.calculator": ("Calculator", "app"),
    "loupe": ("Image Viewer", "app"),
    "org.gnome.loupe": ("Image Viewer", "app"),
    "papers": ("Document Viewer", "app"),
    "evince": ("Document Viewer", "app"),
    "gnome-terminal": ("Terminal", "app"),
    "ptyxis": ("Terminal", "app"),
    "kgx": ("Terminal", "app"),
    "gnome-software": ("Software", "app"),
    "org.gnome.software": ("Software", "app"),
    "gnome-control-center": ("Settings", "app"),
    "evolution": ("Evolution", "app"),
    "vlc": ("VLC", "app"),
    "org.videolan.vlc": ("VLC", "app"),
    "gimp": ("GIMP", "app"),
    "inkscape": ("Inkscape", "app"),
    "code": ("Visual Studio Code", "app"),
    "epiphany": ("Web", "app"),
    # The desktop itself.
    "gnome-shell": ("GNOME Shell", "desktop"),
    "org.gnome.shell": ("GNOME Shell", "desktop"),
    # Vilna services and programs shipped by this repository.
    "gloxi": ("Gloxi", "service"),
    "llama-server": ("Gloxi", "service"),
    "vilna-llm": ("Gloxi", "service"),
    "sandrod": ("Sandro", "service"),
    "sandro-agent": ("Sandro", "service"),
    "vilna-reminders": ("Vilna reminders", "service"),
    "vilna-reportd": ("Vilna report service", "service"),
    "vilna-cloud-sync": ("Vilna cloud sync", "service"),
    "vilna-cloud-mount": ("Vilna cloud folders", "service"),
    "distrobox-upgrade-all": ("Distrobox update", "service"),
    # Core system parts.
    "systemd": ("systemd", "system"),
    "systemd-journal": ("systemd", "system"),
    "dbus-daemon": ("D-Bus", "system"),
    "dbus-broker": ("D-Bus", "system"),
    "networkmanager": ("NetworkManager", "system"),
}

# Aliases of one program (process name, Flatpak id) share the display name.
_LOWER_KNOWN = {k.lower(): KNOWN[k][0] for k in KNOWN}

_SCOPE_RE = re.compile(r"^app-([A-Za-z0-9_.@:+\\-]{1,200})-(\d{1,12})\.scope$")
_UNIT_NAME_RE = re.compile(r"^[A-Za-z0-9_.@:\\-]{1,255}\.(?:service|scope|slice|mount|socket)$")


def program_from_unit(unit: str) -> str | None:
    """Return the known-program key named by a unit or scope, if any."""
    unit = unit.strip().rstrip("/")
    if "/" in unit:
        unit = unit.rsplit("/", 1)[-1]
    m = _SCOPE_RE.match(unit)
    if m:
        rest = m.group(1)
        for prefix in ("flatpak-", "gnome-", "kde-", "snap-"):
            if rest.startswith(prefix):
                rest = rest[len(prefix) :]
                break
        rest = rest.split("@", 1)[0]
        # Flatpak ids are escaped: "\\x2d" is a dash inside a component.
        rest = rest.replace("\\x2d", "-").replace("\\x2e", ".")
        return _LOWER_KNOWN.get(rest.lower())
    for suffix in (".service", ".socket"):
        if unit.endswith(suffix):
            base = unit[: -len(suffix)].split("@", 1)[0]
            return _LOWER_KNOWN.get(base.lower())
    return None


def program_from_comm(comm: str) -> str | None:
    return _LOWER_KNOWN.get(comm.strip().lower())


# ---------------------------------------------------------------------------
# Input reading (same rules as the neighbouring report tools)
# ---------------------------------------------------------------------------


class InputError(Exception):
    """The input cannot be read or is not acceptable."""


def _open_regular_nofollow(path: Path) -> int:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(os.fspath(path), flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise InputError("refusing to follow a symlink as input") from exc
        raise InputError("cannot open the input file") from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise InputError("the input is not a regular file")
        if st.st_size > MAX_FILE_BYTES:
            raise InputError(f"the input exceeds the maximum size ({MAX_FILE_BYTES} bytes)")
    except BaseException:
        os.close(fd)
        raise
    return fd


def read_input_bytes(path: Path | None) -> bytes:
    """Read a regular file (or standard input when path is None) with a size limit."""
    if path is None:
        data = sys.stdin.buffer.read(MAX_FILE_BYTES + 1)
    else:
        fd = _open_regular_nofollow(path)
        chunks: list[bytes] = []
        total = 0
        try:
            while True:
                chunk = os.read(fd, 65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_FILE_BYTES:
                    raise InputError(f"the input exceeds the maximum size ({MAX_FILE_BYTES} bytes)")
                chunks.append(chunk)
        finally:
            os.close(fd)
        data = b"".join(chunks)
    if len(data) > MAX_FILE_BYTES:
        raise InputError(f"the input exceeds the maximum size ({MAX_FILE_BYTES} bytes)")
    if b"\x00" in data:
        raise InputError("binary NUL byte in the input")
    return data


# ---------------------------------------------------------------------------
# Journal records
# ---------------------------------------------------------------------------


@dataclass
class Record:
    index: int
    message: str
    when: float | None  # seconds since the epoch (UTC), if known
    clock: str | None  # "Mon DD HH:MM:SS" for the short format without a year
    ident: str  # syslog identifier or _COMM, lower case
    transport: str
    unit: str  # UNIT / USER_UNIT / _SYSTEMD_USER_UNIT / _SYSTEMD_UNIT
    message_id: str


@dataclass
class ParseStats:
    lines: int = 0
    records: int = 0
    malformed: int = 0
    truncated_lines: int = 0
    invalid_utf8: bool = False
    formats: set[str] = field(default_factory=set)


_MONTHS = {
    m: i
    for i, m in enumerate(
        ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"),
        start=1,
    )
}

_SHORT_RE = re.compile(
    r"^(?P<mon>[A-Z][a-z]{2})\s+(?P<day>\d{1,2})\s+(?P<h>\d{2}):(?P<mi>\d{2}):(?P<s>\d{2})"
    r"(?:\.\d+)?\s+(?P<host>\S+)\s+(?P<ident>[^\s:\[]{1,64})(?:\[(?P<pid>\d{1,10})\])?:\s?"
    r"(?P<msg>.*)$"
)
_ISO_RE = re.compile(
    r"^(?P<iso>\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?"
    r"(?:Z|[+-]\d{2}:?\d{2})?)\s+(?P<host>\S+)\s+(?P<ident>[^\s:\[]{1,64})"
    r"(?:\[(?P<pid>\d{1,10})\])?:\s?(?P<msg>.*)$"
)
_EXPORT_FIELD_RE = re.compile(r"^(?P<key>[A-Z_][A-Z0-9_]{0,63})=(?P<val>.*)$")
_TZ_RE = re.compile(r"([+-]\d{2})(\d{2})$")


def _parse_iso(value: str) -> float | None:
    text = value.replace(" ", "T")
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    m = _TZ_RE.search(text)
    if m:
        text = text[: m.start()] + m.group(1) + ":" + m.group(2)
    try:
        parsed = dt.datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.UTC)
    try:
        return parsed.timestamp()
    except (OverflowError, OSError, ValueError):
        return None


def _json_text(value: Any) -> str:
    """A journal JSON field as text; byte arrays become text, others empty."""
    if isinstance(value, str):
        return value
    if isinstance(value, list) and all(isinstance(b, int) and 0 <= b <= 255 for b in value):
        return bytes(value).decode("utf-8", errors="replace")
    return ""


def _depth_ok(text: str) -> bool:
    depth = 0
    in_str = False
    esc = False
    for ch in text:
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in "[{":
            depth += 1
            if depth > MAX_JSON_DEPTH:
                return False
        elif ch in "]}":
            depth -= 1
    return True


def _record_from_fields(index: int, fields: dict[str, str]) -> Record:
    when: float | None = None
    raw_ts = fields.get("__REALTIME_TIMESTAMP", "")
    if raw_ts.isdigit() and len(raw_ts) <= 20:
        when = int(raw_ts) / 1_000_000
    unit = ""
    for key in ("USER_UNIT", "UNIT", "_SYSTEMD_USER_UNIT", "_SYSTEMD_UNIT"):
        val = fields.get(key, "")
        if val:
            unit = val
            break
    ident = fields.get("SYSLOG_IDENTIFIER") or fields.get("_COMM") or ""
    return Record(
        index=index,
        message=fields.get("MESSAGE", ""),
        when=when,
        clock=None,
        ident=ident.lower(),
        transport=fields.get("_TRANSPORT", "").lower(),
        unit=unit,
        message_id=fields.get("MESSAGE_ID", "").lower(),
    )


def parse_journal(data: bytes) -> tuple[list[Record], ParseStats]:
    """Split recorded journal output into records (JSON lines, export, short)."""
    stats = ParseStats()
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("utf-8", errors="replace")
        stats.invalid_utf8 = True
    lines = text.splitlines()
    stats.lines = len(lines)
    if len(lines) > MAX_LINES:
        raise InputError(f"the input exceeds the maximum line count ({MAX_LINES})")

    records: list[Record] = []
    export: dict[str, str] | None = None

    def flush_export() -> None:
        nonlocal export
        if export is not None and "MESSAGE" in export:
            records.append(_record_from_fields(len(records), export))
        export = None

    for raw in lines:
        if len(raw) > MAX_LINE_CHARS:
            raw = raw[:MAX_LINE_CHARS]
            stats.truncated_lines += 1
        line = raw.rstrip("\r")
        stripped = line.strip()

        if export is not None:
            if not stripped:
                flush_export()
                continue
            m = _EXPORT_FIELD_RE.match(line)
            if m:
                export[m.group("key")] = m.group("val")
            continue
        if not stripped:
            continue
        if stripped.startswith("{"):
            stats.formats.add("json")
            if not _depth_ok(stripped):
                stats.malformed += 1
                continue
            try:
                obj = json.loads(stripped)
            except (ValueError, RecursionError):
                stats.malformed += 1
                continue
            if not isinstance(obj, dict):
                stats.malformed += 1
                continue
            fields = {k: _json_text(v) for k, v in obj.items() if isinstance(k, str)}
            records.append(_record_from_fields(len(records), fields))
            continue
        m = _EXPORT_FIELD_RE.match(stripped)
        if m and m.group("key").startswith(("__", "_", "MESSAGE", "PRIORITY", "SYSLOG")):
            export = {m.group("key"): m.group("val")}
            stats.formats.add("export")
            continue
        if stripped.startswith("-- ") or stripped.startswith("#"):
            continue  # "-- Journal begins at ... --", "-- No entries --", comments
        m = _ISO_RE.match(line)
        if m:
            stats.formats.add("short-iso")
            ident = m.group("ident").lower()
            records.append(
                Record(
                    index=len(records),
                    message=m.group("msg"),
                    when=_parse_iso(m.group("iso")),
                    clock=None,
                    ident=ident,
                    transport="kernel" if ident == "kernel" else "",
                    unit="",
                    message_id="",
                )
            )
            continue
        m = _SHORT_RE.match(line)
        if m and m.group("mon") in _MONTHS:
            stats.formats.add("short")
            ident = m.group("ident").lower()
            clock = (
                f"{m.group('mon')} {int(m.group('day')):02d} "
                f"{m.group('h')}:{m.group('mi')}:{m.group('s')}"
            )
            records.append(
                Record(
                    index=len(records),
                    message=m.group("msg"),
                    when=None,
                    clock=clock,
                    ident=ident,
                    transport="kernel" if ident == "kernel" else "",
                    unit="",
                    message_id="",
                )
            )
            continue
        # Continuation or unknown line: ignored, never copied to the output.
    flush_export()
    stats.records = len(records)
    return records, stats


# ---------------------------------------------------------------------------
# Recognising out-of-memory records
# ---------------------------------------------------------------------------

_INVOKED_RE = re.compile(r"^(?P<comm>.{1,64}?) invoked oom-killer:")
_OOMKILL_RE = re.compile(r"(?:^|\s)oom-kill:constraint=(?P<constraint>[A-Z_]{1,40})(?P<rest>,.*)?$")
_KILLED_RE = re.compile(
    r"^(?P<cgroup>Memory cgroup out of memory|Out of memory): Killed process "
    r"(?P<pid>\d{1,10}) \((?P<comm>.*)\)(?:\s.*)?$"
)
_OOMD_CGROUP_RE = re.compile(
    r"^Killed (?P<path>/\S{1,1024}) due to (?P<why>memory pressure|swap used)\b"
)
_OOMD_UNIT_RE = re.compile(
    r"^(?:systemd-oomd killed|Killed) (?:\d{1,10}|one or more) process(?:es)? in unit "
    r"(?P<unit>\S{1,255}?)\.?$"
)
_UNIT_FAILED_RE = re.compile(r"^(?:(?P<unit>\S{1,255}): )?Failed with result 'oom-kill'\.?$")
_UNIT_PROC_RE = re.compile(
    r"^(?:(?P<unit>\S{1,255}): )?A process of this unit has been killed by the OOM killer\.?$"
)
_TASK_RE = re.compile(r"(?:^|,)task=(?P<comm>[^,]*),pid=(?P<pid>\d{1,10}),uid=(?P<uid>\d{1,10})")
_MEMCG_RE = re.compile(r"(?:^|,)task_memcg=(?P<cg>[^,]*)")


@dataclass
class Event:
    index: int
    when: float | None
    clock: str | None
    role: str  # kill | detail | invoked | unit
    source: str  # kernel | cgroup | oomd-pressure | oomd-swap | oomd | unit
    pid: str
    program: str  # known key or GENERIC
    unit: str  # unit/scope/cgroup if seen (used only for matching)


def _classify(rec: Record) -> Event | None:
    msg = rec.message.strip()
    hint = rec.unit

    def from_hint() -> str | None:
        return program_from_unit(hint) if hint else None

    m = _KILLED_RE.match(msg)
    if m:
        prog = from_hint() or program_from_comm(m.group("comm"))
        src = "cgroup" if m.group("cgroup").startswith("Memory cgroup") else "kernel"
        return Event(
            rec.index, rec.when, rec.clock, "kill", src, m.group("pid"), prog or GENERIC, hint
        )

    m = _OOMKILL_RE.search(msg)
    if m and (rec.transport == "kernel" or rec.ident == "kernel" or msg.startswith("oom-kill:")):
        rest = m.group("rest") or ""
        tm = _TASK_RE.search(rest)
        cg = _MEMCG_RE.search(rest)
        prog = program_from_unit(cg.group("cg")) if cg else None
        prog = prog or from_hint()
        if prog is None and tm:
            prog = program_from_comm(tm.group("comm"))
        src = "cgroup" if m.group("constraint") == "CONSTRAINT_MEMCG" else "kernel"
        return Event(
            rec.index,
            rec.when,
            rec.clock,
            "detail",
            src,
            tm.group("pid") if tm else "",
            prog or GENERIC,
            cg.group("cg") if cg else hint,
        )

    m = _INVOKED_RE.match(msg)
    if m:
        prog = from_hint() or program_from_comm(m.group("comm"))
        return Event(rec.index, rec.when, rec.clock, "invoked", "kernel", "", prog or GENERIC, hint)

    m = _OOMD_CGROUP_RE.match(msg)
    if m and (rec.ident in ("", "systemd-oomd") or "oomd" in rec.ident):
        prog = program_from_unit(m.group("path"))
        src = "oomd-swap" if m.group("why") == "swap used" else "oomd-pressure"
        return Event(
            rec.index, rec.when, rec.clock, "kill", src, "", prog or GENERIC, m.group("path")
        )

    if rec.ident == "systemd-oomd" or rec.message_id == OOMD_KILL_ID:
        m = _OOMD_UNIT_RE.match(msg)
        if m or rec.message_id == OOMD_KILL_ID:
            unit = m.group("unit") if m else hint
            prog = program_from_unit(unit) if unit else None
            return Event(
                rec.index, rec.when, rec.clock, "kill", "oomd", "", prog or GENERIC, unit or ""
            )

    m = _UNIT_FAILED_RE.match(msg) or _UNIT_PROC_RE.match(msg)
    if m:
        unit = m.group("unit") or hint
        if unit and not _UNIT_NAME_RE.match(unit):
            unit = hint
        prog = program_from_unit(unit) if unit else None
        if prog is None and hint:
            prog = program_from_unit(hint)
        return Event(
            rec.index, rec.when, rec.clock, "unit", "unit", "", prog or GENERIC, unit or ""
        )
    return None


# ---------------------------------------------------------------------------
# Time helpers, deduplication and grouping
# ---------------------------------------------------------------------------


def _clock_seconds(c: str) -> int:
    mon = _MONTHS.get(c[:3], 1)
    day = int(c[4:6])
    h, mi, s = (int(x) for x in c[7:].split(":"))
    return ((mon * 31 + day) * 24 + h) * 3600 + mi * 60 + s


# Set when one input mixes absolute times and year-less short clocks: then the
# file order is used, because the two kinds of time cannot be compared.
_FILE_ORDER = False


def _order_value(when: float | None, clock: str | None, index: int) -> float:
    if _FILE_ORDER:
        return float(index)
    if when is not None:
        return when
    if clock is not None:
        return float(_clock_seconds(clock))
    return float(index)


def _close(
    a_when: float | None,
    a_clock: str | None,
    a_index: int,
    b_when: float | None,
    b_clock: str | None,
    b_index: int,
    limit: float,
) -> bool:
    if a_when is not None and b_when is not None:
        return abs(a_when - b_when) <= limit
    if a_clock is not None and b_clock is not None:
        return abs(_clock_seconds(a_clock) - _clock_seconds(b_clock)) <= limit
    return abs(a_index - b_index) <= 50


@dataclass
class Stop:
    when: float | None
    clock: str | None
    index: int
    program: str
    sources: set[str]
    pid: str
    unit: str

    def close_to(self, ev: Event, limit: float) -> bool:
        return _close(self.when, self.clock, self.index, ev.when, ev.clock, ev.index, limit)

    def close_stop(self, other: Stop, limit: float) -> bool:
        return _close(
            self.when, self.clock, self.index, other.when, other.clock, other.index, limit
        )

    @property
    def order(self) -> tuple[float, int]:
        return (_order_value(self.when, self.clock, self.index), self.index)


def _unit_tail(unit: str) -> str:
    return unit.strip().rstrip("/").rsplit("/", 1)[-1]


def _programs_compatible(a: str, b: str) -> bool:
    return a in (GENERIC, b) or b == GENERIC


def build_stops(events: list[Event]) -> list[Stop]:
    """Merge the records of one stop (kernel detail and kill, unit result, duplicates)."""
    kills = [e for e in events if e.role == "kill"]
    details = [e for e in events if e.role == "detail"]
    invoked = [e for e in events if e.role == "invoked"]
    units = [e for e in events if e.role == "unit"]

    stops: list[Stop] = []
    for ev in kills:
        dup = None
        for other in stops:
            if not other.close_to(ev, DUPLICATE_SECONDS):
                continue
            if ev.source != "kernel" and ev.source != "cgroup" and ev.source not in other.sources:
                continue
            same_pid = bool(ev.pid) and ev.pid == other.pid
            same_unit = not ev.pid and bool(ev.unit) and ev.unit == other.unit
            same_generic = (
                not ev.pid
                and not ev.unit
                and ev.program == other.program
                and ev.source in other.sources
            )
            if same_pid or same_unit or same_generic:
                dup = other
                break
        if dup is not None:
            dup.sources.add(ev.source)
            if dup.program == GENERIC:
                dup.program = ev.program
            continue
        stops.append(Stop(ev.when, ev.clock, ev.index, ev.program, {ev.source}, ev.pid, ev.unit))

    # Kernel "oom-kill:" detail lines carry the victim's cgroup and scope.
    unmatched: list[Event] = []
    for det in details:
        target = None
        if det.pid:
            for st in stops:
                if st.pid == det.pid and st.close_to(det, DETAIL_MERGE_SECONDS):
                    target = st
                    break
        if target is None:
            for st in stops:
                if (
                    not st.pid
                    and st.close_to(det, DETAIL_MERGE_SECONDS)
                    and _programs_compatible(st.program, det.program)
                    and any(s.startswith("oomd") for s in st.sources)
                ):
                    target = st
                    break
        if target is not None:
            target.sources.add(det.source)
            if target.program == GENERIC:
                target.program = det.program
            if not target.pid:
                target.pid = det.pid
            if det.unit and not target.unit:
                target.unit = det.unit
            continue
        unmatched.append(det)

    seen_detail: list[Event] = []
    for det in unmatched:
        if any(
            d.pid == det.pid
            and (d.when, d.clock) == (det.when, det.clock)
            and d.program == det.program
            for d in seen_detail
        ):
            continue
        seen_detail.append(det)
        stops.append(
            Stop(det.when, det.clock, det.index, det.program, {det.source}, det.pid, det.unit)
        )

    # A kernel kill and an oomd kill of the same program at the same moment: one stop.
    merged: list[Stop] = []
    for st in sorted(stops, key=lambda s: s.order):
        target = None
        for other in merged:
            other_kernel = bool(other.sources & {"kernel", "cgroup"})
            other_oomd = any(s.startswith("oomd") for s in other.sources)
            st_kernel = bool(st.sources & {"kernel", "cgroup"})
            st_oomd = any(s.startswith("oomd") for s in st.sources)
            if (
                ((other_kernel and st_oomd) or (other_oomd and st_kernel))
                and other.program == st.program
                and (
                    st.program != GENERIC
                    or (bool(st.unit) and _unit_tail(st.unit) == _unit_tail(other.unit))
                )
                and other.close_stop(st, CROSS_MERGE_SECONDS)
            ):
                target = other
                break
        if target is None:
            merged.append(st)
        else:
            target.sources |= st.sources
            if not target.pid:
                target.pid = st.pid
    stops = merged

    # Unit results: attach to a nearby stop of the same program, else stand alone.
    for un in units:
        target = None
        for st in stops:
            if not st.close_to(un, UNIT_MERGE_SECONDS):
                continue
            same_unit = (
                bool(un.unit) and bool(st.unit) and _unit_tail(un.unit) == _unit_tail(st.unit)
            )
            same_prog = un.program != GENERIC and un.program == st.program
            if same_unit or same_prog:
                target = st
                break
        if target is None and un.program == GENERIC and not un.unit:
            near = [st for st in stops if st.close_to(un, 10)]
            if len(near) == 1:
                target = near[0]
        if target is not None:
            target.sources.add("unit")
            if target.program == GENERIC:
                target.program = un.program
            continue
        if any(
            "unit" in st.sources
            and st.program == un.program
            and (st.unit == un.unit or un.program != GENERIC)
            and st.close_to(un, UNIT_MERGE_SECONDS)
            for st in stops
        ):
            continue
        stops.append(Stop(un.when, un.clock, un.index, un.program, {"unit"}, "", un.unit))

    # "invoked oom-killer" with no kill nearby: memory ran out, the victim is unknown.
    for inv in invoked:
        if any(st.close_to(inv, DETAIL_MERGE_SECONDS) for st in stops):
            continue
        stops.append(Stop(inv.when, inv.clock, inv.index, GENERIC, {"kernel", "invoked"}, "", ""))

    stops.sort(key=lambda s: s.order)
    return stops


# ---------------------------------------------------------------------------
# Texts
# ---------------------------------------------------------------------------

TEXTS: dict[str, dict[str, str]] = {
    "en": {
        "title": "Out-of-memory report",
        "none": "No program was stopped because of a lack of memory in this journal.",
        "summary": "Stops found: {stops}. Programs affected: {apps}. Time windows: {windows}.",
        "window": "Time window {n}: {start} - {end}",
        "window_unknown": "Time window {n}: time not recorded",
        "times": "{count} times, at {times}",
        "once": "once, at {times}",
        "why_kernel": (
            "The computer ran out of memory, and the kernel stopped this program to keep the "
            "system working."
        ),
        "why_cgroup": "The program reached the memory limit set for it, and the kernel stopped it.",
        "why_oomd_pressure": (
            "The system stopped this program early, before memory ran out completely, because "
            "memory was under high pressure."
        ),
        "why_oomd_swap": (
            "The system stopped this program early because swap space was nearly full."
        ),
        "why_oomd": (
            "The system stopped this program early because memory or swap was under high pressure."
        ),
        "why_unit": "The system reports that this program was stopped because of a lack of memory.",
        "generic": "a program",
        "advice_title": "What to do",
        "advice_tabs": "Close browser tabs and programs you are not using, especially heavy ones.",
        "advice_save": "Save your work often, so that a sudden stop loses as little as possible.",
        "advice_zram": (
            "Vilna OS turns on compressed memory swap (zram) by default. If stops keep "
            "happening, check that it is active: systemctl is-active zramswap.service "
            '(the answer should be "active").'
        ),
        "advice_repeat": (
            "If this happens again with the same program, or the whole desktop stops, restart "
            "the computer and report it with the time of the stop."
        ),
        "advice_desktop": (
            "The desktop itself was stopped. If the screen went blank or you had to log in "
            "again, report it with the time."
        ),
        "advice_service": (
            "A Vilna service was stopped. It is usually started again automatically; if the "
            "assistant or another feature stays unavailable, restart the computer and report "
            "it."
        ),
        "notes_title": "Notes",
        "note_malformed": "Lines that could not be read as journal JSON: {n}.",
        "note_truncated": "Very long lines were shortened before reading: {n}.",
        "note_utf8": "Invalid UTF-8 bytes in the input were replaced.",
        "note_limit": "Only the first {n} stops are listed; further stops: {m}.",
        "note_groups": "Only the first {n} program groups are listed.",
        "note_tz": "Times are shown in UTC.",
        "disabled": "oom_report is disabled by default. Set VILNA_OOM_REPORT=1 or pass --enable.",
    },
    "uk": {
        "title": "Звіт про брак пам'яті",
        "none": "У цьому журналі немає програм, зупинених через брак пам'яті.",
        "summary": (
            "Знайдено зупинок: {stops}. Програм, яких це торкнулося: {apps}. Проміжків часу: "
            "{windows}."
        ),
        "window": "Проміжок часу {n}: {start} - {end}",
        "window_unknown": "Проміжок часу {n}: час не записано",
        "times": "разів: {count}, о {times}",
        "once": "один раз, о {times}",
        "why_kernel": (
            "У комп'ютера закінчилася пам'ять, і ядро зупинило цю програму, щоб система "
            "працювала далі."
        ),
        "why_cgroup": "Програма дійшла до встановленої для неї межі пам'яті, і ядро її зупинило.",
        "why_oomd_pressure": (
            "Система зупинила цю програму завчасно, ще до того, як пам'ять закінчилася "
            "повністю, бо пам'ять була сильно перевантажена."
        ),
        "why_oomd_swap": (
            "Система зупинила цю програму завчасно, бо простір підкачки (swap) був майже "
            "заповнений."
        ),
        "why_oomd": (
            "Система зупинила цю програму завчасно, бо пам'ять або простір підкачки були "
            "сильно перевантажені."
        ),
        "why_unit": "Система повідомляє, що цю програму зупинено через брак пам'яті.",
        "generic": "якась програма",
        "advice_title": "Що зробити",
        "advice_tabs": (
            "Закрийте вкладки браузера й програми, якими не користуєтеся, особливо важкі."
        ),
        "advice_save": "Частіше зберігайте роботу, щоб раптова зупинка забрала якнайменше.",
        "advice_zram": (
            "Vilna OS типово вмикає стиснену підкачку в пам'яті (zram). Якщо зупинки "
            "повторюються, перевірте, чи вона працює: systemctl is-active zramswap.service "
            "(відповідь має бути «active»)."
        ),
        "advice_repeat": (
            "Якщо це повторюється з тією самою програмою або зупиняється весь робочий стіл, "
            "перезапустіть комп'ютер і повідомте про це, вказавши час зупинки."
        ),
        "advice_desktop": (
            "Було зупинено сам робочий стіл. Якщо екран згас або довелося входити знову, "
            "повідомте про це, вказавши час."
        ),
        "advice_service": (
            "Було зупинено службу Vilna. Зазвичай вона запускається знову сама; якщо асистент "
            "чи інша можливість так і не запрацювали, перезапустіть комп'ютер і повідомте про "
            "це."
        ),
        "notes_title": "Примітки",
        "note_malformed": "Рядків, які не вдалося прочитати як JSON журналу: {n}.",
        "note_truncated": "Дуже довгі рядки скорочено перед читанням: {n}.",
        "note_utf8": "Некоректні байти UTF-8 у вхідних даних замінено.",
        "note_limit": "Показано лише перші зупинки: {n}; подальших зупинок: {m}.",
        "note_groups": "Показано лише перші групи програм: {n}.",
        "note_tz": "Час указано за UTC.",
        "disabled": "oom_report is disabled by default. Set VILNA_OOM_REPORT=1 or pass --enable.",
    },
    "es": {
        "title": "Informe de falta de memoria",
        "none": "En este registro no hay programas detenidos por falta de memoria.",
        "summary": (
            "Detenciones encontradas: {stops}. Programas afectados: {apps}. Intervalos de "
            "tiempo: {windows}."
        ),
        "window": "Intervalo de tiempo {n}: {start} - {end}",
        "window_unknown": "Intervalo de tiempo {n}: hora no registrada",
        "times": "{count} veces, a las {times}",
        "once": "una vez, a las {times}",
        "why_kernel": (
            "El equipo se quedó sin memoria y el núcleo detuvo este programa para que el "
            "sistema siguiera funcionando."
        ),
        "why_cgroup": (
            "El programa alcanzó el límite de memoria fijado para él y el núcleo lo detuvo."
        ),
        "why_oomd_pressure": (
            "El sistema detuvo este programa antes de tiempo, antes de que la memoria se "
            "agotara del todo, porque la memoria estaba muy sobrecargada."
        ),
        "why_oomd_swap": (
            "El sistema detuvo este programa antes de tiempo porque el espacio de intercambio "
            "(swap) estaba casi lleno."
        ),
        "why_oomd": (
            "El sistema detuvo este programa antes de tiempo porque la memoria o el espacio "
            "de intercambio estaban muy sobrecargados."
        ),
        "why_unit": "El sistema informa de que este programa se detuvo por falta de memoria.",
        "generic": "un programa",
        "advice_title": "Qué hacer",
        "advice_tabs": (
            "Cierre las pestañas del navegador y los programas que no use, sobre todo los más "
            "pesados."
        ),
        "advice_save": (
            "Guarde su trabajo a menudo, para perder lo menos posible si algo se detiene de "
            "repente."
        ),
        "advice_zram": (
            "Vilna OS activa de forma predeterminada el intercambio comprimido en memoria "
            "(zram). Si las detenciones se repiten, compruebe que está activo: systemctl "
            "is-active zramswap.service (la respuesta debería ser «active»)."
        ),
        "advice_repeat": (
            "Si vuelve a ocurrir con el mismo programa, o se detiene todo el escritorio, "
            "reinicie el equipo e infórmelo indicando la hora de la detención."
        ),
        "advice_desktop": (
            "Se detuvo el propio escritorio. Si la pantalla se quedó en blanco o tuvo que "
            "iniciar sesión de nuevo, infórmelo indicando la hora."
        ),
        "advice_service": (
            "Se detuvo un servicio de Vilna. Normalmente se vuelve a iniciar solo; si el "
            "asistente u otra función sigue sin estar disponible, reinicie el equipo e "
            "infórmelo."
        ),
        "notes_title": "Notas",
        "note_malformed": "Líneas que no se pudieron leer como JSON del registro: {n}.",
        "note_truncated": "Se acortaron líneas muy largas antes de leerlas: {n}.",
        "note_utf8": "Se sustituyeron bytes UTF-8 no válidos en la entrada.",
        "note_limit": (
            "Solo se muestran las primeras {n} detenciones; detenciones posteriores: {m}."
        ),
        "note_groups": "Solo se muestran los primeros {n} grupos de programas.",
        "note_tz": "Las horas se muestran en UTC.",
        "disabled": "oom_report is disabled by default. Set VILNA_OOM_REPORT=1 or pass --enable.",
    },
}


def display_name(program: str, lang: str) -> str:
    if program not in _DISPLAY:
        return TEXTS[lang]["generic"]
    return program


_DISPLAY = {name: kind for name, kind in KNOWN.values()}


def reason_key(sources: set[str]) -> str:
    if "oomd-swap" in sources:
        return "why_oomd_swap"
    if "oomd-pressure" in sources:
        return "why_oomd_pressure"
    if "oomd" in sources:
        return "why_oomd"
    if "cgroup" in sources:
        return "why_cgroup"
    if "kernel" in sources:
        return "why_kernel"
    return "why_unit"


def format_time(st: Stop) -> tuple[str, bool]:
    """Return (text, is_utc_absolute)."""
    if st.when is not None:
        try:
            return dt.datetime.fromtimestamp(st.when, dt.UTC).strftime("%Y-%m-%d %H:%M:%S"), True
        except (OverflowError, OSError, ValueError):
            return "?", False
    if st.clock is not None:
        return st.clock, False
    return "?", False


def escape_controls(text: str) -> str:
    """Escape control, invisible and BiDi characters; newlines stay."""
    out: list[str] = []
    for ch in text:
        if ch == "\n":
            out.append(ch)
            continue
        cat = unicodedata.category(ch)
        if cat.startswith("C") or cat in ("Zl", "Zp"):
            code = ord(ch)
            out.append(f"\\x{code:02x}" if code < 256 else f"\\u{code:04x}")
        else:
            out.append(ch)
    return "".join(out)


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------


def _gap(a: Stop, b: Stop) -> float:
    if a.when is not None and b.when is not None:
        return abs(b.when - a.when)
    if a.clock is not None and b.clock is not None:
        return abs(_clock_seconds(a.clock) - _clock_seconds(b.clock))
    if (a.when is None and a.clock is None) or (b.when is None and b.clock is None):
        return 0.0
    return float("inf")  # absolute time and year-less clock cannot be compared


def build_report(records: list[Record], stats: ParseStats, lang: str) -> dict[str, Any]:
    raw = [ev for ev in (_classify(r) for r in records) if ev is not None]
    global _FILE_ORDER
    _FILE_ORDER = any(e.when is not None for e in raw) and any(
        e.when is None and e.clock is not None for e in raw
    )
    try:
        stops = build_stops(raw)
    finally:
        _FILE_ORDER = False
    total = len(stops)
    kept = stops[:MAX_EVENTS]

    windows: list[list[Stop]] = []
    for st in kept:
        if windows and _gap(windows[-1][-1], st) <= WINDOW_SECONDS:
            windows[-1].append(st)
        else:
            windows.append([st])

    programs = {st.program for st in kept}
    out_windows: list[dict[str, Any]] = []
    groups_total = 0
    groups_shown = 0
    any_utc = False
    for n, win in enumerate(windows, start=1):
        # Group by program and by reason, so stops with different causes are
        # never explained with one cause.
        by_prog: dict[tuple[str, str], list[Stop]] = {}
        for st in win:
            by_prog.setdefault((st.program, reason_key(st.sources)), []).append(st)
        groups_total += len(by_prog)
        groups = []
        for (prog, _reason), items in sorted(by_prog.items(), key=lambda kv: kv[1][0].order):
            if groups_shown >= MAX_GROUPS_SHOWN:
                break
            groups_shown += 1
            times = []
            for st in items:
                text, utc = format_time(st)
                any_utc = any_utc or utc
                times.append(text)
            sources = set().union(*(s.sources for s in items))
            groups.append(
                {
                    "program": prog if prog in _DISPLAY else GENERIC,
                    "name": display_name(prog, lang),
                    "kind": _DISPLAY.get(prog, "unknown"),
                    "count": len(items),
                    "times": times,
                    "reason": reason_key(sources),
                    "sources": sorted(sources),
                }
            )
        start, _u = format_time(win[0])
        end, _u2 = format_time(win[-1])
        out_windows.append(
            {"index": n, "start": start, "end": end, "stops": len(win), "groups": groups}
        )

    kinds = {g["kind"] for w in out_windows for g in w["groups"]}
    advice: list[str] = []
    if total:
        advice = ["advice_tabs", "advice_save", "advice_zram"]
        if "desktop" in kinds:
            advice.append("advice_desktop")
        if "service" in kinds:
            advice.append("advice_service")
        advice.append("advice_repeat")
    notes: list[str] = []
    if stats.malformed:
        notes.append("note_malformed")
    if stats.truncated_lines:
        notes.append("note_truncated")
    if stats.invalid_utf8:
        notes.append("note_utf8")
    if total > len(kept):
        notes.append("note_limit")
    if groups_shown < groups_total:
        notes.append("note_groups")
    if any_utc:
        notes.append("note_tz")
    return {
        "lang": lang,
        "stops": total,
        "programs": len(programs),
        "windows": out_windows,
        "advice": advice,
        "notes": notes,
        "_stats": stats,
        "_kept": len(kept),
    }


def _note_text(key: str, report: dict[str, Any]) -> str:
    t = TEXTS[report["lang"]]
    stats: ParseStats = report["_stats"]
    n = {
        "note_malformed": stats.malformed,
        "note_truncated": stats.truncated_lines,
        "note_limit": MAX_EVENTS,
        "note_groups": MAX_GROUPS_SHOWN,
    }.get(key, 0)
    return t[key].format(n=n, m=report["stops"] - report["_kept"])


def render_text(report: dict[str, Any]) -> str:
    lang = report["lang"]
    t = TEXTS[lang]
    lines = [f"# {t['title']}", ""]
    if not report["stops"]:
        lines.append(t["none"])
    else:
        lines.append(
            t["summary"].format(
                stops=report["stops"], apps=report["programs"], windows=len(report["windows"])
            )
        )
        for w in report["windows"]:
            lines.append("")
            if w["start"] == "?":
                lines.append(f"## {t['window_unknown'].format(n=w['index'])}")
            else:
                lines.append(
                    f"## {t['window'].format(n=w['index'], start=w['start'], end=w['end'])}"
                )
            lines.append("")
            for g in w["groups"]:
                times = ", ".join(g["times"])
                when = (
                    t["once"].format(times=times)
                    if g["count"] == 1
                    else t["times"].format(count=g["count"], times=times)
                )
                lines.append(f"- {g['name']} ({when}): {t[g['reason']]}")
        lines.extend(["", f"## {t['advice_title']}", ""])
        for i, key in enumerate(report["advice"], start=1):
            lines.append(f"{i}. {t[key]}")
    if report["notes"]:
        lines.extend(["", f"## {t['notes_title']}", ""])
        for key in report["notes"]:
            lines.append(f"- {_note_text(key, report)}")
    return escape_controls("\n".join(lines) + "\n")


def render_json(report: dict[str, Any]) -> str:
    lang = report["lang"]
    t = TEXTS[lang]
    stats: ParseStats = report["_stats"]
    windows = []
    for w in report["windows"]:
        windows.append(
            {
                "index": w["index"],
                "start": w["start"],
                "end": w["end"],
                "stops": w["stops"],
                "groups": [
                    {
                        "program": g["program"],
                        "name": g["name"],
                        "kind": g["kind"],
                        "count": g["count"],
                        "times": g["times"],
                        "reason": g["reason"],
                        "explanation": t[g["reason"]],
                        "sources": g["sources"],
                    }
                    for g in w["groups"]
                ],
            }
        )
    doc = {
        "schema": SCHEMA_VERSION,
        "tool": "oom_report",
        "lang": lang,
        "stops": report["stops"],
        "programs": report["programs"],
        "windows": windows,
        "advice": [t[k] for k in report["advice"]],
        "input": {
            "lines": stats.lines,
            "records": stats.records,
            "malformed": stats.malformed,
            "truncated_lines": stats.truncated_lines,
            "invalid_utf8": stats.invalid_utf8,
            "formats": sorted(stats.formats),
        },
        "notes": [_note_text(k, report) for k in report["notes"]],
    }
    # ensure_ascii escapes every control and non-ASCII character.
    return json.dumps(doc, ensure_ascii=True, indent=2) + "\n"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Any:
        # Do not echo arguments back: they may contain private paths.
        self.exit(2, "error: invalid command line (see --help)\n")


def _build_parser() -> argparse.ArgumentParser:
    parser = _Parser(
        prog="oom_report.py",
        description="Explain out-of-memory stops from a recorded journalctl output (D337).",
    )
    parser.add_argument("--enable", action="store_true", help="Enable without VILNA_OOM_REPORT=1.")
    parser.add_argument(
        "journal",
        nargs="?",
        default=None,
        help=(
            "Recorded journal output (journalctl -o json, export, short or short-iso); "
            "'-' or omitted reads standard input."
        ),
    )
    parser.add_argument(
        "--journal", dest="journal_opt", default=None, help="Same as the positional file."
    )
    parser.add_argument(
        "--lang", choices=SUPPORTED_LANGS, default=DEFAULT_LANG, help="Output language."
    )
    parser.add_argument("--json", action="store_true", help="Print the report as JSON.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2
    if not (args.enable or os.environ.get(ENV_FLAG) == "1"):
        print(TEXTS["en"]["disabled"], file=sys.stderr)
        return 2
    if args.journal is not None and args.journal_opt is not None:
        print("error: give the journal file once", file=sys.stderr)
        return 2
    name = args.journal if args.journal is not None else args.journal_opt
    path = None if name in (None, "-") else Path(name)
    try:
        data = read_input_bytes(path)
        records, stats = parse_journal(data)
    except InputError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except OSError:
        print("error: cannot read the input", file=sys.stderr)
        return 2
    report = build_report(records, stats, args.lang)
    sys.stdout.write(render_json(report) if args.json else render_text(report))
    return 1 if report["stops"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
