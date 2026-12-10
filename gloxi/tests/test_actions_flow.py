# SPDX-License-Identifier: GPL-3.0-or-later
"""Gloxi's own list of changes, «what did you do?» and «undo that»."""

from __future__ import annotations

import os
import stat

import pytest

from gloxi.actionlog import ActionLog
from gloxi.actions_flow import SAY, ActionsFlow, wants_list, wants_undo

NOW = 1_800_000_000.0


def answer(action_id="abc123", result=None, code="allowed"):
    decision = "allowed" if code == "allowed" else "denied"
    return {"action_id": action_id, "decision": decision, "code": code, "result": result}


@pytest.fixture
def log(tmp_path):
    return ActionLog(tmp_path / "state" / "actions.jsonl", clock=lambda: NOW)


def test_a_change_that_went_through_is_kept_with_what_the_person_saw(log):
    assert log.note(
        "files", "move", "Gloxi moves the files", answer(result={"backup_id": "b1"}), None
    )
    [one] = log.recent()
    assert one.what == "Gloxi moves the files" and one.undoable and one.action_id == "abc123"


def test_reads_denials_and_failures_are_not_kept(log):
    assert not log.note("mail", "list_messages", "read", answer(), "R1")
    assert not log.note(
        "files", "move", "x", answer(code="denied_user", result={"backup_id": "b"}), None
    )
    assert not log.note("files", "move", "x", {"decision": "allowed", "code": "tool_error"}, "R2")
    assert not log.note("files", "move", "x", answer(action_id="../etc"), "R2")
    assert log.recent() == []


def test_a_change_without_a_way_back_is_kept_when_its_level_changes_things(log):
    assert log.note("settings", "set_volume", "Set the volume", answer(), "R2")
    [one] = log.recent()
    assert not one.undoable


def test_arguments_and_results_are_never_stored(log):
    secret = {"backup_id": "b1", "undo_arguments": {"to": "eve@example.org", "body": "SECRET"}}
    log.note("mail", "send", "Send the email", answer(result=secret), "R3")
    text = log.path.read_text(encoding="utf-8")
    assert "SECRET" not in text and "eve@example.org" not in text


def test_the_file_is_private_and_a_broken_line_does_not_hide_the_rest(log):
    log.note("files", "move", "one", answer("a1", {"backup_id": "b"}), None)
    with log.path.open("a", encoding="utf-8") as f:
        f.write("not json\n")
    log.note("files", "move", "two", answer("a2", {"backup_id": "b"}), None)
    assert stat.S_IMODE(os.stat(log.path).st_mode) == 0o600
    assert [a.what for a in log.recent()] == ["two", "one"]


def test_an_undone_change_is_not_offered_again(log):
    log.note("files", "move", "one", answer("a1", {"backup_id": "b"}), None)
    log.note("files", "move", "two", answer("a2", {"backup_id": "b"}), None)
    log.mark_undone("a2")
    assert log.last_undoable().action_id == "a1"


class Tools:
    def __init__(self, ok=True):
        self.ok, self.undone = ok, []
        self.actions = None

    def undo(self, action_id):
        self.undone.append(action_id)
        return self.ok


def run(log, text, tools=None):
    tools = tools or Tools()
    return "".join(ActionsFlow(tools, log, now=lambda: NOW).run(text)), tools


@pytest.mark.parametrize(
    "text",
    ["Що ти зробив?", "What did you do?", "¿Qué hiciste?", "Was hast du gemacht?"],
)
def test_the_question_is_recognised(text):
    assert wants_list(text) and not wants_undo(text)


@pytest.mark.parametrize("text", ["Скасуй останнє", "Undo that", "Deshaz lo último"])
def test_the_undo_is_recognised(text):
    assert wants_undo(text) and not wants_list(text)


@pytest.mark.parametrize(
    "text", ["Привіт", "What is the weather?", "Що таке дайджест", "Open the file"]
)
def test_other_messages_are_left_alone(text):
    assert not wants_list(text) and not wants_undo(text)


def test_the_list_tells_what_was_done_and_what_can_be_undone(log):
    log.note("files", "move", "Gloxi moves the files", answer("a1", {"backup_id": "b"}), None)
    out, _ = run(log, "What did you do?")
    assert (
        "Gloxi moves the files" in out and SAY["en"]["undoable"] in out and SAY["en"]["hint"] in out
    )


def test_an_empty_list_says_so(log):
    out, _ = run(log, "What did you do?")
    assert out == SAY["en"]["none"]


def test_undo_takes_back_the_newest_undoable_change_through_sandro(log):
    log.note("files", "move", "Gloxi moves the files", answer("a1", {"backup_id": "b"}), None)
    out, tools = run(log, "Undo that")
    assert tools.undone == ["a1"] and "Gloxi moves the files" in out
    assert log.last_undoable() is None


def test_a_refused_or_failed_undo_changes_nothing(log):
    log.note("files", "move", "x", answer("a1", {"backup_id": "b"}), None)
    out, tools = run(log, "Undo that", Tools(ok=False))
    assert out == SAY["en"]["failed"] and log.last_undoable().action_id == "a1"


def test_with_nothing_to_undo_it_says_so_and_asks_nobody(log):
    out, tools = run(log, "Undo that")
    assert out == SAY["en"]["nothing"] and tools.undone == []


def test_every_language_has_every_sentence():
    keys = set(SAY["en"])
    assert all(set(v) == keys for v in SAY.values()) and len(SAY) == 15
