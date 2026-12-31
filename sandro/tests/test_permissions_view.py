# SPDX-License-Identifier: GPL-3.0-or-later
"""The «Дозволи» window without GTK: journal records → rows, and the two backends."""

from __future__ import annotations

import json
import socket
import threading
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from sandro import i18n
from sandro import permissions_view as view
from sandro.folders import FolderStore
from sandro.grants import GrantStore
from sandro.manifest import ManifestRegistry
from sandro.mitos import Journal
from sandro.risk import Level

FILES = "org.vilna.mcp.files"
NOW = datetime(2026, 11, 9, 14, 0, tzinfo=UTC)


def rec(kind, aid, data, when=NOW):
    return {"kind": kind, "action_id": aid, "time": when.isoformat(), "data": data}


def change(aid, name, when=NOW, *, undo=True, reason="you asked"):
    uri = f"file:///home/ola/Documents/{name}"
    return [
        rec(
            "request",
            aid,
            {
                "tool": FILES,
                "operation": "write",
                "resources": [uri],
                "resource_count": 1,
                "reason": reason,
            },
            when,
        ),
        rec("decision", aid, {"decision": "allowed", "code": "allowed", "level": "R2"}, when),
        rec(
            "result",
            aid,
            {
                "ok": True,
                "code": "allowed",
                **({"undo": {"backup_id": "b1", "path": uri[7:]}} if undo else {}),
            },
            when,
        ),
    ]


@pytest.fixture
def ukrainian():
    i18n.use(["uk"])
    yield
    i18n.use([])


def test_pairs_records_newest_first_and_skips_junk():
    records = [
        None,
        "x",
        {"kind": "request"},
        *change("a1", "zvit.odt", NOW - timedelta(hours=2)),
        *change("a2", "plan.md"),
        rec("result", "nobody", {"ok": True}),
    ]
    acts = view.actions(records)
    assert [a.action_id for a in acts] == ["a2", "a1"]
    a = acts[1]
    assert (a.level, a.decision, a.ok, a.has_undo) == ("R2", "allowed", True, True)
    assert a.resources == ["/home/ola/Documents/zvit.odt"]
    assert view.short_path("/home/ola/Documents/a", Path("/home/ola")) == "~/Documents/a"
    assert view.short_path("/home/olah/a", Path("/home/ola")) == "/home/olah/a"
    assert a.can_undo(NOW) and not a.can_undo(NOW + timedelta(days=31))


def test_an_undo_marks_the_action_undone():
    undo = [
        rec(
            "request",
            "u1",
            {
                "tool": FILES,
                "operation": "restore",
                "resources": ["file:///home/ola/Documents/zvit.odt"],
                "reason": "Undo action a1",
            },
        ),
        rec("decision", "u1", {"decision": "allowed", "level": "R2"}),
        rec("result", "u1", {"ok": True, "undo": {"backup_id": "b2", "path": "/x"}}),
    ]
    acts = {a.action_id: a for a in view.actions([*change("a1", "zvit.odt"), *undo])}
    assert acts["a1"].undone_by == "u1" and not acts["a1"].can_undo(NOW)
    assert acts["u1"].undo_of == "a1"


def test_every_kind_of_undo_shows_the_button():
    """A backup, the tool's own arguments (ADR 0023) or Mitos snapshots (ADR 0026)."""
    for undo, can in (
        ({"backup_id": "b1", "path": "/x"}, True),
        ({"arguments": {"values": {"color_scheme": "default"}}}, True),
        ({"snapshot": {"pre": 4, "post": 5}}, True),
        ({"snapshot": {"pre": 4, "post": None}}, True),
        ({"snapshot": {"pre": "4"}}, False),
        ({"arguments": "x"}, False),
        ({}, False),
        (None, False),
    ):
        assert view.can_be_undone(undo) is can, undo


def test_an_undo_from_snapshots_marks_the_action_undone(ukrainian):
    undo = [
        rec(
            "request",
            "u1",
            {
                "tool": FILES,
                "operation": "restore_snapshot",
                "resources": ["file:///home/ola/Documents/zvit.odt"],
                "reason": "Undo action a1",
            },
        ),
        rec("decision", "u1", {"decision": "allowed", "level": "R2"}),
        rec("result", "u1", {"ok": True, "undo": {"snapshot": {"pre": 6, "post": 7}}}),
    ]
    acts = {a.action_id: a for a in view.actions([*change("a1", "zvit.odt"), *undo])}
    assert acts["a1"].undone_by == "u1"
    assert acts["u1"].can_undo(NOW)
    assert view.title(acts["u1"]) == "Зміну скасовано: zvit.odt"


