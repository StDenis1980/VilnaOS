# SPDX-License-Identifier: GPL-3.0-or-later
"""Hostile tests for Mitos rollback (ADR 0026, permissions.md 7.2).

The lite journal module itself does not undo; the permission gate reads the
journal and turns a stored undo into a new ``restore`` request. These tests
cover that path, and the limits on what a tool may store for later undo:

* ``undo_arguments`` larger than 4096 bytes of JSON are dropped;
* undo of one tool never calls another tool, even when the stored arguments
  name one;
* a journal record that ``verify`` rejects is found by ``verify``;
* an action that never ran, was refused, or left no undo cannot be undone;
* after a person edits a file, backup-based undo still goes through the gate
  (the current text is itself backed up, so the undo can be undone);
* a symbolic link is not written or restored through;
* concurrent undos leave a journal that still verifies.

Nothing here talks to the network or changes anything outside a temporary
folder.
"""

from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path

import pytest

from herkos.config import Config
from herkos.confirm import Answer, Scripted
from herkos.gate import UNDO_ARGUMENTS_MAX, Gate, undo_info
from herkos.grants import GrantStore
from herkos.manifest import ManifestRegistry
from herkos.mitos import Journal, JournalError, verify
from herkos.policy import SessionState
from herkos.request import ActionRequest, parse_request
from herkos.tools import ToolError, ToolRegistry

FILES = "org.vilna.mcp.files"
SETTINGS = "org.vilna.mcp.settings"


# ---------------------------------------------------------------------------
# Fakes and a small world
# ---------------------------------------------------------------------------


class FakeTool:
    """A tool that records every call and returns a chosen undo payload."""

    def __init__(self, *, backup_id: str | None = "b1", undo_arguments: dict | None = None) -> None:
        self.calls: list[ActionRequest] = []
        self.backup_id = backup_id
        self.undo_arguments = undo_arguments
        self.error: str | None = None

    def annotations(self, operation: str):  # noqa: ARG002
        return None

    def execute(self, request: ActionRequest):
        self.calls.append(request)
        if self.error is not None:
            raise ToolError(self.error)
        if self.undo_arguments is not None:
            return {"undo_arguments": dict(self.undo_arguments), "ok": True}
        if self.backup_id is not None:
            return {"backup_id": self.backup_id, "ok": True}
        return {"ok": True}

    def operations(self) -> list[str]:
        return [c.operation for c in self.calls]

    def restore_calls(self) -> list[ActionRequest]:
        return [c for c in self.calls if c.operation == "restore"]


class World:
    def __init__(self, tmp: Path, *, answer: Answer = Answer.ONCE) -> None:
        self.docs = tmp / "Documents"
        self.docs.mkdir(parents=True)
        self.outside = tmp / "outside"
        self.outside.mkdir()
        self.config = Config(allowed_roots=(self.docs,), state_dir=tmp / "state")
        self.files = FakeTool()
        self.settings = FakeTool(
            backup_id=None, undo_arguments={"values": {"color_scheme": "default"}}
        )
        tools = ToolRegistry()
        tools.register(FILES, self.files)
        tools.register(SETTINGS, self.settings)
        self.journal = Journal(self.config.journal_path)
        self.gate = Gate(
            self.config,
            ManifestRegistry.builtin(),
            tools,
            GrantStore(self.config.grants_path),
            self.journal,
            Scripted(answer),
        )

    def write(self, name: str = "note.txt", text: str = "new") -> tuple[object, Path]:
        path = self.docs / name
        if not path.exists():
            path.write_text("old", encoding="utf-8")
        out = self.gate.handle(
            parse_request(
                {
                    "tool": FILES,
                    "operation": "write",
                    "resources": [path.as_uri()],
                    "reason": "a test",
                    "arguments": {"path": str(path), "text": text},
                }
            ),
            SessionState(),
        )
        return out, path

    def set_scheme(self, scheme: str = "dark"):
        return self.gate.handle(
            parse_request(
                {
                    "tool": SETTINGS,
                    "operation": "set_color_scheme",
                    "reason": "a test",
                    "arguments": {"scheme": scheme},
                }
            ),
            SessionState(),
        )

    def read(self, path: Path):
        return self.gate.handle(
            parse_request(
                {
                    "tool": FILES,
                    "operation": "read",
                    "resources": [path.as_uri()],
                    "reason": "a test",
                    "arguments": {"path": str(path)},
                }
            ),
            SessionState(),
        )

    def records(self) -> list[dict]:
        text = self.config.journal_path.read_text(encoding="utf-8")
        return [json.loads(line) for line in text.splitlines() if line]


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def arguments_of_size(n: int) -> dict:
    """A mapping whose default JSON form is exactly ``n`` bytes, for n large enough."""
    overhead = len(json.dumps({"x": ""}, ensure_ascii=False).encode())
    body = {"x": "a" * (n - overhead)}
    assert len(json.dumps(body, ensure_ascii=False).encode()) == n
    return body


