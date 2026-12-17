#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""MCP client compatibility matrix: collect recorded check results into a table.

"Vilna for agents": outside MCP clients (Claude Desktop, Cursor, Goose, Newelle,
Lumo Desktop and any other stdio client) talk to the MCP servers of Vilna through
the agent bridge. This tool does not run any client. It only reads the JSON files
that the checks of those clients have already written, one result per file (or a
list of results, or an object with a "results" list), and puts them into a matrix:
clients with their versions down the side, servers and scenarios across the top.

A result record (RESULT_SCHEMA below, JSON Schema draft 2020-12):

    client          the client name (a known client is recognised by its name)
    client_version  the client version, or "unknown"
    server          optional: the MCP server, "bridge" when left out
    server_version  the version of the server (or of the bridge), or "unknown"
    scenario        what was checked, for example "tools/list"
    result          pass | partial | fail | skip
    reason          optional: a short note, shown escaped
    date            YYYY-MM-DD, the day of the check

Rules:

* a result older than 14 days (on the day given by --today, UTC today otherwise)
  is stale and is marked; a date in the future is a problem;
* several records for the same client, client version, server and scenario: the
  newest date wins; records of that date that disagree are a conflict, and the
  cell shows the worst of them, never the best;
* an unknown version is shown as "unknown" and marked;
* the nightly check compares a new directory with the previous one: a result that
  got worse (pass -> partial, pass -> fail, partial -> fail), a checked result
  that is gone or now skipped, a new conflict, or a "new" result older than the
  previous one is a regression. Stale results are marked in the matrix; they are
  not regressions by themselves.

Everything in the input directory is untrusted. Only regular "*.json" files
directly in the directory are read, never through a link, never more than the
size limits; JSON deeper than the depth limit, with repeated keys, with NaN or
Infinity, or that is not UTF-8 is refused. Text from the input is escaped before
it goes into Markdown or a terminal, and file names are shown escaped.

The tool is switched off unless VILNA_MCP_MATRIX=1 is set (--help and "schema"
work anyway). Nothing is run, nothing is written except an optional --output
file, and nothing is read from the network.

Run: python3 tools/mcp_matrix.py COMMAND ...
  schema                                  print the JSON schema of a result
  validate DIR [--today D]                check the files of DIR
  matrix DIR [--format markdown|json] [--today D] [--lang L] [--localedir DIR] [--output FILE]
  compare PREVIOUS NEW [--format markdown|json] [--today D] [--lang L] [--output FILE]
