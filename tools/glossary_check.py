#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check gettext ``.po`` catalogues against the 15-language Vilna OS glossary (D233).

Reads a TOML terminology glossary (default: ``tools/glossary.toml``) covering all
15 ADR-0009 languages (``uk, en, es, pl, de, fr, it, ro, cs, lt, ca, ca@valencia,
gl, eu, pt``) and checks ``.po`` catalogues offline for:

- forbidden translation variants (case-insensitive ``forbidden`` and case-sensitive
  ``forbidden_exact``),
- missing required terms (``do_not_translate`` proper names, exact UI labels, or all
  ``ui_term`` matches under ``--strict-preferred``),
- cross-catalogue inconsistencies (the same ``(msgctxt, msgid)`` translated
  differently across ``.po`` files of the same language).

Outputs a Markdown report (default) or JSON.

The CLI is guarded by ``VILNA_GLOSSARY_CHECK=1`` (off by default) or ``--enable``;
``--help`` works always.

Exit codes:
    0  clean (no glossary or consistency findings)
    1  glossary or consistency findings reported
    2  usage error, disabled by default flag, invalid glossary schema, or
       unreadable/oversized/symlinked/malformed input
"""

from __future__ import annotations

import argparse
import json
import os
import re
import stat
import sys
import tomllib
import unicodedata
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

__all__ = [
    "ADR_0009_LANGUAGES",
    "ENV_FLAG",
    "MAX_DIR_DEPTH",
    "MAX_ENTRIES",
    "MAX_FILES",
    "MAX_GLOSSARY_BYTES",
    "MAX_LINE_LENGTH",
    "MAX_PO_BYTES",
    "Catalog",
    "Finding",
    "Glossary",
    "GlossaryError",
    "InputError",
    "POEntry",
    "POParseError",
    "Report",
    "Term",
    "check_catalog",
    "discover_po_files",
    "is_enabled",
    "load_glossary",
    "main",
    "parse_po",
    "read_text_safe",
    "render_json",
    "render_markdown",
    "scan_paths",
    "shown",
    "strip_technical",
    "validate_glossary_data",
]

ENV_FLAG = "VILNA_GLOSSARY_CHECK"

ADR_0009_LANGUAGES: tuple[str, ...] = (
    "uk",
    "en",
    "es",
    "pl",
    "de",
    "fr",
    "it",
    "ro",
    "cs",
    "lt",
    "ca",
    "ca@valencia",
    "gl",
    "eu",
    "pt",
)
_KNOWN_LANGUAGES = frozenset(ADR_0009_LANGUAGES)
_VALID_KINDS = frozenset({"do_not_translate", "ui_term"})
_SLUG_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")

MAX_GLOSSARY_BYTES = 256 * 1024  # 256 KiB
MAX_PO_BYTES = 2 * 1024 * 1024  # 2 MiB
MAX_LINE_LENGTH = 65_536  # 64 KiB
MAX_ENTRIES = 50_000
MAX_FILES = 2_000
MAX_DIR_DEPTH = 12

_SKIP_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        "__pycache__",
        "node_modules",
        "target",
        "build",
        "dist",
    }
)

_SIMPLE_ESCAPES: dict[str, str] = {
    "n": "\n",
    "t": "\t",
    "r": "\r",
    "a": "\a",
    "b": "\b",
    "f": "\f",
    "v": "\v",
    "\\": "\\",
    '"': '"',
}

_HEADER_RE = re.compile(r'^(msgctxt|msgid_plural|msgid|msgstr)\s+"(.*)"$')
_PLURAL_RE = re.compile(r'^msgstr\[(\d+)\]\s+"(.*)"$')
_CONT_RE = re.compile(r'^"(.*)"$')

_TECHNICAL_RE = re.compile(
    r"(?:"
    r"[a-zA-Z][a-zA-Z0-9+.-]*://\S+"  # URLs
    r"|sftp:\S+"  # sftp:user@host:/path
    r"|mailto:\S+"  # mailto:...
    r"|(?<!\w)/(?:[A-Za-z0-9._-]+/)+[A-Za-z0-9._-]*"  # POSIX paths
    r"|(?<!\w)/[a-z][a-z0-9_-]*"  # slash commands (/backup, /local)
    r"|\bvilna-[a-z0-9_-]+\b"  # CLI commands (vilna-backup)
    r"|%\([A-Za-z0-9_]+\)[#0\- +]?\d*(?:\.\d+)?[diouxXeEfFgGcrsa%]"  # %(name)s
    r"|%(?:\d+\$)?[#0\- +]?\d*(?:\.\d+)?[diouxXeEfFgGcrsa]"  # %s, %1$s
    r"|\{[A-Za-z0-9_.:!-]*\}"  # {name}, {0}
    r"|<[^>]+>"  # HTML/Pango markup tags
    r")"
)


class InputError(ValueError):
    """Raised when an input file violates safety, size, or encoding rules."""


class GlossaryError(ValueError):
    """Raised when the glossary TOML file violates the schema."""


class POParseError(ValueError):
    """Raised when a gettext .po catalogue has invalid syntax."""


@dataclass(frozen=True)
class Term:
    """One validated terminology entry from the glossary."""

    id: str
    kind: str
    source: tuple[str, ...]
    preferred: dict[str, tuple[str, ...]]
    forbidden: dict[str, tuple[str, ...]] = field(default_factory=dict)
    forbidden_exact: dict[str, tuple[str, ...]] = field(default_factory=dict)
    always_check_forbidden: bool = False
    notes: str = ""


@dataclass(frozen=True)
class Glossary:
    """Validated 15-language terminology glossary."""

    version: int
    languages: tuple[str, ...]
    terms: tuple[Term, ...]


@dataclass(frozen=True)
class POEntry:
    """One parsed message entry from a gettext .po catalogue."""

    line: int
    msgctxt: str
    msgid: str
    msgid_plural: str
    msgstr: str
    msgstr_plural: dict[int, str]
    flags: tuple[str, ...]

    @property
    def is_fuzzy(self) -> bool:
        return "fuzzy" in self.flags

    @property
    def is_header(self) -> bool:
        return self.msgid == "" and self.msgctxt == ""

    def translations(self) -> list[str]:
        if self.msgstr_plural:
            return [v for _, v in sorted(self.msgstr_plural.items()) if v]
        return [self.msgstr] if self.msgstr else []


@dataclass(frozen=True)
class Catalog:
    """Parsed gettext .po catalogue."""

    path: str
    language: str
    entries: tuple[POEntry, ...]
    obsolete_count: int = 0


@dataclass(frozen=True)
class Finding:
    """One glossary or consistency issue detected in a .po catalogue."""

    kind: str  # "forbidden" | "missing_preferred" | "inconsistent"
    language: str
    path: str
    line: int
    term_id: str
    msgid: str
    msgstr: str
    detail: str


@dataclass(frozen=True)
class Report:
    """Aggregated result of scanning one or more .po catalogues."""

    files_scanned: int
    entries_checked: int
    fuzzy_skipped: int
    obsolete_skipped: int
    languages_scanned: tuple[str, ...]
    findings: tuple[Finding, ...]


def is_enabled(
    env: dict[str, str] | None = None,
    enable_flag: bool = False,
) -> bool:
    """Return True when the CLI feature flag is enabled."""
    if enable_flag:
        return True
    source = os.environ if env is None else env
    raw = source.get(ENV_FLAG, "").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def shown(text: str, max_len: int = 160) -> str:
    """Sanitize untrusted text for safe Markdown and terminal output.

    Removes BiDi/format controls (Unicode category Cf), C0/C1 control characters,
    collapses whitespace, escapes Markdown table delimiters and backticks, and
    truncates long strings.
    """
    cleaned: list[str] = []
    for ch in text:
        code = ord(ch)
        if ch in {"\n", "\r", "\t"}:
            cleaned.append(" ")
            continue
        if code < 0x20 or 0x7F <= code <= 0x9F:
            continue
        if unicodedata.category(ch) == "Cf":
            continue
        if ch == "|":
            cleaned.append("\\|")
        elif ch == chr(96):
            cleaned.append("'")
        else:
            cleaned.append(ch)
    result = re.sub(r"\s+", " ", "".join(cleaned)).strip()
    if len(result) > max_len:
        return result[: max_len - 3] + "..."
    return result


def read_text_safe(path: Path, max_bytes: int) -> str:
    """Read a regular UTF-8 file safely without following symlinks or blocking on FIFOs."""
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    if hasattr(os, "O_NONBLOCK"):
        flags |= os.O_NONBLOCK
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise InputError(f"cannot open {path}: {exc}") from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise InputError(f"not a regular file: {path}")
        if st.st_size > max_bytes:
            raise InputError(f"file exceeds size limit ({st.st_size} > {max_bytes} bytes): {path}")
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, min(65_536, max_bytes - total + 1))
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise InputError(f"file exceeds size limit ({max_bytes} bytes): {path}")
            chunks.append(chunk)
        raw = b"".join(chunks)
    finally:
        os.close(fd)

    if b"\x00" in raw:
        raise InputError(f"NUL byte in file: {path}")
    if raw.startswith(b"\xef\xbb\xbf"):
        raise InputError(f"UTF-8 BOM is not allowed: {path}")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise InputError(f"invalid UTF-8 in {path}: {exc}") from exc

    for lineno, line in enumerate(text.splitlines(), start=1):
        if len(line) > MAX_LINE_LENGTH:
            raise InputError(f"{path}:{lineno}: line exceeds {MAX_LINE_LENGTH} characters")
    return text


def _unescape_po(raw: str, lineno: int) -> str:
    """Decode gettext C-style escape sequences inside a quoted PO string."""
    out: list[str] = []
    i = 0
    n = len(raw)
    while i < n:
        ch = raw[i]
        if ch != "\\":
            out.append(ch)
            i += 1
            continue
        if i + 1 >= n:
            raise POParseError(f"line {lineno}: trailing backslash in PO string")
        nxt = raw[i + 1]
        if nxt in _SIMPLE_ESCAPES:
            out.append(_SIMPLE_ESCAPES[nxt])
            i += 2
            continue
        if nxt == "x":
            if i + 3 >= n or not all(c in "0123456789abcdefABCDEF" for c in raw[i + 2 : i + 4]):
                raise POParseError(f"line {lineno}: invalid hex escape in PO string")
            out.append(chr(int(raw[i + 2 : i + 4], 16)))
            i += 4
            continue
        if nxt in "01234567":
            j = i + 1
            while j < n and j < i + 4 and raw[j] in "01234567":
                j += 1
            out.append(chr(int(raw[i + 1 : j], 8)))
            i = j
            continue
        raise POParseError(f"line {lineno}: unknown escape '\\{nxt}' in PO string")
    return "".join(out)


def parse_po(text: str, path: str = "<memory>", language: str = "") -> Catalog:
    """Parse a gettext ``.po`` catalogue from UTF-8 text."""
    entries: list[POEntry] = []
    obsolete_count = 0

    entry_line = 0
    msgctxt_parts: list[str] = []
    msgid_parts: list[str] = []
    plural_parts: list[str] = []
    msgstr_parts: list[str] = []
    msgstr_plural_parts: dict[int, list[str]] = {}
    flags: list[str] = []
    has_msgid = False
    active_field: str | tuple[str, int] | None = None
    in_obsolete = False

    def flush() -> None:
        nonlocal entry_line, msgctxt_parts, msgid_parts, plural_parts
        nonlocal msgstr_parts, msgstr_plural_parts, flags, has_msgid, active_field
        if not has_msgid:
            msgctxt_parts = []
            flags = []
            active_field = None
            entry_line = 0
            return
        if len(entries) >= MAX_ENTRIES:
            raise POParseError(f"{path}: exceeds maximum entry count ({MAX_ENTRIES})")
        entries.append(
            POEntry(
                line=entry_line,
                msgctxt="".join(msgctxt_parts),
                msgid="".join(msgid_parts),
                msgid_plural="".join(plural_parts),
                msgstr="".join(msgstr_parts),
                msgstr_plural={k: "".join(v) for k, v in msgstr_plural_parts.items()},
                flags=tuple(flags),
            )
        )
        entry_line = 0
        msgctxt_parts = []
        msgid_parts = []
        plural_parts = []
        msgstr_parts = []
        msgstr_plural_parts = {}
        flags = []
        has_msgid = False
        active_field = None

    for lineno, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            flush()
            in_obsolete = False
            continue
        if line.startswith("#~"):
            flush()
            if not in_obsolete:
                obsolete_count += 1
                in_obsolete = True
            continue
        in_obsolete = False
        if line.startswith("#,"):
            for flag in line[2:].split(","):
                f = flag.strip()
                if f:
                    flags.append(f)
            continue
        if line.startswith("#"):
            continue

        m = _HEADER_RE.match(line)
        if m:
            kind, body = m.group(1), m.group(2)
            val = _unescape_po(body, lineno)
            if kind == "msgctxt":
                if has_msgid:
                    flush()
                if entry_line == 0:
                    entry_line = lineno
                msgctxt_parts.append(val)
                active_field = "msgctxt"
            elif kind == "msgid":
                if has_msgid:
                    flush()
                if entry_line == 0:
                    entry_line = lineno
                has_msgid = True
                msgid_parts.append(val)
                active_field = "msgid"
            elif kind == "msgid_plural":
                if not has_msgid:
                    raise POParseError(f"{path}:{lineno}: msgid_plural without msgid")
                plural_parts.append(val)
                active_field = "msgid_plural"
            elif kind == "msgstr":
                if not has_msgid:
                    raise POParseError(f"{path}:{lineno}: msgstr without msgid")
                msgstr_parts.append(val)
                active_field = "msgstr"
            continue

        mp = _PLURAL_RE.match(line)
        if mp:
            if not has_msgid:
                raise POParseError(f"{path}:{lineno}: msgstr[n] without msgid")
            idx = int(mp.group(1))
            val = _unescape_po(mp.group(2), lineno)
            msgstr_plural_parts.setdefault(idx, []).append(val)
            active_field = ("msgstr_plural", idx)
            continue

        mc = _CONT_RE.match(line)
        if mc:
            if active_field is None:
                raise POParseError(f"{path}:{lineno}: unexpected continuation string")
            val = _unescape_po(mc.group(1), lineno)
            if active_field == "msgctxt":
                msgctxt_parts.append(val)
            elif active_field == "msgid":
                msgid_parts.append(val)
            elif active_field == "msgid_plural":
                plural_parts.append(val)
            elif active_field == "msgstr":
                msgstr_parts.append(val)
            elif isinstance(active_field, tuple):
                msgstr_plural_parts[active_field[1]].append(val)
            continue

        raise POParseError(f"{path}:{lineno}: invalid PO syntax: {shown(line, 80)}")

    flush()
    inferred_lang = language or Path(path).stem
    return Catalog(
        path=path,
        language=inferred_lang,
        entries=tuple(entries),
        obsolete_count=obsolete_count,
    )


def _check_str_list(value: Any, label: str, allow_empty: bool = False) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise GlossaryError(f"{label}: expected a list of strings")
    if not allow_empty and not value:
        raise GlossaryError(f"{label}: list must not be empty")
    out: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise GlossaryError(f"{label}: every item must be a non-empty string")
        out.append(item)
    return tuple(out)


def _check_lang_variants(
    table: Any,
    label: str,
    allow_wildcard: bool,
) -> dict[str, tuple[str, ...]]:
    if not isinstance(table, dict):
        raise GlossaryError(f"{label}: expected a table")
    allowed = _KNOWN_LANGUAGES | ({"*"} if allow_wildcard else set())
    result: dict[str, tuple[str, ...]] = {}
    for lang, items in table.items():
        if lang not in allowed:
            raise GlossaryError(f"{label}: unknown language key {lang!r}")
        result[lang] = _check_str_list(items, f"{label}.{lang}")
    return result


def validate_glossary_data(data: Any) -> Glossary:
    """Validate parsed TOML data against the 15-language glossary schema."""
    if not isinstance(data, dict):
        raise GlossaryError("glossary root must be a TOML table")
    version = data.get("version")
    if isinstance(version, bool) or version != 1:
        raise GlossaryError("glossary version must be integer 1")

    raw_langs = data.get("languages")
    if not isinstance(raw_langs, list) or not all(isinstance(x, str) for x in raw_langs):
        raise GlossaryError("glossary 'languages' must be a list of language codes")
    if len(set(raw_langs)) != len(raw_langs):
        raise GlossaryError("glossary 'languages' contains duplicate entries")
    if set(raw_langs) != _KNOWN_LANGUAGES:
        missing = sorted(_KNOWN_LANGUAGES - set(raw_langs))
        extra = sorted(set(raw_langs) - _KNOWN_LANGUAGES)
        raise GlossaryError(
            f"glossary 'languages' must match ADR 0009 (missing={missing}, extra={extra})"
        )

    raw_terms = data.get("terms")
    if not isinstance(raw_terms, list) or not raw_terms:
        raise GlossaryError("glossary 'terms' must be a non-empty array of tables")

    seen_ids: set[str] = set()
    terms: list[Term] = []
    for idx, raw_term in enumerate(raw_terms):
        prefix = f"terms[{idx}]"
        if not isinstance(raw_term, dict):
            raise GlossaryError(f"{prefix}: expected a table")
        term_id = raw_term.get("id")
        if not isinstance(term_id, str) or not _SLUG_RE.match(term_id):
            raise GlossaryError(f"{prefix}.id: must match ^[a-z][a-z0-9_]{{0,63}}$")
        if term_id in seen_ids:
            raise GlossaryError(f"duplicate term id: {term_id!r}")
        seen_ids.add(term_id)

        kind = raw_term.get("kind")
        if kind not in _VALID_KINDS:
            raise GlossaryError(f"{term_id}.kind: must be one of {sorted(_VALID_KINDS)}")

        source = _check_str_list(raw_term.get("source"), f"{term_id}.source")
        preferred = _check_lang_variants(
            raw_term.get("preferred"), f"{term_id}.preferred", allow_wildcard=False
        )
        missing_pref = sorted(_KNOWN_LANGUAGES - set(preferred.keys()))
        if missing_pref:
            raise GlossaryError(f"{term_id}.preferred: missing languages {missing_pref}")

        forbidden: dict[str, tuple[str, ...]] = {}
        if "forbidden" in raw_term:
            forbidden = _check_lang_variants(
                raw_term["forbidden"], f"{term_id}.forbidden", allow_wildcard=True
            )

        forbidden_exact: dict[str, tuple[str, ...]] = {}
        if "forbidden_exact" in raw_term:
            forbidden_exact = _check_lang_variants(
                raw_term["forbidden_exact"], f"{term_id}.forbidden_exact", allow_wildcard=True
            )

        for lang in ADR_0009_LANGUAGES:
            pref_lower = {p.lower() for p in preferred[lang]}
            for bad in forbidden.get(lang, ()) + forbidden.get("*", ()):
                if bad.lower() in pref_lower:
                    raise GlossaryError(
                        f"{term_id}: {bad!r} is both preferred and forbidden for {lang}"
                    )
            pref_exact = set(preferred[lang])
            for bad in forbidden_exact.get(lang, ()) + forbidden_exact.get("*", ()):
                if bad in pref_exact:
                    raise GlossaryError(
                        f"{term_id}: {bad!r} is both preferred and forbidden_exact for {lang}"
                    )

        always_check = raw_term.get("always_check_forbidden", False)
        if not isinstance(always_check, bool):
            raise GlossaryError(f"{term_id}.always_check_forbidden: must be a boolean")

        notes = raw_term.get("notes", "")
        if not isinstance(notes, str):
            raise GlossaryError(f"{term_id}.notes: must be a string")

        terms.append(
            Term(
                id=term_id,
                kind=kind,
                source=source,
                preferred=preferred,
                forbidden=forbidden,
                forbidden_exact=forbidden_exact,
                always_check_forbidden=always_check,
                notes=notes,
            )
        )

    return Glossary(version=1, languages=tuple(raw_langs), terms=tuple(terms))


def load_glossary(path: Path) -> Glossary:
    """Safely load and validate a TOML glossary file."""
    text = read_text_safe(path, MAX_GLOSSARY_BYTES)
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise GlossaryError(f"invalid TOML in {path}: {exc}") from exc
    return validate_glossary_data(data)


def strip_technical(text: str) -> str:
    """Remove URLs, paths, format placeholders, and HTML/Pango tags before matching."""
    return _TECHNICAL_RE.sub(" ", text)


def _matches_whole_word(text: str, phrase: str, case_sensitive: bool = False) -> bool:
    flags = 0 if case_sensitive else re.IGNORECASE
    pattern = r"(?<!\w)" + re.escape(phrase) + r"(?!\w)"
    return re.search(pattern, text, flags=flags) is not None


def _matches_stem(text: str, stem: str) -> bool:
    pattern = r"(?<!\w)" + re.escape(stem)
    return re.search(pattern, text, flags=re.IGNORECASE) is not None


def _source_triggered(entry: POEntry, term: Term) -> bool:
    src_text = strip_technical(entry.msgid)
    if entry.msgid_plural:
        src_text = src_text + " " + strip_technical(entry.msgid_plural)
    return any(_matches_whole_word(src_text, s, case_sensitive=False) for s in term.source)


def _is_exact_label(entry: POEntry, term: Term) -> bool:
    normalized = strip_technical(entry.msgid).strip().rstrip("….:?!").strip().lower()
    return normalized in {s.lower() for s in term.source}


def check_catalog(
    catalog: Catalog,
    glossary: Glossary,
    *,
    include_fuzzy: bool = False,
    strict_preferred: bool = False,
) -> tuple[list[Finding], int, int]:
    """Check one parsed ``.po`` catalogue against the glossary.

    Returns ``(findings, entries_checked, fuzzy_skipped)``.
    """
    lang = catalog.language
    if lang not in _KNOWN_LANGUAGES:
        return ([], 0, 0)

    findings: list[Finding] = []
    entries_checked = 0
    fuzzy_skipped = 0

    for entry in catalog.entries:
        if entry.is_header:
            continue
        if entry.is_fuzzy and not include_fuzzy:
            fuzzy_skipped += 1
            continue
        translations = entry.translations()
        if not translations:
            continue
        entries_checked += 1

        for term in glossary.terms:
            triggered = _source_triggered(entry, term)
            for tr in translations:
                cleaned = strip_technical(tr)

                if triggered or term.always_check_forbidden:
                    bad_ci = term.forbidden.get(lang, ()) + term.forbidden.get("*", ())
                    for bad in bad_ci:
                        if _matches_whole_word(cleaned, bad, case_sensitive=False):
                            pref_hint = ", ".join(term.preferred[lang][:2])
                            findings.append(
                                Finding(
                                    kind="forbidden",
                                    language=lang,
                                    path=catalog.path,
                                    line=entry.line,
                                    term_id=term.id,
                                    msgid=entry.msgid,
                                    msgstr=tr,
                                    detail=f"forbidden variant '{bad}' (prefer: {pref_hint})",
                                )
                            )
                    bad_exact = term.forbidden_exact.get(lang, ()) + term.forbidden_exact.get(
                        "*", ()
                    )
                    for bad in bad_exact:
                        if _matches_whole_word(cleaned, bad, case_sensitive=True):
                            pref_hint = ", ".join(term.preferred[lang][:2])
                            findings.append(
                                Finding(
                                    kind="forbidden",
                                    language=lang,
                                    path=catalog.path,
                                    line=entry.line,
                                    term_id=term.id,
                                    msgid=entry.msgid,
                                    msgstr=tr,
                                    detail=f"forbidden spelling '{bad}' (prefer: {pref_hint})",
                                )
                            )

                if triggered and (
                    term.kind == "do_not_translate"
                    or strict_preferred
                    or _is_exact_label(entry, term)
                ):
                    stems = term.preferred[lang]
                    if not any(_matches_stem(cleaned, stem) for stem in stems):
                        pref_hint = ", ".join(stems[:3])
                        findings.append(
                            Finding(
                                kind="missing_preferred",
                                language=lang,
                                path=catalog.path,
                                line=entry.line,
                                term_id=term.id,
                                msgid=entry.msgid,
                                msgstr=tr,
                                detail=f"expected preferred term ({pref_hint})",
                            )
                        )

    return (findings, entries_checked, fuzzy_skipped)


def discover_po_files(root: Path) -> list[Path]:
    """Find regular ``.po`` files under ``root`` without following directory symlinks."""
    if root.is_symlink():
        raise InputError(f"root path must not be a symlink: {root}")
    if not root.is_dir():
        raise InputError(f"root path is not a directory: {root}")

    found: list[Path] = []
    root_resolved = root.resolve()

    def walk(current: Path, depth: int) -> None:
        if depth > MAX_DIR_DEPTH:
            raise InputError(f"directory nesting exceeds {MAX_DIR_DEPTH} levels: {current}")
        try:
            items = sorted(os.scandir(current), key=lambda e: e.name)
        except OSError as exc:
            raise InputError(f"cannot read directory {current}: {exc}") from exc
        for entry in items:
            if entry.is_symlink():
                if entry.name.endswith(".po"):
                    raise InputError(f"symlinked .po file is not allowed: {entry.path}")
                continue
            if entry.is_dir(follow_symlinks=False):
                if entry.name in _SKIP_DIRS:
                    continue
                walk(Path(entry.path), depth + 1)
            elif entry.name.endswith(".po"):
                found.append(Path(entry.path))
                if len(found) > MAX_FILES:
                    raise InputError(f"too many .po files (exceeds {MAX_FILES})")

    walk(root_resolved, 0)
    return found


def _find_inconsistencies(
    catalogs: Sequence[Catalog],
    *,
    include_fuzzy: bool,
) -> list[Finding]:
    """Detect the same ``(msgctxt, msgid)`` translated differently within one language."""
    seen: dict[tuple[str, str, str], dict[str, list[tuple[str, int]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for cat in catalogs:
        if cat.language not in _KNOWN_LANGUAGES:
            continue
        for entry in cat.entries:
            if entry.is_header or entry.msgstr_plural:
                continue
            if entry.is_fuzzy and not include_fuzzy:
                continue
            if not entry.msgstr:
                continue
            seen[(cat.language, entry.msgctxt, entry.msgid)][entry.msgstr].append(
                (cat.path, entry.line)
            )

    findings: list[Finding] = []
    for (lang, _msgctxt, msgid), variants in sorted(seen.items()):
        if len(variants) < 2:
            continue
        all_paths = {p for locs in variants.values() for p, _ in locs}
        if len(all_paths) < 2:
            continue
        sorted_variants = sorted(variants.items(), key=lambda kv: (-len(kv[1]), kv[0]))
        first_tr, first_locs = sorted_variants[0]
        first_path, first_line = first_locs[0]
        alt_summary = " / ".join(f"'{tr}'" for tr, _ in sorted_variants[:4])
        findings.append(
            Finding(
                kind="inconsistent",
                language=lang,
                path=first_path,
                line=first_line,
                term_id="consistency",
                msgid=msgid,
                msgstr=first_tr,
                detail=f"{len(variants)} variants across files: {alt_summary}",
            )
        )
    return findings


def scan_paths(
    po_paths: Sequence[Path],
    glossary: Glossary,
    *,
    root: Path | None = None,
    lang_filter: set[str] | None = None,
    include_fuzzy: bool = False,
    strict_preferred: bool = False,
    check_consistency: bool = True,
) -> Report:
    """Parse and check all given ``.po`` files against ``glossary``."""
    catalogs: list[Catalog] = []
    all_findings: list[Finding] = []
    total_entries = 0
    total_fuzzy = 0
    total_obsolete = 0
    langs: set[str] = set()

    for path in po_paths:
        lang = path.stem
        if lang_filter is not None and lang not in lang_filter:
            continue
        display_path = str(path)
        if root is not None:
            try:
                display_path = path.resolve().relative_to(root.resolve()).as_posix()
            except ValueError:
                display_path = str(path)
        text = read_text_safe(path, MAX_PO_BYTES)
        cat = parse_po(text, path=display_path, language=lang)
        catalogs.append(cat)
        langs.add(cat.language)
        total_obsolete += cat.obsolete_count
        findings, checked, fuzzy = check_catalog(
            cat,
            glossary,
            include_fuzzy=include_fuzzy,
            strict_preferred=strict_preferred,
        )
        all_findings.extend(findings)
        total_entries += checked
        total_fuzzy += fuzzy

    if check_consistency and len(catalogs) > 1:
        all_findings.extend(_find_inconsistencies(catalogs, include_fuzzy=include_fuzzy))

    all_findings.sort(key=lambda f: (f.language, f.kind, f.path, f.line, f.term_id))
    return Report(
        files_scanned=len(catalogs),
        entries_checked=total_entries,
        fuzzy_skipped=total_fuzzy,
        obsolete_skipped=total_obsolete,
        languages_scanned=tuple(sorted(langs)),
        findings=tuple(all_findings),
    )


def render_markdown(report: Report) -> str:
    """Render a sanitized Markdown report."""
    lines: list[str] = [
        "# Vilna OS Glossary Check Report",
        "",
        "| Metric | Value |",
        "| --- | ---: |",
        f"| Files scanned | {report.files_scanned} |",
        f"| Entries checked | {report.entries_checked} |",
        f"| Fuzzy skipped | {report.fuzzy_skipped} |",
        f"| Obsolete skipped | {report.obsolete_skipped} |",
        f"| Languages | {len(report.languages_scanned)} |",
        f"| Total findings | {len(report.findings)} |",
        "",
    ]

    if not report.findings:
        lines.append("No glossary or consistency findings.")
        return "\n".join(lines) + "\n"

    by_lang: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for f in report.findings:
        by_lang[f.language][f.kind] += 1

    lines.extend(
        [
            "## Findings by language",
            "",
            "| Language | Forbidden | Missing preferred | Inconsistent | Total |",
            "| --- | ---: | ---: | ---: | ---: |",
        ]
    )
    for lang in sorted(by_lang):
        c = by_lang[lang]
        tot = sum(c.values())
        lines.append(
            f"| {shown(lang, 24)} | {c.get('forbidden', 0)} "
            f"| {c.get('missing_preferred', 0)} | {c.get('inconsistent', 0)} | {tot} |"
        )
    lines.append("")

    bt = chr(96)
    lines.extend(
        [
            "## Details",
            "",
            "| Lang | Kind | Location | Term | msgid | msgstr | Detail |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    for f in report.findings:
        loc = f"{shown(f.path, 80)}:{f.line}"
        lines.append(
            f"| {shown(f.language, 24)} "
            f"| {shown(f.kind, 24)} "
            f"| {bt}{loc}{bt} "
            f"| {bt}{shown(f.term_id, 40)}{bt} "
            f"| {shown(f.msgid, 60)} "
            f"| {shown(f.msgstr, 60)} "
            f"| {shown(f.detail, 100)} |"
        )
    return "\n".join(lines) + "\n"


def render_json(report: Report) -> str:
    """Render a JSON report."""
    payload = {
        "files_scanned": report.files_scanned,
        "entries_checked": report.entries_checked,
        "fuzzy_skipped": report.fuzzy_skipped,
        "obsolete_skipped": report.obsolete_skipped,
        "languages_scanned": list(report.languages_scanned),
        "total_findings": len(report.findings),
        "findings": [
            {
                "kind": f.kind,
                "language": f.language,
                "path": f.path,
                "line": f.line,
                "term_id": f.term_id,
                "msgid": f.msgid,
                "msgstr": f.msgstr,
                "detail": f.detail,
            }
            for f in report.findings
        ],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def _build_parser() -> argparse.ArgumentParser:
    default_glossary = Path(__file__).resolve().parent / "glossary.toml"
    default_root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(
        prog="glossary_check.py",
        description="Check gettext .po catalogues against the 15-language Vilna OS glossary.",
    )
    parser.add_argument(
        "paths",
        nargs="*",
        type=Path,
        help="Optional .po files to check (default: discover all .po under --root).",
    )
    parser.add_argument(
        "--glossary",
        type=Path,
        default=default_glossary,
        help=f"Path to glossary TOML (default: {default_glossary}).",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=default_root,
        help="Repository root for discovering .po files.",
    )
    parser.add_argument(
        "--lang",
        action="append",
        dest="langs",
        help="Restrict check to specific language code(s) (repeatable).",
    )
    parser.add_argument(
        "--format",
        choices=("markdown", "json"),
        default="markdown",
        help="Report output format (default: markdown).",
    )
    parser.add_argument(
        "--include-fuzzy",
        action="store_true",
        help="Include entries marked '#, fuzzy'.",
    )
    parser.add_argument(
        "--strict-preferred",
        action="store_true",
        help="Require preferred terms in all sentences, not just proper names and exact UI labels.",
    )
    parser.add_argument(
        "--no-consistency",
        action="store_true",
        help="Skip cross-file consistency check.",
    )
    parser.add_argument(
        "--validate-glossary-only",
        action="store_true",
        help="Validate the glossary TOML file and exit without scanning .po files.",
    )
    parser.add_argument(
        "--enable",
        action="store_true",
        help=f"Enable the check (alternative to {ENV_FLAG}=1).",
    )
    return parser


def main(
    argv: Sequence[str] | None = None,
    env: dict[str, str] | None = None,
) -> int:
    """CLI entry point. Returns exit code 0 (clean), 1 (findings), or 2 (error/disabled)."""
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2

    if not is_enabled(env=env, enable_flag=args.enable):
        print(
            f"glossary_check is disabled by default; set {ENV_FLAG}=1 or pass --enable.",
            file=sys.stderr,
        )
        return 2

    try:
        glossary = load_glossary(args.glossary)
    except (InputError, GlossaryError) as exc:
        print(f"error: {shown(str(exc), 200)}", file=sys.stderr)
        return 2

    if args.validate_glossary_only:
        print(
            f"glossary OK: {len(glossary.terms)} terms across {len(glossary.languages)} languages"
        )
        return 0

    lang_filter: set[str] | None = None
    if args.langs:
        unknown = sorted(set(args.langs) - _KNOWN_LANGUAGES)
        if unknown:
            print(f"error: unknown language(s): {', '.join(unknown)}", file=sys.stderr)
            return 2
        lang_filter = set(args.langs)

    try:
        po_paths = list(args.paths) if args.paths else discover_po_files(args.root)
        report = scan_paths(
            po_paths,
            glossary,
            root=args.root,
            lang_filter=lang_filter,
            include_fuzzy=args.include_fuzzy,
            strict_preferred=args.strict_preferred,
            check_consistency=not args.no_consistency,
        )
    except (InputError, POParseError) as exc:
        print(f"error: {shown(str(exc), 200)}", file=sys.stderr)
        return 2

    output = render_json(report) if args.format == "json" else render_markdown(report)
    sys.stdout.write(output)
    return 1 if report.findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
