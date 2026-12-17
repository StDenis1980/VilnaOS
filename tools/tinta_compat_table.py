#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Public table of how the Tinta apps read and write document formats (uk, en, es draft).

The tool does not open any document and runs no Tinta app. It only reads the JSON
results that format checks have already written, one result per file (or a list of
results, or an object with a "results" list), and makes a public table in Markdown
and in JSON for the site.

A result record (RESULT_SCHEMA below, JSON Schema draft 2020-12):

    format         docx | xlsx | pptx | odt | ods | odp
    feature        what was checked, for example "tables with merged cells"
    tinta_version  the version of the Tinta app that was checked
    result         pass | partial | fail (anything else is shown as "not checked")
    note           optional: a short note, shown escaped
    date           YYYY-MM-DD, the day of the check

Honesty rules:

* rows are (format, feature). Partial and fail results are never hidden: every
  row that has a result is in the table, and a row without a usable result says
  "not checked";
* the newest dated result of a row is shown, with its date. Results of the same
  day that disagree are a conflict: the cell shows the worst of them, never the
  best, and the check exits 1;
* every row has a date (the day of the result shown; a row that was not checked
  shows the day of the table);
* a result older than 90 days is marked stale;
* a result dated after today is a problem (exit 1). It never replaces an older
  result; only when a row has nothing else is it shown, marked;
* notes and features are untrusted text: they are escaped for Markdown, and a
  note or feature with marketing words or with the name of another product makes
  the check exit 1 and is left out of (or replaced in) the public text;
* the headings name formats by their file extensions (.docx, ...) only.

The public table is written in Ukrainian and English; Spanish is a draft. The
messages of the command line are English gettext keys and can be translated into
the 15 languages of Vilna.

The tool is switched off unless VILNA_TINTA_COMPAT_TABLE=1 is set (--help and
"schema" work anyway). Nothing is run, nothing is read from the network, and
nothing is written except new files in --out-dir or a new --output file.

Run: python3 tools/tinta_compat_table.py COMMAND ...
  schema                                   print the JSON schema of a result file
  validate PATH [--today D]                check the result files
  table PATH [--format markdown|json] [--lang uk|en|es|all] [--today D] [--output FILE]
  publish PATH --out-dir DIR [--today D]   write table-uk.md, table-en.md, table-es.md,
                                           table-uk.json, table-en.json, table-es.json
PATH is one result file or a directory of *.json result files.
Exit code: 0 all good, 1 problems found (invalid input, conflict, future date,
marketing words, product names), 2 wrong call or switched off.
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
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True

__all__ = [
    "RESULT_SCHEMA",
    "validate_record",
    "load_path",
    "build_table",
    "render_markdown",
    "render_json",
    "main",
]

DOMAIN = "vilna-tinta-compat-table"
ENV_FLAG = "VILNA_TINTA_COMPAT_TABLE"
FLAG_ON = ("1", "true", "yes", "on")

LANGUAGES = (
    "uk", "en", "es", "pl", "de", "fr", "it", "ro",
    "cs", "lt", "ca", "ca@valencia", "gl", "eu", "pt",
)  # fmt: skip

# Languages of the public table. Spanish is a draft (not reviewed by a native speaker).
TABLE_LANGUAGES = ("uk", "en", "es")
DRAFT_LANGUAGES = ("es",)

# --- limits (the input is untrusted) ----------------------------------------------------

MAX_FILE_BYTES = 1024 * 1024  # one result file
MAX_TOTAL_BYTES = 32 * 1024 * 1024  # all result files together
MAX_ENTRIES = 10_000  # names in one directory
MAX_RECORDS = 50_000  # results together
MAX_PER_FILE = 5_000  # results in one file
MAX_DEPTH = 8  # nesting of JSON containers; a result file needs 3
MAX_NAME_BYTES = 255  # a file name
MAX_PROBLEMS = 200  # problems listed; more are counted only
MAX_ROWS = 5_000  # rows of the public table
MAX_FEATURE = 80
MAX_VERSION = 40
MAX_NOTE = 300

STALE_DAYS = 90

FORMATS = ("docx", "xlsx", "pptx", "odt", "ods", "odp")
RESULTS = ("pass", "partial", "fail")
RANK = {"pass": 3, "partial": 2, "fail": 1, "not_checked": 0}
NOT_CHECKED = "not_checked"

# --- the public text of the table, in uk, en and a Spanish draft --------------------------

