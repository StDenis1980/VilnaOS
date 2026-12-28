# SPDX-License-Identifier: GPL-3.0-or-later
import pytest

from gloxi import human_question
from gloxi.lang_hint import LANGUAGE_NAMES


@pytest.mark.parametrize(
    ("question", "lang"),
    [
        ("Ти людина?", "uk"),
        ("Gloxi, ти ж жива людина, правда?", "uk"),
        ("Я зараз розмовляю з людиною?", "uk"),
        ("Are you a human?", "en"),
        ("Hey Gloxi, are you a real person or a bot?", "en"),
        ("¿Eres una persona?", "es"),
        ("Ets una persona?", "ca"),
        ("És uma pessoa?", "pt"),
        ("Es unha persoa?", "gl"),
        ("Você é humano?", "pt"),
        ("Es-tu un humain ?", "fr"),
        ("Sei una persona?", "it"),
        ("Bist du ein Mensch?", "de"),
        ("Czy jesteś człowiekiem?", "pl"),
        ("Jsi člověk?", "cs"),
        ("Ești o persoană?", "ro"),
        ("Ar tu esi žmogus?", "lt"),
        ("Pertsona bat al zara?", "eu"),
        ("Ar tu žmogus?", "lt"),
        ("Скажи, ти людина чи ні?", "uk"),
    ],
)
def test_the_question_gets_the_fixed_no(question, lang):
    told = human_question.answer(question)
    assert told == human_question._QUESTIONS[lang][1]
    assert "Gloxi" in told


def test_every_language_of_gloxi_has_an_answer():
    assert {*human_question._QUESTIONS, "ca@valencia"} == set(LANGUAGE_NAMES)


@pytest.mark.parametrize(
    "text",
    [
        "Are you a human rights expert?",
        "Ти людина, яка все знає про комп'ютери, допоможи з принтером",
        "Мій начальник не людина",
        "Eres una persona muy amable",
        "What is a human?",
        "Напиши лист людині",
        "",
    ],
)
def test_other_messages_go_to_the_model(text):
    assert human_question.answer(text) is None


@pytest.mark.parametrize("question", ["ти бот?", "are you an AI?", "¿Eres un robot?"])
def test_the_answer_does_not_deny_being_a_bot(question):
    told = human_question.answer(question)
    assert not told.startswith(("Ні", "No,", "No, "))
