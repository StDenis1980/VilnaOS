#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Scan source trees for Trojan Source (BiDi), invisible characters, and identifier homoglyphs.

This strictly read-only, offline checker detects three classes of deceptive
Unicode issues in repository files:

1. **Bidirectional (BiDi) controls** (CVE-2021-42574, Trojan Source):
   - ``bidi_override``: U+202A..U+202E (LRE, RLE, PDF, LRO, RLO)
   - ``bidi_isolate``: U+2066..U+2069 (LRI, RLI, FSI, PDI)
   - ``bidi_mark``: U+200E (LRM), U+200F (RLM), U+061C (ALM)
2. **Invisible / zero-width / smuggling characters**:
   - ``invisible_char``: ZWSP (U+200B), ZWNJ (U+200C), ZWJ (U+200D),
     WORD JOINER (U+2060), mid-file BOM/ZWNBSP (U+FEFF at index > 0; a
     leading UTF-8 BOM at offset 0 is permitted), SOFT HYPHEN (U+00AD),
     COMBINING GRAPHEME JOINER (U+034F), MONGOLIAN VOWEL SEPARATOR (U+180E),
     invisible math operators (U+2061..U+2064), Hangul fillers
     (U+115F, U+1160, U+3164, U+FFA0), line/paragraph separators
     (U+2028, U+2029), and Unicode Tag characters (U+E0001, U+E0020..U+E007F).
3. **Identifier homoglyphs** (CVE-2021-42694):
   - ``identifier_homoglyph``: mixed-script identifiers (e.g. Latin + Cyrillic
     or Greek) or pure non-ASCII identifiers whose confusable skeleton maps to
     ASCII Latin, checked on code tokens (excluding comments and string
     literals) in source code files.

New behaviour is gated behind ``VILNA_CHECK_BIDI_SOURCES=1`` or ``--enable``
(off by default). Every reported snippet, path, and identifier is escaped so
that raw BiDi, invisible, or terminal control characters are never emitted.

Exit codes:
  0 - clean (no non-allowlisted findings), or disabled by default flag
  1 - one or more non-allowlisted findings detected
  2 - invalid arguments, missing path, or unreadable allowlist
