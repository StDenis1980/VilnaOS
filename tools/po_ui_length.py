#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline checker for UI string length, mnemonics, and edge punctuation/whitespace in .po files.

Scans gettext ``.po`` catalogues (stdlib only, strictly offline, no root) for translation
defects that commonly break GTK/GNOME and desktop UI layouts:

- ``length_ratio``: translated UI string exceeds the English source length by more than
  the configured expansion ratio (with separate thresholds for short labels/buttons and
  longer strings).
- ``hard_limit``: short UI label (``len(msgid) <= short_limit``) expands beyond a hard
  character limit (default 40 characters) even when the ratio threshold is higher.
- ``mnemonic_missing`` / ``mnemonic_extra``: lost, mismatched-style, or spurious GTK
  (``_File``) or Qt/Windows (``&File``) keyboard mnemonics, while ignoring ``snake_case``
  identifiers, placeholders, escaped ``__``/``&&``, and XML/HTML entities.
- ``edge_punctuation``: mismatched trailing ellipsis (``…`` / ``...``), trailing period
  (``.``), or trailing colon (``:``) between ``msgid`` and ``msgstr``.
- ``edge_whitespace``: mismatched leading or trailing whitespace (spaces, tabs, newlines)
  between ``msgid`` and ``msgstr``.

Supports **baseline mode** (``--write-baseline`` / ``--baseline``) so existing catalogues
can adopt the check incrementally in CI: only *new* or *worsened* findings return exit
code ``1``, while unchanged baselined items pass and resolved items are reported.

New behaviour is guarded by ``VILNA_PO_UI_LENGTH=1`` (off by default) or ``--enable``;
``--help`` works always.

Exit codes:
    0  clean (no findings, or with ``--baseline`` no new/worsened findings; or baseline written)
    1  UI length, mnemonic, or edge punctuation/whitespace findings detected
    2  usage error, disabled by default flag, or unreadable/oversized/symlinked/invalid input
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import math
import os
import re
import stat
import sys
import tempfile
import unicodedata
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ENV_FLAG = "VILNA_PO_UI_LENGTH"
BASELINE_SCHEMA_VERSION = 1

MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_BASELINE_BYTES = 4 * 1024 * 1024
MAX_FILES = 500
MAX_ENTRIES = 10_000
MAX_LINE_LENGTH = 16_384
MAX_DIR_DEPTH = 12
RATIO_WORSEN_EPSILON = 0.05

DEFAULT_MAX_RATIO = 1.6
DEFAULT_SHORT_MAX_RATIO = 2.0
DEFAULT_SHORT_LIMIT = 15
DEFAULT_MIN_SOURCE_LEN = 4
DEFAULT_MAX_SHORT_CHARS = 40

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
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
    }
)

BIDI_AND_FORMAT_CHARS = frozenset(
    {
        "\u061c",
        "\u200e",
        "\u200f",
        "\u202a",
        "\u202b",
        "\u202c",
        "\u202d",
        "\u202e",
        "\u2066",
        "\u2067",
        "\u2068",
        "\u2069",
        "\ufeff",
    }
)

# Placeholders to mask before inspecting mnemonics so e.g. {file_name} is never a mnemonic.
_PLACEHOLDER_RE = re.compile(
    r"\{\{|\}\}|%%|\{[^{}]*\}|"
    r"%(?:\([^)]+\))?[#0\- +]?(?:\d+|\*)?(?:\.(?:\d+|\*))?[hlL]?[diouxXeEfFgGcrsab]"
)
_XML_ENTITY_RE = re.compile(r"&(?:#\d+|#x[0-9A-Fa-f]+|[A-Za-z][A-Za-z0-9]{1,15});")
_QUOTED_LINE_RE = re.compile(r'^"((?:\\.|[^"\\])*)"$')
_MSGSTR_PLURAL_RE = re.compile(r"^msgstr\[(\d+)\]\s+(.*)$")
_ESCAPE_RE = re.compile(r'\\(x[0-9A-Fa-f]{2}|[0-7]{1,3}|[ntr"\\abfv])')

_SIMPLE_ESCAPES = {
    "n": "\n",
    "t": "\t",
    "r": "\r",
    "a": "\a",
    "b": "\b",
    "f": "\f",
    "v": "\v",
    '"': '"',
    "\\": "\\",
}

__all__ = [
    "BASELINE_SCHEMA_VERSION",
    "DEFAULT_MAX_RATIO",
    "DEFAULT_MAX_SHORT_CHARS",
    "DEFAULT_MIN_SOURCE_LEN",
    "DEFAULT_SHORT_LIMIT",
    "DEFAULT_SHORT_MAX_RATIO",
    "ENV_FLAG",
    "MAX_BASELINE_BYTES",
    "MAX_DIR_DEPTH",
    "MAX_ENTRIES",
    "MAX_FILE_BYTES",
    "MAX_FILES",
    "MAX_LINE_LENGTH",
    "BaselineComparison",
    "Catalog",
    "CheckConfig",
    "Entry",
    "Finding",
    "InputError",
    "ScanReport",
    "build_baseline",
    "check_catalog",
    "check_entry",
    "compare_baseline",
    "component_of",
    "discover_po_files",
    "extract_mnemonics",
    "is_enabled",
    "language_of",
    "load_baseline",
    "main",
    "parse_po",
    "read_safe_text",
    "render_json",
    "render_markdown",
    "sanitize_text",
    "scan_paths",
    "strip_mnemonics",
    "write_baseline",
]


