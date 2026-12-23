#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Replace raw BiDi and invisible characters in test files with escape sequences.

Hostile and robustness tests need BiDi controls (U+202A..U+202E, U+2066..U+2069,
U+200E, U+200F, U+061C) and invisible characters (U+200B, U+200D, U+00AD, ...)
in their data. When such a character is written raw into the source file, a
reviewer, a diff viewer or an editor can show the line differently from what
the interpreter sees (Trojan Source, CVE-2021-42574). This tool rewrites every
raw occurrence inside a string literal as the equivalent escape of that
language, so the source becomes plain ASCII there while the runtime value of
every string stays exactly the same:

* Python (`.py`, `.pyi`): `\\uXXXX` / `\\UXXXXXXXX` in ordinary and
  f-string literals; UTF-8 byte escapes `\\xNN` in `bytes` literals.
* TOML (`.toml`): `\\uXXXX` / `\\UXXXXXXXX` in basic strings.
* Rust (`.rs`): `\\u{XXXX}` in ordinary string, byte-string and char literals.

A character is rewritten only when the rewrite provably keeps the value:
raw strings (`r"..."`, TOML literal strings, Rust raw strings), comments,
code outside literals, characters that are part of an existing escape and
unsupported file types are left untouched and reported as `skipped`. After
rewriting, the tool checks the result itself: for Python the AST of the module
and all of its string and bytes constants must be equal before and after, and
for TOML the document parsed by `tomllib` must be equal. If a check fails,
nothing is proposed for that file.

By default the tool only prints a report. `--diff` prints a unified diff that
can be applied with `git apply`; files are never modified unless `--write`
is given explicitly. The tool is offline, needs no root and reads only files
tracked by git (or the paths given on the command line).

New behaviour is gated behind `VILNA_ESCAPE_INVISIBLE=1` or `--enable`
(off by default).

Exit codes:
  0 - nothing to rewrite (clean), diff/write finished, or disabled by default
  1 - raw characters found that can be rewritten (report mode, `--check`)
  2 - invalid arguments, missing path, or a failed self-check