def test_plain_language(ukrainian):
    reg = ManifestRegistry.builtin()
    a = view.actions(change("a1", "zvit.odt"))[0]
    assert view.title(a, reg) == "Gloxi змінив файл: zvit.odt"
    assert view.outcome_text(a) == "Виконано"
    a.decision, a.code = "denied", "denied_user"
    assert view.title(a, reg) == "Gloxi просив змінити файл: zvit.odt"
    assert view.outcome_text(a) == "Ви відмовили"
    a.resource_count = 3
    assert view.object_name(a) == "zvit.odt і ще 2"
    unknown = view.Action("x", NOW, "org.example.notes", "read")
    assert view.title(unknown, reg) == "org.example.notes.read"
    assert view.category_of("org.example.notes") == "programs"


def test_days(ukrainian):
    today = date(2026, 11, 9)
    assert view.day_title(today, today) == "Сьогодні"
    assert view.day_title(date(2026, 11, 8), today) == "Учора"
    assert view.day_title(date(2026, 3, 2), today) == "2 березня"
    assert view.day_title(date(2025, 3, 2), today) == "2 березня 2025"
    acts = view.actions([*change("a1", "a", NOW - timedelta(days=2)), *change("a2", "b")])
    assert [len(items) for _, items in view.by_day(acts)] == [1, 1]
    assert view.by_day(acts, "backup") == []


def test_permissions_rows(ukrainian):
    ps = view.permissions(
        [
            {
                "grant_id": "s1",
                "tool": FILES,
                "operation": "write",
                "roots": ["/home/ola/Documents"],
                "level": "R2",
                "duration": "session",
            },
            {
                "id": "p1",
                "tool": FILES,
                "operation": "create",
                "roots": [],
                "level": "R2",
                "duration": "permanent",
                "created": 1.0,
            },
            {"grant_id": 5},
            "junk",
        ]
    )
    assert [p.grant_id for p in ps] == ["p1", "s1"]
    assert view.permission_subtitle(ps[1]) == "Доки користуєтеся (до 30 хв без дій) · у Documents"
    assert view.permission_subtitle(ps[0]) == "Завжди"
    assert view.permission_title(ps[0], ManifestRegistry.builtin()) == "Створити файл"


def test_lite_reads_and_revokes_its_own_files(tmp_path: Path):
    docs = tmp_path / "Documents"
    store = GrantStore(tmp_path / "permissions.json")
    g = store.add(FILES, "write", [docs], Level.R2, "permanent")
    journal = Journal(tmp_path / "journal.jsonl")
    for r in change("a1", "zvit.odt"):
        journal.append(r["kind"], r["data"], r["action_id"])
    lite = view.LiteSandro(state_dir=tmp_path, socket=tmp_path / "none.sock")
    assert [p.grant_id for p in lite.permissions()] == [g.id]
    assert [a.action_id for a in view.actions(lite.records())] == ["a1"]
    assert lite.revoke(g.id) and lite.permissions() == []
    with pytest.raises(view.SandroUnreachable):
        lite.undo("a1")


class FakeSandrod:
    """A socket that answers like sandrod does to the person's own connection."""

    def __init__(self, path: Path, role: str | None = "agent") -> None:
        self.path, self.role, self.calls = path, role, []
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(str(path))
        self.server.listen()
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self) -> None:
        while True:
            conn, _ = self.server.accept()
            f = conn.makefile("rwb")
            for line in f:
                msg = json.loads(line)
                self.calls.append(msg["method"])
                result = {
                    "sandro.hello": {
                        "protocol": "0.1",
                        **({"role": self.role} if self.role else {}),
                    },
                    "sandro.permissions": {
                        "permissions": [
                            {
                                "grant_id": "g1",
                                "tool": FILES,
                                "operation": "write",
                                "roots": [],
                                "level": "R2",
                                "duration": "permanent",
                                "created": 1.0,
                            }
                        ]
                    },
                    "sandro.revoke": {"revoked": True},
                    "sandro.journal": {"records": change("a1", "zvit.odt")},
                    "sandro.undo": {"code": "allowed", "action_id": "u1"},
                }[msg["method"]]
                f.write(
                    json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result}).encode()
                    + b"\n"
                )
                f.flush()
            conn.close()


