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
from functools import lru_cache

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


_OPEN_BRACES = "{｛"
_CLOSE_BRACES = "}｝"
_GAP = " 	  "


def _outer_braces(text: str, found: re.Match[str]) -> tuple[int, int]:
    """How many extra braces touch the marker: ``{{1}}`` has one on each side.

    Braces set off by spaces (``{ {1} }``) and fullwidth braces (``｛{1}｝``)
    count too. Only an opening brace before the marker and a closing brace after it
    can be an outer brace, so the braces of a neighbouring marker never count."""
    left, right = found.span()
    i = left
    while True:
        j = i
        while j > 0 and text[j - 1] in _GAP:
            j -= 1
        if j > 0 and text[j - 1] in _OPEN_BRACES:
            i = j - 1
        else:
            break
    k = right
    while True:
        j = k
        while j < len(text) and text[j] in _GAP:
            j += 1
        if j < len(text) and text[j] in _CLOSE_BRACES:
            k = j + 1
        else:
            break
    return left - i, k - right


def _added_braces(masked: Masked, answer: str) -> bool:
    """The answer puts extra braces around a marker that the masked text did not have."""
    original: dict[int, tuple[int, int]] | None = None
    for found in _MARKER.finditer(answer):
        left, right = _outer_braces(answer, found)
        if not left and not right:
            continue
        number = _marker_ids(found.group(0))
        if not number:
            continue
        if original is None:
            original = {}
            for m in _MARKER.finditer(masked.text):
                ids = _marker_ids(m.group(0))
                if ids:
                    original[ids[0]] = _outer_braces(masked.text, m)
        had_left, had_right = original.get(number[0], (0, 0))
        if left > had_left or right > had_right:
            return True
    return False


# A marker number longer than this cannot be one of the markers of a text, and
# Python refuses to turn more than 4300 digits into an int.
_MAX_MARKER_DIGITS = 9


def _marker_ids(answer: str) -> list[int] | None:
    """The numbers of the markers in the answer; None when one is absurdly long."""
    ids = []
    for digits in _MARKER.findall(answer):
        digits = digits.lstrip("0") or "0"
        if len(digits) > _MAX_MARKER_DIGITS:
            return None
        ids.append(int(digits))
    return ids


def markers_kept(masked: Masked, answer: str) -> bool:
    """Each marker is in the answer once, with no other markers or extra braces."""
    ids = _marker_ids(answer)
    if ids is None:
        return False
    found = sorted(ids)
    return found == list(range(1, len(masked.values) + 1)) and not _added_braces(masked, answer)


def unmask(masked: Masked, answer: str) -> str | None:
    """The answer with the values put back; None when a marker was lost, doubled or made up."""
    if not markers_kept(masked, answer):
        return None
    return _MARKER.sub(lambda m: masked.values[int(m.group(1).lstrip("0") or "0") - 1], answer)


# Digit groups of a number, in order: "10.30" and "10:30" give "10", "30"; a minus
# glued to the number (see _SIGN) stays with its first group.
_FIGURE = re.compile(rf"(?P<sign>{_SIGN})?(?P<digits>\d+)")
# Longer texts are not compared in order; the counts of numbers decide then.
_MAX_COMPARE = 20_000


def _figures_in_order(text: str) -> list[str]:
    """The digit groups of a text in order, leading zeros dropped, a group of zeros
    ("00" in "19:00") dropped, as the translation model always did, and a minus glued
    to a number kept ("-5")."""
    out: list[str] = []
    for m in _FIGURE.finditer(text):
        digits = m.group("digits")
        if digits.strip("0"):
            out.append(("-" if m.group("sign") else "") + (digits.lstrip("0") or "0"))
    return out


def _year(group: str) -> bool:
    return len(group) == 4 and group[:2] in ("19", "20")


def _day_or_month(group: str) -> bool:
    return len(group) <= 2 and 1 <= int(group) <= 31


def _dates_year_first(seq: list[str]) -> list[str]:
    """A date written day, month, year ("22.12.2026", "22/12/2026") rewritten as
    year, month, day, so that "2026-12-22" and "22.12.2026" agree."""
    out: list[str] = []
    i = 0
    while i < len(seq):
        if i + 2 < len(seq):
            d, m, y = seq[i : i + 3]
            if _day_or_month(d) and _day_or_month(m) and _year(y):
                out += [y, m, d]
                i += 3
                continue
        out.append(seq[i])
        i += 1
    return out


@lru_cache(maxsize=256)
def numbers_in_order(source: str, answer: str) -> bool:
    """Every number of the source is in the answer, as often and in the same order,
    with its sign; the answer has no other number.

    Separators may change ("10:30" and "10.30", "1.234,50" and "1,234.50", "1 234"
    and "1,234"), "19:00" may become "19", and a date may change between
    year-month-day and day-month-year. Swapped, dropped, doubled or sign-changed
    numbers are refused. When the source has markers ({1}, {2}), their order may
    change: a translation may move them, and ``unmask`` puts each value back by
    its number."""
    a, b = _figures_in_order(source), _figures_in_order(answer)
    if len(source) > _MAX_COMPARE or len(answer) > _MAX_COMPARE or _MARKER.search(source):
        return Counter(a) == Counter(b)
    return a == b or _dates_year_first(a) == _dates_year_first(b)


def _has_number(text: str) -> bool:
    return bool(_figures_in_order(text))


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
            # Asked again without markers: the engine's own check may not look at the
            # numbers (the chat model does not), so the answer is checked here. An
            # answer that changed a number or added a marker is not used; the text
            # stays as it was, with its numbers.
            retry = translate(text, language)
            if added_brace_markers(text, retry):
                return text
            # An answer without any number is left as it is: it may be a cut or
            # empty-looking answer that the checks after translation deal with.
            if _has_number(retry) and not numbers_in_order(text, retry):
                return text
            return retry
        return translate(text, language)

    return run
