# SPDX-License-Identifier: GPL-3.0-or-later
import pytest

from gloxi import reference_question


@pytest.mark.parametrize(
    "text",
    [
        "Що таке фотосинтез?",
        "хто така Леся Українка",
        "яка столиця Австралії?",
        "подивись в довіднику про Марс",
        "what is serendipity",
        "¿Quién fue Ada Lovelace?",
    ],
)
def test_questions_about_the_world_bring_the_reference(text):
    assert reference_question.asks(text)


@pytest.mark.parametrize(
    "text",
    [
        "яка погода в Києві?",
        "увімкни темну тему",
        "нагадай о 18:00 подзвонити",
        "що таке у моїй теці Завантаження",
        "what is in my documents folder",
    ],
)
def test_orders_live_data_and_own_things_do_not(text):
    assert not reference_question.asks(text)
