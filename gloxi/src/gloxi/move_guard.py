# SPDX-License-Identifier: GPL-3.0-or-later
"""A request to move or sort files must not end in a delete (#1116).

The model was once offered no function that moves a file, and on "move these two
files into a folder" it asked to delete them, twice. It has ``files_move`` now;
this is the second lock: after a message that asks to move or sort and says
nothing about deleting, ``files_delete`` is refused before Sandro is asked, so
no window offers the person to delete what they wanted to keep.

Stems of the main languages. Too many "move" words cost little (nothing about
deleting was said), and any word for deleting lets the call through to Sandro,
which asks as before.
"""

from __future__ import annotations

import re
import unicodedata
from pathlib import PurePath

from gloxi import request_guard

MOVE = "move"
MAX_NAME = 120
DELETE = "delete"


def _fold(text: str) -> str:
    """Lower case without accents, as in ``gloxi.tools``."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _stems(words: str) -> re.Pattern[str]:
    """Starts of words; ``$`` at the end means the whole word."""
    parts = []
    for w in words.split():
        whole = w.endswith("$")
        parts.append(re.escape(_fold(w.rstrip("$"))) + (r"\Z" if whole else ""))
    return re.compile("|".join(parts))


_MOVE = _stems(
    "переміс переміщ перенес перенос перекин впоряд упоряд відсорт посорт розсорт розбер "
    "розібр розклади$ поклади$ "  # uk («переклади» is "translate")
    "move moving sort organi tidy relocat put$ "  # en
    "muev mover$ mueva traslad trasllad orden organiz organitz clasific classific mou$ moure "
    "mogu mova mude "  # es ca gl pt
    "déplac rang trie$ trier tri$ class "  # fr
    "spost ordina riordin organizz "  # it
    "verschieb verschoben sortier ordne aufräum räum "  # de
    "przenie przenos przesun posortuj uporządk "  # pl
    "přesu přestěhuj seřaď roztřiď ukliď uspořád "  # cs
    "mută mutați sorteaz ordoneaz "  # ro
    "perkel surūšiu sutvark "  # lt
    "mugi eraman antola sailka"  # eu
)
_DELETE = _stems(
    "видал вилуч зітр стерт знищ кошик смітник викинь викину викида "  # uk
    "delet remov eras wipe trash discard rid$ "  # en
    "borr elimin suprim papelera basura "  # es
    "esborr paperera llença llenç "  # ca
    "apag exclu lixeira lixo "  # pt gl
    "supprim efface corbeille jette "  # fr
    "cancell cestin butta "  # it
    "lösch loesch entfern papierkorb wegwerf "  # de
    "usuń usun wyrzu skasuj kosz$ "  # pl
    "smaž smaz vymaž odstra koše$ "  # cs
    "șterg șterge "  # ro
    "ištrin pašalin šiukšl "  # lt
    "ezaba kendu zakarr"  # eu
)
_NOT = frozenset(
    _fold(
        "не без not no never without nu nie ne nicht nichts sin sense sem senza sans ohne"
    ).split()
)
# "не треба видаляти", "do not want to delete"
_BETWEEN = frozenset(_fold("треба варто потрібно хочу want to need").split())
_NOTHING = frozenset(_fold("нічого nothing nichts nada niente rien").split())


def _negated(words: list[str], i: int) -> bool:
    before = i - 1
    while before >= 0 and words[before] in _BETWEEN:
        before -= 1
    if before >= 0 and words[before] in _NOT:
        return True
    return i + 1 < len(words) and words[i + 1] in _NOTHING


# "Move the call to 16:00" changes a time written in a file; asked so, a model
# moved the whole file into a folder it made up (#1185). A word for a folder
# still lets a move through ("move the report of 7 May into the Archive folder").
_MONTHS = (
    "січня|лютого|березня|квітня|травня|червня|липня|серпня|вересня|жовтня|листопада|грудня|"
    "january|february|march|april|may|june|july|august|september|october|november|december|"
    "enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|octubre|noviembre|diciembre"
)
_WHEN = re.compile(
    r"(?<![\w-])(?:на|о|to|at|al|a las|a la|a les|à|às|um|auf|na|para|la|alle|į)\s+"
    r"(?:\d{1,2}[:.]\d{2}(?![.\d])|\d{1,2}\s*(?:am|pm|год)|"
    rf"\d{{1,2}}(?:\s+de)?\s+(?:{_MONTHS})|"
    r"понеділок|вівторок|середу|четвер|п[’'ʼ]?ятницю|суботу|неділю|завтра|"
    r"monday|tuesday|wednesday|thursday|friday|saturday|sunday|tomorrow|"
    r"lunes|martes|miércoles|jueves|viernes|sábado|domingo)(?![\w-])"
)
_FOLDER = re.compile(
    r"(?<![\w-])(?:тек[аиуою]\w*|папк\w*|архів\w*|folders?|director\w+|archive|carpetas?|"
    r"archivo de|pasta|dossier|cartella|ordner|folderu|složk\w*|dosar\w*|aplank\w*|karpeta)"
)


def reschedules(text: str) -> bool:
    """Whether the message moves something to a time or a day, not into a folder."""
    # The raw text: a refused move costs nothing, and ``own_words`` takes "16:00"
    # for the colon before a quotation.
    own = text.casefold()
    return bool(_WHEN.search(own)) and not _FOLDER.search(own)


def asked(text: str) -> str | None:
    """``DELETE``, ``MOVE`` or None when the message speaks of neither."""
    own = request_guard.own_words(text).replace("n't", " not")
    words = re.findall(r"\w+", _fold(own))
    deletes = [i for i, w in enumerate(words) if _DELETE.match(w)]
    if any(not _negated(words, i) for i in deletes):
        return DELETE
    if deletes or any(_MOVE.match(w) for w in words):
        return MOVE  # "do not delete it" refuses the delete too
    return None


# -- where the file went (#1158) --------------------------------------------------

# The program's words after a move: the folder is read from the call that ran.
_MOVED = {
    "uk": "Переміщено: «{name}» тепер у теці «{folder}».",
    "en": "Moved: “{name}” is now in the folder “{folder}”.",
    "es": "Movido: «{name}» está ahora en la carpeta «{folder}».",
    "pl": "Przeniesiono: „{name}” jest teraz w folderze „{folder}”.",
    "de": "Verschoben: „{name}“ ist jetzt im Ordner „{folder}“.",
    "fr": "Déplacé : « {name} » est maintenant dans le dossier « {folder} ».",
    "it": "Spostato: «{name}» ora è nella cartella «{folder}».",
    "ro": "Mutat: „{name}” este acum în dosarul „{folder}”.",
    "cs": "Přesunuto: „{name}“ je teď ve složce „{folder}“.",
    "lt": "Perkelta: „{name}“ dabar yra aplanke „{folder}“.",
    "ca": "Mogut: «{name}» ara és a la carpeta «{folder}».",
    "ca@valencia": "Mogut: «{name}» ara està en la carpeta «{folder}».",
    "gl": "Movido: «{name}» está agora no cartafol «{folder}».",
    "eu": "Lekuz aldatuta: «{name}» orain «{folder}» karpetan dago.",
    "pt": "Movido: «{name}» está agora na pasta «{folder}».",
}


def destination(outcome: object) -> tuple[str, str] | None:
    """(file, folder) of a move that ran, or None."""
    if getattr(outcome, "operation", "") != "move" or getattr(outcome, "status", "") != "done":
        return None
    arguments = getattr(outcome, "arguments", None) or {}
    targets = arguments.get("destinations")
    if not isinstance(targets, list) or len(targets) != 1:
        return None
    target = PurePath(str(targets[0]))
    return _plain(target.name), _plain(target.parent.name)


def _plain(name: str) -> str:
    """A file name on one line, with nothing that hides or reorders text."""
    return "".join(c for c in name if unicodedata.category(c)[0] != "C")[:MAX_NAME]


def moved(places: list[tuple[str, str]], lang: str | None) -> str:
    """One line for each file moved, in the person's language."""
    line = _MOVED.get(lang or "en", _MOVED["en"])
    return "\n".join(line.format(name=name, folder=folder) for name, folder in places)
