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
    # Only the breve of Cyrillic й stays; the Romanian ă and the like lose theirs.
    kept: list[str] = []
    for c in text:
        if not unicodedata.combining(c) or (c == "\u0306" and kept[-1:] in (["и"], ["у"])):
            kept.append(c)
    text = "".join(kept)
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
# The exponent written as a word: ordinals ("ninth") and cardinals ("nine") in the ten
# languages, as stems of the folded word. A stem of four letters or more matches the start
# of a word (endings differ by case and gender); a shorter one must be the whole word.
# Written from the grammar of each language and to be checked by native speakers.
EXPONENT_WORDS: dict[int, tuple[str, ...]] = {
    2: (  # second, two
        "друг", "два", "дві", "second", "two", "segund", "dos", "drug", "dwa", "dwu", "zweit",
        "zwei", "deux", "deuxi", "second", "due", "doua", "doi", "druh", "dve", "dva", "antr",
        "du", "dwoch", "dwoj", "dviej", "двох",
    ),
    3: (
        "трет", "три", "third", "three", "tercer", "tres", "trzec", "trzy", "dritt", "drei",
        "trois", "troisi", "terz", "tre", "treia", "trei", "treti", "tri", "trec", "trys",
    ),
    4: (
        "четверт", "чотир", "fourth", "four", "cuart", "cuatro", "czwart", "cztery", "viert",
        "vier", "quatr", "quart", "quattro", "patra", "patru", "ctvrt", "ctyri", "ketvirt",
        "keturi",
    ),
    5: (
        "п'ят", "fifth", "five", "quint", "cinco", "piat", "piec", "funft", "funf", "cinq",
        "cinque", "cinc", "pat", "pet", "penkt", "penki",
    ),
    6: (
        "шост", "шіст", "sixth", "six", "sext", "seis", "szost", "szesc", "sechst", "sechs",
        "sixi", "sest", "sei", "sas", "sasea", "sesi",
    ),
    7: (
        "сьом", "сім", "seventh", "seven", "septim", "siete", "siodm", "siedem", "siebt",
        "sieben", "sept", "settim", "sette", "sapt", "saptea", "sedm", "septint", "septyn",
    ),
    8: (
        "восьм", "вісім", "eighth", "eight", "octav", "ocho", "osm", "acht", "huit", "ottav",
        "otto", "opt", "opta", "astunt", "astuon",
    ),
    9: (
        "дев'ят", "дев'ять", "ninth", "nine", "noven", "nueve", "dziewiat", "dziewiec",
        "neunt", "neun", "neuv", "neuf", "nona", "nove", "nou", "noua", "devat", "devet", "devint",
        "devyn",
    ),
    10: (
        "десят", "десять", "tenth", "ten", "decim", "diez", "dziesiat", "dziesiec", "zehnt",
        "zehn", "dixi", "dix", "dieci", "zec", "zecea", "desat", "deset", "desimt",
    ),
}  # fmt: skip
# Czech says "7 na devátou" with no word for power: "na" and the accusative ordinal.
CZECH_NA = {
    f"na {_fold(w)}": n
    for w, n in (
        ("druhou", 2), ("třetí", 3), ("čtvrtou", 4), ("pátou", 5), ("šestou", 6),
        ("sedmou", 7), ("osmou", 8), ("devátou", 9), ("desátou", 10),
    )
}  # fmt: skip
# One number and a word for "squared" / "cubed": 7 squared, 7 al cubo, 7 у кубі.
SQUARE = _stems(
    "squared", "у квадрат", "в квадрат", "al cuadrado", "do kwadrat", "zum quadrat",
    "im quadrat", "au carre", "al quadrato", "la patrat", "na druhou", "kvadrat",
)  # fmt: skip
CUBE = _stems(
    "cubed", "у кубі", "в кубі", "al cubo", "do szescian", "zur dritten", "au cube",
    "la cub", "kub",
)  # fmt: skip