def result_undo(world: World, action_id: str):
    for rec in world.records():
        if rec.get("kind") == "result" and rec.get("action_id") == action_id:
            return rec["data"].get("undo")
    return None


# ---------------------------------------------------------------------------
# undo_arguments over 4096 bytes
# ---------------------------------------------------------------------------


def test_undo_info_drops_arguments_over_4096_bytes():
    op = ManifestRegistry.builtin().get(SETTINGS).operation("set_color_scheme")
    request = parse_request({"tool": SETTINGS, "operation": "set_color_scheme", "reason": "t"})
    ok = {"undo_arguments": arguments_of_size(UNDO_ARGUMENTS_MAX)}
    assert undo_info(request, op, ok) == {"arguments": ok["undo_arguments"]}
    huge = {"undo_arguments": arguments_of_size(UNDO_ARGUMENTS_MAX + 1)}
    assert undo_info(request, op, huge) is None
    over = {"undo_arguments": {"x": "a" * UNDO_ARGUMENTS_MAX}}
    assert undo_info(request, op, over) is None
    for bad in (
        {"undo_arguments": []},
        {"undo_arguments": {}},
        {"undo_arguments": "x"},
        {"undo_arguments": None},
        {},
        {"ok": True},
    ):
        assert undo_info(request, op, bad) is None


def test_a_tool_that_returns_too_much_to_undo_leaves_nothing_to_undo(world):
    world.settings.undo_arguments = arguments_of_size(UNDO_ARGUMENTS_MAX + 1)
    out = world.set_scheme()
    assert out.code == "allowed", out.message
    assert result_undo(world, out.action_id) is None
    undone = world.gate.undo(out.action_id, SessionState())
    assert undone.code == "denied_unknown"
    assert world.settings.restore_calls() == []
    assert verify(world.config.journal_path).ok


def test_arguments_at_the_limit_are_stored_and_can_be_undone(world):
    world.settings.undo_arguments = arguments_of_size(UNDO_ARGUMENTS_MAX)
    out = world.set_scheme()
    assert out.code == "allowed", out.message
    assert result_undo(world, out.action_id) == {"arguments": world.settings.undo_arguments}
    world.settings.calls.clear()
    undone = world.gate.undo(out.action_id, SessionState())
    assert undone.code == "allowed", undone.message
    assert [c.operation for c in world.settings.calls] == ["restore"]
    assert world.settings.calls[0].arguments["x"] == world.settings.undo_arguments["x"]


def test_a_backup_id_that_is_not_alphanumeric_is_not_stored(world):
    op = ManifestRegistry.builtin().get(FILES).operation("write")
    path = world.docs / "note.txt"
    request = parse_request(
        {
            "tool": FILES,
            "operation": "write",
            "resources": [path.as_uri()],
            "reason": "t",
            "arguments": {"path": str(path), "text": "n"},
        }
    )
    for bad in ("b/../x", "b_1", "b-1", "b.id", "", "b 1"):
        assert undo_info(request, op, {"backup_id": bad}) is None
    assert undo_info(request, op, {"backup_id": "b1"}) == {
        "backup_id": "b1",
        "path": str(path),
    }


