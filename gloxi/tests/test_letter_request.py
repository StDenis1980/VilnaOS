# SPDX-License-Identifier: GPL-3.0-or-later
"""A bare request for a letter gets a grammatical question, not the model's (#953)."""

import pytest
from fake_server import FakeLlamaServer
from helpers import ask, make_conversation

from gloxi import letter_request


@pytest.mark.parametrize(
    "text",
    [
        "Допоможи написати листа власникові квартири",
        "допоможи мені, будь ласка, скласти офіційний лист у банк.",
        "Можеш допомогти написати листа сусідам?",
    ],
)
def test_the_model_is_not_asked(text):
    server = FakeLlamaServer("ламана відповідь")
    conv = make_conversation(server)
    assert ask(conv, text) == letter_request.QUESTION
    assert server.requests == []
    # The details that follow go to the model together with what was asked.
    ask(conv, "не гріє батарея, прошу прислати майстра")
    assert text in [m["content"] for m in server.requests[-1]["messages"]]


@pytest.mark.parametrize(
    "text",
    [
        "Допоможи написати листа власникові про зламаний бойлер",
        "Допоможи написати листа: сусіди шумлять уночі",
        "Допоможи написати листа з подякою вчительці",
        "Допоможи написати відповідь на лист",
        "Напиши листа Олені",
        "Help me write a letter to my landlord",
    ],
)
def test_other_requests_go_to_the_model(text):
    assert letter_request.question_for(text) is None
