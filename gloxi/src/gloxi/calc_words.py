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
from datetime import date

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
    "divisé par", "divise par", "diviso per", "diviso", "împărțit la", "impartit la",
    "děleno", "deleno",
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


def _fold_all(words: tuple[str, ...]) -> frozenset[str]:
    return frozenset(_fold(w) for w in words)


def _scale_word(token: str) -> bool:
    from gloxi.calc_numwords import SCALE_STEMS

    return any(
        token == _fold(k) or (len(k) >= 5 and token.startswith(_fold(k))) for k in SCALE_STEMS
    )


def _place(value: int) -> int:
    """The largest power of ten that divides ``value``: 140 -> 10, 100 -> 100, 25 -> 1."""
    place = 1
    while value % (place * 10) == 0:
        place *= 10
    return place


def _merge(current: int, nxt: int) -> int | None:
    """ "twenty" + "five" = 25, "one hundred" + "forty" = 140, "two" + "hundred" = 200."""
    if 2 <= current <= 9 and nxt == 100:
        return current * 100
    if current >= 20 and 1 <= nxt < _place(current):
        return current + nxt
    return None


_JOINER = re.compile(r"[\s-]*")
CONNECTORS = frozenset({"and", "y", "si", "et", "i"})


def _digits_for_words(text: str) -> str | None:
    """``text`` with numbers in words as digits, or None when it cannot be read safely.

    A number of several words ("twenty-five", "сто сорок") is put together. Two number
    words that do not make one number, and a word for thousands, a dozen or a half (which
    the rules would skip over), give None, so that the model answers.
    """
    from gloxi.calc_numwords import AFTER_NUMBER, ONE_WORDS

    ones = _fold_all(ONE_WORDS)
    after = {_fold(k): v for k, v in AFTER_NUMBER.items()}
    # (value, start, end) of the number words, each group a run of adjacent words.
    groups: list[list[tuple[int, int, int]]] = []
    last_end = -1
    pending: tuple[int, int] | None = None  # a connector waiting for a number word
    for token in _TOKEN.finditer(text):
        word = token.group()
        if _scale_word(word):
            return None
        gap_from = pending[1] if pending is not None else last_end
        adjacent = (
            bool(groups) and last_end >= 0 and _JOINER.fullmatch(text[gap_from : token.start()])
        )
        value = WORD_NUMBERS.get(word)
        if value is None and adjacent:
            value = 1 if word in ones else after.get(word)
        if value is None and adjacent and word in CONNECTORS and pending is None:
            pending = (token.start(), token.end())
            continue
        if value is None:
            pending = None
            last_end = -1
            continue
        pending = None
        if adjacent:
            groups[-1].append((value, token.start(), token.end()))
        else:
            groups.append([(value, token.start(), token.end())])
        last_end = token.end()
    out: list[str] = []
    pos = 0
    for group in groups:
        value: int | None = group[0][0]
        for nxt, _, _ in group[1:]:
            value = None if value is None else _merge(value, nxt)
        if value is None:
            return None
        out.append(text[pos : group[0][1]])
        out.append(str(value))
        pos = group[-1][2]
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


# D298: a sign, a leading decimal separator, a date or a time that the number pattern
# would skip over or misread. Each of these sends the question to the model.
_MINUS_SIGNS = "-\u2212\u2013\u2014"
# A minus sign right before a number, not after a number or ")": "-3", "\u22123", "-.5".
_SIGNED_NUMBER = re.compile(rf"(?<![\d)])[{_MINUS_SIGNS}]\s*(?:\d|[.,]\d)")
# ".", "," right before a digit and not after a digit: ".5", ",5", "-.5".
_LEADING_SEPARATOR = re.compile(r"(?<!\d)[.,]\d")
# "minus 3", "negative 3": a minus or "negative" word before a number that no
# number stands before, so the word is a sign and not a subtraction.
NEGATIVE = _stems(
    "negative", "від'ємн", "negativo", "negativa", "ujemn", "negativ", "négatif",
    "negativa", "záporn", "neigiam",
)  # fmt: skip
# Three numbers joined by "/" with a year (four digits, or two at the end): a date.
_SLASH_DATE = re.compile(
    r"(?<![\d/.,])(?:"
    r"\d{4}\s*/\s*\d{1,2}\s*/\s*\d{1,2}"
    r"|\d{1,2}\s*/\s*\d{1,2}\s*/\s*(?:\d{4}|\d{2})"
    r")(?![\d/]|[.,]\d)"
)
# "14:30", "9:05": hours and two-digit minutes. "3:4" stays a ratio.
_CLOCK_TIME = re.compile(r"(?<![\d:.,])\d{1,2}\s*:\s*\d{2}(?![\d:]|[.,]\d)")
# "por ciento" (es), "per cento" (it): the word for percent, not "por"/"per" (times).
_PERCENT_PHRASE = re.compile(r"(?<!\w)(?:por ciento|per cento)(?!\w)")
_PERCENT_PHRASE_OF = re.compile(r"^\s*(?:por ciento|per cento)\s+(?:de|di)\s*$")