class InputError(ValueError):
    """Raised when an input file, directory, or baseline is unsafe, oversized, or invalid."""


@dataclass(frozen=True)
class Entry:
    """A single gettext entry parsed from a ``.po`` catalogue."""

    line: int
    msgctxt: str | None
    msgid: str
    msgid_plural: str | None
    msgstr: dict[int, str]
    flags: frozenset[str] = field(default_factory=frozenset)
    references: tuple[str, ...] = ()

    @property
    def is_header(self) -> bool:
        return self.msgid == "" and self.msgctxt is None

    @property
    def is_fuzzy(self) -> bool:
        return "fuzzy" in self.flags


@dataclass(frozen=True)
class Catalog:
    """Parsed gettext ``.po`` catalogue."""

    entries: tuple[Entry, ...]
    obsolete_count: int
    header_language: str | None


@dataclass(frozen=True)
class CheckConfig:
    """Thresholds and switches for UI string checks."""

    max_ratio: float = DEFAULT_MAX_RATIO
    short_max_ratio: float = DEFAULT_SHORT_MAX_RATIO
    short_limit: int = DEFAULT_SHORT_LIMIT
    min_source_len: int = DEFAULT_MIN_SOURCE_LEN
    max_short_chars: int = DEFAULT_MAX_SHORT_CHARS
    include_fuzzy: bool = False

    def validate(self) -> None:
        for name, val in (
            ("max_ratio", self.max_ratio),
            ("short_max_ratio", self.short_max_ratio),
        ):
            if not isinstance(val, (int, float)) or isinstance(val, bool) or not math.isfinite(val):
                raise InputError(f"{name} must be a finite positive number")
            if val <= 1.0:
                raise InputError(f"{name} must be greater than 1.0")
        for name, val in (
            ("short_limit", self.short_limit),
            ("min_source_len", self.min_source_len),
            ("max_short_chars", self.max_short_chars),
        ):
            if not isinstance(val, int) or isinstance(val, bool) or val < 1:
                raise InputError(f"{name} must be a positive integer")


@dataclass(frozen=True)
class Finding:
    """A single UI defect detected in a ``.po`` entry."""

    file: str
    component: str
    language: str
    line: int
    msgctxt: str | None
    plural_index: int
    rule: str
    severity: str
    message: str
    msgid: str
    msgstr: str
    source_len: int
    target_len: int
    ratio: float
    metric: float

    def baseline_key(self) -> str:
        """Stable deterministic key for baseline comparison."""
        digest = hashlib.sha256(f"{self.msgctxt or ''}\x00{self.msgid}".encode()).hexdigest()[:16]
        return f"{self.file}|{self.msgctxt or ''}|{digest}|{self.plural_index}|{self.rule}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.baseline_key(),
            "file": sanitize_text(self.file),
            "component": sanitize_text(self.component),
            "language": sanitize_text(self.language),
            "line": self.line,
            "msgctxt": sanitize_text(self.msgctxt) if self.msgctxt is not None else None,
            "plural_index": self.plural_index,
            "rule": self.rule,
            "severity": self.severity,
            "message": sanitize_text(self.message),
            "msgid": sanitize_text(self.msgid, max_len=160),
            "msgstr": sanitize_text(self.msgstr, max_len=160),
            "source_len": self.source_len,
            "target_len": self.target_len,
            "ratio": round(self.ratio, 3),
            "metric": round(self.metric, 3),
        }


@dataclass(frozen=True)
class BaselineComparison:
    """Result of comparing current findings against a saved baseline."""

    new: tuple[Finding, ...]
    worsened: tuple[tuple[Finding, float], ...]
    unchanged: tuple[Finding, ...]
    resolved_keys: tuple[str, ...]

    @property
    def has_regressions(self) -> bool:
        return bool(self.new or self.worsened)


@dataclass(frozen=True)
class ScanReport:
    """Aggregated result of scanning one or more ``.po`` files."""

    files_scanned: int
    entries_checked: int
    findings: tuple[Finding, ...]
    comparison: BaselineComparison | None = None

    @property
    def exit_code(self) -> int:
        if self.comparison is not None:
            return 1 if self.comparison.has_regressions else 0
        return 1 if self.findings else 0


def is_enabled(
    enable_flag: bool = False,
    env: dict[str, str] | os._Environ[str] | None = None,
) -> bool:
    """Return True when the tool is enabled via ``--enable`` or ``VILNA_PO_UI_LENGTH``."""
    if enable_flag:
        return True
    source = os.environ if env is None else env
    raw = source.get(ENV_FLAG, "").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def sanitize_text(text: str, max_len: int | None = None) -> str:
    """Strip BiDi/control characters and collapse newlines for safe terminal/Markdown output."""
    out: list[str] = []
    for ch in text:
        if ch in BIDI_AND_FORMAT_CHARS:
            continue
        if ch in {"\n", "\r", "\t"}:
            out.append(" ")
            continue
        cat = unicodedata.category(ch)
        if cat in {"Cc", "Cf", "Cs"}:
            continue
        out.append(ch)
    cleaned = "".join(out)
    if max_len is not None and len(cleaned) > max_len:
        cleaned = cleaned[: max(0, max_len - 1)] + "…"
    return cleaned


