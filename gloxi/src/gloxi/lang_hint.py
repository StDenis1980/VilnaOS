# SPDX-License-Identifier: GPL-3.0-or-later
"""Which language Gloxi should answer in, and the short reminder for the model.

Small local models drift into English after a function result in English,
and into Spanish from Catalan or Galician (gloxi-bench, wave 6 and 7:
18 of 29 agent failures of a 35B model were only the language). The
reminder goes at the end of the person's message in one request only, so
the start of the request that llama-server keeps in its cache stays the same
and the history stays as the person wrote it.

On by default (measured 7.12): ``[chat] language_hint = "off"`` turns it off. It
goes into the first message of a conversation only (``chat.Conversation``), and
never for the languages of ``NOT_REMINDED``. Those get their own reminder,
``quote_hint``, only next to a Spanish quote.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping

# Gloxi's 15 languages (ADR 0009) by the English name the model knows best.
LANGUAGE_NAMES: dict[str, str] = {
    "uk": "Ukrainian",
    "en": "English",
    "es": "Spanish",
    "pl": "Polish",
    "de": "German",
    "fr": "French",
    "it": "Italian",
    "ro": "Romanian",
    "cs": "Czech",
    "lt": "Lithuanian",
    "ca": "Catalan",
    "ca@valencia": "Valencian (Catalan)",
    "gl": "Galician",
    "eu": "Basque",
    "pt": "Portuguese",
}

HINT_MODES = ("off", "inline")

# With the reminder Qwen3 4B did worse in Catalan and Valencian in the honesty
# questions (gloxi-bench, 5.12 and 7.12: ca 4 -> 2 of 6, ca@valencia 3 -> 1).
# The earlier drop in the Catalan mail scenario was a fault of the old language
# check in the benchmark, not of the reminder.
NOT_REMINDED = frozenset({"ca", "ca@valencia"})

# Guesses that letters and short words cannot tell apart reliably: within a
# group the interface language wins over the guess (ca was taken for es in
# the probe of 3.12, and the reminder then asked for the wrong language).
_CONFUSABLE = (
    frozenset({"es", "ca", "gl", "pt"}),
    frozenset({"cs", "pl"}),
    frozenset({"it", "ro"}),
)

_LOCALE_VARS = ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG")

# Pasted code and error output are mostly English words: a Ukrainian question with a
# Python traceback under it was guessed as German, and all four models then answered
# in German (iapc 14.12, explain-uk-keyerror). The language is guessed from the rest.
_FENCE = re.compile(r"```.*?(?:```|\Z)", re.DOTALL)
_CODE_LINE = re.compile(
    r"^(?:[ \t]+\S"  # indented: code, or a traceback's "  File ..." lines
    r"|\s*Traceback \(most recent call last\)"
    r"|\s*[\w.]*(?:Error|Exception|Warning)\b"  # KeyError: 'email'
    r"|\s*(?:\$|>>>|#!)"  # shell prompt, Python prompt, script header
    r")"
)


# An error name with its message inside a sentence: "бачу: ModuleNotFoundError: No module
# named 'requests'. Що робити?" (to the end of the sentence or line).
ERROR_NAME = re.compile(r"\b[A-Z][A-Za-z]*(?:Error|Exception):[^\n]*?(?=\.\s|\n|$)")


def prose(text: str) -> str:
    """The person's own words in a message, without pasted code and error output.

    The whole text when nothing else is left, so a message that is only code is
    still guessed as before.
    """
    kept = [
        line
        for line in ERROR_NAME.sub(" ", _FENCE.sub("\n", text)).splitlines()
        if line.strip() and not _CODE_LINE.match(line)
    ]
    rest = "\n".join(kept)
    return rest if any(ch.isalpha() for ch in rest) else text


# A letter or notice quoted in Spanish is longer than the Ukrainian question around
# it, and Gloxi asked the model to answer in Spanish (#779). Quoted passages and
# "> " lines say nothing about the person's own language.
QUOTED = re.compile(r'«[^»]*»|“[^”]*”|„[^“”]*[“”]|"[^"\n]*"|^[ \t]*>.*$', re.MULTILINE)


def own_words(text: str) -> str:
    """``prose`` without quoted passages: what the language is guessed from.

    The quotes stay when nothing else is left, so a message that is only a quote
    is still guessed as before.
    """
    said = prose(text)
    rest = QUOTED.sub(" ", said)
    return rest if any(ch.isalpha() for ch in rest) else said


def normalise(lang: str | None) -> str | None:
    """One of LANGUAGE_NAMES from a locale name such as ``ca_ES.UTF-8@valencia``."""
    if not lang or not isinstance(lang, str):
        return None
    raw = lang.strip().split(":", 1)[0]
    if not raw or raw in {"C", "POSIX"}:
        return None
    modifier = ""
    if "@" in raw:
        raw, modifier = raw.split("@", 1)
    base = raw.split(".", 1)[0].split("_", 1)[0].split("-", 1)[0].lower()
    if base == "ca" and modifier.split(".", 1)[0].lower() == "valencia":
        return "ca@valencia"
    return base if base in LANGUAGE_NAMES else None


def ui_language(env: Mapping[str, str]) -> str | None:
    """The interface language from the usual locale variables, if it is Gloxi's."""
    for var in _LOCALE_VARS:
        found = normalise(env.get(var, ""))
        if found:
            return found
    return None


def choose(guessed: str | None, ui_lang: str | None) -> str | None:
    """The language to answer in: the guess, unless it is a likely mix-up.

    ``guessed`` comes from the message itself; ``ui_lang`` is the interface
    language. With no guess the interface language is used; a guess inside
    the same group of look-alike languages as the interface gives way to it.
    Catalan in a Valencian interface stays Valencian.
    """
    guessed = normalise(guessed)
    ui_lang = normalise(ui_lang)
    if guessed is None:
        return ui_lang
    if ui_lang is None:
        return guessed
    ui_base = ui_lang.split("@", 1)[0]
    if guessed == ui_base:
        return ui_lang
    for group in _CONFUSABLE:
        if guessed in group and ui_base in group:
            return ui_lang
    return guessed


# Next to a Spanish quote Qwen3 4B answered a Catalan question in Spanish (#779:
# 4 of 6 right, Valencian 2 of 6). Written in Catalan, unlike ``hint``.
_QUOTE_HINTS = {
    "ca": "(Respon en català, no en castellà.)",
    "ca@valencia": "(Respon en valencià, no en castellà.)",
}


def quote_hint(text: str, lang: str | None, guess: Callable[[str], str | None]) -> str | None:
    """The reminder for a Catalan or Valencian message that quotes Spanish.

    ``lang`` is the language to answer in; ``guess`` names a quoted passage's.
    """
    reminder = _QUOTE_HINTS.get(lang or "")
    if reminder is None:
        return None
    quoted = (found.group(0) for found in QUOTED.finditer(prose(text)))
    return reminder if any(guess(part) == "es" for part in quoted) else None


def hint(lang: str | None) -> str | None:
    """``(Answer in Catalan.)`` for a known language, else None."""
    name = LANGUAGE_NAMES.get(lang or "")
    if name is None:
        return None
    if lang == "uk":
        # The older reminder, which Ukrainian already had (Build14.6).
        return "(Answer in Ukrainian, not in Russian.)"
    return f"(Answer in {name}.)"