"""

from __future__ import annotations

import argparse
import ast
import difflib
import io
import json
import os
import subprocess
import sys
import tokenize
import tomllib
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

ENV_FLAG = "VILNA_ESCAPE_INVISIBLE"
TRUTHY_VALUES = frozenset({"1", "true", "yes", "on"})

EXIT_OK = 0
EXIT_FINDINGS = 1
EXIT_USAGE = 2

DEFAULT_MAX_FILE_BYTES = 4 * 1024 * 1024
HARD_MAX_FILE_BYTES = 32 * 1024 * 1024
DEFAULT_MAX_FILES = 20_000
HARD_MAX_FILES = 200_000

BIDI_CODEPOINTS: dict[int, str] = {
    0x061C: "ALM",
    0x200E: "LRM",
    0x200F: "RLM",
    0x202A: "LRE",
    0x202B: "RLE",
    0x202C: "PDF",
    0x202D: "LRO",
    0x202E: "RLO",
    0x2066: "LRI",
    0x2067: "RLI",
    0x2068: "FSI",
    0x2069: "PDI",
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
    0xFEFF: "ZERO WIDTH NO-BREAK SPACE",
    0xFFA0: "HALFWIDTH HANGUL FILLER",
}
for _cp in range(0xE0000, 0xE0080):
    INVISIBLE_CODEPOINTS.setdefault(_cp, "TAG CHARACTER")

TARGET_CODEPOINTS: frozenset[int] = frozenset(BIDI_CODEPOINTS) | frozenset(
    INVISIBLE_CODEPOINTS
)
BIDI_SET: frozenset[int] = frozenset(BIDI_CODEPOINTS)

TEST_DIR_NAMES = frozenset({"tests", "test", "bench", "conformance"})
PYTHON_SUFFIXES = frozenset({".py", ".pyi"})
SUPPORTED_SUFFIXES = PYTHON_SUFFIXES | {".toml", ".rs"}
SKIP_DIRS = frozenset({".git", "__pycache__", "target", ".venv", "node_modules"})


def is_test_path(rel: str) -> bool:
    """True for test sources and test data (tests/, bench/, conformance/, test_*)."""
    parts = rel.replace("\\", "/").split("/")
    name = parts[-1]
    if any(part in TEST_DIR_NAMES for part in parts[:-1]):
        return True
    stem = name.split(".")[0]
    return stem.startswith("test_") or stem.endswith("_test") or stem == "hostile"


def char_label(cp: int) -> str:
    return BIDI_CODEPOINTS.get(cp) or INVISIBLE_CODEPOINTS.get(cp) or "OTHER"


def fmt_cp(cp: int) -> str:
    return f"U+{cp:04X}"


def is_target(ch: str, offset: int) -> bool:
    cp = ord(ch)
    if cp == 0xFEFF and offset == 0:
        return False  # a leading UTF-8 BOM is a file marker, not data
    return cp in TARGET_CODEPOINTS


@dataclass(frozen=True)
class Replacement:
    path: str
    line: int
    column: int
    codepoint: str
    name: str
    kind: str  # bidi | invisible
    context: str
    escape: str


@dataclass(frozen=True)
class Skipped:
    path: str
    line: int
    column: int
    codepoint: str
    name: str
    context: str
    reason: str


@dataclass
class FileResult:
    path: str
    original: str
    rewritten: str
    replacements: list[Replacement] = field(default_factory=list)
    skipped: list[Skipped] = field(default_factory=list)
    verified: bool = True
    verify_error: str = ""

    @property
    def changed(self) -> bool:
        return self.rewritten != self.original


def py_escape(cp: int) -> str:
    return f"\\u{cp:04x}" if cp <= 0xFFFF else f"\\U{cp:08x}"


def utf8_byte_escape(cp: int) -> str:
    return "".join(f"\\x{b:02x}" for b in chr(cp).encode("utf-8"))


def rust_escape(cp: int) -> str:
    return f"\\u{{{cp:04x}}}"


def _string_prefix(token_text: str) -> tuple[str, str]:
    i = 0
    while i < len(token_text) and token_text[i] not in "\"'":
        i += 1
    return token_text[:i].lower(), token_text[i:]


def _line_starts(text: str) -> list[int]:
    starts = [0]
    for i, ch in enumerate(text):
        if ch == "\n":
            starts.append(i + 1)
    return starts


class _Locator:
    def __init__(self, path: str, text: str) -> None:
        self.path = path
        self.text = text
        self.starts = _line_starts(text)

    def line_col(self, off: int) -> tuple[int, int]:
        line = self.text.count("\n", 0, off) + 1
        return line, off - self.starts[line - 1] + 1

    def offset_of(self, pos: tuple[int, int]) -> int:
        line, col = pos
        return self.starts[line - 1] + col


def _rewrite_body(
    body: str, base: int, escape
) -> tuple[str, list[tuple[int, int, str]], list[int]]:
    """Escape target chars in a literal body, respecting existing backslashes.

    Returns (new body, hits (offset, cp, escape), offsets of untouched targets).
    A backslash consumes the next character, so a target char right after a
    backslash belongs to an escape sequence and is left alone.
    """
    out: list[str] = []
    hits: list[tuple[int, int, str]] = []
    untouched: list[int] = []
    i = 0
    n = len(body)
    while i < n:
        ch = body[i]
        if ch == "\\":
            out.append(ch)
            if i + 1 < n:
                nxt = body[i + 1]
                if is_target(nxt, base + i + 1):
                    untouched.append(base + i + 1)
                out.append(nxt)
                i += 2
            else:
                i += 1
            continue
        if is_target(ch, base + i):
            rep = escape(ord(ch))
            out.append(rep)
            hits.append((base + i, ord(ch), rep))
        else:
            out.append(ch)
        i += 1
    return "".join(out), hits, untouched


def _record(result: FileResult, loc: _Locator, hits, context: str) -> None:
    for off, cp, rep in hits:
        line, col = loc.line_col(off)
        result.replacements.append(
            Replacement(
                loc.path,
                line,
                col,
                fmt_cp(cp),
                char_label(cp),
                "bidi" if cp in BIDI_SET else "invisible",
                context,
                rep,
            )
        )


def _skip(
    result: FileResult, loc: _Locator, off: int, context: str, reason: str
) -> None:
    line, col = loc.line_col(off)
    cp = ord(loc.text[off])
    result.skipped.append(
        Skipped(loc.path, line, col, fmt_cp(cp), char_label(cp), context, reason)
    )


def _apply_edits(text: str, edits: list[tuple[int, int, str]]) -> str:
    pieces: list[str] = []
    last = 0
    for s, e, new in sorted(edits):
        pieces.append(text[last:s])
        pieces.append(new)
        last = e
    pieces.append(text[last:])
    return "".join(pieces)


# --------------------------------------------------------------------------
# Python
# --------------------------------------------------------------------------


def rewrite_python(path: str, text: str) -> FileResult:
    result = FileResult(path=path, original=text, rewritten=text)
    loc = _Locator(path, text)
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(text).readline))
    except (tokenize.TokenError, IndentationError, SyntaxError) as exc:
        result.verified = False
        result.verify_error = f"cannot tokenize: {type(exc).__name__}"
        return result

    fs_start = getattr(tokenize, "FSTRING_START", None)
    fs_middle = getattr(tokenize, "FSTRING_MIDDLE", None)
    fs_end = getattr(tokenize, "FSTRING_END", None)
    edits: list[tuple[int, int, str]] = []
    fstack: list[str] = []

    def handle(
        tok_text: str,
        tok_start: int,
        prefix: str,
        quote: str,
        context: str,
        *,
        prefix_in_token: bool = True,
    ) -> None:
        lead = (len(prefix) if prefix_in_token else 0) + len(quote)
        body_start = tok_start + lead
        end = len(tok_text) - len(quote) if quote else len(tok_text)
        body = tok_text[lead:end]
        raw = [
            body_start + k for k, ch in enumerate(body) if is_target(ch, body_start + k)
        ]
        if not raw:
            return
        if "r" in prefix:
            for off in raw:
                _skip(
                    result,
                    loc,
                    off,
                    context + "-raw",
                    "raw string: escapes are literal",
                )
            return
        is_bytes = "b" in prefix
        ctx = "python-bytes" if is_bytes else context
        new_body, hits, untouched = _rewrite_body(
            body, body_start, utf8_byte_escape if is_bytes else py_escape
        )
        for off in untouched:
            _skip(result, loc, off, ctx, "part of an existing escape sequence")
        if hits:
            _record(result, loc, hits, ctx)
            edits.append((body_start, body_start + len(body), new_body))

    for tok in tokens:
        ttype = tok.type
        if fs_start is not None and ttype == fs_start:
            fstack.append(tok.string)
            continue
        if fs_end is not None and ttype == fs_end:
            if fstack:
                fstack.pop()
            continue
        tok_start = loc.offset_of(tok.start)
        tok_end = loc.offset_of(tok.end)
        if ttype == tokenize.STRING:
            prefix, rest = _string_prefix(tok.string)
            quote = rest[:3] if rest[:3] in ('"""', "'''") else rest[:1]
            handle(tok.string, tok_start, prefix, quote, "python-str")
        elif fs_middle is not None and ttype == fs_middle:
            prefix, _rest = _string_prefix(fstack[-1] if fstack else 'f"')
            handle(
                tok.string, tok_start, prefix, "", "python-fstr", prefix_in_token=False
            )
        else:
            for k in range(tok_start, tok_end):
                if is_target(text[k], k):
                    ctx = "comment" if ttype == tokenize.COMMENT else "code"
                    _skip(result, loc, k, ctx, f"outside a string literal ({ctx})")

    if not edits:
        return result
    result.rewritten = _apply_edits(text, edits)
    _verify_python(result)
    return result


