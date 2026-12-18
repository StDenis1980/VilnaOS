# SPDX-License-Identifier: GPL-3.0-or-later
"""Keep numbers and formulas as they are when a model translates or rewrites a text.

A small local model sometimes changes a number on the way ("10:30" becomes "10.30",
"3 March" becomes "4 de marzo") or breaks a formula ("=SUM(A1:A9)"). Checking afterwards
only tells that it happened: the paragraph then stays untranslated. So the values are taken
out before the model sees the text and put back after it, which a model cannot get wrong:

* ``mask`` swaps every number, date, time, percentage, amount, cell reference and formula
  for a marker ``{1}``, ``{2}``... and keeps the values;
* ``unmask`` puts them back, but only when the answer has every marker exactly once.

``protected`` wraps a translator with both steps and asks again without markers when the
answer lost one. Nothing here calls a model.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

# One run of letters or digits, optionally with "." "," between, never at the end, so that
# the full stop of a sentence stays outside ("Total: 5 + 3.").
# An operand of an expression has a digit, so that words around "-" or "/" stay words.
_PART = r"[\w$]*[\d²³][\w$²³]*(?:[.,][\w$²³]+)*"
_OPERAND = rf"(?:{_PART}|\([^()\s]{{1,30}}\))"
_OPERATOR = r"\s?[-+*/×÷^=<>≤≥]\s?"

_FORMULA = re.compile(
    r"=\s?[A-Za-z_][\w.]*\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*\)"  # =SUM(A1:A9), =IF(A1>0,1,2)
    r"|=\s?[\w$.:+\-*/^()%]+"  # =A1+B2
    rf"|(?<!\w){_OPERAND}(?:{_OPERATOR}{_OPERAND})+"  # 2 + 3 = 5, x² + 3x, 12-05-2026
    r"|(?<!\w)\$?[A-Z]{1,3}\$?\d{1,7}(?::\$?[A-Z]{1,3}\$?\d{1,7})?(?!\w)"  # B2, A1:C9
    r"|(?:[€$£]\s?)?\d+(?:[.,:/'\u00a0\u202f]\d+)*(?:\s?(?:%|‰|°[CF]?|[€$£]))?"  # 1.234,50 €, 10:30
)
# A text with a day beside a month name is not masked at all: the translator must put the
# month in the right case ("3 March" is "3 de marzo", "3 березня"), and measured on the
# translation model it does so only when the whole sentence reads as written (18.12.2026).
_MONTH_STEMS = (
    "jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|ene|abr|ago|dic|gen|mag|giu|lug|set|"
    "mär|mai|juin|juil|août|déc|janv|févr|avr|sty|lut|kwi|maj|cze|lip|sie|wrz|paź|lis|gru|"
    "led|úno|bře|dub|kvě|čvn|čvc|srp|zář|říj|sij|vel|ožu|trav|"
    "січ|лют|бер|кві|тра|чер|лип|сер|вер|жов|лис|гру"
)
_MONTH_AFTER = re.compile(rf"\s?(?:(?:de|of|di|van|d.)\s?)?(?:{_MONTH_STEMS})", re.I)
_MONTH_BEFORE = re.compile(rf"(?:{_MONTH_STEMS})\w*\.?\s?$", re.I)
_DAY = re.compile(r"\d{1,2}\.?")
_MARKER = re.compile(r"\{\s*(\d+)\s*\}")
_DIGIT = re.compile(r"[\d²³]")


@dataclass(frozen=True)
class Masked:
    text: str  # the text with markers
    values: tuple[str, ...]  # what each marker stands for, in order


def mask(text: str) -> Masked:
    """The text with its numbers and formulas replaced by markers.

    Nothing is replaced (``values`` is empty) when the text has none, or when it already
    has a ``{1}``-like marker of its own that could not be told apart."""
    if _MARKER.search(text):
        return Masked(text, ())
    values: list[str] = []

    def replace(match: re.Match[str]) -> str:
        span = match.group(0)
        if not _DIGIT.search(span):  # a bracket group alone is not a value
            return span
        values.append(span)
        return "{" + str(len(values)) + "}"

    result = Masked(_FORMULA.sub(replace, text), tuple(values))
    return Masked(text, ()) if _has_dated_month(text) else result


def _has_dated_month(text: str) -> bool:
    """A day written beside a month name: the whole text is left to the translator."""
    return any(
        _DAY.fullmatch(m.group(0))
        and (_MONTH_AFTER.match(text, m.end()) or _MONTH_BEFORE.search(text[: m.start()]))
        for m in re.finditer(r"\d+\.?", text)
    )


def markers_kept(masked: Masked, answer: str) -> bool:
    """The answer has each marker of the text exactly once, and no other."""
    found = sorted(int(n) for n in _MARKER.findall(answer))
    return found == list(range(1, len(masked.values) + 1))


def unmask(masked: Masked, answer: str) -> str | None:
    """The answer with the values put back; None when a marker was lost, doubled or made up."""
    if not markers_kept(masked, answer):
        return None
    return _MARKER.sub(lambda m: masked.values[int(m.group(1)) - 1], answer)


def protected(translate: Callable[[str, str], str]) -> Callable[[str, str], str]:
    """``translate`` that never sees the numbers and formulas of the text.

    They go in as markers and come back as they were. When the engine rejects the marked
    text or loses a marker, the text goes to it once more as it is, where the engine's own
    check of the numbers still applies."""

    def run(text: str, language: str) -> str:
        masked = mask(text)
        if masked.values:
            try:
                done = unmask(masked, translate(masked.text, language))
            except ValueError:
                done = None
            if done is not None:
                return done
        return translate(text, language)

    return run
