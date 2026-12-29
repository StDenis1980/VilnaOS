#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check the drafts of the CRA technical documentation (docs/cra/*.md).

The drafts in docs/cra (the index README.md, technical-documentation.md,
risk-assessment.md and support-period.md) are read and three kinds of problems
are reported:

- broken links: an inline link or image ``[text](target)``, a reference link
  ``[text][label]`` or a reference definition ``[label]: target`` whose local
  target does not exist, whose ``#anchor`` is not a heading (or an explicit
  ``id``/``name``) of the target Markdown file, that leaves the repository,
  that goes through a symbolic link out of the repository, that is empty
  ``[]()``, or link syntax that is not closed; an external ``https://``,
  ``http://`` or ``mailto:`` target is never fetched, only its syntax is
  checked (a scheme, a host, no spaces);
- empty sections: a heading whose section (down to the next heading of the
  same or a higher level) has no text, or only placeholder text (TODO, TBD,
  FIXME, XXX, "...", "coming soon" and the like, in Ukrainian, English and
  Spanish), or only an empty table or list; a heading followed by a
  sub-heading with real content is not empty;
- conflicting support periods: the length of the support period that the
  drafts state for Vilna ("5 years", "60 months", "5 років", "5 años", "five
  years", "не менше 5 років"), compared with each other and with the canonical
  statement in SECURITY.md; statements about other products (Ubuntu, Debian,
  Fedora ...), the expected lifetime of a computer, the 10-year availability
  of security updates and the retention of documentation are not support
  periods of Vilna and are not compared. End dates of support ("until 2031",
  "до 2031 року") are compared with each other.

Only regular files inside the repository are read; a symbolic link, a folder,
a FIFO or another special file, a file that is not UTF-8, a file with NUL
bytes, a file above the size limit or a folder nested deeper than the depth
limit cannot be checked (exit code 2). Nothing is written, nothing is run and
nothing is read from the network.

The check is off unless VILNA_CHECK_CRA_DOCS=1 is set or --enable is given;
without it the exit code is 2.

Run: VILNA_CHECK_CRA_DOCS=1 python3 tools/check_cra_docs.py [--root DIR] [--json]
Exit code: 0 all good, 1 problems found, 2 wrong call, switched off, or an
input that cannot be checked.
"""

from __future__ import annotations

import argparse
import bisect
import html
import json
import os
import posixpath
import re
import stat
import sys
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote, urlsplit

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
ENABLE_ENV = "VILNA_CHECK_CRA_DOCS"

CRA_DIR = "docs/cra"
CANONICAL = "SECURITY.md"
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_FILES = 500
MAX_DEPTH = 16
MAX_FINDINGS = 5000
MAX_LINE = 20_000
MAX_DESTINATION = 4096
MAX_MESSAGE = 300

MARKDOWN_SUFFIXES = (".md", ".markdown")


class InputError(Exception):
    """The input cannot be checked (exit code 2)."""


class UsageError(Exception):
    """The call is wrong (exit code 2)."""


@dataclass
class Finding:
    path: str
    line: int
    rule: str
    message: str

    def render(self) -> str:
        return f"{self.path}:{self.line}: error: {self.rule}: {self.message}"


# ------------------------------------------------------------------------------ reading


def safe_text(text: str) -> str:
    """Text fit for one line of output: control and bidi characters shown as escapes."""
    out = []
    for ch in text[:MAX_MESSAGE]:
        cat = unicodedata.category(ch)
        if cat in ("Cc", "Cf", "Cs", "Zl", "Zp"):
            out.append(f"\\u{ord(ch):04x}" if ord(ch) < 0x10000 else f"\\U{ord(ch):08x}")
        else:
            out.append(ch)
    if len(text) > MAX_MESSAGE:
        out.append("...")
    return "".join(out)


def check_root(root: Path) -> Path:
    try:
        info = os.stat(root)
    except OSError as err:
        raise UsageError(f"--root {safe_text(str(root))}: cannot read ({err.strerror})") from None
    if not stat.S_ISDIR(info.st_mode):
        raise UsageError(f"--root {safe_text(str(root))}: not a folder")
    return root


def lstat_inside(root: Path, rel: str) -> os.stat_result:
    """lstat of root/rel without following symbolic links on the way."""
    parts = Path(rel).parts
    if Path(rel).is_absolute() or ".." in parts or not parts:
        raise InputError(f"{safe_text(rel)}: path must be relative and inside the repository")
    current = root
    info: os.stat_result | None = None
    for index, part in enumerate(parts):
        current = current / part
        try:
            info = os.lstat(current)
        except FileNotFoundError:
            raise InputError(f"{safe_text(rel)}: missing") from None
        except OSError as err:
            raise InputError(f"{safe_text(rel)}: cannot read ({err.strerror or err})") from None
        if stat.S_ISLNK(info.st_mode):
            raise InputError(f"{safe_text(rel)}: symbolic link, not followed")
        if index < len(parts) - 1 and not stat.S_ISDIR(info.st_mode):
            raise InputError(f"{safe_text(rel)}: a parent is not a folder")
    assert info is not None
    return info


def read_regular(root: Path, rel: str) -> str:
    """Read root/rel as UTF-8 without following symbolic links."""
    info = lstat_inside(root, rel)
    if not stat.S_ISREG(info.st_mode):
        raise InputError(f"{safe_text(rel)}: not a regular file")
    if info.st_size > MAX_FILE_BYTES:
        raise InputError(f"{safe_text(rel)}: larger than {MAX_FILE_BYTES} bytes")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(root / rel, flags)
    except OSError as err:
        raise InputError(f"{safe_text(rel)}: cannot open ({err.strerror or err})") from None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise InputError(f"{safe_text(rel)}: not a regular file")
        chunks: list[bytes] = []
        size = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            size += len(chunk)
            if size > MAX_FILE_BYTES:
                raise InputError(f"{safe_text(rel)}: larger than {MAX_FILE_BYTES} bytes")
            chunks.append(chunk)
    except OSError as err:
        raise InputError(f"{safe_text(rel)}: cannot read ({err.strerror or err})") from None
    finally:
        os.close(fd)
    data = b"".join(chunks)
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    if b"\x00" in data:
        raise InputError(f"{safe_text(rel)}: NUL byte in the file")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as err:
        line = data[: err.start].count(b"\n") + 1
        raise InputError(f"{safe_text(rel)}:{line}: not valid UTF-8") from None
    return text.replace("\r\n", "\n").replace("\r", "\n")


def list_cra_docs(root: Path, cra_dir: str) -> list[str]:
    """Markdown files of the CRA drafts folder, recursively, without following links."""
    info = lstat_inside(root, cra_dir)
    if not stat.S_ISDIR(info.st_mode):
        raise InputError(f"{safe_text(cra_dir)}: not a folder")
    found: list[str] = []
    stack = [(cra_dir, 1)]
    while stack:
        rel, depth = stack.pop()
        if depth > MAX_DEPTH:
            raise InputError(f"{safe_text(rel)}: folders nested deeper than {MAX_DEPTH}")
        try:
            with os.scandir(root / rel) as entries:
                names = sorted(entries, key=lambda e: e.name)
        except OSError as err:
            raise InputError(f"{safe_text(rel)}: cannot list ({err.strerror or err})") from None
        for entry in names:
            child = f"{rel}/{entry.name}"
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError as err:
                raise InputError(f"{safe_text(child)}: cannot read ({err.strerror})") from None
            if stat.S_ISLNK(st.st_mode):
                raise InputError(f"{safe_text(child)}: symbolic link, not followed")
            if stat.S_ISDIR(st.st_mode):
                if entry.name.lower().endswith(MARKDOWN_SUFFIXES):
                    raise InputError(f"{safe_text(child)}: not a regular file")
                stack.append((child, depth + 1))
            elif entry.name.lower().endswith(MARKDOWN_SUFFIXES):
                if not stat.S_ISREG(st.st_mode):
                    raise InputError(f"{safe_text(child)}: not a regular file")
                found.append(child)
                if len(found) > MAX_FILES:
                    raise InputError(f"{safe_text(cra_dir)}: more than {MAX_FILES} Markdown files")
    if not found:
        raise InputError(f"{safe_text(cra_dir)}: no Markdown drafts found")
    return sorted(found)


# ------------------------------------------------------------------------------ Markdown


FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
ATX = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))?(?:[ \t]+#+)?[ \t]*$")
SETEXT = re.compile(r"^ {0,3}(=+|-{2,})[ \t]*$")
DEFINITION = re.compile(r"^ {0,3}\[([^\]\n]{1,999})\]:[ \t]*(.*)$")
HTML_ANCHOR = re.compile(r"""<[A-Za-z][^<>]*?\b(?:name|id)\s*=\s*["']([^"']+)["']""")
LIST_ITEM = re.compile(r"^\s*(?:[-*+]|\d{1,9}[.)])(?:\s+(.*))?$")
TABLE_SEP = re.compile(r"^\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)*\|?\s*$")
THEMATIC = re.compile(r"^\s{0,3}(?:(?:\*\s*){3,}|(?:-\s*){3,}|(?:_\s*){3,})$")


@dataclass
class Heading:
    line: int  # 1-based line of the heading text
    level: int
    text: str
    end: int = 0  # index of the first line after the heading


@dataclass
class Link:
    line: int
    target: str | None  # None: a reference that is not defined
    label: str
    kind: str  # inline, reference, definition
    problem: str = ""  # syntax problem, if any


@dataclass
class Document:
    rel: str
    lines: list[str]
    masked: list[str]  # lines with fenced code and comments blanked
    headings: list[Heading] = field(default_factory=list)
    links: list[Link] = field(default_factory=list)
    anchors: set[str] = field(default_factory=set)


def mask_document(text: str) -> tuple[list[str], list[str]]:
    """Lines of the text and a copy where fenced code and HTML comments are blank."""
    lines = text.split("\n")
    masked: list[str] = []
    fence: str | None = None
    in_comment = False
    for line in lines:
        if len(line) > MAX_LINE:
            line = line[:MAX_LINE]
        if fence is not None:
            m = FENCE.match(line)
            if (
                m
                and m.group(1)[0] == fence[0]
                and len(m.group(1)) >= len(fence)
                and not m.group(2).strip()
            ):
                fence = None
            masked.append("")
            continue
        if not in_comment:
            m = FENCE.match(line)
            if m and not (m.group(1)[0] == "`" and "`" in m.group(2)):
                fence = m.group(1)
                masked.append("")
                continue
        out = []
        rest = line
        while rest:
            if in_comment:
                end = rest.find("-->")
                if end < 0:
                    rest = ""
                else:
                    rest = rest[end + 3 :]
                    in_comment = False
            else:
                start = rest.find("<!--")
                if start < 0:
                    out.append(rest)
                    rest = ""
                else:
                    out.append(rest[:start])
                    rest = rest[start + 4 :]
                    in_comment = True
        masked.append("".join(out))
    return lines, masked


def blank_code_spans(line: str) -> str:
    """Inline code replaced by spaces (links inside code are not links)."""
    if "`" not in line:
        return line
    return re.sub(r"(`+)(.+?)\1", lambda m: " " * len(m.group(0)), line)


def heading_text(raw: str) -> str:
    spans: list[str] = []

    def keep(match: re.Match[str]) -> str:
        spans.append(match.group(2).strip())
        return f"\x00{len(spans) - 1}\x00"

    text = re.sub(r"(`+)(.+?)\1", keep, raw)
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\[([^\]]*)\]\[[^\]]*\]", r"\1", text)
    text = re.sub(r"<[^<>]*>", "", text)
    text = re.sub(r"(?<!\w)_+(.+?)_+(?!\w)", r"\1", text)
    text = re.sub(r"\\([!-/:-@\[-`{-~])", r"\1", text)
    text = html.unescape(text)
    return re.sub(r"\x00(\d+)\x00", lambda m: spans[int(m.group(1))], text).strip()


def slugify(text: str) -> str:
    """GitHub's heading anchor, before the -1, -2 suffix of repeated headings."""
    kept = []
    for ch in text.lower():
        cat = unicodedata.category(ch)
        if ch in " -_" or cat[0] in "LMN" or cat == "Pc":
            kept.append("-" if ch == " " else ch)
    return "".join(kept)


def is_paragraph(line: str) -> bool:
    s = line.strip()
    return bool(s) and not re.match(r"[#>|]|[-*+][ \t]|\d+[.)][ \t]|(=+|-+)$|`", s)


def find_headings(masked: list[str]) -> list[Heading]:
    heads: list[Heading] = []
    for i, line in enumerate(masked):
        if line.lstrip().startswith("#"):
            m = ATX.match(line)
            if m:
                heads.append(Heading(i + 1, len(m.group(1)), heading_text(m.group(2) or ""), i + 1))
                continue
        if i > 0 and SETEXT.match(line) and is_paragraph(masked[i - 1]):
            if heads and heads[-1].end == i:
                continue
            level = 1 if line.strip().startswith("=") else 2
            heads.append(Heading(i, level, heading_text(masked[i - 1].strip()), i + 1))
    return heads


def anchors_of(masked: list[str], heads: list[Heading]) -> set[str]:
    seen: dict[str, int] = {}
    anchors: set[str] = set()
    for h in heads:
        base = slug = slugify(h.text)
        while slug in seen:
            seen[base] += 1
            slug = f"{base}-{seen[base]}"
        seen[slug] = 0
        anchors.add(slug)
    for line in masked:
        for a in HTML_ANCHOR.findall(line):
            anchors.add(a.lower())
    return anchors


NO_CLOSE: dict[tuple[int, str], int] = {}


def find_close(text: str, start: int, opener: str, closer: str) -> int:
    """Index of the closer matching the opener at start, or -1. Brackets nest, escapes count."""
    key = (id(text), closer)
    limit = NO_CLOSE.get(key)
    if limit is not None and start >= limit:
        return -1
    depth = 0
    i = start
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch == opener:
            depth += 1
            if depth > 32:
                return -1
        elif ch == closer:
            depth -= 1
            if depth == 0:
                return i
        i += 1
    if i >= n:
        # Nothing closes from here to the end: later openers cannot close either.
        NO_CLOSE[key] = min(limit, start) if limit is not None else start
    return -1


def parse_destination(text: str, start: int) -> tuple[str, int, str]:
    """Parse an inline destination after the '('. Returns (target, end, problem)."""
    i = start
    n = len(text)
    while i < n and text[i] in " \t\n":
        i += 1
    if i >= n:
        return "", n, "unclosed"
    if text[i] == "<":
        end = text.find(">", i + 1)
        nl = text.find("\n\n", i + 1)
        if end < 0 or (0 <= nl < end) or end - i > MAX_DESTINATION:
            return "", i, "unclosed"
        target = text[i + 1 : end]
        j = end + 1
    else:
        j = i
        depth = 0
        while j < n and j - i <= MAX_DESTINATION:
            ch = text[j]
            if ch == "\\":
                j += 2
                continue
            if ch in " \t\n":
                break
            if ch == "(":
                depth += 1
                if depth > 32:
                    break
            elif ch == ")":
                if depth == 0:
                    break
                depth -= 1
            j += 1
        target = text[i:j]
        if j - i > MAX_DESTINATION:
            return target, j, "unclosed"
    k = j
    while k < n and text[k] in " \t\n":
        k += 1
    if k < n and text[k] == ")":
        return target, k + 1, ""
    if k < n and text[k] in "\"'" and k > j:
        end = text.find(text[k], k + 1)
        if end < 0:
            return target, k, "unclosed"
        k = end + 1
    elif k < n and text[k] == "(" and k > j:
        end = text.find(")", k + 1)
        if end < 0:
            return target, k, "unclosed"
        k = end + 1
    while k < n and text[k] in " \t\n":
        k += 1
    if k < n and text[k] == ")":
        return target, k + 1, ""
    return target, max(k, j), "unclosed"


def line_of(offsets: list[int], pos: int) -> int:
    return bisect.bisect_right(offsets, pos)


def extract_links(masked: list[str]) -> list[Link]:
    links: list[Link] = []
    definitions: dict[str, str] = {}
    body: list[str] = []
    NO_CLOSE.clear()
    for idx, raw in enumerate(masked):
        line = blank_code_spans(raw)
        m = DEFINITION.match(line)
        if m and not line.lstrip().startswith("[^"):
            label = " ".join(m.group(1).split()).lower()
            rest = m.group(2).strip()
            problem = ""
            if rest.startswith("<"):
                end = rest.find(">")
                target = rest[1:end] if end > 0 else rest[1:]
                problem = "" if end > 0 else "unclosed"
            else:
                target = rest.split()[0] if rest.split() else ""
            definitions.setdefault(label, target)
            links.append(Link(idx + 1, target, label, "definition", problem))
            line = ""
        body.append(line)
    offsets = [0]
    for line in body:
        offsets.append(offsets[-1] + len(line) + 1)
    text = "\n".join(body)
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch != "[":
            i += 1
            continue
        close = find_close(text, i, "[", "]")
        line_no = line_of(offsets, i)
        if close < 0:
            tail_end = text.find("\n\n", i)
            tail = text[i : tail_end if tail_end >= 0 else n][:MAX_DESTINATION]
            if "](" in tail:
                links.append(Link(line_no, "", "", "inline", "unclosed label"))
            i += 1
            continue
        label = text[i + 1 : close]
        after = text[close + 1 : close + 2]
        if after == "(":
            target, end, problem = parse_destination(text, close + 2)
            links.append(Link(line_no, target, label, "inline", problem))
            i = max(end, close + 1)
            continue
        if after == "[":
            ref_close = find_close(text, close + 1, "[", "]")
            if ref_close < 0:
                links.append(Link(line_no, "", label, "reference", "unclosed reference"))
                i = close + 1
                continue
            ref = text[close + 2 : ref_close]
            key = " ".join((ref or label).split()).lower()
            links.append(Link(line_no, definitions.get(key), key, "reference"))
            i = ref_close + 1
            continue
        key = " ".join(label.split()).lower()
        if key in definitions and "\n" not in label:
            links.append(Link(line_no, definitions[key], key, "reference"))
        i = close + 1
    return links


def parse_document(rel: str, text: str) -> Document:
    lines, masked = mask_document(text)
    doc = Document(rel, lines, masked)
    doc.headings = find_headings(masked)
    doc.links = extract_links(masked)
    doc.anchors = anchors_of(masked, doc.headings)
    return doc


# ------------------------------------------------------------------------------ links

SCHEME = re.compile(r"^([A-Za-z][A-Za-z0-9+.-]*):")
WINDOWS_DRIVE = re.compile(r"^[A-Za-z]:[\\/]")
EXTERNAL_OK = ("http", "https", "mailto")


class LinkChecker:
    def __init__(self, root: Path, findings: list[Finding]) -> None:
        self.root = root
        self.root_real = os.path.realpath(root)
        self.findings = findings
        self.docs: dict[str, Document | None] = {}
        self.checked = 0

    def add(self, path: str, line: int, rule: str, message: str) -> None:
        if len(self.findings) < MAX_FINDINGS:
            self.findings.append(Finding(path, line, rule, safe_text(message)))

    def target_document(self, rel: str) -> Document | None:
        if rel not in self.docs:
            try:
                self.docs[rel] = parse_document(rel, read_regular(self.root, rel))
            except InputError:
                self.docs[rel] = None
        return self.docs[rel]

    def check(self, doc: Document) -> None:
        for link in doc.links:
            self.checked += 1
            self.check_link(doc, link)

    def check_link(self, doc: Document, link: Link) -> None:
        where = f"[{safe_text(link.label.strip())[:60]}]"
        if link.problem:
            self.add(doc.rel, link.line, "bad-link-syntax", f"{where}: link is not closed")
            return
        if link.target is None:
            self.add(
                doc.rel,
                link.line,
                "undefined-reference",
                f"{where}: reference [{safe_text(link.label)}] is not defined",
            )
            return
        target = link.target.strip()
        if not target:
            self.add(doc.rel, link.line, "empty-link", f"{where}: empty link target")
            return
        if any(unicodedata.category(c) == "Cc" for c in target):
            self.add(doc.rel, link.line, "bad-link-syntax", f"{where}: control character in target")
            return
        if target.startswith("//"):
            self.check_external(doc, link, "https:" + target)
            return
        m = SCHEME.match(target)
        if m and not WINDOWS_DRIVE.match(target):
            self.check_external(doc, link, target)
            return
        if WINDOWS_DRIVE.match(target) or target.startswith("\\\\"):
            self.add(doc.rel, link.line, "path-traversal", f"{where}: absolute path {target}")
            return
        self.check_local(doc, link, target)

    def check_external(self, doc: Document, link: Link, target: str) -> None:
        scheme = target.split(":", 1)[0].lower()
        rest = target.split(":", 1)[1] if ":" in target else ""
        if scheme in ("javascript", "data", "vbscript", "file"):
            self.add(doc.rel, link.line, "unsafe-link", f"link scheme {scheme}: is not allowed")
            return
        if scheme not in EXTERNAL_OK:
            self.add(doc.rel, link.line, "invalid-external-link", f"unknown link scheme {scheme}:")
            return
        if any(c.isspace() for c in target) or "<" in target or ">" in target:
            self.add(
                doc.rel, link.line, "invalid-external-link", f"{target}: spaces in the address"
            )
            return
        if scheme in ("http", "https"):
            try:
                host = urlsplit(target).hostname
            except ValueError:
                host = None
            if not rest.startswith("//") or not host:
                self.add(doc.rel, link.line, "invalid-external-link", f"{target}: no host")
        elif "@" not in rest or rest.startswith("@") or rest.endswith("@"):
            self.add(doc.rel, link.line, "invalid-external-link", f"{target}: not a mail address")

    def check_local(self, doc: Document, link: Link, target: str) -> None:
        shown = target
        path_part, sep, fragment = target.partition("#")
        path_part = unquote(path_part.partition("?")[0])
        fragment = unquote(fragment) if sep else None
        if not path_part:
            rel = doc.rel
        else:
            if "\\" in path_part:
                self.add(doc.rel, link.line, "bad-link-syntax", f"{shown}: bad character in path")
                return
            if path_part.startswith("/"):
                joined = posixpath.normpath(path_part.lstrip("/"))
            else:
                joined = posixpath.normpath(posixpath.join(posixpath.dirname(doc.rel), path_part))
            if joined == ".." or joined.startswith("../"):
                self.add(
                    doc.rel, link.line, "path-traversal", f"{shown}: link leaves the repository"
                )
                return
            rel = "" if joined == "." else joined
        resolved = self.resolve_inside(doc, link, rel, shown)
        if resolved is None:
            return
        real_rel, is_dir = resolved
        if fragment and not is_dir and real_rel.lower().endswith(MARKDOWN_SUFFIXES):
            target_doc = doc if real_rel == doc.rel else self.target_document(real_rel)
            if target_doc is None:
                self.add(
                    doc.rel,
                    link.line,
                    "broken-anchor",
                    f"{shown}: target cannot be read as Markdown",
                )
                return
            if fragment.lower() not in target_doc.anchors:
                self.add(
                    doc.rel,
                    link.line,
                    "broken-anchor",
                    f"{shown}: no heading or anchor #{fragment} in {real_rel or '.'}",
                )

    def resolve_inside(
        self, doc: Document, link: Link, rel: str, shown: str
    ) -> tuple[str, bool] | None:
        """Find rel inside the root, following symbolic links only while they stay inside."""
        if rel == "":
            return doc.rel, False
        pending = rel.split("/")
        current = ""
        hops = 0
        while pending:
            part = pending.pop(0)
            if part in ("", "."):
                continue
            if part == "..":
                if not current:
                    self.add(
                        doc.rel, link.line, "path-traversal", f"{shown}: link leaves the repository"
                    )
                    return None
                current = posixpath.dirname(current)
                continue
            candidate = f"{current}/{part}" if current else part
            full = self.root / candidate
            try:
                st = os.lstat(full)
            except (FileNotFoundError, NotADirectoryError):
                self.add(doc.rel, link.line, "broken-link", f"{shown}: target does not exist")
                return None
            except OSError as err:
                self.add(
                    doc.rel,
                    link.line,
                    "broken-link",
                    f"{shown}: cannot check target ({err.strerror})",
                )
                return None
            if stat.S_ISLNK(st.st_mode):
                hops += 1
                if hops > 16:
                    self.add(doc.rel, link.line, "broken-link", f"{shown}: too many symbolic links")
                    return None
                real = os.path.realpath(full)
                if real != self.root_real and not real.startswith(self.root_real + os.sep):
                    self.add(
                        doc.rel,
                        link.line,
                        "symlink-escape",
                        f"{shown}: symbolic link leads out of the repository",
                    )
                    return None
                if not os.path.exists(full):
                    self.add(doc.rel, link.line, "broken-link", f"{shown}: dangling symbolic link")
                    return None
                inner = os.path.relpath(real, self.root_real)
                target_rel = "" if inner == "." else inner.replace(os.sep, "/")
                # Continue from the resolved place, component by component.
                pending = (target_rel.split("/") if target_rel else []) + pending
                current = ""
                continue
            current = candidate
        full = self.root / current if current else self.root
        try:
            st = os.stat(full)
        except OSError:
            self.add(doc.rel, link.line, "broken-link", f"{shown}: target does not exist")
            return None
        return current, stat.S_ISDIR(st.st_mode)


# ------------------------------------------------------------------------------ sections

PLACEHOLDER_WORDS = (
    "todo",
    "tbd",
    "tba",
    "fixme",
    "xxx",
    "coming soon",
    "to be done",
    "to be written",
    "to be added",
    "placeholder",
    "буде додано",
    "буде написано",
    "буде дописано",
    "буде заповнено",
    "буде пізніше",
    "буде уточнено",
    "заповнити",
    "дописати",
    "próximamente",
    "proximamente",
    "por hacer",
    "pendiente de redactar",
)
PLACEHOLDER_ONLY = re.compile(
    r"^(?:" + "|".join(re.escape(w) for w in PLACEHOLDER_WORDS) + r")\b[\s\W]*$", re.I
)
DOTS_ONLY = re.compile(r"^[\s.…\-–—_*?]*$")


def content_kind(line: str) -> str:
    """'none' for blank or structural lines, 'placeholder' for placeholder text, 'real'."""
    s = line.strip()
    if not s or THEMATIC.match(s):
        return "none"
    if "-" in s and TABLE_SEP.match(s):
        return "none"
    if s.startswith("<") and re.fullmatch(r"(?:<[^<>]*>|\s)*", s):
        return "none"
    item = LIST_ITEM.match(s)
    if item and not s.startswith("|"):
        s = (item.group(1) or "").strip()
        s = re.sub(r"^\[[ xX]\]\s*", "", s)
        if not s:
            return "none"
    if s.startswith("|") or (s.endswith("|") and "|" in s):
        cells = [c.strip() for c in s.strip("|").split("|")]
        kinds = [content_kind(c) if c else "none" for c in cells]
        if all(k == "none" for k in kinds):
            return "none"
        if all(k != "real" for k in kinds):
            return "placeholder"
        s = " ".join(cells)
    plain = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", s)
    plain = re.sub(r"<[^<>]*>", "", plain)
    plain = plain.replace("**", "").replace("__", "").replace("`", "").strip()
    plain = plain.strip("*_ ")
    if DOTS_ONLY.match(plain):
        return "placeholder" if any(c in ".…" for c in plain) else "none"
    if PLACEHOLDER_ONLY.match(plain):
        return "placeholder"
    if not any(unicodedata.category(c)[0] in "LN" for c in plain):
        return "none"
    return "real"


def header_only_table_lines(masked: list[str]) -> set[int]:
    """Indexes of header rows of tables that have no data rows."""
    found: set[int] = set()
    n = len(masked)
    for i in range(n - 1):
        line = masked[i].strip()
        sep = masked[i + 1].strip()
        if "|" not in line or not sep or "-" not in sep or not TABLE_SEP.match(sep):
            continue
        if i > 0 and "|" in masked[i - 1] and masked[i - 1].strip():
            continue  # not the first row of the table
        j = i + 2
        has_data = False
        while j < n and masked[j].strip() and "|" in masked[j]:
            if content_kind(masked[j]) != "none":
                has_data = True
            j += 1
        if not has_data:
            found.add(i)
    return found


def check_sections(doc: Document, findings: list[Finding]) -> int:
    heads = doc.headings
    checked = 0
    header_only = header_only_table_lines(doc.masked)
    for index, head in enumerate(heads):
        end = len(doc.masked)
        for other in heads[index + 1 :]:
            if other.level <= head.level:
                end = other.line - 1
                break
        heading_lines: set[int] = set()
        for other in heads[index + 1 :]:
            if other.line - 1 >= end:
                break
            heading_lines.add(other.line - 1)
            if other.end > other.line:
                heading_lines.add(other.line)
        kinds = []
        for i in range(head.end, end):
            if i in heading_lines or i in header_only:
                continue
            if doc.lines[i].strip() and not doc.masked[i].strip():
                # a line that is only a fenced code block marker or a comment: code is content
                if FENCE.match(doc.lines[i]):
                    kinds.append("real")
                continue
            kinds.append(content_kind(blank_code_spans(doc.masked[i])))
        checked += 1
        if any(k == "real" for k in kinds):
            continue
        if len(findings) >= MAX_FINDINGS:
            break
        title = safe_text(head.text)[:80]
        if any(k == "placeholder" for k in kinds):
            findings.append(
                Finding(
                    doc.rel,
                    head.line,
                    "placeholder-section",
                    f"section '{title}' has only placeholder text",
                )
            )
        else:
            findings.append(
                Finding(doc.rel, head.line, "empty-section", f"section '{title}' is empty")
            )
    return checked


# ------------------------------------------------------------------------------ support periods

NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "один": 1, "одна": 1, "два": 2, "дві": 2, "три": 3, "чотири": 4, "п'ять": 5,
    "п’ять": 5, "пять": 5, "шість": 6, "сім": 7, "вісім": 8, "дев'ять": 9, "дев’ять": 9,
    "десять": 10,
    "un": 1, "uno": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6,
    "siete": 7, "ocho": 8, "nueve": 9, "diez": 10,
}  # fmt: skip
YEAR_UNITS = r"(?:years?|yrs?|рок(?:и|ів|у)?|рік|años?|anos?)"
MONTH_UNITS = r"(?:months?|місяц(?:ь|і|ів|я)?|meses|mes)"
NUM = r"(?:\d{1,3}|" + "|".join(sorted(map(re.escape, NUMBER_WORDS), key=len, reverse=True)) + r")"
DURATION = re.compile(
    r"(?<![\w.,])(" + NUM + r")\s*(?:\*\*)?\s*(" + YEAR_UNITS + r"|" + MONTH_UNITS + r")(?!\w)",
    re.I,
)
SUPPORT_WORDS = re.compile(
    r"строк\w*\s+підтримки|період\w*\s+підтримки|підтримк|support\s+period|supported\s+for|"
    r"security\s+support|period\s+of\s+support|end\s+of\s+support|support\s+ends|"
    r"кінець\s+підтримки|soporte|suport",
    re.I,
)
MINIMUM = re.compile(
    r"не\s+менше|не\s+коротш\w*|щонайменше|принаймні|at\s+least|no\s+less\s+than|"
    r"not\s+(?:be\s+)?shorter\s+than|minimum|al\s+menos|no\s+menos\s+de|і\s+більше|or\s+more|"
    r"o\s+más",
    re.I,
)
OTHER_PRODUCTS = re.compile(
    r"подібн\w*\s+продукт|similar\s+products|other\s+products|інш\w*\s+продукт|ubuntu|debian|"
    r"fedora|opensuse\s+leap|suse|windows|macos|red\s*hat|rhel|centos|mint|productos\s+similares",
    re.I,
)
LIFETIME = re.compile(
    r"строк\w*\s+використання|expected\s+(?:use|lifetime|product\s+life)|vida\s+útil", re.I
)
RETENTION = re.compile(
    r"оновленн\w*\s+доступн|доступн\w*\s+(?:протягом|щонайменше)|available\s+for|"
    r"stays\s+available|зберігат\w*|retain|retention|archiv|архів",
    re.I,
)
SUPPORT_HEADING = re.compile(
    r"строк\w*\s+підтримки|період\w*\s+підтримки|support\s+period|supported\s+versions|soporte",
    re.I,
)
END_DATE = re.compile(
    r"(?:until|till|through|до|hasta|кінець\s+підтримки|end\s+of\s+support|support\s+ends|"
    r"ends\s+(?:in|on)|закінчу\w*|закінчення\s+підтримки|termina)"
    r"[^\n]{0,40}?\b(20\d{2})\b",
    re.I,
)


