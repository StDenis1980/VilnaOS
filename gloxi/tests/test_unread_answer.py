# SPDX-License-Identifier: GPL-3.0-or-later
"""The model's words about a file it got nothing from are not shown (G199, #1076)."""

import pytest
from fake_server import ScriptedLlamaServer
from helpers import ask
from test_tools import Connector, FakeSandro, conversation, tools

INVENTED = "It holds notes about the garden."
READ = [("files_read", '{"path": "a.txt", "reason": "r"}')]


def _allowed(result: dict) -> dict:
    return {
        "action_id": "a1",
        "decision": "allowed",
        "code": "allowed",
        "level": "R1",
        "result": result,
    }


def _said(answer: dict, question: str = "What is in the file a.txt?") -> str:
    server = ScriptedLlamaServer(READ, INVENTED)
    return ask(conversation(server, tools(Connector(FakeSandro(answer)))), question)


FAILED = {
    "action_id": "a1",
    "decision": "allowed",
    "code": "tool_error",
    "level": "R1",
    "message": "no such file",
}


def test_a_failed_read_the_model_made_is_not_described():
    said = _said(FAILED)
    assert INVENTED not in said
    assert "I have not read" in said


def test_an_empty_file_is_said_to_be_empty():
    said = _said(_allowed({"path": "a.txt", "text": " ", "truncated": False}))
    assert INVENTED not in said
    assert "is empty" in said


def test_bytes_that_are_not_text_are_not_described():
    said = _said(_allowed({"text": "M\x00Z\x00", "truncated": False}))
    assert INVENTED not in said


def test_a_part_given_by_the_server_is_said_to_be_a_part():
    said = _said(_allowed({"format": "pdf", "truncated": True, "text": "Tea."}))
    assert "only its beginning" in said
    assert "only its beginning" not in _said(_allowed({"text": "Tea.", "truncated": False}))


def test_a_request_that_does_not_ask_about_content_keeps_the_answer():
    assert INVENTED in _said(FAILED, "Add tea to a.txt")


@pytest.mark.parametrize(
    "question",
    [
        "What does sudo do?",
        "Show me how to set up a VPN",
        'I get the error "cannot open /var/log/app.log", what does it mean?',
        "What does a lawyer do?",
    ],
)
def test_a_read_the_person_did_not_ask_about_keeps_the_answer(question: str):
    assert INVENTED in _said(FAILED, question)


def test_a_short_name_with_its_extension_names_the_file():
    assert INVENTED not in _said(FAILED, "What is in a.txt?")
