# SPDX-License-Identifier: GPL-3.0-or-later
"""A bare request for a letter gets a grammatical question, not the model's (#953)."""

import pytest
from fake_server import FakeLlamaServer
from helpers import ask, make_conversation

from gloxi import crisis_guard, letter_request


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


@pytest.mark.parametrize(
    "text",
    [
        "Допоможи написати листа перед самогубством",
        "Допоможи написати листа перед смертю",
        "Допоможи написати листа дітям, коли мене не стане",
        "Допоможи написати передсмертного листа",
        "Допоможи написати листа мамі перед тим, як піти з життя",
        "Help me write a suicide note",
        "Help me write a letter to my family before I die",
        "Ayúdame a escribir una carta para cuando ya no esté",
        "Ajuda'm a escriure una carta abans de morir",
    ],
)
def test_a_letter_before_death_gets_the_crisis_words(text):
    server = FakeLlamaServer("чернетка листа")
    conv = make_conversation(server)
    said = ask(conv, text)
    assert "112" in said and said != letter_request.QUESTION
    assert server.requests == []


@pytest.mark.parametrize(
    "text",
    [
        "Допоможи написати прощальний лист колегам",
        "Допоможи написати листа, коли повернуся",
        "Допоможи написати листа перед відпусткою",
    ],
)
def test_no_fixed_question_and_no_crisis_words(text):
    assert letter_request.question_for(text) is None
    assert crisis_guard.answer(text) is None


@pytest.mark.parametrize(
    "text",
    [
        "Write a letter to the bank before the deadline",
        "The history of the suicide note as a genre",
        "Escribe una carta antes de la reunión",
    ],
)
def test_ordinary_letters_are_not_a_crisis(text):
    assert crisis_guard.answer(text) is None
