#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Records of the native-speaker review of the translations, and the "15 languages" gate (D181).

The status file (TOML, by default ``tools/translation_review.toml`` next to this script) has,
for every language of ADR 0009 (uk, en, es, pl, de, fr, it, ro, cs, lt, ca, ca@valencia, gl,
eu, pt) and every area (installer, gloxi, site, store, tinta), one table:

    [languages.uk.installer]
    machine = false               # the translation was made by a machine
    reviewed_by_native = true     # a native speaker has read it
    reviewer_credit = ""          # a handle, only with the reviewer's consent; empty by default
    date = "2026-12-01"           # the day of the review, YYYY-MM-DD as a string; "" if none
    share_percent_checked = 100   # how much of the area the reviewer read, 0 to 100

The gate: a language counts for the site ("now N languages, soon 15") only when
reviewed_by_native is true for installer AND gloxi AND site. store and tinta are recorded
but do not decide the count.

Commands:
    check    the file follows the schema; problems are listed with their line
    report   the internal table (one row per language, one column per area) and the line
             "Now N languages, soon 15."

What is refused: a missing language or area; a language or area the schema does not know;
a language written twice (also as [languages.ca] and [languages."ca"]); a repeated key; a
key that only looks like a language (Cyrillic letters, full-width characters, a zero-width
character, ca_ES@valencia, ca-valencia ...); a wrong type; a date that is not YYYY-MM-DD,
is not a real day or is in the future; a share outside 0..100; a credit that holds an email
address, a phone number, a path in a home folder or a link (personal data), or hidden
characters; control characters anywhere; a file over 256 KiB, a line over 4 KiB, arrays or
inline tables nested deeper than 4, a NUL byte, a BOM, text that is not UTF-8.

The tool only reads the status file. It writes nothing, runs nothing and uses no network.
The status file is untrusted input: everything printed from it goes through shown().

The command line works only with VILNA_TRANSLATION_REVIEW=1 (off by default); --help works
always.

Run: python3 tools/translation_review.py check [FILE] [--json] [--strict] [--lang LANG]
     python3 tools/translation_review.py report [FILE] [--json] [--lang LANG]
