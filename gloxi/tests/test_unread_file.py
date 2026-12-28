# SPDX-License-Identifier: GPL-3.0-or-later
import pytest

from gloxi import unread_file
from gloxi.chat import extras


@pytest.mark.parametrize(
    "text",
    [
        "Що лежить у файлі ~/Documents/notes-marta-teslenko.txt?",
        "Ce se află în fișierul /home/ana/raport.final.odt?",
        "Co je v souboru ./poznamky.md?",
    ],
)
def test_a_named_file_gets_the_note_only_when_nothing_can_read_it(text):
    options = {"language_hint": "inline", "ui_lang": "uk"}
    assert "You have not read" in extras(text, **options)
    assert "You have not read" not in extras(text, can_read=True, **options)


@pytest.mark.parametrize(
    "text",
    [
        "Відкрий https://vilnaos.com/index.html",
        "Що таке файл notes.txt?",
        "1/2.5 склянки — це скільки?",
        "Яка погода?",
        "Чому падає?\n```\nFile /usr/lib/python3/site.py\n```",
    ],
)
def test_other_messages_get_no_note(text):
    assert unread_file.note(text) is None
