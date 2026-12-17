#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Organisation policy files for Vilna: the schema, a validator, a merge and a check (D174).

A policy file says what an organisation wants of the computers of its people: removable media,
screen lock, disk encryption, which Flatpak apps are allowed or blocked, VPN, the browser and the
update window. This module only READS such files and checks them. It applies nothing to the
system, starts no program, opens no network connection and writes no file. Whatever applies a
policy later (and the enrolment bundle of D177, which packs policy.toml) uses the public API below.

The file (TOML, version 1):

    version = 1
    org_id = "example-org"            # a short name, not an email address

    [policy.screen-lock]              # the id: a-z, 0-9, "_" and "-", at most 48 characters
    kind = "screen_lock"              # one of KINDS, at most one policy of each kind
    value = 5                         # what the kind needs, see KIND_HELP
    enforce = true                    # required: true binds, false is advice only
    reason = "Office rule"            # optional text for people, one line, at most 500 characters

Kinds and their values: removable_media ("allow", "read_only", "block"); screen_lock (minutes,
1 to 120); disk_encryption ("optional", "required"); allowed_flatpaks and blocked_flatpaks (a list
of Flatpak app ids); vpn_required (true or false); browser_policy ("default", "managed_extensions",
"no_extensions"); update_window ({ start = "02:00", end = "05:00" }, local time, at least 15
minutes, not over midnight).

What the validator refuses, with the line number: keys and types the schema does not know; a file
over 256 KiB, a line over 16 KiB, brackets nested deeper than 4; a value that holds a path outside
/etc, /var and /usr/share (also with "..", a percent-encoded or look-alike slash); control, format
(bidi, zero-width) and unassigned characters anywhere; text that is not in the NFC form; an
org_id that looks like an email address or mixes alphabets in one word; an app id with letters
that only look like ASCII; a key or table written twice; two policies of one kind; an app that is
both allowed and blocked (when both policies are enforced; if one is advice only it is a warning).

merge(base, override): "the stricter wins". For each kind present in both files only the policies
with enforce = true count (when none is enforced, both count as advice); the value is the stricter
of them (see KIND_HELP); enforce is true when either is. A kind present in one file is copied. The
result is checked again, so a merge can never produce a file the validator would refuse.

Public API (this is what D177 uses):

    parse_policy(data, where="policy.toml") -> Result   # bytes or str, nothing is raised
    load_policy(path) -> Result                          # reads a file safely; InputError if not
    validate_policy(policy) -> list[Problem]
    merge(base, override) -> MergeResult                 # may raise MergeError
    merge_all(policies) -> MergeResult
    dump_policy(policy) -> str                           # canonical TOML, reads back the same
    outside_allowed_roots(text) -> str | None            # the path rule, on its own

All text taken from a file is untrusted: it is never executed, and everything printed from it goes
through clean().

Run: python3 tools/vilna_policy.py check FILE [--json] [--strict]
     python3 tools/vilna_policy.py merge BASE OVERRIDE [MORE...]     (prints the merged file)