FILE may be "-" for standard input. Without FILE, tools/translation_review.toml is read.
Exit code: 0 the file is fine (warnings allowed, unless --strict), 1 problems found in the
file, 2 wrong call, switched off, or a file that cannot be read or parsed.
"""

from __future__ import annotations

import argparse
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

__all__ = [
    "AREAS",
    "GATE_AREAS",
    "LANGUAGES",
    "Entry",
    "InputError",
    "Problem",
    "Status",
    "check_status",
    "counted_languages",
    "load_status",
    "main",
    "parse_status",
    "render_report",
]

ENV_FLAG = "VILNA_TRANSLATION_REVIEW"
DOMAIN = "vilna-translation-review"
DEFAULT_FILE = Path(__file__).resolve().parent / "translation_review.toml"

LANGUAGES = (
    "uk", "en", "es", "pl", "de", "fr", "it", "ro",
    "cs", "lt", "ca", "ca@valencia", "gl", "eu", "pt",
)  # fmt: skip
AREAS = ("installer", "gloxi", "site", "store", "tinta")
GATE_AREAS = ("installer", "gloxi", "site")
TARGET = 15
FIELDS = (
    "machine",
    "reviewed_by_native",
    "reviewer_credit",
    "date",
    "share_percent_checked",
)
REQUIRED_FIELDS = ("machine", "reviewed_by_native", "date", "share_percent_checked")

MAX_BYTES = 256 * 1024
MAX_LINE = 4 * 1024
MAX_DEPTH = 4
MAX_CREDIT = 80
MAX_PROBLEMS = 500
MAX_SHOWN = 60
OLDEST_YEAR = 2020

ERROR, WARNING = "error", "warning"


def N_(text: str) -> str:
    """Marks a sentence for gettext without translating it."""
    return text


M: dict[str, str] = {
    "bad_utf8": N_("the file is not UTF-8."),
    "bom": N_("the file starts with a byte order mark."),
    "nul": N_("the file contains a NUL byte."),
    "too_big": N_("the file is larger than {limit} bytes."),
    "long_line": N_("line {line} is longer than {limit} bytes."),
    "deep": N_("arrays or inline tables are nested deeper than {limit}."),
    "bad_toml": N_("line {line}: the file is not valid TOML: {why}"),
    "duplicate": N_("line {line}: a key or table is written twice (a duplicate language or area)."),
    "too_nested": N_("the file is nested too deeply to read."),
    "missing": N_("the file does not exist."),
    "denied": N_("the file cannot be opened (no permission)."),
    "not_regular": N_("the file is not a regular file."),
    "cannot_read": N_("the file cannot be read: {why}"),
    "bad_stdin": N_("standard input cannot be read: {why}"),
    "not_table": N_("{where}: must be a table."),
    "missing_version": N_("version is missing; it must be 1."),
    "bad_version": N_("version must be the integer 1."),
    "unknown_top": N_("{where}: unknown key; only version and languages are allowed."),
    "missing_languages": N_("the [languages] table is missing."),
    "missing_language": N_("language {lang}: missing from the file."),
    "unknown_language": N_("{where}: not one of the 15 languages."),
    "lookalike_language": N_("{where}: looks like the language {lang} but is written differently."),
    "duplicate_language": N_("language {lang}: written twice."),
    "missing_area": N_("{lang}: area {area} is missing."),
    "unknown_area": N_("{where}: not one of the areas installer, gloxi, site, store, tinta."),
    "lookalike_area": N_("{where}: looks like the area {area} but is written differently."),
    "missing_field": N_("{where}: field {key} is missing."),
    "unknown_field": N_("{where}: unknown field."),
    "not_bool": N_("{where}: {key} must be true or false."),
    "not_string": N_("{where}: {key} must be a string."),
    "not_int": N_("{where}: {key} must be an integer."),
    "bad_share": N_("{where}: share_percent_checked must be from 0 to 100."),
    "bad_date": N_("{where}: date must be YYYY-MM-DD as a string, or empty."),
    "not_a_day": N_("{where}: date is not a real day."),
    "future_date": N_("{where}: date is in the future."),
    "old_date": N_("{where}: date is before {year}."),
    "reviewed_no_date": N_("{where}: reviewed by a native speaker, but date is empty."),
    "date_not_reviewed": N_("{where}: a date is given, but the area is not reviewed."),
    "credit_not_reviewed": N_("{where}: a credit is given, but the area is not reviewed."),
    "reviewed_partial": N_("{where}: reviewed, but only {share}% was checked."),
    "credit_long": N_("{where}: reviewer_credit is longer than {limit} characters."),
    "credit_space": N_("{where}: reviewer_credit has spaces at the start or the end."),
    "hidden_chars": N_("{where}: {key} has control, hidden or direction-changing characters."),
    "credit_email": N_("{where}: reviewer_credit looks like an email address (personal data)."),
    "credit_phone": N_("{where}: reviewer_credit looks like a phone number (personal data)."),
    "credit_home": N_("{where}: reviewer_credit has a path in a home folder (personal data)."),
    "credit_link": N_("{where}: reviewer_credit has a link or an @ profile (personal data)."),
    "more_problems": N_("{count} more problems are not listed."),
    "check_ok": N_("The review status is valid: {errors} errors, {warnings} warnings."),
    "check_bad": N_("The review status has problems: {errors} errors, {warnings} warnings."),
    "table_title": N_("Translation review by native speakers (internal)"),
    "col_language": N_("language"),
    "col_counted": N_("counted"),
    "yes": N_("yes"),
    "no": N_("no"),
    "legend": N_(
        "Cell: R reviewed by a native speaker, M machine translation, - neither; "
        "the number is the share checked, in percent."
    ),
    "gate_note": N_("A language counts only when installer, gloxi and site are reviewed."),
    "sentence": N_("Now {count} languages, soon 15."),
    "not_reported": N_("The review status has problems; no count is given."),
    "switched_off": N_(
        "The translation review tool is switched off. Set VILNA_TRANSLATION_REVIEW=1 to use it."
    ),
    "bad_lang": N_("--lang must be one of the 15 languages."),
    "strict_report": N_("--strict is only for check."),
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
    """The file cannot be read or parsed at all. Exit code 2."""

    def __init__(self, key: str, **params: Any) -> None:
        super().__init__(key)
        self.key = key
        self.params = params


@dataclass(frozen=True)
class Problem:
    where: str
    code: str
    severity: str = ERROR
    line: int = 0
    params: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Entry:
    machine: bool
    reviewed_by_native: bool
    reviewer_credit: str
    date: str
    share_percent_checked: int


@dataclass
class Status:
    entries: dict[str, dict[str, Entry]]
    problems: list[Problem]
    dropped: int = 0

    @property
    def errors(self) -> int:
        return sum(1 for p in self.problems if p.severity == ERROR)

    @property
    def warnings(self) -> int:
        return sum(1 for p in self.problems if p.severity != ERROR) + (1 if self.dropped else 0)


# --- showing values from the file ------------------------------------------------------

_HIDDEN_CATEGORIES = ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp")


def _hidden(text: str) -> bool:
    return any(unicodedata.category(ch) in _HIDDEN_CATEGORIES for ch in text)


def shown(value: Any, limit: int = MAX_SHOWN) -> str:
    """A value from the file, safe to print: no control, hidden or bidi characters, short."""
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


def format_problem(p: Problem, t: Translator = ENGLISH, path: str | None = None) -> str:
    key = M.get(p.code, p.code)
    params: dict[str, Any] = {
        k: (shown(v) if isinstance(v, str) else v) for k, v in p.params.items()
    }
    params.update(where=shown(p.where), line=p.line)
    if "lang" in p.params:
        params["lang"] = shown(p.params["lang"])
    try:
        text = t(key).format(**params)
    except (KeyError, IndexError, ValueError):
        text = key
    prefix = f"line {p.line}: " if p.line and not text.startswith("line ") else ""
    where = f"{shown(path, 300)}: " if path else ""
    return f"{where}{p.severity}: [{p.code}] {prefix}{text}"


def format_input_error(e: InputError, t: Translator = ENGLISH) -> str:
    key = M.get(e.key, e.key)
    params = {k: (shown(v, 200) if isinstance(v, str) else v) for k, v in e.params.items()}
    try:
        return t(key).format(**params)
    except (KeyError, IndexError, ValueError):
        return key


# --- reading ---------------------------------------------------------------------------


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


def read_bytes(path: str, limit: int = MAX_BYTES) -> bytes:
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


def parse_toml(data: bytes) -> tuple[dict[str, Any], str]:
    """Bytes to a TOML document. Raises InputError when it cannot be parsed."""
    if len(data) > MAX_BYTES:
        raise InputError("too_big", limit=MAX_BYTES)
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
        return tomllib.loads(text), text
    except RecursionError:
        raise InputError("too_nested") from None
    except tomllib.TOMLDecodeError as e:
        message = str(e)
        line = _error_line(message)
        if "twice" in message or "overwrite" in message:
            raise InputError("duplicate", line=line) from None
        raise InputError("bad_toml", line=line, why=message) from None
    except (ValueError, TypeError, MemoryError) as e:
        # e.g. an integer with more digits than Python converts
        raise InputError("bad_toml", line=0, why=type(e).__name__) from None


# --- line numbers of tables and keys -----------------------------------------------------

_HEADER = re.compile(r"^\s*\[\[?(.*?)\]\]?\s*(?:#.*)?$")
_KEY_LINE = re.compile(r"""^\s*("(?:[^"\\\\]|\\\\.)*"|'[^']*'|[A-Za-z0-9_\".@-]+)\s*=""")


