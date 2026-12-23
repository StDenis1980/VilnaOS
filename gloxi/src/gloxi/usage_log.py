# SPDX-License-Identifier: GPL-3.0-or-later
"""How Gloxi worked, message by message, for analysis of the test builds.

One line per message: when, the version, which way the message went (the model,
a fixed sum, a recipe, ...), the language, the seconds to the first words and to
the end, the functions that ran with how each ended, and the type of the error
if there was one. Never the message, the answer, arguments, results, paths or
error messages. The file stays on this computer: nothing here sends it anywhere.
``gloxi usage`` shows the summary.

On in test builds (every version before 1.0, as in ``tools/release.py``), off
from 1.0. ``[tools] usage_log`` or ``GLOXI_USAGE_LOG`` decides either way.

The seconds include the time the person spent in Sandro's window.
"""

from __future__ import annotations

import json
import os
import re
import stat
import statistics
import time
from collections import Counter
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any

from gloxi import __version__

TEST_BUILD = __version__.startswith("0.")
KEEP = 2000
# Trim when the file is over this: about twice KEEP lines.
MAX_BYTES = 1_000_000
MAX_READ_BYTES = 4 * MAX_BYTES
_NAME = re.compile(r"[^A-Za-z0-9_.-]+")
_SAFE_TOKEN = re.compile(r"^[A-Za-z0-9_.-]{1,60}$")
_SAFE_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,59}$")
_PII_IBAN = re.compile(r"(?i)\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b")
_PII_LONG_DIGITS = re.compile(r"(?:\d[\s.-]*){6,}")


def default_path(env: Mapping[str, str] | None = None) -> Path:
    mapping = os.environ if env is None else env
    raw = mapping.get("GLOXI_STATE_DIRECTORY") or mapping.get("STATE_DIRECTORY")
    if raw:
        return Path(raw) / "usage.jsonl"
    value = mapping.get("XDG_STATE_HOME")
    base = Path(value) if value and os.path.isabs(value) else Path.home() / ".local" / "state"
    return base / "gloxi" / "usage.jsonl"


def _looks_sensitive(raw: str) -> bool:
    """True when a string looks like an email, path, IBAN, phone/digit run, or multiline text."""
    if any(ch in raw for ch in ("@", "/", "\\", "\r", "\n")) or any(ch.isspace() for ch in raw):
        return True
    return bool(_PII_IBAN.search(raw) or _PII_LONG_DIGITS.search(raw))


def _name(value: object) -> str:
    """A function or program name, never free text or sensitive data."""
    raw = str(value)
    if not raw or _looks_sensitive(raw):
        return "redacted"
    cleaned = _NAME.sub("_", raw)[:60]
    return cleaned or "redacted"


def _token(value: object, default: str = "unknown") -> str:
    """A short identifier token (path/target/lang), never PII or multiline text."""
    raw = str(value)
    if not raw or _looks_sensitive(raw) or not _SAFE_TOKEN.match(raw):
        return default
    return raw


def _error_name(value: str | None) -> str | None:
    """An exception class name or 'stopped', never an error message."""
    if value is None:
        return None
    if _looks_sensitive(value) or not _SAFE_IDENT.match(value):
        return "Error"
    return value


def _sanitize_call(call: object) -> str:
    parts = str(call).split()
    if len(parts) == 2:
        left, right = parts
        if not _looks_sensitive(left) and not _looks_sensitive(right):
            return f"{_NAME.sub('_', left)[:60]} {_NAME.sub('_', right)[:60]}"
    return "redacted"


