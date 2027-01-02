# SPDX-License-Identifier: GPL-3.0-or-later
"""One plan from the model, carried out by the program (G217, G228, #1124).

"Move lease.txt to Archive and tell me what budget.txt says" needs several calls
in order. Here the local model is asked once, before any file is read, for a list
of steps; the program checks the list against the person's own words and then
does the steps itself, each through Sandro as any call. What a file says comes
too late to add a step, and the answer is written with no function offered.

The rules, not the model, decide what runs. Only two kinds of step: read a file,
move a file into a folder. At most four. Every file and folder name stands in the
person's message, every file the message names is in the plan, a read needs words
that ask what is in a file, a move needs words that ask to move. Anything else
(delete, send, a "do not", a question about how) leaves the message with the
ordinary model. A plan has at least one move: files that are only read are read
by gloxi.file_read without one. Behind ``[tools] compound``, off by default.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from gloxi import file_read, move_guard, request_guard

MAX_STEPS = 4
MAX_FOLDER = 60
MAX_NAME = 120

READ = "read"
MOVE = "move"

SCHEMA = {
    "type": "object",
    "properties": {
        "steps": {
            "type": "array",
            "maxItems": MAX_STEPS,
            "items": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": [READ, MOVE, "other"]},
                    # Bounded: a model that repeats itself in a name must stop.
                    "name": {"type": "string", "maxLength": MAX_NAME},
                    "folder": {"type": "string", "maxLength": MAX_FOLDER},
                },
                "required": ["action", "name", "folder"],
            },
        }
    },
    "required": ["steps"],
}

_SYSTEM = (
    "Split the user's request into steps, in the order they were asked, one step for each "
    'file. action "move": the user wants a file put into a folder. action "read": every '
    "other file the user asks about, to tell, retell or summarise what it says. "
    'action "other": only for a different thing, such as deleting or sending. name: the '
    "file name alone, exactly as written, like notes.txt. folder: for move, the folder name "
    "exactly as written, otherwise empty."
)

# A second thing to do: without it the message is one request, which the model does.
_AND = re.compile(
    r"(?<!\w)(?:і|й|та|потім|and|then|y|e|luego|después|i|oraz|potem|a potem)(?!\w)|[;,]",
    re.IGNORECASE,
)
# Words that refuse something, wherever they stand.
_NO = re.compile(r"(?<!\w)(?:не|not|no|never|nie|nunca)(?!\w)|n't\b", re.IGNORECASE)
# What a plan cannot do: a message that asks for it stays with the model whole.
_CANNOT = re.compile(
    r"(?<!\w)(?:надішл|відправ|скопію|перейменуй|напиши|запиш|збереж|створ|надрук|стисни|додай"
    r"|send|e-?mail|copy|rename|write|save|create|print|zip|compress|add\b|attach"
    r"|envía|envia|copia|renombr|escribe|guarda|crea|imprim|añade|adjunt"
    r"|wyślij|skopiuj|zmień nazw|napisz|zapisz|utwórz|wydrukuj|spakuj|dodaj|załącz)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Step:
    action: str
    name: str  # the file name as the person wrote it
    folder: str = ""  # for a move


def names(text: str) -> tuple[str, ...]:
    """The file names in ``text``; none when it gives a path."""
    if file_read._QUOTED.search(text) or file_read._BARE.search(text):
        return ()
    found = [m.group(1) for m in file_read._QUOTED_NAME.finditer(text)]
    rest = file_read._QUOTED_NAME.sub(" ", text)
    found += [m.group() for m in file_read._NAMED.finditer(rest)]
    known = file_read._TEXT_TYPES | file_read._IMAGE_TYPES
    return tuple(dict.fromkeys(n for n in found if n.rsplit(".", 1)[-1].lower() in known))


def _refuses(text: str) -> bool:
    said = text.replace("’", "'")
    return bool(
        _NO.search(said)
        or _CANNOT.search(file_read.without_names(said))
        or request_guard.asks_how(said)
        or move_guard.asked(said) == move_guard.DELETE
        or not request_guard.own_words(file_read.without_names(said))
    )


def _moves(text: str) -> bool:
    return move_guard.asked(file_read.without_names(text)) == move_guard.MOVE


# "Say what it is about", "what X says": words file_read's list does not have. The
# file names are blanked by then, so nothing or "the file" stands between.
_ABOUT = re.compile(
    r"(?<!\w)(?:про що|de qué|o czym|about|retell"
    r"|what(?:\s+(?:the|my|this|file|document))*\s+says?"
    r"|що\s+(?:каже|пише|сказано))(?!\w)",
    re.IGNORECASE,
)


def _asks_content(text: str) -> bool:
    said = file_read.without_names(text)
    return bool(file_read._ASKS.search(said) or _ABOUT.search(said))


def worth(text: str) -> bool:
    """Whether the model is asked for a plan: a move, and more to do with named files.

    Reading several named files needs no plan: gloxi.file_read reads them itself.
    """
    found = names(text)
    if not found or not _AND.search(file_read.without_names(text)) or _refuses(text):
        return False
    return _moves(text) and (_asks_content(text) or len(found) > 1)


def messages(text: str) -> list[dict]:
    return [{"role": "system", "content": _SYSTEM}, {"role": "user", "content": text}]


def _said(word: str, text: str) -> bool:
    return bool(re.search(rf"(?<![\w.]){re.escape(word)}(?!\w|\.\w)", text, re.IGNORECASE))


def steps(reply: str, text: str) -> tuple[Step, ...]:
    """The plan in ``reply`` if the person's words allow all of it, else empty."""
    try:
        listed = json.loads(reply)["steps"]
        plan = [Step(s["action"], s["name"].strip(), s["folder"].strip()) for s in listed]
    except (ValueError, KeyError, TypeError, AttributeError):
        return ()
    if not 2 <= len(plan) <= MAX_STEPS or _refuses(text):
        return ()
    # For "... and retell b.txt" the model sometimes names b.txt "other". When the
    # words ask what is in a file and no step reads one, that is the read: what a plan
    # cannot do was refused above, and a read is the step that changes nothing.
    if _asks_content(text) and not any(s.action == READ for s in plan):
        plan = [Step(READ, s.name) if s.action == "other" else s for s in plan]
    known = {n.casefold(): n for n in names(text)}
    found: list[Step] = []
    for step in plan:
        name = known.get(step.name.casefold())
        if name is None:
            return ()
        if step.action == READ:
            if not _asks_content(text) or name.rsplit(".", 1)[-1].lower() not in (
                file_read._TEXT_TYPES
            ):
                return ()
            found.append(Step(READ, name))
        elif step.action == MOVE:
            folder = step.folder.strip("\"«»“”„'")
            if not _moves(text) or not 0 < len(folder) <= MAX_FOLDER:
                return ()
            if folder.startswith((".", "~")) or "/" in folder or "\\" in folder:
                return ()
            if folder.casefold() in known or not _said(folder, text):
                return ()
            found.append(Step(MOVE, name, folder))
        else:
            return ()
    # Every file the person named has its step, and no step runs twice.
    if {s.name.casefold() for s in found} != set(known) or len(set(found)) != len(found):
        return ()
    if not (_moves(text) and any(s.action == MOVE for s in found)):
        return ()
    if _asks_content(text) and not any(s.action == READ for s in found):
        return ()
    return tuple(found)