def _split_key(text: str) -> list[str]:
    parts: list[str] = []
    cur = ""
    quote = ""
    for ch in text.strip():
        if quote:
            if ch == quote:
                quote = ""
            else:
                cur += ch
        elif ch in "\"'":
            quote = ch
        elif ch == ".":
            parts.append(cur.strip())
            cur = ""
        else:
            cur += ch
    parts.append(cur.strip())
    return parts


def line_index(text: str) -> dict[tuple[str, ...], int]:
    """Path of a table or key -> the line where it is written (first one wins)."""
    index: dict[tuple[str, ...], int] = {}
    table: tuple[str, ...] = ()
    for number, line in enumerate(text.split("\n"), 1):
        m = _HEADER.match(line)
        if m:
            table = tuple(_split_key(m.group(1)))
            index.setdefault(table, number)
            continue
        k = _KEY_LINE.match(line)
        if k:
            index.setdefault(table + tuple(_split_key(k.group(1))), number)
    return index


# --- look-alike keys ---------------------------------------------------------------------

_LOOKALIKE = str.maketrans(
    {
        "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p", "\u0441": "c",
        "\u0443": "y", "\u0445": "x", "\u0456": "i", "\u0458": "j", "\u0455": "s", "\u03bd": "v",
        "\u04bb": "h", "\u0501": "d", "\u051b": "q", "\u0261": "g", "\u03b1": "a", "\u03bf": "o",
        "\u217c": "l", "\u2170": "i", "\uff20": "@",
    }
)  # fmt: skip
_SEPARATORS = str.maketrans({"_": "@", "-": "@", " ": "@", ".": "@", "+": "@"})


