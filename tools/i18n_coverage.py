#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Report i18n translation coverage across repository components and languages (D210).

Scans gettext ``.po`` catalogues under a repository root and counts, for each
``(component, language)`` pair:

- total translatable entries (excluding the PO header and obsolete ``#~`` entries),
- untranslated entries (empty ``msgstr`` or any empty plural ``msgstr[i]``),
- fuzzy entries (flagged with ``#, fuzzy``),
- entries with mismatched placeholders (printf ``%s`` / ``%(name)s`` / ``%1$s`` and
  Python brace ``{}`` / ``{0}`` / ``{name}``; including swapped positional order),
- PO syntax errors.

Outputs a Markdown table (default) or JSON.

The CLI is guarded by ``VILNA_I18N_COVERAGE=1`` (off by default) or ``--enable``;
``--help`` works always.

Exit codes:
    0  clean (no untranslated, fuzzy, placeholder-mismatch, or syntax issues;
       and no missing language catalogues when ``--fail-on-missing`` is set)
    1  coverage or placeholder issues found
    2  usage error, disabled by default flag, or unreadable/oversized/symlinked input
"""

from __future__ import annotations

import argparse
import gettext
import json
import os
import re
import stat
import sys
import unicodedata
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_ = gettext.gettext

__all__ = [
    "ENV_FLAG",
    "MAX_DIR_DEPTH",
    "MAX_ENTRIES",
    "MAX_FILE_BYTES",
    "MAX_FILES",
    "MAX_LINE_LENGTH",
    "Catalog",
    "CoverageReport",
    "Entry",
    "FileCoverage",
    "InputError",
    "PlaceholderIssue",
    "analyze_catalog",
    "check_entry_placeholders",
    "component_of",
    "discover_po_files",
    "extract_placeholders",
    "is_enabled",
    "main",
    "parse_po",
    "render_json",
    "render_markdown",
    "scan_repo",
    "shown",
]

ENV_FLAG = "VILNA_I18N_COVERAGE"

MAX_FILE_BYTES = 2 * 1024 * 1024  # 2 MiB per .po file
MAX_LINE_LENGTH = 65_536  # 64 KiB per line
MAX_ENTRIES = 50_000  # max entries per .po file
MAX_FILES = 2_000  # max .po files per scan
MAX_DIR_DEPTH = 12  # max directory depth below root

SKIP_DIRS = frozenset(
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

NUMERIC_NAMES = frozenset({"n", "count", "num", "number", "total", "amount", "len", "length"})

# Printf specifiers: optional positional (1$), optional Python mapping (%(name)s),
# flags, width, precision, length modifier, conversion char.
PRINTF_RE = (
    r"%(?:\d+\$)?(?:\([^()]*\))?[-+#0]*(?:\d+|\*)?(?:\.(?:\d+|\*))?"
    r"(?:hh|h|ll|l|L|q|j|z|t)?[diouxXeEfFgGcrsaAp]"
)
BRACE_RE = r"\{[A-Za-z0-9_]*(?:\.\w+|\[[^\[\]{}]*\])*(?:![rsa])?(?::[^{}]*)?\}"
PLACEHOLDER_RE = re.compile(rf"%%|\{{\{{|\}}\}}|(?P<printf>{PRINTF_RE})|(?P<brace>{BRACE_RE})")
UNNAMED_BRACE_RE = re.compile(r"^\{(?:![rsa])?(?::[^{}]*)?\}$")
NUMBERED_PRINTF_RE = re.compile(r"^%\d+\$")

KEYWORD_RE = re.compile(r'^(msgctxt|msgid_plural|msgid|msgstr)(?:\[(\d+)\])?[ \t]*(".*")[ \t]*$')

ESCAPES: dict[str, str] = {
    "n": "\n",
    "t": "\t",
    "r": "\r",
    "a": "\a",
    "b": "\b",
    "f": "\f",
    "v": "\v",
    '"': '"',
    "\\": "\\",
    "'": "'",
    "?": "?",
}

BIDI_CHARS = frozenset("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\u200e\u200f\u061c")


class InputError(Exception):
    """Raised when an input path, file, or limit prevents scanning."""


@dataclass
class Entry:
    """One parsed gettext entry."""

    line: int
    msgctxt: str | None = None
    msgid: str = ""
    msgid_plural: str | None = None
    msgstr: dict[int, str] = field(default_factory=dict)
    flags: frozenset[str] = field(default_factory=frozenset)


@dataclass
class Catalog:
    """Parsed gettext catalogue."""

    entries: list[Entry] = field(default_factory=list)
    syntax_errors: list[tuple[int, str]] = field(default_factory=list)
    obsolete: int = 0


@dataclass(frozen=True)
class PlaceholderIssue:
    """Details of one placeholder mismatch on a single entry."""

    line: int
    msgid: str
    plural_index: int | None
    detail: str


@dataclass(frozen=True)
class FileCoverage:
    """Coverage metrics for one ``(component, language)`` catalogue."""

    component: str
    language: str
    path: str
    total: int
    translated: int
    untranslated: int
    fuzzy: int
    placeholder_mismatches: int
    syntax_errors: int
    obsolete: int
    issues: tuple[PlaceholderIssue, ...] = ()

    @property
    def coverage_pct(self) -> float:
        if self.total == 0:
            return 100.0
        return round((self.translated / self.total) * 100.0, 1)

    @property
    def has_problems(self) -> bool:
        return (
            self.untranslated > 0
            or self.fuzzy > 0
            or self.placeholder_mismatches > 0
            or self.syntax_errors > 0
        )


@dataclass(frozen=True)
class CoverageReport:
    """Full repository coverage report."""

    rows: tuple[FileCoverage, ...]
    missing_by_component: dict[str, tuple[str, ...]]
    expected_languages: tuple[str, ...]

    @property
    def total_entries(self) -> int:
        return sum(r.total for r in self.rows)

    @property
    def total_translated(self) -> int:
        return sum(r.translated for r in self.rows)

    @property
    def total_untranslated(self) -> int:
        return sum(r.untranslated for r in self.rows)

    @property
    def total_fuzzy(self) -> int:
        return sum(r.fuzzy for r in self.rows)

    @property
    def total_placeholder_mismatches(self) -> int:
        return sum(r.placeholder_mismatches for r in self.rows)

    @property
    def total_syntax_errors(self) -> int:
        return sum(r.syntax_errors for r in self.rows)

    @property
    def coverage_pct(self) -> float:
        if self.total_entries == 0:
            return 100.0
        return round((self.total_translated / self.total_entries) * 100.0, 1)

    def has_problems(self, *, fail_on_missing: bool = False) -> bool:
        if any(r.has_problems for r in self.rows):
            return True
        return fail_on_missing and bool(self.missing_by_component)


def shown(text: str, *, limit: int = 80, escape_md: bool = True) -> str:
    """Sanitize untrusted text for terminal/Markdown display."""
    cleaned: list[str] = []
    for ch in text:
        if ch in BIDI_CHARS:
            continue
        if ch in ("\n", "\r", "\t"):
            cleaned.append(" ")
            continue
        cat = unicodedata.category(ch)
        if cat.startswith("C"):
            continue
        cleaned.append(ch)
    out = "".join(cleaned).strip()
    if len(out) > limit:
        out = out[: limit - 1] + "…"
    if escape_md:
        out = out.replace("\\", "\\\\").replace("|", "\\|").replace("`", "\\`")
    return out


def is_enabled(env: dict[str, str] | os._Environ[str] | None = None, *, flag: bool = False) -> bool:
    """Return True if the CLI is enabled via ``--enable`` or ``VILNA_I18N_COVERAGE=1``."""
    if flag:
        return True
    source = os.environ if env is None else env
    return source.get(ENV_FLAG, "").strip() == "1"


def unquote(raw: str) -> tuple[str, str | None]:
    """Decode one PO double-quoted string literal."""
    if len(raw) < 2 or raw[0] != '"' or raw[-1] != '"':
        return "", _("unterminated string literal")
    inner = raw[1:-1]
    out: list[str] = []
    i = 0
    n = len(inner)
    while i < n:
        ch = inner[i]
        if ch == '"':
            return "", _("unescaped quote inside string literal")
        if ch != "\\":
            out.append(ch)
            i += 1
            continue
        i += 1
        if i >= n:
            return "", _("trailing backslash in string literal")
        nxt = inner[i]
        if nxt in ESCAPES:
            out.append(ESCAPES[nxt])
            i += 1
        elif nxt in "01234567":
            j = i
            while j < n and j < i + 3 and inner[j] in "01234567":
                j += 1
            val = int(inner[i:j], 8)
            if val > 0x10FFFF:
                return "", _("octal escape out of range")
            out.append(chr(val))
            i = j
        elif nxt == "x":
            j = i + 1
            while j < n and inner[j] in "0123456789abcdefABCDEF" and j < i + 3:
                j += 1
            if j == i + 1:
                return "", _("invalid hex escape")
            out.append(chr(int(inner[i + 1 : j], 16)))
            i = j
        else:
            return "", _("unknown escape sequence")
    return "".join(out), None


def _append_piece(entry: Entry, target: tuple[str, int], piece: str) -> None:
    kind, idx = target
    if kind == "msgctxt":
        entry.msgctxt = (entry.msgctxt or "") + piece
    elif kind == "msgid":
        entry.msgid += piece
    elif kind == "msgid_plural":
        entry.msgid_plural = (entry.msgid_plural or "") + piece
    elif kind == "msgstr":
        entry.msgstr[idx] = entry.msgstr.get(idx, "") + piece


def parse_po(text: str, *, max_entries: int = MAX_ENTRIES) -> Catalog:
    """Parse PO file text; syntax errors are recorded rather than raising."""
    if "\x00" in text:
        raise InputError(_("NUL byte found in PO file"))

    cat = Catalog()
    cur: Entry | None = None
    pending_flags: set[str] = set()
    target: tuple[str, int] | None = None

    def close() -> None:
        nonlocal cur, target
        if cur is not None:
            if not cur.msgstr:
                cat.syntax_errors.append((cur.line, _("entry without msgstr")))
            cat.entries.append(cur)
            if len(cat.entries) > max_entries:
                raise InputError(_("PO file exceeds maximum entry limit"))
        cur = None
        target = None

    def start(line_no: int) -> Entry:
        nonlocal cur
        cur = Entry(line=line_no, flags=frozenset(pending_flags))
        pending_flags.clear()
        return cur

    for line_no, raw in enumerate(text.split("\n"), start=1):
        if len(raw) > MAX_LINE_LENGTH:
            raise InputError(_("PO file contains a line exceeding maximum length"))
        stripped = raw.strip()
        if not stripped:
            close()
            continue
        if stripped.startswith("#~"):
            close()
            if re.match(r"#~\s*msgid\s", stripped):
                cat.obsolete += 1
            continue
        if stripped.startswith("#"):
            if cur is not None and cur.msgstr:
                close()
            if stripped.startswith("#,"):
                for item in stripped[2:].split(","):
                    flag = item.strip()
                    if flag:
                        pending_flags.add(flag)
            target = None
            continue
        if stripped.startswith('"'):
            if target is None or cur is None:
                cat.syntax_errors.append((line_no, _("string literal without preceding keyword")))
                continue
            piece, err = unquote(stripped)
            if err:
                cat.syntax_errors.append((line_no, err))
                continue
            _append_piece(cur, target, piece)
            continue

        match = KEYWORD_RE.match(stripped)
        if not match:
            cat.syntax_errors.append((line_no, _("unrecognized line")))
            continue

        kw, idx_str, literal = match.group(1), match.group(2), match.group(3)
        piece, err = unquote(literal)
        if err:
            cat.syntax_errors.append((line_no, err))
            continue

        if kw == "msgctxt":
            if cur is not None:
                close()
            cur = start(line_no)
            cur.msgctxt = piece
            target = ("msgctxt", 0)
        elif kw == "msgid":
            if cur is None or cur.msgid or cur.msgstr or cur.msgid_plural is not None:
                close()
                cur = start(line_no)
            cur.msgid = piece
            target = ("msgid", 0)
        elif kw == "msgid_plural":
            if cur is None:
                cat.syntax_errors.append((line_no, _("msgid_plural without msgid")))
                cur = start(line_no)
            cur.msgid_plural = piece
            target = ("msgid_plural", 0)
        elif kw == "msgstr":
            if cur is None:
                cat.syntax_errors.append((line_no, _("msgstr without msgid")))
                cur = start(line_no)
            if idx_str is not None:
                idx = int(idx_str)
                if cur.msgid_plural is None:
                    cat.syntax_errors.append((line_no, _("indexed msgstr without msgid_plural")))
                if idx in cur.msgstr:
                    cat.syntax_errors.append((line_no, _("duplicate msgstr index")))
                cur.msgstr[idx] = piece
                target = ("msgstr", idx)
            else:
                if cur.msgid_plural is not None:
                    cat.syntax_errors.append((line_no, _("unindexed msgstr for plural entry")))
                if 0 in cur.msgstr:
                    cat.syntax_errors.append((line_no, _("duplicate msgstr")))
                cur.msgstr[0] = piece
                target = ("msgstr", 0)

    close()
    return cat


def extract_placeholders(
    text: str, flags: frozenset[str] = frozenset()
) -> tuple[Counter[str], list[str], list[str]]:
    """Extract placeholder multiset plus positional printf and unnamed brace sequences.

    Escaped ``%%``, ``{{{{``, and ``}}}}`` are skipped. Respects ``no-c-format``,
    ``no-python-format``, and ``no-python-brace-format`` flags.
    """
    skip_printf = "no-c-format" in flags or "no-python-format" in flags
    skip_brace = "no-python-brace-format" in flags

    counts: Counter[str] = Counter()
    pos_printf: list[str] = []
    pos_brace: list[str] = []

    for m in PLACEHOLDER_RE.finditer(text):
        p = m.group("printf")
        if p and not skip_printf:
            counts[p] += 1
            if not p.startswith("%(") and not NUMBERED_PRINTF_RE.match(p):
                pos_printf.append(p)
            continue
        b = m.group("brace")
        if b and not skip_brace:
            counts[b] += 1
            if UNNAMED_BRACE_RE.match(b):
                pos_brace.append(b)
    return counts, pos_printf, pos_brace


def _is_numeric_placeholder(token: str) -> bool:
    if token.startswith("%"):
        return token[-1] in "diouxXeEfFgG"
    inner = token[1:-1]
    name, _, spec = inner.partition(":")
    name = name.partition("!")[0]
    return name == "" or name.isdigit() or name in NUMERIC_NAMES or spec[-1:] in set("dfeEgGnxXob%")


def _format_diff(missing: Counter[str], extra: Counter[str]) -> str:
    parts: list[str] = []
    if missing:
        parts.append("missing " + ", ".join(sorted(missing.elements())))
    if extra:
        parts.append("extra " + ", ".join(sorted(extra.elements())))
    return "; ".join(parts)


def check_entry_placeholders(entry: Entry) -> list[PlaceholderIssue]:
    """Return placeholder mismatch issues for one non-header entry."""
    issues: list[PlaceholderIssue] = []
    if entry.msgid == "":
        return issues

    is_plural = entry.msgid_plural is not None
    for idx, translation in sorted(entry.msgstr.items()):
        if translation == "":
            continue
        source = entry.msgid_plural if is_plural else entry.msgid
        assert source is not None

        want, want_p_seq, want_b_seq = extract_placeholders(source, entry.flags)
        got, got_p_seq, got_b_seq = extract_placeholders(translation, entry.flags)
        missing = want - got
        extra = got - want

        if is_plural and idx == 0:
            # Singular form may spell out the number ("One file" instead of "{n} files")
            # or use placeholders from msgid instead of msgid_plural.
            numeric = Counter({k: v for k, v in missing.items() if _is_numeric_placeholder(k)})
            missing -= numeric
            singular_want, _, _ = extract_placeholders(entry.msgid, entry.flags)
            extra -= singular_want

        if missing or extra:
            issues.append(
                PlaceholderIssue(
                    line=entry.line,
                    msgid=entry.msgid,
                    plural_index=idx if is_plural else None,
                    detail=_format_diff(missing, extra),
                )
            )
            continue

        # Even with matching multisets, swapped positional printf or unnamed brace
        # placeholders break formatting at runtime.
        if (
            want_p_seq
            and got_p_seq
            and len(want_p_seq) == len(got_p_seq)
            and want_p_seq != got_p_seq
        ):
            issues.append(
                PlaceholderIssue(
                    line=entry.line,
                    msgid=entry.msgid,
                    plural_index=idx if is_plural else None,
                    detail=(
                        f"positional printf order differs: "
                        f"expected {', '.join(want_p_seq)}, got {', '.join(got_p_seq)}"
                    ),
                )
            )
        elif (
            want_b_seq
            and got_b_seq
            and len(want_b_seq) == len(got_b_seq)
            and want_b_seq != got_b_seq
        ):
            issues.append(
                PlaceholderIssue(
                    line=entry.line,
                    msgid=entry.msgid,
                    plural_index=idx if is_plural else None,
                    detail=(
                        f"positional brace order differs: "
                        f"expected {', '.join(want_b_seq)}, got {', '.join(got_b_seq)}"
                    ),
                )
            )

    return issues


def component_of(rel_path: Path) -> str:
    """Derive a human-readable component name from a relative ``.po`` path."""
    parts = rel_path.parts[:-1]
    if not parts:
        return "."
    for marker in ("src", "po", "locale", "locales"):
        if marker in parts:
            idx = parts.index(marker)
            if idx > 0:
                return "/".join(parts[:idx])
    return parts[0]


def _read_regular_file(path: Path, *, max_bytes: int = MAX_FILE_BYTES) -> str:
    """Read a regular UTF-8 file, refusing symlinks and oversized files."""
    try:
        st = os.lstat(path)
    except OSError as err:
        raise InputError(_("cannot stat file: %(err)s") % {"err": err}) from err
    if stat.S_ISLNK(st.st_mode):
        raise InputError(_("refusing symlink: %(path)s") % {"path": path})
    if not stat.S_ISREG(st.st_mode):
        raise InputError(_("not a regular file: %(path)s") % {"path": path})
    if st.st_size > max_bytes:
        raise InputError(_("file exceeds size limit: %(path)s") % {"path": path})

    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError as err:
        raise InputError(_("cannot open file: %(err)s") % {"err": err}) from err

    chunks: list[bytes] = []
    total = 0
    try:
        while True:
            chunk = os.read(fd, 65_536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise InputError(_("file exceeds size limit: %(path)s") % {"path": path})
            chunks.append(chunk)
    finally:
        os.close(fd)

    data = b"".join(chunks)
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as err:
        raise InputError(_("file is not valid UTF-8: %(path)s") % {"path": path}) from err


def discover_po_files(
    root: Path,
    *,
    max_depth: int = MAX_DIR_DEPTH,
    max_files: int = MAX_FILES,
) -> list[Path]:
    """Find all regular ``.po`` files under ``root``, refusing symlinks and deep trees."""
    try:
        root_st = os.lstat(root)
    except OSError as err:
        raise InputError(_("root path does not exist: %(err)s") % {"err": err}) from err
    if stat.S_ISLNK(root_st.st_mode) or not stat.S_ISDIR(root_st.st_mode):
        raise InputError(_("root path must be a real directory"))

    found: list[Path] = []
    stack: list[tuple[Path, int]] = [(root, 0)]

    while stack:
        current, depth = stack.pop()
        if depth > max_depth:
            raise InputError(_("directory tree exceeds maximum depth"))
        try:
            with os.scandir(current) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError as err:
            raise InputError(_("cannot read directory: %(err)s") % {"err": err}) from err

        subdirs: list[tuple[Path, int]] = []
        for de in entries:
            if de.name in SKIP_DIRS:
                continue
            p = Path(de.path)
            if de.is_symlink():
                if de.name.endswith(".po"):
                    raise InputError(_("refusing symlinked PO file: %(path)s") % {"path": p})
                continue
            if de.is_dir(follow_symlinks=False):
                subdirs.append((p, depth + 1))
            elif de.is_file(follow_symlinks=False) and de.name.endswith(".po"):
                found.append(p)
                if len(found) > max_files:
                    raise InputError(_("too many PO files found"))
        stack.extend(reversed(subdirs))

    found.sort()
    return found


def analyze_catalog(
    component: str,
    language: str,
    rel_path: str,
    text: str,
    *,
    max_entries: int = MAX_ENTRIES,
) -> FileCoverage:
    """Compute coverage metrics for one PO catalogue text."""
    cat = parse_po(text, max_entries=max_entries)
    total = 0
    translated = 0
    untranslated = 0
    fuzzy = 0
    placeholder_mismatches = 0
    issues: list[PlaceholderIssue] = []

    for entry in cat.entries:
        if entry.msgid == "":
            continue
        total += 1
        is_fuzzy = "fuzzy" in entry.flags
        if entry.msgid_plural is not None:
            is_untranslated = (not entry.msgstr) or any(v == "" for v in entry.msgstr.values())
        else:
            is_untranslated = entry.msgstr.get(0, "") == ""

        if is_untranslated:
            untranslated += 1
        if is_fuzzy:
            fuzzy += 1
        if not is_untranslated and not is_fuzzy:
            translated += 1

        entry_issues = check_entry_placeholders(entry)
        if entry_issues:
            placeholder_mismatches += 1
            issues.extend(entry_issues)

    return FileCoverage(
        component=component,
        language=language,
        path=rel_path,
        total=total,
        translated=translated,
        untranslated=untranslated,
        fuzzy=fuzzy,
        placeholder_mismatches=placeholder_mismatches,
        syntax_errors=len(cat.syntax_errors),
        obsolete=cat.obsolete,
        issues=tuple(issues),
    )


def scan_repo(
    root: Path,
    *,
    component_filter: str | None = None,
    lang_filter: str | None = None,
    expected_langs: Sequence[str] | None = None,
    max_depth: int = MAX_DIR_DEPTH,
    max_files: int = MAX_FILES,
    max_bytes: int = MAX_FILE_BYTES,
    max_entries: int = MAX_ENTRIES,
) -> CoverageReport:
    """Scan ``root`` for ``.po`` files and build a :class:`CoverageReport`."""
    po_paths = discover_po_files(root, max_depth=max_depth, max_files=max_files)
    all_rows: list[FileCoverage] = []
    langs_by_component: dict[str, set[str]] = {}
    all_languages: set[str] = set()

    for po_path in po_paths:
        rel = po_path.relative_to(root)
        comp = component_of(rel)
        lang = po_path.stem
        all_languages.add(lang)
        langs_by_component.setdefault(comp, set()).add(lang)

        if component_filter and comp != component_filter:
            continue
        if lang_filter and lang != lang_filter:
            continue

        text = _read_regular_file(po_path, max_bytes=max_bytes)
        all_rows.append(analyze_catalog(comp, lang, rel.as_posix(), text, max_entries=max_entries))

    all_rows.sort(key=lambda r: (r.component, r.language, r.path))

    if expected_langs is not None:
        target_langs = tuple(sorted({x.strip() for x in expected_langs if x.strip()}))
    else:
        target_langs = tuple(sorted(all_languages))

    missing_by_component: dict[str, tuple[str, ...]] = {}
    for comp, present in sorted(langs_by_component.items()):
        if component_filter and comp != component_filter:
            continue
        miss = [
            lang
            for lang in target_langs
            if lang not in present and (not lang_filter or lang == lang_filter)
        ]
        if miss:
            missing_by_component[comp] = tuple(miss)

    return CoverageReport(
        rows=tuple(all_rows),
        missing_by_component=missing_by_component,
        expected_languages=target_langs,
    )


def render_markdown(report: CoverageReport, *, show_details: bool = False) -> str:
    """Render a :class:`CoverageReport` as a Markdown table."""
    lines: list[str] = [
        "| Component | Language | Total | Translated | Untranslated | Fuzzy "
        "| Placeholder mismatches | Coverage |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for r in report.rows:
        lines.append(
            f"| {shown(r.component)} | {shown(r.language)} | {r.total} | {r.translated} | "
            f"{r.untranslated} | {r.fuzzy} | {r.placeholder_mismatches} | {r.coverage_pct:.1f}% |"
        )
    lines.append(
        f"| **Total** ({len(report.rows)} catalogues) | — | **{report.total_entries}** | "
        f"**{report.total_translated}** | **{report.total_untranslated}** | "
        f"**{report.total_fuzzy}** | **{report.total_placeholder_mismatches}** | "
        f"**{report.coverage_pct:.1f}%** |"
    )

    if report.missing_by_component:
        lines.append("")
        lines.append("### Missing language catalogues")
        lines.append("")
        lines.append("| Component | Missing count | Missing languages |")
        lines.append("| --- | ---: | --- |")
        for comp, langs in sorted(report.missing_by_component.items()):
            joined = ", ".join(shown(lang) for lang in langs)
            lines.append(f"| {shown(comp)} | {len(langs)} | {joined} |")

    if show_details:
        detailed = [r for r in report.rows if r.issues]
        if detailed:
            lines.append("")
            lines.append("### Placeholder mismatch details")
            lines.append("")
            for r in detailed:
                for issue in r.issues:
                    idx_part = (
                        f" msgstr[{issue.plural_index}]" if issue.plural_index is not None else ""
                    )
                    lines.append(
                        f"- `{shown(r.path)}` line {issue.line}{idx_part} "
                        f"(`{shown(issue.msgid, limit=48)}`): {shown(issue.detail, limit=120)}"
                    )

    return "\n".join(lines) + "\n"


def render_json(report: CoverageReport) -> str:
    """Render a :class:`CoverageReport` as JSON."""
    payload: dict[str, Any] = {
        "summary": {
            "catalogues": len(report.rows),
            "total": report.total_entries,
            "translated": report.total_translated,
            "untranslated": report.total_untranslated,
            "fuzzy": report.total_fuzzy,
            "placeholder_mismatches": report.total_placeholder_mismatches,
            "syntax_errors": report.total_syntax_errors,
            "coverage_pct": report.coverage_pct,
        },
        "expected_languages": list(report.expected_languages),
        "missing_by_component": {
            comp: list(langs) for comp, langs in sorted(report.missing_by_component.items())
        },
        "rows": [
            {
                "component": r.component,
                "language": r.language,
                "path": r.path,
                "total": r.total,
                "translated": r.translated,
                "untranslated": r.untranslated,
                "fuzzy": r.fuzzy,
                "placeholder_mismatches": r.placeholder_mismatches,
                "syntax_errors": r.syntax_errors,
                "obsolete": r.obsolete,
                "coverage_pct": r.coverage_pct,
                "issues": [
                    {
                        "line": i.line,
                        "msgid": i.msgid,
                        "plural_index": i.plural_index,
                        "detail": i.detail,
                    }
                    for i in r.issues
                ],
            }
            for r in report.rows
        ],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="i18n_coverage.py",
        description=_(
            "Report per-component and per-language i18n coverage (untranslated, "
            "fuzzy, and mismatched placeholders) as a Markdown table or JSON."
        ),
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parent.parent,
        help=_("Repository root to scan (default: repository root)."),
    )
    parser.add_argument(
        "--component",
        help=_("Filter report to a single component name."),
    )
    parser.add_argument(
        "--lang",
        help=_("Filter report to a single language code."),
    )
    parser.add_argument(
        "--expected-langs",
        help=_("Comma-separated list of expected language codes to check for missing catalogues."),
    )
    parser.add_argument(
        "--fail-on-missing",
        action="store_true",
        help=_("Exit with code 1 when any component is missing an expected language catalogue."),
    )
    parser.add_argument(
        "--format",
        choices=("markdown", "json"),
        default="markdown",
        help=_("Output format (default: markdown)."),
    )
    parser.add_argument(
        "--details",
        action="store_true",
        help=_("Include per-entry placeholder mismatch details in Markdown output."),
    )
    parser.add_argument(
        "--enable",
        action="store_true",
        help=_("Enable execution without setting VILNA_I18N_COVERAGE=1."),
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2

    if not is_enabled(flag=args.enable):
        print(
            _("i18n_coverage is disabled by default; set %(flag)s=1 or pass --enable.")
            % {"flag": ENV_FLAG},
            file=sys.stderr,
        )
        return 2

    expected: list[str] | None = None
    if args.expected_langs is not None:
        expected = [item.strip() for item in args.expected_langs.split(",") if item.strip()]
        if not expected:
            print(_("--expected-langs must contain at least one language code."), file=sys.stderr)
            return 2

    try:
        report = scan_repo(
            args.root,
            component_filter=args.component,
            lang_filter=args.lang,
            expected_langs=expected,
        )
    except InputError as err:
        print(f"error: {err}", file=sys.stderr)
        return 2

    if args.format == "json":
        sys.stdout.write(render_json(report))
    else:
        sys.stdout.write(render_markdown(report, show_details=args.details))

    return 1 if report.has_problems(fail_on_missing=args.fail_on_missing) else 0


if __name__ == "__main__":
    raise SystemExit(main())
