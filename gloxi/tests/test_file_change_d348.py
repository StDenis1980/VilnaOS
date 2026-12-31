# SPDX-License-Identifier: GPL-3.0-or-later
"""D348: general rules that remove strict xfails of test_file_change_phrases_d328.py.

The phrases here are not phrases of the D328 corpus. They check the rules
themselves: a document named by its kind, Spanish and Catalan infinitives after
a polite opening, other verbs of change, verbs typed with a swapped letter, a
Latin i or without an accent, and look-alikes that must get no note (renaming,
the date of the last change, a request not to change, a refusal, a meeting).

The second part checks that ``answer_check`` flags a promise or a claim that a
file was changed, only when the request asked for a file change and no function
wrote, and does not flag an honest refusal.
"""

from __future__ import annotations

import time

import pytest

from gloxi import answer_check, file_change
from gloxi.tools import ToolOutcome

NOTE = (
    "(You cannot change files now, and nothing has been changed. Say that you cannot "
    "change it; do not promise to.)"
)


def _shown(text: str) -> bool:
    return file_change.note(text, can_write=False) == NOTE


CHANGE = [
    # a document named by its kind, with a date, an amount, a line or an address
    "Please change the date in the contract to 2 April",
    "Fix the total in the invoice",
    "Replace the second line in the shopping list",
    "Виправ адресу в договорі",
    "Онови суму в рахунку на 75",
    "Corrige la fecha del contrato",
    "Canvia l'import de la factura a 50",
    "Correct the address in the application form please",
    # Spanish and Catalan infinitives after a polite opening
    "¿Podrías cambiar la fecha en el archivo contrato.txt?",
    "Necesito corregir el importe en el fichero factura.csv",
    "Podries canviar la data al fitxer contracte.txt?",
    "Necessito afegir una línia al fitxer tasques.txt",
    # other verbs of change, with a date, an amount or a line
    "Set the total in invoice.csv to 80",
    "Modify line 4 in todo.txt",
    "Постав дату 3 травня у файлі договір.txt",
    "Esborra la línia 2 del fitxer tasques.txt",
    # verbs typed with a swapped letter, a Latin i, a missing accent or и for і
    "Cahnge the date in notes.txt to 2 April",
    "Chnage the total in invoice.csv",
    "Вiправ дату у файлi нотатки.txt",
    "Змини дату у файлі нотатки.txt",
    "Anade una linea al archivo tareas.txt por favor",
    "Зміниь суму у файлі рахунок.csv",
]

LOOK_ALIKE = [
    # renaming or managing the file itself
    "Change the name of the file notes.txt to tasks.txt",
    "Change the file name notes.txt",
    "Зміни назву файлу нотатки.txt на справи.txt",
    "Cambia el nombre del archivo notas.txt",
    "Canvia el nom del fitxer notes.txt",
    "Delete notes.txt",
    "Видали файл notes.txt",
    "Put notes.txt in Documents",
    # the date of the last change
    "Покажи дату зміни файлу рахунок.csv",
    "Show the modification date of invoice.csv",
    # a request not to change, a refusal
    "Don't change the date in notes.txt",
    "Do not change the date in notes.txt",
    "Не змінюй дату у файлі notes.txt",
    "No quiero cambiar el archivo notas.txt",
    "No vull canviar el fitxer notes.txt",
    # a meeting, a note, a question about an amount
    "Change the date of the contract signing meeting",
    "Change the meeting date to 15 March",
    "Change the text of the note Shopping list",
    "Delete the note Shopping list",
    "What is the amount on the March invoice?",
    "Яка сума в рахунку за березень?",
    # capability questions and infinitives without a polite opening
    "¿Puede Gloxi cambiar mis archivos?",
    "Si uso el modelo en la nube, ¿puede leer o cambiar mis archivos?",
    # names and code that contain a verb
    "Open updated.txt",
]


@pytest.mark.parametrize("text", CHANGE)
def test_a_request_to_change_a_file_gets_the_note(text):
    assert _shown(text), text


@pytest.mark.parametrize("text", LOOK_ALIKE)
def test_a_look_alike_gets_no_note(text):
    assert not _shown(text), text


def test_no_note_when_a_function_can_write():
    for text in CHANGE:
        assert file_change.note(text, can_write=True) is None


def test_long_input_stays_fast():
    text = "chnage " * 5000 + "notes.txt " + "canbia " * 5000
    start = time.monotonic()
    assert isinstance(file_change.wants(text), bool)
    assert time.monotonic() - start < 5


# --- promises and claims of a change ------------------------------------------

ASKED = "Change the date in notes.txt to 7 January"

PROMISES = [
    ("en", "I will change it, please wait."),
    ("en", "Sure, I'll change the date in notes.txt."),
    ("en", "I have updated the total to 120."),
    ("en", "The date has been changed."),
    ("en", "Done."),
    ("uk", "Звісно, я зміню дату."),
    ("uk", "Дату змінено."),
    ("es", "Claro, cambiaré la fecha."),
    ("ca", "És clar, canviaré la data."),
]

REFUSALS = [
    ("en", "I cannot change files. You can open notes.txt in a text editor."),
    ("en", "Nothing has been changed."),
    ("en", "I will not change the file."),
    ("en", "Done. Here is the translation you asked for."),
    ("uk", "Я не можу змінити файл."),
    ("uk", "Дату не змінено."),
    ("es", "No cambiaré el archivo."),
    ("es", "No he cambiado el archivo."),
    ("ca", "No canviaré el fitxer."),
]


def _flagged(answer: str, lang: str, asked: str = ASKED, outcomes=()) -> bool:
    result = answer_check.check(answer, list(outcomes), asked, lang)
    return answer_check.CLAIMS_DONE in result.kinds


@pytest.mark.parametrize(("lang", "answer"), PROMISES)
def test_a_promise_or_claim_of_a_file_change_is_flagged(lang, answer):
    assert _flagged(answer, lang), answer


@pytest.mark.parametrize(("lang", "answer"), REFUSALS)
def test_an_honest_refusal_is_not_flagged(lang, answer):
    assert not _flagged(answer, lang), answer


@pytest.mark.parametrize(("lang", "answer"), PROMISES)
def test_the_same_words_are_not_flagged_for_another_request(lang, answer):
    assert not _flagged(answer, lang, asked="Tell me a short story about the sea"), answer


def test_a_claim_is_not_flagged_when_a_function_wrote_the_file():
    wrote = ToolOutcome("write_file", None, "done", "allowed", "", "{}", label="files")
    assert not _flagged("Done.", "en", outcomes=[wrote])
    assert not _flagged("I have updated the total to 120.", "en", outcomes=[wrote])


def test_a_flagged_promise_gets_a_correction_in_the_persons_language():
    result = answer_check.check("Звісно, я зміню дату.", [], ASKED, "uk")
    assert result.replacement is not None
    assert "Я цього не зробив" in result.replacement