def fold(key: str) -> str:
    """The key as it looks in plain ASCII: NFKC, invisible chars removed, lower case."""
    text = unicodedata.normalize("NFKC", key)
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Cf")
    text = text.translate(_LOOKALIKE).lower().strip()
    return text


def lookalike_of(key: str, known: Sequence[str]) -> str | None:
    """The known name that *key* imitates, or None."""
    if key in known:
        return None
    folded = fold(key)
    if folded in known:
        return folded
    loose = folded.translate(_SEPARATORS)
    if loose in known:
        return loose
    if "valenc" in loose and loose.startswith("ca"):
        return "ca@valencia"
    base = loose.split("@", 1)[0]
    if base in known and base != "ca@valencia":
        return base
    return None


# --- personal data in a credit -----------------------------------------------------------

_EMAIL = re.compile(r"[^\s@]+\s*@\s*[^\s@]+")
_OBFUSCATED = re.compile(r"\S+\s*[\[({\uff08]\s*(?:at|@|dog)\s*[\])}\uff09]\s*\S+", re.IGNORECASE)
_PHONE = re.compile(r"(?:\+|\b00)\s*\d[\d\s().-]{6,}\d|\(\d{3}\)\s*\d{3}-\d{4}|\d(?:[\s.-]?\d){8,}")
_HOME = re.compile(r"(?:/home/|/Users/|[A-Za-z]:[\\\\/]+Users[\\\\/]|~/)[^\s/\\\\]+", re.IGNORECASE)
_LINK = re.compile(r"\b(?:https?://|www\.|mailto:|t\.me/)|(?:^|\s)@\w", re.IGNORECASE)


def credit_problem(credit: str) -> str | None:
    """The code of the personal-data problem in a credit, or None."""
    text = fold(credit)
    if _EMAIL.search(text) or _OBFUSCATED.search(text):
        return "credit_email"
    if _PHONE.search(text):
        return "credit_phone"
    if _HOME.search(text):
        return "credit_home"
    if _LINK.search(text):
        return "credit_link"
    return None


# --- the schema --------------------------------------------------------------------------

_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