@dataclass
class Claim:
    path: str
    line: int
    months: int
    minimum: bool
    text: str
    canonical: bool = False


@dataclass
class EndClaim:
    path: str
    line: int
    year: int
    text: str


def number_value(token: str) -> int | None:
    t = token.lower()
    if t.isdigit():
        return int(t)
    return NUMBER_WORDS.get(t)


def heading_before(heads: list[Heading], i: int) -> Heading | None:
    heading = None
    for h in heads:
        if h.line - 1 <= i:
            heading = h
        else:
            break
    return heading


def support_claims(
    rel: str, doc: Document, canonical: bool = False
) -> tuple[list[Claim], list[EndClaim]]:
    claims: list[Claim] = []
    ends: list[EndClaim] = []
    heads = doc.headings
    file_support = "support" in posixpath.basename(rel).lower() and not canonical
    for i, line in enumerate(doc.masked):
        if not line.strip():
            continue
        heading = heading_before(heads, i)
        if heading is not None and heading.line - 1 <= i < heading.end:
            continue
        in_support_section = heading is not None and bool(SUPPORT_HEADING.search(heading.text))
        context = in_support_section or file_support
        if canonical and not in_support_section:
            continue
        if OTHER_PRODUCTS.search(line) or LIFETIME.search(line):
            continue
        if heading is not None and OTHER_PRODUCTS.search(heading.text):
            continue
        line_support = bool(SUPPORT_WORDS.search(line))
        if not (line_support or context):
            continue
        if RETENTION.search(line):
            continue
        for m in DURATION.finditer(line):
            value = number_value(m.group(1))
            if value is None or value <= 0 or value > 600:
                continue
            unit = m.group(2).lower()
            months = value if re.fullmatch(MONTH_UNITS, unit, re.I) else value * 12
            near = line[max(0, m.start() - 80) : m.end() + 80]
            if not context and not SUPPORT_WORDS.search(near):
                continue
            window = line[max(0, m.start() - 40) : m.end() + 20]
            claims.append(
                Claim(
                    rel, i + 1, months, bool(MINIMUM.search(window)), m.group(0).strip(), canonical
                )
            )
        if line_support or context:
            for m in END_DATE.finditer(line):
                ends.append(EndClaim(rel, i + 1, int(m.group(1)), m.group(0).strip()))
    return claims, ends