def _md_cell(text: str, max_len: int = 80) -> str:
    """Escape a string for safe inclusion inside a Markdown table cell."""
    cleaned = sanitize_text(text, max_len=max_len)
    return cleaned.replace("\\", "\\\\").replace("|", "\\|").replace("`", "\\`")


def read_safe_text(path: Path, max_bytes: int = MAX_FILE_BYTES) -> str:
    """Read a regular, non-symlink UTF-8 file safely with ``O_NOFOLLOW`` and size cap."""
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    if hasattr(os, "O_NONBLOCK"):
        flags |= os.O_NONBLOCK
    try:
        fd = os.open(os.fspath(path), flags)
    except OSError as exc:
        raise InputError(f"cannot safely open {path}: {exc}") from exc

    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise InputError(f"not a regular file: {path}")
        if st.st_size > max_bytes:
            raise InputError(f"file exceeds size limit ({st.st_size} > {max_bytes} bytes): {path}")
        chunks: list[bytes] = []
        total = 0
        with os.fdopen(fd, "rb", closefd=True) as fh:
            fd = -1
            while True:
                chunk = fh.read(65_536)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise InputError(
                        f"file exceeds size limit ({total} > {max_bytes} bytes): {path}"
                    )
                chunks.append(chunk)
    finally:
        if fd != -1:
            os.close(fd)

    raw = b"".join(chunks)
    if b"\x00" in raw:
        raise InputError(f"NUL byte detected in file: {path}")
    if raw.startswith(b"\xef\xbb\xbf"):
        raise InputError(f"UTF-8 BOM is not allowed: {path}")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise InputError(f"invalid UTF-8 in {path}: {exc}") from exc


def _unescape_po(raw: str) -> str:
    def _repl(match: re.Match[str]) -> str:
        seq = match.group(1)
        if seq in _SIMPLE_ESCAPES:
            return _SIMPLE_ESCAPES[seq]
        if seq.startswith("x"):
            return chr(int(seq[1:], 16))
        return chr(int(seq, 8))

    return _ESCAPE_RE.sub(_repl, raw)


def _parse_quoted(token: str, lineno: int) -> str:
    m = _QUOTED_LINE_RE.match(token.strip())
    if not m:
        raise InputError(f"line {lineno}: invalid quoted string")
    return _unescape_po(m.group(1))


def parse_po(text: str) -> Catalog:
    """Parse gettext ``.po`` text into a :class:`Catalog`."""
    entries: list[Entry] = []
    obsolete_count = 0
    header_language: str | None = None

    cur_line = 0
    cur_msgctxt: list[str] | None = None
    cur_msgid: list[str] | None = None
    cur_msgid_plural: list[str] | None = None
    cur_msgstr: dict[int, list[str]] = {}
    cur_flags: set[str] = set()
    cur_refs: list[str] = []
    active_field: tuple[str, int] | None = None

    def _flush() -> None:
        nonlocal cur_line, cur_msgctxt, cur_msgid, cur_msgid_plural
        nonlocal cur_msgstr, cur_flags, cur_refs, active_field, header_language
        if cur_msgid is None:
            cur_flags = set()
            cur_refs = []
            cur_msgctxt = None
            active_field = None
            return
        if len(entries) >= MAX_ENTRIES:
            raise InputError(f"catalogue exceeds entry limit ({MAX_ENTRIES})")
        entry = Entry(
            line=cur_line,
            msgctxt="".join(cur_msgctxt) if cur_msgctxt is not None else None,
            msgid="".join(cur_msgid),
            msgid_plural="".join(cur_msgid_plural) if cur_msgid_plural is not None else None,
            msgstr={idx: "".join(parts) for idx, parts in sorted(cur_msgstr.items())},
            flags=frozenset(cur_flags),
            references=tuple(cur_refs),
        )
        if entry.is_header and 0 in entry.msgstr:
            for hdr_line in entry.msgstr[0].splitlines():
                if hdr_line.lower().startswith("language:"):
                    val = hdr_line.split(":", 1)[1].strip()
                    if val:
                        header_language = val
        entries.append(entry)
        cur_line = 0
        cur_msgctxt = None
        cur_msgid = None
        cur_msgid_plural = None
        cur_msgstr = {}
        cur_flags = set()
        cur_refs = []
        active_field = None

    for lineno, raw_line in enumerate(text.splitlines(), start=1):
        if len(raw_line) > MAX_LINE_LENGTH:
            raise InputError(f"line {lineno}: exceeds max line length ({MAX_LINE_LENGTH})")
        line = raw_line.strip()
        if not line:
            _flush()
            continue
        if line.startswith("#~"):
            if line.startswith("#~ msgid "):
                obsolete_count += 1
            continue
        if line.startswith("#,"):
            if cur_msgid is not None:
                _flush()
            for flag in line[2:].split(","):
                cleaned = flag.strip()
                if cleaned:
                    cur_flags.add(cleaned)
            continue
        if line.startswith("#:"):
            if cur_msgid is not None:
                _flush()
            cur_refs.extend(line[2:].split())
            continue
        if line.startswith("#"):
            if cur_msgid is not None:
                _flush()
            continue

        if line.startswith("msgctxt "):
            if cur_msgid is not None:
                _flush()
            cur_line = cur_line or lineno
            cur_msgctxt = [_parse_quoted(line[8:], lineno)]
            active_field = ("msgctxt", 0)
            continue
        if line.startswith("msgid "):
            if cur_msgid is not None:
                _flush()
            cur_line = cur_line or lineno
            cur_msgid = [_parse_quoted(line[6:], lineno)]
            active_field = ("msgid", 0)
            continue
        if line.startswith("msgid_plural "):
            if cur_msgid is None:
                raise InputError(f"line {lineno}: msgid_plural without msgid")
            cur_msgid_plural = [_parse_quoted(line[13:], lineno)]
            active_field = ("msgid_plural", 0)
            continue
        if line.startswith("msgstr "):
            if cur_msgid is None:
                raise InputError(f"line {lineno}: msgstr without msgid")
            cur_msgstr[0] = [_parse_quoted(line[7:], lineno)]
            active_field = ("msgstr", 0)
            continue
        m_pl = _MSGSTR_PLURAL_RE.match(line)
        if m_pl:
            if cur_msgid is None:
                raise InputError(f"line {lineno}: msgstr[n] without msgid")
            idx = int(m_pl.group(1))
            cur_msgstr[idx] = [_parse_quoted(m_pl.group(2), lineno)]
            active_field = ("msgstr", idx)
            continue
        if line.startswith('"'):
            if active_field is None:
                raise InputError(f"line {lineno}: unexpected continuation string")
            piece = _parse_quoted(line, lineno)
            kind, idx = active_field
            if kind == "msgctxt" and cur_msgctxt is not None:
                cur_msgctxt.append(piece)
            elif kind == "msgid" and cur_msgid is not None:
                cur_msgid.append(piece)
            elif kind == "msgid_plural" and cur_msgid_plural is not None:
                cur_msgid_plural.append(piece)
            elif kind == "msgstr":
                cur_msgstr[idx].append(piece)
            continue

        raise InputError(f"line {lineno}: unrecognized PO directive")

    _flush()
    return Catalog(
        entries=tuple(entries),
        obsolete_count=obsolete_count,
        header_language=header_language,
    )