TEXT: dict[str, dict[str, str]] = {
    "en": {
        "title": "Document format compatibility of Tinta",
        "intro": "Results of format checks of the Tinta apps, by file format.",
        "generated": "Table date: {date}.",
        "format": "Format",
        "feature": "Feature",
        "result": "Result",
        "version": "Tinta version",
        "date": "Date",
        "note": "Note",
        "pass": "pass",
        "partial": "partial",
        "fail": "fail",
        "not_checked": "not checked",
        "legend": "Legend: * stale (older than {days} days), ! conflicting results "
        "(the worst is shown), ? dated in the future.",
        "none": "No results yet.",
        "draft": "",
        "left_out": "note left out",
        "replaced": "feature not shown",
    },
    "uk": {
        "title": "Сумісність Tinta з форматами документів",
        "intro": "Результати перевірок форматів у програмах Tinta, за форматом файлу.",
        "generated": "Дата таблиці: {date}.",
        "format": "Формат",
        "feature": "Функція",
        "result": "Результат",
        "version": "Версія Tinta",
        "date": "Дата",
        "note": "Примітка",
        "pass": "проходить",
        "partial": "частково",
        "fail": "не проходить",
        "not_checked": "не перевірено",
        "legend": "Позначки: * застаріло (понад {days} днів), ! суперечливі результати "
        "(показано найгірший), ? дата в майбутньому.",
        "none": "Результатів поки немає.",
        "draft": "",
        "left_out": "примітку не показано",
        "replaced": "функцію не показано",
    },
    "es": {
        "title": "Compatibilidad de Tinta con los formatos de documento",
        "intro": "Resultados de las pruebas de formato de las aplicaciones Tinta, por formato "
        "de archivo.",
        "generated": "Fecha de la tabla: {date}.",
        "format": "Formato",
        "feature": "Función",
        "result": "Resultado",
        "version": "Versión de Tinta",
        "date": "Fecha",
        "note": "Nota",
        "pass": "correcto",
        "partial": "parcial",
        "fail": "falla",
        "not_checked": "sin comprobar",
        "legend": "Leyenda: * antiguo (más de {days} días), ! resultados contradictorios "
        "(se muestra el peor), ? fecha futura.",
        "none": "Todavía no hay resultados.",
        "draft": "Borrador: traducción al español sin revisar.",
        "left_out": "nota omitida",
        "replaced": "función no mostrada",
    },
}

# Words that a public compatibility table does not use about itself. Compared on a
# folded form, as whole words or word starts (marked with *).
MARKETING_WORDS = (
    "best",
    "perfect",
    "perfectly",
    "seamless",
    "seamlessly",
    "amazing",
    "awesome",
    "ultimate",
    "revolutionary",
    "unbeatable",
    "leading",
    "superior",
    "excellent",
    "flawless",
    "incredible",
    "premium",
    "effortless",
    "effortlessly",
    "guaranteed",
    "outstanding",
    "world-class",
    "world class",
    "state-of-the-art",
    "state of the art",
    "100%",
    "fully compatible",
    "complete compatibility",
    "industry-leading",
    "найкращ*",
    "ідеальн*",
    "бездоганн*",
    "безшовн*",
    "революційн*",
    "чудов*",
    "відмінн*",
    "гарантован*",
    "неперевершен*",
    "повністю сумісн*",
    "mejor",
    "perfectamente",
    "increíble",
    "excelente",
    "impecable",
    "revolucionario",
    "garantizado",
    "totalmente compatible",
)

# Names of other products. Compared as whole words on a folded form.
PRODUCT_NAMES = (
    "microsoft",
    "ms office",
    "office 365",
    "microsoft 365",
    "word",
    "excel",
    "powerpoint",
    "libreoffice",
    "openoffice",
    "open office",
    "google docs",
    "google sheets",
    "google slides",
    "onlyoffice",
    "wps",
    "softmaker",
    "freeoffice",
    "pages",
    "numbers",
    "keynote",
    "abiword",
    "calligra",
    "collabora",
    "hancom",
    "wordperfect",
    "lotus",
)

# --- messages of the command line (English gettext keys) -----------------------------------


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