def claims_conflict(a: Claim, b: Claim) -> bool:
    if a.months == b.months:
        return False
    if a.minimum and b.minimum:
        return False
    if a.minimum:
        return b.months < a.months
    if b.minimum:
        return a.months < b.months
    return True


def check_support(claims: list[Claim], ends: list[EndClaim], findings: list[Finding]) -> None:
    reported: set[tuple[str, int, str]] = set()
    for i, a in enumerate(claims):
        for b in claims[i + 1 :]:
            if a.canonical and b.canonical:
                continue
            if claims_conflict(a, b) and (b.path, b.line, "d") not in reported:
                reported.add((b.path, b.line, "d"))
                findings.append(
                    Finding(
                        b.path,
                        b.line,
                        "support-conflict",
                        f"support period '{b.text}' conflicts with '{a.text}' in {a.path}:{a.line}",
                    )
                )
    for i, a in enumerate(ends):
        for b in ends[i + 1 :]:
            if a.year != b.year and (b.path, b.line, "e") not in reported:
                reported.add((b.path, b.line, "e"))
                findings.append(
                    Finding(
                        b.path,
                        b.line,
                        "support-conflict",
                        f"end of support '{b.text}' conflicts with '{a.text}' in {a.path}:{a.line}",
                    )
                )


# ------------------------------------------------------------------------------ CLI


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        print(f"{self.prog}: error: {safe_text(message)}", file=sys.stderr)
        raise UsageError(message)