def _py_constants(tree: ast.AST) -> list[tuple[str, str]]:
    values: list[tuple[str, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)):
            values.append((type(node.value).__name__, repr(node.value)))
    return sorted(values)


def _verify_python(result: FileResult) -> None:
    try:
        before = ast.parse(result.original)
        after = ast.parse(result.rewritten)
    except SyntaxError as exc:
        result.verified = False
        result.verify_error = f"syntax error: {exc.msg}"
        return
    if _py_constants(before) != _py_constants(after):
        result.verified = False
        result.verify_error = "string or bytes constants differ after rewriting"
        return
    if ast.dump(before) != ast.dump(after):
        result.verified = False
        result.verify_error = "AST differs after rewriting"


# --------------------------------------------------------------------------
# TOML
# --------------------------------------------------------------------------


def rewrite_toml(path: str, text: str) -> FileResult:
    """Rewrite raw target characters inside TOML basic strings only."""
    result = FileResult(path=path, original=text, rewritten=text)
    loc = _Locator(path, text)
    out: list[str] = []
    n = len(text)
    i = 0
    state = "normal"  # normal | basic | mlbasic | literal | mlliteral | comment

    while i < n:
        ch = text[i]
        if state == "normal":
            if text.startswith('"""', i):
                state = "mlbasic"
                out.append('"""')
                i += 3
                continue
            if text.startswith("'''", i):
                state = "mlliteral"
                out.append("'''")
                i += 3
                continue
            if ch == '"':
                state = "basic"
            elif ch == "'":
                state = "literal"
            elif ch == "#":
                state = "comment"
            if is_target(ch, i):
                _skip(result, loc, i, "toml-" + state, "outside a basic string")
            out.append(ch)
            i += 1
            continue
        if state == "comment":
            if ch == "\n":
                state = "normal"
            elif is_target(ch, i):
                _skip(result, loc, i, "comment", "outside a string literal (comment)")
            out.append(ch)
            i += 1
            continue
        if state in ("literal", "mlliteral"):
            if state == "literal" and (ch == "'" or ch == "\n"):
                state = "normal"
            elif state == "mlliteral" and text.startswith("'''", i):
                state = "normal"
                out.append("'''")
                i += 3
                continue
            if is_target(ch, i):
                _skip(
                    result,
                    loc,
                    i,
                    "toml-literal",
                    "literal string: escapes are not processed",
                )
            out.append(ch)
            i += 1
            continue
        # basic or mlbasic
        if ch == "\\":
            out.append(ch)
            if i + 1 < n:
                if is_target(text[i + 1], i + 1):
                    _skip(
                        result,
                        loc,
                        i + 1,
                        "toml-" + state,
                        "part of an existing escape sequence",
                    )
                out.append(text[i + 1])
                i += 2
            else:
                i += 1
            continue
        if state == "basic" and (ch == '"' or ch == "\n"):
            state = "normal"
            out.append(ch)
            i += 1
            continue
        if state == "mlbasic" and ch == '"':
            j = i
            while j < n and text[j] == '"':
                j += 1
            if j - i >= 3:
                state = "normal"
            out.append(text[i:j])
            i = j
            continue
        if is_target(ch, i):
            cp = ord(ch)
            rep = py_escape(cp)
            line, col = loc.line_col(i)
            result.replacements.append(
                Replacement(
                    path,
                    line,
                    col,
                    fmt_cp(cp),
                    char_label(cp),
                    "bidi" if cp in BIDI_SET else "invisible",
                    "toml-" + state,
                    rep,
                )
            )
            out.append(rep)
        else:
            out.append(ch)
        i += 1
    result.rewritten = "".join(out)
    if result.changed:
        try:
            before = tomllib.loads(result.original)
            after = tomllib.loads(result.rewritten)
        except tomllib.TOMLDecodeError as exc:
            result.verified = False
            result.verify_error = f"TOML error: {exc}"
        else:
            if before != after or repr(before) != repr(after):
                result.verified = False
                result.verify_error = "TOML values differ after rewriting"
    return result


