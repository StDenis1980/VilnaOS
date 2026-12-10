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
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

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
            "what": " ".join(reason.split())[:MAX_WHAT],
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
                out.append(
                    Action(
                        when=float(rec["t"]),
                        program=str(rec["program"]),
                        operation=str(rec["op"]),
                        what=str(rec["what"]),
                        action_id=str(rec["id"]),
                        undoable=bool(rec.get("undo")),
                    )
                )
            except (KeyError, TypeError, ValueError):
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

    def _read(self) -> list[dict]:
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            return []
        out = []
        for line in lines[-KEEP * 2 :]:
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if isinstance(rec, dict):
                out.append(rec)
        return out

    def _append(self, record: dict) -> bool:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
            self._trim()
        except OSError:
            return False
        return True

    def _trim(self) -> None:
        records = self._read()
        if len(records) <= KEEP * 2:
            return
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records[-KEEP:]),
            encoding="utf-8",
        )
        os.chmod(tmp, 0o600)
        tmp.replace(self.path)
