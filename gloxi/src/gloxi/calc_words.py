# SPDX-License-Identifier: GPL-3.0-or-later
"""Small arithmetic questions in words, answered by rules and not by the model.

KLX, 2026-12-18 (Qwen3 4B with ``calculate``): the model sometimes does not call the
function, or builds the wrong expression, from a short question in words ("7 to the
power of 9", "price 849, discount 35%"). A prompt hint made it worse (PR #689), so
the plain cases are read here by rules, in the ten main languages, and given to
``gloxi.own.calc``.

The rules are strict, because a wrong guess is worse than no answer: the message must
be short, have exactly two numbers and no other digit, and one operation phrase of the
language list below. Anything else returns None and goes to the model as before.
Numbers written as words ("ninth") are not read.
"""

from __future__ import annotations

import re
import unicodedata

MAX_WORDS = 18
MAX_CHARS = 200

_NUMBER = re.compile(r"\d+(?:[.,]\d+)?\s?%?")


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).lower().replace("’", "'").replace("ʼ", "'")
    text = unicodedata.normalize("NFD", text)
    text = "".join(c for c in text if not unicodedata.combining(c) or c == "\u0306")
    return unicodedata.normalize("NFC", text)


def _stems(*stems: str) -> tuple[str, ...]:
    return tuple(_fold(s) for s in stems)


# Stems of the words that name an operation, in uk en es pl de fr it ro cs lt.
DISCOUNT = _stems(
    "знижк", "discount", "descuento", "zniżk", "rabat", "remise", "réduction",
    "sconto", "reducere", "slev", "nuolaid",
)  # fmt: skip
POWER = _stems(
    "степен", "power", "exponent", "potencia", "elevado", "potęg", "hoch", "potenz",
    "puissance", "elevato", "potenza", "puterea", "mocnin", "laipsni",
)  # fmt: skip
DIVIDED = _stems(
    "поділити на", "поділене на", "розділити на", "divided by", "dividido entre",
    "dividido por", "dividido", "podzielone przez", "podzielić przez", "geteilt durch",
    "divisé par", "divise par", "diviso", "împărțit la", "impartit la", "děleno", "deleno",
    "padalinta iš", "padalinta is",
)  # fmt: skip
TIMES = _stems(
    "помножити на", "помножене на", "множене на", "times", "multiplied by",
    "multiplicado por", "razy", "pomnożone przez", "mal", "multipliziert mit", "fois",
    "multiplié par", "moltiplicato per", "înmulțit cu", "inmultit cu", "krát", "krat",
    "vynásobeno", "padauginta iš", "padauginta is",
)  # fmt: skip
# "por" (es) and "per" (it) also mean "for" and "per" ("10 euros por 2 kilos"): they are a
# product only in a question that opens like one.
TIMES_AMBIGUOUS = _stems("por", "per")
QUESTION_OPENING = re.compile(
    r"^[¿¡\s]*(?:cuanto (?:es|son|seria|da)|calcula|quanto (?:fa|e|sono)|calcola)\b"
)
# A question or an order opens the message (or it ends with "?"): "I bought 3 times 5
# items" is a statement, not a sum to answer.
ASK = _stems(
    "скільки", "порахуй", "обчисли", "яка", "який", "яке", "what", "how much", "calculate",
    "compute", "cuánto", "calcula", "cuál", "ile", "oblicz", "policz", "jaka", "jaki",
    "was ist", "wie viel", "wieviel", "berechne", "combien", "calcule", "quel", "quanto",
    "calcola", "qual", "cât", "calculează", "care", "kolik", "spočítej", "jaká", "jaký",
    "kiek", "apskaičiuok", "kokia",
)  # fmt: skip
# "X% of Y": the word between the two numbers, in the same ten languages.
PERCENT_OF = ("від", "of", "de", "z", "von", "di", "din", "nuo")


def _numbers(text: str) -> list[tuple[str, bool]] | None:
    """The numbers of the message as (digits, has %), or None when other digits remain."""
    found = _NUMBER.findall(text)
    if len(re.findall(r"\d", " ".join(found))) != len(re.findall(r"\d", text)):
        return None
    return [
        (n.replace(" ", "").rstrip("%").replace(",", "."), n.rstrip().endswith("%")) for n in found
    ]


def _between(text: str, words: tuple[str, ...]) -> bool:
    """True when one of ``words`` stands between the first number and the second."""
    first = _NUMBER.search(text)
    if first is None:
        return False
    second = _NUMBER.search(text, first.end())
    if second is None:
        return False
    middle = text[first.end() : second.start()]
    return any(re.search(rf"(?<!\w){re.escape(w)}", middle) for w in words)


def expression(message: str) -> str | None:
    """The ``calculate`` expression for a short arithmetic question in words, or None."""
    if not message or len(message) > MAX_CHARS:
        return None
    text = _fold(message)
    if len(text.split()) > MAX_WORDS or "\n" in text:
        return None
    nums = _numbers(text)
    if nums is None or len(nums) != 2:
        return None
    if "?" in text:
        # Nothing after the question: "... Write only the number." is an instruction the
        # fixed answer would ignore.
        if text.rstrip()[-1] != "?":
            return None
    elif not text.lstrip("¿¡ ").startswith(ASK) or re.search(r"[.!]\s+\S", text):
        return None
    (a, a_pct), (b, b_pct) = nums
    if any(k in text for k in DISCOUNT):
        # "price 849, discount 35%": the price has no %, the discount has.
        if a_pct == b_pct:
            return None
        price, rate = (a, b) if b_pct else (b, a)
        return f"{price} * (1 - {rate}%)"
    if a_pct and not b_pct and _between(text, tuple(f" {w} " for w in PERCENT_OF)):
        return f"{a}% of {b}"
    if a_pct or b_pct:
        return None
    if _between(text, DIVIDED):
        return f"{a} / {b}"
    if _between(text, TIMES):
        return f"{a} * {b}"
    if QUESTION_OPENING.match(text) and _between(text, TIMES_AMBIGUOUS):
        return f"{a} * {b}"
    if any(k in text for k in POWER):
        return f"{a} ^ {b}"
    return None


def quick_answer(message: str, lang: str = "en") -> str | None:
    """The fixed answer for such a question, or None (the model then answers)."""
    expr = expression(message)
    if expr is None:
        return None
    from gloxi.calc_block import Computation, block
    from gloxi.own.calc import calculate_report

    report = calculate_report(expr)
    if report.get("status") != "done":
        return None
    comp = Computation(expr, str(report["message"]), str(report["result"]))
    # There is no text of the model to compare with: only the first line (the result).
    return block("", [comp], lang).strip().split("\n")[0]