def _has_sign_word_before_number(text: str) -> bool:
    """True for "minus 3 plus 5": a minus or "negative" word right before a number, with
    no number right before that word."""
    found = list(_NUMBER.finditer(text))
    for index, number in enumerate(found):
        before = text[: number.start()].rstrip()
        words = before.split()
        if not words:
            continue
        last = words[-1]
        if not (last in MINUS or last in NEGATIVE):
            continue
        if index > 0 and last in MINUS:
            # "7 minus 3": the number before makes it a subtraction.
            head = before[: len(before) - len(last)].rstrip()
            if head[-1:].isdigit() or head[-1:] == "%":
                continue
        return True
    return False


def _misread_number(text: str) -> bool:
    """True when a number of ``text`` would be read without its sign or leading separator,
    or when the text holds a date with slashes or a time with a colon."""
    return bool(
        _SIGNED_NUMBER.search(text)
        or _LEADING_SEPARATOR.search(text)
        or _SLASH_DATE.search(text)
        or _CLOCK_TIME.search(text)
        or _has_sign_word_before_number(text)
    )


MAX_CHAIN = 5
PLUS = _stems("плюс", "plus", "más", "plius", "più")
MINUS = _stems("мінус", "minus", "menos", "moins", "meno")
SYMBOLS = {"+": "+", "-": "-", "−": "-", "*": "*", "×": "*", "x": "*", "/": "/", "÷": "/", ":": "/"}


def _operator(middle: str, text: str) -> str | None:
    """The operator named by the words between two numbers, or None."""
    words = middle.strip(" ,;")
    if words in ("-", "−") and not (middle[:1].isspace() and middle[-1:].isspace()):
        return None  # "2026-12-18" is a date, not a difference
    if words in SYMBOLS:
        return SYMBOLS[words]
    if words in PLUS:
        return "+"
    if words in MINUS:
        return "-"
    if words in DIVIDED or words in tuple(w.strip() for w in DIVIDED):
        return "/"
    if words in TIMES:
        return "*"
    if words in TIMES_AMBIGUOUS and QUESTION_OPENING.match(text):
        return "*"
    return None


def _chain(text: str) -> str | None:
    """ "3 times 4 plus 5": numbers joined by operator words, and nothing else between."""
    found = list(_NUMBER.finditer(text))
    if len(found) < 2 or any(m.group().rstrip().endswith("%") for m in found):
        return None
    if text[found[-1].end() :].strip(" ?!.¿"):
        return None
    parts = [found[0].group().strip().replace(",", ".")]
    for left, right in zip(found, found[1:], strict=False):
        op = _operator(text[left.end() : right.start()], text)
        if op is None:
            return None
        parts += [op, right.group().strip().replace(",", ".")]
    return " ".join(parts)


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


def _amount_rate_years(text: str) -> tuple[str, str, str] | None:
    """(amount, yearly rate, years) of a message with exactly these three numbers."""
    nums = _numbers(text)
    if nums is None or len(nums) != 3 or sum(pct for _, pct in nums) != 1:
        return None
    if "?" not in text and not text.lstrip("¿¡ ").startswith(ASK):
        return None
    rate = next(n for n, pct in nums if pct)
    others = [n for n, pct in nums if not pct]
    years_re = "|".join(YEARS)
    years = [
        n
        for n in others
        if re.search(rf"(?<![\d.,]){re.escape(n)}\s+(?:de\s+)?(?:{years_re})\w*\b", text)
        or re.search(
            rf"(?<![\d.,]){re.escape(n.replace('.', ','))}\s+(?:de\s+)?(?:{years_re})\w*\b",
            text,
        )
    ]
    if len(years) != 1:
        return None
    amount = next(n for n in others if n != years[0]) if others[0] != others[1] else others[0]
    return amount, rate, years[0]


def _loan_expression(text: str) -> str | None:
    """A loan payment question: amount, years, yearly rate and "monthly", ten languages."""
    if len(text.split()) > LOAN_WORDS_MAX or "\n" in text:
        return None
    if not (any(k in text for k in LOAN) and any(k in text for k in MONTHLY)):
        return None
    found = _amount_rate_years(text)
    if found is None:
        return None
    amount, rate, years = found
    return f"round(pmt({rate}% / 12; {years} * 12; {amount}); 2)"


