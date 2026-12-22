# SPDX-License-Identifier: GPL-3.0-or-later
"""A comparison of things in the world gets a note and an honest closing line."""

from __future__ import annotations

import pytest
from fake_server import FakeLlamaServer
from helpers import ask, make_conversation

from gloxi.general_question import NOTE, SAYS, is_comparison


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


def test_the_note_goes_to_the_model_and_the_honest_line_to_the_person():
    pytest.importorskip("sandro")
    from test_tools import tools

    server = FakeLlamaServer("The X280 is smaller.")
    conv = make_conversation(server)
    conv.tools = tools(own=True)
    text = ask(conv, "Compare the Dell 5290 and the ThinkPad X280")
    assert text.startswith("The X280 is smaller.") and SAYS["en"] in text
    sent = server.requests[-1]["messages"][-1]["content"]
    assert NOTE in sent
    assert NOTE not in conv.history[0]["content"]  # history may go to the cloud later
    assert SAYS["en"] not in ask(conv, "hello")