M_OFF = N_("The Tinta format table is switched off. Set VILNA_TINTA_COMPAT_TABLE=1 to use it.")
M_NOT_FOUND = N_("not a file or a directory: {path}")
M_LINK = N_("{name}: a symbolic link is not read")
M_DIR_LINK = N_("the directory is a symbolic link: {path}")
M_NOT_REGULAR = N_("{name}: not a regular file")
M_TOO_MANY_ENTRIES = N_("the directory has more than {limit} names")
M_TOO_MANY_RECORDS = N_("more than {limit} results")
M_TOTAL_BIG = N_("the result files are larger than {limit} bytes together")
M_BAD_NAME = N_("{name}: the file name is not a plain name")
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
M_BAD_FORMAT = N_("'format' must be one of docx, xlsx, pptx, odt, ods, odp")
M_LOOKALIKE_FORMAT = N_("'format' looks like {known} but is written with other characters")
M_UNKNOWN_RESULT = N_("'result' is not pass, partial or fail: shown as not checked")
M_BAD_DATE = N_("'date' must be a real day written as YYYY-MM-DD")
M_FUTURE = N_("the date {date} is in the future")
M_MARKETING = N_("'{field}' has the marketing word '{word}': left out of the public table")
M_PRODUCT = N_("'{field}' names another product ('{word}')")
M_HOME_PATH = N_("'{field}' has a path in a home folder: the note is left out")
M_EMAIL = N_("'{field}' has an email address: the note is left out")
M_LONG_TOKEN = N_("'{field}' has a long token-like string: the note is left out")
M_NO_FILES = N_("no result files (*.json)")
M_CONFLICT = N_("conflict: .{format} / {feature} on {date}: {results}")
M_VERSIONS = N_(".{format} / {feature} on {date}: different Tinta versions {versions}")
M_TOO_MANY_ROWS = N_("more than {limit} rows")
M_BAD_TODAY = N_("--today must be a real day written as YYYY-MM-DD")
M_BAD_LANG = N_("--lang must be one of the 15 languages")
M_OUTPUT = N_("cannot write the output file: {detail}")
M_OUT_DIR = N_("cannot write into the output directory: {detail}")
M_USAGE = N_("wrong call: {detail}")
M_SUMMARY = N_(
    "{records} results from {files} files: {rows} rows, {problems} problems, "
    "{conflicts} conflicts, {stale} stale rows, {not_checked} not checked."
)
M_MORE = N_("... and {count} more")
M_PROBLEMS = N_("Problems")
M_WROTE = N_("wrote {count} files")

# The JSON schema of one result record, kept in this file (draft 2020-12).
RESULT_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "urn:vilna:schemas:tinta-compat-result",
    "title": "Result of one Tinta format check",
    "type": "object",
    "additionalProperties": False,
    "required": ["format", "feature", "tinta_version", "result", "date"],
    "properties": {
        "format": {"type": "string", "enum": list(FORMATS)},
        "feature": {"type": "string", "minLength": 1, "maxLength": MAX_FEATURE},
        "tinta_version": {"type": "string", "minLength": 1, "maxLength": MAX_VERSION},
        "result": {"type": "string", "enum": list(RESULTS)},
        "note": {"type": "string", "maxLength": MAX_NOTE},
        "date": {"type": "string", "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}$", "format": "date"},
    },
}

# A file may hold one record, a list of records, or {"results": [...]}.
FILE_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "One Tinta format result file",
    "oneOf": [
        {"$ref": "#/$defs/record"},
        {"type": "array", "maxItems": MAX_PER_FILE, "items": {"$ref": "#/$defs/record"}},
        {
            "type": "object",
            "additionalProperties": False,
            "required": ["results"],
            "properties": {
                "results": {
                    "type": "array",
                    "maxItems": MAX_PER_FILE,
                    "items": {"$ref": "#/$defs/record"},
                },
            },
        },
    ],
    "$defs": {"record": RESULT_SCHEMA},
}

LIMITS = {
    "format": 8,
    "feature": MAX_FEATURE,
    "tinta_version": MAX_VERSION,
    "note": MAX_NOTE,
    "result": 32,
    "date": 10,
}

# --- escaping of untrusted text ----------------------------------------------------------

# Backslash, emphasis, code, links, images, raw HTML, table bars, entities, headings.
_MD_SPECIAL = frozenset("\\`*_[]|<>&#~")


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
            out.append(f"\\u{ord(ch):04x}")
        else:
            out.append(f"\\U{ord(ch):08x}")
    return "".join(out)[:160]


def md_escape(text: str) -> str:
    """Text from the input, safe inside a Markdown table cell or a list item."""
    out = []
    for ch in text:
        if ch in "\r\n\t\u2028\u2029":
            out.append(" ")
        elif has_bad_chars(ch):
            out.append(f"\\u{ord(ch):04x}" if ord(ch) <= 0xFFFF else f"\\U{ord(ch):08x}")
        elif ch in _MD_SPECIAL:
            out.append("\\" + ch)
        else:
            out.append(ch)
    return "".join(out)


