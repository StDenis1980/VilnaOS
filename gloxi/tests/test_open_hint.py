# SPDX-License-Identifier: GPL-3.0-or-later
"""An opened document's result tells the model to read it (#1051)."""

from fake_server import ScriptedLlamaServer
from helpers import ask
from test_tools import Connector, FakeSandro, conversation, tools

from gloxi import open_hint


def test_the_note_names_the_reading_function_of_the_same_program():
    offered = {"tintatexto_open_document", "tintatexto_get_text", "files_read"}
    assert "tintatexto_get_text" in open_hint.note("tintatexto_open_document", offered)


def test_no_note_without_a_reading_function_to_name():
    assert open_hint.note("tintatexto_open_document", {"tintatexto_open_document"}) is None
    assert open_hint.note("files_read", {"tintatexto_get_text"}) is None


def test_the_model_gets_the_note_with_the_result_of_the_opening():
    listed = [
        {
            "tool": "io.github.stdenis1980.tintatexto",
            "description": "Tinta Texto: documents in the allowed folders",
            "operations": [
                {
                    "name": name,
                    "summary": name,
                    "level": "R1",
                    "returns_external": True,
                    "input_schema": {"type": "object", "properties": {}},
                }
                for name in ("open_document", "get_text")
            ],
        }
    ]
    server = ScriptedLlamaServer([("tintatexto_open_document", '{"reason": "r"}')], "done")
    chat = conversation(server, tools(Connector(FakeSandro(listed=listed))))
    ask(chat, "Open the report in Tinta Texto and say what it is about")
    told = [m for m in server.requests[-1]["messages"] if m["role"] == "tool"]
    assert "call tintatexto_get_text" in told[0]["content"]