def _mask_non_mnemonic_spans(text: str) -> str:
    """Replace placeholders and XML entities with spaces so they are not parsed as mnemonics."""
    masked = _PLACEHOLDER_RE.sub(lambda m: " " * len(m.group(0)), text)
    return _XML_ENTITY_RE.sub(lambda m: " " * len(m.group(0)), masked)


def extract_mnemonics(text: str) -> tuple[tuple[str, str], ...]:
    """Extract GTK (``_``) and Qt/Windows (``&``) mnemonics as ``(marker, letter)`` pairs.

    Ignores ``snake_case`` identifiers, escaped ``__``/``&&``, placeholders, and XML entities.
    """
    masked = _mask_non_mnemonic_spans(text)
    found: list[tuple[str, str]] = []
    n = len(masked)
    i = 0
    while i < n:
        ch = masked[i]
        if ch in {"_", "&"}:
            if i + 1 < n and masked[i + 1] == ch:
                i += 2
                continue
            prev_ch = masked[i - 1] if i > 0 else ""
            next_ch = masked[i + 1] if i + 1 < n else ""
            if next_ch.isalpha() and (not prev_ch or prev_ch.isspace() or prev_ch in "([«\"'"):
                found.append((ch, next_ch))
                i += 2
                continue
        i += 1
    return tuple(found)


def strip_mnemonics(text: str) -> str:
    """Return UI text with mnemonic prefix markers removed for display-length measurement."""
    mnems = extract_mnemonics(text)
    if not mnems:
        return text
    masked = _mask_non_mnemonic_spans(text)
    out: list[str] = []
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        if ch in {"_", "&"} and masked[i] == ch:
            if i + 1 < n and text[i + 1] == ch and masked[i + 1] == ch:
                out.append(ch)
                i += 2
                continue
            prev_ch = masked[i - 1] if i > 0 else ""
            next_ch = masked[i + 1] if i + 1 < n else ""
            if next_ch.isalpha() and (not prev_ch or prev_ch.isspace() or prev_ch in "([«\"'"):
                i += 1
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def _trailing_ellipsis(text: str) -> str | None:
    stripped = text.rstrip()
    if stripped.endswith("…"):
        return "…"
    if stripped.endswith("..."):
        return "..."
    return None


def _trailing_punct(text: str) -> str | None:
    stripped = text.rstrip()
    if not stripped:
        return None
    ell = _trailing_ellipsis(stripped)
    if ell is not None:
        return ell
    last = stripped[-1]
    if last in {".", ":"}:
        return last
    return None


def _leading_ws(text: str) -> str:
    idx = 0
    while idx < len(text) and text[idx].isspace():
        idx += 1
    return text[:idx]


def _trailing_ws(text: str) -> str:
    idx = len(text)
    while idx > 0 and text[idx - 1].isspace():
        idx -= 1
    return text[idx:]


def component_of(rel_path: str) -> str:
    """Derive repository component name from a relative ``.po`` path."""
    parts = Path(rel_path).parts
    if not parts:
        return "root"
    if parts[0] == "reports" and len(parts) > 1:
        return f"reports/{parts[1]}"
    return parts[0]


def language_of(path: Path, header_language: str | None) -> str:
    """Determine language code from filename stem (falling back to PO header)."""
    if path.stem:
        return path.stem
    return header_language or "unknown"