"""

from __future__ import annotations

import argparse
import fnmatch
import io
import json
import os
import stat
import subprocess
import sys
import tokenize
import tomllib
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path

ENV_FLAG = "VILNA_CHECK_BIDI_SOURCES"
TRUTHY_VALUES = frozenset({"1", "true", "yes", "on"})

EXIT_OK = 0
EXIT_FINDINGS = 1
EXIT_USAGE = 2

DEFAULT_MAX_FILE_BYTES = 2 * 1024 * 1024  # 2 MiB
HARD_MAX_FILE_BYTES = 16 * 1024 * 1024  # 16 MiB
DEFAULT_MAX_FILES = 20_000
HARD_MAX_FILES = 200_000
DEFAULT_MAX_DEPTH = 32
HARD_MAX_DEPTH = 128
DEFAULT_MAX_FINDINGS = 5_000
HARD_MAX_FINDINGS = 50_000
BINARY_SNIFF_BYTES = 8192
MAX_SNIPPET_CHARS = 120

CATEGORY_BIDI_OVERRIDE = "bidi_override"
CATEGORY_BIDI_ISOLATE = "bidi_isolate"
CATEGORY_BIDI_MARK = "bidi_mark"
CATEGORY_INVISIBLE = "invisible_char"
CATEGORY_HOMOGLYPH = "identifier_homoglyph"

ALL_CATEGORIES = frozenset(
    {
        CATEGORY_BIDI_OVERRIDE,
        CATEGORY_BIDI_ISOLATE,
        CATEGORY_BIDI_MARK,
        CATEGORY_INVISIBLE,
        CATEGORY_HOMOGLYPH,
    }
)

BIDI_OVERRIDE_CODEPOINTS: dict[int, str] = {
    0x202A: "LRE (LEFT-TO-RIGHT EMBEDDING)",
    0x202B: "RLE (RIGHT-TO-LEFT EMBEDDING)",
    0x202C: "PDF (POP DIRECTIONAL FORMATTING)",
    0x202D: "LRO (LEFT-TO-RIGHT OVERRIDE)",
    0x202E: "RLO (RIGHT-TO-LEFT OVERRIDE)",
}

BIDI_ISOLATE_CODEPOINTS: dict[int, str] = {
    0x2066: "LRI (LEFT-TO-RIGHT ISOLATE)",
    0x2067: "RLI (RIGHT-TO-LEFT ISOLATE)",
    0x2068: "FSI (FIRST STRONG ISOLATE)",
    0x2069: "PDI (POP DIRECTIONAL ISOLATE)",
}

BIDI_MARK_CODEPOINTS: dict[int, str] = {
    0x200E: "LRM (LEFT-TO-RIGHT MARK)",
    0x200F: "RLM (RIGHT-TO-LEFT MARK)",
    0x061C: "ALM (ARABIC LETTER MARK)",
}

INVISIBLE_CODEPOINTS: dict[int, str] = {
    0x00AD: "SOFT HYPHEN",
    0x034F: "COMBINING GRAPHEME JOINER",
    0x115F: "HANGUL CHOSEONG FILLER",
    0x1160: "HANGUL JUNGSEONG FILLER",
    0x180E: "MONGOLIAN VOWEL SEPARATOR",
    0x200B: "ZERO WIDTH SPACE",
    0x200C: "ZERO WIDTH NON-JOINER",
    0x200D: "ZERO WIDTH JOINER",
    0x2028: "LINE SEPARATOR",
    0x2029: "PARAGRAPH SEPARATOR",
    0x2060: "WORD JOINER",
    0x2061: "FUNCTION APPLICATION",
    0x2062: "INVISIBLE TIMES",
    0x2063: "INVISIBLE SEPARATOR",
    0x2064: "INVISIBLE PLUS",
    0x3164: "HANGUL FILLER",
    0xFEFF: "ZERO WIDTH NO-BREAK SPACE (MID-FILE BOM)",
    0xFFA0: "HALFWIDTH HANGUL FILLER",
}

DANGEROUS_CODEPOINTS: frozenset[int] = frozenset(
    set(BIDI_OVERRIDE_CODEPOINTS)
    | set(BIDI_ISOLATE_CODEPOINTS)
    | set(BIDI_MARK_CODEPOINTS)
    | set(INVISIBLE_CODEPOINTS)
)

SKIP_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "node_modules",
        "target",
        ".venv",
        "venv",
    }
)

PYTHON_EXTENSIONS: frozenset[str] = frozenset({".py", ".pyi"})
CLIKE_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".rs",
        ".js",
        ".mjs",
        ".cjs",
        ".ts",
        ".tsx",
        ".jsx",
        ".c",
        ".h",
        ".cc",
        ".cpp",
        ".hpp",
        ".go",
        ".java",
        ".swift",
        ".kt",
        ".php",
    }
)
SHELL_EXTENSIONS: frozenset[str] = frozenset({".sh", ".bash", ".zsh", ".rb", ".pl"})
CODE_EXTENSIONS: frozenset[str] = PYTHON_EXTENSIONS | CLIKE_EXTENSIONS | SHELL_EXTENSIONS

# Common Cyrillic, Greek, and Latin-lookalike confusables mapped to ASCII Latin
# skeletons (subset of UTS #39 confusables focused on identifier spoofing).
CONFUSABLE_TO_ASCII: dict[int, str] = {
    # Cyrillic uppercase
    0x0410: "A",
    0x0412: "B",
    0x0421: "C",
    0x0415: "E",
    0x041D: "H",
    0x0406: "I",
    0x0408: "J",
    0x041A: "K",
    0x041C: "M",
    0x041E: "O",
    0x0420: "P",
    0x0405: "S",
    0x0422: "T",
    0x0425: "X",
    0x04AE: "Y",
    # Cyrillic lowercase
    0x0430: "a",
    0x0441: "c",
    0x0435: "e",
    0x0456: "i",
    0x0458: "j",
    0x043A: "k",
    0x043E: "o",
    0x0440: "p",
    0x0455: "s",
    0x0443: "y",
    0x0445: "x",
    0x04BB: "h",
    0x0501: "d",
    0x051B: "q",
    0x051D: "w",
    # Greek uppercase
    0x0391: "A",
    0x0392: "B",
    0x0395: "E",
    0x0396: "Z",
    0x0397: "H",
    0x0399: "I",
    0x039A: "K",
    0x039C: "M",
    0x039D: "N",
    0x039F: "O",
    0x03A1: "P",
    0x03A4: "T",
    0x03A5: "Y",
    0x03A7: "X",
    # Greek lowercase
    0x03B1: "a",
    0x03B5: "e",
    0x03B9: "i",
    0x03BA: "k",
    0x03BD: "v",
    0x03BF: "o",
    0x03C1: "p",
    0x03C5: "u",
    0x03C7: "x",
    # Latin-extended / IPA lookalikes
    0x0131: "i",
    0x0261: "g",
    0x1D04: "c",
    0x1D0F: "o",
    0x1D18: "p",
    0x1D20: "v",
    0x1D21: "w",
    0x1D22: "z",
}


@dataclass(frozen=True)
class AllowlistRule:
    """Path-based allowlist rule for translations or hostile test corpora."""

    name: str
    patterns: tuple[str, ...]
    categories: frozenset[str]
    codepoints: frozenset[int] = frozenset()
    reason: str = ""

    def matches(self, rel_path: str, category: str, codepoint: int | None) -> bool:
        if category not in self.categories:
            return False
        if self.codepoints and (codepoint is None or codepoint not in self.codepoints):
            return False
        norm = rel_path.replace("\\", "/")
        for pat in self.patterns:
            if fnmatch.fnmatchcase(norm, pat):
                return True
            if "/" not in pat and fnmatch.fnmatchcase(Path(norm).name, pat):
                return True
        return False


DEFAULT_ALLOWLIST_RULES: tuple[AllowlistRule, ...] = (
    AllowlistRule(
        name="translations-bidi-marks",
        patterns=("*.po", "*.pot"),
        categories=frozenset({CATEGORY_BIDI_MARK, CATEGORY_INVISIBLE}),
        codepoints=frozenset({0x200E, 0x200F, 0x061C, 0x200C, 0x200D}),
        reason="RTL directional marks and ZWNJ/ZWJ permitted in gettext translation catalogues",
    ),
    AllowlistRule(
        name="hostile-corpora",
        patterns=(
            "*/tests/*hostile*.py",
            "*/tests/*hostile*.rs",
            "*/tests/hostile.*",
            "tests/*hostile*.py",
            "*/corpus/*",
            "*/fixtures/hostile/*",
        ),
        categories=frozenset(
            {
                CATEGORY_BIDI_OVERRIDE,
                CATEGORY_BIDI_ISOLATE,
                CATEGORY_BIDI_MARK,
                CATEGORY_INVISIBLE,
                CATEGORY_HOMOGLYPH,
            }
        ),
        reason="Explicit hostile-input test corpora for security/robustness testing",
    ),
)


@dataclass(frozen=True)
class Finding:
    """A single Trojan Source, invisible character, or identifier homoglyph hit."""

    path: str
    line: int
    column: int
    category: str
    codepoint: str
    char_name: str
    snippet: str
    detail: str = ""
    allowlist_rule: str = ""


@dataclass(frozen=True)
class SkippedFile:
    """A file skipped during scanning for safety or format reasons."""

    path: str
    reason: str


@dataclass(frozen=True)
class ScanLimits:
    """Hardened resource limits for repository scanning."""

    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES
    max_files: int = DEFAULT_MAX_FILES
    max_depth: int = DEFAULT_MAX_DEPTH
    max_findings: int = DEFAULT_MAX_FINDINGS


@dataclass
class ScanReport:
    """Structured result of scanning one or more paths."""

    root: str
    files_scanned: int = 0
    findings: list[Finding] = field(default_factory=list)
    allowlisted: list[Finding] = field(default_factory=list)
    skipped: list[SkippedFile] = field(default_factory=list)
    truncated: bool = False


def is_enabled(env: dict[str, str] | None = None, cli_enable: bool = False) -> bool:
    """Return True if the checker is enabled via CLI flag or environment variable."""
    if cli_enable:
        return True
    mapping = os.environ if env is None else env
    raw = mapping.get(ENV_FLAG, "").strip().lower()
    return raw in TRUTHY_VALUES


def is_tag_codepoint(cp: int) -> bool:
    """Return True if codepoint is a Unicode Tag character (U+E0001 or U+E0020..U+E007F)."""
    return cp == 0xE0001 or (0xE0020 <= cp <= 0xE007F)


def classify_char(ch: str, offset: int) -> tuple[str, str] | None:
    """Classify a character into (category, name) or None if benign."""
    cp = ord(ch)
    if cp in BIDI_OVERRIDE_CODEPOINTS:
        return CATEGORY_BIDI_OVERRIDE, BIDI_OVERRIDE_CODEPOINTS[cp]
    if cp in BIDI_ISOLATE_CODEPOINTS:
        return CATEGORY_BIDI_ISOLATE, BIDI_ISOLATE_CODEPOINTS[cp]
    if cp in BIDI_MARK_CODEPOINTS:
        return CATEGORY_BIDI_MARK, BIDI_MARK_CODEPOINTS[cp]
    if cp == 0xFEFF:
        if offset == 0:
            return None
        return CATEGORY_INVISIBLE, INVISIBLE_CODEPOINTS[0xFEFF]
    if cp in INVISIBLE_CODEPOINTS:
        return CATEGORY_INVISIBLE, INVISIBLE_CODEPOINTS[cp]
    if is_tag_codepoint(cp):
        name = unicodedata.name(ch, f"UNICODE TAG U+{cp:04X}")
        return CATEGORY_INVISIBLE, name
    return None


def escape_codepoint(cp: int) -> str:
    """Format a codepoint as a Python-style escape sequence."""
    if cp <= 0xFFFF:
        return f"\\u{cp:04x}"
    return f"\\U{cp:08x}"


def sanitize_display(text: str, max_len: int = MAX_SNIPPET_CHARS) -> str:
    """Escape BiDi, invisible, Tag, and C0/C1 control characters for safe output."""
    parts: list[str] = []
    for ch in text:
        cp = ord(ch)
        if cp == 0x09:
            parts.append("\\t")
        elif cp == 0x0A:
            parts.append("\\n")
        elif cp == 0x0D:
            parts.append("\\r")
        elif (
            cp < 0x20
            or 0x7F <= cp <= 0x9F
            or cp in DANGEROUS_CODEPOINTS
            or is_tag_codepoint(cp)
            or unicodedata.category(ch) in {"Cf", "Cc", "Cs"}
        ):
            parts.append(escape_codepoint(cp))
        else:
            parts.append(ch)
    out = "".join(parts)
    if len(out) > max_len:
        return out[: max_len - 3] + "..."
    return out


def sanitize_markdown_cell(text: str, max_len: int = MAX_SNIPPET_CHARS) -> str:
    """Sanitize text for safe inclusion inside a Markdown table cell."""
    cleaned = sanitize_display(text, max_len=max_len)
    return cleaned.replace("|", "\\|").replace("`", "'")


def _char_script(ch: str) -> str | None:
    """Return a coarse Unicode script bucket for letters, or None for non-letters."""
    cat = unicodedata.category(ch)
    if not cat.startswith("L"):
        return None
    cp = ord(ch)
    if 0x0041 <= cp <= 0x007A:
        return "LATIN"
    name = unicodedata.name(ch, "")
    for script in ("LATIN", "CYRILLIC", "GREEK", "ARMENIAN", "CHEROKEE", "HEBREW", "ARABIC"):
        if script in name:
            return script
    if "MATHEMATICAL" in name:
        return "MATH_ALPHA"
    if "FULLWIDTH" in name:
        return "FULLWIDTH"
    return "OTHER"


def _confusable_skeleton(ident: str) -> tuple[str, list[tuple[str, int, str]]]:
    """Compute ASCII confusable skeleton and return (skeleton, mapped_chars)."""
    out: list[str] = []
    mapped: list[tuple[str, int, str]] = []
    for ch in ident:
        cp = ord(ch)
        if cp in CONFUSABLE_TO_ASCII:
            ascii_eq = CONFUSABLE_TO_ASCII[cp]
            out.append(ascii_eq)
            mapped.append((ch, cp, ascii_eq))
        else:
            out.append(ch)
    return "".join(out), mapped


def check_identifier_homoglyph(ident: str) -> tuple[str, int, str] | None:
    """Inspect an identifier for mixed-script or pure-confusable spoofing.

    Returns ``(codepoint_hex, first_non_ascii_cp, detail)`` if suspicious, else None.
    """
    if ident.isascii():
        return None

    scripts: set[str] = set()
    first_non_ascii_cp = 0
    for ch in ident:
        cp = ord(ch)
        if cp > 0x7F and first_non_ascii_cp == 0:
            first_non_ascii_cp = cp
        sc = _char_script(ch)
        if sc is not None:
            scripts.add(sc)

    skeleton, mapped = _confusable_skeleton(ident)

    if len(scripts) > 1:
        sorted_scripts = "+".join(sorted(scripts))
        detail = f"mixed-script identifier ({sorted_scripts})"
        if mapped:
            sample = ", ".join(f"U+{cp:04X}->'{eq}'" for _, cp, eq in mapped[:4])
            detail += f"; confusables: {sample}"
        return f"U+{first_non_ascii_cp:04X}", first_non_ascii_cp, detail

    if mapped and skeleton.isascii():
        sample = ", ".join(f"U+{cp:04X}->'{eq}'" for _, cp, eq in mapped[:4])
        detail = (
            f"confusable non-ASCII identifier spoofing ASCII '{sanitize_display(skeleton, 40)}' "
            f"({sample})"
        )
        return f"U+{mapped[0][1]:04X}", mapped[0][1], detail

    return None


def _iter_python_identifiers(text: str) -> Iterable[tuple[str, int, int]]:
    """Yield (identifier, line, col_1based) from Python source code tokens."""
    try:
        tokens = tokenize.generate_tokens(io.StringIO(text).readline)
        for tok in tokens:
            if tok.type == tokenize.NAME:
                yield tok.string, tok.start[0], tok.start[1] + 1
    except (tokenize.TokenError, IndentationError):
        return


def _iter_generic_code_identifiers(
    text: str, *, hash_comments: bool
) -> Iterable[tuple[str, int, int]]:
    """Extract identifier tokens from C-like or shell source, skipping comments/strings."""
    n = len(text)
    i = 0
    line = 1
    col = 1

    while i < n:
        ch = text[i]
        if ch == "\n":
            line += 1
            col = 1
            i += 1
            continue

        # Line comment: # (shell) or // (C-like)
        if (hash_comments and ch == "#") or (
            not hash_comments and ch == "/" and i + 1 < n and text[i + 1] == "/"
        ):
            while i < n and text[i] != "\n":
                i += 1
                col += 1
            continue

        # Block comment: /* ... */
        if not hash_comments and ch == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            col += 2
            while i < n:
                if text[i] == "\n":
                    line += 1
                    col = 1
                    i += 1
                elif text[i] == "*" and i + 1 < n and text[i + 1] == "/":
                    i += 2
                    col += 2
                    break
                else:
                    i += 1
                    col += 1
            continue

        # String or char literal
        if ch in {'"', "'", "`"}:
            quote = ch
            i += 1
            col += 1
            while i < n:
                c = text[i]
                if c == "\\":
                    i += 2
                    col += 2
                    continue
                if c == "\n":
                    line += 1
                    col = 1
                    i += 1
                    if quote != "`":
                        break
                    continue
                i += 1
                col += 1
                if c == quote:
                    break
            continue

        # Identifier start
        if ch == "_" or ch.isalpha():
            start_col = col
            start = i
            i += 1
            col += 1
            while i < n and (text[i] == "_" or text[i].isalnum()):
                i += 1
                col += 1
            yield text[start:i], line, start_col
            continue

        i += 1
        col += 1


def _safe_open_read(path: Path, max_bytes: int) -> tuple[bytes | None, str | None]:
    """Safely open a regular file with O_NOFOLLOW | O_NONBLOCK and read up to max_bytes.

    Returns ``(data, None)`` on success or ``(None, skip_reason)`` on refusal/skip.
    """
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    flags |= getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        if exc.errno in {getattr(os, "ELOOP", 40), 40}:
            return None, "symlink"
        return None, f"open_error:{exc.strerror or exc.errno}"

    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None, "not_regular_file"
        if st.st_size > max_bytes:
            return None, f"oversized:{st.st_size}>{max_bytes}"

        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, min(65536, max_bytes - total + 1))
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                return None, f"oversized:>{max_bytes}"
            chunks.append(chunk)
        return b"".join(chunks), None
    except OSError as exc:
        return None, f"read_error:{exc.strerror or exc.errno}"
    finally:
        os.close(fd)


def _match_allowlist(
    rules: Sequence[AllowlistRule],
    rel_path: str,
    category: str,
    codepoint: int | None,
) -> str:
    """Return the first matching allowlist rule name, or empty string."""
    for rule in rules:
        if rule.matches(rel_path, category, codepoint):
            return rule.name
    return ""


def scan_text(
    text: str,
    rel_path: str,
    rules: Sequence[AllowlistRule] = DEFAULT_ALLOWLIST_RULES,
    *,
    check_homoglyphs: bool | None = None,
    max_findings: int = DEFAULT_MAX_FINDINGS,
) -> tuple[list[Finding], list[Finding], bool]:
    """Scan decoded text for BiDi, invisible chars, and identifier homoglyphs.

    Returns ``(findings, allowlisted, truncated)``.
    """
    findings: list[Finding] = []
    allowlisted: list[Finding] = []
    truncated = False

    lines = text.splitlines()
    line_num = 1
    col_num = 1

    for idx, ch in enumerate(text):
        if ch == "\n":
            line_num += 1
            col_num = 1
            continue

        classified = classify_char(ch, idx)
        if classified is not None:
            category, char_name = classified
            cp = ord(ch)
            raw_line = lines[line_num - 1] if line_num - 1 < len(lines) else ""
            rule_name = _match_allowlist(rules, rel_path, category, cp)
            finding = Finding(
                path=rel_path,
                line=line_num,
                column=col_num,
                category=category,
                codepoint=f"U+{cp:04X}",
                char_name=char_name,
                snippet=sanitize_display(raw_line),
                allowlist_rule=rule_name,
            )
            if rule_name:
                allowlisted.append(finding)
            else:
                if len(findings) >= max_findings:
                    truncated = True
                    return findings, allowlisted, truncated
                findings.append(finding)

        col_num += 1

    ext = Path(rel_path).suffix.lower()
    should_check_homoglyphs = (
        ext in CODE_EXTENSIONS if check_homoglyphs is None else check_homoglyphs
    )
    if should_check_homoglyphs:
        if ext in PYTHON_EXTENSIONS:
            ident_iter = _iter_python_identifiers(text)
        elif ext in SHELL_EXTENSIONS:
            ident_iter = _iter_generic_code_identifiers(text, hash_comments=True)
        else:
            ident_iter = _iter_generic_code_identifiers(text, hash_comments=False)

        seen_on_line: set[tuple[int, int]] = set()
        for ident, ident_line, ident_col in ident_iter:
            if (ident_line, ident_col) in seen_on_line:
                continue
            hit = check_identifier_homoglyph(ident)
            if hit is None:
                continue
            seen_on_line.add((ident_line, ident_col))
            cp_str, first_cp, detail = hit
            rule_name = _match_allowlist(rules, rel_path, CATEGORY_HOMOGLYPH, first_cp)
            finding = Finding(
                path=rel_path,
                line=ident_line,
                column=ident_col,
                category=CATEGORY_HOMOGLYPH,
                codepoint=cp_str,
                char_name=unicodedata.name(chr(first_cp), "NON-ASCII IDENTIFIER"),
                snippet=sanitize_display(ident, max_len=80),
                detail=detail,
                allowlist_rule=rule_name,
            )
            if rule_name:
                allowlisted.append(finding)
            else:
                if len(findings) >= max_findings:
                    truncated = True
                    return findings, allowlisted, truncated
                findings.append(finding)

    return findings, allowlisted, truncated


def _collect_git_tracked(root: Path) -> list[Path] | None:
    """Return git-tracked file paths under root, or None if git is unavailable."""
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-z"],
            check=True,
            capture_output=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    raw_items = proc.stdout.split(b"\x00")
    return [root / item.decode("utf-8", errors="surrogateescape") for item in raw_items if item]


def _walk_files(
    targets: Sequence[Path],
    root: Path,
    limits: ScanLimits,
    git_tracked: bool = False,
) -> tuple[list[tuple[Path, str]], list[SkippedFile], bool]:
    """Collect candidate regular file paths respecting depth and file-count limits."""
    collected: list[tuple[Path, str]] = []
    skipped: list[SkippedFile] = []
    truncated = False

    if git_tracked and len(targets) == 1 and targets[0].is_dir():
        tracked = _collect_git_tracked(targets[0])
        if tracked is not None:
            for p in tracked:
                if len(collected) >= limits.max_files:
                    truncated = True
                    break
                try:
                    rel = p.relative_to(root).as_posix()
                except ValueError:
                    rel = p.as_posix()
                collected.append((p, rel))
            return collected, skipped, truncated

    for target in targets:
        if target.is_symlink():
            skipped.append(SkippedFile(path=sanitize_display(str(target)), reason="symlink"))
            continue
        if target.is_file() or not target.is_dir():
            try:
                rel = target.relative_to(root).as_posix()
            except ValueError:
                rel = target.name
            collected.append((target, rel))
            continue

        base_depth = len(target.resolve().parts)
        for dirpath, dirnames, filenames in os.walk(target, topdown=True, followlinks=False):
            current = Path(dirpath)
            depth = len(current.resolve().parts) - base_depth
            if depth >= limits.max_depth:
                skipped.append(
                    SkippedFile(
                        path=sanitize_display(current.relative_to(root).as_posix()),
                        reason=f"max_depth_exceeded:{limits.max_depth}",
                    )
                )
                dirnames[:] = []
                continue

            dirnames[:] = sorted(
                d for d in dirnames if d not in SKIP_DIRS and not (current / d).is_symlink()
            )
            for fn in sorted(filenames):
                if len(collected) >= limits.max_files:
                    truncated = True
                    return collected, skipped, truncated
                fp = current / fn
                try:
                    rel = fp.relative_to(root).as_posix()
                except ValueError:
                    rel = fp.as_posix()
                collected.append((fp, rel))

    return collected, skipped, truncated


def scan_paths(
    targets: Sequence[Path],
    *,
    root: Path | None = None,
    rules: Sequence[AllowlistRule] = DEFAULT_ALLOWLIST_RULES,
    limits: ScanLimits | None = None,
    git_tracked: bool = False,
) -> ScanReport:
    """Scan one or more files or directories and return a structured ScanReport."""
    effective_limits = limits or ScanLimits()
    base_root = root or (targets[0] if len(targets) == 1 and targets[0].is_dir() else Path.cwd())
    report = ScanReport(root=sanitize_display(str(base_root)))

    candidates, walk_skipped, walk_truncated = _walk_files(
        targets, base_root, effective_limits, git_tracked=git_tracked
    )
    report.skipped.extend(walk_skipped)
    report.truncated = walk_truncated

    for fp, rel in candidates:
        raw, skip_reason = _safe_open_read(fp, effective_limits.max_file_bytes)
        if skip_reason is not None or raw is None:
            report.skipped.append(
                SkippedFile(path=sanitize_display(rel), reason=skip_reason or "unreadable")
            )
            continue

        if b"\x00" in raw[:BINARY_SNIFF_BYTES]:
            report.skipped.append(SkippedFile(path=sanitize_display(rel), reason="binary"))
            continue

        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            report.skipped.append(SkippedFile(path=sanitize_display(rel), reason="non_utf8"))
            continue

        report.files_scanned += 1
        remaining = effective_limits.max_findings - len(report.findings)
        if remaining <= 0:
            report.truncated = True
            break

        file_findings, file_allowlisted, file_trunc = scan_text(
            text,
            sanitize_display(rel, max_len=240),
            rules=rules,
            max_findings=remaining,
        )
        report.findings.extend(file_findings)
        report.allowlisted.extend(file_allowlisted)
        if file_trunc:
            report.truncated = True
            break

    return report


def load_allowlist_toml(path: Path, max_bytes: int = 256 * 1024) -> tuple[AllowlistRule, ...]:
    """Load custom allowlist rules from a TOML file safely."""
    raw, err = _safe_open_read(path, max_bytes)
    if err is not None or raw is None:
        raise ValueError(f"cannot read allowlist {sanitize_display(str(path))}: {err}")
    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"invalid allowlist TOML: {exc}") from exc

    raw_rules = data.get("rules", [])
    if not isinstance(raw_rules, list):
        raise ValueError("allowlist TOML 'rules' must be an array of tables")

    parsed: list[AllowlistRule] = []
    for idx, entry in enumerate(raw_rules):
        if not isinstance(entry, dict):
            raise ValueError(f"allowlist rule #{idx} must be a table")
        name = entry.get("name")
        patterns = entry.get("patterns")
        categories = entry.get("categories")
        reason = entry.get("reason", "")
        codepoints_raw = entry.get("codepoints", [])

        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"allowlist rule #{idx} requires non-empty string 'name'")
        if (
            not isinstance(patterns, list)
            or not patterns
            or not all(isinstance(p, str) and p.strip() for p in patterns)
        ):
            raise ValueError(f"allowlist rule '{name}' requires non-empty string list 'patterns'")
        if (
            not isinstance(categories, list)
            or not categories
            or not all(isinstance(c, str) and c in ALL_CATEGORIES for c in categories)
        ):
            raise ValueError(
                f"allowlist rule '{name}' has invalid 'categories'; valid: {sorted(ALL_CATEGORIES)}"
            )
        if not isinstance(reason, str):
            raise ValueError(f"allowlist rule '{name}' field 'reason' must be a string")

        codepoints: set[int] = set()
        if not isinstance(codepoints_raw, list):
            raise ValueError(f"allowlist rule '{name}' field 'codepoints' must be a list")
        for cp_item in codepoints_raw:
            if isinstance(cp_item, int):
                codepoints.add(cp_item)
            elif isinstance(cp_item, str) and cp_item.upper().startswith("U+"):
                try:
                    codepoints.add(int(cp_item[2:], 16))
                except ValueError as exc:
                    raise ValueError(
                        f"allowlist rule '{name}' has invalid codepoint '{cp_item}'"
                    ) from exc
            else:
                raise ValueError(f"allowlist rule '{name}' has invalid codepoint entry")

        parsed.append(
            AllowlistRule(
                name=name.strip(),
                patterns=tuple(patterns),
                categories=frozenset(categories),
                codepoints=frozenset(codepoints),
                reason=reason.strip(),
            )
        )

    return tuple(parsed)


def format_text(report: ScanReport, *, show_allowlisted: bool = False) -> str:
    """Render a ScanReport as human-readable plain text (escaped)."""
    lines: list[str] = []
    for f in report.findings:
        extra = f" ({f.detail})" if f.detail else ""
        lines.append(
            f"{f.path}:{f.line}:{f.column}: {f.category} {f.codepoint} "
            f"[{f.char_name}]{extra}: {f.snippet}"
        )
    if show_allowlisted:
        for f in report.allowlisted:
            lines.append(
                f"{f.path}:{f.line}:{f.column}: allowlisted({f.allowlist_rule}) "
                f"{f.category} {f.codepoint} [{f.char_name}]: {f.snippet}"
            )
    summary = (
        f"Scanned {report.files_scanned} file(s): "
        f"{len(report.findings)} finding(s), "
        f"{len(report.allowlisted)} allowlisted, "
        f"{len(report.skipped)} skipped."
    )
    if report.truncated:
        summary += " (TRUNCATED at configured limit)"
    lines.append(summary)
    return "\n".join(lines) + "\n"


def format_markdown(report: ScanReport, *, show_allowlisted: bool = False) -> str:
    """Render a ScanReport as a sanitized Markdown report."""
    out: list[str] = [
        "# BiDi, Invisible Character & Homoglyph Audit",
        "",
        f"- **Root**: `{sanitize_markdown_cell(report.root, 200)}`",
        f"- **Files scanned**: {report.files_scanned}",
        f"- **Findings**: {len(report.findings)}",
        f"- **Allowlisted**: {len(report.allowlisted)}",
        f"- **Skipped**: {len(report.skipped)}",
        f"- **Truncated**: {'yes' if report.truncated else 'no'}",
        "",
    ]
    if report.findings:
        out.extend(
            [
                "## Findings",
                "",
                "| File | Line:Col | Category | Codepoint | Snippet / Detail |",
                "|---|---|---|---|---|",
            ]
        )
        for f in report.findings:
            info = f.snippet
            if f.detail:
                info = f"{f.snippet} ({f.detail})"
            out.append(
                f"| `{sanitize_markdown_cell(f.path, 160)}` "
                f"| {f.line}:{f.column} "
                f"| `{f.category}` "
                f"| `{f.codepoint}` "
                f"| `{sanitize_markdown_cell(info, 100)}` |"
            )
        out.append("")
    else:
        out.extend(["No non-allowlisted findings detected.", ""])

    if show_allowlisted and report.allowlisted:
        out.extend(
            [
                "## Allowlisted",
                "",
                "| File | Line:Col | Rule | Category | Codepoint |",
                "|---|---|---|---|---|",
            ]
        )
        for f in report.allowlisted:
            out.append(
                f"| `{sanitize_markdown_cell(f.path, 160)}` "
                f"| {f.line}:{f.column} "
                f"| `{sanitize_markdown_cell(f.allowlist_rule, 60)}` "
                f"| `{f.category}` "
                f"| `{f.codepoint}` |"
            )
        out.append("")

    return "\n".join(out)


def format_json(report: ScanReport, *, show_allowlisted: bool = False) -> str:
    """Render a ScanReport as deterministic ASCII-safe JSON."""
    payload = {
        "root": report.root,
        "files_scanned": report.files_scanned,
        "findings_count": len(report.findings),
        "allowlisted_count": len(report.allowlisted),
        "skipped_count": len(report.skipped),
        "truncated": report.truncated,
        "findings": [asdict(f) for f in report.findings],
        "skipped": [asdict(s) for s in report.skipped],
    }
    if show_allowlisted:
        payload["allowlisted"] = [asdict(f) for f in report.allowlisted]
    return json.dumps(payload, indent=2, ensure_ascii=True) + "\n"


def _bounded_positive_int(raw: str, name: str, hard_max: int) -> int:
    try:
        val = int(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"{name} must be an integer") from exc
    if val < 1 or val > hard_max:
        raise argparse.ArgumentTypeError(f"{name} must be between 1 and {hard_max}")
    return val


def build_parser() -> argparse.ArgumentParser:
    """Construct the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="check_bidi_sources.py",
        description=(
            "Offline read-only scanner for Trojan Source BiDi controls, "
            "invisible characters, and identifier homoglyphs."
        ),
    )
    parser.add_argument(
        "paths",
        nargs="*",
        default=["."],
        help="Files or directories to scan (default: current directory).",
    )
    parser.add_argument(
        "--enable",
        action="store_true",
        help=f"Enable scanning (alternative to {ENV_FLAG}=1; disabled by default).",
    )
    parser.add_argument(
        "--format",
        choices=("text", "markdown", "json"),
        default="text",
        help="Output format (default: text).",
    )
    parser.add_argument(
        "--allowlist",
        type=Path,
        default=None,
        help="Path to a TOML file with additional allowlist rules.",
    )
    parser.add_argument(
        "--no-default-allowlist",
        action="store_true",
        help="Disable built-in allowlist rules for translations and hostile corpora.",
    )
    parser.add_argument(
        "--show-allowlisted",
        action="store_true",
        help="Include allowlisted hits in the report output.",
    )
    parser.add_argument(
        "--git-tracked",
        action="store_true",
        help="Scan only git-tracked files when given a single directory.",
    )
    parser.add_argument(
        "--max-file-bytes",
        type=lambda s: _bounded_positive_int(s, "--max-file-bytes", HARD_MAX_FILE_BYTES),
        default=DEFAULT_MAX_FILE_BYTES,
        help=f"Maximum regular file size in bytes (default: {DEFAULT_MAX_FILE_BYTES}).",
    )
    parser.add_argument(
        "--max-files",
        type=lambda s: _bounded_positive_int(s, "--max-files", HARD_MAX_FILES),
        default=DEFAULT_MAX_FILES,
        help=f"Maximum number of files to scan (default: {DEFAULT_MAX_FILES}).",
    )
    parser.add_argument(
        "--max-depth",
        type=lambda s: _bounded_positive_int(s, "--max-depth", HARD_MAX_DEPTH),
        default=DEFAULT_MAX_DEPTH,
        help=f"Maximum directory traversal depth (default: {DEFAULT_MAX_DEPTH}).",
    )
    parser.add_argument(
        "--max-findings",
        type=lambda s: _bounded_positive_int(s, "--max-findings", HARD_MAX_FINDINGS),
        default=DEFAULT_MAX_FINDINGS,
        help=f"Maximum number of findings to record (default: {DEFAULT_MAX_FINDINGS}).",
    )
    return parser