Exit code: 0 the file is fine (warnings allowed, unless --strict), 1 problems found in the content
(or a merge that cannot be done), 2 wrong call or a file that cannot be read (missing, not a regular
file, a symbolic link, over 256 KiB).
"""

from __future__ import annotations

import argparse
import gettext
import json
import os
import re
import stat
import sys
import tomllib
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

__all__ = [
    "FORMAT_VERSION",
    "KINDS",
    "KIND_HELP",
    "InputError",
    "Item",
    "MergeError",
    "MergeResult",
    "Policy",
    "Problem",
    "Result",
    "Window",
    "clean",
    "dump_policy",
    "load_policy",
    "main",
    "merge",
    "merge_all",
    "outside_allowed_roots",
    "parse_policy",
    "policy_to_dict",
    "validate_policy",
]

FORMAT_VERSION = 1
MAX_BYTES = 256 * 1024
MAX_LINE = 16 * 1024
MAX_NESTING = 4  # of brackets inside a value
MAX_KEY_PARTS = 8  # of a dotted key or a table header
MAX_POLICIES = 64
MAX_LIST = 200
MAX_ID = 48
MAX_ORG_ID = 64
MAX_REASON = 500
MAX_APP_ID = 255
MIN_WINDOW = 15  # minutes
MAX_PROBLEMS = 100  # more are counted, not listed
PATH_ROOTS = ("/etc", "/var", "/usr/share")

KINDS = (
    "removable_media",
    "screen_lock",
    "disk_encryption",
    "allowed_flatpaks",
    "blocked_flatpaks",
    "vpn_required",
    "browser_policy",
    "update_window",
)
ITEM_KEYS = ("kind", "value", "enforce", "reason")
TOP_KEYS = ("version", "org_id", "policy")

# The order of the words of an enumeration is its strictness: the last is the strictest.
REMOVABLE = ("allow", "read_only", "block")
ENCRYPTION = ("optional", "required")
BROWSER = ("default", "managed_extensions", "no_extensions")
SCREEN_LOCK_RANGE = (1, 120)

KIND_HELP = {
    "removable_media": "one of allow, read_only, block; the stricter is the later word",
    "screen_lock": "minutes of idle time before the lock, 1 to 120; the smaller is stricter",
    "disk_encryption": "one of optional, required; required is stricter",
    "allowed_flatpaks": "a list of app ids that may be installed; the shorter list is stricter",
    "blocked_flatpaks": "a list of app ids that may not be installed; the longer list is stricter",
    "vpn_required": "true or false; true is stricter",
    "browser_policy": "one of default, managed_extensions, no_extensions; the later is stricter",
    "update_window": "{ start = HH:MM, end = HH:MM }; the narrower window is stricter",
}

_ID = re.compile(r"[a-z][a-z0-9_-]{0,47}")
_APP_ID = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*(?:\.[A-Za-z_][A-Za-z0-9_-]*){2,}", re.ASCII)
_TIME = re.compile(r"([01][0-9]|2[0-3]):([0-5][0-9])", re.ASCII)
_BARE = re.compile(r"[A-Za-z0-9_-]+")
_TOML_LINE = re.compile(r"\(at line (\d+), column \d+\)")
_PERCENT = re.compile(r"%([0-9A-Fa-f]{2})")
_BAD_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"})
# Slashes that are not "/" or "\" but are drawn like them.
_SLASHES = str.maketrans(
    {
        "\u2044": "/", "\u2215": "/", "\u29f8": "/", "\uff0f": "/", "\u2571": "/",
        "\u2216": "\\", "\uff3c": "\\", "\u29f5": "\\", "\u29f9": "\\", "\u2572": "\\",
    }
)  # fmt: skip


def _(text: str) -> str:
    return gettext.dgettext("vilna-policy-tools", text)


class InputError(Exception):
    """A file that cannot be read at all (exit code 2)."""


class MergeError(Exception):
    """Two policy files that cannot be merged (exit code 1)."""


def clean(value: object, limit: int = 120) -> str:
    """Untrusted text made safe for a terminal and a log: nothing invisible, nothing long."""
    out = []
    for ch in str(value)[: limit * 2]:
        cat = unicodedata.category(ch)
        if cat in _BAD_CATEGORIES or (cat == "Zs" and ch != " "):
            out.append(f"\\u{ord(ch):04x}" if ord(ch) <= 0xFFFF else f"\\U{ord(ch):08x}")
        elif ch == "\\":
            out.append("\\\\")
        else:
            out.append(ch)
    text = "".join(out)
    return text if len(text) <= limit else text[: limit - 1] + "\u2026"


# --- the data ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Window:
    """An update window in minutes since midnight, local time: start < end."""

    start: int
    end: int

    def render(self) -> dict[str, str]:
        return {"start": _hhmm(self.start), "end": _hhmm(self.end)}


Value = bool | int | str | tuple[str, ...] | Window


@dataclass(frozen=True)
class Item:
    id: str
    kind: str
    value: Value
    enforce: bool
    reason: str = ""
    line: int = field(default=0, compare=False)  # where it was written; 0 when it was built


@dataclass(frozen=True)
class Policy:
    org_id: str
    items: tuple[Item, ...]  # sorted by id, one item of each kind at most
    version: int = FORMAT_VERSION

    def get(self, kind: str) -> Item | None:
        return next((i for i in self.items if i.kind == kind), None)


@dataclass(frozen=True)
class Problem:
    severity: str  # "error" or "warning"
    message: str
    line: int | None = None
    where: str = "policy.toml"

    @property
    def is_error(self) -> bool:
        return self.severity == "error"

    def __str__(self) -> str:
        place = f"{self.where}:{self.line}" if self.line else self.where
        return f"{place}: {self.severity}: {self.message}"


@dataclass(frozen=True)
class Result:
    policy: Policy | None  # None when there is an error
    problems: tuple[Problem, ...]

    @property
    def errors(self) -> tuple[Problem, ...]:
        return tuple(p for p in self.problems if p.is_error)

    @property
    def warnings(self) -> tuple[Problem, ...]:
        return tuple(p for p in self.problems if not p.is_error)

    @property
    def ok(self) -> bool:
        return self.policy is not None and not self.errors


@dataclass(frozen=True)
class MergeResult:
    policy: Policy
    notes: tuple[str, ...]


def _hhmm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


# --- where things are written (tomllib does not say) ---------------------------------------------


@dataclass
class _Places:
    lines: dict[tuple[str, ...], int] = field(default_factory=dict)
    max_depth: int = 0
    max_key_parts: int = 0

    def line_of(self, path: tuple[str, ...]) -> int | None:
        for size in range(len(path), 0, -1):
            line = self.lines.get(path[:size])
            if line:
                return line
        return None


def _read_key(text: str, pos: int, n: int) -> tuple[list[str], int, bool]:
    keys: list[str] = []
    while True:
        while pos < n and text[pos] in " \t":
            pos += 1
        if pos >= n:
            return keys, pos, False
        quote = text[pos]
        if quote in "\"'":
            end = pos + 1
            while end < n and text[end] != quote and text[end] != "\n":
                end += 2 if quote == '"' and text[end] == "\\" and end + 1 < n else 1
            if end >= n or text[end] != quote:
                return keys, pos, False
            keys.append(text[pos + 1 : end])
            pos = end + 1
        else:
            found = _BARE.match(text, pos)
            if not found:
                return keys, pos, False
            keys.append(found.group())
            pos = found.end()
        while pos < n and text[pos] in " \t":
            pos += 1
        if pos < n and text[pos] == ".":
            pos += 1
            continue
        return keys, pos, True


def _skip_value(text: str, pos: int, n: int, line: int) -> tuple[int, int, int]:
    """Skip one value, over lines when it is an array, a table or a long string."""
    depth = 0
    deepest = 0
    while pos < n:
        ch = text[pos]
        if ch == "\n":
            line += 1
            pos += 1
            if depth == 0:
                break
            continue
        if ch == "#":
            while pos < n and text[pos] != "\n":
                pos += 1
            continue
        if ch in "[{":
            depth += 1
            deepest = max(deepest, depth)
        elif ch in "]}":
            depth = max(0, depth - 1)
        elif ch in "\"'":
            if text.startswith(ch * 3, pos):
                pos += 3
                while pos < n and not text.startswith(ch * 3, pos):
                    if ch == '"' and text[pos] == "\\" and pos + 1 < n:
                        line += text[pos + 1] == "\n"
                        pos += 2
                        continue
                    line += text[pos] == "\n"
                    pos += 1
                pos += 3
                extra = 0
                while pos < n and text[pos] == ch and extra < 2:
                    pos += 1
                    extra += 1
            else:
                pos += 1
                while pos < n and text[pos] != ch and text[pos] != "\n":
                    skip = ch == '"' and text[pos] == "\\" and pos + 1 < n and text[pos + 1] != "\n"
                    pos += 2 if skip else 1
                pos += 1
            continue
        pos += 1
    return pos, line, deepest


def _locate(text: str) -> _Places:
    """The first line of every key and table, and how deep the brackets go. Linear, best effort."""
    places = _Places()
    n = len(text)
    pos = 0
    line = 1
    table: tuple[str, ...] = ()
    while pos < n:
        ch = text[pos]
        if ch == "\n":
            line += 1
            pos += 1
        elif ch in " \t\r":
            pos += 1
        elif ch == "#":
            while pos < n and text[pos] != "\n":
                pos += 1
        elif ch == "[":
            start = line
            pos += 2 if text.startswith("[[", pos) else 1
            keys, pos, _ok = _read_key(text, pos, n)
            places.max_key_parts = max(places.max_key_parts, len(keys))
            table = tuple(keys)
            places.lines.setdefault(table, start)
            while pos < n and text[pos] != "\n":
                pos += 1
        else:
            start = line
            keys, pos, found = _read_key(text, pos, n)
            places.max_key_parts = max(places.max_key_parts, len(keys))
            if found and pos < n and text[pos] == "=":
                places.lines.setdefault(table + tuple(keys), start)
                pos, line, deepest = _skip_value(text, pos + 1, n, line)
                places.max_depth = max(places.max_depth, deepest)
            else:
                while pos < n and text[pos] != "\n":
                    pos += 1
    return places


# --- collecting problems -------------------------------------------------------------------------


class _Out:
    def __init__(self, where: str, places: _Places | None = None) -> None:
        self.where = where
        self.places = places
        self.problems: list[Problem] = []
        self.dropped = 0

    def add(self, severity: str, message: str, line: int | None = None) -> None:
        if len(self.problems) >= MAX_PROBLEMS:
            self.dropped += 1
        else:
            self.problems.append(Problem(severity, message, line, self.where))

    def error(self, message: str, line: int | None = None) -> None:
        self.add("error", message, line)

    def warning(self, message: str, line: int | None = None) -> None:
        self.add("warning", message, line)

    def at(self, path: tuple[str, ...]) -> int | None:
        return self.places.line_of(path) if self.places else None

    def finish(self) -> tuple[Problem, ...]:
        self.problems.sort(key=lambda p: p.line or 0)  # stable: the whole-file ones come first
        if self.dropped:
            text = _("{count} more problems are not listed").format(count=self.dropped)
            self.problems.append(Problem("error", text, None, self.where))
        return tuple(self.problems)


# --- text rules ----------------------------------------------------------------------------------


def _bad_character(text: str) -> str | None:
    """The first character that must not be in a text: control, format, unassigned, line breaks."""
    for ch in text:
        if unicodedata.category(ch) in _BAD_CATEGORIES:
            return f"U+{ord(ch):04X}"
    return None


def _text_problem(text: str, limit: int) -> str | None:
    if len(text) > limit:
        return _("longer than {limit} characters").format(limit=limit)
    bad = _bad_character(text)
    if bad:
        return _("has a control, invisible or unassigned character ({code})").format(code=bad)
    if unicodedata.normalize("NFC", text) != text:
        return _("is not in the normalised (NFC) form")
    return None


def _org_id_problem(text: str) -> str | None:
    if not text:
        return _("must not be empty")
    problem = _text_problem(text, MAX_ORG_ID)
    if problem:
        return problem
    if unicodedata.normalize("NFKC", text) != text:
        return _("has compatibility characters (full-width letters, ligatures and the like)")
    if "@" in text:
        return _("looks like an email address; use a short name")
    if text != text.strip() or "  " in text:
        return _("has spaces at the ends or two spaces in a row")
    for ch in text:
        cat = unicodedata.category(ch)
        if cat != "Nd" and cat[0] != "L" and ch not in " ._-":
            return _("has the character {char}, which is not allowed").format(char=clean(ch))
    for word in re.split(r"[ ._\-0-9]+", text):
        scripts = {unicodedata.name(ch, "?").split(" ")[0] for ch in word}
        if len(scripts) > 1:
            return _("mixes alphabets in the word {word}").format(word=clean(word))
    if not any(ch.isalnum() for ch in text):
        return _("must have a letter or a digit")
    return None


def _scan_text(text: str, out: _Out) -> None:
    if text.startswith("\ufeff"):
        out.error(_("the file starts with a byte order mark"), 1)
    for number, raw in enumerate(text.split("\n"), 1):
        line = raw[:-1] if raw.endswith("\r") else raw
        if len(line) > MAX_LINE:
            out.error(
                _("the line is longer than {limit} characters").format(limit=MAX_LINE), number
            )
            continue
        if line.replace("\t", " ").isprintable():
            continue
        bad = _bad_character(line.replace("\t", ""))
        if bad:
            out.error(
                _("the line has a control, invisible or unassigned character ({code})").format(
                    code=bad
                ),
                number,
            )


# --- paths ---------------------------------------------------------------------------------------


def _folded(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).translate(_SLASHES)
    return _PERCENT.sub(lambda m: chr(int(m.group(1), 16)), text)


def _looks_like_path(text: str) -> bool:
    for form in (text, _folded(text)):
        if form.startswith(("/", "~", "\\", "$", "./", "../")) or form in (".", ".."):
            return True
        if "/" in form or "\\" in form or "\x00" in form:
            return True
        if re.match(r"[A-Za-z]:", form) or form.lower().startswith("file:"):
            return True
    return False


def outside_allowed_roots(text: str) -> str | None:
    """None when text is not a path or is a clean path inside /etc, /var or /usr/share.

    A path is clean when it is absolute, has no ".", ".." or empty parts, no control characters, no
    percent-encoded or look-alike slashes and no variable. Only the text is looked at: nothing is
    resolved on the disk, so a link on the machine cannot change the answer.
    """
    if not _looks_like_path(text):
        return None
    if _bad_character(text):
        return _("is a path with control characters")
    if _folded(text) != text:
        return _("is a path written in a disguised form")
    if "$" in text or text.startswith("~"):
        return _("is a path that the shell would change")
    if not text.startswith("/") or "\\" in text:
        return _("is a relative or foreign path")
    parts = (text[:-1] if len(text) > 1 and text.endswith("/") else text)[1:].split("/")
    if any(part in ("", ".", "..") for part in parts):
        return _("is a path with empty, . or .. parts")
    if any(text == root or text.startswith(root + "/") for root in PATH_ROOTS):
        return None
    return _("is a path outside /etc, /var and /usr/share")


def _paths_in(value: Any, depth: int = 0) -> Iterable[str]:
    if depth > MAX_NESTING:
        return
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for item in value[: MAX_LIST + 1]:
            yield from _paths_in(item, depth + 1)
    elif isinstance(value, dict):
        for item in list(value.values())[:MAX_LIST]:
            yield from _paths_in(item, depth + 1)


# --- the value of each kind ----------------------------------------------------------------------


class _Bad(Exception):
    pass


Warn = Callable[[str], None]


def _type_name(value: object) -> str:
    if isinstance(value, bool):
        return _("a boolean")
    if isinstance(value, int):
        return _("an integer")
    if isinstance(value, float):
        return _("a float")
    if isinstance(value, str):
        return _("a string")
    if isinstance(value, list):
        return _("an array")
    if isinstance(value, dict):
        return _("a table")
    return _("a date or time")


def _enum(options: tuple[str, ...]) -> Callable[[Any, Warn], str]:
    def parse(raw: Any, warn: Warn) -> str:
        if type(raw) is not str or raw not in options:
            raise _Bad(_("the value must be one of: {options}").format(options=", ".join(options)))
        return raw

    return parse


def _parse_minutes(raw: Any, warn: Warn) -> int:
    low, high = SCREEN_LOCK_RANGE
    if type(raw) is not int:
        raise _Bad(
            _("the value must be a whole number of minutes, not {type}").format(
                type=_type_name(raw)
            )
        )
    if not low <= raw <= high:
        raise _Bad(_("the value must be from {low} to {high} minutes").format(low=low, high=high))
    return raw


def _parse_bool(raw: Any, warn: Warn) -> bool:
    if type(raw) is not bool:
        raise _Bad(_("the value must be true or false, not {type}").format(type=_type_name(raw)))
    return raw


def _parse_apps(raw: Any, warn: Warn) -> tuple[str, ...]:
    if type(raw) is not list:
        raise _Bad(
            _("the value must be an array of app ids, not {type}").format(type=_type_name(raw))
        )
    if len(raw) > MAX_LIST:
        raise _Bad(_("the list has more than {limit} entries").format(limit=MAX_LIST))
    seen: set[str] = set()
    for entry in raw:
        if type(entry) is not str:
            raise _Bad(_("an entry is not a string but {type}").format(type=_type_name(entry)))
        if not entry.isascii():
            raise _Bad(
                _("the app id {id} has characters that are not ASCII").format(id=clean(entry))
            )
        if len(entry) > MAX_APP_ID or not _APP_ID.fullmatch(entry):
            raise _Bad(
                _("{id} is not a Flatpak app id such as org.example.App").format(id=clean(entry))
            )
        if entry in seen:
            warn(_("the app id {id} is listed twice").format(id=clean(entry)))
        seen.add(entry)
    return tuple(sorted(seen))


def _parse_window(raw: Any, warn: Warn) -> Window:
    if type(raw) is not dict:
        raise _Bad(
            _("the value must be a table with start and end, not {type}").format(
                type=_type_name(raw)
            )
        )
    extra = sorted(set(raw) - {"start", "end"})
    if extra:
        raise _Bad(
            _("unknown keys in the window: {keys}").format(keys=clean(", ".join(map(str, extra))))
        )
    parts = []
    for key in ("start", "end"):
        text = raw.get(key)
        found = _TIME.fullmatch(text) if type(text) is str else None
        if not found:
            raise _Bad(_("{key} must be a time like 02:00").format(key=key))
        parts.append(int(found.group(1)) * 60 + int(found.group(2)))
    start, end = parts
    if end - start < MIN_WINDOW:
        raise _Bad(
            _(
                "the window must end at least {minutes} minutes after it starts (not over midnight)"
            ).format(minutes=MIN_WINDOW)
        )
    return Window(start, end)


_PARSERS: dict[str, Callable[[Any, Warn], Value]] = {
    "removable_media": _enum(REMOVABLE),
    "screen_lock": _parse_minutes,
    "disk_encryption": _enum(ENCRYPTION),
    "allowed_flatpaks": _parse_apps,
    "blocked_flatpaks": _parse_apps,
    "vpn_required": _parse_bool,
    "browser_policy": _enum(BROWSER),
    "update_window": _parse_window,
}


def _to_raw(value: Value) -> Any:
    if isinstance(value, Window):
        return value.render()
    if isinstance(value, tuple):
        return list(value)
    return value


def _parse_value(kind: str, raw: Any, warn: Warn) -> Value:
    for text in _paths_in(raw):
        problem = outside_allowed_roots(text)
        if problem:
            raise _Bad(_("the value {text} {problem}").format(text=clean(text), problem=problem))
    return _PARSERS[kind](raw, warn)


# --- the document --------------------------------------------------------------------------------


def parse_policy(data: bytes | str, where: str = "policy.toml") -> Result:
    """Read policy text. Never raises: every fault is a Problem, and the policy is None on error."""
    where = clean(where)
    out = _Out(where)
    if isinstance(data, bytes):
        if len(data) > MAX_BYTES:
            out.error(_("the file is larger than 256 KiB"))
            return Result(None, out.finish())
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as err:
            out.error(_("the file is not UTF-8 (byte {pos})").format(pos=err.start))
            return Result(None, out.finish())
    else:
        text = data
        if len(text.encode("utf-8", "surrogatepass")) > MAX_BYTES:
            out.error(_("the file is larger than 256 KiB"))
            return Result(None, out.finish())
    places = _locate(text)
    out.places = places
    _scan_text(text, out)
    if places.max_depth > MAX_NESTING:
        out.error(_("brackets are nested deeper than {limit}").format(limit=MAX_NESTING))
    if places.max_key_parts > MAX_KEY_PARTS:
        out.error(
            _("a key or a table name has more than {limit} parts").format(limit=MAX_KEY_PARTS)
        )
    if any(p.is_error for p in out.problems):
        return Result(None, out.finish())
    try:
        doc = tomllib.loads(text)
    except tomllib.TOMLDecodeError as err:
        message = str(err)
        found = _TOML_LINE.search(message)
        line = int(found.group(1)) if found else None
        if found is None and "end of document" in message:
            line = len(text.rstrip("\n").split("\n"))
        if any(word in message for word in ("Cannot overwrite", "Cannot declare", "Duplicate")):
            out.error(_("a key or a table is written twice"), line)
        else:
            detail = _TOML_LINE.sub("", message).strip()
            out.error(_("not valid TOML: {detail}").format(detail=clean(detail)), line)
        return Result(None, out.finish())
    except (RecursionError, ValueError, OverflowError, MemoryError):
        out.error(_("the file cannot be read as TOML (too deep or too large a number)"))
        return Result(None, out.finish())
    policy = _check_document(doc, out)
    problems = out.finish()
    if any(p.is_error for p in problems):
        policy = None
    return Result(policy, problems)


def _check_document(doc: dict[str, Any], out: _Out) -> Policy | None:
    for key in doc:
        if key not in TOP_KEYS:
            out.error(_("unknown key {key}").format(key=clean(key)), out.at((str(key),)))
    version = doc.get("version")
    if "version" not in doc:
        out.error(_("version is missing"), 1)
    elif type(version) is not int:
        out.error(
            _("version must be an integer, not {type}").format(type=_type_name(version)),
            out.at(("version",)),
        )
    elif version != FORMAT_VERSION:
        out.error(
            _("version {version} is not supported; this tool reads version {supported}").format(
                version=version, supported=FORMAT_VERSION
            ),
            out.at(("version",)),
        )
    org_id = doc.get("org_id")
    if "org_id" not in doc:
        out.error(_("org_id is missing"), 1)
    elif type(org_id) is not str:
        out.error(
            _("org_id must be a string, not {type}").format(type=_type_name(org_id)),
            out.at(("org_id",)),
        )
    else:
        problem = _org_id_problem(org_id)
        if problem:
            out.error(f"org_id {problem}", out.at(("org_id",)))
    table = doc.get("policy", {})
    items: list[Item] = []
    if "policy" in doc and type(table) is not dict:
        out.error(_("policy must be a table of [policy.<id>]"), out.at(("policy",)))
    elif type(table) is dict:
        if len(table) > MAX_POLICIES:
            out.error(
                _("more than {limit} policies").format(limit=MAX_POLICIES), out.at(("policy",))
            )
        for pid, raw in list(table.items())[:MAX_POLICIES]:
            item = _check_item(str(pid), raw, out)
            if item is not None:
                items.append(item)
    if any(p.is_error for p in out.problems):
        return None
    items.sort(key=lambda i: i.id)
    policy = Policy(str(org_id), tuple(items), FORMAT_VERSION)
    for problem_ in validate_policy(policy):
        out.add(problem_.severity, problem_.message, problem_.line)
    return policy


def _check_item(pid: str, raw: Any, out: _Out) -> Item | None:
    here = ("policy", pid)
    line = out.at(here)
    if not _ID.fullmatch(pid):
        out.error(
            _("the policy id {id} must be a-z, 0-9, _ or -, up to {limit} characters").format(
                id=clean(pid), limit=MAX_ID
            ),
            line,
        )
        return None
    if type(raw) is not dict:
        out.error(_("policy {id} must be a table").format(id=pid), line)
        return None
    bad = False
    for key in raw:
        if key not in ITEM_KEYS:
            out.error(
                _("unknown key {key} in policy {id}").format(key=clean(key), id=pid),
                out.at(here + (str(key),)),
            )
            bad = True
    for key in ("kind", "value", "enforce"):
        if key not in raw:
            out.error(_("policy {id} has no {key}").format(id=pid, key=key), line)
            bad = True
    kind = raw.get("kind")
    if "kind" in raw and (type(kind) is not str or kind not in KINDS):
        shown = clean(kind) if type(kind) is str else _type_name(kind)
        out.error(
            _("unknown kind {kind}; the kinds are: {kinds}").format(
                kind=shown, kinds=", ".join(KINDS)
            ),
            out.at(here + ("kind",)),
        )
        bad = True
    enforce = raw.get("enforce")
    if "enforce" in raw and type(enforce) is not bool:
        out.error(
            _("enforce must be true or false, not {type}").format(type=_type_name(enforce)),
            out.at(here + ("enforce",)),
        )
        bad = True
    reason = raw.get("reason", "")
    if "reason" in raw:
        if type(reason) is not str:
            out.error(
                _("reason must be a string, not {type}").format(type=_type_name(reason)),
                out.at(here + ("reason",)),
            )
            bad = True
        else:
            problem = _text_problem(reason, MAX_REASON)
            if problem:
                out.error(f"reason {problem}", out.at(here + ("reason",)))
                bad = True
    value: Value = False
    if type(kind) is str and kind in KINDS and "value" in raw:
        vline = out.at(here + ("value",))
        try:
            value = _parse_value(kind, raw["value"], lambda m: out.warning(m, vline))
        except _Bad as err:
            out.error(f"{kind}: {err}", vline)
            bad = True
    if bad:
        return None
    return Item(pid, kind, value, enforce, reason, line or 0)


# --- cross checks, also used on a merged policy --------------------------------------------------


def validate_policy(policy: Policy) -> list[Problem]:
    """Check a Policy that was built in code, as parse_policy checks one it has read."""
    out = _Out("policy")
    if policy.version != FORMAT_VERSION:
        out.error(
            _("version {version} is not supported; this tool reads version {supported}").format(
                version=policy.version, supported=FORMAT_VERSION
            )
        )
    problem = _org_id_problem(policy.org_id)
    if problem:
        out.error(f"org_id {problem}")
    if len(policy.items) > MAX_POLICIES:
        out.error(_("more than {limit} policies").format(limit=MAX_POLICIES))
    if not policy.items:
        out.warning(_("the file has no policies"))
    seen_ids: dict[str, Item] = {}
    seen_kinds: dict[str, Item] = {}
    for item in policy.items:
        line = item.line or None
        if item.id in seen_ids:
            out.error(_("the policy id {id} is used twice").format(id=item.id), line)
        seen_ids[item.id] = item
        if not _ID.fullmatch(item.id):
            out.error(
                _("the policy id {id} must be a-z, 0-9, _ or -, up to {limit} characters").format(
                    id=clean(item.id), limit=MAX_ID
                ),
                line,
            )
        if item.kind not in KINDS:
            out.error(
                _("unknown kind {kind}; the kinds are: {kinds}").format(
                    kind=clean(item.kind), kinds=", ".join(KINDS)
                ),
                line,
            )
            continue
        if item.kind in seen_kinds:
            first = seen_kinds[item.kind]
            where = f" (line {first.line})" if first.line else ""
            out.error(
                _("policy {id} has the same kind {kind} as policy {other}{where}").format(
                    id=item.id, kind=item.kind, other=first.id, where=where
                ),
                line,
            )
        seen_kinds.setdefault(item.kind, item)
        if type(item.enforce) is not bool:
            out.error(
                _("enforce must be true or false, not {type}").format(
                    type=_type_name(item.enforce)
                ),
                line,
            )
        problem = (
            _text_problem(item.reason, MAX_REASON)
            if type(item.reason) is str
            else _("is not a string")
        )
        if problem:
            out.error(f"reason {problem}", line)
        try:
            again = _parse_value(
                item.kind, _to_raw(item.value), lambda m, ln=line: out.warning(m, ln)
            )
            if again != item.value:
                out.error(
                    _("the value of {id} is not in its canonical form").format(id=item.id), line
                )
        except _Bad as err:
            out.error(f"{item.kind}: {err}", line)
    _cross_checks(seen_kinds, out)
    return list(out.finish())


def _cross_checks(kinds: dict[str, Item], out: _Out) -> None:
    allowed = kinds.get("allowed_flatpaks")
    blocked = kinds.get("blocked_flatpaks")
    if (
        allowed
        and blocked
        and isinstance(allowed.value, tuple)
        and isinstance(blocked.value, tuple)
    ):
        folded = {a.casefold() for a in allowed.value}
        both = sorted(b for b in blocked.value if b.casefold() in folded)
        if both:
            shown = ", ".join(clean(b) for b in both[:5]) + (" ..." if len(both) > 5 else "")
            text = _("allowed_flatpaks and blocked_flatpaks both list: {apps}").format(apps=shown)
            if allowed.enforce and blocked.enforce:
                out.error(text, blocked.line or None)
            else:
                out.warning(
                    text + " (" + _("one of them is advice only") + ")", blocked.line or None
                )
    if allowed and allowed.enforce and allowed.value == ():
        out.warning(
            _("an enforced empty allowed_flatpaks blocks every Flatpak app"), allowed.line or None
        )
    if blocked and blocked.value == ():
        out.warning(_("an empty blocked_flatpaks does nothing"), blocked.line or None)
    if kinds and not any(i.enforce for i in kinds.values()):
        out.warning(_("no policy is enforced; every one is advice only"))


# --- reading a file ------------------------------------------------------------------------------


def load_policy(path: str | os.PathLike[str]) -> Result:
    """Read a policy file without following links and check it. Raises InputError if unreadable."""
    return parse_policy(_read_file(Path(path)), str(path))


def _read_file(path: Path) -> bytes:
    shown = clean(path)
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except OSError as err:
        raise InputError(f"{shown}: {clean(err.strerror or err)}") from err
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise InputError(f"{shown}: " + _("not a regular file"))
        if info.st_size > MAX_BYTES:
            raise InputError(f"{shown}: " + _("larger than 256 KiB"))
        data = b""
        while len(data) <= MAX_BYTES:
            chunk = os.read(fd, MAX_BYTES + 1 - len(data))
            if not chunk:
                break
            data += chunk
    except OSError as err:
        raise InputError(f"{shown}: {clean(err.strerror or err)}") from err
    finally:
        os.close(fd)
    if len(data) > MAX_BYTES:
        raise InputError(f"{shown}: " + _("larger than 256 KiB"))
    return data


# --- merge: the stricter wins --------------------------------------------------------------------

_RANKS = {"removable_media": REMOVABLE, "disk_encryption": ENCRYPTION, "browser_policy": BROWSER}


def _stricter(kind: str, a: Value, b: Value) -> Value:
    if kind in _RANKS:
        ranks = _RANKS[kind]
        return max(a, b, key=lambda word: ranks.index(word))  # type: ignore[arg-type]
    if kind == "screen_lock":
        return min(a, b)  # type: ignore[type-var]
    if kind == "vpn_required":
        return bool(a) or bool(b)
    if kind == "allowed_flatpaks":
        return tuple(sorted(set(a) & set(b)))  # type: ignore[arg-type]
    if kind == "blocked_flatpaks":
        return tuple(sorted(set(a) | set(b)))  # type: ignore[arg-type]
    start = max(a.start, b.start)  # type: ignore[union-attr]
    end = min(a.end, b.end)  # type: ignore[union-attr]
    if end - start < MIN_WINDOW:
        raise MergeError(
            _("the update windows do not overlap by at least {minutes} minutes").format(
                minutes=MIN_WINDOW
            )
        )
    return Window(start, end)


def _merge_item(kind: str, a: Item, b: Item) -> Item:
    enforce = a.enforce or b.enforce
    binding = [i for i in (a, b) if i.enforce] or [a, b]
    value = binding[0].value
    for other in binding[1:]:
        value = _stricter(kind, value, other.value)
    same = [i for i in binding if i.value == value]
    if len(same) == 1:
        reason = same[0].reason
    else:
        reason = " / ".join(sorted({i.reason for i in binding if i.reason}))[:MAX_REASON]
    return Item(a.id, kind, value, enforce, reason)


def merge(base: Policy, override: Policy) -> MergeResult:
    """Merge two policies, the stricter wins; see the module text. Raises MergeError."""
    for side in (base, override):
        errors = [p for p in validate_policy(side) if p.is_error]
        if errors:
            raise MergeError(
                _("a policy to merge is not valid: {problem}").format(problem=errors[0].message)
            )
    if base.org_id != override.org_id:
        raise MergeError(_("the policies are for different organisations"))
    notes: list[str] = []
    merged: dict[str, Item] = {}
    for kind in KINDS:
        a, b = base.get(kind), override.get(kind)
        if a and b:
            merged[kind] = _merge_item(kind, a, b)
        elif a or b:
            merged[kind] = a or b  # type: ignore[assignment]
    allowed, blocked = merged.get("allowed_flatpaks"), merged.get("blocked_flatpaks")
    if allowed and blocked and allowed.enforce and blocked.enforce:
        gone = {b.casefold() for b in blocked.value}  # type: ignore[union-attr]
        kept = tuple(x for x in allowed.value if x.casefold() not in gone)  # type: ignore[union-attr]
        if kept != allowed.value:
            notes.append(_("apps that are blocked were taken out of allowed_flatpaks"))
            merged["allowed_flatpaks"] = Item(
                allowed.id, allowed.kind, kept, allowed.enforce, allowed.reason
            )
    used: dict[str, str] = {}
    items: list[Item] = []
    for kind in KINDS:
        item = merged.get(kind)
        if item is None:
            continue
        pid = item.id
        if pid in used:
            pid = kind.replace("_", "-")
            notes.append(
                _("the policy id {id} was used for two kinds; {kind} is now {new}").format(
                    id=item.id, kind=kind, new=pid
                )
            )
        if pid in used:
            raise MergeError(_("the policy ids of the two files clash: {id}").format(id=pid))
        used[pid] = kind
        items.append(Item(pid, item.kind, item.value, item.enforce, item.reason))
    items.sort(key=lambda i: i.id)
    result = Policy(base.org_id, tuple(items), FORMAT_VERSION)
    errors = [p for p in validate_policy(result) if p.is_error]
    if errors:
        raise MergeError(
            _("the merged policy is not valid: {problem}").format(problem=errors[0].message)
        )
    return MergeResult(result, tuple(notes))


def merge_all(policies: Sequence[Policy]) -> MergeResult:
    """Merge from left to right: later files are stricter overrides of the earlier ones."""
    if not policies:
        raise MergeError(_("there is nothing to merge"))
    current = policies[0]
    notes: list[str] = []
    for nxt in policies[1:]:
        step = merge(current, nxt)
        current = step.policy
        notes.extend(step.notes)
    if len(policies) == 1:
        errors = [p for p in validate_policy(current) if p.is_error]
        if errors:
            raise MergeError(
                _("a policy to merge is not valid: {problem}").format(problem=errors[0].message)
            )
    return MergeResult(current, tuple(notes))


# --- writing a canonical file (to a string; this module never writes a file) ---------------------


def _toml_string(text: str) -> str:
    return json.dumps(text, ensure_ascii=False)


def _toml_value(value: Value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return _toml_string(value)
    if isinstance(value, Window):
        shown = value.render()
        return f'{{ start = "{shown["start"]}", end = "{shown["end"]}" }}'
    if not value:
        return "[]"
    return "[\n" + "".join(f"  {_toml_string(v)},\n" for v in value) + "]"


def dump_policy(policy: Policy) -> str:
    """The canonical text of a policy: sorted, one way to write it. parse_policy reads it back."""
    parts = [f"version = {policy.version}\norg_id = {_toml_string(policy.org_id)}\n"]
    for item in sorted(policy.items, key=lambda i: i.id):
        lines = [
            f"[policy.{item.id}]",
            f"kind = {_toml_string(item.kind)}",
            f"value = {_toml_value(item.value)}",
            f"enforce = {_toml_value(item.enforce)}",
        ]
        if item.reason:
            lines.append(f"reason = {_toml_string(item.reason)}")
        parts.append("\n".join(lines) + "\n")
    return "\n".join(parts)


def policy_to_dict(policy: Policy) -> dict[str, Any]:
    """The policy as plain data (for JSON)."""
    return {
        "version": policy.version,
        "org_id": policy.org_id,
        "policy": {
            i.id: {
                "kind": i.kind,
                "value": _to_raw(i.value),
                "enforce": i.enforce,
                "reason": i.reason,
            }
            for i in policy.items
        },
    }


# --- the command line ----------------------------------------------------------------------------


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # exit code 2 without a traceback, as argparse does
        self.print_usage(sys.stderr)
        print(f"{self.prog}: {clean(message, 300)}", file=sys.stderr)
        raise SystemExit(2)


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = _Parser(
        prog="vilna_policy.py", description=_("Check and merge Vilna organisation policy files")
    )
    sub = parser.add_subparsers(dest="command", required=True, parser_class=_Parser)
    check = sub.add_parser("check", help=_("check a policy file"))
    check.add_argument("file")
    check.add_argument("--json", action="store_true", help=_("print the result as JSON"))
    check.add_argument("--strict", action="store_true", help=_("a warning fails the check too"))
    merge_cmd = sub.add_parser("merge", help=_("merge policy files, the stricter wins"))
    merge_cmd.add_argument("files", nargs="+", help=_("the base file first, then the overrides"))
    return parser.parse_args(list(argv))


def _summary(where: str, problems: Sequence[Problem], count: int) -> str:
    errors = sum(1 for p in problems if p.is_error)
    warnings = len(problems) - errors
    if errors:
        return _("{where}: {errors} errors, {warnings} warnings").format(
            where=where, errors=errors, warnings=warnings
        )
    return _("{where}: ok, {count} policies, {warnings} warnings").format(
        where=where, count=count, warnings=warnings
    )


def _run_check(args: argparse.Namespace) -> int:
    try:
        result = load_policy(args.file)
    except InputError as err:
        print(err, file=sys.stderr)
        return 2
    where = clean(args.file)
    failed = bool(result.errors) or (args.strict and bool(result.warnings))
    if args.json:
        data = {
            "format": 1,
            "file": where,
            "ok": not failed,
            "errors": len(result.errors),
            "warnings": len(result.warnings),
            "problems": [
                {"severity": p.severity, "line": p.line, "message": p.message}
                for p in result.problems
            ],
            "policy": policy_to_dict(result.policy) if result.ok else None,
        }
        print(json.dumps(data, ensure_ascii=True, indent=2, sort_keys=True))
    else:
        for problem in result.problems:
            print(problem)
        count = len(result.policy.items) if result.policy else 0
        print(_summary(where, result.problems, count))
    return 1 if failed else 0


def _run_merge(args: argparse.Namespace) -> int:
    policies = []
    bad = False
    for name in args.files:
        try:
            result = load_policy(name)
        except InputError as err:
            print(err, file=sys.stderr)
            return 2
        for problem in result.problems:
            print(problem, file=sys.stderr)
        if not result.ok:
            bad = True
        else:
            policies.append(result.policy)
    if bad:
        return 1
    try:
        merged = merge_all(policies)  # type: ignore[arg-type]
    except MergeError as err:
        print(clean(err, 300), file=sys.stderr)
        return 1
    for note in merged.notes:
        print(f"# {_('note')}: {clean(note, 300)}", file=sys.stderr)
    print(dump_policy(merged.policy), end="")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    try:
        args = parse_args(sys.argv[1:] if argv is None else argv)
    except SystemExit as stop:
        return int(stop.code or 0)
    return _run_check(args) if args.command == "check" else _run_merge(args)


if __name__ == "__main__":
    sys.exit(main())