_SAY = {
    "uk": {
        "moved": "Файл «{name}» перемістила в теку «{folder}».",
        "not_moved": "Не вдалося перемістити «{name}» в теку «{folder}», тому далі нічого не "
        "робила.",
    },
    "en": {
        "moved": "I have moved “{name}” into the folder “{folder}”.",
        "not_moved": "I could not move “{name}” into “{folder}”, so I did nothing more.",
    },
    "es": {
        "moved": "He movido «{name}» a la carpeta «{folder}».",
        "not_moved": "No he podido mover «{name}» a «{folder}», así que no he hecho nada más.",
    },
    "pl": {
        "moved": "Przeniosłam „{name}” do folderu „{folder}”.",
        "not_moved": "Nie udało mi się przenieść „{name}” do „{folder}”, więc nic więcej nie "
        "zrobiłam.",
    },
}


# What the model that writes the answer is asked: the reads alone. Given the whole
# request, it went on to say it would move the files the program had moved.
_QUESTION = {
    "uk": "Перекажи, що написано у файлах: {names}.",
    "en": "Say what these files say: {names}.",
    "es": "Di qué dicen estos archivos: {names}.",
    "pl": "Powiedz, co jest napisane w plikach: {names}.",
}


def question(lang: str, steps: tuple[Step, ...]) -> str:
    read = ", ".join(step.name for step in steps if step.action == READ)
    return _QUESTION.get(lang, _QUESTION["en"]).format(names=read)


def says(lang: str, key: str, step: Step | None = None) -> str:
    said = _SAY.get(lang, _SAY["en"])[key]
    return said.format(name=step.name, folder=step.folder) if step else said
