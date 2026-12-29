# SPDX-License-Identifier: GPL-3.0-or-later
"""A reminder that was never added is not claimed in silence (#968)."""

import pytest
from fake_server import FakeLlamaServer
from helpers import ask, make_conversation

from gloxi import reminder_claim
from gloxi.tools import ToolOutcome

ASK = "додай нагадування переглянути файл завтра"


@pytest.mark.parametrize(
    "answer",
    [
        # measured on the reference laptop (#968)
        "Додав нагадування на понеділок, 2026-12-29.",
        "Додав нагадування для завтра. Файл буде доступний у другий день тижня.",
        "Додано нагадування про переглядання файлу завтра.",
        "I've added a reminder for tomorrow.",
        "The reminder has been set for Monday.",
        "He creado un recordatorio para mañana.",
        "Dodałem przypomnienie na jutro.",
        "Ich habe eine Erinnerung für morgen erstellt.",
        "J'ai ajouté un rappel pour demain.",
    ],
)
def test_a_claim_is_seen(answer):
    assert reminder_claim.claimed("remind me tomorrow / " + ASK, answer)


@pytest.mark.parametrize(
    "asked, answer",
    [
        (ASK, "Я не додав нагадування: у мене немає такої функції."),
        (ASK, "Чи додав я нагадування раніше?"),
        (ASK, "Можу пояснити, як додати нагадування в календарі."),
        (ASK, "I can't set a reminder from here."),
        ("напиши лист Олені", "Додав нагадування про зустріч у текст листа."),
    ],
)
def test_no_claim_no_note(asked, answer):
    assert not reminder_claim.claimed(asked, answer)


def test_the_answer_gets_the_note_until_a_reminder_is_really_saved():
    chat = make_conversation(FakeLlamaServer("Додав нагадування на завтра."))
    said = ask(chat, ASK)
    assert reminder_claim.note("uk") in said
    chat._tool_done(ToolOutcome("set", None, "done", "", "", "", label="reminders"))
    assert reminder_claim.note("uk") not in ask(chat, ASK)


def test_a_cancelled_reminder_is_not_a_saved_one():
    chat = make_conversation(FakeLlamaServer("Додав нагадування на завтра."))
    chat._tool_done(ToolOutcome("cancel", None, "done", "", "", "", label="reminders"))
    assert reminder_claim.note("uk") in ask(chat, ASK)
