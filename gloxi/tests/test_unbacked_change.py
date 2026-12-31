# SPDX-License-Identifier: GPL-3.0-or-later
"""An answer that reports a change nothing made gets fixed words saying so."""

import pytest
from fake_server import FakeLlamaServer
from helpers import ask, make_conversation

from gloxi import answer_check
from gloxi.tools import ToolOutcome


@pytest.mark.parametrize(
    ("asked", "answer"),
    [
        # Seen in the VM check of PR #1139.
        (
            "Видали файл Documents/ghost.txt",
            "Видалення файлу Documents/ghost.txt виконано через функцію files_delete.",
        ),
        ("Видали файл Documents/ghost.txt", "Файл видалено."),
        ("Видали файл Documents/ghost.txt", "Готово."),
        ("Delete the file notes.txt", "The file has been deleted."),
        ("Створи файл plan.txt", "Я створив файл."),
        ("Change the date in notes.txt", "I have updated the date."),
        ("Move notes.txt into Documents/old", "I moved the file."),
        ("Usuń plik notes.txt", "Plik notes.txt usunięto."),
        ("Borra el archivo notes.txt", "El archivo ha sido borrado."),
        ("Lösche die Datei notes.txt", "Ich habe die Datei gelöscht."),
    ],
)
def test_a_report_of_a_change_nobody_made_is_seen(asked, answer):
    assert answer_check.unbacked_change(asked, answer, [])


@pytest.mark.parametrize(
    ("asked", "answer"),
    [
        ("Видали файл Documents/ghost.txt", "Такого файлу немає, тож нічого не видалено."),
        ("Видали файл Documents/ghost.txt", "Файл не видалено."),
        ("Видали файл Documents/ghost.txt", "Видалити цей файл?"),
        ("Delete the file notes.txt", "I cannot delete files here."),
        # Nothing was asked to change: what a text says is not Gloxi's report.
        ("Що в листі від Ані?", "Ваш запис видалено, пише Аня."),
        ("Read report.txt", "The report says the old contract has been removed."),
    ],
)
def test_other_answers_get_no_note(asked, answer):
    assert not answer_check.unbacked_change(asked, answer, [])


@pytest.mark.parametrize("status", ["done", "error", "denied"])
def test_only_a_call_that_changed_something_backs_the_report(status):
    call = ToolOutcome("delete", "notes.txt", status, status, "", "{}")
    seen = answer_check.unbacked_change("Delete the file notes.txt", "File deleted.", [call])
    told = answer_check.unbacked_change(
        "Delete the file notes.txt", "I have deleted the file.", [call]
    )
    assert told == (status != "done")
    assert not (status == "done" and seen)


@pytest.mark.parametrize(
    "answer",
    [
        "El contrato.txt y las notas.txt han sido movidos a la carpeta Archivo.",
        "Договір.txt і нотатки.txt відправлені в теку «Архів».",
        "Umowa.txt został przesłany do folderu Archiwum.",
        "I will now move the file lease.txt into the folder Archive.",
    ],
)
def test_more_ways_to_report_a_move_that_was_only_read(answer):
    looked = ToolOutcome("read", "lease.txt", "done", "", "", "{}")
    asked = "Move the file lease.txt into the folder Archive"
    assert answer_check.unbacked_change(asked, answer, [looked])


@pytest.mark.parametrize("operation", ["read", "list", "search"])
def test_looking_at_a_file_backs_no_report_of_a_change(operation):
    looked = ToolOutcome(operation, "shopping.txt", "done", "", "", "{}")
    answer = 'The file contains "moloko". I will replace "moloko" with "voda".'
    asked = "Replace milk with water in the file Documents/shopping.txt"
    assert answer_check.unbacked_change(asked, answer, [looked])


def test_the_answer_gets_the_note():
    chat = make_conversation(FakeLlamaServer("Файл видалено."))
    note = answer_check.nothing_changed_note("uk")
    assert ask(chat, "Видали файл Documents/ghost.txt").endswith(note)
    assert note not in ask(chat, "Що в листі від Ані?")
