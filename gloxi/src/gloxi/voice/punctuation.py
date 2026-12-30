# SPDX-License-Identifier: GPL-3.0-or-later
"""Spoken punctuation in dictation: "кома", "new line", "punto".

Parakeet already writes periods, commas, question marks and capitals by
intonation. These commands are for when the person wants a mark or a new line
that it did not write. A command counts only when it is said on its own, with
a short pause before and after: the model then sets it off with punctuation.
The same word inside a phrase ("punto de vista", "a new line of products")
stays a word, so ordinary speech is never turned into marks.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

LINE, PARAGRAPH = "\n", "\n\n"

# mark -> what to say, by language. The speech model has no ca, gl or eu.
_SAID: dict[str, dict[str, str]] = {
    "uk": {
        ",": "кома",
        ".": "крапка",
        "?": "знак питання",
        "!": "знак оклику",
        ":": "двокрапка",
        ";": "крапка з комою",
        LINE: "новий рядок|з нового рядка",
        PARAGRAPH: "новий абзац",
    },
    "en": {
        ",": "comma",
        ".": "period|full stop",
        "?": "question mark",
        "!": "exclamation mark|exclamation point",
        ":": "colon",
        ";": "semicolon",
        LINE: "new line|newline",
        PARAGRAPH: "new paragraph",
    },
    "es": {
        ",": "coma",
        ".": "punto",
        "?": "signo de interrogación",
        "!": "signo de exclamación",
        ":": "dos puntos",
        ";": "punto y coma",
        LINE: "nueva línea",
        PARAGRAPH: "nuevo párrafo|punto y aparte",
    },
    "pl": {
        ",": "przecinek",
        ".": "kropka",
        "?": "znak zapytania|pytajnik",
        "!": "wykrzyknik",
        ":": "dwukropek",
        ";": "średnik",
        LINE: "nowa linia|nowy wiersz",
        PARAGRAPH: "nowy akapit",
    },
    "de": {
        ",": "komma",
        ".": "punkt",
        "?": "fragezeichen",
        "!": "ausrufezeichen",
        ":": "doppelpunkt",
        ";": "semikolon",
        LINE: "neue zeile",
        PARAGRAPH: "neuer absatz",
    },
    "fr": {
        ",": "virgule",
        ".": "point",
        "?": "point d'interrogation",
        "!": "point d'exclamation",
        ":": "deux points",
        ";": "point virgule",
        LINE: "à la ligne|nouvelle ligne",
        PARAGRAPH: "nouveau paragraphe",
    },
    "it": {
        ",": "virgola",
        ".": "punto",
        "?": "punto interrogativo|punto di domanda",
        "!": "punto esclamativo",
        ":": "due punti",
        ";": "punto e virgola",
        LINE: "nuova riga|a capo",
        PARAGRAPH: "nuovo paragrafo",
    },
    "ro": {
        ",": "virgulă",
        ".": "punct",
        "?": "semnul întrebării",
        "!": "semnul exclamării",
        ":": "două puncte",
        ";": "punct și virgulă",
        LINE: "rând nou|linie nouă",
        PARAGRAPH: "paragraf nou",
    },
    "cs": {
        ",": "čárka",
        ".": "tečka",
        "?": "otazník",
        "!": "vykřičník",
        ":": "dvojtečka",
        ";": "středník",
        LINE: "nový řádek",
        PARAGRAPH: "nový odstavec",
    },
    "lt": {
        ",": "kablelis",
        ".": "taškas",
        "?": "klaustukas",
        "!": "šauktukas",
        ":": "dvitaškis",
        ";": "kabliataškis",
        LINE: "nauja eilutė",
        PARAGRAPH: "nauja pastraipa",
    },
    "pt": {
        ",": "vírgula",
        ".": "ponto",
        "?": "ponto de interrogação",
        "!": "ponto de exclamação",
        ":": "dois pontos",
        ";": "ponto e vírgula",
        LINE: "nova linha",
        PARAGRAPH: "novo parágrafo",
    },
}

# What the model puts between clauses; "3,5" and "3.5" are not split.
_BREAK = re.compile(r"([.,;:!?…]+)(?=\s|$)")
_ENDS = ".!?…"


def _key(words: str) -> str:
    return " ".join(words.strip(" ¿¡\"'«»„“”").lower().replace("-", " ").split())


def _commands(languages: Iterable[str]) -> dict[str, str]:
    found: dict[str, str] = {}
    for lang in languages:
        for mark, said in _SAID.get(lang, {}).items():
            for phrase in said.split("|"):
                found.setdefault(_key(phrase), mark)
    return found


def _capital(text: str, upper: bool) -> str:
    for i, char in enumerate(text):
        if char.isalpha():
            return text[:i] + (char.upper() if upper else char.lower()) + text[i + 1 :]
    return text


def _lowers(words: str, languages: tuple[str, ...]) -> bool:
    """Whether a capital after a spoken comma came only from the model's period."""
    first = words.split()[0]
    # German nouns keep theirs, as do the English "I" (in Polish it means "and")
    # and abbreviations. The first language is the text's own.
    main = languages[0]
    return main != "de" and (main, first) != ("en", "I") and not first[1:2].isupper()


def apply(text: str, languages: Iterable[str]) -> str:
    """``text`` with the commands of ``languages`` turned into marks and line breaks."""
    languages = tuple(languages)
    commands = _commands(languages)
    parts = _BREAK.split(text)
    clauses = [
        (parts[i].strip(), parts[i + 1] if i + 1 < len(parts) else "")
        for i in range(0, len(parts), 2)
    ]
    if not any(_key(words) in commands for words, _mark in clauses):
        return text
    out = ""
    capital: bool | None = None  # what the next word starts with, if we decide it
    for i, (words, after) in enumerate(clauses):
        mark = commands.get(_key(words))
        # "Coma, por favor." opens with a word, not with a comma.
        if not out and mark in (",", ".", ";", ":") and any(w for w, _ in clauses[i + 1 :]):
            mark = None
        if mark in (LINE, PARAGRAPH):
            out = out.rstrip(" ,;:") + mark
            capital = True
        elif mark is not None:
            before = out.rstrip(" ,;:")
            if not (mark == "." and before.endswith(("?", "!"))):  # the model heard it
                out = before.rstrip(" " + _ENDS) + mark
            # "Привіт. Кома. Як" was one sentence: the model's period goes.
            lower = False if after and after[0] in _ENDS else None
            capital = True if mark in _ENDS else lower
            if mark in "?!" and "es" in languages:
                out = _opened(out, mark)
        elif words or after:
            if words and capital is True:
                words = _capital(words, True)
            elif words and capital is False and _lowers(words, languages):
                words = _capital(words, False)
            if words:
                capital = None
            gap = " " if out and not out.endswith("\n") else ""
            out += gap + words + after
    return out.strip(" ")


def join(current: str, text: str) -> str:
    """The input field's ``current`` text followed by the dictated ``text``."""
    current = current.rstrip(" ")
    glued = not current or current.endswith("\n") or text.startswith(("\n", *",.;:?!"))
    return current + text if glued else f"{current} {text}"


def _opened(out: str, mark: str) -> str:
    """Spanish opens a question or exclamation too: ¿ … ? and ¡ … !"""
    opening = "¿" if mark == "?" else "¡"
    start = max((out.rfind(c, 0, -1) for c in ".!?…\n"), default=-1) + 1
    sentence = out[start:]
    if opening in sentence:
        return out
    at = start + len(sentence) - len(sentence.lstrip())
    return out[:at] + opening + out[at:]