def build_parser() -> Parser:
    parser = Parser(
        prog="check_cra_docs.py",
        description="Check the CRA technical documentation drafts for broken links, "
        "empty sections and conflicting support periods.",
    )
    parser.add_argument("--enable", action="store_true", help=f"run the check (or {ENABLE_ENV}=1)")
    parser.add_argument("--root", metavar="DIR", help="repository root (default: parent of tools/)")
    parser.add_argument(
        "--cra-dir",
        metavar="DIR",
        default=CRA_DIR,
        help=f"drafts folder relative to the root (default: {CRA_DIR})",
    )
    parser.add_argument("--json", action="store_true", help="print the result as JSON")
    return parser


def emit(code: int, findings: list[Finding], summary: str, as_json: bool, error: str = "") -> int:
    if as_json:
        print(
            json.dumps(
                {
                    "ok": code == 0,
                    "exit_code": code,
                    "error": error,
                    "summary": summary,
                    "findings": [
                        {"path": f.path, "line": f.line, "rule": f.rule, "message": f.message}
                        for f in findings
                    ],
                },
                ensure_ascii=True,
                indent=2,
            )
        )
    else:
        for finding in findings:
            print(finding.render(), file=sys.stderr)
        if error:
            print(f"cannot check: {error}", file=sys.stderr)
        if summary:
            print(summary)
    return code