def test_system_sandro_through_the_person_s_connection(tmp_path: Path):
    fake = FakeSandrod(tmp_path / "s.sock")
    h = view.find_sandro(tmp_path / "s.sock")
    assert isinstance(h, view.SystemSandro)
    assert [p.grant_id for p in h.permissions()] == ["g1"]
    assert h.revoke("g1") is True
    assert view.actions(h.records())[0].action_id == "a1"
    assert view.undo_message(h.undo("a1")) == view.undo_message({"code": "allowed"})
    assert "sandro.revoke" in fake.calls


def test_a_socket_that_is_not_ours_falls_back_to_lite(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    FakeSandrod(tmp_path / "s.sock", role=None)
    assert isinstance(view.find_sandro(tmp_path / "s.sock"), view.LiteSandro)
    assert isinstance(view.find_sandro(tmp_path / "missing.sock"), view.LiteSandro)


def test_agents_from_the_system_service():
    from sandro.permissions_view import Agents, agent_subtitle, agents_from

    got = agents_from(
        {
            "enabled": True,
            "agents": [
                {"id": "a1", "name": "Cursor", "kind": "native", "cloud": True},
                {"id": "a2", "kind": "flatpak", "cloud": False},
                {"name": "no id"},
                "junk",
            ],
        }
    )
    assert got.available and got.enabled
    assert [(a.id, a.name, a.cloud) for a in got.items] == [
        ("a1", "Cursor", True),
        ("a2", "a2", False),
    ]
    # Where the model runs is told apart in words, not only by a flag.
    assert agent_subtitle(got.items[0]) != agent_subtitle(got.items[1])
    # Not knowing is "the door is shut", never "open".
    assert agents_from(None) == Agents(available=True)
    assert Agents().available is False  # Sandro-lite has no door


def test_an_outside_agent_shows_by_name_and_has_nothing_to_undo(ukrainian):
    recs = change("x1", "a.txt")  # even a record that carries undo data
    got = view.actions(recs, agent="Cursor")
    assert got[0].agent == "Cursor"
    assert "Cursor" in view.title(got[0])
    assert not got[0].can_undo(NOW)
    assert view.actions(recs)[0].can_undo(NOW)  # Gloxi's own is unchanged


def test_the_journals_of_gloxi_and_agents_are_one_list(ukrainian):
    class Fake:
        def records(self):
            return change("g1", "g.txt", NOW - timedelta(hours=2))

        def agent_records(self, agent_id):
            if agent_id == "broken":
                raise view.SandroUnreachable("gone")
            return change("a1", "a.txt", NOW)

    agents = view.Agents(
        available=True,
        enabled=True,
        items=(
            view.Agent("a1", "Cursor", "native", True),
            view.Agent("broken", "X", "native", True),
        ),
    )
    got = view.all_actions(Fake(), agents)
    assert [a.action_id for a in got] == ["a1", "g1"]  # newest first; the broken one is skipped
    only_agents = [a for _day, items in view.by_day(got, "agents") for a in items]
    assert [a.agent for a in only_agents] == ["Cursor"]
    assert len([a for _d, items in view.by_day(got, "files") for a in items]) == 2


def test_lite_has_no_agent_journals_to_read(tmp_path: Path):
    # Sandro-lite has no door for agents: nothing is asked of it.
    assert view.all_actions(view.LiteSandro(tmp_path), view.Agents()) == view.actions(
        view.LiteSandro(tmp_path).records()
    )


def test_an_allowed_folder_is_listed_and_can_be_taken_back(tmp_path: Path) -> None:
    lite = view.LiteSandro(state_dir=tmp_path)
    FolderStore(tmp_path / "folders.json").add(tmp_path / "Photos")
    assert lite.folders() == [str(tmp_path / "Photos")]
    assert lite.release_folder(str(tmp_path / "Photos")) is True
    assert lite.folders() == []


def test_an_action_is_not_done_before_its_result_and_a_move_names_files(ukrainian):
    asked = [
        rec(
            "request",
            "m1",
            {
                "tool": FILES,
                "operation": "move",
                "resources": [
                    f"file:///home/ola/Documents{p}"
                    for p in ("", "/a.txt", "/b.txt", "/x/a.txt", "/x/b.txt")
                ],
                "reason": "tidy",
            },
        )
    ]
    a = view.actions(asked)[0]
    title = view.title(a, ManifestRegistry.builtin())
    assert not title.startswith("Gloxi перемістив")
    assert title.endswith(": a.txt і ще 1")
