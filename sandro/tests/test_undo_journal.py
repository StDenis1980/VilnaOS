# SPDX-License-Identifier: GPL-3.0-or-later
"""Undo reads only a journal that holds, and undoes an action once."""

from __future__ import annotations

import json
import threading

from test_hostile_mitos import World

from herkos.mitos import verify
from herkos.policy import SessionState


def _rewrite_undo(world: World, action_id: str, undo: dict) -> None:
    path = world.config.journal_path
    lines = path.read_text(encoding="utf-8").splitlines()
    for i, line in enumerate(lines):
        rec = json.loads(line)
        if rec.get("action_id") == action_id and rec.get("kind") == "result":
            rec["data"]["undo"] = undo
            lines[i] = json.dumps(rec, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_a_changed_undo_record_is_not_undone(tmp_path):
    world = World(tmp_path)
    out, _ = world.write()
    other = world.docs / "other.txt"
    _rewrite_undo(world, out.action_id, {"backup_id": "EVIL99", "path": str(other)})
    assert not verify(world.config.journal_path).ok
    size = world.config.journal_path.stat().st_size
    undo = world.gate.undo(out.action_id, SessionState())
    assert not undo.allowed
    assert undo.code == "denied_journal"
    assert world.files.restore_calls() == []
    assert world.config.journal_path.stat().st_size == size


def test_an_action_is_undone_once(tmp_path):
    world = World(tmp_path)
    out, _ = world.write()
    first = world.gate.undo(out.action_id, SessionState())
    assert first.allowed
    again = world.gate.undo(out.action_id, SessionState())
    assert not again.allowed
    assert len(world.files.restore_calls()) == 1
    # The undo itself can still be undone.
    assert world.gate.undo(first.action_id, SessionState()).allowed


def test_concurrent_undos_of_one_action_restore_once(tmp_path):
    world = World(tmp_path)
    out, _ = world.write()
    start = threading.Barrier(8)
    answers = []

    def go() -> None:
        start.wait()
        answers.append(world.gate.undo(out.action_id, SessionState()))

    threads = [threading.Thread(target=go) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(a.allowed for a in answers) == 1
    assert len(world.files.restore_calls()) == 1
    assert verify(world.config.journal_path).ok