# ---------------------------------------------------------------------------
# Undo of one tool must not run another
# ---------------------------------------------------------------------------


def test_undo_of_a_setting_never_calls_the_files_tool(world):
    # Hostile payload: the arguments name the files tool and a path outside
    # the allowed folders. Undo must still go only to the settings tool.
    world.settings.undo_arguments = {
        "values": {"color_scheme": "default"},
        "tool": FILES,
        "path": str(world.outside / "secret.txt"),
    }
    out = world.set_scheme()
    assert out.code == "allowed", out.message
    world.files.calls.clear()
    world.settings.calls.clear()
    undone = world.gate.undo(out.action_id, SessionState())
    assert undone.code == "allowed", undone.message
    assert world.files.calls == []
    assert len(world.settings.restore_calls()) == 1
    assert world.settings.restore_calls()[0].tool == SETTINGS


def test_undo_of_a_file_never_calls_the_settings_tool(world):
    out, path = world.write()
    assert out.code == "allowed", out.message
    world.files.calls.clear()
    world.settings.calls.clear()
    undone = world.gate.undo(out.action_id, SessionState())
    assert undone.code == "allowed", undone.message
    assert world.settings.calls == []
    restores = world.files.restore_calls()
    assert len(restores) == 1
    assert restores[0].tool == FILES
    assert restores[0].arguments["path"] == str(path)
    assert restores[0].arguments["backup_id"] == "b1"


# ---------------------------------------------------------------------------
# Forged or repeated journal records: verify finds them
# ---------------------------------------------------------------------------


def test_verify_finds_a_forged_undo_field(world):
    out, path = world.write()
    assert out.code == "allowed"
    lines = world.config.journal_path.read_text(encoding="utf-8").splitlines()
    forged = False
    for i, line in enumerate(lines):
        rec = json.loads(line)
        if rec.get("kind") == "result" and rec.get("action_id") == out.action_id:
            rec["data"]["undo"] = {"backup_id": "EVIL99", "path": str(world.docs / "other.txt")}
            lines[i] = json.dumps(rec, ensure_ascii=False)
            forged = True
    assert forged
    world.config.journal_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    result = verify(world.config.journal_path)
    assert not result.ok
    assert result.problem is not None
    assert "hash" in result.problem
    with pytest.raises(JournalError):
        Journal(world.config.journal_path)


def test_verify_finds_a_repeated_record(world):
    out, _ = world.write()
    assert out.code == "allowed"
    text = world.config.journal_path.read_text(encoding="utf-8")
    last = text.splitlines()[-1]
    world.config.journal_path.write_text(text + last + "\n", encoding="utf-8")
    result = verify(world.config.journal_path)
    assert not result.ok
    assert result.problem is not None
    assert "chain" in result.problem or "sequence" in result.problem or "hash" in result.problem
    with pytest.raises(JournalError):
        Journal(world.config.journal_path)


def test_verify_finds_a_record_cut_off_the_end(world):
    out, _ = world.write()
    assert out.code == "allowed"
    lines = world.config.journal_path.read_text(encoding="utf-8").splitlines()
    world.config.journal_path.write_text("\n".join(lines[:2]) + "\n", encoding="utf-8")
    result = verify(world.config.journal_path)
    assert not result.ok
    assert result.problem is not None
    assert "cut off" in result.problem


def test_a_live_journal_refuses_to_append_after_its_tail_changes(world):
    out, _ = world.write()
    lines = world.config.journal_path.read_text(encoding="utf-8").splitlines()
    # The last line is no longer the record this journal wrote: the tail check
    # must refuse the next append (the chain's head file still names the old end).
    world.config.journal_path.write_text("\n".join(lines[:-1]) + "\n", encoding="utf-8")
    with pytest.raises(JournalError, match="changed by someone else"):
        world.journal.append("request", {"tool": FILES}, action_id="x")