def check_entry(
    entry: Entry,
    *,
    file: str,
    component: str,
    language: str,
    config: CheckConfig,
) -> list[Finding]:
    """Check one translated ``.po`` entry for UI length, mnemonics, and edge rules."""
    if entry.is_header:
        return []
    if entry.is_fuzzy and not config.include_fuzzy:
        return []

    findings: list[Finding] = []
    for plural_idx, target in sorted(entry.msgstr.items()):
        if not target:
            continue
        source = (
            entry.msgid_plural
            if (entry.msgid_plural is not None and plural_idx > 0)
            else entry.msgid
        )
        if not source:
            continue

        src_vis = strip_mnemonics(source)
        tgt_vis = strip_mnemonics(target)
        src_len = len(src_vis)
        tgt_len = len(tgt_vis)
        ratio = (tgt_len / src_len) if src_len > 0 else float(tgt_len)

        def _add(
            rule: str,
            severity: str,
            message: str,
            metric: float,
            *,
            _pidx: int = plural_idx,
            _src: str = source,
            _tgt: str = target,
            _slen: int = src_len,
            _tlen: int = tgt_len,
            _ratio: float = ratio,
        ) -> None:
            findings.append(
                Finding(
                    file=file,
                    component=component,
                    language=language,
                    line=entry.line,
                    msgctxt=entry.msgctxt,
                    plural_index=_pidx,
                    rule=rule,
                    severity=severity,
                    message=message,
                    msgid=_src,
                    msgstr=_tgt,
                    source_len=_slen,
                    target_len=_tlen,
                    ratio=_ratio,
                    metric=metric,
                )
            )

        # 1. Length ratio check
        if src_len >= config.min_source_len:
            limit_ratio = (
                config.short_max_ratio if src_len <= config.short_limit else config.max_ratio
            )
            if ratio > limit_ratio:
                severity = "high" if ratio >= limit_ratio * 1.25 else "medium"
                _add(
                    "length_ratio",
                    severity,
                    f"translation is {ratio:.2f}x source ({tgt_len} vs {src_len} chars; "
                    f"limit {limit_ratio:.2f}x)",
                    ratio,
                )

        # 2. Hard character limit for compact single-line UI labels/buttons
        if (
            src_len <= config.short_limit
            and "\n" not in src_vis
            and tgt_len > config.max_short_chars
        ):
            _add(
                "hard_limit",
                "high",
                f"short UI string expanded to {tgt_len} chars "
                f"(source {src_len}; max {config.max_short_chars})",
                float(tgt_len),
            )

        # 3. Mnemonic preservation
        src_mnems = extract_mnemonics(source)
        tgt_mnems = extract_mnemonics(target)
        if src_mnems and not tgt_mnems:
            _add(
                "mnemonic_missing",
                "high",
                f"lost UI mnemonic ({src_mnems[0][0]}{src_mnems[0][1]}) present in source",
                1.0,
            )
        elif src_mnems and tgt_mnems and src_mnems[0][0] != tgt_mnems[0][0]:
            _add(
                "mnemonic_missing",
                "high",
                f"mnemonic style mismatch: source uses '{src_mnems[0][0]}', "
                f"translation uses '{tgt_mnems[0][0]}'",
                1.0,
            )
        elif not src_mnems and tgt_mnems:
            _add(
                "mnemonic_extra",
                "medium",
                f"spurious UI mnemonic ({tgt_mnems[0][0]}{tgt_mnems[0][1]}) not in source",
                1.0,
            )

        # 4. Edge punctuation (trailing ellipsis, period, colon)
        src_punct = _trailing_punct(source)
        tgt_punct = _trailing_punct(target)
        if any(ch.isalnum() for ch in source) and src_punct != tgt_punct:
            if src_punct in {"…", "..."} or tgt_punct in {"…", "..."}:
                if src_punct in {"…", "..."} and tgt_punct in {"…", "..."}:
                    _add(
                        "edge_punctuation",
                        "low",
                        f"ellipsis style differs: source ends with '{src_punct}', "
                        f"translation ends with '{tgt_punct}'",
                        1.0,
                    )
                else:
                    _add(
                        "edge_punctuation",
                        "medium",
                        f"trailing ellipsis mismatch: source={src_punct or 'none'}, "
                        f"translation={tgt_punct or 'none'}",
                        1.0,
                    )
            else:
                _add(
                    "edge_punctuation",
                    "low",
                    f"trailing punctuation mismatch: source={src_punct or 'none'}, "
                    f"translation={tgt_punct or 'none'}",
                    1.0,
                )

        # 5. Edge whitespace (leading/trailing spaces, tabs, newlines)
        src_lws = _leading_ws(source)
        tgt_lws = _leading_ws(target)
        src_tws = _trailing_ws(source)
        tgt_tws = _trailing_ws(target)
        if bool(src_lws) != bool(tgt_lws) or src_lws.count("\n") != tgt_lws.count("\n"):
            _add(
                "edge_whitespace",
                "medium",
                f"leading whitespace mismatch (source={src_lws!r}, translation={tgt_lws!r})",
                1.0,
            )
        if bool(src_tws) != bool(tgt_tws) or src_tws.count("\n") != tgt_tws.count("\n"):
            _add(
                "edge_whitespace",
                "medium",
                f"trailing whitespace mismatch (source={src_tws!r}, translation={tgt_tws!r})",
                1.0,
            )

    return findings


