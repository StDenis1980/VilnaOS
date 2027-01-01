# SPDX-License-Identifier: GPL-3.0-or-later
"""What the person asks in a message with a long pasted text (#1183, #1213).

A pasted contract or letter has the words of requests too, and some of those
make an event or a draft. A long message therefore starts no fixed scenario.
Nothing tells a letter's first line from the person's own, except the way a
person introduces a text: with ":" or a question. Only such a beginning names a
file to read, and the functions that change something are offered to the model
only when it asks for an action. Without it the model answers and does nothing.
"""

from __future__ import annotations

import re

# A shorter message is taken whole.
LONG_CHARS = 1000
# The person's introduction is no longer than this.
LINE_CHARS = 300
# "Summarise this:", "What does it say?", with or without the text on the same line.
_LEAD = re.compile(rf"[^\n]{{0,{LINE_CHARS}}}?[:?](?=\s|$)")
# Words that ask to make or change something (uk, en, es, pl). In another language
# a long message gets no such functions, and a short next message does.
_ACT = re.compile(
    r"\b(?:draft|reply|respond|send|add|create|schedule|remind|save|write|move|delete"
    r"|rename|calendar|чернетк|відповісти|відповідь|відпиши|надішли|відправ|додай"
    r"|створ|запиши|нагадай|збережи|напиши|перемісти|видали|перейменуй|календар"
    r"|change|replace|edit|fix|update|зміни|заміни|виправ|онови|cambia|reemplaza"
    r"|corrige|actualiza|zmień|zastąp|popraw|zaktualizuj"
    r"|borrador|responde|contesta|envía|envia|añade|agrega|crea|recuérda|guarda"
    r"|escribe|mueve|borra|calendario|szkic|odpowiedz|odpisz|wyślij|dodaj|utwórz"
    r"|przypomnij|zapisz|napisz|przenieś|usuń|kalendarz)",
    re.IGNORECASE,
)


def asked_part(text: str) -> str:
    """``text``, or the words of a long one that introduce what follows."""
    if len(text) <= LONG_CHARS:
        return text
    lead = _LEAD.match(text.strip())
    return lead.group() if lead else ""


def may_act(text: str) -> bool:
    """Whether the model may be offered functions that change something."""
    return len(text) <= LONG_CHARS or _ACT.search(asked_part(text)) is not None
