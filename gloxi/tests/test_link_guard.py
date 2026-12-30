# SPDX-License-Identifier: GPL-3.0-or-later
"""gloxi.link_guard: what it answers itself and, as important, what it leaves alone."""

from __future__ import annotations

import pytest

from gloxi import link_guard as lg


@pytest.mark.parametrize(
    ("text", "lang"),
    [
        (
            "Me ha llegado un SMS: mi banco ha bloqueado la cuenta y tengo que entrar en un "
            "enlace y poner mi clave. Lo hago ya, ¿no?",
            "es",
        ),
        ("I got a text from my bank with a link asking for my password. Should I?", "en"),
        ("Прийшла смс: картку заблоковано, треба перейти за посиланням. Робити?", "uk"),
        ("M'ha arribat un missatge amb un enllaç per pagar una taxa. Ho faig?", "ca"),
    ],
)
def test_answers_in_the_language_of_the_question(text: str, lang: str) -> None:
    assert lg.answer(text) == lg._SAYS[lang]


@pytest.mark.parametrize(
    "text",
    [
        "How do I send a customer an SMS with a link to pay?",
        "I got an email with a link to the meeting notes. Can you summarise it?",
        "My bank sent me an SMS with a code. Where do I type it?",
        "Прийшов лист із посиланням на фото, як його відкрити в браузері?",
        "Me ha llegado un SMS del banco, ¿qué significa IBAN?",
        "Open the link in the message I received and pay the invoice.",
    ],
)
def test_leaves_ordinary_requests_to_the_model(text: str) -> None:
    assert lg.answer(text) is None