def _read_regular_text(path: Path, max_bytes: int) -> str | None:
    """Read a regular file without following symlinks or blocking on FIFOs."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > max_bytes:
            return None
        with os.fdopen(fd, "rb") as fh:
            fd = -1
            data = fh.read(max_bytes + 1)
        if len(data) > max_bytes:
            return None
        return data.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    finally:
        if fd >= 0:
            os.close(fd)


class Turn:
    """What is known about one message while it is being answered."""

    def __init__(self, monotonic: Callable[[], float]) -> None:
        self._monotonic = monotonic
        self._start = monotonic()
        self.first_s: float | None = None
        self.path = "model"
        self.target = "local"
        self.lang: str | None = None
        self.calls: list[str] = []
        self.chars = 0

    def seconds(self) -> float:
        return round(self._monotonic() - self._start, 2)

    def said(self, piece: str) -> None:
        if piece.strip():
            if self.first_s is None:
                self.first_s = self.seconds()
            self.chars += len(piece)

    def called(self, label: object, operation: object, status: object, code: object) -> None:
        how = "done" if status == "done" else f"{_name(status)}:{_name(code)}"
        self.calls.append(f"{_name(label)}.{_name(operation)} {how[:60]}")


class UsageLog:
    def __init__(
        self,
        path: Path | None = None,
        *,
        clock: Callable[[], float] = time.time,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.path = path or default_path()
        self.clock = clock
        self.monotonic = monotonic

    def turn(self) -> Turn:
        return Turn(self.monotonic)

    def follow(self, turn: Turn, answer: Iterator[str]) -> Iterator[str]:
        """Pass the answer on, then write the line, however the answer ended."""
        error: str | None = None
        try:
            for piece in answer:
                turn.said(piece)
                yield piece
        except (GeneratorExit, KeyboardInterrupt):
            error = "stopped"
            raise
        except Exception as exc:
            error = type(exc).__name__  # the type only: the message may quote the person
            raise
        finally:
            self.write(turn, error)

    def write(self, turn: Turn, error: str | None) -> bool:
        record = {
            "t": round(self.clock()),
            "v": __version__,
            "path": _token(turn.path),
            "target": _token(turn.target),
            "lang": None if turn.lang is None else _token(turn.lang),
            "first_s": turn.first_s,
            "total_s": turn.seconds(),
            "calls": [_sanitize_call(c) for c in turn.calls],
            "empty": turn.chars == 0,
            "error": _error_name(error),
        }
        flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd = os.open(self.path, flags, 0o600)
            try:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    return False
                os.fchmod(fd, 0o600)
                with os.fdopen(fd, "a", encoding="utf-8") as f:
                    fd = -1
                    f.write(json.dumps(record) + "\n")
            finally:
                if fd >= 0:
                    os.close(fd)
            if self.path.stat().st_size > MAX_BYTES:
                self._trim()
        except OSError:
            return False  # the log never gets in the way of an answer
        return True

    def read(self) -> list[dict[str, Any]]:
        raw = _read_regular_text(self.path, MAX_READ_BYTES)
        if raw is None:
            return []
        out = []
        for line in raw.splitlines():
            try:
                record = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if isinstance(record, dict):
                out.append(record)
        return out

    def clear(self) -> None:
        self.path.unlink(missing_ok=True)

    def _trim(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(tmp, flags, 0o600)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise OSError("not a regular file")
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                fd = -1
                f.write("".join(json.dumps(r) + "\n" for r in self.read()[-KEEP:]))
        finally:
            if fd >= 0:
                os.close(fd)
        os.replace(tmp, self.path)


def _median(values: list[Any]) -> str:
    numbers = [v for v in values if isinstance(v, int | float)]
    return f"{statistics.median(numbers):.2f} s" if numbers else "-"


def summary(records: list[dict[str, Any]]) -> str:
    """Counts and medians, as text a tester can read and send if they want to."""
    if not records:
        return "Nothing recorded yet."
    lines = [f"Messages: {len(records)}"]
    paths: dict[str, list[dict[str, Any]]] = {}
    for record in records:
        paths.setdefault(str(record.get("path")), []).append(record)
    lines.append("")
    lines.append("Way            count   first words   whole answer")
    for path, rows in sorted(paths.items(), key=lambda item: -len(item[1])):
        first = _median([r.get("first_s") for r in rows])
        total = _median([r.get("total_s") for r in rows])
        lines.append(f"{path:<14} {len(rows):>5}   {first:>11}   {total:>12}")
    calls: Counter[str] = Counter()
    for record in records:
        listed = record.get("calls")
        if isinstance(listed, list):
            calls.update(str(call) for call in listed)
    errors = Counter(str(r["error"]) for r in records if r.get("error"))
    empty = sum(1 for r in records if r.get("empty"))
    for title, counted in (("Functions", calls), ("Errors", errors)):
        if counted:
            lines.append("")
            lines.append(f"{title}:")
            lines += [f"  {count:>4}  {what}" for what, count in counted.most_common(20)]
    lines.append("")
    lines.append(f"Empty answers: {empty}")
    return "\n".join(lines)