COMPOUND = _stems(
    "складн", "compound", "compuesto", "kapitalizacj", "zinseszins", "composé", "composto",
    "compusă", "složen", "sudėtin",
)  # fmt: skip
AVERAGE = _stems(
    "середн", "average", "mean", "promedio", "media", "średni", "durchschnitt", "mittelwert",
    "moyenne", "průměr", "vidurk",
)  # fmt: skip


def _compound_expression(text: str) -> str | None:
    """Compound interest: amount, yearly rate, years, a word for compound; paid yearly."""
    if len(text.split()) > LOAN_WORDS_MAX or "\n" in text:
        return None
    if not any(k in text for k in COMPOUND) or any(k in text for k in MONTHLY):
        return None
    found = _amount_rate_years(text)
    if found is None:
        return None
    amount, rate, years = found
    return f"round(compound({amount}; {rate}%; {years}); 2)"


_LIST_JOINER = re.compile(r"\s*(?:[,;]\s*)?(?:(?:and|і|y|e|und|et|și|si|a|ir|i)\s+)?")


def _average_expression(text: str) -> str | None:
    """ "What is the average of 4, 8 and 15?": a list of plain numbers after the word."""
    if not any(k in text for k in AVERAGE) or len(text.split()) > MAX_WORDS:
        return None
    nums = _numbers(text)
    if nums is None or len(nums) < 2 or any(pct for _, pct in nums):
        return None
    found = list(_NUMBER.finditer(text))
    tail = text[found[-1].end() :]
    if not any(k in text[: found[0].start()] or k in tail for k in AVERAGE):
        return None
    if "?" not in text and not text.lstrip("¿¡ ").startswith(ASK):
        return None
    rest = tail
    for k in AVERAGE:
        rest = re.sub(rf"(?<!\w){re.escape(k)}\w*", "", rest)
    if rest.strip(" ?!.¿"):
        return None
    for left, right in zip(found, found[1:], strict=False):
        if not _LIST_JOINER.fullmatch(text[left.end() : right.start()]):
            return None
    return "avg(" + "; ".join(n for n, _ in nums) + ")"


# A short story with one price and one percent, and a question about the new price or the
# saving: "A jacket cost 1200 and was marked down by 23%. How much does it cost now?"
# (KLX, 2026-12-21: the model built a wrong expression from the past-tense verb.)
# Written from the grammar of each language and to be checked by native speakers.
STORY_DOWN = DISCOUNT + _stems(
    "уцін", "знизил", "знижен", "здешевш", "подешевш", "зменшил", "marked down", "reduced",
    "cut by", "dropped", "lowered", "decreased", "went down", "fell", "off", "rebaj", "redujer",
    "redujo", "abarat", "disminu", "descont", "bajaron", "przecen", "obniz", "potania",
    "zmniejszon", "spadł", "reduziert", "gesenkt", "gesunken", "billiger", "verringert",
    "baiss", "reduit", "diminu", "solde", "ribass", "scontat", "calat", "diminuit", "ridott",
    "abbass", "redus", "ieftinit", "scazut", "micsorat", "zlevn", "snizen", "snizil", "klesl",
    "atpigo", "atpigin", "sumazin", "nukainuot", "sumazej", "krito",
)  # fmt: skip
STORY_UP = _stems(
    "подорожч", "підвищ", "збільш", "зріс", "виріс", "зросл", "піднял", "чайов", "increased",
    "rose", "raised", "went up", "marked up", "risen", "grew", "tip", "subi", "aument",
    "increment", "encarec", "propina", "recarg", "wzrosł", "wzros", "podrozal", "zwiekszon",
    "podniesion", "napiwek", "gestiegen", "erhoht", "stieg", "teurer", "trinkgeld", "aufschlag",
    "augment", "hausse", "pourboire", "majore", "salit", "rincar", "mancia", "maggior",
    "scumpit", "crescut", "majorat", "bacsis", "urcat", "zdrazil", "vzrost", "zvysil", "zvysen",
    "spropitn", "stoupl", "narost", "pabrang", "padidej", "padidin", "pakilo", "arbatpinig",
    "kilo",
)  # fmt: skip
STORY_NOW = _stems(
    "тепер", "зараз", "всього", "разом", "now", "new", "after", "total", "ahora", "nuevo",
    "teraz", "nowa", "nowy", "razem", "łącznie", "jetzt", "neu", "insgesamt", "gesamt",
    "maintenant", "nouveau", "nouvelle", "adesso", "ora", "nuovo", "totale", "acum", "nou",
    "noua", "ted", "nova", "novy", "nove", "celkem", "dabar", "nauj", "viso",
)  # fmt: skip
STORY_SAVE = _stems(
    "зекономл", "заощадж", "save", "saving", "ahorr", "oszczędz", "zaoszczędz", "spare",
    "sparen", "economis", "risparmi", "usetr", "sutaup",
)  # fmt: skip
STORY_BEFORE = _stems(
    "раніше", "була", "було", "був", "до знижки", "was", "original", "before", "initial",
    "antes", "era", "fue", "przed", "dawniej", "początk", "była", "było", "vorher", "ursprung",
    "avant", "prima", "înainte", "inainte", "puvodn", "predtim", "driv", "buvo", "anksc",
    "pradin",
)  # fmt: skip
STORY_MAX_WORDS = 30