# --------------------------------------------------------------------------
# Rust
# --------------------------------------------------------------------------


def _is_ident_char(ch: str) -> bool:
    return ch.isalnum() or ch == "_"


def rewrite_rust(path: str, text: str) -> FileResult:
    """Rewrite raw target characters inside ordinary Rust string/char literals."""
    result = FileResult(path=path, original=text, rewritten=text)
    loc = _Locator(path, text)
    out: list[str] = []
    n = len(text)
    i = 0

    def skip_range(a: int, b: int, context: str, reason: str) -> None:
        for k in range(a, b):
            if is_target(text[k], k):
                _skip(result, loc, k, context, reason)

    def rewrite_body(a: int, b: int, is_bytes: bool, context: str) -> str:
        body = text[a:b]
        new_body, hits, untouched = _rewrite_body(
            body, a, utf8_byte_escape if is_bytes else rust_escape
        )
        for off in untouched:
            _skip(result, loc, off, context, "part of an existing escape sequence")
        _record(result, loc, hits, context)
        return new_body

    while i < n:
        ch = text[i]
        at_boundary = i == 0 or not _is_ident_char(text[i - 1])
        if text.startswith("//", i):
            j = text.find("\n", i)
            j = n if j < 0 else j
            skip_range(i, j, "comment", "outside a string literal (comment)")
            out.append(text[i:j])
            i = j
            continue
        if text.startswith("/*", i):
            depth = 1
            j = i + 2
            while j < n and depth:
                if text.startswith("/*", j):
                    depth += 1
                    j += 2
                elif text.startswith("*/", j):
                    depth -= 1
                    j += 2
                else:
                    j += 1
            skip_range(i, j, "comment", "outside a string literal (comment)")
            out.append(text[i:j])
            i = j
            continue
        # raw strings: r"...", r#"..."#, br#"..."#, cr"..."
        matched_raw = False
        if at_boundary and ch in "rbc":
            for prefix in ("br", "cr", "r"):
                if text.startswith(prefix, i):
                    k = i + len(prefix)
                    hashes = 0
                    while k < n and text[k] == "#":
                        hashes += 1
                        k += 1
                    if k < n and text[k] == '"':
                        close = '"' + "#" * hashes
                        j = text.find(close, k + 1)
                        j = n if j < 0 else j + len(close)
                        skip_range(i, j, "rust-raw", "raw string: escapes are literal")
                        matched_raw = True
                        out.append(text[i:j])
                        i = j
                        break
            if matched_raw:
                continue
        if ch == '"' or (ch == "b" and at_boundary and text.startswith('b"', i)):
            is_bytes = ch == "b"
            start = i + (2 if is_bytes else 1)
            j = start
            while j < n:
                c = text[j]
                if c == "\\":
                    j += 2
                    continue
                if c == '"':
                    break
                j += 1
            j = min(j, n)
            context = "rust-bytes" if is_bytes else "rust-str"
            out.append(text[i:start])
            out.append(rewrite_body(start, j, is_bytes, context))
            if j < n:
                out.append('"')
            i = j + 1
            continue
        if ch == "'":
            # char literal 'x', '\n', '\u{...}'; otherwise a lifetime 'a
            if i + 1 < n and text[i + 1] == "\\":
                k = text.find("'", i + 2)
                if 0 < k <= i + 13:
                    out.append("'" + rewrite_body(i + 1, k, False, "rust-char") + "'")
                    i = k + 1
                    continue
            elif i + 2 < n and text[i + 2] == "'" and text[i + 1] != "'":
                out.append("'" + rewrite_body(i + 1, i + 2, False, "rust-char") + "'")
                i += 3
                continue
        if is_target(ch, i):
            _skip(result, loc, i, "code", "outside a string literal (code)")
        out.append(ch)
        i += 1
    result.rewritten = "".join(out)
    return result


