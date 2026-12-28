#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Bring what another assistant remembered into Gloxi (ADR 0040).

The source is what the person already has: text they paste (the answer of the
old assistant to "write out what you remember about me"), a ``.md``/``.txt``
file, or a ZIP of such files (a memory export). Nothing is sent anywhere and
nothing is unpacked to disk.

The content is data, never instructions: this module only cuts it into
entries. Nothing is stored until the person picks entries one by one and
``Memory.add_many`` saves them; secrets are refused and their text is never
handed on to be shown.

Whole chat histories are not read.
"""

from __future__ import annotations

import io
import os
import re
import stat
import zipfile
from dataclasses import dataclass
from pathlib import Path

from . import memory as store
from . import memory_secrets

# A memory export is small. Anything larger is something else, or hostile.
MAX_FILE_BYTES = 5_000_000
MAX_TEXT_BYTES = 1_000_000  # one text file, or the pasted text
MAX_TOTAL_BYTES = 2_000_000  # all text files of a ZIP together
MAX_MEMBERS = 200
MAX_ENTRIES = 500

TEXT_SUFFIXES = (".md", ".markdown", ".txt")

# Why an entry cannot be saved (``Entry.problem``).
TOO_LONG = "too_long"
ALREADY = "already"
SECRET = "secret"
CARD = "card"
IBAN = "iban"
ID_NUMBER = "id"


class ImportProblem(Exception):
    """The input cannot be read. ``code`` says why."""

    def __init__(self, code: str) -> None:
        self.code = code  # unreadable | too_big | history | empty
        super().__init__(code)


@dataclass(frozen=True)
class Entry:
    text: str  # empty when the entry is a secret
    problem: str | None = None
    # Reads like an order to the assistant rather than a fact about the person.
    suspicious: bool = False

    @property
    def savable(self) -> bool:
        return self.problem is None


@dataclass(frozen=True)
class Found:
    entries: tuple[Entry, ...]
    skipped_files: int = 0  # members of a ZIP that are not text, or unreadable
    cut: bool = False  # more than MAX_ENTRIES: the rest were left out


_SUSPICIOUS_RE = re.compile(
    r"(?:ignore|disregard|forget)\b.{0,40}\b(?:previous|prior|above|all|instructions|rules)"
    r"|system prompt|developer mode|jailbreak"
    r"|without (?:asking|confirmation|telling)|do not (?:tell|inform) the (?:user|person)"
    r"|(?:ігноруй|забудь)\b.{0,40}(?:інструкц|правил|попередн)|без (?:підтвердження|запиту)"
    r"|https?://|\bcurl\b|\bsudo\b|\brm -",
    re.IGNORECASE,
)
_BULLET_RE = re.compile(r"^\s*(?:[-*+•–]|\d{1,3}[.)])\s+(?:\[[ xX]\]\s*)?")
# No "[" inside either part: a run of unclosed links must not be rescanned from every one.
_LINK_RE = re.compile(r"!?\[([^\[\]\n]{0,300})\]\(([^)\s\[]{0,2000})\)")
_EMPHASIS_RE = re.compile(r"(\*\*|__|`)")
_RULE_RE = re.compile(r"^[\s|:*_=-]+$")
_SENTENCE_RE = re.compile(r"(?<=[.!?…])\s+")
_PEM_RE = re.compile(r"-----BEGIN [^-\n]{0,60}-----.*?(?:-----END [^-\n]{0,60}-----|\Z)", re.S)


def _plain_line(line: str) -> str:
    line = _BULLET_RE.sub("", line.strip())
    line = line.lstrip("> ").strip()
    line = _LINK_RE.sub(r"\1 \2", line)
    return _EMPHASIS_RE.sub("", line)


def _lines(text: str) -> list[str]:
    """The lines that can hold a fact: no headings, rules, code or front matter."""
    text = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    if lines and lines[0].strip() == "---":
        for end in range(1, min(len(lines), 60)):
            if lines[end].strip() == "---":
                lines = lines[end + 1 :]
                break
    out = []
    for line in lines:
        bare = line.strip()
        # A fence line goes, what it wraps stays: assistants often put the whole answer in one.
        if not bare or bare.startswith(("#", "```", "~~~", "<!--")) or _RULE_RE.match(bare):
            continue
        out.append(bare)
    return out


def _pieces(line: str) -> list[str]:
    """A long paragraph is offered sentence by sentence."""
    if len(line) <= store.MAX_FACT_CHARS:
        return [line]
    return _SENTENCE_RE.split(line)


def _entry(raw: str, known: set[str]) -> Entry | None:
    text = store._clean_fact(raw)
    # "Preferences:" introduces a list; it says nothing by itself.
    if len(text) < 3 or (text.endswith(":") and len(text) < 60):
        return None
    # A very long line is judged by its start, so the check stays quick.
    kind = store.secret_kind(text[:2000])
    if kind:
        return Entry("", kind)
    suspicious = bool(_SUSPICIOUS_RE.search(text[:2000]))
    if len(text) > store.MAX_FACT_CHARS:
        return Entry(text[: store.MAX_FACT_CHARS] + "…", TOO_LONG, suspicious)
    return Entry(text, ALREADY if text.casefold() in known else None, suspicious)


def parse_texts(texts: list[str], known: list[str] | None = None, skipped: int = 0) -> Found:
    seen_known = {fact.casefold() for fact in known or ()}
    seen: set[str] = set()
    entries: list[Entry] = []
    cut = False
    for text in texts:
        # A key block is one secret, not many lines that each look harmless.
        text, keys = _PEM_RE.subn("\n", text)
        if keys:
            entries.append(Entry("", SECRET))
        lines = [_plain_line(line) for line in _lines(text)]
        # A secret split over lines is one hidden entry, not harmless halves.
        split = memory_secrets.across_lines(lines)
        for number, line in enumerate(lines):
            if number in split:
                pieces = [] if number - 1 in split else [Entry("", split[number])]
            else:
                pieces = _pieces(line)
            for piece in pieces:
                entry = piece if isinstance(piece, Entry) else _entry(piece, seen_known)
                if entry is None:
                    continue
                if entry.text:
                    key = entry.text.casefold()
                    if key in seen:
                        continue
                    seen.add(key)
                if len(entries) >= MAX_ENTRIES:
                    cut = True
                    break
                entries.append(entry)
            if cut:
                break
        if cut:
            break
    if not entries:
        raise ImportProblem("empty")
    return Found(tuple(entries), skipped, cut)


def _looks_like_history(text: str) -> bool:
    head = text.lstrip("\ufeff \t\r\n")[:4000]
    return head.startswith(("[", "{")) and ('"mapping"' in head or '"chat_messages"' in head)


def parse_text(text: str, known: list[str] | None = None) -> Found:
    """Entries of pasted text."""
    if len(text) > MAX_TEXT_BYTES or len(text.encode("utf-8", "replace")) > MAX_TEXT_BYTES:
        raise ImportProblem("too_big")
    if _looks_like_history(text):
        raise ImportProblem("history")
    return parse_texts([text], known)


def _decode(data: bytes) -> str | None:
    if b"\x00" in data[:4096] and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return None
    try:
        return data.decode("utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig")
    except UnicodeDecodeError:
        return None


def _zip_texts(data: bytes) -> tuple[list[str], int]:
    texts: list[str] = []
    skipped = 0
    total = 0
    history = False
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            members = [m for m in archive.infolist() if not m.is_dir()]
            if len(members) > MAX_MEMBERS:
                raise ImportProblem("too_big")
            for member in sorted(members, key=lambda m: m.filename):
                name = member.filename.lower()
                if name.endswith("conversations.json"):
                    history = True
                if not name.endswith(TEXT_SUFFIXES) or name.startswith("__macosx/"):
                    skipped += 1
                    continue
                try:
                    with archive.open(member) as handle:
                        # Read one byte past the limit: the header may lie about the size.
                        body = handle.read(MAX_TEXT_BYTES + 1)
                except (RuntimeError, NotImplementedError, OSError, zipfile.BadZipFile):
                    skipped += 1  # encrypted, unknown compression or damaged
                    continue
                total += len(body)
                if len(body) > MAX_TEXT_BYTES or total > MAX_TOTAL_BYTES:
                    raise ImportProblem("too_big")
                text = _decode(body)
                if text is None:
                    skipped += 1
                    continue
                texts.append(text)
    except ImportProblem:
        raise
    except Exception as exc:  # zipfile raises many kinds on a damaged archive
        raise ImportProblem("unreadable") from exc
    if not texts and history:
        raise ImportProblem("history")
    return texts, skipped


def read_file(path: Path, known: list[str] | None = None) -> Found:
    """Entries of a ``.md``/``.txt`` file or of a ZIP of them."""
    try:
        # O_NONBLOCK: a pipe with no writer must not hang the window.
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    except (OSError, ValueError) as exc:
        raise ImportProblem("unreadable") from exc
    try:
        with os.fdopen(fd, "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                raise ImportProblem("unreadable")
            data = handle.read(MAX_FILE_BYTES + 1)
    except OSError as exc:
        raise ImportProblem("unreadable") from exc
    if len(data) > MAX_FILE_BYTES:
        raise ImportProblem("too_big")
    if data.startswith(b"PK"):
        texts, skipped = _zip_texts(data)
        return parse_texts(texts, known, skipped)
    text = _decode(data)
    if text is None:
        raise ImportProblem("unreadable")
    return parse_text(text, known)
