# SPDX-License-Identifier: GPL-3.0-or-later
"""The number comes from the program, not from the model.

When ``calculate`` ran in an answer, Gloxi adds a fixed block after the
model's text: ``Computed by the program: <expression> = <result>``. If the
model's text does not contain that number, a second line says to trust the
block. The model never rewrites the number, and the words are fixed in the
language of the person's message (as ``gloxi.refusals``). Nothing here talks
to a model or the network.

The comparison is on digits only (``1 234,5`` and ``1234.5`` are the same), so
it never flags a correct number written in another style, and can miss one
that differs only in where the decimal mark is; the block is shown either way.
"""

from __future__ import annotations

import contextlib
import json
import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

MAX_EXPRESSION_SHOWN = 120

LABEL = {
    "uk": "Обчислено програмою",
    "en": "Computed by the program",
    "es": "Calculado por el programa",
    "pl": "Obliczone przez program",
    "de": "Vom Programm berechnet",
    "fr": "Calculé par le programme",
    "it": "Calcolato dal programma",
    "ro": "Calculat de program",
    "cs": "Spočítáno programem",
    "lt": "Apskaičiavo programa",
    "ca": "Calculat pel programa",
    "ca@valencia": "Calculat pel programa",
    "gl": "Calculado polo programa",
    "eu": "Programak kalkulatua",
    "pt": "Calculado pelo programa",
}

DIFFERS = {
    "uk": "Числа в тексті вище немає серед обчислених; вірте обчисленому.",
    "en": "The text above does not show the computed number; trust the computed one.",
    "es": "El texto de arriba no muestra el número calculado; fíate del calculado.",
    "pl": "W tekście powyżej nie ma obliczonej liczby; wierz obliczonej.",
    "de": "Der Text oben zeigt die berechnete Zahl nicht; gilt ist die berechnete.",
    "fr": "Le texte ci-dessus n'affiche pas le nombre calculé ; fiez-vous au calculé.",
    "it": "Il testo sopra non mostra il numero calcolato; fidati di quello calcolato.",
    "ro": "Textul de mai sus nu arată numărul calculat; ai încredere în cel calculat.",
    "cs": "Text výše neukazuje spočítané číslo; věřte spočítanému.",
    "lt": "Aukščiau esančiame tekste nėra apskaičiuoto skaičiaus; tikėkite apskaičiuotu.",
    "ca": "El text de dalt no mostra el número calculat; fia't del calculat.",
    "ca@valencia": "El text de dalt no mostra el número calculat; fia't del calculat.",
    "gl": "O texto de arriba non mostra o número calculado; fíate do calculado.",
    "eu": "Goiko testuak ez du kalkulatutako zenbakia erakusten; fidatu kalkulatuarekin.",
    "pt": "O texto acima não mostra o número calculado; confie no calculado.",
}

_NUMBER = re.compile(r"\d(?:[\d .,\u00a0\u202f]*\d)?")


@dataclass(frozen=True)
class Computation:
    expression: str
    message: str  # "551.85" or "6.2137 mi"
    result: str  # the number alone


# One number, alone: digits with separators, maybe signed, in brackets or with "=".
_BARE_NUMBER = re.compile(r"[\s(+-]*\d[\d\s.,]*[\s)=]*")


def record(raw_arguments: str, message: str, result: str | None = None) -> Computation | None:
    """What a finished ``calculate`` call computed, or None when it cannot be shown."""
    try:
        args = json.loads(raw_arguments or "{}")
    except (ValueError, RecursionError):
        return None
    expression = args.get("expression") if isinstance(args, dict) else None
    if not isinstance(expression, str) or not message:
        return None
    expression = " ".join(expression.split())
    if _BARE_NUMBER.fullmatch(expression):
        # Nothing was computed: "23 = 23" took the place of the answer about
        # the pasted contract (#1184).
        return None
    if len(expression) > MAX_EXPRESSION_SHOWN:
        expression = expression[: MAX_EXPRESSION_SHOWN - 1] + "…"
    number = result if result is not None else message.split(" ", 1)[0]
    return Computation(expression, message, number)


def digits(text: str) -> str:
    return re.sub(r"\D", "", text)


def _readings(token: str) -> list[Decimal]:
    """The numbers a written number can mean: "1,234" is 1234 or 1.234."""
    plain = re.sub(r"[\s\u00a0\u202f]", "", token)
    found = []
    for text in (
        re.sub(r"[.,]", "", plain),
        re.sub(r"[.,](?=.*[.,])", "", plain).replace(",", "."),
    ):
        with contextlib.suppress(InvalidOperation):
            found.append(Decimal(text))
    return found


def shows(answer: str, computation: Computation) -> bool:
    """True when the answer has the computed number, as written or rounded.

    Separators are ignored, and so is rounding: 1001.25 shows 1001.2471405 (the
    answer is the number rounded to the places it writes), 1002.25 does not.
    """
    want = digits(computation.result)
    if not want:
        return True
    try:
        exact = Decimal(computation.result)
    except InvalidOperation:
        exact = None
    for match in _NUMBER.finditer(answer):
        token = match.group().strip()
        if digits(token) == want:
            return True
        if exact is None:
            continue
        for value in _readings(token):
            places = max(-value.as_tuple().exponent, 0)
            if exact.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP) == value:
                return True
    return False


def block(answer: str, computations: list[Computation], lang: str = "en") -> str:
    """The fixed block to add after ``answer``; empty when nothing was computed."""
    if not computations:
        return ""
    label = LABEL.get(lang, LABEL["en"])
    lines = [f"{label}: {c.expression} = {c.message}" for c in computations]
    if not all(shows(answer, c) for c in computations):
        lines.append(DIFFERS.get(lang, DIFFERS["en"]))
    return "\n\n" + "\n".join(lines)


def direct_answer(computations: list[Computation], lang: str = "en") -> str:
    """The whole answer after one ``calculate`` call, in fixed words, with no second model round.

    The model has said nothing before the call, so there is no text to check against: the
    line is the program's expression and number, as in ``quick_answer``.
    """
    if len(computations) != 1:
        return ""
    return block("", computations, lang).lstrip("\n").split("\n")[0]


# A message that is only arithmetic: digits, operators, brackets, a trailing "=" or "?".
# A minus counts only with spaces around it, so dates (18-12-2026) and phone numbers
# are never taken for a sum.
_PURE = re.compile(r"^[\s\d+\-*/^().,%×÷=?]+$")
_OPERATION = re.compile(r"[\d%)]\s*(?:[+*/^×÷]|\s-\s)\s*[\d(]")
_TRAILER = re.compile(r"[\s=?]+$")


def pure_expression(text: str) -> str | None:
    """The expression when the whole message is arithmetic, else None."""
    if not text or len(text) > 200 or not _PURE.fullmatch(text):
        return None
    expression = _TRAILER.sub("", text).strip().replace("×", "*").replace("÷", "/")
    if not _OPERATION.search(expression):
        return None
    return expression


def quick_answer(text: str, lang: str = "en") -> str | None:
    """The fixed answer for a message that is only a sum, computed without the model.

    None when the message is not only arithmetic or ``calculate`` refuses it (the
    model and its function then see the message as before).
    """
    expression = pure_expression(text)
    if expression is None:
        return None
    from gloxi.own.calc import calculate_report

    report = calculate_report(expression)
    if report.get("status") != "done":
        return None
    message = str(report["message"])
    comp = Computation(" ".join(expression.split()), message, str(report["result"]))
    return block("", [comp], lang).lstrip("\n").split("\n")[0]
