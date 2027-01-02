# SPDX-License-Identifier: GPL-3.0-or-later
"""What Gloxi did: its own short list of changes, for "what did you do?" and "undo".

Sandro's journal is the record of every action (``sandro journal show``) and
stays the authority. This is a smaller list that Gloxi keeps itself, in its own
state folder, of the calls that changed something and went through: when, which
program, what Gloxi said it was for (the sentence the person saw in the Sandro
window), and Sandro's action id, so that ``sandro.undo`` can take the last one
back. It never holds arguments, results, file names the person did not see in
that sentence, or the text of emails.

Off until measured: ``[tools] action_log`` or ``GLOXI_ACTION_LOG``.
With ``GLOXI_ACTION_LOG_MASK=1``, emails, phones, IBANs and card numbers are
masked in the reason before writing. Existing entries are read unchanged.
"""

from __future__ import annotations

import fcntl
import json
import math
import os
import stat
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from gloxi import actionlog_mask

KEEP = 200
MAX_WHAT = 200
# Sandro levels that change something. R0 and R1 only read.
CHANGING = frozenset({"R2", "R3", "R4"})


@dataclass(frozen=True)
class Action:
    when: float
    program: str
    operation: str
    what: str
    action_id: str
    undoable: bool
    undone: bool = False


def default_path(env: Mapping[str, str] | None = None) -> Path:
    mapping = os.environ if env is None else env
    raw = mapping.get("GLOXI_STATE_DIRECTORY") or mapping.get("STATE_DIRECTORY")
    if raw:
        return Path(raw) / "actions.jsonl"
    value = mapping.get("XDG_STATE_HOME")
    base = Path(value) if value and os.path.isabs(value) else Path.home() / ".local" / "state"
    return base / "gloxi" / "actions.jsonl"


def has_undo(result: Any) -> bool:
    """Whether the program's answer carries what Sandro needs to take the action back."""
    return isinstance(result, dict) and bool(
        result.get("backup_id") or result.get("undo_arguments")
    )


class ActionLog:
    def __init__(
        self,
        path: Path | None = None,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.path = path or default_path()
        self.clock = clock

    def note(
        self, program: str, operation: str, reason: str, answer: Any, level: str | None
    ) -> bool:
        """Remember one call, if it went through and changed something. False when not kept."""
        if not isinstance(answer, dict):
            return False
        if answer.get("decision") != "allowed" or answer.get("code") != "allowed":
            return False
        action_id = answer.get("action_id")
        if not isinstance(action_id, str) or not action_id.isalnum():
            return False
        undoable = has_undo(answer.get("result"))
        if not undoable and level not in CHANGING:
            return False
        record = {
            "t": round(self.clock()),
            "program": program[:40],
            "op": operation[:60],
            "what": (
                actionlog_mask.stored_reason(reason, MAX_WHAT)
                if actionlog_mask.enabled()
                else " ".join(reason.split())[:MAX_WHAT]
            ),
            "id": action_id[:64],
            "undo": undoable,
        }
        return self._append(record)

    def mark_undone(self, action_id: str) -> bool:
        return self._append({"undone": action_id[:64]})

    def recent(self, n: int = 8) -> list[Action]:
        """The newest changes first."""
        undone: set[str] = set()
        out: list[Action] = []
        for rec in reversed(self._read()):
            if isinstance(rec.get("undone"), str):
                undone.add(rec["undone"])
                continue
            try:
                when = float(rec["t"])
                if not math.isfinite(when):
                    continue
                datetime.fromtimestamp(when)  # a time the list can show
                out.append(
                    Action(
                        when=when,
                        program=str(rec["program"]),
                        operation=str(rec["op"]),
                        what=str(rec["what"]),
                        action_id=str(rec["id"]),
                        undoable=bool(rec.get("undo")),
                    )
                )
            except (KeyError, TypeError, ValueError, OverflowError, OSError):
                continue
        shown = [
            Action(**{**a.__dict__, "undone": a.action_id in undone}) for a in out[: max(1, n)]
        ]
        return shown

    def last_undoable(self) -> Action | None:
        for action in self.recent(KEEP):
            if action.undoable and not action.undone:
                return action
        return None

    def _lines(self) -> list[str]:
        """Every line of the file; a line that is not UTF-8 is left out, the rest kept."""
        try:
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
            fd = os.open(self.path, flags)
            try:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    return []
                with os.fdopen(fd, "rb") as f:
                    fd = -1
                    data = f.read()
            finally:
                if fd >= 0:
                    os.close(fd)
        except OSError:
            return []
        # Only "\n" ends a record: str.splitlines() would also split at U+2028 etc.
        lines = []
        for raw in data.split(b"\n"):
            try:
                lines.append(raw.decode("utf-8"))
            except UnicodeDecodeError:
                continue
        return lines

    def _read(self) -> list[dict]:
        out = []
        for line in self._lines()[-KEEP * 2 :]:
            try:
                rec = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if isinstance(rec, dict):
                out.append(rec)
        return out

    def _append(self, record: dict) -> bool:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            # One writer at a time, also across processes, so that rotation never
            # replaces the file under another writer's append. The folder is locked:
            # a writer that waited on the log itself would hold the old, replaced one.
            lock = os.open(self.path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            try:
                fcntl.flock(lock, fcntl.LOCK_EX)
                flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT
                flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
                fd = os.open(self.path, flags, 0o600)
                try:
                    if not stat.S_ISREG(os.fstat(fd).st_mode):
                        os.close(fd)
                        return False
                    f = os.fdopen(fd, "ab")
                except BaseException:
                    os.close(fd)
                    raise
                with f:
                    # After a crash or a full disk the last line may lack its newline:
                    # start a new line, so the new record is not glued to the broken one.
                    size = os.fstat(f.fileno()).st_size
                    lead = b""
                    if size:
                        with open(self.path, "rb") as r:
                            r.seek(size - 1)
                            lead = b"" if r.read(1) == b"\n" else b"\n"
                    data = lead + (json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8")
                    view = memoryview(data)
                    while view:
                        view = view[f.write(view) :]
                    f.flush()
                    self._trim()
            finally:
                os.close(lock)
        except OSError:
            return False
        return True

    def _trim(self) -> None:
        lines = [line for line in self._lines() if line.strip()]
        if len(lines) <= KEEP * 2:
            return
        if self.path.is_symlink():
            return
        tmp = self.path.with_name(f".{self.path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write("".join(line + "\n" for line in lines[-KEEP:]))
            tmp.replace(self.path)
        finally:
            tmp.unlink(missing_ok=True)