def main(argv: Sequence[str] | None = None, env: dict[str, str] | None = None) -> int:
    """CLI entry point returning exit code 0, 1, or 2."""
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else EXIT_USAGE
        return EXIT_OK if code == 0 else EXIT_USAGE

    if not is_enabled(env=env, cli_enable=args.enable):
        sys.stdout.write(
            f"check_bidi_sources: disabled by default; set {ENV_FLAG}=1 or pass --enable.\n"
        )
        return EXIT_OK

    targets = [Path(p) for p in args.paths]
    for target in targets:
        if not target.exists() and not target.is_symlink():
            sys.stderr.write(
                f"check_bidi_sources: path does not exist: {sanitize_display(str(target))}\n"
            )
            return EXIT_USAGE

    rules: list[AllowlistRule] = []
    if not args.no_default_allowlist:
        rules.extend(DEFAULT_ALLOWLIST_RULES)
    if args.allowlist is not None:
        try:
            rules.extend(load_allowlist_toml(args.allowlist))
        except ValueError as exc:
            sys.stderr.write(f"check_bidi_sources: {exc}\n")
            return EXIT_USAGE

    limits = ScanLimits(
        max_file_bytes=args.max_file_bytes,
        max_files=args.max_files,
        max_depth=args.max_depth,
        max_findings=args.max_findings,
    )
    report = scan_paths(
        targets,
        rules=tuple(rules),
        limits=limits,
        git_tracked=args.git_tracked,
    )

    if args.format == "markdown":
        sys.stdout.write(format_markdown(report, show_allowlisted=args.show_allowlisted))
    elif args.format == "json":
        sys.stdout.write(format_json(report, show_allowlisted=args.show_allowlisted))
    else:
        sys.stdout.write(format_text(report, show_allowlisted=args.show_allowlisted))

    return EXIT_FINDINGS if report.findings else EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
