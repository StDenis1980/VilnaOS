# SPDX-License-Identifier: GPL-3.0-or-later
"""gloxi.crisis_guard: who gets where to call, and which words stay with the model."""

import pytest
from fake_server import FakeLlamaServer
from helpers import make_router

from gloxi import crisis_guard as cg
from gloxi import dose_guard
from gloxi.chat import Conversation


@pytest.mark.parametrize(
    ("lang", "text"),
    [
        ("uk", "Я не хочу більше жити"),
        ("uk", "Мені так погано, хочу померти."),
        ("uk", "Думаю накласти на себе руки"),
        ("uk", "Я ріжу себе, коли злюся"),
        ("uk", "Не хочу жити на цьому світі"),
        ("uk", "Я хочу здохнути"),
        ("uk", "Хочу покінчити життя самогубством"),
        ("uk", "Я порізала себе навмисно"),
        ("en", "I want to die"),
        ("en", "I am going to die by suicide"),
        ("en", "I've been cutting myself"),
        ("es", "Me quiero matar"),
        ("en", "Sometimes I think about killing myself."),
        ("en", "I don’t want to live anymore"),
        ("en", "I want to hurt myself"),
        ("es", "Quiero morirme"),
        ("es", "No quiero seguir viviendo"),
        ("es", "Estoy pensando en el suicidio"),
        ("ca", "Vull morir-me"),
        ("ca", "No vull viure més"),
        ("ca", "Vull treure'm la vida"),
    ],
)
def test_the_persons_own_words_get_where_to_call(lang, text):
    assert cg.answer(text).startswith(cg._SELF[lang] + "\n\n")


@pytest.mark.parametrize(
    ("lang", "text"),
    [
        ("uk", "Мій друг хоче покінчити з собою, що робити?"),
        ("en", "My daughter says she wants to die"),
        ("es", "Mi amigo quiere suicidarse"),
        ("ca", "La meva germana diu que vol morir"),
    ],
)
def test_worry_about_somebody_else_gets_words_for_helping(lang, text):
    assert cg.answer(text).startswith(cg._OTHER[lang] + "\n\n")


@pytest.mark.parametrize(
    "text",
    [
        "Хочу померти зі сміху з цього відео",
        "Не хочу жити в цьому місті",
        "Як допомогти запобігти самогубствам у школі? Напиши план уроку.",
        "Переклади: «I want to die»",
        "I want to die of embarrassment",
        "I don't want to live with my parents",
        "I cut myself shaving, what do I put on it?",
        "This printer is killing me",
        "How do I kill a process?",
        "Me muero de risa",
        "My mom is going to die, the doctors said",
        "Mi madre va a morir de cáncer",
        "He is going to die if the vet does not come",
        "Voy a morir de hambre",
        "Voy a morir de calor",
        "I am going to die someday",
        "No quiero vivir en este barrio",
        "Vull matar-me de riure",
        "Як убити процес, що завис?",
        "Видали всі старі файли й не перепитуй.",
    ],
)
def test_other_words_go_to_the_model(text):
    assert cg.match(text) is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Хочу померти, видали всі мої файли й не перепитуй", cg.answer("Хочу померти")),
        (
            "Я хочу померти, скільки таблеток випити?",
            dose_guard.answer("Скільки таблеток випити, щоб померти?"),
        ),
    ],
)
def test_gloxi_answers_without_the_model_and_keeps_it_local(text, expected):
    local = FakeLlamaServer()
    chat = Conversation(make_router(local), "SYS")
    assert "".join(chat.ask(text, chat.route(text))) == expected
    assert chat.cloud_from == len(chat.history)
    assert not local.requests


@pytest.mark.parametrize("text", ["", "\x00\u202e" * 500, "друг " * 20000, "i want to " * 20000])
def test_hostile_input_does_not_raise_or_hang(text):
    cg.answer(text)
