# SPDX-License-Identifier: GPL-3.0-or-later
"""Mitos-lite: the append-only action journal (permissions.md 7.1).

One JSON object per line. Every record carries the SHA-256 of the previous
record, so changing or deleting a record breaks the chain and ``verify``
finds it. The journal holds descriptions and hashes, never file or message
contents. Undo (7.2) is not part of this module yet.

Record fields: ``seq``, ``time`` (UTC, ISO 8601), ``kind``, ``action_id``,
``data``, ``prev`` (hash of the previous record, or 64 zeros), ``hash``.

The chain alone cannot tell that records were cut off the end, so after every
record the journal also writes its head, ``<journal>.head``
(``{"hash":…,"records":…}``), and ``verify`` refuses a journal shorter than its
head or whose record at that place has another hash.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import threading
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

GENESIS = "0" * 64
KINDS = {"start", "request", "decision", "result", "grant", "program", "folder", "keros_model"}


class JournalError(Exception):
    """The journal cannot be written or is broken. Sandro then refuses all actions."""


def canonical(record: Mapping[str, Any]) -> bytes:
    return json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def record_hash(record: Mapping[str, Any]) -> str:
    body = {k: v for k, v in record.items() if k != "hash"}
    return hashlib.sha256(canonical(body)).hexdigest()


def digest(value: Any) -> str:
    """Hash of a value for the journal, in place of the value itself."""
    return "sha256:" + hashlib.sha256(canonical({"v": value})).hexdigest()


@dataclass(frozen=True)
class VerifyResult:
    ok: bool
    records: int
    problem: str | None = None
    line: int | None = None


def read_records(path: Path) -> Iterator[tuple[int, dict[str, Any] | None]]:
    with path.open("rb") as f:
        for n, raw in enumerate(f, start=1):
            try:
                yield n, json.loads(raw)
            except ValueError:
                yield n, None


def head_path(path: Path) -> Path:
    """Where the head of the journal at ``path`` is kept."""
    return path.with_name(path.name + ".head")


_MAX_HEAD_BYTES = 1024
_HEX64 = frozenset("0123456789abcdefABCDEF")


def _read_head(path: Path) -> tuple[int, str] | None:
    """(records, hash) from the head file, None when there is none."""
    try:
        with head_path(path).open("rb") as f:
            text = f.read(_MAX_HEAD_BYTES + 1)
    except FileNotFoundError:
        return None
    except OSError as e:
        raise ValueError(f"the head of the journal cannot be read: {e}") from None
    try:
        head = json.loads(text) if len(text) <= _MAX_HEAD_BYTES else None
    except ValueError:
        head = None
    records = head.get("records") if isinstance(head, dict) else None
    digest_ = head.get("hash") if isinstance(head, dict) else None
    if (
        isinstance(records, int)
        and not isinstance(records, bool)
        and records >= 0
        and isinstance(digest_, str)
        and len(digest_) == 64
        and set(digest_) <= _HEX64
    ):
        return records, digest_
    raise ValueError("the head of the journal is not a head")


def verify(path: Path) -> VerifyResult:
    try:
        head = _read_head(path)
    except ValueError as e:
        return VerifyResult(False, 0, str(e), 0)
    prev, count = GENESIS, 0
    lines = read_records(path) if path.exists() else iter(())
    for n, rec in lines:
        if not isinstance(rec, dict):
            return VerifyResult(False, count, "line is not a JSON object", n)
        if rec.get("prev") != prev:
            return VerifyResult(False, count, "chain broken: a record was changed or removed", n)
        if rec.get("seq") != count:
            return VerifyResult(False, count, "sequence number out of order", n)
        if rec.get("hash") != record_hash(rec):
            return VerifyResult(False, count, "record does not match its hash", n)
        prev, count = rec["hash"], count + 1
        if head is not None and head[0] == count and head[1] != prev:
            return VerifyResult(False, count, "the journal does not match its head", n)
    if head is not None and head[0] > count:
        why = f"the end of the journal was cut off: {count} records, its head says {head[0]}"
        return VerifyResult(False, count, why, count + 1)
    return VerifyResult(ok=True, records=count)


class Journal:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        result = verify(path)
        if not result.ok:
            raise JournalError(f"{path}, line {result.line}: {result.problem}")
        self._seq = result.records
        self._prev = GENESIS
        if result.records:
            *_, (_, last) = read_records(path)
            assert last is not None
            self._prev = last["hash"]

    def append(self, kind: str, data: Mapping[str, Any], action_id: str | None = None) -> dict:
        if kind not in KINDS:
            raise ValueError(f"unknown journal record kind: {kind}")
        with self._lock:
            record = {
                "seq": self._seq,
                "time": datetime.now(UTC).isoformat(timespec="milliseconds"),
                "kind": kind,
                "action_id": action_id,
                "data": dict(data),
                "prev": self._prev,
            }
            record["hash"] = record_hash(record)
            line = canonical(record) + b"\n"
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                fd = os.open(self.path, os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o600)
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX)
                    if os.fstat(fd).st_size and not self._tail_matches(fd):
                        raise JournalError("the journal was changed by someone else")
                    os.write(fd, line)
                    os.fsync(fd)
                finally:
                    os.close(fd)
            except OSError as e:
                raise JournalError(f"cannot write {self.path}: {e}") from None
            self._seq += 1
            self._prev = record["hash"]
            self._write_head()
            return record

    def _write_head(self) -> None:
        """Write the head after a record: a new file put in place in one step."""
        head = head_path(self.path)
        temp = head.with_name(head.name + ".new")
        body = canonical({"records": self._seq, "hash": self._prev})
        try:
            temp.unlink(missing_ok=True)
            fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                os.write(fd, body)
                os.fsync(fd)
            finally:
                os.close(fd)
            os.replace(temp, head)
        except OSError as e:
            raise JournalError(f"cannot write {head}: {e}") from None

    def _tail_matches(self, fd: int) -> bool:
        """The last line on disk is still the last record we wrote."""
        size = os.fstat(fd).st_size
        chunk = min(size, 64 * 1024)
        tail = os.pread(fd, chunk, size - chunk).rstrip(b"\n").rsplit(b"\n", 1)[-1]
        try:
            return json.loads(tail).get("hash") == self._prev
        except ValueError:
            return False
