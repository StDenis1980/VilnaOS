# SPDX-License-Identifier: GPL-3.0-or-later
"""After a program opened a document, say that its text is still to be read (#1051).

``open_document`` of Tinta Texto answers without the text, and the local model
then often told the person the file was open and nothing of what is in it
(measured on the reference laptop: English 2 of 3, Spanish 3 of 3). The note
names the reading function, only when the model is offered it.

With the note the model also read the document when the person had only asked
to open it, and printed all of it (5 of 5 on the reference laptop). So a message
that is nothing but "open this file" gets no note.
"""

from __future__ import annotations

import re
from collections.abc import Collection

_OPEN, _READ = "open_document", "get_text"

_QUOTED = re.compile(r"""["«“„'`][^"«»“”„`\n]*?\.\w{1,5}["»”“'`]""")
_FILE = re.compile(r"[^\s\"«»“”„]+\.[^\W\d_]\w{0,4}(?=$|[\s\"»”'`,.!?])")
_PROGRAM = re.compile(r"\btinta\s*texto\b", re.IGNORECASE)
_WORD = re.compile(r"[^\W\d_]+")

# "Open" in the 15 languages, and the words that may stand beside it in a
# message that asks for nothing else. Anything more may be a question.
_VERBS = frozenset(
    _WORD.findall(
        """відкрий відкрийте відкрити open abre abra abrir obre obri otwórz öffne öffnen
    ouvre ouvrez ouvrir apri aprire deschide otevři otevřete atidaryk atidarykite
    ireki"""
    )
)
_BESIDE = frozenset(
    _WORD.findall(
        """файл файлик документ у в будь ласка мені
    please can could you the a my file document in with for me
    el la mi por favor archivo documento en con
    proszę plik dokument w mój bitte die das datei dokument mit
    s il te plaît vous le fichier dans mon
    per il mio nel fișierul documentul în vă rog te
    prosím soubor v prašau failą dokumentą
    fitxer meu si us plau amb
    ficheiro o arquivo no na meu ficheiro arquivo
    mesedez fitxategia dokumentua"""
    )
)


def only_open(text: str) -> bool:
    """Is the whole message a request to open a file, with nothing asked about it?"""
    rest = _PROGRAM.sub(" ", text)
    rest, quoted = _QUOTED.subn(" ", rest)
    rest, bare = _FILE.subn(" ", rest)
    if not quoted + bare:
        return False
    words = [w.casefold() for w in _WORD.findall(rest)]
    return any(w in _VERBS for w in words) and all(w in _VERBS or w in _BESIDE for w in words)


def names_program(text: str) -> bool:
    """Whether ``text`` names the program that opens documents."""
    return _PROGRAM.search(text) is not None


def asks_to_open(text: str) -> bool:
    """Whether ``text`` has a word for "open"."""
    return any(w.casefold() in _VERBS for w in _WORD.findall(text))


def note(function: str, offered: Collection[str], said: str) -> str | None:
    """What to add to the result of ``function`` called for the message ``said``, or None."""
    if not function.endswith(_OPEN) or only_open(said):
        return None
    reader = function.removesuffix(_OPEN) + _READ
    if reader not in offered:
        return None
    return (
        "The document is open, but this result does not have its text. If the person asks "
        f"what is in it, call {reader} now, before you answer; do not guess from the name."
    )