def check_catalog(
    catalog: Catalog,
    *,
    file: str,
    component: str,
    language: str,
    config: CheckConfig,
) -> tuple[int, list[Finding]]:
    """Check all entries in a parsed :class:`Catalog`."""
    checked = 0
    findings: list[Finding] = []
    for entry in catalog.entries:
        if entry.is_header:
            continue
        if entry.is_fuzzy and not config.include_fuzzy:
            continue
        if any(val for val in entry.msgstr.values()):
            checked += 1
        findings.extend(
            check_entry(
                entry,
                file=file,
                component=component,
                language=language,
                config=config,
            )
        )
    return checked, findings


def discover_po_files(targets: Sequence[Path]) -> list[Path]:
    """Discover ``.po`` files under target files/directories without following symlinks."""
    discovered: list[Path] = []
    seen: set[Path] = set()

    def _add_file(p: Path) -> None:
        if p.is_symlink():
            raise InputError(f"symlink is not allowed: {p}")
        resolved = p.resolve()
        if resolved in seen:
            return
        if len(discovered) >= MAX_FILES:
            raise InputError(f"file count exceeds limit ({MAX_FILES})")
        seen.add(resolved)
        discovered.append(p)

    def _walk(directory: Path, depth: int) -> None:
        if depth > MAX_DIR_DEPTH:
            raise InputError(f"directory nesting exceeds limit ({MAX_DIR_DEPTH}): {directory}")
        try:
            entries = sorted(os.scandir(directory), key=lambda e: e.name)
        except OSError as exc:
            raise InputError(f"cannot list directory {directory}: {exc}") from exc
        for de in entries:
            p = Path(de.path)
            if de.is_symlink():
                continue
            if de.is_dir(follow_symlinks=False):
                if de.name in SKIP_DIRS:
                    continue
                _walk(p, depth + 1)
            elif de.is_file(follow_symlinks=False) and de.name.endswith(".po"):
                _add_file(p)

    for target in targets:
        if target.is_symlink():
            raise InputError(f"symlink target is not allowed: {target}")
        if not target.exists():
            raise InputError(f"path does not exist: {target}")
        if target.is_dir():
            _walk(target, 0)
        elif target.is_file():
            _add_file(target)
        else:
            raise InputError(f"not a regular file or directory: {target}")

    discovered.sort(key=lambda p: p.as_posix())
    return discovered


def build_baseline(findings: Sequence[Finding]) -> dict[str, Any]:
    """Build a deterministic JSON-serializable baseline dictionary from findings."""
    items: dict[str, dict[str, Any]] = {}
    for f in sorted(findings, key=lambda x: x.baseline_key()):
        key = f.baseline_key()
        metric = round(f.metric, 3)
        if key not in items or metric > items[key]["metric"]:
            items[key] = {
                "file": sanitize_text(f.file),
                "component": sanitize_text(f.component),
                "language": sanitize_text(f.language),
                "rule": f.rule,
                "severity": f.severity,
                "metric": metric,
                "msgid_preview": sanitize_text(f.msgid, max_len=80),
            }
    return {
        "schema_version": BASELINE_SCHEMA_VERSION,
        "count": len(items),
        "entries": items,
    }


def write_baseline(path: Path, findings: Sequence[Finding]) -> dict[str, Any]:
    """Atomically write a baseline JSON file without following symlinks."""
    if path.is_symlink():
        raise InputError(f"refusing to overwrite symlink baseline: {path}")
    if path.exists() and not path.is_file():
        raise InputError(f"baseline target is not a regular file: {path}")
    parent = path.parent
    if not parent.exists() or not parent.is_dir():
        raise InputError(f"baseline parent directory does not exist: {parent}")

    payload = build_baseline(findings)
    encoded = (json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode(
        "utf-8"
    )
    tmp_fd, tmp_name = tempfile.mkstemp(prefix=".po-ui-baseline-", suffix=".tmp", dir=parent)
    try:
        with os.fdopen(tmp_fd, "wb") as fh:
            tmp_fd = -1
            fh.write(encoded)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp_name, 0o644)
        os.replace(tmp_name, path)
    except Exception:
        if tmp_fd != -1:
            os.close(tmp_fd)
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise
    return payload