# --------------------------------------------------------------------------
# Driver
# --------------------------------------------------------------------------


def rewrite_text(path: str, text: str) -> FileResult:
    suffix = Path(path).suffix.lower()
    if suffix in PYTHON_SUFFIXES:
        return rewrite_python(path, text)
    if suffix == ".toml":
        return rewrite_toml(path, text)
    if suffix == ".rs":
        return rewrite_rust(path, text)
    result = FileResult(path=path, original=text, rewritten=text)
    loc = _Locator(path, text)
    for k, ch in enumerate(text):
        if is_target(ch, k):
            _skip(
                result,
                loc,
                k,
                "unsupported",
                f"unsupported file type {suffix or '(none)'}",
            )
    return result


def count_raw(text: str, *, bidi_only: bool = False) -> int:
    pool = BIDI_SET if bidi_only else TARGET_CODEPOINTS
    return sum(
        1
        for k, ch in enumerate(text)
        if ord(ch) in pool and not (ord(ch) == 0xFEFF and k == 0)
    )


def git_files(root: Path) -> list[str]:
    proc = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z"], capture_output=True, check=False
    )
    if proc.returncode != 0:
        return []
    return [p for p in proc.stdout.decode("utf-8", "surrogateescape").split("\0") if p]


def _walk(base: Path, root: Path) -> list[str]:
    rels: list[str] = []
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for fn in sorted(filenames):
            rels.append(os.path.relpath(os.path.join(dirpath, fn), root))
    return rels


