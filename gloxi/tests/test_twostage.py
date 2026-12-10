# SPDX-License-Identifier: GPL-3.0-or-later
"""Two-stage choice of a function (gloxi.twostage): one function, or nothing changes."""

from __future__ import annotations

import json

import pytest
from helpers import make_conversation
from test_hardware_tools import HEALTH, SCHEMA, _connector, hardware_program

from gloxi import twostage
from gloxi.llm import ModelError
from gloxi.tools import FileTools


def tools_with_health():
    from gloxi.bench.mail_scenario import vilna_programs

    program = hardware_program()
    program[0]["operations"].append(
        {
            "name": "hardware_health",
            "summary": "See how the computer is doing",
            "input_schema": SCHEMA,
        }
    )
    listed = [
        t
        for t in vilna_programs()
        if not (isinstance(t, dict) and t.get("tool") == program[0]["tool"])
    ]
    return FileTools(_connector(listed + program), [], picker="bm25")


@pytest.fixture(autouse=True)
def _hardware_on(monkeypatch):
    monkeypatch.setenv("GLOXI_HARDWARE", "1")


def test_the_shortlist_is_short_and_has_only_what_the_message_gives_a_reason_for():
    tools = tools_with_health()
    cands = tools.shortlist(HEALTH["en"], 4)
    assert 1 <= len(cands) <= 4
    assert "hardware_health" in [c.function for c in cands]
    assert tools.shortlist("hello", 4) == []


def test_the_model_chooses_among_the_shortlist_with_a_schema_that_allows_only_those_names():
    tools = tools_with_health()
    cands = tools.shortlist(HEALTH["en"], 4)
    seen = {}

    def complete(messages, schema):
        seen["schema"], seen["messages"] = schema, messages
        return json.dumps({"function": "hardware_health"})

    chosen = twostage.pick(tools, complete, HEALTH["en"])
    assert chosen is not None and chosen.function == "hardware_health"
    allowed = seen["schema"]["properties"]["function"]["enum"]
    assert set(allowed) == {c.function for c in cands} | {twostage.NONE}
    assert HEALTH["en"] in seen["messages"][-1]["content"]


@pytest.mark.parametrize(
    "answer", ['{"function": "none"}', '{"function": "format_disk"}', "not json", "[]", '{"x": 1}']
)
def test_none_an_unknown_name_or_a_broken_answer_changes_nothing(answer):
    tools = tools_with_health()
    if len(tools.shortlist(HEALTH["en"], 4)) < 2:
        pytest.skip("one candidate is taken without asking")
    assert twostage.pick(tools, lambda m, s: answer, HEALTH["en"]) is None


def test_a_model_that_cannot_be_reached_changes_nothing():
    tools = tools_with_health()

    def broken(messages, schema):
        raise ModelError("down")

    if len(tools.shortlist(HEALTH["en"], 4)) >= 2:
        assert twostage.pick(tools, broken, HEALTH["en"]) is None


def test_the_conversation_offers_only_the_chosen_function(monkeypatch):
    from fake_server import FakeLlamaServer

    server = FakeLlamaServer("Ok.")
    conv = make_conversation(server)
    conv.tools = tools_with_health()
    conv.two_stage_pick = True
    monkeypatch.setattr(
        conv.router, "complete_local", lambda m, s: json.dumps({"function": "hardware_health"})
    )
    "".join(conv.ask(HEALTH["en"], conv.route(HEALTH["en"])))
    sent = [r for r in server.requests if r.get("tools")]
    assert sent, "no request offered functions"
    offered = {t["function"]["name"] for t in sent[0]["tools"]}
    assert offered == {"hardware_health"}