Exit code: 0 all good, 1 problems found (invalid input, conflict, regression), 2 wrong call
or switched off.
"""

from __future__ import annotations

import argparse
import datetime as dt
import gettext
import json
import os
import re
import stat
import sys
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True

__all__ = [
    "RESULT_SCHEMA",
    "validate_record",
    "load_directory",
    "build_matrix",
    "compare_matrices",
    "render_markdown",
    "render_json",
    "main",
]

DOMAIN = "vilna-mcp-matrix"
ENV_FLAG = "VILNA_MCP_MATRIX"
FLAG_ON = ("1", "true", "yes", "on")

LANGUAGES = (
    "uk", "en", "es", "pl", "de", "fr", "it", "ro",
    "cs", "lt", "ca", "ca@valencia", "gl", "eu", "pt",
)  # fmt: skip

# --- limits (the input is untrusted) ----------------------------------------------------

MAX_FILE_BYTES = 256 * 1024  # one result file
MAX_TOTAL_BYTES = 32 * 1024 * 1024  # all result files of one directory together
MAX_ENTRIES = 10_000  # names in one directory
MAX_RECORDS = 20_000  # results in one directory
MAX_PER_FILE = 1_000  # results in one file
MAX_DEPTH = 8  # nesting of JSON containers; a result file needs 3
MAX_NAME_BYTES = 255  # a file name
MAX_PROBLEMS = 200  # problems listed; more are counted only
MAX_COLUMNS = 200  # columns of the Markdown table

STALE_DAYS = 14

RESULTS = ("pass", "partial", "fail", "skip")
RANK = {"pass": 3, "partial": 2, "fail": 1}  # skip is not ranked

# Known clients: canonical id -> (display name, spellings accepted, compared folded).
KNOWN_CLIENTS: dict[str, tuple[str, tuple[str, ...]]] = {
    "claude-desktop": ("Claude Desktop", ("claude desktop", "claude-desktop", "claude_desktop")),
    "cursor": ("Cursor", ("cursor",)),
    "goose": ("Goose", ("goose",)),
    "newelle": ("Newelle", ("newelle",)),
    "lumo-desktop": ("Lumo Desktop", ("lumo desktop", "lumo-desktop", "lumo_desktop")),
    "stdio": ("stdio client", ("stdio", "stdio client", "stdio-client", "generic stdio client")),
}

# The JSON schema of one result record, kept in this file (draft 2020-12).
RESULT_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "urn:vilna:schemas:mcp-matrix-result",
    "title": "Result of one MCP client compatibility check",
    "type": "object",
    "additionalProperties": False,
    "required": [
        "client", "client_version", "server_version", "scenario", "result", "date",
    ],
    "properties": {
        "client": {"type": "string", "minLength": 1, "maxLength": 64},
        "client_version": {"type": "string", "minLength": 1, "maxLength": 64},
        "server": {"type": "string", "minLength": 1, "maxLength": 64},
        "server_version": {"type": "string", "minLength": 1, "maxLength": 64},
        "scenario": {"type": "string", "minLength": 1, "maxLength": 80},
        "result": {"type": "string", "enum": list(RESULTS)},
        "reason": {"type": "string", "maxLength": 300},
        "date": {"type": "string", "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}$", "format": "date"},
    },
}

# A file may hold one record, a list of records, or {"results": [...]}.
FILE_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "One MCP client compatibility result file",
    "oneOf": [
        {"$ref": "#/$defs/record"},
        {"type": "array", "maxItems": MAX_PER_FILE, "items": {"$ref": "#/$defs/record"}},
        {
            "type": "object",
            "additionalProperties": False,
            "required": ["results"],
            "properties": {
                "results": {
                    "type": "array", "maxItems": MAX_PER_FILE, "items": {"$ref": "#/$defs/record"},
                },
            },
        },
    ],
    "$defs": {"record": RESULT_SCHEMA},
}


# --- messages ---------------------------------------------------------------------------


def N_(text: str) -> str:
    """Marks a sentence for gettext without translating it (the tools of the repo do this)."""
    return text


class Translator:
    """gettext of the domain; without a catalogue the English key is used."""

    def __init__(self, lang: str | None = None, localedir: str | None = None) -> None:
        self._t: gettext.NullTranslations = gettext.translation(
            DOMAIN, localedir=localedir, languages=[lang] if lang else None, fallback=True
        )

    def __call__(self, text: str, **values: object) -> str:
        translated = self._t.gettext(text)
        if values:
            try:
                return translated.format(**values)
            except (KeyError, IndexError, ValueError):
                return text.format(**values)  # a broken translation never breaks the output
        return translated


ENGLISH = Translator()

M_OFF = N_("The MCP client matrix is switched off. Set VILNA_MCP_MATRIX=1 to use this tool.")
M_NOT_DIR = N_("not a directory: {path}")
M_DIR_LINK = N_("the directory is a symbolic link: {path}")
M_TOO_MANY_ENTRIES = N_("the directory has more than {limit} names")
M_TOO_MANY_RECORDS = N_("the directory has more than {limit} results")
M_TOTAL_BIG = N_("the result files are larger than {limit} bytes together")
M_BAD_NAME = N_("{name}: the file name is not a plain name")
M_LINK = N_("{name}: a symbolic link is not read")
M_NOT_REGULAR = N_("{name}: not a regular file")
M_FILE_BIG = N_("{name}: larger than {limit} bytes")
M_CHANGED = N_("{name}: changed while it was read")
M_UNREADABLE = N_("{name}: cannot be read")
M_NOT_UTF8 = N_("{name}: not UTF-8 text")
M_NUL = N_("{name}: contains a NUL byte")
M_TOO_DEEP = N_("{name}: JSON nested deeper than {limit}")
M_REPEATED_KEY = N_("{name}: repeated key {key}")
M_BAD_JSON = N_("{name}: not valid JSON ({detail})")
M_BAD_CONSTANT = N_("{name}: {value} is not allowed in JSON")
M_NOT_RECORD_FILE = N_("{name}: not a result, a list of results or an object with 'results'")
M_TOO_MANY_IN_FILE = N_("{name}: more than {limit} results in one file")
M_EMPTY_LIST = N_("{name}: the list of results is empty")
M_RECORD = N_("{name}{where}: {detail}")
M_NOT_OBJECT = N_("a result must be an object")
M_MISSING = N_("missing field '{field}'")
M_UNKNOWN_FIELD = N_("unknown field {field}")
M_WRONG_TYPE = N_("'{field}' must be a string")
M_EMPTY = N_("'{field}' is empty")
M_TOO_LONG = N_("'{field}' is longer than {limit} characters")
M_BAD_CHARS = N_("'{field}' has control, invisible or line-breaking characters")
M_SPACES = N_("'{field}' has spaces at the start or the end")
M_LOOKALIKE = N_("'client' looks like {known} but is written with other characters")
M_BAD_RESULT = N_("'result' must be pass, partial, fail or skip")
M_BAD_DATE = N_("'date' must be a real day written as YYYY-MM-DD")
M_FUTURE = N_("the date {date} is in the future")
M_NO_FILES = N_("no result files (*.json) in the directory")
M_CONFLICT = N_("conflict: {client} {version} / {server} / {scenario} on {date}: {results}")
M_REGRESSION = N_("regression: {client} / {server} / {scenario}: {before} -> {after}")
M_GONE = N_("regression: {client} / {server} / {scenario}: {before} before, missing now")
M_IMPROVED = N_("improved: {client} / {server} / {scenario}: {before} -> {after}")
M_ADDED = N_("new: {client} / {server} / {scenario}: {after}")
M_VERSION = N_("{client} / {server} / {scenario}: client version {before} -> {after}")
M_OLDER = N_(
    "regression: {client} / {server} / {scenario}: the new result is older than the previous one"
)
M_MORE = N_("... and {count} more")
M_TITLE = N_("MCP client compatibility matrix")
M_COMPARE_TITLE = N_("MCP client compatibility: new results against the previous ones")
M_LEGEND = N_(
    "Legend: * stale (older than {days} days), ? unknown version, ! conflict, - not checked."
)
M_SUMMARY = N_(
    "{records} results from {files} files: {problems} problems, {conflicts} conflicts, "
    "{stale} stale cells."
)
M_COMPARE_SUMMARY = N_("{regressions} regressions, {improvements} improvements, {added} new.")
M_COL_CLIENT = N_("Client")
M_UNKNOWN = N_("unknown")
M_PROBLEMS = N_("Problems")
M_CHANGES = N_("Changes")
M_NOTHING = N_("No changes.")
M_PREVIOUS = N_("previous")
M_NEW = N_("new")
M_BAD_TODAY = N_("--today must be a real day written as YYYY-MM-DD")
M_BAD_LANG = N_("--lang must be one of the 15 languages")
M_OUTPUT = N_("cannot write the output file: {detail}")
M_USAGE = N_("wrong call: {detail}")

# --- escaping of untrusted text ----------------------------------------------------------

# Backslash, emphasis, code, links, images, raw HTML, table bars. Dots and dashes stay readable.
_MD_SPECIAL = frozenset("\\`*_[]|<>&")


def has_bad_chars(text: str) -> bool:
    """Control, format (bidi, zero width), surrogate, line/paragraph separator characters."""
    return any(unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Zl", "Zp") for ch in text)


def show_name(name: str) -> str:
    """A file name as safe text: anything that is not plain printable ASCII is escaped."""
    out = []
    for ch in name:
        if 0x21 <= ord(ch) <= 0x7E and ch != "\\":
            out.append(ch)
        elif ch == " ":
            out.append(" ")
        elif ord(ch) <= 0xFFFF:
            out.append("\\u%04x" % ord(ch))
        else:
            out.append("\\U%08x" % ord(ch))
    return "".join(out)[:160]


def md_escape(text: str) -> str:
    """Text from the input, safe inside a Markdown table cell or a list item."""
    out = []
    for ch in text:
        if ch in "\r\n\t\u2028\u2029":
            out.append(" ")
        elif has_bad_chars(ch):
            out.append("\\u%04x" % ord(ch) if ord(ch) <= 0xFFFF else "\\U%08x" % ord(ch))
        elif ch in _MD_SPECIAL:
            out.append("\\" + ch)
        else:
            out.append(ch)
    return "".join(out)


def plain_escape(text: str) -> str:
    """Text for a terminal line: control and invisible characters escaped."""
    return "".join(
        ch if ch == " " or not (has_bad_chars(ch) or ch in "\r\n\t")
        else ("\\u%04x" % ord(ch) if ord(ch) <= 0xFFFF else "\\U%08x" % ord(ch))
        for ch in text
    )


# --- JSON reading with limits ------------------------------------------------------------


class InputProblem(Exception):
    """The input cannot be used; the message is already written for people."""


class _RepeatedKey(ValueError):
    def __init__(self, key: str) -> None:
        super().__init__(key)
        self.key = key


class _Constant(ValueError):
    pass


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    seen: dict[str, Any] = {}
    for key, value in pairs:
        if key in seen:
            raise _RepeatedKey(key)
        seen[key] = value
    return seen


def _constant(value: str) -> Any:
    raise _Constant(value)


def json_depth(text: str, limit: int) -> int:
    """The deepest nesting of objects and arrays, counted outside strings; stops past limit."""
    depth = best = 0
    in_string = escape = False
    for ch in text:
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
        elif ch in "[{":
            depth += 1
            best = max(best, depth)
            if depth > limit:
                return depth
        elif ch in "]}":
            depth -= 1
    return best


def loads_strict(data: bytes, name: str, t: Translator = ENGLISH) -> Any:
    """JSON from untrusted bytes: UTF-8 only, no NUL, depth limit, no repeated keys."""
    if b"\x00" in data:
        # UTF-16/32 text has NUL bytes too; either way it is refused.
        raise InputProblem(t(M_NUL, name=name))
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise InputProblem(t(M_NOT_UTF8, name=name)) from None
    if text.startswith("\ufeff"):
        text = text[1:]
    if json_depth(text, MAX_DEPTH) > MAX_DEPTH:
        raise InputProblem(t(M_TOO_DEEP, name=name, limit=MAX_DEPTH))
    try:
        return json.loads(text, object_pairs_hook=_pairs, parse_constant=_constant)
    except _RepeatedKey as err:
        raise InputProblem(t(M_REPEATED_KEY, name=name, key=show_name(err.key))) from None
    except _Constant as err:
        raise InputProblem(t(M_BAD_CONSTANT, name=name, value=str(err))) from None
    except RecursionError:
        raise InputProblem(t(M_TOO_DEEP, name=name, limit=MAX_DEPTH)) from None
    except ValueError as err:
        raise InputProblem(t(M_BAD_JSON, name=name, detail=plain_escape(str(err))[:80])) from None


# --- the validator of the schema -----------------------------------------------------------


@dataclass(frozen=True)
class Record:
    client: str  # canonical id for a known client, otherwise the name as written
    client_label: str  # the name shown
    client_version: str
    server: str
    server_version: str
    scenario: str
    result: str
    reason: str
    date: dt.date
    source: str = ""

    @property
    def key(self) -> tuple[str, str, str, str]:
        return (self.client, self.client_version, self.server, self.scenario)


_CAPITAL_CONFUSABLES = str.maketrans({
    "Α": "A", "Β": "B", "Ε": "E", "Ζ": "Z", "Η": "H", "Ι": "I",
    "Κ": "K", "Μ": "M", "Ν": "N", "Ο": "O", "Ρ": "P", "Τ": "T",
    "Υ": "Y", "Χ": "X", "Ѕ": "S", "І": "I", "Ј": "J",
})

_CONFUSABLES = str.maketrans({
    # Cyrillic and Greek letters that look like Latin ones.
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x", "і": "i",
    "ј": "j", "ѕ": "s", "ԁ": "d", "һ": "h", "ӏ": "l", "ԛ": "q", "ԝ": "w", "ѵ": "v",
    "А": "a", "В": "b", "Е": "e", "К": "k", "М": "m", "Н": "h", "О": "o", "Р": "p",
    "С": "c", "Т": "t", "У": "y", "Х": "x",
    "α": "a", "ο": "o", "ρ": "p", "ν": "v", "κ": "k", "τ": "t", "ι": "i", "υ": "u",
    "ɡ": "g", "ǀ": "l", "ⅼ": "l",
})


def skeleton(text: str) -> str:
    """A rough confusable skeleton: NFKC, casefold, look-alike letters to Latin, no marks."""
    # Capitals first: Greek capital Nu looks like N, but its lowercase looks like v.
    text = unicodedata.normalize("NFKC", text).translate(_CAPITAL_CONFUSABLES)
    text = text.casefold().translate(_CONFUSABLES)
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return re.sub(r"[\s_\-.]+", " ", text).strip()


_KNOWN_BY_SPELLING = {
    spelling: cid for cid, (_, spellings) in KNOWN_CLIENTS.items() for spelling in spellings
}
_KNOWN_BY_SKELETON = {skeleton(s): cid for s, cid in _KNOWN_BY_SPELLING.items()}


def canonical_client(name: str) -> tuple[str, str, str | None]:
    """(id, label, look-alike-of). A look-alike is never merged with the known client."""
    folded = re.sub(r"[\s_]+", " ", name.strip().casefold())
    cid = _KNOWN_BY_SPELLING.get(folded) or _KNOWN_BY_SPELLING.get(folded.replace(" ", "-"))
    if cid:
        return cid, KNOWN_CLIENTS[cid][0], None
    look = _KNOWN_BY_SKELETON.get(skeleton(name))
    return name, name, (KNOWN_CLIENTS[look][0] if look else None)


def _check_string(
    value: Any, fname: str, spec: Mapping[str, Any], errors: list[str], t: Translator
) -> str | None:
    if not isinstance(value, str):
        errors.append(t(M_WRONG_TYPE, field=fname))
        return None
    if len(value) > spec.get("maxLength", 10**6):
        errors.append(t(M_TOO_LONG, field=fname, limit=spec["maxLength"]))
        return None
    if len(value.strip()) < spec.get("minLength", 0):
        errors.append(t(M_EMPTY, field=fname))
        return None
    if has_bad_chars(value):
        errors.append(t(M_BAD_CHARS, field=fname))
        return None
    if value != value.strip():
        errors.append(t(M_SPACES, field=fname))
        return None
    return unicodedata.normalize("NFC", value)


_DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def parse_date(value: str) -> dt.date | None:
    if not _DATE_RE.fullmatch(value):
        return None
    try:
        return dt.date(int(value[:4]), int(value[5:7]), int(value[8:]))
    except ValueError:
        return None


def validate_record(
    obj: Any, today: dt.date | None = None, t: Translator = ENGLISH
) -> tuple[Record | None, list[str], list[str]]:
    """Check one result against RESULT_SCHEMA. Returns (record or None, errors, warnings)."""
    errors: list[str] = []
    warnings: list[str] = []
    if not isinstance(obj, dict):
        return None, [t(M_NOT_OBJECT)], warnings
    props: dict[str, Any] = RESULT_SCHEMA["properties"]
    for fname in RESULT_SCHEMA["required"]:
        if fname not in obj:
            errors.append(t(M_MISSING, field=fname))
    for key in obj:
        if key not in props:
            errors.append(t(M_UNKNOWN_FIELD, field=show_name(str(key))))
    values: dict[str, str] = {}
    for fname, spec in props.items():
        if fname not in obj or fname in ("result", "date"):
            continue
        checked = _check_string(obj[fname], fname, spec, errors, t)
        if checked is not None:
            values[fname] = checked
    result = obj.get("result")
    if "result" in obj and (not isinstance(result, str) or result not in RESULTS):
        errors.append(t(M_BAD_RESULT))
    date = None
    if "date" in obj:
        date = parse_date(obj["date"]) if isinstance(obj["date"], str) else None
        if date is None:
            errors.append(t(M_BAD_DATE))
    cid = label = ""
    if "client" in values:
        cid, label, look = canonical_client(values["client"])
        if look:
            errors.append(t(M_LOOKALIKE, known=look))
    if errors:
        return None, errors, warnings
    assert date is not None and isinstance(result, str)
    if today is not None and date > today:
        warnings.append(t(M_FUTURE, date=date.isoformat()))
    return (
        Record(
            client=cid,
            client_label=label,
            client_version=values["client_version"],
            server=values.get("server", "bridge"),
            server_version=values["server_version"],
            scenario=values["scenario"],
            result=result,
            reason=values.get("reason", ""),
            date=date,
        ),
        errors,
        warnings,
    )


def records_of_file(doc: Any, name: str, t: Translator = ENGLISH) -> tuple[list[Any], list[str]]:
    """The result objects of one parsed file, by FILE_SCHEMA."""
    if isinstance(doc, dict) and "results" in doc and set(doc) == {"results"}:
        doc = doc["results"]
        if not isinstance(doc, list):
            return [], [t(M_NOT_RECORD_FILE, name=name)]
    if isinstance(doc, list):
        if len(doc) > MAX_PER_FILE:
            return [], [t(M_TOO_MANY_IN_FILE, name=name, limit=MAX_PER_FILE)]
        if not doc:
            return [], [t(M_EMPTY_LIST, name=name)]
        return list(doc), []
    if isinstance(doc, dict):
        return [doc], []
    return [], [t(M_NOT_RECORD_FILE, name=name)]


# --- reading a directory ---------------------------------------------------------------------


@dataclass
class Problem:
    message: str
    error: bool = True


@dataclass
class Loaded:
    records: list[Record] = field(default_factory=list)
    problems: list[Problem] = field(default_factory=list)
    files: int = 0
    more_problems: int = 0

    def add(self, message: str, error: bool = True) -> None:
        if len(self.problems) < MAX_PROBLEMS:
            self.problems.append(Problem(message, error))
        else:
            self.more_problems += 1

    @property
    def errors(self) -> int:
        return sum(p.error for p in self.problems) + self.more_problems


_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+@ -]{0,250}\.json")


def check_file_name(name: str) -> bool:
    """A plain result file name: ASCII letters, digits and . _ + @ space -, no leading dot."""
    if not isinstance(name, str) or len(name) > MAX_NAME_BYTES:
        return False
    if ".." in name:
        return False
    return _NAME_RE.fullmatch(name) is not None


def _read_regular(dir_fd: int, name: str, limit: int) -> bytes:
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=dir_fd)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise InputProblem("not_regular")
        if info.st_size > limit:
            raise InputProblem("too_big")
        chunks = []
        left = limit + 1
        while left > 0:
            chunk = os.read(fd, min(left, 65536))
            if not chunk:
                break
            chunks.append(chunk)
            left -= len(chunk)
        data = b"".join(chunks)
        if len(data) > limit:
            raise InputProblem("too_big")
        after = os.fstat(fd)
        if after.st_size != info.st_size or len(data) != info.st_size:
            raise InputProblem("changed")
        return data
    finally:
        os.close(fd)


def load_directory(path: str | os.PathLike[str], today: dt.date, t: Translator = ENGLISH) -> Loaded:
    """Read every result file of a directory. Raises InputProblem if the directory is unusable."""
    loaded = Loaded()
    p = Path(path)
    shown = show_name(p.name or str(p))
    try:
        info = os.lstat(p)
    except (OSError, ValueError):
        raise InputProblem(t(M_NOT_DIR, path=shown)) from None
    if stat.S_ISLNK(info.st_mode):
        raise InputProblem(t(M_DIR_LINK, path=shown))
    if not stat.S_ISDIR(info.st_mode):
        raise InputProblem(t(M_NOT_DIR, path=shown))
    try:
        dir_fd = os.open(p, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        raise InputProblem(t(M_NOT_DIR, path=shown)) from None
    try:
        names: list[str] = []
        with os.scandir(dir_fd) as it:
            for entry in it:
                names.append(entry.name)
                if len(names) > MAX_ENTRIES:
                    raise InputProblem(t(M_TOO_MANY_ENTRIES, limit=MAX_ENTRIES))
        total = 0
        for raw in sorted(names):
            name = show_name(raw)
            if not raw.endswith(".json"):
                if ".." in raw or has_bad_chars(raw):
                    loaded.add(t(M_BAD_NAME, name=name))
                continue  # other files are not results
            if not check_file_name(raw):
                loaded.add(t(M_BAD_NAME, name=name))
                continue
            try:
                st = os.stat(raw, dir_fd=dir_fd, follow_symlinks=False)
            except OSError:
                loaded.add(t(M_UNREADABLE, name=name))
                continue
            if stat.S_ISLNK(st.st_mode):
                loaded.add(t(M_LINK, name=name))
                continue
            if not stat.S_ISREG(st.st_mode):
                loaded.add(t(M_NOT_REGULAR, name=name))
                continue
            try:
                data = _read_regular(dir_fd, raw, MAX_FILE_BYTES)
            except InputProblem as err:
                kind = str(err)
                loaded.add(
                    t(M_FILE_BIG, name=name, limit=MAX_FILE_BYTES) if kind == "too_big"
                    else t(M_CHANGED, name=name) if kind == "changed"
                    else t(M_NOT_REGULAR, name=name) if kind == "not_regular"
                    else t(M_UNREADABLE, name=name)
                )
                continue
            except OSError:
                loaded.add(t(M_UNREADABLE, name=name))
                continue
            total += len(data)
            if total > MAX_TOTAL_BYTES:
                raise InputProblem(t(M_TOTAL_BIG, limit=MAX_TOTAL_BYTES))
            loaded.files += 1
            try:
                doc = loads_strict(data, name, t)
            except InputProblem as err:
                loaded.add(str(err))
                continue
            items, problems = records_of_file(doc, name, t)
            for message in problems:
                loaded.add(message)
            listed = isinstance(doc, list) or (isinstance(doc, dict) and "results" in doc)
            for index, item in enumerate(items):
                if len(loaded.records) >= MAX_RECORDS:
                    raise InputProblem(t(M_TOO_MANY_RECORDS, limit=MAX_RECORDS))
                where = f"[{index}]" if listed else ""
                record, errors, warnings = validate_record(item, today, t)
                for message in errors:
                    loaded.add(t(M_RECORD, name=name, where=where, detail=message))
                for message in warnings:
                    loaded.add(t(M_RECORD, name=name, where=where, detail=message))
                if record is not None:
                    loaded.records.append(Record(**{**record.__dict__, "source": name + where}))
    finally:
        os.close(dir_fd)
    if loaded.files == 0 and not loaded.problems:
        loaded.add(t(M_NO_FILES), error=False)
    return loaded


# --- the matrix --------------------------------------------------------------------------------


def is_unknown_version(version: str) -> bool:
    return version.strip().casefold() in ("unknown", "?", "n/a", "none", "-")


@dataclass
class Cell:
    client: str
    client_label: str
    client_version: str
    server: str
    server_version: str
    scenario: str
    result: str
    date: dt.date
    stale: bool
    conflict: bool
    conflict_results: tuple[str, ...]
    unknown_version: bool
    reason: str
    count: int

    def to_json(self) -> dict[str, Any]:
        return {
            "client": self.client,
            "client_name": self.client_label,
            "client_version": self.client_version,
            "server": self.server,
            "server_version": self.server_version,
            "scenario": self.scenario,
            "result": self.result,
            "date": self.date.isoformat(),
            "stale": self.stale,
            "conflict": self.conflict,
            "conflict_results": list(self.conflict_results),
            "unknown_version": self.unknown_version,
            "reason": self.reason,
            "records": self.count,
        }


@dataclass
class Matrix:
    today: dt.date
    cells: list[Cell]
    problems: list[Problem]
    more_problems: int
    files: int
    records: int
    conflicts: list[str]


def _worst(results: Iterable[str]) -> str:
    ranked = [r for r in results if r in RANK]
    if not ranked:
        return "skip"
    return min(ranked, key=lambda r: RANK[r])


def build_matrix(loaded: Loaded, today: dt.date, t: Translator = ENGLISH) -> Matrix:
    groups: dict[tuple[str, str, str, str], list[Record]] = {}
    for record in loaded.records:
        groups.setdefault(record.key, []).append(record)
    cells: list[Cell] = []
    conflicts: list[str] = []
    for key in sorted(groups):
        records = groups[key]
        newest = max(r.date for r in records)
        latest = [r for r in records if r.date == newest]
        distinct = sorted({r.result for r in latest}, key=lambda r: (RANK.get(r, 0), r))
        conflict = len(distinct) > 1
        result = _worst(distinct) if conflict else distinct[0]
        chosen = next(r for r in latest if r.result == result)
        if conflict:
            conflicts.append(
                t(
                    M_CONFLICT,
                    client=chosen.client_label,
                    version=chosen.client_version,
                    server=chosen.server,
                    scenario=chosen.scenario,
                    date=newest.isoformat(),
                    results=", ".join(distinct),
                )
            )
        cells.append(
            Cell(
                client=chosen.client,
                client_label=chosen.client_label,
                client_version=chosen.client_version,
                server=chosen.server,
                server_version=chosen.server_version,
                scenario=chosen.scenario,
                result=result,
                date=newest,
                stale=(today - newest).days > STALE_DAYS,
                conflict=conflict,
                conflict_results=tuple(distinct) if conflict else (),
                unknown_version=is_unknown_version(chosen.client_version)
                or is_unknown_version(chosen.server_version),
                reason=chosen.reason,
                count=len(records),
            )
        )
    cells.sort(
        key=lambda c: (c.client_label.casefold(), c.client, c.client_version, c.server, c.scenario)
    )
    return Matrix(
        today=today,
        cells=cells,
        problems=list(loaded.problems),
        more_problems=loaded.more_problems,
        files=loaded.files,
        records=len(loaded.records),
        conflicts=conflicts,
    )


# --- the nightly check ---------------------------------------------------------------------


@dataclass
class Change:
    kind: str  # regression | gone | improved | added | version | older
    message: str
    bad: bool


def _group_state(matrix: Matrix) -> dict[tuple[str, str, str], Cell]:
    """One cell per client, server and scenario: the newest date, then the newest version."""
    best: dict[tuple[str, str, str], Cell] = {}
    for cell in matrix.cells:
        key = (cell.client, cell.server, cell.scenario)
        old = best.get(key)
        if old is None or (cell.date, cell.client_version) > (old.date, old.client_version):
            best[key] = cell
    return best


def compare_matrices(previous: Matrix, new: Matrix, t: Translator = ENGLISH) -> list[Change]:
    before = _group_state(previous)
    after = _group_state(new)
    changes: list[Change] = []
    for key in sorted(set(before) | set(after)):
        b, a = before.get(key), after.get(key)
        label = a if a is not None else b
        assert label is not None
        names = {"client": label.client_label, "server": label.server, "scenario": label.scenario}
        if b is not None and a is None:
            changes.append(Change("gone", t(M_GONE, before=b.result, **names), b.result != "skip"))
            continue
        if b is None and a is not None:
            changes.append(Change("added", t(M_ADDED, after=a.result, **names), False))
            continue
        assert a is not None and b is not None
        if a.client_version != b.client_version:
            changes.append(
                Change(
                    "version",
                    t(M_VERSION, before=b.client_version, after=a.client_version, **names),
                    False,
                )
            )
        if a.date < b.date:
            # The "new" directory holds an older result than the previous one.
            changes.append(Change("older", t(M_OLDER, **names), True))
            continue
        if b.result in RANK and a.result in RANK and RANK[a.result] < RANK[b.result]:
            changes.append(
                Change("regression", t(M_REGRESSION, before=b.result, after=a.result, **names), True)
            )
        elif b.result in RANK and a.result == "skip":
            changes.append(Change("gone", t(M_GONE, before=b.result, **names), True))
        elif b.result in RANK and a.result in RANK and RANK[a.result] > RANK[b.result]:
            changes.append(
                Change("improved", t(M_IMPROVED, before=b.result, after=a.result, **names), False)
            )
        elif a.conflict and not b.conflict:
            changes.append(
                Change(
                    "regression", t(M_REGRESSION, before=b.result, after="conflict", **names), True
                )
            )
    return changes


# --- output ------------------------------------------------------------------------------------


def _mark(cell: Cell) -> str:
    text = cell.result
    if cell.conflict:
        text += "!"
    if cell.stale:
        text += "*"
    if cell.unknown_version:
        text += "?"
    return text


def _column(cell: Cell) -> str:
    return cell.scenario if cell.server == "bridge" else cell.server + ": " + cell.scenario


def render_markdown(matrix: Matrix, t: Translator = ENGLISH) -> str:
    lines = ["# " + t(M_TITLE), ""]
    columns = sorted({_column(c) for c in matrix.cells})
    rows: dict[tuple[str, str, str], dict[str, Cell]] = {}
    for cell in matrix.cells:
        rows.setdefault((cell.client_label, cell.client, cell.client_version), {})[
            _column(cell)
        ] = cell
    cut = max(0, len(columns) - MAX_COLUMNS)
    columns = columns[:MAX_COLUMNS]
    if columns:
        header = [t(M_COL_CLIENT)] + [md_escape(c) for c in columns]
        lines.append("| " + " | ".join(header) + " |")
        lines.append("|" + "---|" * len(header))
        for row_key in sorted(rows, key=lambda r: (r[0].casefold(), r[1], r[2])):
            label, _, version = row_key
            shown_version = t(M_UNKNOWN) if is_unknown_version(version) else version
            row = [md_escape(label) + " " + md_escape(shown_version)]
            for column in columns:
                cell = rows[row_key].get(column)
                row.append(_mark(cell) if cell else "-")
            lines.append("| " + " | ".join(row) + " |")
        lines.append("")
        if cut:
            lines += [t(M_MORE, count=cut), ""]
    lines.append(t(M_LEGEND, days=STALE_DAYS))
    lines.append("")
    stale = sum(c.stale for c in matrix.cells)
    lines.append(
        t(
            M_SUMMARY,
            records=matrix.records,
            files=matrix.files,
            problems=len(matrix.problems) + matrix.more_problems,
            conflicts=len(matrix.conflicts),
            stale=stale,
        )
    )
    listed = [p.message for p in matrix.problems] + matrix.conflicts
    if listed or matrix.more_problems:
        lines += ["", "## " + t(M_PROBLEMS), ""]
        lines += ["- " + md_escape(m) for m in listed]
        if matrix.more_problems:
            lines.append("- " + t(M_MORE, count=matrix.more_problems))
    return "\n".join(lines) + "\n"


def matrix_json(matrix: Matrix) -> dict[str, Any]:
    return {
        "today": matrix.today.isoformat(),
        "stale_after_days": STALE_DAYS,
        "files": matrix.files,
        "records": matrix.records,
        "cells": [c.to_json() for c in matrix.cells],
        "conflicts": matrix.conflicts,
        "problems": [{"message": p.message, "error": p.error} for p in matrix.problems],
        "more_problems": matrix.more_problems,
    }


def render_json(data: Mapping[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=True, indent=2, sort_keys=True) + "\n"


def render_compare_markdown(
    changes: Sequence[Change], problems: Sequence[str], t: Translator = ENGLISH
) -> str:
    lines = ["# " + t(M_COMPARE_TITLE), ""]
    lines.append(
        t(
            M_COMPARE_SUMMARY,
            regressions=sum(c.bad for c in changes),
            improvements=sum(c.kind == "improved" for c in changes),
            added=sum(c.kind == "added" for c in changes),
        )
    )
    lines += ["", "## " + t(M_CHANGES), ""]
    if changes:
        lines += [
            ("- **" if c.bad else "- ") + md_escape(c.message) + ("**" if c.bad else "")
            for c in changes
        ]
    else:
        lines.append(t(M_NOTHING))
    if problems:
        lines += ["", "## " + t(M_PROBLEMS), ""] + ["- " + md_escape(m) for m in problems]
    return "\n".join(lines) + "\n"


# --- command line -------------------------------------------------------------------------------


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Any:
        self.print_usage(sys.stderr)
        print(M_USAGE.format(detail=plain_escape(message)), file=sys.stderr)
        raise SystemExit(2)


def enabled(env: Mapping[str, str] | None = None) -> bool:
    env = os.environ if env is None else env
    return env.get(ENV_FLAG, "").strip().lower() in FLAG_ON


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--today", help="the day to count the age from (YYYY-MM-DD, UTC)")
    parser.add_argument("--lang", help="language of the messages, one of the 15")
    parser.add_argument("--localedir", help="folder with the translation catalogues")


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="mcp_matrix.py", description="MCP client compatibility matrix")
    sub = parser.add_subparsers(dest="command", parser_class=_Parser)
    sub.add_parser("schema", help="print the JSON schema of a result file")
    v = sub.add_parser("validate", help="check the result files of a directory")
    v.add_argument("directory")
    _add_common(v)
    m = sub.add_parser("matrix", help="build the matrix")
    m.add_argument("directory")
    m.add_argument("--format", choices=("markdown", "json"), default="markdown")
    m.add_argument("--output", help="write the matrix to a new file instead of stdout")
    _add_common(m)
    c = sub.add_parser("compare", help="nightly check: new results against previous ones")
    c.add_argument("previous")
    c.add_argument("new")
    c.add_argument("--format", choices=("markdown", "json"), default="markdown")
    c.add_argument("--output", help="write the report to a new file instead of stdout")
    _add_common(c)
    return parser


def _write_output(path: str, text: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o644)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as err:
        return int(err.code or 0)
    if args.command is None:
        parser.print_usage(sys.stderr)
        return 2
    if args.command == "schema":
        sys.stdout.write(render_json(FILE_SCHEMA))
        return 0
    if not enabled(env):
        print(ENGLISH(M_OFF), file=sys.stderr)
        return 2
    lang = getattr(args, "lang", None)
    if lang is not None and lang not in LANGUAGES:
        print(ENGLISH(M_BAD_LANG), file=sys.stderr)
        return 2
    t = Translator(lang, getattr(args, "localedir", None))
    today_text = getattr(args, "today", None)
    if today_text is None:
        today = dt.datetime.now(dt.timezone.utc).date()
    else:
        parsed = parse_date(today_text)
        if parsed is None:
            print(t(M_BAD_TODAY), file=sys.stderr)
            return 2
        today = parsed
    try:
        if args.command == "validate":
            loaded = load_directory(args.directory, today, t)
            matrix = build_matrix(loaded, today, t)
            for p in matrix.problems:
                print(plain_escape(p.message))
            if matrix.more_problems:
                print(t(M_MORE, count=matrix.more_problems))
            for c in matrix.conflicts:
                print(plain_escape(c))
            print(
                t(
                    M_SUMMARY,
                    records=matrix.records,
                    files=matrix.files,
                    problems=len(matrix.problems) + matrix.more_problems,
                    conflicts=len(matrix.conflicts),
                    stale=sum(c.stale for c in matrix.cells),
                )
            )
            return 1 if loaded.errors or matrix.conflicts else 0
        if args.command == "matrix":
            loaded = load_directory(args.directory, today, t)
            matrix = build_matrix(loaded, today, t)
            text = (
                render_json(matrix_json(matrix))
                if args.format == "json"
                else render_markdown(matrix, t)
            )
            code = 1 if loaded.errors or matrix.conflicts else 0
        else:
            prev = load_directory(args.previous, today, t)
            new = load_directory(args.new, today, t)
            pm, nm = build_matrix(prev, today, t), build_matrix(new, today, t)
            changes = compare_matrices(pm, nm, t)
            problems = (
                [t(M_PREVIOUS) + ": " + p.message for p in pm.problems]
                + [t(M_PREVIOUS) + ": " + c for c in pm.conflicts]
                + [t(M_NEW) + ": " + p.message for p in nm.problems]
                + [t(M_NEW) + ": " + c for c in nm.conflicts]
            )
            if args.format == "json":
                text = render_json({
                    "today": today.isoformat(),
                    "changes": [
                        {"kind": c.kind, "message": c.message, "regression": c.bad}
                        for c in changes
                    ],
                    "problems": problems,
                    "previous": matrix_json(pm),
                    "new": matrix_json(nm),
                })
            else:
                text = render_compare_markdown(changes, problems, t)
            code = 1 if (
                prev.errors or new.errors or pm.conflicts or nm.conflicts
                or any(c.bad for c in changes)
            ) else 0
        output = getattr(args, "output", None)
        if output:
            try:
                _write_output(output, text)
            except (OSError, ValueError) as err:
                detail = getattr(err, "strerror", None) or "bad path"
                print(t(M_OUTPUT, detail=plain_escape(detail)), file=sys.stderr)
                return 2
        else:
            sys.stdout.write(text)
        return code
    except InputProblem as err:
        print(plain_escape(str(err)), file=sys.stderr)
        return 1
    except BrokenPipeError:
        return 1


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.stderr.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.exit(main())