# ---------------------------------------------------------------------------
# Undo of an action that did not happen
# ---------------------------------------------------------------------------


def test_undo_of_an_action_that_never_happened_is_refused(world):
    out, _ = world.write()
    for action_id in ("deadbeefcafebabe", "0", "a" * 25, "f" * len(out.action_id)):
        if action_id == out.action_id:
            continue
        undone = world.gate.undo(action_id, SessionState())
        assert undone.code == "denied_unknown", action_id
        assert not undone.allowed
    assert world.files.restore_calls() == []
    assert world.settings.restore_calls() == []


def test_a_refused_change_and_a_read_leave_nothing_to_undo(tmp_path):
    world = World(tmp_path, answer=Answer.DENY)
    out, path = world.write()
    assert out.code == "denied_user"
    assert world.gate.undo(out.action_id, SessionState()).code == "denied_unknown"
    assert world.files.restore_calls() == []

    allowed = World(tmp_path / "read")
    path = allowed.docs / "r.txt"
    path.write_text("hi", encoding="utf-8")
    read = allowed.read(path)
    assert read.code == "allowed", read.message
    assert allowed.gate.undo(read.action_id, SessionState()).code == "denied_unknown"
    assert allowed.files.restore_calls() == []


def test_a_tool_error_leaves_nothing_to_undo(world):
    world.settings.error = "refused by the tool"
    out = world.set_scheme()
    assert out.code == "tool_error"
    assert world.gate.undo(out.action_id, SessionState()).code == "denied_unknown"
    assert world.settings.restore_calls() == []


# ---------------------------------------------------------------------------
# After a person changes the file (backup-based undo)
# ---------------------------------------------------------------------------


def _files_setup(tmp_path: Path):
    pytest.importorskip("vilna_mcp_files")
    from herkos.mcp_client import McpStdioExecutor

    docs = tmp_path / "Documents"
    docs.mkdir()
    config = Config(allowed_roots=(docs,), state_dir=tmp_path / "state")
    server = McpStdioExecutor(
        [
            sys.executable,
            "-m",
            "vilna_mcp_files",
            "--root",
            str(docs),
            "--backup-dir",
            str(config.backup_dir),
        ]
    )
    server.start()
    tools = ToolRegistry()
    tools.register(FILES, server)
    gate = Gate(
        config,
        ManifestRegistry.builtin(),
        tools,
        GrantStore(config.grants_path),
        Journal(config.journal_path),
        Scripted(Answer.ONCE),
    )
    return gate, docs, config, server


def test_backup_undo_after_a_person_edits_the_file_goes_through_the_gate(tmp_path):
    gate, docs, config, server = _files_setup(tmp_path)
    try:
        path = docs / "zvit.txt"
        path.write_text("first", encoding="utf-8")
        written = gate.handle(
            parse_request(
                {
                    "tool": FILES,
                    "operation": "write",
                    "resources": [path.as_uri()],
                    "reason": "a test",
                    "arguments": {"path": str(path), "text": "second"},
                }
            ),
            SessionState(),
        )
        assert written.code == "allowed", written.message
        assert path.read_text(encoding="utf-8") == "second"
        # The person edits the file after the action.
        path.write_text("the person's later work", encoding="utf-8")
        undone = gate.undo(written.action_id, SessionState())
        assert undone.code == "allowed", undone.message
        assert path.read_text(encoding="utf-8") == "first"
        # The undo is itself an action: it can put the later work back.
        redone = gate.undo(undone.action_id, SessionState())
        assert redone.code == "allowed", redone.message
        assert path.read_text(encoding="utf-8") == "the person's later work"
        assert verify(config.journal_path).ok
    finally:
        server.stop()


# ---------------------------------------------------------------------------
# Paths that are symbolic links
# ---------------------------------------------------------------------------


