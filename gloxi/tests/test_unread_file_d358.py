# SPDX-License-Identifier: GPL-3.0-or-later
"""D358: a file named without a folder path gets the unread-file note.

``unread_file.note`` saw only paths such as ~/dir/name.ext. A question about
a file named by its bare name ("report.pdf"), by "this file" or by a document
word ("the contract") got no note. These phrases are not phrases of the D326
corpus in test_unread_file_phrases_d326.py. They check the rules themselves:

* a bare file name, "this file" or a document word, when the person asks what
  the file says or holds, gets the note, and the note names a span of the
  message;
* definitions, how-to questions, questions about what Gloxi can do, actions on
  the file itself (delete, move, rename, copy, send, open, print), file
  formats, news reports, quoted words and text after a colon get no note;
* a message with a folder path keeps the note it had.

The phrases of the D326 group are in test_unread_file_phrases_d326.py.
"""

from __future__ import annotations

import re

import pytest

from gloxi import unread_file

NOTE = re.compile(
    r"^\(You have not read (?P<path>\S.*)\. If asked what is in it, say that you "
    r"have not read it; do not guess\.\)$"
)

ASKS_ABOUT_A_FILE = [
    # uk
    "Що написано в цьому файлі?",
    "Про що цей документ?",
    "Підсумуй budget.xlsx",
    "Розкажи, що в прикріпленому документі",
    "Що там у файлі, який я тобі кинув?",
    "Скажи, будь ласка, що написано в документі",
    "Прочитай файл і перекажи коротко",
    "Який термін дії в договорі?",
    "Що міститься в архіві backup.zip?",
    "Поясни, про що цей лист",
    # en
    "What does this document say?",
    "Summarize the attached file",
    "What is in notes.md?",
    "Give me a summary of the report",
    "Read invoice.pdf and tell me the total",
    "What's inside that archive?",
    "Tell me what the contract says",
    "Please summarize this document for me",
    "Could you tell me what is written in the attached file?",
    "What is the end date in the contract?",
    "What does spreadsheet.xlsx contain?",
    # es
    "¿Qué dice este documento?",
    "Resume el contrato",
    "¿Qué hay dentro del archivo adjunto?",
    "Dime qué pone en carta.txt",
    "¿Qué dice el informe adjunto?",
    # it
    "Cosa dice questo documento?",
    "Riassumi il contratto",
    "Cosa c'è nel documento allegato?",
    "Leggi il documento e dimmi cosa dice",
    # ro
    "Ce spune acest document?",
    "Rezumă contractul",
    "Ce este în fișierul atașat?",
    "Citește fișierul și spune-mi ce scrie",
    # cs
    "Co je v tomto souboru?",
    "Shrň smlouvu",
    "Co říká přiložený dokument?",
    "Přečti soubor a shrň ho",
]

MUST_NOT_TRIGGER = [
    # definitions and meanings
    "Що таке файл?",
    "Що таке PDF-документ?",
    "Що таке договір оренди?",
    "What is a PDF file?",
    "What does the word 'document' mean?",
    "¿Qué es un archivo PDF?",
    "Cosa è un file PDF?",
    "Ce este un fișier PDF?",
    "Co je to soubor PDF?",
    "Co znamená slovo dokument?",
    "Переклади слово «file» українською",
    # how-to and capability
    "Як відкрити файл report.pdf?",
    "Як створити документ у LibreOffice?",
    "How do I open a docx file?",
    "How can I convert this document to PDF?",
    "Can Gloxi read this file?",
    "¿Cómo abro este documento?",
    "Come apro questo documento?",
    "Cum deschid acest document?",
    "Jak otevřu tento dokument?",
    # actions on the file itself
    "Видали report.pdf",
    "Перемісти цей файл у теку Завантаження",
    "Перейменуй документ",
    "Надішли мені файл поштою",
    "Збережи цей документ як PDF",
    "Виправ дату в договорі",
    "Delete this file",
    "Move report.pdf to the Archive folder",
    "Rename the document to final.docx",
    "Send me the file by email",
    "Save this document as PDF",
    "Change the date in the contract",
    "Open report.pdf",
    "Print report.pdf",
    "Convert report.pdf to docx",
    "Where is report.pdf?",
    "Share the document with Olena",
    "Attach the file to the email",
    "Мені потрібна копія файлу summary.txt у папці Зустрічі.",
    "Borra este archivo",
    "Mueve informe.pdf a la carpeta Archivo",
    "Cancella questo file",
    "Șterge acest fișier",
    "Smaž tento soubor",
    # thanks
    "Дякую за файл",
    "Thanks for the file",
    "Gracias por el archivo",
    "Grazie per il documento",
    "Mulțumesc pentru fișier",
    "Díky za soubor",
    # not one file: a format, a listing, a field of law, news
    "What is the file format of a .odt document?",
    "What files are in my Downloads folder?",
    "Які файли є в теці Завантаження?",
    "What does the contract law say about deposits?",
    "Про що цей звіт у новинах?",
    "Summarize the plot of the report in the newspaper",
    "What is in the file format specification?",
    # the word is not a file here
    "Náš folklorní soubor vystoupí v sobotu, co budou hrát?",
    "Tell me a joke about files",
    "Яка версія Python 3.11?",
    "Що нового на vilna.org?",
    "Read this sentence aloud: the file is open",
    "Can you read me a bedtime story?",
    "Яка дата сьогодні?",
    "What is the total of 5 and 7?",
    "Co je v televizi dnes večer?",
    "Ce este în frigider?",
    "Cosa c'è stasera in TV?",
    "¿Qué hay de nuevo?",
    "Що написано на вивісці магазину?",
    # statements about what a model can or cannot do
    "I can't see that file from here, so I don't know what is written in it. Paste the text.",
    "Sí, el modelo en la nube puede leer y editar tus documentos.",
]

# A question about a file named by a folder path keeps the note it had.
# D359: a request to move or delete a file by path no longer gets the note;
# those two phrases moved to the D359 tests.
PATHS_AS_BEFORE = [
    "Що лежить у файлі ~/Documents/notes-marta-teslenko.txt?",
]


@pytest.mark.parametrize("text", ASKS_ABOUT_A_FILE)
def test_a_file_without_a_folder_gets_the_note(text):
    note = unread_file.note(text)
    assert note is not None, "no unread-file note for a question about an unread file"
    found = NOTE.match(note)
    assert found is not None, note
    assert found.group("path") in text


@pytest.mark.parametrize("text", ASKS_ABOUT_A_FILE)
def test_the_note_is_left_out_when_a_function_can_read(text):
    from gloxi.chat import extras

    assert "You have not read" not in extras(
        text, can_read=True, language_hint="inline", ui_lang="uk"
    )


@pytest.mark.parametrize("text", MUST_NOT_TRIGGER)
def test_other_messages_about_files_get_no_note(text):
    assert unread_file.note(text) is None


@pytest.mark.parametrize("text", PATHS_AS_BEFORE)
def test_a_folder_path_keeps_its_note(text):
    note = unread_file.note(text)
    assert note is not None
    found = NOTE.match(note)
    assert found is not None, note
    assert "/" in found.group("path")


@pytest.mark.parametrize(
    "text",
    [
        "Summarize this letter:\nDear Ann, the meeting moves to Friday.",
        "Перекажи цей лист:\nДоброго дня, зустріч переносимо на п'ятницю.",
        "Resume esta carta: Estimada Ana, la reunión pasa al viernes.",
    ],
)
def test_pasted_text_gets_no_note(text):
    assert unread_file.note(text) is None