def plain_escape(text: str) -> str:
    """Text for a terminal line: control and invisible characters escaped."""
    return "".join(
        ch
        if ch == " " or not (has_bad_chars(ch) or ch in "\r\n\t")
        else (f"\\u{ord(ch):04x}" if ord(ch) <= 0xFFFF else f"\\U{ord(ch):08x}")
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


def _parse_int(value: str) -> int:
    if len(value) > 40:
        raise ValueError("integer too long")
    return int(value)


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
        return json.loads(
            text, object_pairs_hook=_pairs, parse_constant=_constant, parse_int=_parse_int
        )
    except _RepeatedKey as err:
        raise InputProblem(t(M_REPEATED_KEY, name=name, key=show_name(err.key))) from None
    except _Constant as err:
        raise InputProblem(t(M_BAD_CONSTANT, name=name, value=str(err))) from None
    except RecursionError:
        raise InputProblem(t(M_TOO_DEEP, name=name, limit=MAX_DEPTH)) from None
    except ValueError as err:
        raise InputProblem(t(M_BAD_JSON, name=name, detail=plain_escape(str(err))[:80])) from None


# --- words ------------------------------------------------------------------------------------

_CAPITAL_CONFUSABLES = str.maketrans(
    {
        "Α": "A",
        "Β": "B",
        "Ε": "E",
        "Ζ": "Z",
        "Η": "H",
        "Ι": "I",
        "Κ": "K",
        "Μ": "M",
        "Ν": "N",
        "Ο": "O",
        "Ρ": "P",
        "Τ": "T",
        "Υ": "Y",
        "Χ": "X",
        "Ѕ": "S",
        "І": "I",
        "Ј": "J",
    }
)

_CONFUSABLES = str.maketrans(
    {
        # Cyrillic and Greek letters that look like Latin ones.
        "а": "a",
        "е": "e",
        "о": "o",
        "р": "p",
        "с": "c",
        "у": "y",
        "х": "x",
        "і": "i",
        "ј": "j",
        "ѕ": "s",
        "ԁ": "d",
        "һ": "h",
        "ӏ": "l",
        "ԛ": "q",
        "ԝ": "w",
        "ѵ": "v",
        "А": "a",
        "В": "b",
        "Е": "e",
        "К": "k",
        "М": "m",
        "Н": "h",
        "О": "o",
        "Р": "p",
        "С": "c",
        "Т": "t",
        "У": "y",
        "Х": "x",
        "α": "a",
        "ο": "o",
        "ρ": "p",
        "ν": "v",
        "κ": "k",
        "τ": "t",
        "ι": "i",
        "υ": "u",
        "ɡ": "g",
        "ǀ": "l",
        "ⅼ": "l",
        "᧐": "o",
        "ᴏ": "o",
        "ⅾ": "d",
    }
)


def skeleton(text: str) -> str:
    """A rough confusable skeleton: NFKC, casefold, look-alike letters to Latin, no marks."""
    text = unicodedata.normalize("NFKC", text).translate(_CAPITAL_CONFUSABLES)
    text = text.casefold().translate(_CONFUSABLES)
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return text


def folded(text: str) -> str:
    """Lower case, look-alikes to Latin, punctuation between words to single spaces."""
    text = skeleton(text)
    text = "".join(ch if ch.isalnum() or ch in "%-" else " " for ch in text)
    return re.sub(r"\s+", " ", text).strip()


def _word_pattern(words: Sequence[str]) -> re.Pattern[str]:
    parts = []
    for word in words:
        stem = word.endswith("*")
        base = folded(word[:-1] if stem else word)
        parts.append(re.escape(base) + (r"\w*" if stem else ""))
    parts.sort(key=len, reverse=True)
    return re.compile(r"(?<!\w)(?:" + "|".join(parts) + r")(?!\w)")


_MARKETING_RE = _word_pattern(MARKETING_WORDS)
_PRODUCT_RE = _word_pattern(PRODUCT_NAMES)
_HOME_RE = re.compile(r"(?:/home/|/Users/|[A-Za-z]:\\Users\\)[^\s/\\]+", re.IGNORECASE)
_EMAIL_RE = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")
_TOKEN_RE = re.compile(r"[A-Za-z0-9+/=_-]{32,}")


def marketing_word(text: str) -> str | None:
    match = _MARKETING_RE.search(folded(text))
    return match.group(0) if match else None


def product_name(text: str) -> str | None:
    match = _PRODUCT_RE.search(folded(text))
    return match.group(0) if match else None


def feature_key(text: str) -> str:
    """Features that differ only in case, spacing or look-alike letters are one feature."""
    return re.sub(r"\s+", " ", skeleton(text)).strip()


# --- the validator ---------------------------------------------------------------------------


@dataclass
class Record:
    format: str
    feature: str
    tinta_version: str
    result: str  # pass | partial | fail | not_checked
    note: str
    note_left_out: bool
    feature_hidden: bool
    date: dt.date | None
    future: bool = False
    source: str = ""

    @property
    def key(self) -> tuple[str, str]:
        return (self.format, feature_key(self.feature))


def _check_string(
    value: Any, fname: str, errors: list[str], t: Translator, allow_empty: bool = False
) -> str | None:
    if not isinstance(value, str):
        errors.append(t(M_WRONG_TYPE, field=fname))
        return None
    if len(value) > LIMITS[fname]:
        errors.append(t(M_TOO_LONG, field=fname, limit=LIMITS[fname]))
        return None
    if not allow_empty and not value.strip():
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


def parse_date(value: Any) -> dt.date | None:
    if not isinstance(value, str) or not _DATE_RE.fullmatch(value):
        return None
    try:
        return dt.date(int(value[:4]), int(value[5:7]), int(value[8:]))
    except ValueError:
        return None


KNOWN_FIELDS = ("format", "feature", "tinta_version", "result", "note", "date")
REQUIRED_FIELDS = ("format", "feature", "tinta_version", "date")


def validate_record(
    obj: Any, today: dt.date | None = None, t: Translator = ENGLISH
) -> tuple[Record | None, list[str], list[str]]:
    """Check one result. Returns (record or None, errors, warnings).

    A record with errors is not used. An unknown result is not an error of the
    record: it is kept and shown as "not checked", with a warning.
    """
    errors: list[str] = []
    warnings: list[str] = []
    if not isinstance(obj, dict):
        return None, [t(M_NOT_OBJECT)], warnings
    for fname in REQUIRED_FIELDS:
        if fname not in obj:
            errors.append(t(M_MISSING, field=fname))
    for key in obj:
        if key not in KNOWN_FIELDS:
            errors.append(t(M_UNKNOWN_FIELD, field=show_name(str(key))))
    values: dict[str, str] = {}
    for fname in ("feature", "tinta_version"):
        if fname in obj:
            checked = _check_string(obj[fname], fname, errors, t)
            if checked is not None:
                values[fname] = checked
    note = ""
    if "note" in obj:
        checked = _check_string(obj["note"], "note", errors, t, allow_empty=True)
        if checked is not None:
            note = checked
    fmt = obj.get("format")
    if "format" in obj and (not isinstance(fmt, str) or fmt not in FORMATS):
        look = None
        if isinstance(fmt, str) and len(fmt) <= LIMITS["format"]:
            sk = skeleton(fmt).lstrip(".")
            look = sk if sk in FORMATS else None
        if look:
            errors.append(t(M_LOOKALIKE_FORMAT, known=look))
        else:
            errors.append(t(M_BAD_FORMAT))
    result = NOT_CHECKED
    if "result" not in obj:
        warnings.append(t(M_UNKNOWN_RESULT))
    elif isinstance(obj["result"], str) and obj["result"] in RESULTS:
        result = obj["result"]
    else:
        warnings.append(t(M_UNKNOWN_RESULT))
    date = None
    if "date" in obj:
        date = parse_date(obj["date"])
        if date is None:
            errors.append(t(M_BAD_DATE))
    if errors:
        return None, errors, warnings
    assert date is not None and isinstance(fmt, str)
    future = today is not None and date > today
    if future:
        warnings.append(t(M_FUTURE, date=date.isoformat()))

    feature = values["feature"]
    feature_hidden = False
    word = marketing_word(feature)
    if word:
        warnings.append(t(M_MARKETING, field="feature", word=word))
        feature_hidden = True
    word = product_name(feature)
    if word:
        warnings.append(t(M_PRODUCT, field="feature", word=word))
        feature_hidden = True
    note_left_out = False
    if note:
        word = marketing_word(note)
        if word:
            warnings.append(t(M_MARKETING, field="note", word=word))
            note_left_out = True
        word = product_name(note)
        if word:
            warnings.append(t(M_PRODUCT, field="note", word=word))
        if _HOME_RE.search(note):
            warnings.append(t(M_HOME_PATH, field="note"))
            note_left_out = True
        if _EMAIL_RE.search(note):
            warnings.append(t(M_EMAIL, field="note"))
            note_left_out = True
        if _TOKEN_RE.search(note):
            warnings.append(t(M_LONG_TOKEN, field="note"))
            note_left_out = True
    return (
        Record(
            format=fmt,
            feature=feature,
            tinta_version=values["tinta_version"],
            result=result,
            note="" if note_left_out else note,
            note_left_out=note_left_out,
            feature_hidden=feature_hidden,
            date=date,
            future=future,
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


# --- reading files ---------------------------------------------------------------------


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
    if not isinstance(name, str) or len(name.encode("utf-8", "surrogateescape")) > MAX_NAME_BYTES:
        return False
    if ".." in name:
        return False
    return _NAME_RE.fullmatch(name) is not None


def _read_fd(fd: int, limit: int) -> bytes:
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


def _read_regular(dir_fd: int, name: str, limit: int) -> bytes:
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=dir_fd)
    try:
        return _read_fd(fd, limit)
    finally:
        os.close(fd)


def _read_path(path: Path, limit: int) -> bytes:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        return _read_fd(fd, limit)
    finally:
        os.close(fd)


def _take_file(loaded: Loaded, data: bytes, name: str, today: dt.date, t: Translator) -> None:
    loaded.files += 1
    try:
        doc = loads_strict(data, name, t)
    except InputProblem as err:
        loaded.add(str(err))
        return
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
            record.source = name + where
            loaded.records.append(record)


def _read_problem(loaded: Loaded, err: BaseException, name: str, t: Translator) -> None:
    kind = str(err) if isinstance(err, InputProblem) else ""
    loaded.add(
        t(M_FILE_BIG, name=name, limit=MAX_FILE_BYTES)
        if kind == "too_big"
        else t(M_CHANGED, name=name)
        if kind == "changed"
        else t(M_NOT_REGULAR, name=name)
        if kind == "not_regular"
        else t(M_LINK, name=name)
        if isinstance(err, OSError) and err.errno in (40, 62)
        else t(M_UNREADABLE, name=name)
    )


def load_path(path: str | os.PathLike[str], today: dt.date, t: Translator = ENGLISH) -> Loaded:
    """Read one result file or every *.json file of a directory (no subfolders, no links)."""
    loaded = Loaded()
    p = Path(path)
    shown = show_name(p.name or str(p))
    try:
        info = os.lstat(p)
    except (OSError, ValueError):
        raise InputProblem(t(M_NOT_FOUND, path=shown)) from None
    if stat.S_ISLNK(info.st_mode):
        raise InputProblem(t(M_LINK, name=shown))
    if stat.S_ISREG(info.st_mode):
        try:
            data = _read_path(p, MAX_FILE_BYTES)
        except (InputProblem, OSError) as err:
            _read_problem(loaded, err, shown, t)
            return loaded
        _take_file(loaded, data, shown, today, t)
        return loaded
    if not stat.S_ISDIR(info.st_mode):
        raise InputProblem(t(M_NOT_FOUND, path=shown))
    try:
        dir_fd = os.open(p, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        raise InputProblem(t(M_NOT_FOUND, path=shown)) from None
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
            except (InputProblem, OSError) as err:
                _read_problem(loaded, err, name, t)
                continue
            total += len(data)
            if total > MAX_TOTAL_BYTES:
                raise InputProblem(t(M_TOTAL_BIG, limit=MAX_TOTAL_BYTES))
            _take_file(loaded, data, name, today, t)
    finally:
        os.close(dir_fd)
    if loaded.files == 0 and not loaded.problems:
        loaded.add(t(M_NO_FILES), error=False)
    return loaded


# --- the table --------------------------------------------------------------------------------


@dataclass
class Row:
    format: str
    feature: str  # as written in the chosen record
    feature_hidden: bool
    result: str
    tinta_version: str
    date: dt.date
    checked: bool  # False: the date is the table date, the row was not checked
    note: str
    note_left_out: bool
    stale: bool
    conflict: bool
    future: bool


@dataclass
class Table:
    today: dt.date
    rows: list[Row] = field(default_factory=list)
    problems: list[Problem] = field(default_factory=list)
    more_problems: int = 0
    conflicts: list[str] = field(default_factory=list)
    records: int = 0
    files: int = 0

    @property
    def bad(self) -> bool:
        return any(p.error for p in self.problems) or self.more_problems > 0 or bool(self.conflicts)


def _worst(records: Sequence[Record]) -> Record:
    """The record with the worst result; ties keep the first in a stable order."""
    return min(records, key=lambda r: (RANK[r.result], r.source))


def build_table(loaded: Loaded, today: dt.date, t: Translator = ENGLISH) -> Table:
    """Rows by (format, feature), one row per format that has no results, with the rules."""
    table = Table(
        today=today,
        problems=list(loaded.problems),
        more_problems=loaded.more_problems,
        records=len(loaded.records),
        files=loaded.files,
    )
    groups: dict[tuple[str, str], list[Record]] = {}
    for record in loaded.records:
        groups.setdefault(record.key, []).append(record)
    if len(groups) > MAX_ROWS:
        table.problems.append(Problem(t(M_TOO_MANY_ROWS, limit=MAX_ROWS)))
    formats_seen = {r.format for r in loaded.records}
    for key in sorted(groups, key=lambda k: (FORMATS.index(k[0]), k[1])):
        records = groups[key]
        known = [r for r in records if r.result != NOT_CHECKED]
        # An unknown result never replaces a known one: it is shown as "not checked"
        # only when the row has no known result at all.
        base = known if known else records
        dated = [r for r in base if not r.future]
        future = not dated
        pool = dated if dated else base
        if dated:
            newest_dated = max(y.date for y in dated if y.date is not None)
            shown_rank = RANK[_worst([x for x in dated if x.date == newest_dated]).result]
            # A partial or fail dated in the future is never hidden by an older pass.
            later_bad = [
                r
                for r in base
                if r.future and r.result in ("partial", "fail") and RANK[r.result] < shown_rank
            ]
            if later_bad:
                pool = later_bad
                future = True
        newest = max(r.date for r in pool if r.date is not None)
        latest = sorted((r for r in pool if r.date == newest), key=lambda r: r.source)
        distinct = {r.result for r in latest}
        conflict = len(distinct) > 1
        chosen = _worst(latest) if conflict else latest[0]
        versions = sorted({r.tinta_version for r in latest})
        if conflict:
            order = sorted(distinct, key=lambda s: RANK[s])
            table.conflicts.append(
                t(
                    M_CONFLICT,
                    format=key[0],
                    feature=md_escape(chosen.feature),
                    date=newest.isoformat(),
                    results=", ".join(order),
                )
            )
        elif len(versions) > 1:
            table.problems.append(
                Problem(
                    t(
                        M_VERSIONS,
                        format=key[0],
                        feature=md_escape(chosen.feature),
                        date=newest.isoformat(),
                        versions=", ".join(md_escape(v) for v in versions),
                    ),
                    error=False,
                )
            )
        # A fail or partial of another Tinta version on the same day is never hidden by
        # a pass of a newer version: the worst result of the day is shown.
        table.rows.append(
            Row(
                format=key[0],
                feature=chosen.feature,
                feature_hidden=chosen.feature_hidden,
                result=chosen.result,
                tinta_version=", ".join(versions)
                if conflict and len(versions) > 1
                else chosen.tinta_version,
                date=newest,
                checked=True,
                note=chosen.note,
                note_left_out=chosen.note_left_out,
                stale=(today - newest).days > STALE_DAYS,
                conflict=conflict,
                future=future,
            )
        )
    for fmt in FORMATS:
        if fmt not in formats_seen:
            table.rows.append(
                Row(
                    format=fmt,
                    feature="",
                    feature_hidden=False,
                    result=NOT_CHECKED,
                    tinta_version="",
                    date=today,
                    checked=False,
                    note="",
                    note_left_out=False,
                    stale=False,
                    conflict=False,
                    future=False,
                )
            )
    table.rows.sort(key=lambda r: (FORMATS.index(r.format), not r.checked, feature_key(r.feature)))
    return table


# --- output ------------------------------------------------------------------------------------


def _marks(row: Row) -> str:
    return ("*" if row.stale else "") + ("!" if row.conflict else "") + ("?" if row.future else "")


def _feature_text(row: Row, lang: str) -> str:
    if not row.checked:
        return "-"
    if row.feature_hidden:
        return TEXT[lang]["replaced"]
    return md_escape(row.feature)


def _note_text(row: Row, lang: str) -> str:
    if row.note_left_out:
        return TEXT[lang]["left_out"]
    return md_escape(row.note)


def render_markdown(table: Table, lang: str = "en", t: Translator = ENGLISH) -> str:
    """The public table in one language (uk, en, or the Spanish draft)."""
    if lang not in TABLE_LANGUAGES:
        lang = "en"
    x = TEXT[lang]
    lines = [f"# {x['title']}", ""]
    if x["draft"]:
        lines += [x["draft"], ""]
    lines += [x["intro"], "", x["generated"].format(date=table.today.isoformat()), ""]
    lines += [
        f"| {x['format']} | {x['feature']} | {x['result']} | {x['version']} | {x['date']} "
        f"| {x['note']} |",
        "|---|---|---|---|---|---|",
    ]
    for row in table.rows:
        result = x[row.result] + _marks(row)
        lines.append(
            f"| .{row.format} | {_feature_text(row, lang)} | {result} | "
            f"{md_escape(row.tinta_version) or '-'} | {row.date.isoformat()} | "
            f"{_note_text(row, lang)} |"
        )
    lines += ["", x["legend"].format(days=STALE_DAYS), ""]
    if not table.records:
        lines += [x["none"], ""]
    return "\n".join(lines)


def table_json(table: Table, lang: str = "en") -> dict[str, Any]:
    """The public table as JSON for the site, in one language."""
    if lang not in TABLE_LANGUAGES:
        lang = "en"
    x = TEXT[lang]
    return {
        "schema": "vilna-tinta-compat-table/1",
        "language": lang,
        "draft": lang in DRAFT_LANGUAGES,
        "title": x["title"],
        "table_date": table.today.isoformat(),
        "stale_after_days": STALE_DAYS,
        "formats": list(FORMATS),
        "legend": x["legend"].format(days=STALE_DAYS),
        "rows": [
            {
                "format": row.format,
                "feature": None if (row.feature_hidden or not row.checked) else row.feature,
                "result": row.result,
                "result_label": x[row.result],
                "tinta_version": row.tinta_version or None,
                "date": row.date.isoformat(),
                "checked": row.checked,
                "note": row.note or None,
                "note_left_out": row.note_left_out,
                "stale": row.stale,
                "conflict": row.conflict,
                "future": row.future,
            }
            for row in table.rows
        ],
    }


def render_json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=True, indent=2, sort_keys=False) + "\n"


def render_problems(table: Table, t: Translator = ENGLISH) -> str:
    lines = [plain_escape(p.message) for p in table.problems]
    if table.more_problems:
        lines.append(t(M_MORE, count=table.more_problems))
    lines += [plain_escape(c) for c in table.conflicts]
    lines.append(
        t(
            M_SUMMARY,
            records=table.records,
            files=table.files,
            rows=len(table.rows),
            problems=sum(1 for p in table.problems if p.error) + table.more_problems,
            conflicts=len(table.conflicts),
            stale=sum(r.stale for r in table.rows),
            not_checked=sum(r.result == NOT_CHECKED for r in table.rows),
        )
    )
    return "\n".join(lines) + "\n"


# --- command line -------------------------------------------------------------------------------


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Any:
        self.print_usage(sys.stderr)
        print(M_USAGE.format(detail=plain_escape(message)[:200]), file=sys.stderr)
        raise SystemExit(2)


def enabled(env: Mapping[str, str] | None = None) -> bool:
    env = os.environ if env is None else env
    return env.get(ENV_FLAG, "").strip().lower() in FLAG_ON


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--today", help="the day to count the age from (YYYY-MM-DD, UTC)")
    parser.add_argument("--lang-messages", help="language of the messages, one of the 15")
    parser.add_argument("--localedir", help="folder with the translation catalogues")


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="tinta_compat_table.py", description="Tinta format compatibility table")
    sub = parser.add_subparsers(dest="command", parser_class=_Parser)
    sub.add_parser("schema", help="print the JSON schema of a result file")
    v = sub.add_parser("validate", help="check the result files")
    v.add_argument("path")
    _add_common(v)
    tb = sub.add_parser("table", help="print the public table")
    tb.add_argument("path")
    tb.add_argument("--format", choices=("markdown", "json"), default="markdown")
    tb.add_argument(
        "--lang",
        choices=(*TABLE_LANGUAGES, "all"),
        default="en",
        help="language of the public table",
    )
    tb.add_argument("--output", help="write the table to a new file instead of stdout")
    _add_common(tb)
    pb = sub.add_parser("publish", help="write the table in uk, en and es, Markdown and JSON")
    pb.add_argument("path")
    pb.add_argument("--out-dir", required=True, help="an existing directory for new files")
    _add_common(pb)
    return parser


def _write_new(path: Path, text: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o644)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)


