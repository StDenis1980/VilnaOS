# SPDX-License-Identifier: GPL-3.0-or-later
"""Gloxi says when a part was not read or an answer was cut off (#1063)."""

from fake_server import Cut, ScriptedLlamaServer
from helpers import ask
from test_tools import Connector, FakeSandro, conversation, tools

from gloxi.tools import _fit


def _reading(text: str) -> ScriptedLlamaServer:
    sandro = FakeSandro(
        {
            "action_id": "a1",
            "decision": "allowed",
            "code": "allowed",
            "level": "R1",
            "result": {"text": text},
        }
    )
    server = ScriptedLlamaServer([("files_read", '{"path": "a.txt", "reason": "r"}')], "done")
    conv = conversation(server, tools(Connector(sandro)))
    server.said = ask(conv, "What is in a.txt?")
    return server


def test_a_cut_answer_is_said_to_be_cut():
    conv = conversation(ScriptedLlamaServer(Cut("The letter says that")), None)
    said = ask(conv, "What does the letter say?")
    assert said.startswith("The letter says that")
    assert "cut off" in said


def test_a_result_that_did_not_fit_is_said_to_be_read_in_part():
    assert "only its beginning" in _reading("word " * 3000).said
    assert "only its beginning" not in _reading("word " * 100).said


def test_cyrillic_text_gets_less_room_than_latin():
    latin = _fit({"text": "a" * 20_000})["preview"]
    cyrillic = _fit({"text": "я" * 20_000})["preview"]
    assert len(cyrillic) < len(latin) * 0.6
