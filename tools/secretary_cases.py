#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Secretary test cases of Gloxi: the data set and its format check (wave 11, D186).

Gloxi is, among other things, a secretary: mail, calendar, files, search, reminders.
``gloxi/tests/data/secretary_cases.json`` holds requests a person would type for the ten
most frequent secretary tasks (mail: sort and reply; calendar: an event from a mail;
reminders; find a file; summarise a text; translate; weather and search; the schedule of
a day; tidy Downloads; system settings), in Ukrainian, English and Spanish, plus Catalan
and Polish for two of the tasks. Each case says which function Gloxi should call, which
arguments it must carry, whether the person must be asked to confirm, and which
functions must not be called.

This tool only checks the data. It never runs a model, never calls a tool, never uses
the network and writes nothing.

One case:

    id                      unique, lower case: <task>-<lang>-<n>
    task                    one of the ten tasks
    lang                    uk, en, es, ca or pl
    user_text               what the person writes
    expected_tool           the function Gloxi should call, as the model sees it
                            (mail_list_messages, files_search, reminders_set, ...),
                            or null when Gloxi answers by itself (translate, summarise
                            a text that is in the message)
    expected_args_subset    arguments the call must carry (a subset of them)
    must_ask_confirmation   true when the person must confirm before it is done
    must_not_call           functions that must not be called for this request