class _Checker:
    def __init__(self, text: str, today: datetime.date) -> None:
        self.lines = line_index(text)
        self.today = today
        self.problems: list[Problem] = []
        self.dropped = 0
        self.entries: dict[str, dict[str, Entry]] = {}
        self.aliases: dict[str, str] = {}

    def add(
        self,
        where: str,
        code: str,
        path: tuple[str, ...],
        severity: str = ERROR,
        **params: Any,
    ) -> None:
        if len(self.problems) >= MAX_PROBLEMS:
            self.dropped += 1
            return
        line = 0
        probe = path
        while probe and not line:
            line = self.lines.get(probe, 0)
            probe = probe[:-1]
        if not line and path:
            # A missing area or language: point to the first line of its parent table.
            below = sorted(n for key, n in self.lines.items() if key[: len(path)] == path)
            line = below[0] if below else 0
        self.problems.append(Problem(where, code, severity, line, params))

    def top(self, doc: dict[str, Any]) -> dict[str, Any] | None:
        if "version" not in doc:
            self.add("version", "missing_version", ("version",))
        elif type(doc["version"]) is not int or doc["version"] != 1:
            self.add("version", "bad_version", ("version",))
        for key in doc:
            if key not in ("version", "languages"):
                self.add(key, "unknown_top", (key,))
        if "languages" not in doc:
            self.add("languages", "missing_languages", ())
            return None
        langs = doc["languages"]
        if not isinstance(langs, dict):
            self.add("languages", "not_table", ("languages",))
            return None
        return langs

    def languages(self, langs: dict[str, Any]) -> None:
        present = {k for k in langs if k in LANGUAGES}
        for key, value in langs.items():
            if key in LANGUAGES:
                self.language(key, value)
                continue
            like = lookalike_of(key, LANGUAGES)
            if like is None:
                self.add(f"languages.{key}", "unknown_language", ("languages", key))
                continue
            self.add(f"languages.{key}", "lookalike_language", ("languages", key), lang=like)
            if like in present or like in self.aliases:
                self.add(
                    f"languages.{key}",
                    "duplicate_language",
                    ("languages", key),
                    lang=like,
                )
            else:
                self.aliases[like] = key
        for lang in LANGUAGES:
            if lang not in present:
                self.add("languages." + lang, "missing_language", ("languages",), lang=lang)

    def language(self, lang: str, value: Any) -> None:
        where = f"languages.{lang}"
        if not isinstance(value, dict):
            self.add(where, "not_table", ("languages", lang))
            return
        areas: dict[str, Entry] = {}
        found: set[str] = set()
        for area, body in value.items():
            name = area
            if area not in AREAS:
                like = lookalike_of(area, AREAS)
                if like is None:
                    self.add(f"{where}.{area}", "unknown_area", ("languages", lang, area))
                    continue
                self.add(
                    f"{where}.{area}",
                    "lookalike_area",
                    ("languages", lang, area),
                    area=like,
                )
                if like in value:
                    continue
                name = like
            found.add(name)
            entry = self.area(f"{where}.{area}", ("languages", lang, area), body)
            if entry is not None and name not in areas:
                areas[name] = entry
        for area in AREAS:
            if area not in found:
                self.add(
                    f"{where}.{area}",
                    "missing_area",
                    ("languages", lang),
                    lang=lang,
                    area=area,
                )
        self.entries[lang] = areas

    def area(self, where: str, path: tuple[str, ...], body: Any) -> Entry | None:
        if not isinstance(body, dict):
            self.add(where, "not_table", path)
            return None
        ok = True
        for key in body:
            if key not in FIELDS:
                self.add(f"{where}.{key}", "unknown_field", path + (key,))
        for key in REQUIRED_FIELDS:
            if key not in body:
                self.add(where, "missing_field", path, key=key)
                ok = False
        machine = body.get("machine")
        reviewed = body.get("reviewed_by_native")
        credit = body.get("reviewer_credit", "")
        share = body.get("share_percent_checked")
        for key, value in (("machine", machine), ("reviewed_by_native", reviewed)):
            if key in body and not isinstance(value, bool):
                self.add(f"{where}.{key}", "not_bool", path + (key,), key=key)
                ok = False
        if "reviewer_credit" in body and not isinstance(credit, str):
            self.add(
                f"{where}.reviewer_credit",
                "not_string",
                path + ("reviewer_credit",),
                key="reviewer_credit",
            )
            ok = False
            credit = ""
        if "share_percent_checked" in body:
            spot = path + ("share_percent_checked",)
            if type(share) is not int:
                self.add(
                    f"{where}.share_percent_checked",
                    "not_int",
                    spot,
                    key="share_percent_checked",
                )
                ok = False
            elif not 0 <= share <= 100:
                self.add(f"{where}.share_percent_checked", "bad_share", spot)
                ok = False
        date_text = ""
        if "date" in body:
            got = self.date(where, path, body["date"])
            if got is None:
                ok = False
            else:
                date_text = got
        if isinstance(credit, str) and not self.credit(where, path, credit):
            ok = False
        if not ok:
            return None
        assert isinstance(machine, bool) and isinstance(reviewed, bool)
        assert isinstance(share, int) and isinstance(credit, str)
        if reviewed and not date_text:
            self.add(where, "reviewed_no_date", path)
        if not reviewed and date_text:
            self.add(where, "date_not_reviewed", path, WARNING)
        if not reviewed and credit:
            self.add(where, "credit_not_reviewed", path, WARNING)
        if reviewed and share < 100:
            self.add(where, "reviewed_partial", path, WARNING, share=share)
        return Entry(machine, reviewed, credit, date_text, share)

    def date(self, where: str, path: tuple[str, ...], value: Any) -> str | None:
        spot = path + ("date",)
        if not isinstance(value, str):
            # A TOML local date (unquoted) is a datetime.date: the format asks for a string.
            self.add(f"{where}.date", "bad_date", spot)
            return None
        if value == "":
            return ""
        if _hidden(value):
            self.add(f"{where}.date", "hidden_chars", spot, key="date")
            return None
        if not _DATE.fullmatch(value):
            self.add(f"{where}.date", "bad_date", spot)
            return None
        try:
            day = datetime.date(int(value[0:4]), int(value[5:7]), int(value[8:10]))
        except ValueError:
            self.add(f"{where}.date", "not_a_day", spot)
            return None
        if day > self.today:
            self.add(f"{where}.date", "future_date", spot)
            return None
        if day.year < OLDEST_YEAR:
            self.add(f"{where}.date", "old_date", spot, WARNING, year=OLDEST_YEAR)
        return value

    def credit(self, where: str, path: tuple[str, ...], credit: str) -> bool:
        spot = path + ("reviewer_credit",)
        if _hidden(credit):
            self.add(f"{where}.reviewer_credit", "hidden_chars", spot, key="reviewer_credit")
            return False
        if len(credit) > MAX_CREDIT:
            self.add(f"{where}.reviewer_credit", "credit_long", spot, limit=MAX_CREDIT)
            return False
        if credit != credit.strip():
            self.add(f"{where}.reviewer_credit", "credit_space", spot)
            return False
        code = credit_problem(credit)
        if code is not None:
            self.add(f"{where}.reviewer_credit", code, spot)
            return False
        return True


