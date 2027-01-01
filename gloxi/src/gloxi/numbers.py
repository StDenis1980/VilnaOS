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
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass

# One run of letters or digits, optionally with "." "," between, never at the end, so that
# the full stop of a sentence stays outside ("Total: 5 + 3.").
# An operand of an expression has a digit, so that words around "-" or "/" stay words.
_PART = r"[\w$]*[\d²³][\w$²³]*(?:[.,][\w$²³]+)*"
_OPERAND = rf"(?:{_PART}|\([^()\s]{{1,30}}\))"
_OPERATOR = r"\s?[-+*/×÷^=<>≤≥]\s?"
# A minus ("-" or U+2212) glued to the next number, not glued to a word, a digit or a dash
# before it: "-5", "(-5)", " -5"; not "COVID-19", "3-5", "--5".
_SIGN = r"(?<![^\W\d_]|[\d\-−‐‑–—])[-−](?=\d|[€$£]\s?\d)"
# One number: digits with ".", ",", ":", "/", an apostrophe ("'" or U+2019), a no-break or
# narrow no-break space between them.
_PLAIN = r"\d+(?:[.,:/'\u2019\u00a0\u202f]\d+)*"
# Thousands with a space or a thin space: "1 234", "12 345 678,90". Not after a digit, a
# letter or a separator, so that "1234 567" and "1.5 234" stay as they are.
_GROUPED = r"(?<![\w.,:/'\u2019\u00a0\u202f\u2009])\d{1,3}(?:[ \u2009]\d{3}(?!\d))+" + (
    # Not when another group of digits follows after a space: "1 202 555 0143" is a
    # phone number and "1 1 000" a quantity and an amount, not one number. The decimal
    # part is atomic, so it cannot give digits back to get past this check.
    r"(?:(?>[.,]\d+(?:[.,:/]\d+)*)(?![ \u00a0\u202f\u2009]\d)"
    r"|(?![.,]\d)(?![ \u00a0\u202f\u2009]\d))"
)

_FORMULA = re.compile(
    r"=\s?[A-Za-z_][\w.]*\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*\)"  # =SUM(A1:A9), =IF(A1>0,1,2)
    r"|=\s?[\w$.:+\-*/^()%]+"  # =A1+B2
    # A sign right before the first number belongs to it ("-5 + 3"), unless a word, a digit
    # or another dash is glued to it ("COVID-19", "3-5"). A "%" or permille right after the
    # last number belongs to the expression ("200 + 15%").
    rf"|(?:{_SIGN})?(?<!\w){_OPERAND}(?:{_OPERATOR}{_OPERAND})+"
    rf"(?:\s?(?:%|‰)(?!\w))?"  # 2 + 3 = 5, x² + 3x, 12-05-2026, -5 + 3, 200 + 15%
    r"|(?<!\w)\$?[A-Z]{1,3}\$?\d{1,7}(?::\$?[A-Z]{1,3}\$?\d{1,7})?(?!\w)"  # B2, A1:C9
    # Thousands written with a space (ASCII or thin U+2009) are one number only when the
    # groups have the thousands shape: 1-3 digits, then groups of exactly 3 digits.
    rf"|(?:{_SIGN})?(?:[€$£]\s?)?"
    rf"(?:{_GROUPED}|{_PLAIN})"
    r"(?:\s?(?:%|‰|°[CF]?|[€$£]))?"  # 1.234,50 €, 10:30, 1 234 567, -5, -40 °C
)
# A text with a day beside a month name is not masked at all: the translator must put the
# month in the right case ("3 March" is "3 de marzo", "3 березня"), and measured on the
# translation model it does so only when the whole sentence reads as written (18.12.2026).
_MONTH_STEMS = (
    "jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|ene|abr|ago|dic|gen|mag|giu|lug|set|"
    "mär|mai|juin|juil|août|déc|janv|févr|avr|sty|lut|kwi|maj|cze|lip|sie|wrz|paź|lis|gru|"
    "led|úno|bře|dub|kvě|čvn|čvc|srp|zář|říj|sij|vel|ožu|trav|"
    "січ|лют|бер|кві|тра|чер|лип|сер|вер|жов|лис|гру|"
    # Czech "prosince", "června", "července"; German "Oktober", "Dezember"; Lithuanian
    # month names, which are not covered by the stems above ("gruodžio" is, by "gru").
    "prosinc|červn|červenc|oktober|dezember|"
    "sausi|vasari|kovo|kovą|baland|geguž|biržel|liepos|liepą|rugpj|rugsėj|spali|lapkri"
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


# A Ukrainian ordinal ending glued to the day: "3-тє березня", "3-го березня".
_ORDINAL = re.compile(r"-(?:ше|ге|тє|те|ме|го|му|им|ім|їм|їй|ій|ої|ою|ій|ша|га|тя|та|ма|й)\b", re.I)


def _has_dated_month(text: str) -> bool:
    """A day written beside a month name: the whole text is left to the translator."""
    for m in re.finditer(r"\d+\.?", text):
        if not _DAY.fullmatch(m.group(0)):
            continue
        end = m.end()
        if ordinal := _ORDINAL.match(text, end):
            end = ordinal.end()
        # Only the last word before the day can match: searching the whole text before
        # every number took seconds for a long list of numbers.
        before = max(0, m.start() - 64)
        if _MONTH_AFTER.match(text, end) or _MONTH_BEFORE.search(text, before, m.start()):
            return True
    return False


def added_brace_markers(source: str, answer: str) -> bool:
    """The answer has a ``{5}``-like marker more often than the source had it.

    Comparing the sets of numbers cannot see this: ``{5}`` looks like the number 5 of
    the source, and ``0`` is not counted as a number by the translation model.
    """
    return bool(Counter(_MARKER.findall(answer)) - Counter(_MARKER.findall(source)))


def _outer_braces(text: str, found: re.Match[str]) -> tuple[int, int]:
    """How many extra braces touch the marker: ``{{1}}`` has one on each side."""
    left, right = found.span()
    while left > 0 and text[left - 1] == "{":
        left -= 1
    while right < len(text) and text[right] == "}":
        right += 1
    return found.start() - left, right - found.end()


def _added_braces(masked: Masked, answer: str) -> bool:
    """The answer puts extra braces around a marker that the masked text did not have."""
    original: dict[int, tuple[int, int]] | None = None
    for found in _MARKER.finditer(answer):
        left, right = _outer_braces(answer, found)
        if not left and not right:
            continue
        if original is None:
            original = {
                int(m.group(1)): _outer_braces(masked.text, m)
                for m in _MARKER.finditer(masked.text)
            }
        had_left, had_right = original.get(int(found.group(1)), (0, 0))
        if left > had_left or right > had_right:
            return True
    return False


def markers_kept(masked: Masked, answer: str) -> bool:
    """Each marker is in the answer once, with no other markers or extra braces."""
    found = sorted(int(n) for n in _MARKER.findall(answer))
    return found == list(range(1, len(masked.values) + 1)) and not _added_braces(masked, answer)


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