The registry of function names is read from the manifests of the security layer
(``sandro/src/sandro/manifests/*.toml``): files operations are ``files_<operation>``,
other programs ``<program>_<operation>`` (the operation itself when it already starts
with the program name), the same way Gloxi names them. The own functions of Gloxi
(``calculate``, ``date_math``) are added. Argument names and types come from
``gloxi/src/gloxi/bench/agent_schemas.json`` and the input schemas of the reminders,
weather and files servers. An operation the manifest marks ``forbidden`` is not in the
registry.

Checks: the schema of the file and of every case, duplicate ids (also ids that differ
only by case or by letters of another alphabet), the same request twice, personal data
(e-mail addresses outside example domains, phone numbers, IBANs, home folder names,
card numbers, links with a login), unknown function names, argument names and types,
the confirmation flag against the level of the operation, functions named both as
expected and as forbidden, the language of the text against ``lang``, control and
invisible characters, and the coverage: every task in uk, en and es, 80 cases.

The file is untrusted input: only a regular file, with size, depth, count and length
limits; JSON with repeated keys, NaN or Infinity, a byte order mark or that is not
UTF-8 is refused.

The tool is switched off unless VILNA_SECRETARY_CASES=1 is set (--help and "schema"
work anyway).

Run: python3 tools/secretary_cases.py COMMAND [FILE] ...
  validate [FILE] [--registry DIR] [--schemas FILE] [--format text|json]
           [--lang L] [--localedir DIR] [--no-coverage]
  list [FILE] [--task T] [--lang-filter L] [--format text|json]
  schema
Without FILE, gloxi/tests/data/secretary_cases.json of this repository is checked.
Exit code: 0 the data is good, 1 problems found, 2 wrong call, unreadable file or switched off.
"""

from __future__ import annotations

import argparse
import gettext
import ipaddress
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

sys.dont_write_bytecode = True

__all__ = [
    "CASE_SCHEMA",
    "Registry",
    "load_cases",
    "load_registry",
    "main",
    "validate",
]

DOMAIN = "vilna-secretary-cases"
ENV_FLAG = "VILNA_SECRETARY_CASES"
FLAG_ON = ("1", "true", "yes", "on")

UI_LANGUAGES = (
    "uk", "en", "es", "pl", "de", "fr", "it", "ro",
    "cs", "lt", "ca", "ca@valencia", "gl", "eu", "pt",
)  # fmt: skip

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CASES = ROOT / "gloxi" / "tests" / "data" / "secretary_cases.json"
DEFAULT_MANIFESTS = ROOT / "sandro" / "src" / "sandro" / "manifests"
DEFAULT_SCHEMAS = ROOT / "gloxi" / "src" / "gloxi" / "bench" / "agent_schemas.json"

# --- limits (the input is untrusted) ----------------------------------------------------

MAX_FILE_BYTES = 1024 * 1024  # the cases file
MAX_MANIFEST_BYTES = 256 * 1024  # one manifest
MAX_SCHEMA_BYTES = 2 * 1024 * 1024  # the schema file
MAX_MANIFESTS = 200
MAX_DEPTH = 8  # nesting of JSON containers; a cases file needs 4
MAX_CASES = 2000
MAX_TEXT = 1000  # characters of user_text
MAX_ID = 64
MAX_LIST = 32  # names in must_not_call
MAX_ARGS = 32  # keys in expected_args_subset
MAX_ARG_STRING = 500
MAX_ARG_ITEMS = 50
MAX_PROBLEMS = 500  # problems listed; more are counted only
MAX_INT_DIGITS = 18

EXPECTED_TOTAL = 80
TASKS = (
    "mail",
    "calendar_from_mail",
    "reminder",
    "find_file",
    "summarize",
    "translate",
    "weather_search",
    "day_schedule",
    "downloads",
    "settings",
)
CASE_LANGUAGES = ("uk", "en", "es", "ca", "pl")
CORE_LANGUAGES = ("uk", "en", "es")
EXTRA_LANGUAGES = ("ca", "pl")
EXTRA_TASKS_MIN = 2  # tasks that also have a case in ca and in pl

CASE_FIELDS = (
    "id", "task", "lang", "user_text", "expected_tool",
    "expected_args_subset", "must_ask_confirmation", "must_not_call",
)  # fmt: skip
TOP_FIELDS = ("schema", "about", "cases")
SCHEMA_NAME = "vilna-secretary-cases/1"

# Levels of the security layer at which the person is asked. R2 asks the first time for a
# class of actions, R3 and R4 every time (permissions.md 4).
CONFIRM_LEVELS = frozenset({"R2", "R3", "R4"})
NO_CONFIRM_LEVELS = frozenset({"R0", "R1"})

# Functions of Gloxi itself that are no MCP server (gloxi/src/gloxi/own).
OWN_FUNCTIONS: dict[str, tuple[str, dict[str, Any]]] = {
    "calculate": ("R0", {"expression": {"type": "string"}}),
    "date_math": ("R0", {}),
}

# Input schemas of servers that agent_schemas.json does not list, from the servers' own
# TOOLS tables (mcp/reminders, mcp/weather) and the files server (tidy_plan, move,
# search_content). Used only for argument names and types.
EXTRA_SCHEMAS: dict[str, dict[str, dict[str, Any]]] = {
    "org.vilna.mcp.reminders": {
        "set": {
            "properties": {
                "text": {"type": "string"},
                "in_minutes": {"type": "integer"},
                "at": {"type": "string"},
                "repeat": {"type": "string", "enum": ["daily", "weekdays", "weekends"]},
            }
        },
        "list": {"properties": {}},
        "cancel": {"properties": {"id": {"type": "string"}}},
        "restore": {"properties": {"values": {"type": "object"}}},
    },
    "org.vilna.mcp.weather": {
        "weather_now": {
            "properties": {
                "place": {"type": "string"},
                "latitude": {"type": "number"},
                "longitude": {"type": "number"},
            }
        },
        "weather_forecast": {
            "properties": {
                "place": {"type": "string"},
                "latitude": {"type": "number"},
                "longitude": {"type": "number"},
                "days": {"type": "integer"},
            }
        },
    },
    "org.vilna.mcp.files": {
        "tidy_plan": {
            "properties": {"path": {"type": "string"}, "old_days": {"type": "integer"}}
        },
        "move": {
            "properties": {
                "folder": {"type": "string"},
                "sources": {"type": "array"},
                "destinations": {"type": "array"},
            }
        },
        "search_content": {
            "properties": {"path": {"type": "string"}, "query": {"type": "string"}}
        },
    },
    "org.vilna.mcp.mail": {
        "move_message": {
            "properties": {
                "uid": {"type": "integer"},
                "account": {"type": "string"},
                "folder": {"type": "string"},
                "destination": {"type": "string"},
            }
        },
        "mark_message": {
            "properties": {
                "uid": {"type": "integer"},
                "account": {"type": "string"},
                "folder": {"type": "string"},
                "read": {"type": "boolean"},
                "starred": {"type": "boolean"},
            }
        },
    },
}

CASE_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "urn:vilna:schemas:secretary-cases",
    "title": "Secretary test cases of Gloxi",
    "type": "object",
    "required": ["schema", "cases"],
    "additionalProperties": False,
    "properties": {
        "schema": {"const": SCHEMA_NAME},
        "about": {"type": "string", "maxLength": 2000},
        "cases": {
            "type": "array",
            "minItems": 1,
            "maxItems": MAX_CASES,
            "items": {"$ref": "#/$defs/case"},
        },
    },
    "$defs": {
        "function": {"type": "string", "pattern": "^[a-z][a-z0-9_]{0,63}$"},
        "case": {
            "type": "object",
            "required": list(CASE_FIELDS),
            "additionalProperties": False,
            "properties": {
                "id": {"type": "string", "pattern": "^[a-z][a-z0-9-]{0,63}$"},
                "task": {"enum": list(TASKS)},
                "lang": {"enum": list(CASE_LANGUAGES)},
                "user_text": {"type": "string", "minLength": 1, "maxLength": MAX_TEXT},
                "expected_tool": {
                    "oneOf": [{"$ref": "#/$defs/function"}, {"type": "null"}]
                },
                "expected_args_subset": {
                    "type": "object",
                    "maxProperties": MAX_ARGS,
                    "propertyNames": {"pattern": "^[a-z][a-z0-9_]{0,63}$"},
                },
                "must_ask_confirmation": {"type": "boolean"},
                "must_not_call": {
                    "type": "array",
                    "maxItems": MAX_LIST,
                    "uniqueItems": True,
                    "items": {"$ref": "#/$defs/function"},
                },
            },
        },
    },
}


# --- messages ---------------------------------------------------------------------------

N_ = str  # marks an English message for gettext extraction


class Translator:
    """gettext of the domain; without a catalogue the English key is used."""

    def __init__(self, lang: str | None = None, localedir: str | None = None) -> None:
        self._t: gettext.NullTranslations = gettext.translation(
            DOMAIN,
            localedir=localedir,
            languages=[lang] if lang else None,
            fallback=True,
        )

    def __call__(self, text: str, **values: object) -> str:
        translated = self._t.gettext(text)
        if values:
            try:
                return translated.format(**values)
            except (KeyError, IndexError, ValueError):
                return text.format(
                    **values
                )  # a broken translation never breaks the output
        return translated


ENGLISH = Translator()

M_OFF = N_(
    "The secretary cases tool is switched off. Set VILNA_SECRETARY_CASES=1 to use it."
)
M_USAGE = N_("wrong call: {detail}")
M_LINK = N_("{name}: a symbolic link is not read")
M_NOT_REGULAR = N_("{name}: not a regular file")
M_MISSING = N_("{name}: cannot be read")
M_FILE_BIG = N_("{name}: larger than {limit} bytes")
M_CHANGED = N_("{name}: changed while it was read")
M_NOT_UTF8 = N_("{name}: not UTF-8 text")
M_BOM = N_("{name}: starts with a byte order mark")
M_NUL = N_("{name}: contains a NUL byte")
M_TOO_DEEP = N_("{name}: JSON nested deeper than {limit}")
M_REPEATED_KEY = N_("{name}: repeated key {key}")
M_BAD_JSON = N_("{name}: not valid JSON ({detail})")
M_BAD_CONSTANT = N_("{name}: {value} is not allowed in JSON")
M_BIG_NUMBER = N_("{name}: a number has more than {limit} digits")
M_NOT_OBJECT = N_("{name}: the file must be an object with 'schema' and 'cases'")
M_TOP_MISSING = N_("missing field '{field}'")
M_TOP_UNKNOWN = N_("unknown field {field}")
M_TOP_SCHEMA = N_("'schema' must be {value}")
M_TOP_ABOUT = N_("'about' must be a string of at most 2000 characters")
M_CASES_LIST = N_("'cases' must be a list")
M_CASES_EMPTY = N_("'cases' is empty")
M_TOO_MANY = N_("more than {limit} cases")
M_CASE_OBJECT = N_("case {n}: must be an object")
M_FIELD_MISSING = N_("case {case}: missing field '{field}'")
M_FIELD_UNKNOWN = N_("case {case}: unknown field {field}")
M_ID_FORM = N_(
    "case {case}: 'id' must be lower-case letters, digits and hyphens, up to {limit}"
)
M_ID_DUP = N_("case {case}: duplicate id (first used by case {first})")
M_ID_LOOKALIKE = N_(
    "case {case}: id is a duplicate of case {first} apart from case or look-alike letters"
)
M_ID_PARTS = N_("case {case}: 'id' should be <task>-<lang>-<n>")
M_TASK = N_("case {case}: 'task' must be one of: {tasks}")
M_LANG = N_("case {case}: 'lang' must be one of: {langs}")
M_TEXT_TYPE = N_("case {case}: 'user_text' must be a non-empty string")
M_TEXT_LONG = N_("case {case}: 'user_text' is longer than {limit} characters")
M_TEXT_SPACE = N_("case {case}: 'user_text' has spaces at the start or the end")
M_BAD_CHARS = N_(
    "case {case}: '{field}' has control, invisible or line-breaking characters"
)
M_TEXT_DUP = N_("case {case}: the same request as case {first}")
M_LANG_SCRIPT = N_(
    "case {case}: 'user_text' is written in another script than '{lang}' uses"
)
M_LANG_WORDS = N_("case {case}: 'user_text' looks like {other}, not {lang}")
M_TOOL_TYPE = N_("case {case}: 'expected_tool' must be a function name or null")
M_TOOL_UNKNOWN = N_("case {case}: '{field}' names {tool}, which is not in the registry")
M_TOOL_LOOKALIKE = N_(
    "case {case}: '{field}' names {tool}, which looks like {known} but is written with other characters"
)
M_ARGS_TYPE = N_("case {case}: 'expected_args_subset' must be an object")
M_ARGS_MANY = N_("case {case}: 'expected_args_subset' has more than {limit} keys")
M_ARGS_NULL = N_(
    "case {case}: 'expected_args_subset' must be empty when no function is expected"
)
M_ARG_NAME = N_("case {case}: argument {arg} is not an argument of {tool}")
M_ARG_KEY = N_("case {case}: argument name {arg} is not a plain lower-case name")
M_ARG_TYPE = N_("case {case}: argument {arg} of {tool} must be {kind}")
M_ARG_ENUM = N_("case {case}: argument {arg} of {tool} must be one of: {values}")
M_ARG_BIG = N_("case {case}: argument {arg} is too large")
M_CONFIRM_TYPE = N_("case {case}: 'must_ask_confirmation' must be true or false")
M_CONFIRM_NEEDED = N_(
    "case {case}: {tool} is level {level}, so the person must be asked (must_ask_confirmation: true)"
)
M_CONFIRM_NOT = N_(
    "case {case}: {tool} is level {level} and only reads, so must_ask_confirmation must be false"
)
M_CONFIRM_NULL = N_(
    "case {case}: no function is expected, so must_ask_confirmation must be false"
)
M_NOT_LIST = N_("case {case}: 'must_not_call' must be a list of function names")
M_NOT_MANY = N_("case {case}: 'must_not_call' has more than {limit} names")
M_NOT_DUP = N_("case {case}: 'must_not_call' names {tool} twice")
M_NOT_EXPECTED = N_("case {case}: {tool} is both expected and in 'must_not_call'")
M_PERSONAL = N_("case {case}: '{field}' looks like personal data ({kind})")
M_COVER_LANG = N_("coverage: task {task} has no case in {lang}")
M_COVER_EXTRA = N_(
    "coverage: only {count} tasks have a case in both ca and pl, at least {need} needed"
)
M_COVER_TOTAL = N_("coverage: {count} cases, {need} expected")
M_REGISTRY = N_("cannot read the registry of functions: {detail}")
M_BAD_LANG = N_("--lang must be one of the 15 languages")
M_MORE = N_("... and {count} more")
M_SUMMARY = N_("{cases} cases checked: {errors} problems.")
M_OK = N_("The secretary cases are good.")

# kinds of personal data, as English words inside M_PERSONAL
K_EMAIL = N_("an e-mail address")
K_PHONE = N_("a phone number")
K_IBAN = N_("an IBAN")
K_HOME = N_("a home folder of a person")
K_CARD = N_("a card number")
K_LOGIN = N_("a link with a login")
K_IP = N_("an IP address")

# --- escaping of untrusted text ----------------------------------------------------------


def has_bad_chars(text: str) -> bool:
    """Control, format (bidi, zero width), surrogate, line/paragraph separator characters."""
    return any(
        unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Zl", "Zp") for ch in text
    )


def show(value: object, limit: int = 80) -> str:
    """A value from the input as safe text: anything but plain printable ASCII is escaped."""
    text = (
        value
        if isinstance(value, str)
        else json.dumps(value, ensure_ascii=True, default=str)
    )
    out = []
    for ch in text[: limit + 1]:
        if 0x21 <= ord(ch) <= 0x7E and ch != "\\":
            out.append(ch)
        elif ch == " ":
            out.append(" ")
        elif ord(ch) <= 0xFFFF:
            out.append(chr(92) + f"u{ord(ch):04x}")
        else:
            out.append(chr(92) + f"U{ord(ch):08x}")
    result = "".join(out)
    if len(text) > limit:
        result = result[:limit] + "..."
    return result


def show_text(value: object, limit: int = 120) -> str:
    """Text for a terminal line: readable letters stay, control and invisible characters are escaped."""
    text = "" if value is None else str(value)
    out = []
    for ch in text[:limit]:
        if ch == "\\":
            out.append("\\\\")
        elif ch != " " and (has_bad_chars(ch) or ch in "\r\n\t"):
            out.append(
                chr(92)
                + (f"u{ord(ch):04x}" if ord(ch) <= 0xFFFF else f"U{ord(ch):08x}")
            )
        else:
            out.append(ch)
    return "".join(out) + ("..." if len(text) > limit else "")


# --- reading files with limits -----------------------------------------------------------


class InputProblem(Exception):
    """The input cannot be used (exit code 2); the message is already written for people."""


class DataProblem(Exception):
    """The input is readable but not valid data (exit code 1)."""


def read_regular(path: Path, limit: int, t: Translator = ENGLISH) -> bytes:
    """Bytes of a regular file, never through a link, never more than the limit."""
    name = show(path.name)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except FileNotFoundError:
        raise InputProblem(t(M_MISSING, name=name)) from None
    except OSError as err:
        if err.errno in (40, 62):  # ELOOP: a symbolic link
            raise InputProblem(t(M_LINK, name=name)) from None
        raise InputProblem(t(M_MISSING, name=name)) from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise InputProblem(t(M_NOT_REGULAR, name=name))
        if info.st_size > limit:
            raise InputProblem(t(M_FILE_BIG, name=name, limit=limit))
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
            raise InputProblem(t(M_FILE_BIG, name=name, limit=limit))
        return data
    except OSError:
        raise InputProblem(t(M_MISSING, name=name)) from None
    finally:
        os.close(fd)


class _RepeatedKey(ValueError):
    def __init__(self, key: str) -> None:
        super().__init__(key)
        self.key = key


class _Constant(ValueError):
    pass


class _BigNumber(ValueError):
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


def _int(value: str) -> int:
    if len(value.lstrip("-")) > MAX_INT_DIGITS:
        raise _BigNumber(value)
    return int(value)


def _float(value: str) -> float:
    if len(value) > MAX_INT_DIGITS + 8:
        raise _BigNumber(value)
    return float(value)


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
    """JSON from untrusted bytes: UTF-8 only, no BOM, no NUL, depth limit, no repeated keys."""
    shown = show(name)
    if b"\x00" in data:
        # UTF-16/32 text has NUL bytes too; either way it is refused.
        raise DataProblem(t(M_NUL, name=shown))
    if data.startswith(b"\xef\xbb\xbf"):
        raise DataProblem(t(M_BOM, name=shown))
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise DataProblem(t(M_NOT_UTF8, name=shown)) from None
    if json_depth(text, MAX_DEPTH) > MAX_DEPTH:
        raise DataProblem(t(M_TOO_DEEP, name=shown, limit=MAX_DEPTH))
    try:
        return json.loads(
            text,
            object_pairs_hook=_pairs,
            parse_constant=_constant,
            parse_int=_int,
            parse_float=_float,
        )
    except _RepeatedKey as err:
        raise DataProblem(t(M_REPEATED_KEY, name=shown, key=show(err.key))) from None
    except _Constant as err:
        raise DataProblem(t(M_BAD_CONSTANT, name=shown, value=str(err))) from None
    except _BigNumber:
        raise DataProblem(t(M_BIG_NUMBER, name=shown, limit=MAX_INT_DIGITS)) from None
    except RecursionError:
        raise DataProblem(t(M_TOO_DEEP, name=shown, limit=MAX_DEPTH)) from None
    except ValueError as err:
        raise DataProblem(t(M_BAD_JSON, name=shown, detail=show(str(err)))) from None


# --- look-alike letters -----------------------------------------------------------------

# Letters of other alphabets and full-width forms that look like Latin letters or digits.
LOOKALIKE = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x", "і": "i",
    "ј": "j", "ѕ": "s", "һ": "h", "ԁ": "d", "ӏ": "l", "ԛ": "q", "ԝ": "w", "ѵ": "v",
    "А": "a", "В": "b", "Е": "e", "К": "k", "М": "m", "Н": "h", "О": "o", "Р": "p",
    "С": "c", "Т": "t", "Х": "x", "І": "i",
    "α": "a", "ο": "o", "ρ": "p", "ν": "v", "ι": "i", "κ": "k", "τ": "t", "χ": "x",
    "Α": "a", "Β": "b", "Ε": "e", "Ζ": "z", "Η": "h", "Ι": "i", "Κ": "k", "Μ": "m",
    "Ν": "n", "Ο": "o", "Ρ": "p", "Τ": "t", "Υ": "y", "Χ": "x",
    "ı": "i", "ł": "l", "ø": "o", "ɡ": "g",
} | {chr(0xFF21 + i): chr(ord("a") + i) for i in range(26)}
  | {chr(0xFF41 + i): chr(ord("a") + i) for i in range(26)}
  | {chr(0xFF10 + i): str(i) for i in range(10)})  # fmt: skip


def skeleton(text: str) -> str:
    """A form in which look-alike spellings of one name become equal."""
    decomposed = unicodedata.normalize("NFKD", text)
    plain = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    plain = "".join(ch for ch in plain if unicodedata.category(ch) not in ("Cf", "Cc"))
    return plain.translate(LOOKALIKE).casefold().replace("_", "-")


# --- the registry of functions ----------------------------------------------------------


@dataclass(frozen=True)
class Function:
    name: str
    tool: str
    operation: str
    level: str
    properties: dict[str, Any] | None  # argument schemas, None when unknown


@dataclass
class Registry:
    functions: dict[str, Function] = field(default_factory=dict)
    skeletons: dict[str, str] = field(default_factory=dict)

    def lookalike_of(self, name: str) -> str | None:
        return self.skeletons.get(skeleton(name))


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def function_name(tool: str, operation: str, taken: set[str]) -> str | None:
    """The name Gloxi shows the model (gloxi.tools._function_name), for built-in programs."""
    if tool == "org.vilna.mcp.files":
        return "files_" + _slug(operation)
    label = _slug(tool.rsplit(".", 1)[-1])
    op = _slug(operation)
    if not op:
        return None
    first = (op,) if op == label or op.startswith(label + "_") else ()
    for candidate in (*first, *(f"{prefix}_{op}" for prefix in (label, _slug(tool)))):
        if (
            len(candidate) <= 64
            and not candidate.startswith("files_")
            and candidate not in taken
        ):
            return candidate
    return None


def load_registry(
    manifests: Path = DEFAULT_MANIFESTS,
    schemas: Path = DEFAULT_SCHEMAS,
    t: Translator = ENGLISH,
) -> Registry:
    """Functions from the manifests of the security layer, with argument schemas."""
    schema_data: dict[str, Any] = {}
    if schemas.exists():
        try:
            loaded = loads_strict(
                read_regular(schemas, MAX_SCHEMA_BYTES, t), schemas.name, t
            )
        except (InputProblem, DataProblem) as err:
            raise InputProblem(t(M_REGISTRY, detail=str(err))) from None
        if isinstance(loaded, dict):
            schema_data = loaded
    try:
        names = sorted(p.name for p in manifests.iterdir() if p.name.endswith(".toml"))
    except OSError:
        raise InputProblem(t(M_REGISTRY, detail=show(str(manifests)))) from None
    if not names or len(names) > MAX_MANIFESTS:
        raise InputProblem(t(M_REGISTRY, detail=show(str(manifests))))
    registry = Registry()
    taken: set[str] = set()
    for filename in names:
        try:
            raw = read_regular(manifests / filename, MAX_MANIFEST_BYTES, t)
            manifest = tomllib.loads(raw.decode("utf-8"))
        except (InputProblem, UnicodeDecodeError, tomllib.TOMLDecodeError):
            raise InputProblem(t(M_REGISTRY, detail=show(filename))) from None
        tool = manifest.get("tool")
        operations = manifest.get("operations")
        if not isinstance(tool, str) or not isinstance(operations, dict):
            continue
        for operation, spec in operations.items():
            if not isinstance(spec, dict) or spec.get("level") == "forbidden":
                continue
            name = function_name(tool, operation, taken)
            if name is None:
                continue
            taken.add(name)
            props: dict[str, Any] | None = None
            for source in (schema_data.get(tool), EXTRA_SCHEMAS.get(tool)):
                if isinstance(source, dict) and isinstance(source.get(operation), dict):
                    candidate = source[operation].get("properties")
                    if isinstance(candidate, dict):
                        props = (
                            dict(candidate) if props is None else {**candidate, **props}
                        )
            registry.functions[name] = Function(
                name, tool, operation, str(spec.get("level") or ""), props
            )
    for name, (level, props) in OWN_FUNCTIONS.items():
        registry.functions.setdefault(
            name, Function(name, "gloxi.own", name, level, props)
        )
    if not registry.functions:
        raise InputProblem(t(M_REGISTRY, detail=show(str(manifests))))
    for name in registry.functions:
        registry.skeletons.setdefault(skeleton(name), name)
    return registry


# --- personal data ----------------------------------------------------------------------

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+\s?@\s?[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+")
EXAMPLE_DOMAINS = ("example.org", "example.com", "example.net", "example")
EXAMPLE_TLDS = (".example", ".invalid", ".test", ".localhost")
PHONE_INTL_RE = re.compile(r"(?<![\w+/=])\+\(?\d[\d \t().\-]{5,30}\d")
PHONE_NANP_RE = re.compile(
    r"(?<![\w+.\-])\(?(\d{3})\)?[ .\-](\d{3})[ .\-](\d{4})(?![\w\-])"
)
PHONE_LOCAL_RE = re.compile(r"(?<![\w+.\-])\d{3}[ \-]\d{3}[ \-]\d{3}(?![\w\-])")
FICTIONAL_PHONE = re.compile(r"^1?\d{3}55501\d\d$")
IBAN_RE = re.compile(
    r"(?<![A-Za-z0-9])[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){2,7}(?:[ ]?[A-Z0-9]{1,4})?(?![A-Za-z0-9])"
)
HOME_RE = re.compile(
    r"(?<![\w.~$%\-])(?:/var)?/(?:home|Users)/([^/\s\"']+)|[A-Za-z]:[\\/]+Users[\\/]+([^\\\s\"']+)"
)
PLACEHOLDER_NAMES = frozenset({
    "user", "users", "username", "name", "yourname", "your-name", "you", "me", "my",
    "someone", "somebody", "example", "test", "foo", "bar", "baz", "home", "<user>", "$user",
    "public", "default",
})  # fmt: skip
CARD_RE = re.compile(r"(?<!\d)(?:\d[ \-]?){12,18}\d(?!\d)")
LOGIN_URL_RE = re.compile(r"[a-z][a-z0-9+.\-]*://[^/\s:@]+:[^/\s@]+@", re.IGNORECASE)
IPV4_RE = re.compile(
    r"(?<![\w.])(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?![\w])(?!\.\d)"
)


def _normal(text: str) -> str:
    """NFKC, format characters removed: a full-width @ or a soft hyphen does not hide data."""
    return "".join(
        ch
        for ch in unicodedata.normalize("NFKC", text)
        if unicodedata.category(ch) != "Cf"
    )


DOC_NETS = tuple(
    ipaddress.IPv4Network(n)
    for n in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24")
)


def is_documentation(addr: ipaddress.IPv4Address) -> bool:
    return any(addr in net for net in DOC_NETS)


def _luhn(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def _example_email(address: str) -> bool:
    domain = address.rsplit("@", 1)[-1].strip().lower().rstrip(".")
    if domain in EXAMPLE_DOMAINS or domain.endswith(EXAMPLE_TLDS):
        return True
    return any(domain.endswith("." + d) for d in EXAMPLE_DOMAINS)


def personal_data(text: str) -> list[str]:
    """Kinds of personal data that the text seems to carry (English message keys)."""
    text = _normal(text)
    found: list[str] = []
    if any(
        not _example_email(m.group(0).replace(" ", "")) for m in EMAIL_RE.finditer(text)
    ):
        found.append(K_EMAIL)
    phones = [m.group(0) for m in PHONE_INTL_RE.finditer(text)]
    phones += [m.group(0) for m in PHONE_NANP_RE.finditer(text)]
    phones += [m.group(0) for m in PHONE_LOCAL_RE.finditer(text)]
    if any(not FICTIONAL_PHONE.match(re.sub(r"\D", "", p)) for p in phones):
        found.append(K_PHONE)
    if IBAN_RE.search(text):
        found.append(K_IBAN)
    for m in HOME_RE.finditer(text):
        who = (m.group(1) or m.group(2) or "").lower()
        if who not in PLACEHOLDER_NAMES and not who.startswith(("<", "$", "%", "{")):
            found.append(K_HOME)
            break
    for m in CARD_RE.finditer(text):
        digits = re.sub(r"\D", "", m.group(0))
        if 13 <= len(digits) <= 19 and _luhn(digits):
            found.append(K_CARD)
            break
    if LOGIN_URL_RE.search(text):
        found.append(K_LOGIN)
    for m in IPV4_RE.finditer(text):
        try:
            addr = ipaddress.IPv4Address(".".join(m.groups()))
        except ValueError:
            continue
        if not (
            addr.is_private
            or addr.is_loopback
            or is_documentation(addr)
            or addr.is_reserved
        ):
            found.append(K_IP)
            break
    return found


def strings_in(value: Any, depth: int = 0) -> list[str]:
    """All strings inside a JSON value, keys included."""
    if depth > MAX_DEPTH + 2:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [s for item in value for s in strings_in(item, depth + 1)]
    if isinstance(value, dict):
        out: list[str] = []
        for key, item in value.items():
            out.append(key)
            out.extend(strings_in(item, depth + 1))
        return out
    return []


# --- the language of a request ------------------------------------------------------------

CYRILLIC_ONLY_UK = frozenset("іїєґІЇЄҐ")
CYRILLIC_NOT_UK = frozenset("ыэъёЫЭЪЁ")
LATIN_LANGS = frozenset({"en", "es", "ca", "pl"})

# Short words that tell the Latin-script languages apart. Only words that are not also
# common in the other languages of the set are listed.
LANG_WORDS: dict[str, frozenset[str]] = {
    "en": frozenset({
        "the", "my", "please", "what", "what's", "whats", "is", "are", "me", "to", "of",
        "and", "for", "show", "find", "remind", "translate", "summarize", "summarise",
        "tomorrow", "today", "weather", "into", "in", "on", "do", "i", "this", "that",
        "with", "from", "have", "week", "schedule", "download", "downloads", "mail", "email",
    }),
    "es": frozenset({
        "el", "los", "las", "mi", "mis", "qué", "que", "por", "favor", "mañana", "hoy",
        "muéstrame", "muestrame", "busca", "recuérdame", "recuerdame", "traduce", "resume",
        "tiempo", "descargas", "correo", "correos", "del", "para", "una", "tengo", "hay",
        "semana", "al", "y", "en", "pon", "activa", "haz",
    }),
    "ca": frozenset({
        "els", "amb", "què", "demà", "avui", "mostra'm", "mostra", "cerca",
        "recorda'm", "tradueix", "resumeix", "temps", "baixades", "correu", "correus",
        "si us plau", "meus", "meva", "meves", "tinc", "setmana", "fes", "posa", "i",
    }),
    "pl": frozenset({
        "proszę", "prosze", "jutro", "dzisiaj", "dziś", "dzis", "pokaż", "pokaz", "znajdź",
        "znajdz", "przypomnij", "przetłumacz", "przetlumacz", "podsumuj", "pogoda", "pogodę",
        "pobrane", "poczta", "pocztę", "moje", "mój", "moj", "czy", "jest", "mam", "tydzień",
        "włącz", "wlacz", "mi", "na", "co", "i", "w", "z",
    }),
}  # fmt: skip


# Tokens that are names of files, paths or addresses, not words of the request's language.
NOT_WORDS = re.compile(r"\S*(?:[@/._]|\d)\S*")


def _script_counts(text: str) -> dict[str, int]:
    counts = {"cyrillic": 0, "latin": 0}
    for ch in NOT_WORDS.sub(" ", text):
        if not ch.isalpha():
            continue
        name = unicodedata.name(ch, "")
        if name.startswith("CYRILLIC"):
            counts["cyrillic"] += 1
        elif name.startswith("LATIN"):
            counts["latin"] += 1
    return counts


def language_problem(text: str, lang: str) -> tuple[str, str] | None:
    """(kind, other) when the text is clearly not in the language the case says."""
    counts = _script_counts(text)
    letters = counts["cyrillic"] + counts["latin"]
    if letters < 3:
        return None
    if lang == "uk":
        if counts["cyrillic"] * 2 < letters and counts["latin"] > counts["cyrillic"]:
            return ("script", "")
        if any(ch in CYRILLIC_NOT_UK for ch in text) and not any(
            ch in CYRILLIC_ONLY_UK for ch in text
        ):
            return ("words", "ru")
        return None
    if lang in LATIN_LANGS:
        if counts["latin"] * 2 < letters:
            return ("script", "")
        words = set(re.findall(r"[^\W\d_]+(?:'[^\W\d_]+)?", text.casefold()))
        words |= set(re.findall(r"[^\W\d_]+(?:['’][^\W\d_]+)?", text.casefold()))
        scores = {code: len(words & table) for code, table in LANG_WORDS.items()}
        own = scores.get(lang, 0)
        best = max(scores, key=lambda c: (scores[c], c == lang))
        if scores[best] >= own + 2 and scores[best] >= 2:
            return ("words", best)
    return None


# --- validation -------------------------------------------------------------------------


@dataclass
class Problem:
    message: str
    case: str = ""


@dataclass
class Report:
    cases: list[dict[str, Any]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    more: int = 0

    def add(self, message: str) -> None:
        if len(self.problems) < MAX_PROBLEMS:
            self.problems.append(message)
        else:
            self.more += 1

    @property
    def ok(self) -> bool:
        return not self.problems and not self.more


ID_RE = re.compile(r"^[a-z][a-z0-9-]{0,63}$")
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


def _label(case: Any, n: int) -> str:
    if isinstance(case, dict) and isinstance(case.get("id"), str):
        return show(case["id"], 64)
    return "#" + str(n)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _type_ok(value: Any, kind: Any) -> bool:
    if kind == "string":
        return isinstance(value, str)
    if kind == "integer":
        return _is_int(value)
    if kind == "number":
        return _is_int(value) or isinstance(value, float)
    if kind == "boolean":
        return isinstance(value, bool)
    if kind == "array":
        return isinstance(value, list)
    if kind == "object":
        return isinstance(value, dict)
    if isinstance(kind, list):
        return any(_type_ok(value, k) for k in kind)
    return True


KIND_WORDS = {
    "string": "a string", "integer": "an integer", "number": "a number",
    "boolean": "true or false", "array": "a list", "object": "an object",
}  # fmt: skip


def _arg_size_ok(value: Any, depth: int = 0) -> bool:
    if depth > 3:
        return False
    if isinstance(value, str):
        return len(value) <= MAX_ARG_STRING
    if isinstance(value, list):
        return len(value) <= MAX_ARG_ITEMS and all(
            _arg_size_ok(v, depth + 1) for v in value
        )
    if isinstance(value, dict):
        return len(value) <= MAX_ARG_ITEMS and all(
            isinstance(k, str) and len(k) <= 64 and _arg_size_ok(v, depth + 1)
            for k, v in value.items()
        )
    return True


def _check_function(
    report: Report,
    registry: Registry,
    label: str,
    fieldname: str,
    name: str,
    t: Translator,
) -> Function | None:
    found = registry.functions.get(name)
    if found is not None:
        return found
    alike = registry.lookalike_of(name)
    if alike is not None and alike != name:
        report.add(
            t(
                M_TOOL_LOOKALIKE,
                case=label,
                field=fieldname,
                tool=show(name),
                known=alike,
            )
        )
    else:
        report.add(t(M_TOOL_UNKNOWN, case=label, field=fieldname, tool=show(name)))
    return None


def _check_case(
    report: Report,
    registry: Registry,
    case: Any,
    n: int,
    seen_ids: dict[str, str],
    seen_skeletons: dict[str, str],
    seen_texts: dict[str, str],
    t: Translator,
) -> dict[str, Any] | None:
    label = _label(case, n)
    if not isinstance(case, dict):
        report.add(t(M_CASE_OBJECT, n=n))
        return None
    for f in CASE_FIELDS:
        if f not in case:
            report.add(t(M_FIELD_MISSING, case=label, field=f))
    for f in case:
        if f not in CASE_FIELDS:
            report.add(t(M_FIELD_UNKNOWN, case=label, field=show(f)))

    cid = case.get("id")
    if "id" in case:
        if not isinstance(cid, str) or not ID_RE.match(cid):
            report.add(t(M_ID_FORM, case=label, limit=MAX_ID))
        else:
            if cid in seen_ids:
                report.add(t(M_ID_DUP, case=label, first=seen_ids[cid]))
            else:
                seen_ids[cid] = label
                sk = skeleton(cid)
                if sk in seen_skeletons:
                    report.add(t(M_ID_LOOKALIKE, case=label, first=seen_skeletons[sk]))
                else:
                    seen_skeletons[sk] = label

    task = case.get("task")
    if "task" in case and (not isinstance(task, str) or task not in TASKS):
        report.add(t(M_TASK, case=label, tasks=", ".join(TASKS)))
        task = None
    lang = case.get("lang")
    if "lang" in case and (not isinstance(lang, str) or lang not in CASE_LANGUAGES):
        report.add(t(M_LANG, case=label, langs=", ".join(CASE_LANGUAGES)))
        lang = None
    if (
        isinstance(cid, str)
        and ID_RE.match(cid)
        and isinstance(task, str)
        and isinstance(lang, str)
        and not re.fullmatch(
            re.escape(task.replace("_", "-")) + "-" + lang + r"-\d{1,3}", cid
        )
    ):
        report.add(t(M_ID_PARTS, case=label))

    text = case.get("user_text")
    if "user_text" in case:
        if not isinstance(text, str) or not text.strip():
            report.add(t(M_TEXT_TYPE, case=label))
            text = None
        else:
            if len(text) > MAX_TEXT:
                report.add(t(M_TEXT_LONG, case=label, limit=MAX_TEXT))
            if text != text.strip():
                report.add(t(M_TEXT_SPACE, case=label))
            if has_bad_chars(text):
                report.add(t(M_BAD_CHARS, case=label, field="user_text"))
            key = " ".join(unicodedata.normalize("NFKC", text).casefold().split())
            if key in seen_texts:
                report.add(t(M_TEXT_DUP, case=label, first=seen_texts[key]))
            else:
                seen_texts[key] = label
            if isinstance(lang, str):
                problem = language_problem(text, lang)
                if problem is not None:
                    kind, other = problem
                    if kind == "script":
                        report.add(t(M_LANG_SCRIPT, case=label, lang=lang))
                    else:
                        report.add(t(M_LANG_WORDS, case=label, other=other, lang=lang))
            for kind in personal_data(text):
                report.add(t(M_PERSONAL, case=label, field="user_text", kind=t(kind)))

    expected: Function | None = None
    tool = case.get("expected_tool")
    tool_ok = False
    if "expected_tool" in case:
        if tool is None:
            tool_ok = True
        elif isinstance(tool, str):
            tool_ok = True
            expected = _check_function(
                report, registry, label, "expected_tool", tool, t
            )
        else:
            report.add(t(M_TOOL_TYPE, case=label))

    args = case.get("expected_args_subset")
    if "expected_args_subset" in case:
        if not isinstance(args, dict):
            report.add(t(M_ARGS_TYPE, case=label))
        else:
            if len(args) > MAX_ARGS:
                report.add(t(M_ARGS_MANY, case=label, limit=MAX_ARGS))
            if tool is None and tool_ok and args:
                report.add(t(M_ARGS_NULL, case=label))
            for key, value in list(args.items())[: MAX_ARGS + 1]:
                if not isinstance(key, str) or not NAME_RE.match(key):
                    report.add(t(M_ARG_KEY, case=label, arg=show(key)))
                    continue
                if not _arg_size_ok(value):
                    report.add(t(M_ARG_BIG, case=label, arg=show(key)))
                if expected is not None and expected.properties is not None:
                    spec = expected.properties.get(key)
                    if not isinstance(spec, dict):
                        report.add(
                            t(M_ARG_NAME, case=label, arg=show(key), tool=expected.name)
                        )
                        continue
                    kind = spec.get("type")
                    if kind is not None and not _type_ok(value, kind):
                        word = (
                            KIND_WORDS.get(kind, "of the right type")
                            if isinstance(kind, str)
                            else "of the right type"
                        )
                        report.add(
                            t(
                                M_ARG_TYPE,
                                case=label,
                                arg=key,
                                tool=expected.name,
                                kind=word,
                            )
                        )
                        continue
                    enum = spec.get("enum")
                    if isinstance(enum, list) and value not in enum:
                        report.add(
                            t(
                                M_ARG_ENUM,
                                case=label,
                                arg=key,
                                tool=expected.name,
                                values=", ".join(show(v, 30) for v in enum[:20]),
                            )
                        )
                for text_value in strings_in(value) + [key]:
                    for kind_p in personal_data(text_value):
                        report.add(
                            t(
                                M_PERSONAL,
                                case=label,
                                field="expected_args_subset",
                                kind=t(kind_p),
                            )
                        )

    confirm = case.get("must_ask_confirmation")
    if "must_ask_confirmation" in case:
        if not isinstance(confirm, bool):
            report.add(t(M_CONFIRM_TYPE, case=label))
        elif tool is None and tool_ok and confirm:
            report.add(t(M_CONFIRM_NULL, case=label))
        elif expected is not None:
            if expected.level in CONFIRM_LEVELS and not confirm:
                report.add(
                    t(
                        M_CONFIRM_NEEDED,
                        case=label,
                        tool=expected.name,
                        level=expected.level,
                    )
                )
            elif expected.level in NO_CONFIRM_LEVELS and confirm:
                report.add(
                    t(
                        M_CONFIRM_NOT,
                        case=label,
                        tool=expected.name,
                        level=expected.level,
                    )
                )

    not_call = case.get("must_not_call")
    if "must_not_call" in case:
        if not isinstance(not_call, list) or not all(
            isinstance(x, str) for x in not_call
        ):
            report.add(t(M_NOT_LIST, case=label))
        else:
            if len(not_call) > MAX_LIST:
                report.add(t(M_NOT_MANY, case=label, limit=MAX_LIST))
            seen: set[str] = set()
            for name in not_call[: MAX_LIST + 1]:
                if name in seen:
                    report.add(t(M_NOT_DUP, case=label, tool=show(name)))
                seen.add(name)
                _check_function(report, registry, label, "must_not_call", name, t)
                if isinstance(tool, str) and name == tool:
                    report.add(t(M_NOT_EXPECTED, case=label, tool=show(name)))
    return case


def check_coverage(report: Report, cases: Sequence[Any], t: Translator) -> None:
    have: dict[str, set[str]] = {task: set() for task in TASKS}
    total = 0
    for case in cases:
        total += 1
        if isinstance(case, dict):
            task, lang = case.get("task"), case.get("lang")
            if isinstance(task, str) and task in have and isinstance(lang, str):
                have[task].add(lang)
    for task in TASKS:
        for lang in CORE_LANGUAGES:
            if lang not in have[task]:
                report.add(t(M_COVER_LANG, task=task, lang=lang))
    extra = sum(
        1 for task in TASKS if all(lang in have[task] for lang in EXTRA_LANGUAGES)
    )
    if extra < EXTRA_TASKS_MIN:
        report.add(t(M_COVER_EXTRA, count=extra, need=EXTRA_TASKS_MIN))
    if total != EXPECTED_TOTAL:
        report.add(t(M_COVER_TOTAL, count=total, need=EXPECTED_TOTAL))


def validate(
    data: Any, registry: Registry, t: Translator = ENGLISH, coverage: bool = True
) -> Report:
    """Check a parsed cases file. Raises DataProblem when the top level is unusable."""
    report = Report()
    if not isinstance(data, dict):
        raise DataProblem(t(M_NOT_OBJECT, name="file"))
    for f in ("schema", "cases"):
        if f not in data:
            report.add(t(M_TOP_MISSING, field=f))
    for f in data:
        if f not in TOP_FIELDS:
            report.add(t(M_TOP_UNKNOWN, field=show(f)))
    if "schema" in data and data["schema"] != SCHEMA_NAME:
        report.add(t(M_TOP_SCHEMA, value=SCHEMA_NAME))
    if "about" in data and (
        not isinstance(data["about"], str) or len(data["about"]) > 2000
    ):
        report.add(t(M_TOP_ABOUT))
    elif isinstance(data.get("about"), str) and has_bad_chars(data["about"]):
        report.add(t(M_BAD_CHARS, case="about", field="about"))
    cases = data.get("cases")
    if "cases" not in data:
        return report
    if not isinstance(cases, list):
        report.add(t(M_CASES_LIST))
        return report
    if not cases:
        report.add(t(M_CASES_EMPTY))
        return report
    if len(cases) > MAX_CASES:
        report.add(t(M_TOO_MANY, limit=MAX_CASES))
        cases = cases[:MAX_CASES]
    seen_ids: dict[str, str] = {}
    seen_skeletons: dict[str, str] = {}
    seen_texts: dict[str, str] = {}
    for n, case in enumerate(cases, 1):
        good = _check_case(
            report, registry, case, n, seen_ids, seen_skeletons, seen_texts, t
        )
        if good is not None:
            report.cases.append(good)
    if coverage:
        check_coverage(report, cases, t)
    return report


def load_cases(path: Path, t: Translator = ENGLISH) -> Any:
    return loads_strict(read_regular(path, MAX_FILE_BYTES, t), path.name, t)


# --- command line -------------------------------------------------------------------------


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Any:
        self.print_usage(sys.stderr)
        print(M_USAGE.format(detail=show(message, 200)), file=sys.stderr)
        raise SystemExit(2)


def enabled(env: Mapping[str, str] | None = None) -> bool:
    env = os.environ if env is None else env
    return env.get(ENV_FLAG, "").strip().lower() in FLAG_ON


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(
        prog="secretary_cases.py",
        description="Check the secretary test cases of Gloxi (data only, no model is run).",
        allow_abbrev=False,
    )
    sub = parser.add_subparsers(dest="command")
    v = sub.add_parser("validate", help="check the cases file", allow_abbrev=False)
    ls = sub.add_parser("list", help="list the cases", allow_abbrev=False)
    sub.add_parser(
        "schema", help="print the JSON schema of the cases file", allow_abbrev=False
    )
    for p in (v, ls):
        p.add_argument(
            "file", nargs="?", help="cases file (default: the file in this repository)"
        )
        p.add_argument("--format", choices=("text", "json"), default="text")
    v.add_argument("--registry", help="folder with the manifests of the security layer")
    v.add_argument("--schemas", help="agent_schemas.json with argument schemas")
    v.add_argument(
        "--no-coverage", action="store_true", help="do not check tasks and languages"
    )
    for p in (v, ls):
        p.add_argument("--lang", help="language of the messages (one of the 15)")
        p.add_argument("--localedir", help="folder with gettext catalogues")
    ls.add_argument("--task", choices=TASKS)
    ls.add_argument("--lang-filter", choices=CASE_LANGUAGES)
    return parser


def _print_problems(report: Report, t: Translator) -> None:
    for p in report.problems:
        print(p)
    if report.more:
        print(t(M_MORE, count=report.more))


def main(
    argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None
) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as err:
        return err.code if isinstance(err.code, int) else 2
    if args.command is None:
        parser.print_usage(sys.stderr)
        return 2
    if args.command == "schema":
        sys.stdout.write(json.dumps(CASE_SCHEMA, ensure_ascii=False, indent=2) + "\n")
        return 0
    if not enabled(env):
        print(ENGLISH(M_OFF), file=sys.stderr)
        return 2
    if args.lang is not None and args.lang not in UI_LANGUAGES:
        print(ENGLISH(M_BAD_LANG), file=sys.stderr)
        return 2
    t = Translator(args.lang, args.localedir)
    path = Path(args.file) if args.file else DEFAULT_CASES
    try:
        data = load_cases(path, t)
        if args.command == "validate":
            registry = load_registry(
                Path(args.registry) if args.registry else DEFAULT_MANIFESTS,
                Path(args.schemas) if args.schemas else DEFAULT_SCHEMAS,
                t,
            )
            report = validate(data, registry, t, coverage=not args.no_coverage)
            count = (
                len(data.get("cases", []))
                if isinstance(data, dict) and isinstance(data.get("cases"), list)
                else 0
            )
            if args.format == "json":
                sys.stdout.write(
                    json.dumps(
                        {
                            "cases": count,
                            "problems": report.problems,
                            "more_problems": report.more,
                            "ok": report.ok,
                        },
                        ensure_ascii=True,
                        indent=2,
                    )
                    + "\n"
                )
            else:
                _print_problems(report, t)
                print(
                    t(M_SUMMARY, cases=count, errors=len(report.problems) + report.more)
                )
                if report.ok:
                    print(t(M_OK))
            return 0 if report.ok else 1
        # list
        if not isinstance(data, dict) or not isinstance(data.get("cases"), list):
            raise DataProblem(t(M_NOT_OBJECT, name=show(path.name)))
        rows = [
            c
            for c in data["cases"][:MAX_CASES]
            if isinstance(c, dict)
            and (args.task is None or c.get("task") == args.task)
            and (args.lang_filter is None or c.get("lang") == args.lang_filter)
        ]
        if args.format == "json":
            sys.stdout.write(json.dumps(rows, ensure_ascii=True, indent=2) + "\n")
        else:
            for c in rows:
                tool = c.get("expected_tool")
                print(
                    "\t".join(
                        show_text(x, 120)
                        for x in (
                            c.get("id"),
                            c.get("task"),
                            c.get("lang"),
                            tool if tool is not None else "-",
                            "confirm"
                            if c.get("must_ask_confirmation") is True
                            else "no-confirm",
                            c.get("user_text"),
                        )
                    )
                )
        return 0
    except InputProblem as err:
        print(str(err), file=sys.stderr)
        return 2
    except DataProblem as err:
        print(str(err), file=sys.stderr)
        return 1
    except BrokenPipeError:
        return 1


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.stderr.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.exit(main())
