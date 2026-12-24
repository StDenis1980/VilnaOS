# SPDX-License-Identifier: GPL-3.0-or-later
"""The line under an answer says what really ran (#833)."""

from __future__ import annotations

import pytest
from fake_server import FakeLlamaServer
from helpers import ask, make_conversation
from test_gui_controller import RecordingView, sync

from gloxi.config import RouterPolicy
from gloxi.gui.controller import ChatController
from gloxi.tools import WEATHER_TOOL, WEBSEARCH_TOOL


def test_a_model_answer_names_the_model_on_this_computer():
    conv = make_conversation(FakeLlamaServer("Привіт."))
    ask(conv, "привіт")
    assert "model on this computer" in conv.last_origin
    assert "internet" not in conv.last_origin


def test_an_answer_made_without_the_model_says_so():
    server = FakeLlamaServer()
    conv = make_conversation(server)
    ask(conv, "how do I delete the only copy of my photos?")
    assert not server.requests
    assert "without a language model" in conv.last_origin


def test_a_cloud_answer_names_the_cloud_and_a_failed_one_gets_no_line():
    policy = RouterPolicy(mode="cloud", cloud_allowed=True, mask_cloud=False)
    conv = make_conversation(FakeLlamaServer(), cloud=FakeLlamaServer("Hi."), policy=policy)
    ask(conv, "hello")
    assert "cloud model at api.example.eu" in conv.last_origin

    broken = make_conversation(FakeLlamaServer(status=500))
    with pytest.raises(Exception, match="."):
        ask(broken, "hello")
    assert broken.last_origin == ""


@pytest.mark.parametrize(
    ("result", "named"), [({"available": True}, True), ({"available": False}, False)]
)
def test_only_an_internet_program_that_returned_data_is_named(result, named):
    pytest.importorskip("sandro.client")
    from test_tools import FakeSandro, tools

    from gloxi import origin

    listed = [
        {
            "tool": WEATHER_TOOL,
            "description": "Weather",
            "operations": [
                {"name": "weather_now", "summary": "now", "input_schema": {"type": "object"}}
            ],
        }
    ]
    sandro = FakeSandro(
        {"decision": "allowed", "code": "allowed", "message": "", "result": result},
        listed=listed,
    )
    made = tools(lambda: sandro, own=False)
    made.offered()
    (function,) = [n for n, op in made._programs.items() if op.tool == WEATHER_TOOL]
    made.call(function, "{}", user_turn=1)
    line = origin.line([], made.answered)
    assert ("Open-Meteo" in line) is named
    assert WEBSEARCH_TOOL not in line


def test_the_window_gets_the_line_after_the_words_and_before_the_end():
    class View(RecordingView):
        def show_origin(self, text):
            self.events.append(("origin", text))

    view = View()
    ChatController(make_conversation(FakeLlamaServer("Hi.")), view, runner=sync).submit("hello")
    kinds = view.kinds()
    assert kinds.index("piece") < kinds.index("origin") < kinds.index("finish")
