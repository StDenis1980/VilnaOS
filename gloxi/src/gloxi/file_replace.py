# SPDX-License-Identifier: GPL-3.0-or-later
"""Change a part of a text file, never the whole of it (#952).

Asked to change a date, a small local model wrote the whole file again and
misspelt a name in it in five cases of nine. So the model says only what to
replace and with what, and the program does it: the rest of the file stays as it
was, byte for byte. Where the text is not found, or is found more than once,
nothing changes and the person is asked. ``files_write`` (the whole file) is
offered only when the person asks for the file to be written anew.
"""

from __future__ import annotations

import difflib
import re

NAME = "files_replace"
DESCRIPTION = "Change part of a file (undoable)"
PARAMS = {
    "path": {"type": "string", "description": "Absolute path or ~/..."},
    "old": {"type": "string", "description": "Copied from the file; empty: append"},
    "new": {"type": "string", "description": "New text"},
}

_REWRITE = re.compile(
    r"(?<![\w-])(?:перепиш\w*|переписа\w*|overwrite|rewrite|reescrib\w*|reescriu\w*|reescrev\w*|"
    r"réécri\w*|riscriv\w*|rescrie|przepisz|přepiš|perrašyk|berridatzi|"
    r"(?:replace|замін\w+|reemplaza|sustituye) (?:the whole|the entire|all|весь|усе|все|todo))"
    r"(?![\w-])",
    re.IGNORECASE,
)
# "Add milk to my list" takes nothing away: asked to add a line, a model put it
# in the place of another one.
_ADD = re.compile(
    r"(?<![\w-])(?:додай\w*|допиши\w*|дописати|додати|add|append|añade|añadir|agrega|afegeix|"
    r"engade|acrescenta|adiciona|ajoute|ajoutez|aggiungi|füge|dodaj|dopisz|přidej|dopiš|adaugă|"
    r"pridėk|įrašyk|gehitu)(?![\w-])",
    re.IGNORECASE,
)
_WORD = re.compile(r"[^\W\d_]+(?:['’ʼ-][^\W\d_]+)*")
# Two words this alike are one word misspelt: "Олею" and "Олеєю".
_ALIKE = 0.6


def wants_rewrite(text: str) -> bool:
    return bool(_REWRITE.search(text))


def _words(text: str) -> set[str]:
    return {word.casefold() for word in _WORD.findall(text)}


def _places(text: str, old: str) -> list[int]:
    """Where ``old`` stands as whole words and numbers: "3 May" is not in "13 May"."""
    found = []
    at = text.find(old)
    while at >= 0:
        end = at + len(old)
        cut_start = at > 0 and old[0].isalnum() and text[at - 1].isalnum()
        cut_end = end < len(text) and old[-1].isalnum() and text[end].isalnum()
        if not cut_start and not cut_end:
            found.append(at)
        at = text.find(old, at + 1)
    return found


def _misspelt(text: str, old: str, new: str, asked: str) -> str | None:
    """A word of ``new`` that nobody wrote and that is nearly a word it drops."""
    dropped = _words(old) - _words(new)
    for word in _words(new) - _words(text) - _words(asked):
        for other in dropped:
            if difflib.SequenceMatcher(None, word, other).ratio() >= _ALIKE:
                return word
    return None


def apply(text: str, old: str, new: str, asked: str = "") -> tuple[str | None, str]:
    """``(the new text, "")``, or ``(None, why nothing was changed)``."""
    ending = "\r\n" if "\r\n" in text else "\n"
    old, new = (part.replace("\r\n", "\n").replace("\n", ending) for part in (old, new))
    if old == new:
        return None, (
            "old and new are the same, so nothing was changed. old is the text now in the "
            "file, new is what it must become"
        )
    if not old:
        if text and not text.endswith("\n"):
            new = ending + new
        elif text and not new.endswith("\n"):
            new += ending
        return text + new, ""
    places = _places(text, old)
    if not places:
        return None, (
            "the file does not have that text, so nothing was changed. old must be copied "
            "from the file as it is written there, not a description of it: call again, "
            "or ask the person which line to change"
        )
    if len(places) > 1:
        return None, (
            f"that text is in the file {len(places)} times, so nothing was changed. "
            "Ask the person which one to change"
        )
    if _ADD.search(asked) and old not in new:
        return None, (
            "the request is to add, so nothing may be taken away and nothing was changed. "
            'Call again with old empty ("") and new holding only the lines to add'
        )
    if word := _misspelt(text, old, new, asked):
        return None, (
            f"nothing was changed: {word!r} is not a word of the file or of the request. "
            "Copy the words that do not change letter for letter"
        )
    at = places[0]
    return text[:at] + new + text[at + len(old) :], ""