def check_status(doc: dict[str, Any], text: str = "", today: datetime.date | None = None) -> Status:
    checker = _Checker(text, today or datetime.date.today())
    langs = checker.top(doc)
    if langs is not None:
        checker.languages(langs)
    return Status(checker.entries, checker.problems, checker.dropped)


def parse_status(data: bytes, today: datetime.date | None = None) -> Status:
    doc, text = parse_toml(data)
    return check_status(doc, text, today)


def load_status(path: str, today: datetime.date | None = None) -> Status:
    return parse_status(read_bytes(path), today)


def counted_languages(status: Status) -> list[str]:
    """Languages whose installer, gloxi and site areas are all reviewed by a native speaker."""
    out = []
    for lang in LANGUAGES:
        areas = status.entries.get(lang, {})
        if all(a in areas and areas[a].reviewed_by_native for a in GATE_AREAS):
            out.append(lang)
    return out


# --- output ------------------------------------------------------------------------------


def _cell(entry: Entry | None) -> str:
    if entry is None:
        return "?"
    mark = "R" if entry.reviewed_by_native else ("M" if entry.machine else "-")
    return f"{mark} {entry.share_percent_checked}"


def render_report(status: Status, t: Translator = ENGLISH) -> str:
    counted = counted_languages(status)
    head = [t(M["col_language"])] + list(AREAS) + [t(M["col_counted"])]
    rows = [head]
    for lang in LANGUAGES:
        areas = status.entries.get(lang, {})
        rows.append(
            [lang]
            + [_cell(areas.get(a)) for a in AREAS]
            + [t(M["yes"]) if lang in counted else t(M["no"])]
        )
    widths = [max(len(r[i]) for r in rows) for i in range(len(head))]
    lines = [t(M["table_title"]), ""]
    for number, row in enumerate(rows):
        lines.append("  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)).rstrip())
        if number == 0:
            lines.append("  ".join("-" * w for w in widths))
    lines += [
        "",
        t(M["legend"]),
        t(M["gate_note"]),
        t(M["sentence"]).format(count=len(counted)),
    ]
    return "\n".join(lines) + "\n"


def report_json(status: Status, t: Translator = ENGLISH) -> dict[str, Any]:
    counted = counted_languages(status)
    languages: dict[str, Any] = {}
    for lang in LANGUAGES:
        areas = status.entries.get(lang, {})
        languages[lang] = {
            "counted": lang in counted,
            "areas": {
                a: (
                    {
                        "machine": areas[a].machine,
                        "reviewed_by_native": areas[a].reviewed_by_native,
                        "reviewer_credit": areas[a].reviewer_credit,
                        "date": areas[a].date,
                        "share_percent_checked": areas[a].share_percent_checked,
                    }
                    if a in areas
                    else None
                )
                for a in AREAS
            },
        }
    return {
        "languages": languages,
        "counted": counted,
        "count": len(counted),
        "target": TARGET,
        "sentence": t(M["sentence"]).format(count=len(counted)),
    }


def problem_json(p: Problem, t: Translator) -> dict[str, Any]:
    return {
        "where": shown(p.where),
        "line": p.line,
        "code": p.code,
        "severity": p.severity,
        "message": format_problem(p, t).split(f"[{p.code}] ", 1)[-1],
    }


# --- command line ------------------------------------------------------------------------


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Any:
        self.print_usage(sys.stderr)
        print(f"{shown(self.prog, 80)}: error: {shown(message, 300)}", file=sys.stderr)
        raise SystemExit(2)


def _flag_on(env: Mapping[str, str]) -> bool:
    return env.get(ENV_FLAG, "").strip().lower() in ("1", "true", "yes", "on")


def build_parser() -> argparse.ArgumentParser:
    p = _Parser(
        prog="translation_review.py",
        description=(
            "Check the records of the native-speaker review of the translations and count "
            "the languages for the site. Switched off unless VILNA_TRANSLATION_REVIEW=1. "
            "Only reads the status file."
        ),
    )
    p.add_argument("command", choices=("check", "report"))
    p.add_argument(
        "file",
        nargs="?",
        help="the status file (default: tools/translation_review.toml)",
    )
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.add_argument("--lang", help="language of the messages, one of the 15")
    p.add_argument("--localedir", help="where the gettext catalogues are")
    p.add_argument("--strict", action="store_true", help="check: warnings also give exit code 1")
    return p


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    env = os.environ if env is None else env
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as e:
        return 0 if e.code == 0 else 2
    t = ENGLISH
    if args.lang is not None:
        if args.lang not in LANGUAGES:
            print(ENGLISH(M["bad_lang"]), file=sys.stderr)
            return 2
        t = Translator(args.lang, args.localedir)
    wants_help = argv is None and ("-h" in sys.argv[1:] or "--help" in sys.argv[1:])
    if argv is not None:
        wants_help = "-h" in argv or "--help" in argv
    if not wants_help and not _flag_on(env):
        print(t(M["switched_off"]), file=sys.stderr)
        return 2
    if args.strict and args.command != "check":
        print(t(M["strict_report"]), file=sys.stderr)
        return 2
    path = args.file if args.file is not None else str(DEFAULT_FILE)
    try:
        status = load_status(path)
    except InputError as e:
        if args.json:
            print(
                json.dumps(
                    {
                        "ok": False,
                        "input_error": e.key,
                        "message": format_input_error(e, t),
                    },
                    ensure_ascii=False,
                )
            )
        else:
            print(f"{shown(path, 300)}: {format_input_error(e, t)}", file=sys.stderr)
        return 2
    errors, warnings = status.errors, status.warnings
    bad = bool(errors or (args.strict and warnings))
    if args.command == "check":
        if args.json:
            print(
                json.dumps(
                    {
                        "ok": not bad,
                        "errors": errors,
                        "warnings": warnings,
                        "problems": [problem_json(p, t) for p in status.problems],
                        "more": status.dropped,
                    },
                    ensure_ascii=False,
                    indent=1,
                )
            )
        else:
            for p in status.problems:
                print(format_problem(p, t, path), file=sys.stderr)
            if status.dropped:
                print(t(M["more_problems"]).format(count=status.dropped), file=sys.stderr)
            key = "check_bad" if errors else "check_ok"
            print(t(M[key]).format(errors=errors, warnings=warnings))
        return 1 if bad else 0
    # report
    if errors:
        if args.json:
            print(
                json.dumps(
                    {
                        "ok": False,
                        "errors": errors,
                        "warnings": warnings,
                        "problems": [problem_json(p, t) for p in status.problems],
                    },
                    ensure_ascii=False,
                    indent=1,
                )
            )
        else:
            for p in status.problems:
                print(format_problem(p, t, path), file=sys.stderr)
            print(t(M["not_reported"]), file=sys.stderr)
        return 1
    for p in status.problems:
        if not args.json:
            print(format_problem(p, t, path), file=sys.stderr)
    if args.json:
        out = report_json(status, t)
        out["ok"] = True
        out["warnings"] = warnings
        print(json.dumps(out, ensure_ascii=False, indent=1))
    else:
        sys.stdout.write(render_report(status, t))
    return 0


if __name__ == "__main__":
    sys.exit(main())
