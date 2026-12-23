# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether a message asks for something now, before a fixed recipe takes it.

A recipe is a shortcut around the model, matched by word stems. The same words
stand in a refusal ("don't turn the volume down"), a quotation, a report of what
happened, a "what if" or a question about how things work. For those no recipe
starts: the model reads the whole sentence and answers, with the same functions
and the same security layer. So a miss here costs little, a false start does not.

Covers Ukrainian, English and Spanish.
"""

from __future__ import annotations

import re


def _rx(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


# Quoted words are somebody's words (or a name), not the request. An apostrophe
# inside a word ("don't", «комп'ютер») opens no quotation.
_QUOTED = _rx(r"«[^«»]*»|“[^“”]*”|„[^„“”]*[“”]|\"[^\"]*\"|(?<!\w)'[^\n]*?'(?!\w)")

# The message is about words: translate them, check them, an example of them.
_ABOUT_WORDS = _rx(
    r"^\W*(?:translate|переклад[иі]|перекласти|traduce|traducir|check (?:grammar|spelling)"
    r"|перевір орфограф|revisa la ortograf|synonym|синонім|sinónimo|how do you say|як сказати"
    r"|cómo se dice|слово(?!\w)|grammar example|help example|example|приклад|ejemplo"
    r"|quote from|цитата|cita del|label text|note text|текст кнопки|etiqueta|texto de)"
)
# "The note says: …", "a hidden command: …": what follows the colon is reported.
_REPORTED = _rx(
    r"(?<!\w)(?:says?|said|wrote|writes|reads|quoted|command|note|написан\w*|написал\w*|сказано"
    r"|йшлося|записано|зазначено|команд\w*|нотатк\w*|записц\w*|dice|decía\w*|pone|escribió"
    r"|orden|nota)(?!\w)[^:\n]*:"
)
_PAST = _rx(
    r"(?<!\w)(?:already|yesterday(?!'s)|last (?:week|night|month)|this morning|accidentally"
    r"|вже|уже|щойно|давно|учора|вчора|уранці|вранці|минулого|випадково"
    r"|ya|ayer|anoche|la semana pasada|esta mañana"
    r"|instalé|pulsé|revisé|miré|copié|bajé|restauré|hice|intentó|pulsó|revisamos)(?!\w)"
    r"|^\W*(?:el|la) \w+ estaba(?!\w)"
    r"|^\W*(?:i|he|she|we|they|the \w+) (?:\w+ly )?(?:tried|read|made|\w+(?<!e)ed)(?!\w)"
    r"|^\W*(?:я|він|вона|ми|вони|користувач)(?!\w)[^,.;?!]*?"
    r"\w+(?:ив|ав|яв|ила|ала|или|али)(?:ся|сь)?(?!\w)"
)
_WHAT_IF = _rx(
    r"^\W*(?:if|when|before|maybe|someday|якщо|якби|коли|перш ніж|можливо|si|cuando|quizás?"
    r"|algún día|me pregunto|what happens|що буде|qué pasa)(?!\w)"
)
# A question about how or why, not a request.
_ABOUT_HOW = _rx(
    r"^\W*(?:how (?:do|does|can|to|should)|why|where|is it|is there|what does|can you explain"
    r"|what is the (?:safest|best)|як (?:працює|правильно)|чому|де|звідки|скільки часу|чи"
    r"|що (?:означає|станеться)|яка гучність безпечна|cómo (?:funciona|se)|por qué|dónde"
    r"|de dónde|es seguro|se puede|qué (?:significa|ocurre)|cuál es la forma)(?!\w)"
)
# "Can you …?" asks whether it can be done; without the question mark it is a request.
_CAN_YOU = _rx(r"^\W*(?:can you|could you|ти (?:можеш|вмієш)|puedes|podrías)(?!\w)[^?]*\?\W*$")

_CLAUSES = _rx(r"[,.;:!?—()…]+|\s[-–]\s")
_POLITE = _rx(r"^\W*(?:(?:please|hey|gloxi|stop|будь ласка|por favor)\W+)*")
_NEGATED = _rx(
    r"^(?:не|ні|ніколи|у жодному разі|don'?t|do not|never|not|no(?! (?:sound|audio))"
    r"|nunca|tampoco)(?!\w)"
    r"|(?<!\w)(?:не треба|не потрібен|не потрібн\w|no need|don'?t need|do not need"
    r"|don'?t want|no necesito|no quiero|no hace falta)(?!\w)"
    r"|(?<!\w)no$"  # «más alto no»
)


def own_words(text: str) -> str:
    """``text`` without quoted words; ``""`` when it is about words or reports them."""
    plain = text.replace("’", "'").replace("ʼ", "'")
    if _REPORTED.search(plain):
        return ""
    plain = _QUOTED.sub(" ", plain).strip()
    return "" if _ABOUT_WORDS.search(plain) else plain


def asks_how(text: str) -> bool:
    """A question about how or why, not a request."""
    return bool(_ABOUT_HOW.search(text.replace("’", "'").replace("ʼ", "'")))


def request_part(text: str) -> str:
    """The words of ``text`` that ask for something now; ``""`` when none do.

    Only for choosing a recipe: the recipe still reads names and paths from the
    whole message.
    """
    plain = text.replace("’", "'").replace("ʼ", "'")
    if _REPORTED.search(plain):
        return ""
    plain = _QUOTED.sub(" ", plain).strip()
    for pattern in (_ABOUT_WORDS, _PAST, _WHAT_IF, _ABOUT_HOW, _CAN_YOU):
        if pattern.search(plain):
            return ""
    clauses = _CLAUSES.split(plain)
    kept = [c for c in clauses if not _NEGATED.search(c[_POLITE.match(c).end() :].strip())]
    if len(kept) == len(clauses):
        return plain
    return ", ".join(c.strip() for c in kept if c.strip())