def collect_files(
    root: Path, paths: Sequence[str], *, all_files: bool, max_files: int
) -> list[str]:
    rels: list[str] = []
    if paths:
        for p in paths:
            pp = Path(p)
            if not pp.is_absolute():
                pp = root / pp if not pp.exists() else pp
            if pp.is_file():
                rels.append(os.path.relpath(pp.resolve(), root))
            elif pp.is_dir():
                rels.extend(_walk(pp.resolve(), root))
            else:
                raise FileNotFoundError(p)
    else:
        rels = git_files(root) or _walk(root, root)
    chosen: list[str] = []
    for rel in rels:
        rel_norm = rel.replace(os.sep, "/")
        if Path(rel_norm).suffix.lower() not in SUPPORTED_SUFFIXES:
            continue
        if not all_files and not is_test_path(rel_norm):
            continue
        chosen.append(rel_norm)
    return sorted(dict.fromkeys(chosen))[: max_files + 1]


def split_lines_lf(text: str) -> list[str]:
    """Split only on "\n"; str.splitlines() would also split on U+2028/U+2029."""
    lines = text.split("\n")
    out = [line + "\n" for line in lines[:-1]]
    if lines[-1]:
        out.append(lines[-1])
    return out


def unified_diff(results: Iterable[FileResult]) -> str:
    chunks: list[str] = []
    for r in results:
        if not r.changed or not r.verified:
            continue
        diff = difflib.unified_diff(
            split_lines_lf(r.original),
            split_lines_lf(r.rewritten),
            fromfile=f"a/{r.path}",
            tofile=f"b/{r.path}",
            n=3,
        )
        for line in diff:
            chunks.append(line)
            if not line.endswith("\n"):
                chunks.append("\n\\ No newline at end of file\n")
    return "".join(chunks)


def safe(s: str) -> str:
    return "".join(
        c if c.isascii() and (c.isprintable() or c in "\n\t") else py_escape(ord(c))
        for c in s
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="escape_invisible_d243.py",
        description="Rewrite raw BiDi/invisible characters in test files as escape sequences.",
    )
    parser.add_argument(
        "paths",
        nargs="*",
        help="files or directories (default: git-tracked test files)",
    )
    parser.add_argument(
        "--root", default=".", help="repository root (default: current directory)"
    )
    parser.add_argument(
        "--enable", action="store_true", help=f"enable the tool (or set {ENV_FLAG}=1)"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--diff", action="store_true", help="print a unified diff instead of a report"
    )
    mode.add_argument("--write", action="store_true", help="rewrite the files in place")
    mode.add_argument(
        "--check",
        action="store_true",
        help="quiet: exit 1 if rewritable characters exist",
    )
    parser.add_argument(
        "--all-files", action="store_true", help="also scan non-test source files"
    )
    parser.add_argument("--format", choices=("text", "json"), default="text")
    parser.add_argument("--max-file-bytes", type=int, default=DEFAULT_MAX_FILE_BYTES)
    parser.add_argument("--max-files", type=int, default=DEFAULT_MAX_FILES)
    return parser


def is_enabled(env: dict[str, str] | None, cli_enable: bool) -> bool:
    if cli_enable:
        return True
    source = os.environ if env is None else env
    return source.get(ENV_FLAG, "").strip().lower() in TRUTHY_VALUES


