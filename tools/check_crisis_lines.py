#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check the crisis lines directory of Gloxi: country, language, official address, date.

The directory is ``gloxi/src/gloxi/data/crisis_lines.toml``. Gloxi names crisis
lines only from this file, so every entry must say where it applies, in which
language the line works, where it was checked (an official https address) and
when. For every ``[[line]]`` entry the check reports an error when:

* ``country`` is missing, empty, not a country code (``ES``, ``ES-CT``) or not
  listed in the ``[countries]`` table;
* the language is missing: neither ``language`` (the language of the line, as
  shown to the person) nor ``for_language`` (a language code) is a non-empty
  string;
* the official address ``source`` is missing, is not an https URL, has no host,
  carries a user name or password, or names a local or private host
  (``localhost``, loopback, private, link-local, reserved or otherwise
  non-global addresses, numeric hosts that are not plain IP addresses);
* the verification date ``checked`` is missing, is not a TOML local date or a
  ``YYYY-MM-DD`` string, is later than ``--today``, or is more than twelve
  calendar months before ``--today`` (exactly twelve months is still accepted);
* ``name`` or ``phone`` is missing or empty, or ``status`` is not one of
  ``active``, ``paused``, ``unverified``;
* a text field holds control, invisible or bidirectional characters;
* the entry repeats an earlier one (same country and phone, or same country
  and name).

The check never changes the file and never judges or rewrites phone numbers.
It only reads files, opens them without following symbolic links and without
blocking on FIFOs, and never uses the network. A file larger than 1 MiB, a
file that is not UTF-8, not TOML, or nested deeper than 16 levels cannot be
checked (exit code 2).

The check is off unless ``VILNA_CHECK_CRISIS_LINES=1`` is set or ``--enable``
is given; without it the exit code is 2.