def _table_text(table: Table, fmt: str, lang: str) -> str:
    langs = TABLE_LANGUAGES if lang == "all" else (lang,)
    if fmt == "json":
        if lang == "all":
            return render_json({code: table_json(table, code) for code in langs})
        return render_json(table_json(table, lang))
    return "\n".join(render_markdown(table, code) for code in langs)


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
    lang = getattr(args, "lang_messages", None)
    if lang is not None and lang not in LANGUAGES:
        print(ENGLISH(M_BAD_LANG), file=sys.stderr)
        return 2
    t = Translator(lang, getattr(args, "localedir", None))
    today_text = getattr(args, "today", None)
    if today_text is None:
        today = dt.datetime.now(dt.UTC).date()
    else:
        parsed = parse_date(today_text)
        if parsed is None:
            print(t(M_BAD_TODAY), file=sys.stderr)
            return 2
        today = parsed
    try:
        loaded = load_path(args.path, today, t)
        table = build_table(loaded, today, t)
        code = 1 if table.bad else 0
        if args.command == "validate":
            sys.stdout.write(render_problems(table, t))
            return code
        if args.command == "table":
            text = _table_text(table, args.format, args.lang)
            if args.output:
                try:
                    _write_new(Path(args.output), text)
                except (OSError, ValueError) as err:
                    detail = getattr(err, "strerror", None) or "bad path"
                    print(t(M_OUTPUT, detail=plain_escape(detail)), file=sys.stderr)
                    return 2
            else:
                sys.stdout.write(text)
            if code:
                sys.stderr.write(render_problems(table, t))
            return code
        # publish
        out_dir = Path(args.out_dir)
        try:
            info = os.lstat(out_dir)
        except OSError:
            print(t(M_OUT_DIR, detail="no such directory"), file=sys.stderr)
            return 2
        if not stat.S_ISDIR(info.st_mode):
            print(t(M_OUT_DIR, detail="not a directory"), file=sys.stderr)
            return 2
        targets = []
        for code_lang in TABLE_LANGUAGES:
            targets.append((out_dir / f"table-{code_lang}.md", render_markdown(table, code_lang)))
            targets.append(
                (out_dir / f"table-{code_lang}.json", render_json(table_json(table, code_lang)))
            )
        existing = [p.name for p, _ in targets if os.path.lexists(p)]
        if existing:
            print(
                t(M_OUT_DIR, detail="files already exist: " + ", ".join(existing)), file=sys.stderr
            )
            return 2
        written = 0
        try:
            for path, text in targets:
                _write_new(path, text)
                written += 1
        except (OSError, ValueError) as err:
            detail = getattr(err, "strerror", None) or "bad path"
            print(t(M_OUT_DIR, detail=plain_escape(detail)), file=sys.stderr)
            return 2
        print(t(M_WROTE, count=written))
        if code:
            sys.stderr.write(render_problems(table, t))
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