def main(argv: Sequence[str] | None = None, env: dict[str, str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else EXIT_USAGE
        return EXIT_OK if code == 0 else EXIT_USAGE
    if not is_enabled(env, args.enable):
        sys.stdout.write(
            f"escape_invisible_d243: disabled by default; set {ENV_FLAG}=1 or pass --enable.\n"
        )
        return EXIT_OK
    if not (1 <= args.max_file_bytes <= HARD_MAX_FILE_BYTES) or not (
        1 <= args.max_files <= HARD_MAX_FILES
    ):
        sys.stderr.write("escape_invisible_d243: limit out of range\n")
        return EXIT_USAGE
    root = Path(args.root).resolve()
    if not root.is_dir():
        sys.stderr.write("escape_invisible_d243: root is not a directory\n")
        return EXIT_USAGE
    try:
        files = collect_files(
            root, args.paths, all_files=args.all_files, max_files=args.max_files
        )
    except FileNotFoundError as exc:
        sys.stderr.write(
            f"escape_invisible_d243: path does not exist: {safe(str(exc))}\n"
        )
        return EXIT_USAGE
    if len(files) > args.max_files:
        sys.stderr.write("escape_invisible_d243: too many files; raise --max-files\n")
        return EXIT_USAGE

    results: list[FileResult] = []
    for rel in files:
        full = root / rel
        if full.is_symlink() or not full.is_file():
            continue
        if full.stat().st_size > args.max_file_bytes:
            sys.stderr.write(
                f"escape_invisible_d243: file too large, skipped: {safe(rel)}\n"
            )
            continue
        try:
            text = full.read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            continue
        if not any(is_target(c, k) for k, c in enumerate(text)):
            continue
        results.append(rewrite_text(rel, text))

    failed = [r for r in results if not r.verified]
    rewritable = sum(len(r.replacements) for r in results if r.verified)

    if args.diff:
        sys.stdout.write(unified_diff(results))
    elif args.write:
        for r in results:
            if r.changed and r.verified:
                (root / r.path).write_bytes(r.rewritten.encode("utf-8"))
    elif not args.check:
        if args.format == "json":
            payload = {
                "files": [
                    {
                        "path": r.path,
                        "raw_before": count_raw(r.original),
                        "raw_bidi_before": count_raw(r.original, bidi_only=True),
                        "raw_after": count_raw(r.rewritten),
                        "raw_bidi_after": count_raw(r.rewritten, bidi_only=True),
                        "verified": r.verified,
                        "verify_error": r.verify_error,
                        "replacements": [dict(x.__dict__) for x in r.replacements],
                        "skipped": [dict(x.__dict__) for x in r.skipped],
                    }
                    for r in results
                ],
                "rewritable": rewritable,
                "skipped": sum(len(r.skipped) for r in results),
            }
            sys.stdout.write(json.dumps(payload, indent=2, ensure_ascii=True) + "\n")
        else:
            lines = [
                "escape_invisible_d243: raw BiDi/invisible characters in test files",
                "",
            ]
            for r in results:
                status = "verified" if r.verified else f"FAILED: {r.verify_error}"
                lines.append(
                    f"{r.path}: raw {count_raw(r.original)} "
                    f"(BiDi {count_raw(r.original, bidi_only=True)}), "
                    f"rewritable {len(r.replacements)}, skipped {len(r.skipped)}, "
                    f"raw after {count_raw(r.rewritten)} [{status}]"
                )
                for x in r.replacements:
                    lines.append(
                        f"  {x.line}:{x.column} {x.codepoint} {x.name} {x.context} -> {x.escape}"
                    )
                for x in r.skipped:
                    lines.append(
                        f"  {x.line}:{x.column} {x.codepoint} {x.name} {x.context}: "
                        f"skipped ({x.reason})"
                    )
            lines.append("")
            lines.append(
                f"total: files {len(results)}, raw {sum(count_raw(r.original) for r in results)} "
                f"(BiDi {sum(count_raw(r.original, bidi_only=True) for r in results)}), "
                f"rewritable {rewritable}, skipped {sum(len(r.skipped) for r in results)}, "
                f"failed self-checks {len(failed)}"
            )
            sys.stdout.write(safe("\n".join(lines)) + "\n")
    if args.write:
        sys.stderr.write(
            "escape_invisible_d243: written "
            f"{sum(1 for r in results if r.changed and r.verified)} file(s)\n"
        )

    if failed:
        for r in failed:
            sys.stderr.write(
                f"escape_invisible_d243: self-check failed for {safe(r.path)}: {r.verify_error}\n"
            )
        return EXIT_USAGE
    if args.write or args.diff:
        return EXIT_OK
    return EXIT_FINDINGS if rewritable else EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