def test_a_link_pointing_outside_the_allowed_folders_is_not_written_or_undone(tmp_path):
    """The gate treats a path that resolves outside the allowed folders as R3.

    Lite therefore refuses the write and, later, the undo. The file outside
    is left as it was.
    """
    gate, docs, config, server = _files_setup(tmp_path)
    try:
        target = tmp_path / "outside" / "secret.txt"
        target.parent.mkdir()
        target.write_text("secret", encoding="utf-8")
        link = docs / "link.txt"
        os.symlink(target, link)
        written = gate.handle(
            parse_request(
                {
                    "tool": FILES,
                    "operation": "write",
                    "resources": [link.as_uri()],
                    "reason": "a test",
                    "arguments": {"path": str(link), "text": "overwrite"},
                }
            ),
            SessionState(),
        )
        assert written.code == "denied_level", written.message
        assert not written.allowed
        assert target.read_text(encoding="utf-8") == "secret"
        assert link.is_symlink()
        assert gate.undo(written.action_id, SessionState()).code == "denied_unknown"

        real = docs / "real.txt"
        real.write_text("first", encoding="utf-8")
        written = gate.handle(
            parse_request(
                {
                    "tool": FILES,
                    "operation": "write",
                    "resources": [real.as_uri()],
                    "reason": "a test",
                    "arguments": {"path": str(real), "text": "second"},
                }
            ),
            SessionState(),
        )
        assert written.code == "allowed", written.message
        real.unlink()
        os.symlink(target, real)
        undone = gate.undo(written.action_id, SessionState())
        assert undone.code == "denied_level", undone.message
        assert not undone.allowed
        assert target.read_text(encoding="utf-8") == "secret"
        assert real.is_symlink()
        assert verify(config.journal_path).ok
    finally:
        server.stop()


# ---------------------------------------------------------------------------
# Concurrent undos
# ---------------------------------------------------------------------------


def test_concurrent_undos_of_different_actions_keep_a_valid_journal(world):
    first, path_a = world.write("a.txt", "A")
    second, path_b = world.write("b.txt", "B")
    assert first.code == "allowed" and second.code == "allowed"
    world.files.calls.clear()
    results: list = []

    def run(action_id: str) -> None:
        results.append(world.gate.undo(action_id, SessionState()))

    threads = [
        threading.Thread(target=run, args=(first.action_id,)),
        threading.Thread(target=run, args=(second.action_id,)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(results) == 2
    assert all(r.code == "allowed" for r in results), results
    restored = {c.arguments["path"] for c in world.files.restore_calls()}
    assert restored == {str(path_a), str(path_b)}
    assert verify(world.config.journal_path).ok


def test_concurrent_undos_of_one_action_leave_a_journal_that_verifies(world):
    out, path = world.write()
    assert out.code == "allowed"
    results: list = []
    errors: list[BaseException] = []

    def run() -> None:
        try:
            results.append(world.gate.undo(out.action_id, SessionState()))
        except BaseException as e:  # noqa: BLE001 — the test must see a crash
            errors.append(e)

    threads = [threading.Thread(target=run) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert len(results) == 8
    assert all(r.code in {"allowed", "denied_journal", "denied_unknown"} for r in results), [
        r.code for r in results
    ]
    assert verify(world.config.journal_path).ok
    # Every restore that ran was for this file, not another one.
    for call in world.files.restore_calls():
        assert call.arguments["path"] == str(path)
        assert call.arguments["backup_id"] == "b1"


def test_an_undo_is_written_to_the_journal(world):
    out, _ = world.write()
    undone = world.gate.undo(out.action_id, SessionState())
    assert undone.code == "allowed"
    ids = {rec.get("action_id") for rec in world.records()}
    assert out.action_id in ids
    assert undone.action_id in ids
    assert undone.action_id != out.action_id
    kinds = [rec["kind"] for rec in world.records() if rec.get("action_id") == undone.action_id]
    assert "request" in kinds and "decision" in kinds and "result" in kinds
    assert verify(world.config.journal_path).ok