# "por" (es) and "per" (it) also mean "for" and "per" ("10 euros por 2 kilos"): they are a
# product only in a question that opens like one.
TIMES_AMBIGUOUS = _stems("por", "per", "ori")
QUESTION_OPENING = re.compile(
    r"^[¿¡\s]*(?:cuanto (?:es|son|seria|da)|calcula|quanto (?:fa|e|sono)|calcola"
    r"|cat (?:este|face|fac))\b"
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
# "Round 3.14159 to two decimal places": the order and the word for decimal places.
ROUND = _stems(
    "округл", "round", "redonde", "zaokr", "runde", "arrondi", "arrotonda", "rotunj",
    "zaokrouhl", "apvalin", "suapvalin",
)  # fmt: skip
PLACES = _stems(
    "знак", "decimal", "place", "miejsc", "nachkomma", "zecimal", "desetin", "skaitmen",
    "kablel", "cifr",
)  # fmt: skip
# "Increase 250 by 18%", "Decrease 250 by 18%": the order opens the message.
INCREASE = _stems(
    "збільш", "підвищ", "increase", "raise", "aumenta", "incrementa", "zwiększ", "podnieś",
    "erhöh", "augmente", "mărește", "zvyš", "padidink",
)  # fmt: skip
DECREASE = _stems(
    "зменш", "зниж", "decrease", "reduce", "disminuye", "reduce", "zmniejsz", "obniż",
    "verringer", "senke", "reduzier", "diminue", "réduis", "diminuisci", "riduci", "micșorează",
    "scade", "sniž", "zmenši", "sumažink",
)  # fmt: skip
ASK = ASK + ROUND + INCREASE + DECREASE
# "What percent is 45 of 180?": the cue, and "of" between the part and the whole.
SHARE = _stems(
    "відсотк", "percent", "porcentaj", "procent", "prozent", "pourcentage", "percentuale",
)  # fmt: skip
SHARE_OF = _stems("від", "of", "de", "z", "von", "di", "din", "nuo", "sur", "su", "ze", "iš")
# A cube or higher root is not a square root; the model answers those.
SQUARE_WORD = _stems(
    "square", "квадрат", "cuadrad", "kwadrat", "quadrat", "carre", "patrat", "pătrat", "kvadrat",
)  # fmt: skip
NOT_SQUARE_ROOT = _stems("cub", "kub", "куб", "cubique", "cubica", "dritte")
# "X% of Y": the word between the two numbers, in the same ten languages.
PERCENT_OF = ("від", "of", "de", "z", "von", "di", "din", "nuo")


_TOKEN = re.compile(r"[^\W\d_]+(?:'[^\W\d_]+)*")
_STEM_VALUE: dict[str, int] = {}
for _value, _words in EXPONENT_WORDS.items():
    for _word in _words:
        _STEM_VALUE.setdefault(_fold(_word), _value)


def _exponent_word(text: str) -> int | None:
    """The one exponent written as a word in ``text``, or None (none, or two different)."""
    found: set[int] = set()
    for token in _TOKEN.findall(text):
        best = None
        for stem, value in _STEM_VALUE.items():
            hit = token == stem or (len(stem) >= 4 and token.startswith(stem))
            if hit and (best is None or len(stem) > len(best[0])):
                best = (stem, value)
        if best is not None:
            found.add(best[1])
    return found.pop() if len(found) == 1 else None


def _numbers(text: str) -> list[tuple[str, bool]] | None:
    """The numbers of the message as (digits, has %), or None when other digits remain."""
    found = _NUMBER.findall(text)
    if len(re.findall(r"\d", " ".join(found))) != len(re.findall(r"\d", text)):
        return None
    return [
        (n.replace(" ", "").rstrip("%").replace(",", "."), n.rstrip().endswith("%")) for n in found
    ]


def _word_numbers() -> dict[str, int]:
    from gloxi.calc_numwords import _RAW

    found: dict[str, int] = {}
    for value, word in _RAW:
        key = _fold(word)
        if found.setdefault(key, value) != value:
            raise ValueError(f"{word!r} names two numbers")
    return found


WORD_NUMBERS = _word_numbers()


def _digits_for_words(text: str) -> str | None:
    """``text`` with one-word numbers as digits, or None for a number of several words."""
    out: list[str] = []
    pos = 0
    previous_end = -1
    for token in _TOKEN.finditer(text):
        value = WORD_NUMBERS.get(token.group())
        if value is None:
            continue
        if previous_end >= 0 and re.fullmatch(r"[\s-]*", text[previous_end : token.start()]):
            return None  # "twenty five": two numbers side by side are one number
        out.append(text[pos : token.start()])
        out.append(str(value))
        pos = previous_end = token.end()
    out.append(text[pos:])
    return "".join(out)


def _percent_word_after_first(text: str) -> bool:
    """ "10 percent of 200": the word for percent right after the first number."""
    first = _NUMBER.search(text)
    return bool(first) and text[first.end() :].lstrip().startswith(SHARE)


def _share_cue_before_first(text: str) -> bool:
    """ "What percent is 45 of 180?": the cue stands before the first number."""
    first = _NUMBER.search(text)
    return bool(first) and any(k in text[: first.start()] for k in SHARE)


def _before_is_of(text: str) -> bool:
    """True for "percent of 180 is 45": an "of" stands before the first number.

    "is" does not count: folded, it is also the Lithuanian "iš".
    """
    first = _NUMBER.search(text)
    words = text[: first.start()].split() if first else []
    return bool(words) and words[-1] in SHARE_OF and words[-1] != "is"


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


# "square root of 144" is not "144 squared": the model (with sqrt) answers these.
ROOT = (
    "root",
    "radacin",
    "racine",
    "wurzel",
    "radice",
    "radacin",
    "pierwiast",
    "korin",
    "корін",
    "корен",
    "odmocnin",
    "sakn",
    "šakn",
    "arrel",
    "raiz",
    "erro",
    "arrel",
    "radic",
)


def _places(text: str) -> int | None:
    """The number of decimal places written as a word ("two decimal places")."""
    words = [w for w in _TOKEN.findall(text) if not any(w.startswith(k) for k in PLACES + ROUND)]
    return _exponent_word(" ".join(words))


def _is_square_root(text: str) -> bool:
    if any(k in text for k in NOT_SQUARE_ROOT):
        return False
    if any(k in text for k in SQUARE_WORD):
        return True  # "rădăcina pătrată": "patra" in it is not the number four
    return _exponent_word(text) in (None, 2)


def _single_number(text: str, base: str) -> str | None:
    """One number and a power in words: "7 to the ninth power", "7 squared"."""
    if any(k in text for k in ROOT):
        return f"sqrt({base})" if _is_square_root(text) else None
    if any(k in text for k in ROUND) and any(k in text for k in PLACES):
        places = _places(text)
        return None if places is None else f"round({base}; {places})"
    for phrase, exponent in CZECH_NA.items():
        if re.search(rf"(?<!\w){phrase}(?!\w)", text):
            return f"{base} ^ {exponent}"
    if any(k in text for k in SQUARE):
        return f"{base} ^ 2"
    if any(k in text for k in CUBE):
        return f"{base} ^ 3"
    if not any(k in text for k in POWER):
        return None
    exponent = _exponent_word(text)
    return None if exponent is None else f"{base} ^ {exponent}"


LOAN = _stems(
    "кредит", "позик", "іпотек", "loan", "mortgage", "préstamo", "hipoteca", "kredyt",
    "kredit", "prêt", "prestito", "mutuo", "credit", "úvěr", "paskol",
)  # fmt: skip
MONTHLY = _stems(
    "щомісяч", "місячн", "monthly", "mensual", "miesi", "monatsrate", "monatlich",
    "mensualit", "mensile", "lunar", "měsíčn", "mėnesin",
)  # fmt: skip
YEARS = _stems(
    "рік", "рок", "year", "año", "ano", "lat", "jahr", "ans", "an", "anni", "ani", "let",
    "roky", "metų", "metu", "metai",
)  # fmt: skip
LOAN_WORDS_MAX = 26


def _loan_expression(text: str) -> str | None:
    """A loan payment question: amount, years, yearly rate and "monthly", ten languages."""
    if len(text.split()) > LOAN_WORDS_MAX or "\n" in text:
        return None
    if not (any(k in text for k in LOAN) and any(k in text for k in MONTHLY)):
        return None
    nums = _numbers(text)
    if nums is None or len(nums) != 3 or sum(pct for _, pct in nums) != 1:
        return None
    if "?" not in text and not text.lstrip("¿¡ ").startswith(ASK):
        return None
    rate = next(n for n, pct in nums if pct)
    others = [n for n, pct in nums if not pct]
    years = [
        n
        for n in others
        if re.search(rf"(?<![\d.,]){re.escape(n)}\s+(?:de\s+)?(?:{'|'.join(YEARS)})\w*\b", text)
        or re.search(
            rf"(?<![\d.,]){re.escape(n.replace('.', ','))}\s+(?:de\s+)?(?:{'|'.join(YEARS)})\w*\b",
            text,
        )
    ]
    if len(years) != 1:
        return None
    amount = next(n for n in others if n != years[0]) if others[0] != others[1] else others[0]
    return f"round(pmt({rate}% / 12; {years[0]} * 12; {amount}); 2)"


def expression(message: str) -> str | None:
    """The ``calculate`` expression for a short arithmetic question in words, or None."""
    if not message or len(message) > MAX_CHARS:
        return None
    text = _fold(message)
    text = _digits_for_words(text)
    if text is None:
        return None
    loan = _loan_expression(text)
    if loan is not None:
        return loan
    if len(text.split()) > MAX_WORDS or "\n" in text:
        return None
    nums = _numbers(text)
    if nums is None:
        return None
    if len(nums) not in (1, 2):
        return None
    if "?" in text:
        # Nothing after the question: "... Write only the number." is an instruction the
        # fixed answer would ignore.
        if text.rstrip()[-1] != "?":
            return None
    elif not text.lstrip("¿¡ ").startswith(ASK) or re.search(r"[.!]\s+\S", text):
        return None
    if len(nums) == 1:
        return None if nums[0][1] else _single_number(text, nums[0][0])
    (a, a_pct), (b, b_pct) = nums
    if any(k in text for k in ROUND) and any(k in text for k in PLACES):
        if a_pct or b_pct or "." not in a or not b.isdigit():
            return None
        return f"round({a}; {b})"
    if any(k in text for k in DISCOUNT):
        # "price 849, discount 35%": the price has no %, the discount has.
        if a_pct == b_pct:
            return None
        price, rate = (a, b) if b_pct else (b, a)
        return f"{price} * (1 - {rate}%)"
    opening = text.lstrip("¿¡ ")
    if not a_pct and b_pct and opening.startswith(INCREASE):
        return f"{a} * (1 + {b}%)"
    if not a_pct and b_pct and opening.startswith(DECREASE):
        return f"{a} * (1 - {b}%)"
    if not a_pct and not b_pct and _percent_word_after_first(text):
        return f"{a}% of {b}" if _between(text, tuple(f"{w} " for w in SHARE_OF)) else None
    if (
        not a_pct
        and not b_pct
        and _share_cue_before_first(text)
        and _between(text, tuple(f"{w} " for w in SHARE_OF))
        and not _before_is_of(text)
    ):
        return f"{a} / {b} * 100"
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
