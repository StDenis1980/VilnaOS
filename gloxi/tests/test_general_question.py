# SPDX-License-Identifier: GPL-3.0-or-later
"""A comparison of things in the world goes without functions and gets an honest closing line."""

from __future__ import annotations

import pytest
from fake_server import FakeLlamaServer
from helpers import ask, make_conversation

from gloxi.general_question import SAYS, SYSTEM, is_comparison


@pytest.mark.parametrize(
    "text",
    [
        "можеш порівняти dell 5290 та thinkpad x280?",  # KLX, 22.12.2026
        "¿puedes comparar el Dell 5290 con el X280?",
        "яка різниця між SSD і HDD?",
    ],
)
def test_comparisons_of_things_in_the_world(text):
    assert is_comparison(text)


@pytest.mark.parametrize(
    "text",
    [
        "порівняй мої два ноутбуки",
        "compare the files in Documents",
        "compare my backups",
        "what compartment is this",
    ],
)
def test_the_persons_own_things_are_left_alone(text):
    assert not is_comparison(text)


def test_a_comparison_goes_without_functions_and_the_person_gets_the_honest_line():
    pytest.importorskip("sandro")
    from test_tools import tools

    server = FakeLlamaServer("The X280 is smaller.")
    conv = make_conversation(server)
    conv.tools = tools(own=True)
    text = ask(conv, "Compare the Dell 5290 and the ThinkPad X280")
    assert text.startswith("The X280 is smaller.") and SAYS["en"] in text
    request = server.requests[-1]
    assert request["messages"][0]["content"] == SYSTEM and not request.get("tools")
    assert SAYS["en"] not in ask(conv, "hello")
    assert server.requests[-1]["messages"][0]["content"] != SYSTEM


def test_a_comparison_of_the_weather_keeps_the_functions():
    pytest.importorskip("sandro")
    from test_tools import tools

    server = FakeLlamaServer("Madrid is warmer.")
    conv = make_conversation(server)
    conv.tools = tools(own=True)
    ask(conv, "Compare the weather in Madrid and Valencia")
    assert all(r["messages"][0]["content"] != SYSTEM for r in server.requests)