def load_baseline(path: Path) -> dict[str, float]:
    """Load and validate a baseline JSON file, returning ``{key: metric}``."""
    raw = read_safe_text(path, max_bytes=MAX_BASELINE_BYTES)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise InputError(f"invalid baseline JSON in {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise InputError(f"baseline root must be a JSON object: {path}")
    if data.get("schema_version") != BASELINE_SCHEMA_VERSION:
        raise InputError(
            f"unsupported baseline schema_version in {path}: {data.get('schema_version')!r}"
        )
    entries = data.get("entries")
    if not isinstance(entries, dict):
        raise InputError(f"baseline 'entries' must be an object: {path}")
    result: dict[str, float] = {}
    for key, val in entries.items():
        if not isinstance(key, str) or not isinstance(val, dict):
            raise InputError(f"invalid baseline entry for key {key!r}")
        metric = val.get("metric")
        if (
            not isinstance(metric, (int, float))
            or isinstance(metric, bool)
            or not math.isfinite(metric)
        ):
            raise InputError(f"invalid metric for baseline key {key!r}")
        result[key] = float(metric)
    return result


def compare_baseline(
    findings: Sequence[Finding],
    baseline: dict[str, float],
) -> BaselineComparison:
    """Compare current findings against a loaded baseline."""
    new: list[Finding] = []
    worsened: list[tuple[Finding, float]] = []
    unchanged: list[Finding] = []
    seen_keys: set[str] = set()

    for f in findings:
        key = f.baseline_key()
        seen_keys.add(key)
        if key not in baseline:
            new.append(f)
            continue
        prev = baseline[key]
        eps = RATIO_WORSEN_EPSILON if f.rule == "length_ratio" else 0.0
        if f.metric > prev + eps:
            worsened.append((f, prev))
        else:
            unchanged.append(f)

    resolved = tuple(sorted(k for k in baseline if k not in seen_keys))
    return BaselineComparison(
        new=tuple(new),
        worsened=tuple(worsened),
        unchanged=tuple(unchanged),
        resolved_keys=resolved,
    )


def scan_paths(
    targets: Sequence[Path],
    *,
    config: CheckConfig,
    base_dir: Path | None = None,
    baseline: dict[str, float] | None = None,
) -> ScanReport:
    """Scan all ``.po`` files under ``targets`` and return a :class:`ScanReport`."""
    config.validate()
    po_files = discover_po_files(targets)
    all_findings: list[Finding] = []
    total_entries = 0

    for po_path in po_files:
        text = read_safe_text(po_path, max_bytes=MAX_FILE_BYTES)
        catalog = parse_po(text)
        if base_dir is not None:
            try:
                rel = po_path.resolve().relative_to(base_dir.resolve()).as_posix()
            except ValueError:
                rel = po_path.as_posix()
        else:
            rel = po_path.as_posix()
        comp = component_of(rel)
        lang = language_of(po_path, catalog.header_language)
        checked, file_findings = check_catalog(
            catalog,
            file=rel,
            component=comp,
            language=lang,
            config=config,
        )
        total_entries += checked
        all_findings.extend(file_findings)

    all_findings.sort(key=lambda f: (f.file, f.line, f.plural_index, f.rule))
    comparison = compare_baseline(all_findings, baseline) if baseline is not None else None
    return ScanReport(
        files_scanned=len(po_files),
        entries_checked=total_entries,
        findings=tuple(all_findings),
        comparison=comparison,
    )


def render_markdown(report: ScanReport, *, top_n: int = 50) -> str:
    """Render a :class:`ScanReport` as a clean Markdown report."""
    lines: list[str] = ["# PO UI Length & Layout Report", ""]
    rule_counts = Counter(f.rule for f in report.findings)
    lang_counts = Counter(f.language for f in report.findings)

    lines.append(f"- Files scanned: **{report.files_scanned}**")
    lines.append(f"- Translated entries checked: **{report.entries_checked}**")
    lines.append(f"- Total findings: **{len(report.findings)}**")
    if report.comparison is not None:
        comp = report.comparison
        lines.append(
            f"- Baseline diff: **{len(comp.new)}** new, **{len(comp.worsened)}** worsened, "
            f"**{len(comp.unchanged)}** baselined, **{len(comp.resolved_keys)}** resolved"
        )
    lines.append("")

    if rule_counts:
        lines.append("## Findings by Rule")
        lines.append("")
        lines.append("| Rule | Count |")
        lines.append("| --- | ---: |")
        for rule, cnt in sorted(rule_counts.items()):
            lines.append(f"| `{_md_cell(rule)}` | {cnt} |")
        lines.append("")

    if lang_counts:
        lines.append("## Findings by Language")
        lines.append("")
        lines.append("| Language | Count |")
        lines.append("| --- | ---: |")
        for lang, cnt in sorted(lang_counts.items(), key=lambda kv: (-kv[1], kv[0])):
            lines.append(f"| `{_md_cell(lang)}` | {cnt} |")
        lines.append("")

    shown_findings: list[tuple[str, Finding]] = []
    if report.comparison is not None:
        for f in report.comparison.new:
            shown_findings.append(("NEW", f))
        for f, _prev in report.comparison.worsened:
            shown_findings.append(("WORSENED", f))
    else:
        for f in report.findings:
            shown_findings.append((f.severity.upper(), f))

    if shown_findings:
        shown_findings.sort(key=lambda item: (-item[1].ratio, item[1].file, item[1].line))
        shown_count = min(len(shown_findings), top_n)
        lines.append(f"## Top Findings (showing {shown_count} of {len(shown_findings)})")
        lines.append("")
        lines.append("| Status | File:Line | Lang | Rule | Ratio | Source | Translation |")
        lines.append("| --- | --- | --- | --- | ---: | --- | --- |")
        for tag, f in shown_findings[:top_n]:
            loc = f"{_md_cell(f.file, 60)}:{f.line}"
            lines.append(
                f"| `{tag}` | `{loc}` | `{_md_cell(f.language, 16)}` | "
                f"`{_md_cell(f.rule, 20)}` | {f.ratio:.2f}x | "
                f"`{_md_cell(f.msgid, 45)}` | `{_md_cell(f.msgstr, 45)}` |"
            )
        lines.append("")
    else:
        lines.append("No actionable findings.")
        lines.append("")

    return "\n".join(lines)


def render_json(report: ScanReport) -> str:
    """Render a :class:`ScanReport` as deterministic JSON."""
    payload: dict[str, Any] = {
        "files_scanned": report.files_scanned,
        "entries_checked": report.entries_checked,
        "total_findings": len(report.findings),
        "exit_code": report.exit_code,
        "by_rule": dict(sorted(Counter(f.rule for f in report.findings).items())),
        "by_language": dict(sorted(Counter(f.language for f in report.findings).items())),
        "findings": [f.to_dict() for f in report.findings],
    }
    if report.comparison is not None:
        comp = report.comparison
        payload["baseline"] = {
            "new": [f.to_dict() for f in comp.new],
            "worsened": [
                {**f.to_dict(), "baseline_metric": round(prev, 3)} for f, prev in comp.worsened
            ],
            "unchanged_count": len(comp.unchanged),
            "resolved_keys": list(comp.resolved_keys),
        }
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="po_ui_length.py",
        description=(
            "Check .po files for UI string expansion, lost mnemonics, and edge "
            "punctuation/whitespace mismatches (offline, stdlib-only)."
        ),
    )
    parser.add_argument(
        "paths",
        nargs="*",
        type=Path,
        default=[Path(".")],
        help="Files or directories to scan for .po catalogues (default: current directory).",
    )
    parser.add_argument(
        "--enable",
        action="store_true",
        help=f"Enable execution (alternative to {ENV_FLAG}=1).",
    )
    parser.add_argument(
        "--format",
        choices=("markdown", "json"),
        default="markdown",
        help="Output format (default: markdown).",
    )
    parser.add_argument(
        "--max-ratio",
        type=float,
        default=DEFAULT_MAX_RATIO,
        help=(
            f"Max expansion ratio for strings longer than --short-limit "
            f"(default: {DEFAULT_MAX_RATIO})."
        ),
    )
    parser.add_argument(
        "--short-max-ratio",
        type=float,
        default=DEFAULT_SHORT_MAX_RATIO,
        help=(
            f"Max expansion ratio for short strings <= --short-limit "
            f"(default: {DEFAULT_SHORT_MAX_RATIO})."
        ),
    )
    parser.add_argument(
        "--short-limit",
        type=int,
        default=DEFAULT_SHORT_LIMIT,
        help=f"Source length boundary for short UI strings (default: {DEFAULT_SHORT_LIMIT}).",
    )
    parser.add_argument(
        "--min-source-len",
        type=int,
        default=DEFAULT_MIN_SOURCE_LEN,
        help=f"Minimum source length for ratio checks (default: {DEFAULT_MIN_SOURCE_LEN}).",
    )
    parser.add_argument(
        "--max-short-chars",
        type=int,
        default=DEFAULT_MAX_SHORT_CHARS,
        help=(
            f"Hard character cap for short single-line UI strings "
            f"(default: {DEFAULT_MAX_SHORT_CHARS})."
        ),
    )
    parser.add_argument(
        "--include-fuzzy",
        action="store_true",
        help="Also check entries marked #, fuzzy.",
    )
    parser.add_argument(
        "--baseline",
        type=Path,
        default=None,
        help="Compare against baseline JSON; fail (exit 1) only on new or worsened findings.",
    )
    parser.add_argument(
        "--write-baseline",
        type=Path,
        default=None,
        help="Generate/update a baseline JSON file from current findings and exit 0.",
    )
    parser.add_argument(
        "--top",
        type=int,
        default=50,
        help="Maximum findings rows to show in Markdown output (default: 50).",
    )
    return parser