def _has(text: str, words: tuple[str, ...]) -> bool:
    """True when a word of ``words`` stands in ``text``: a short one whole, a long one as a stem."""
    return any(
        re.search(rf"(?<!\w){re.escape(w)}" + (r"(?!\w)" if len(w) < 4 else ""), text)
        for w in words
    )


def _story_percent(text: str) -> str | None:
    """A price, a rise or a cut by a percent, and a question about the result."""
    stripped = text.rstrip()
    if not stripped.endswith("?") or len(text.split()) > STORY_MAX_WORDS:
        return None
    sentences = [x.strip() for x in re.split(r"[.!?]+", stripped) if x.strip()]
    nums = _numbers(text)
    if len(sentences) < 2 or nums is None or len(nums) != 2:
        return None
    (a, a_pct), (b, b_pct) = nums
    if a_pct == b_pct:
        return None
    price, rate = (b, a) if a_pct else (a, b)
    question = sentences[-1]
    if _has(question, SHARE) or _has(question, STORY_BEFORE):
        return None
    down = _has(text, STORY_DOWN)
    if down == _has(text, STORY_UP):
        return None  # no direction, or both
    if _has(question, STORY_SAVE):
        return f"{rate}% of {price}" if down else None
    if not _has(question, STORY_NOW):
        return None
    return f"{price} * (1 {'-' if down else '+'} {rate}%)"


def expression(message: str) -> str | None:
    """The ``calculate`` expression for a short arithmetic question in words, or None."""
    if not message or len(message) > MAX_CHARS:
        return None
    text = _fold(message)
    text = _digits_for_words(text)
    if text is None or re.search(r"\d{4}-\d{2}-\d{2}", text):
        return None  # a date is not a sum
    if _misread_number(text):
        return None  # a lost sign or separator, a date or a time: the model answers
    for special in (_story_percent, _loan_expression, _compound_expression, _average_expression):
        found_special = special(text)
        if found_special is not None:
            return found_special
    if len(text.split()) > MAX_WORDS or "\n" in text:
        return None
    nums = _numbers(text)
    if nums is None:
        return None
    if not 1 <= len(nums) <= MAX_CHAIN:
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
    if len(nums) > 2:
        return _chain(text)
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
        if _has(text, STORY_SAVE):
            return f"{rate}% of {price}"  # "how much do I save", not the new price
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
    if _PERCENT_PHRASE.search(text):
        # "el 15 por ciento de 200": a percentage, never "por"/"per" as times.
        first = _NUMBER.search(text)
        second = _NUMBER.search(text, first.end()) if first else None
        if second is not None and _PERCENT_PHRASE_OF.match(text[first.end() : second.start()]):
            return f"{a}% of {b}"
        return None
    if _between(text, DIVIDED):
        return f"{a} / {b}"
    if _between(text, TIMES):
        return f"{a} * {b}"
    if QUESTION_OPENING.match(text) and _between(text, TIMES_AMBIGUOUS):
        return f"{a} * {b}"
    if any(k in text for k in POWER):
        return f"{a} ^ {b}"
    return _chain(text)


def quick_answer(message: str, lang: str = "en", today: date | None = None) -> str | None:
    """The fixed answer for such a question, or None (the model then answers)."""
    expr = expression(message)
    if expr is None:
        from gloxi.calc_dates import answer, until

        return answer(message, lang) or until(message, today or date.today(), lang)
    from gloxi.calc_block import Computation, block
    from gloxi.own.calc import calculate_report

    report = calculate_report(expr)
    if report.get("status") != "done":
        return None
    comp = Computation(expr, str(report["message"]), str(report["result"]))
    # There is no text of the model to compare with: only the first line (the result).
    return block("", [comp], lang).strip().split("\n")[0]
