# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether a message asks about a thing in the world, for the offline reference.

The words of a program choose its functions (``data/program_words.toml``), and
"що таке фотосинтез?" names no program: on KLX (28.12.2026) the reference was
offered for 2 of 19 such questions and the model made the rest up. So the shape
of the question is matched too. A guess by words: a message about the person's
own things or about live data (weather, news, rates) is left alone.
"""

from __future__ import annotations

import re

from gloxi import general_question, live_data

_ASKS = re.compile(
    r"\b(?:що так(?:е|ий|а)|хто так(?:ий|а|і)|хто (?:був|була|винай|написа|відкри)"
    r"|(?:яка|що за) столиц|що означа|значення слова|довідник|енциклопед"
    r"|what (?:is|are|was|were) |who (?:is|was|were|invented|wrote|discovered)|what does"
    r"|capital of|encyclop"
    r"|qu[eé] (?:es|son|significa)|qui[eé]n (?:es|fue|invent)|capital de|enciclop"
    r"|co to (?:jest)?|kim (?:jest|był)|was ist|wer (?:ist|war)|qu'est-ce|qui (?:est|était)"
    r"|che cos'è|chi (?:è|era)|ce este|cine (?:este|a fost)|co je|kdo (?:je|byl)"
    r"|kas yra|kas buvo|què és|qui (?:és|va ser)|que é|quen (?:é|foi)|quem (?:é|foi)"
    r"|zer da|nor da"
    r"|де (?:знаходиться|розташован)|коли (?:заснува|заснован|народи|помер|відбу)"
    r"|розкажи(?: мені)? про |скільки \w+ (?:має|у |в )"
    r"|where is |when was |tell me about |how many \w+ (?:does|are there))"
)
_MAX = 200
# The same words ask for the clock, a sum or the person's own mail.
_ELSEWHERE = re.compile(
    r"\d\s*(?:%|[+*×÷=]|[-/]\s*\d)|\d\s*відсот|percent"
    r"|\b(?:the time|the date|today|tonight|tomorrow|email|e-mail|inbox|message|the last)\b"
    r"|\b(?:година|дата|сьогодні|завтра|листі|повідомленн|останн)"
    r"|\b(?:la hora|la fecha|hoy|mañana|correo)\b"
    r"|\b(?:файл|пошт|лист|календар|нагадуван)|\b(?:file|folder|reminder|calendar)s?\b"
)
# Beyond general_question's words: other forms of "my" and of "folder".
_OWN = re.compile(r"\b(?:мої[йм]|моєму|моєю|моїм|тец[ія]|тек[оу]ю|завантаженнях)\b")


def asks(text: str) -> bool:
    low = " ".join((text or "").lower().replace("’", "'").split())
    return bool(
        len(low) <= _MAX
        and _ASKS.search(low)
        and not general_question._OURS.search(low)
        and not _OWN.search(low)
        and not _ELSEWHERE.search(low)
        and not live_data.kind(low)
    )
