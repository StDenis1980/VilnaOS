# SPDX-License-Identifier: GPL-3.0-or-later
"""D359: a folder path gets no unread-file note when the message is not about an unread file.

Stacked on D358. Two kinds of message name a path with a folder and still
should not get "(You have not read ...)":

* a request to move, rename, delete, copy or create something at that path;
* a follow-up that says Gloxi already read, summarized or showed the file.

The phrases of the D326 groups are in test_unread_file_phrases_d326.py. These
phrases are new. They also check what must keep the note: a question about
what an unread file says, even when it mentions moving or deleting, and a
how-to question such as "How do I delete ~/Downloads/old.zip?".

A follow-up that does not say the file was read ("And the end date in
~/x.pdf?") cannot be told apart from a first question by the message alone.
That needs the conversation, which `unread_file.note` does not see; such
phrases are not in this file.
"""

from __future__ import annotations

import re

import pytest

from gloxi import unread_file

NOTE = re.compile(
    r"^\(You have not read (?P<path>\S.*)\. If asked what is in it, say that you "
    r"have not read it; do not guess\.\)$"
)

MANAGE = [
    # uk
    "Перемісти ~/Документи/фото.jpg у теку ~/Зображення",
    "Видали, будь ласка, ~/Завантаження/архів.zip",
    "Перейменуй ~/нотатки/план.md на ~/нотатки/план-2027.md",
    "Скопіюй ~/Документи/резюме.pdf на флешку",
    # en
    "Please move ~/Documents/old.txt to ~/Archive",
    "Remove ~/Downloads/setup.zip",
    "Rename ~/notes/draft.md to ~/notes/final.md",
    "Copy ~/Documents/cv.pdf to the USB drive",
    # es
    "Mueve ~/Documentos/viejo.txt a ~/Archivo",
    "Borra ~/Descargas/instalador.zip",
    "Renombra ~/notas/borrador.md a ~/notas/final.md",
    # it
    "Sposta ~/Documenti/vecchio.txt in ~/Archivio",
    "Elimina ~/Scaricati/vecchio.zip",
    # ro
    "Mută ~/Documente/vechi.txt în ~/Arhiva",
    "Șterge ~/Descarcari/vechi.zip",
    # cs
    "Přesuň ~/Dokumenty/stary.txt do ~/Archiv",
    "Smaž ~/Stazene/stary.zip",
]

ALREADY_READ = [
    # uk
    "Дякую за підсумок ~/Документи/звіт.pdf, а хто його підписав?",
    "Ти вже прочитав ~/нотатки/список.md, що там першим пунктом?",
    # en
    "Thanks for reading ~/Documents/report.pdf; who signed it?",
    "You read ~/notes/list.md earlier, what was the first item?",
    "In ~/Reports/q3.odt, which you summarized, what was the revenue?",
    # es
    "Gracias por leer ~/Documentos/informe.pdf; ¿quién lo firmó?",
    # it
    "Grazie per aver letto ~/Documenti/relazione.pdf; chi l'ha firmata?",
    # ro
    "Mulțumesc că ai citit ~/Documente/raport.pdf; cine l-a semnat?",
    # cs
    "Díky za přečtení ~/Dokumenty/zprava.pdf; kdo ji podepsal?",
]

# Must keep the note.
KEEPS_THE_NOTE = [
    "Що написано у файлі ~/Документи/протокол.md?",
    "Перекажи коротко ~/звіти/річний.odt",
    "Що написано в ~/Документи/інструкція.txt про видалення файлів?",
    "What is in ~/Documents/budget-2026.csv?",
    "Summarize ~/notes/meeting.md please",
    "Please read ~/letters/offer.txt and tell me the deadline",
    "What does ~/Documents/contract.pdf say about moving out early?",
    "What is in ~/notes/todo.md? I need to rename the tasks later",
    "¿Qué dice ~/Documentos/factura.pdf?",
    "Cosa c'è in ~/Documenti/verbale.txt?",
    "Ce scrie în ~/Documente/oferta.txt?",
    "Co je v ~/Dokumenty/zapis.md?",
    # a how-to asks for help, not for the action
    "How do I delete ~/Downloads/old.zip?",
    "How do I rename ~/notes/draft.md?",
    "Як перемістити ~/Документи/фото.jpg в іншу теку?",
]


@pytest.mark.parametrize("text", MANAGE)
def test_a_request_to_manage_a_file_by_path_gets_no_note(text):
    assert unread_file.note(text) is None


@pytest.mark.parametrize("text", ALREADY_READ)
def test_a_follow_up_about_a_file_already_read_gets_no_note(text):
    assert unread_file.note(text) is None


@pytest.mark.parametrize("text", MANAGE + ALREADY_READ)
def test_extras_adds_no_note_for_them(text):
    from gloxi.chat import extras

    assert "You have not read" not in extras(text, language_hint="inline", ui_lang="uk")


@pytest.mark.parametrize("text", KEEPS_THE_NOTE)
def test_a_question_about_an_unread_file_keeps_the_note(text):
    note = unread_file.note(text)
    assert note is not None, "the unread-file note was lost"
    found = NOTE.match(note)
    assert found is not None, note
    assert found.group("path") in text
