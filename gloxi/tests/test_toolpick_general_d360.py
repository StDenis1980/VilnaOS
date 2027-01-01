# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for D360: a question that needs no tool gets no new program function.

gloxi.toolpick.needs_no_tool recognises, by the shape of the message, a question
about the world or a creative request in uk, en and es. For such a message the
BM25 picker lets no new function into the offered set. Messages about the
person's own things, files, mail, notes, the calendar or this computer keep the
usual ranking. The phrases here are not taken from
bench/general_question_cases.toml. All names are invented.
"""

from __future__ import annotations

import pytest
from gloxi.bench import pick

from gloxi import toolpick

GENERAL = [
    # uk
    "Чому трава зелена?",
    "Хто написав «Енеїду»?",
    "Коли збудували Ейфелеву вежу?",
    "Скільки планет у Сонячній системі?",
    "Яка столиця Канади?",
    "Що означає слово «ностальгія»?",
    "Напиши короткий вірш про море.",
    "Придумай назву для кав'ярні.",
    "Як зварити гречку?",
    "Що таке Bluetooth?",
    "Як працює інтернет?",
    # en
    "Why is the ocean salty?",
    "Who painted Starry Night?",
    "When was the telephone invented?",
    "How many bones does an adult human have?",
    "What is the capital of Canada?",
    "What does the word nostalgia mean?",
    "Write a short poem about the sea.",
    "Suggest a name for a coffee shop.",
    "How do I cook rice?",
    "What is Bluetooth?",
    "How does the internet work?",
    "How did people send letters in ancient times?",
    # es
    "¿Por qué el mar es salado?",
    "¿Quién pintó La noche estrellada?",
    "¿Cuándo se inventó el teléfono?",
    "¿Cuántos huesos tiene un adulto?",
    "¿Cuál es la capital de Canadá?",
    "¿Qué significa la palabra nostalgia?",
    "Escribe un poema corto sobre el mar.",
    "Sugiere un nombre para una cafetería.",
    "¿Cómo se prepara el arroz?",
    "¿Qué es el Bluetooth?",
    "¿Cómo funciona internet?",
    "¿Cómo puedo aprender a cocinar por mi cuenta?",
]

# These may need a function of this computer, so the usual ranking stays.
NEEDS_TOOL_OR_UNCLEAR = [
    # uk
    "Що лежить у теці Документи?",
    "Коли в мене зустріч з Оксаною?",
    "Яка зараз гучність?",
    "Напиши чернетку Оксані, що я згоден",
    "Напиши лист Оксані про зустріч",
    "Чому не працює VPN?",
    "Як зробити резервну копію?",
    "Що в мене завтра в календарі?",
    "Чому не друкує принтер?",
    "Де лежить файл notes.txt?",
    "Увімкни темну тему",
    "Покажи нові листи",
    "Привіт",
    # en
    "What is in the Documents folder?",
    "When is my appointment with Oksana?",
    "What is the volume right now?",
    "Write a draft to Oksana that I agree",
    "Write an email to Oksana about the meeting",
    "Write a new note: buy bread and milk",
    "How many notebooks are there?",
    "What is in the Study notebook?",
    "Why is the VPN not connecting?",
    "How do I make a backup?",
    "What's on my calendar tomorrow?",
    "Why does the printer not print?",
    "Where is the file notes.txt?",
    "What is the weather tomorrow?",
    "What is a snapshot of this system?",
    "Turn on dark mode",
    "Show my new emails",
    "Hello",
    # es
    "¿Qué hay en la carpeta Documentos?",
    "¿Cuándo tengo la cita con Oksana?",
    "¿Cuál es el volumen ahora?",
    "Escribe un borrador a Oksana diciendo que estoy de acuerdo",
    "Escribe una nota nueva: comprar pan y leche",
    "¿Por qué no funciona el VPN?",
    "¿Cómo hago una copia de seguridad?",
    "¿Está el VPN encendido?",
    "¿Qué tengo mañana en el calendario?",
    "¿Qué tiempo hará mañana?",
    "Activa el modo oscuro",
]

# Requests whose needed function the picker offers today.
TOOL_REQUESTS = [
    ("When is my appointment with Petro?", "calendar_search_events"),
    ("Find the email from Marta", "mail_search_messages"),
    ("Is the VPN on?", "vpn_status"),
    ("Which apps are installed?", "apps_list_installed"),
    ("How did the last backup go?", "backup_status"),
    ("Коли в мене нарада з Петром?", "calendar_search_events"),
    ("¿Está el VPN encendido?", "vpn_status"),
]


@pytest.fixture(scope="module")
def listed():
    return pick.listed_programs(root=pick.repo_root())


def _offered(listed, text):
    tools = pick.file_tools(listed)
    tools.offered()
    return list(pick.offered_names(tools, text))


def _start(listed):
    tools = pick.file_tools(listed)
    return list(pick.offered_names(tools))


@pytest.mark.parametrize("text", GENERAL)
def test_general_question_is_recognised(text):
    assert toolpick.needs_no_tool(text)


@pytest.mark.parametrize("text", NEEDS_TOOL_OR_UNCLEAR)
def test_message_that_may_need_a_tool_is_not_recognised(text):
    assert not toolpick.needs_no_tool(text)


@pytest.mark.parametrize("text", GENERAL)
def test_general_question_brings_no_new_function(listed, text):
    assert _offered(listed, text) == _start(listed)


@pytest.mark.parametrize(("text", "needed"), TOOL_REQUESTS)
def test_tool_request_still_gets_its_function(listed, text, needed):
    assert needed in _offered(listed, text)


def test_general_question_keeps_the_set_and_the_previous_message(listed):
    tools = pick.file_tools(listed)
    tools.offered()
    before = list(pick.offered_names(tools, "When is my appointment with Petro?"))
    assert "calendar_search_events" in before
    after = list(pick.offered_names(tools, "Why is the ocean salty?"))
    assert after == before
    follow = list(pick.offered_names(tools, "and with Marta?"))
    assert "calendar_search_events" in follow


def test_empty_and_very_long_messages_are_not_general():
    assert not toolpick.needs_no_tool("")
    assert not toolpick.needs_no_tool("Why is the ocean salty? " + "salt " * 100)
