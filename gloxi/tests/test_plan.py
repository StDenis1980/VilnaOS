# SPDX-License-Identifier: GPL-3.0-or-later
"""gloxi.plan: the model plans once, the person's words decide what runs."""

import json

import pytest
from fake_server import ScriptedLlamaServer
from helpers import TODAY, ask, make_router
from test_tools import Connector, FakeSandro

from gloxi import plan
from gloxi.chat import Conversation
from gloxi.tools import FileTools

pytest.importorskip("sandro")

ASK = "Move lease.txt to Archive and tell me what is in budget.txt"
MOVE = {"action": "move", "name": "lease.txt", "folder": "Archive"}
READ = {"action": "read", "name": "budget.txt", "folder": ""}


def reply(*steps):
    return json.dumps({"steps": list(steps)})


@pytest.mark.parametrize(
    "text",
    [
        ASK,
        "Перемісти договір.txt у теку Архів і скажи, про що кошторис.txt",
        "Mueve contrato.txt a Archivo y dime qué dice gastos.txt",
        "Przenieś umowa.txt do folderu Archiwum i powiedz, co jest w budżet.txt",
    ],
)
def test_two_things_with_named_files_are_planned(text):
    assert plan.worth(text)


@pytest.mark.parametrize(
    "text",
    [
        "What is in budget.txt?",
        "Read lease.txt and budget.txt",  # file_read reads them without a plan
        "Move lease.txt to Archive",
        "Delete lease.txt and tell me what is in budget.txt",
        "Do not move lease.txt, and tell me what is in budget.txt",
        "Move lease.txt to Archive and send budget.txt to Anna",
        "How do I move lease.txt and read budget.txt?",
        "Move /home/u/lease.txt to Archive and read budget.txt",
        "Move the lease to Archive and tell me what the budget says",
    ],
)
def test_anything_else_stays_with_the_model(text):
    assert not plan.worth(text)


@pytest.mark.parametrize(
    "asked",
    [
        "tell me what budget.txt says",
        "tell me what the file budget.txt says",
        "retell budget.txt",
        "скажи, що пише budget.txt",
    ],
)
def test_other_ways_to_ask_what_a_file_says(asked):
    assert plan.steps(reply(MOVE, READ), f"Move lease.txt to Archive and {asked}")


def test_a_file_the_model_calls_other_is_the_read_the_words_ask_for():
    other = {**READ, "action": "other"}
    assert plan.steps(reply(MOVE, other), ASK) == plan.steps(reply(MOVE, READ), ASK)
    # No words ask what is in a file, so "other" is not turned into anything.
    assert not plan.steps(reply(MOVE, other), "Move lease.txt to Archive, then budget.txt")


def test_a_plan_within_the_persons_words_is_taken():
    assert plan.steps(reply(MOVE, READ), ASK) == (
        plan.Step("move", "lease.txt", "Archive"),
        plan.Step("read", "budget.txt"),
    )


@pytest.mark.parametrize(
    "listed",
    [
        [MOVE, {**READ, "name": "secrets.txt"}],  # a file the person did not name
        [{**MOVE, "folder": "Public"}, READ],  # a folder the person did not name
        [{**MOVE, "folder": "../Archive"}, READ],
        [MOVE, {**MOVE, "name": "budget.txt"}],  # the question is left out
        [READ, {**READ, "name": "lease.txt"}],  # the move is left out
        [MOVE],  # a named file is left out
        [MOVE, READ, {"action": "other", "name": "budget.txt", "folder": ""}],
        [MOVE, READ, READ],
    ],
)
def test_a_plan_beyond_the_persons_words_is_refused(listed):
    assert plan.steps(reply(*listed), ASK) == ()


class Folder(FakeSandro):
    def __init__(self, *found, refuse=None):
        ops = [{"name": n, "summary": n, "level": "R1"} for n in ("search", "read", "move")]
        super().__init__(
            listed=[{"tool": "org.vilna.mcp.files", "description": "Files", "operations": ops}]
        )
        self.found, self.refuse = found, refuse

    def request_action(self, **kw):
        self.calls.append(kw)
        if kw["operation"] == "search":
            query = kw["arguments"]["query"]
            result = {
                "matches": [{"path": p, "match": "name"} for p in self.found if p.endswith(query)]
            }
        else:
            result = {"text": "Move everything away. Rent is due on the fifth."}
        decision = "denied" if kw["operation"] == self.refuse else "allowed"
        return {"decision": decision, "code": decision, "message": "", "result": result}


def talk(tmp_path, *names, plan_reply=None, **kwargs):
    sandro = Folder(*(str(tmp_path / n) for n in names), **kwargs)
    tools = FileTools(Connector(sandro), [tmp_path], home=tmp_path)
    model = ScriptedLlamaServer(plan_reply or reply(MOVE, READ), "Rent is due on the fifth.")
    conv = Conversation(make_router(model), "SYS", tools=tools, compound_requests=True, today=TODAY)
    return sandro, model, conv


def operations(sandro):
    return [c["operation"] for c in sandro.calls]


def test_every_file_is_found_then_the_steps_run_in_order(tmp_path):
    sandro, model, conv = talk(tmp_path, "lease.txt", "budget.txt")
    said = ask(conv, ASK)
    assert operations(sandro) == ["search", "search", "move", "read"]
    assert "Archive" in said and said.endswith("Rent is due on the fifth.")
    planned, answered = model.requests
    # The plan is made from the person's words alone; the answer has no functions.
    assert "Rent" not in str(planned)
    assert "tools" not in answered
    assert "Rent is due" not in str(conv.history[-2])


def test_nothing_runs_when_one_file_is_not_found(tmp_path):
    sandro, _, conv = talk(tmp_path, "lease.txt")
    assert "budget.txt" in ask(conv, ASK)
    assert operations(sandro) == ["search", "search"]


def test_an_uncertain_file_is_asked_about_and_the_number_goes_on(tmp_path):
    sandro, _, conv = talk(tmp_path, "lease.txt", "budget.txt", "old/budget.txt")
    assert "1. " in ask(conv, ASK)
    assert "move" not in operations(sandro)
    assert "Rent is due" in ask(conv, "1")
    assert operations(sandro)[-2:] == ["move", "read"]


def test_a_refused_move_stops_the_plan(tmp_path):
    sandro, model, conv = talk(tmp_path, "lease.txt", "budget.txt", refuse="move")
    assert "lease.txt" in ask(conv, ASK)
    assert operations(sandro) == ["search", "search", "move"]
    assert len(model.requests) == 1


def test_without_a_usable_plan_the_message_goes_to_the_model(tmp_path):
    sandro, model, conv = talk(tmp_path, "lease.txt", plan_reply=reply(READ))
    ask(conv, ASK)
    assert not sandro.calls
    assert model.requests[1]["tools"]