def main(
    argv: Sequence[str] | None = None,
    env: dict[str, str] | os._Environ[str] | None = None,
) -> int:
    """CLI entry point returning exit code 0, 1, or 2."""
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 2
        return 0 if code == 0 else 2

    if not is_enabled(enable_flag=args.enable, env=env):
        print(
            f"po_ui_length is disabled by default; set {ENV_FLAG}=1 or pass --enable.",
            file=sys.stderr,
        )
        return 2

    if args.baseline is not None and args.write_baseline is not None:
        print("cannot combine --baseline and --write-baseline", file=sys.stderr)
        return 2

    if args.top < 1:
        print("--top must be >= 1", file=sys.stderr)
        return 2

    config = CheckConfig(
        max_ratio=args.max_ratio,
        short_max_ratio=args.short_max_ratio,
        short_limit=args.short_limit,
        min_source_len=args.min_source_len,
        max_short_chars=args.max_short_chars,
        include_fuzzy=args.include_fuzzy,
    )

    try:
        baseline_map = load_baseline(args.baseline) if args.baseline is not None else None
        base_dir = Path.cwd()
        report = scan_paths(
            args.paths,
            config=config,
            base_dir=base_dir,
            baseline=baseline_map,
        )
        if args.write_baseline is not None:
            payload = write_baseline(args.write_baseline, report.findings)
            print(
                f"Wrote baseline with {payload['count']} entries to {args.write_baseline}",
                file=sys.stderr,
            )
            if args.format == "json":
                sys.stdout.write(render_json(report))
            else:
                sys.stdout.write(render_markdown(report, top_n=args.top))
            return 0
    except InputError as exc:
        print(f"error: {sanitize_text(str(exc))}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"I/O error: {sanitize_text(str(exc))}", file=sys.stderr)
        return 2

    if args.format == "json":
        sys.stdout.write(render_json(report))
    else:
        sys.stdout.write(render_markdown(report, top_n=args.top))
    return report.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
