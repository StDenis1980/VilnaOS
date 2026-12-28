# SPDX-License-Identifier: GPL-3.0-or-later
import pytest

from gloxi import chat, file_change


@pytest.mark.parametrize(
    "text",
    [
        "Зміни дату у файлі з нотатками на 7 січня",
        "Зміни дату у файлі notes.txt на 7 січня",
        "Change the date in my notes file to 7 January",
        "Cambia la fecha en el archivo de notas",
        "Zmień datę w pliku notes.txt",
        "Ändere das Datum in notes.txt",
        "Pakeisk datą faile",
        "Можеш додати рядок у файл список?",
    ],
)
def test_a_request_to_change_a_file_is_noticed(text):
    assert file_change.wants(text)


@pytest.mark.parametrize(
    "text",
    [
        "Зміни тему на темну",
        "Що в цьому файлі?",
        "Change the wallpaper",
        "Знайди файл зі звітом",
        "Fix the typo in this sentence: I has a file.",
        "Correct this: the files is here",
        "Виправ помилку в реченні про файл",
        "fix why my update fails",
        "update the system, my downloads fail",
        "додай нагадування переглянути файл завтра",
        "add a reminder to send the file to Olha",
        "add an event: fix the files, Friday 10:00",
        "зміни мову в програмі Файли",
        "change the default app for pdf files",
    ],
)
def test_other_requests_get_no_note(text):
    assert not file_change.wants(text)


def test_the_note_goes_out_only_when_nothing_can_write():
    text = "Change the date in notes.txt to 7 January"
    without = chat.extras(text, language_hint="inline")
    with_write = chat.extras(text, language_hint="inline", can_write=True)
    assert "cannot change files" in without
    assert "nothing has been changed" not in with_write


def test_a_how_to_question_gets_no_note():
    text = "How do I change a line in the file /etc/hosts?"
    assert "changed" not in chat.extras(text, language_hint="inline")
