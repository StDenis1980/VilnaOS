# SPDX-License-Identifier: GPL-3.0-or-later
"""Keep numbers and formulas as they are when a model translates or rewrites a text.

A small local model sometimes changes a number on the way ("10:30" becomes "10.30",
"3 March" becomes "4 de marzo") or breaks a formula ("=SUM(A1:A9)"). Checking afterwards
only tells that it happened: the paragraph then stays untranslated. So the values are taken
out before the model sees the text and put back after it, which a model cannot get wrong:

* ``mask`` swaps every number, date, time, percentage, amount, cell reference and formula
  for a marker ``{1}``, ``{2}``... and keeps the values;
* ``unmask`` puts them back, but only when the answer has every marker exactly once.

The caller still checks the final text with ``translate_madlad.numbers_kept`` and, when the
answer lost a marker, asks again without markers. Nothing here calls a model.
"""

from __future__ import annotations

import re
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

    return Masked(_FORMULA.sub(replace, text), tuple(values))


def markers_kept(masked: Masked, answer: str) -> bool:
    """The answer has each marker of the text exactly once, and no other."""
    found = sorted(int(n) for n in _MARKER.findall(answer))
    return found == list(range(1, len(masked.values) + 1))


def unmask(masked: Masked, answer: str) -> str | None:
    """The answer with the values put back; None when a marker was lost, doubled or made up."""
    if not markers_kept(masked, answer):
        return None
    return _MARKER.sub(lambda m: masked.values[int(m.group(1)) - 1], answer)


_FIGURE = re.compile(r"\d+")


def figures(text: str) -> set[str]:
    """The numbers of a text as figures: "10.30" and "10:30" give the same ones, and the
    "00" of "19:00" is none."""
    return {g.lstrip("0") or "0" for g in _FIGURE.findall(text) if g.strip("0")}


def made_up(source: str, answer: str) -> list[str]:
    """The numbers of a summary that the text it summarises does not have, as written."""
    known = figures(source)
    found: list[str] = []
    for span in re.findall(r"\d+(?:[.,:/]\d+)*", answer):
        if not figures(span) <= known and span not in found:
            found.append(span)
    return found