Run: VILNA_CHECK_CRISIS_LINES=1 python3 tools/check_crisis_lines.py [--today YYYY-MM-DD]
Without --path, the directory of this repository is checked.
Exit code: 0 all good, 1 problems found, 2 wrong call, switched off, or an
input that cannot be checked.
"""

from __future__ import annotations

import argparse
import datetime
import ipaddress
import json
import os
import re
import stat
import sys
import tomllib
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
DEFAULT_FILE = "gloxi/src/gloxi/data/crisis_lines.toml"
ENABLE_ENV = "VILNA_CHECK_CRISIS_LINES"

MAX_FILE_BYTES = 1024 * 1024
MAX_DEPTH = 16
MAX_ENTRIES = 10_000
MAX_COUNTRIES = 1_000
MAX_TEXT = 2_000
MAX_URL = 2_048

STATUSES = frozenset({"active", "paused", "unverified"})
COUNTRY_RE = re.compile(r"[A-Z]{2}(?:-[A-Z0-9]{1,3})?")
LANGUAGE_CODE_RE = re.compile(r"[a-z]{2,3}(?:@[a-z]+)?")
DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
TEXT_FIELDS = (
    "country",
    "name",
    "phone",
    "status",
    "hours",
    "source",
    "language",
    "for_language",
    "zone",
    "audience",
    "option",
)
# Invisible and bidirectional characters that must not hide inside a field.
INVISIBLE = frozenset(
    "\u00ad\u034f\u061c\u180e\u200b\u200c\u200d\u200e\u200f"
    "\u202a\u202b\u202c\u202d\u202e\u2060\u2061\u2062\u2063\u2064"
    "\u2066\u2067\u2068\u2069\ufeff"
)
LOCAL_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home", ".arpa")


class InputError(Exception):
    """Input that cannot be read or parsed safely (exit code 2)."""


@dataclass(frozen=True)
class Finding:
    entry: int  # 1-based number of the [[line]] entry, 0 for the whole file
    line: int  # line in the file, 0 when unknown
    rule: str
    message: str

    def as_dict(self) -> dict[str, object]:
        return {"entry": self.entry, "line": self.line, "rule": self.rule, "message": self.message}


def show(text: object, limit: int = 80) -> str:
    """A short, escaped form of a value for a message (never raw control characters)."""
    value = text if isinstance(text, str) else repr(text)
    out = []
    for ch in value[:limit]:
        if ch.isprintable() and ch not in INVISIBLE:
            out.append(ch)
        else:
            out.append(f"\\u{ord(ch):04x}" if ord(ch) <= 0xFFFF else f"\\U{ord(ch):08x}")
    return "".join(out) + ("..." if len(value) > limit else "")


# --------------------------------------------------------------------------------------
# Reading
# --------------------------------------------------------------------------------------


def read_file(path: Path, label: str) -> bytes:
    """Read a regular file without following a symbolic link and without blocking."""
    try:
        info = os.lstat(path)
    except OSError as err:
        raise InputError(f"{label}: {err.strerror or err}") from None
    except ValueError:
        raise InputError(f"{label}: invalid file name") from None
    if stat.S_ISLNK(info.st_mode):
        raise InputError(f"{label}: is a symbolic link; not followed")
    if not stat.S_ISREG(info.st_mode):
        raise InputError(f"{label}: not a regular file")
    if info.st_size > MAX_FILE_BYTES:
        raise InputError(f"{label}: larger than {MAX_FILE_BYTES} bytes")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    flags |= getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
        with os.fdopen(fd, "rb") as fh:
            opened = os.fstat(fh.fileno())
            if not stat.S_ISREG(opened.st_mode):
                raise InputError(f"{label}: not a regular file")
            data = fh.read(MAX_FILE_BYTES + 1)
    except OSError as err:
        raise InputError(f"{label}: {err.strerror or err}") from None
    if len(data) > MAX_FILE_BYTES:
        raise InputError(f"{label}: larger than {MAX_FILE_BYTES} bytes")
    return data


def decode(data: bytes, label: str) -> str:
    if b"\x00" in data:
        raise InputError(f"{label}: contains a NUL byte")
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as err:
        line = data[: err.start].count(b"\n") + 1
        raise InputError(f"{label}:{line}: not valid UTF-8") from None


def nesting_depth(text: str) -> int:
    """Deepest nesting of arrays and inline tables in TOML text, strings skipped."""
    depth = 0
    deepest = 0
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "#":
            end = text.find("\n", i)
            i = n if end < 0 else end
            continue
        if ch in "\"'":
            if text[i : i + 3] == ch * 3:
                close = text.find(ch * 3, i + 3)
                i = n if close < 0 else close + 3
                continue
            j = i + 1
            while j < n and text[j] != ch and text[j] != "\n":
                if ch == '"' and text[j] == "\\":
                    j += 1
                j += 1
            i = j + 1
            continue
        if ch in "[{":
            depth += 1
            deepest = max(deepest, depth)
            if deepest > MAX_DEPTH:
                return deepest
        elif ch in "]}":
            depth = max(0, depth - 1)
        i += 1
    return deepest


def entry_lines(text: str) -> list[int]:
    """Line numbers of the ``[[line]]`` headers, in order."""
    found = []
    for number, raw in enumerate(text.split("\n"), 1):
        if re.match(r"\s*\[\[\s*line\s*\]\]", raw):
            found.append(number)
    return found


def parse(text: str, label: str) -> dict:
    if nesting_depth(text) > MAX_DEPTH:
        raise InputError(f"{label}: nested deeper than {MAX_DEPTH} levels")
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as err:
        raise InputError(f"{label}: not valid TOML: {show(str(err), 200)}") from None
    except RecursionError:
        raise InputError(f"{label}: nested too deeply") from None
    except ValueError as err:  # for example an integer beyond the digit limit
        raise InputError(f"{label}: cannot be parsed: {show(str(err), 200)}") from None


# --------------------------------------------------------------------------------------
# Field checks
# --------------------------------------------------------------------------------------


def bad_characters(value: str) -> bool:
    for ch in value:
        if ch in INVISIBLE or ch in "\u2028\u2029":
            return True
        if unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Co", "Cn"):
            return True
    return False


def _leap(year: int) -> bool:
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def plus_months(day: datetime.date, months: int) -> datetime.date:
    """The same day ``months`` later, or the last day of that month (29 February)."""
    month_index = day.month - 1 + months
    year = day.year + month_index // 12
    month = month_index % 12 + 1
    lengths = (31, 29 if _leap(year) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
    return datetime.date(year, month, min(day.day, lengths[month - 1]))


def host_problem(host: str) -> str | None:
    """Why a URL host is local or private, or None when it looks public."""
    name = host.rstrip(".").lower()
    if not name:
        return "has no host"
    if name == "localhost" or name.endswith(LOCAL_SUFFIXES):
        return "is a local host"
    try:
        ip = ipaddress.ip_address(name)
    except ValueError:
        ip = None
    if ip is not None:
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        if not ip.is_global or ip.is_multicast:
            return "is a local, private or reserved address"
        return None
    if ":" in name:
        return "is not a valid host"
    labels = name.split(".")
    if all(re.fullmatch(r"(?:0x[0-9a-f]+|[0-9]+)", part) for part in labels):
        # 2130706433, 0x7f000001, 0177.0.0.1, 127.1: numeric forms of an address.
        return "is a numeric host that is not a plain IP address"
    if len(labels) < 2 or any(not part for part in labels):
        return "is a local host name"
    if not re.fullmatch(r"[a-z0-9._-]+", name):
        try:
            name.encode("idna")
        except UnicodeError:
            return "is not a valid host"
    return None


def url_problem(value: str) -> str | None:
    if len(value) > MAX_URL:
        return "is too long"
    if any(ch.isspace() for ch in value) or bad_characters(value) or "\\" in value:
        return "contains white space, a backslash or invisible characters"
    try:
        parts = urlsplit(value)
        host = parts.hostname
        parts.port  # noqa: B018 - raises ValueError for a bad port
    except ValueError:
        return "cannot be parsed"
    if parts.scheme.lower() != "https":
        return f"must use https, not {show(parts.scheme or 'no scheme', 20)}"
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        return "must not carry a user name or password"
    if not host:
        return "has no host"
    return host_problem(host)


def parse_checked(value: object) -> tuple[datetime.date | None, str | None]:
    if isinstance(value, datetime.datetime):
        return None, "must be a date without a time"
    if isinstance(value, datetime.date):
        return value, None
    if isinstance(value, str):
        if not DATE_RE.fullmatch(value):
            return None, "must be a date written YYYY-MM-DD"
        try:
            return datetime.date.fromisoformat(value), None
        except ValueError:
            return None, "is not a real calendar date"
    return None, "must be a date"


def text_of(entry: dict, key: str) -> str | None:
    value = entry.get(key)
    if isinstance(value, str) and value.strip():
        return value
    return None


def check_directory(
    data: dict, lines: Sequence[int], today: datetime.date
) -> tuple[int, list[Finding]]:
    findings: list[Finding] = []

    def add(entry: int, rule: str, message: str) -> None:
        line = lines[entry - 1] if 1 <= entry <= len(lines) else 0
        findings.append(Finding(entry, line, rule, message))

    countries = data.get("countries")
    known: set[str] | None = None
    if countries is None:
        add(0, "countries-missing", "the [countries] table is missing")
    elif not isinstance(countries, dict):
        add(0, "countries-invalid", "countries must be a table")
    else:
        if len(countries) > MAX_COUNTRIES:
            raise InputError(f"more than {MAX_COUNTRIES} countries")
        known = set(countries)
        for code, names in countries.items():
            if not COUNTRY_RE.fullmatch(code):
                add(0, "country-code", f"country {show(code)} is not a country code")
            if not isinstance(names, dict) or not names:
                add(0, "country-names", f"country {show(code)} has no names")

    entries = data.get("line")
    if entries is None or entries == []:
        add(0, "no-entries", "the directory has no [[line]] entries")
        return 0, findings
    if not isinstance(entries, list):
        add(0, "no-entries", "line must be an array of tables")
        return 0, findings
    if len(entries) > MAX_ENTRIES:
        raise InputError(f"more than {MAX_ENTRIES} entries")

    seen_phone: dict[tuple[str, str], int] = {}
    seen_name: dict[tuple[str, str], int] = {}
    for index, entry in enumerate(entries, 1):
        if not isinstance(entry, dict) or not entry:
            add(index, "empty-entry", "the entry is empty")
            continue

        for key in TEXT_FIELDS:
            value = entry.get(key)
            if isinstance(value, str):
                if len(value) > MAX_TEXT:
                    add(index, "too-long", f"{key} is longer than {MAX_TEXT} characters")
                elif bad_characters(value):
                    message = f"{key} has control, invisible or bidirectional characters"
                    add(index, "bad-characters", message)

        country = text_of(entry, "country")
        if country is None:
            add(index, "country-missing", "country is missing or empty")
        elif not COUNTRY_RE.fullmatch(country):
            add(index, "country-invalid", f"country {show(country)} is not a country code")
        elif known is not None and country not in known:
            add(index, "country-unknown", f"country {show(country)} is not in [countries]")

        language = text_of(entry, "language")
        for_language = text_of(entry, "for_language")
        if language is None and for_language is None:
            if "language" in entry or "for_language" in entry:
                add(index, "language-missing", "language is empty or not a string")
            else:
                add(index, "language-missing", "language is missing")
        if for_language is not None and not LANGUAGE_CODE_RE.fullmatch(for_language):
            message = f"for_language {show(for_language)} is not a language code"
            add(index, "language-invalid", message)

        source = text_of(entry, "source")
        if source is None:
            add(index, "source-missing", "official address (source) is missing or empty")
        else:
            problem = url_problem(source.strip())
            if problem:
                add(index, "source-invalid", f"official address {problem}")

        if "checked" not in entry:
            add(index, "checked-missing", "verification date (checked) is missing")
        else:
            checked, problem = parse_checked(entry["checked"])
            if checked is None:
                add(index, "checked-invalid", f"verification date {problem}")
            elif checked > today:
                message = f"verification date {checked.isoformat()} is after {today.isoformat()}"
                add(index, "checked-future", message)
            elif today > plus_months(checked, 12):
                message = (
                    f"verification date {checked.isoformat()} is more than 12 months"
                    f" before {today.isoformat()}"
                )
                add(index, "checked-stale", message)

        for key in ("name", "phone"):
            if text_of(entry, key) is None:
                add(index, f"{key}-missing", f"{key} is missing or empty")
        status = entry.get("status")
        if status is None:
            add(index, "status-missing", "status is missing")
        elif not isinstance(status, str) or status not in STATUSES:
            add(index, "status-invalid", "status must be active, paused or unverified")

        if country:
            phone = text_of(entry, "phone")
            name = text_of(entry, "name")
            if phone:
                key_phone = (country, " ".join(phone.split()))
                if key_phone in seen_phone:
                    first = seen_phone[key_phone]
                    add(index, "duplicate", f"same country and phone as entry {first}")
                else:
                    seen_phone[key_phone] = index
            if name:
                key_name = (country, " ".join(name.split()).casefold())
                if key_name in seen_name:
                    first = seen_name[key_name]
                    add(index, "duplicate", f"same country and name as entry {first}")
                else:
                    seen_name[key_name] = index
    return len(entries), findings


# --------------------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------------------


def parse_today(text: str) -> datetime.date | None:
    if not DATE_RE.fullmatch(text):
        return None
    try:
        return datetime.date.fromisoformat(text)
    except ValueError:
        return None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="check_crisis_lines.py",
        description="Check the crisis lines directory: country, language, official address, date.",
    )
    parser.add_argument("--enable", action="store_true", help=f"run the check (or {ENABLE_ENV}=1)")
    parser.add_argument(
        "--root", default=None, help="repository root (default: the repo of this file)"
    )
    parser.add_argument(
        "--path", default=None, help=f"directory file (default: {DEFAULT_FILE} under the root)"
    )
    parser.add_argument("files", nargs="*", metavar="FILE", help="directory file (same as --path)")
    parser.add_argument(
        "--today", default=None, metavar="YYYY-MM-DD", help="date of the check (default: today)"
    )
    parser.add_argument("--json", action="store_true", help="print JSON")
    return parser


def emit_error(message: str, as_json: bool) -> int:
    if as_json:
        print(json.dumps({"ok": False, "exit_code": 2, "error": message}, ensure_ascii=False))
    print(f"check_crisis_lines: {message}", file=sys.stderr)
    return 2


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(None if argv is None else list(argv))
    except SystemExit as err:
        return 0 if err.code in (0, None) else 2
    as_json = bool(args.json)
    enabled = args.enable or os.environ.get(ENABLE_ENV) == "1"
    if not enabled:
        message = f"check_crisis_lines is off: set {ENABLE_ENV}=1 or pass --enable"
        return emit_error(message, as_json)

    if args.today is None:
        today = datetime.date.today()
    else:
        parsed = parse_today(args.today)
        if parsed is None:
            return emit_error("--today needs a real date written YYYY-MM-DD", as_json)
        today = parsed

    if len(args.files) > 1 or (args.files and args.path):
        return emit_error("give at most one directory file", as_json)
    given = args.path if args.path else (args.files[0] if args.files else None)
    root = Path(args.root) if args.root else ROOT
    if given is None:
        path = root / DEFAULT_FILE
        label = DEFAULT_FILE if args.root is None else str(path)
    else:
        if "\0" in given:
            return emit_error("a file name cannot hold a NUL byte", as_json)
        candidate = Path(given)
        path = candidate if candidate.is_absolute() or args.root is None else root / candidate
        label = given
    label = show(label, 300)

    try:
        raw = read_file(path, label)
        text = decode(raw, label)
        data = parse(text, label)
        count, findings = check_directory(data, entry_lines(text), today)
    except InputError as err:
        return emit_error(str(err), as_json)
    except (OSError, ValueError, RecursionError, MemoryError) as err:
        return emit_error(f"{label}: cannot be checked ({type(err).__name__})", as_json)

    findings.sort(key=lambda f: (f.entry, f.line, f.rule, f.message))
    code = 1 if findings else 0
    if as_json:
        print(
            json.dumps(
                {
                    "ok": not findings,
                    "exit_code": code,
                    "file": label,
                    "today": today.isoformat(),
                    "entries": count,
                    "errors": len(findings),
                    "findings": [f.as_dict() for f in findings],
                },
                indent=2,
                ensure_ascii=False,
            )
        )
    else:
        for f in findings:
            where = f"{label}:{f.line}" if f.line else label
            entry = f"entry {f.entry}: " if f.entry else ""
            print(f"{where}: error: {f.rule}: {entry}{f.message}")
        print(
            f"check_crisis_lines: {count} entries checked, {len(findings)} errors"
            f" (today {today.isoformat()})"
        )
    return code


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.stderr.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.exit(main())