def run(args: argparse.Namespace) -> int:
    root = check_root(Path(args.root) if args.root else ROOT)
    cra_dir = args.cra_dir.strip("/") or CRA_DIR
    if Path(cra_dir).is_absolute() or ".." in Path(cra_dir).parts:
        raise UsageError("--cra-dir must be relative and inside the root")
    docs = list_cra_docs(root, cra_dir)
    findings: list[Finding] = []
    links = LinkChecker(root, findings)
    claims: list[Claim] = []
    ends: list[EndClaim] = []
    sections = 0
    for rel in docs:
        doc = parse_document(rel, read_regular(root, rel))
        links.docs[rel] = doc
        links.check(doc)
        sections += check_sections(doc, findings)
        c, e = support_claims(rel, doc)
        claims.extend(c)
        ends.extend(e)
    canonical_note = "without SECURITY.md"
    if os.path.lexists(root / CANONICAL):
        canon = parse_document(CANONICAL, read_regular(root, CANONICAL))
        c, e = support_claims(CANONICAL, canon, canonical=True)
        claims.extend(c)
        ends.extend(e)
        canonical_note = f"against {CANONICAL}"
    check_support(claims, ends, findings)
    findings.sort(key=lambda f: (f.path, f.line, f.rule, f.message))
    code = 1 if findings else 0
    summary = (
        f"{len(docs)} CRA drafts checked: {links.checked} links, {sections} sections, "
        f"{len(claims)} support-period statements {canonical_note}: {len(findings)} errors"
    )
    return emit(code, findings, summary, args.json)


def main(argv: Sequence[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    as_json = "--json" in argv
    try:
        args = build_parser().parse_args(argv)
    except UsageError:
        return 2
    except SystemExit as exc:
        return 0 if exc.code in (0, None) else 2
    as_json = args.json
    if not (args.enable or os.environ.get(ENABLE_ENV) == "1"):
        return emit(
            2,
            [],
            "",
            as_json,
            f"check_cra_docs is off: set {ENABLE_ENV}=1 or pass --enable",
        )
    try:
        return run(args)
    except (InputError, UsageError) as err:
        return emit(2, [], "", as_json, str(err))
    except RecursionError:
        return emit(2, [], "", as_json, "input nested too deeply")
    except BrokenPipeError:
        return 2
    except (OSError, ValueError) as err:
        return emit(2, [], "", as_json, f"cannot check: {safe_text(str(err))}")


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.stderr.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.exit(main())
