# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit conversion by rules, without the model, in Ukrainian, English and Spanish.

Off by default: ``GLOXI_OWN_UNITS`` (or ``VILNA_OWN_UNITS``) must be ``1``,
``true``, ``yes`` or ``on``. While it is off, :func:`quick_answer` returns
``None`` at once and every message goes on as before.

When it is on, a message that is only a conversion question ("10 km to miles",
"скільки миль у 10 км", "cuántas millas son 10 km", "72 °F a °C") gets a fixed
answer computed with ``Decimal``. Anything else returns ``None`` and is left to
the model: other dimensions, currencies, cooking amounts of an ingredient,
sentences with other words, several numbers, unknown or ambiguous units, and
results too large to show.

The existing ``calculate`` function of ``gloxi.own.calc`` converts a few units
for the model ("10 km to mi"). This module reads the person's own message and
answers without any model call; it does not change ``calculate``.
"""

from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, localcontext

FLAG_ENVS = ("GLOXI_OWN_UNITS", "VILNA_OWN_UNITS")
_ON = frozenset({"1", "true", "yes", "on"})
LANGUAGES = ("uk", "en", "es")

MAX_CHARS = 200
MAX_DIGITS = 15  # digits of the input number, separators not counted
MAX_WHOLE_DIGITS = 18  # digits before the decimal mark in the result
RESULT_DECIMALS = 6  # rounded half up, trailing zeros removed
_PREC = 60

D = Decimal


def enabled() -> bool:
    """True when the flag is set to an on value."""
    return any(os.environ.get(name, "").strip().lower() in _ON for name in FLAG_ENVS)


# --- units -------------------------------------------------------------------------------
# Factors to the base unit of the family: metre, gram, litre, bit.
# Temperature is affine and handled apart.

_FACTORS: dict[str, dict[str, Decimal]] = {
    "length": {
        "mm": D("0.001"),
        "cm": D("0.01"),
        "m": D(1),
        "km": D(1000),
        "in": D("0.0254"),
        "ft": D("0.3048"),
        "yd": D("0.9144"),
        "mi": D("1609.344"),
        "nmi": D(1852),
    },
    "mass": {
        "mg": D("0.001"),
        "g": D(1),
        "kg": D(1000),
        "t": D("1000000"),
        "oz": D("28.349523125"),
        "lb": D("453.59237"),
    },
    "volume": {
        "ml": D("0.001"),
        "cl": D("0.01"),
        "l": D(1),
        "m3": D(1000),
        # US customary measures; a bare gallon, pint, cup and so on means the US one.
        "tsp": D("0.00492892159375"),
        "tbsp": D("0.01478676478125"),
        "floz": D("0.0295735295625"),
        "cup": D("0.2365882365"),
        "pt": D("0.473176473"),
        "qt": D("0.946352946"),
        "gal": D("3.785411784"),
        # Imperial measures, only when named as imperial or UK.
        "imp_floz": D("0.0284130625"),
        "imp_pt": D("0.56826125"),
        "imp_qt": D("1.1365225"),
        "imp_gal": D("4.54609"),
    },
    "data": {
        "bit": D(1),
        "B": D(8),
        "kbit": D(1000),
        "Mbit": D(1000) ** 2,
        "Gbit": D(1000) ** 3,
        "Tbit": D(1000) ** 4,
        "KB": D(8000),
        "MB": D(8) * D(1000) ** 2,
        "GB": D(8) * D(1000) ** 3,
        "TB": D(8) * D(1000) ** 4,
        "PB": D(8) * D(1000) ** 5,
        "Kibit": D(1024),
        "Mibit": D(1024) ** 2,
        "Gibit": D(1024) ** 3,
        "KiB": D(8 * 1024),
        "MiB": D(8) * D(1024) ** 2,
        "GiB": D(8) * D(1024) ** 3,
        "TiB": D(8) * D(1024) ** 4,
        "PiB": D(8) * D(1024) ** 5,
    },
}

_FAMILY_OF = {unit: family for family, units in _FACTORS.items() for unit in units}
_FAMILY_OF.update({"C": "temp", "F": "temp", "K": "temp"})

# How a unit is written in the answer, per language (default: the canonical name).
_SHOW: dict[str, dict[str, str]] = {
    "en": {
        "floz": "fl oz (US)",
        "cup": "cup (US)",
        "pt": "pt (US)",
        "qt": "qt (US)",
        "gal": "gal (US)",
        "tsp": "tsp (US)",
        "tbsp": "tbsp (US)",
        "imp_floz": "fl oz (imperial)",
        "imp_pt": "pt (imperial)",
        "imp_qt": "qt (imperial)",
        "imp_gal": "gal (imperial)",
        "C": "°C",
        "F": "°F",
        "m3": "m³",
    },
    "uk": {
        "mm": "мм",
        "cm": "см",
        "m": "м",
        "km": "км",
        "in": "дюйма",
        "ft": "фута",
        "yd": "ярда",
        "mi": "милі",
        "nmi": "мор. милі",
        "mg": "мг",
        "g": "г",
        "kg": "кг",
        "t": "т",
        "oz": "унції",
        "lb": "фунта",
        "ml": "мл",
        "cl": "сл",
        "l": "л",
        "m3": "м³",
        "floz": "рідк. унції (США)",
        "cup": "чашки (США)",
        "pt": "пінти (США)",
        "qt": "кварти (США)",
        "gal": "галона (США)",
        "tsp": "ч. л. (США)",
        "tbsp": "ст. л. (США)",
        "imp_floz": "рідк. унції (імп.)",
        "imp_pt": "пінти (імп.)",
        "imp_qt": "кварти (імп.)",
        "imp_gal": "галона (імп.)",
        "bit": "біт",
        "B": "Б",
        "kbit": "кбіт",
        "Mbit": "Мбіт",
        "Gbit": "Гбіт",
        "Tbit": "Тбіт",
        "KB": "КБ",
        "MB": "МБ",
        "GB": "ГБ",
        "TB": "ТБ",
        "PB": "ПБ",
        "Kibit": "Кібіт",
        "Mibit": "Мібіт",
        "Gibit": "Гібіт",
        "KiB": "КіБ",
        "MiB": "МіБ",
        "GiB": "ГіБ",
        "TiB": "ТіБ",
        "PiB": "ПіБ",
        "C": "°C",
        "F": "°F",
    },
    "es": {
        "floz": "fl oz (EE. UU.)",
        "cup": "taza (EE. UU.)",
        "pt": "pt (EE. UU.)",
        "qt": "qt (EE. UU.)",
        "gal": "gal (EE. UU.)",
        "tsp": "cucharadita (EE. UU.)",
        "tbsp": "cucharada (EE. UU.)",
        "imp_floz": "fl oz (imperial)",
        "imp_pt": "pt (imperial)",
        "imp_qt": "qt (imperial)",
        "imp_gal": "gal (imperial)",
        "C": "°C",
        "F": "°F",
        "m3": "m³",
    },
}


def _show(unit: str, lang: str) -> str:
    return _SHOW[lang].get(unit, unit)


# Multi-word names (folded), replaced by a canonical symbol before tokenising.
_PHRASES: dict[str, str] = {
    "nautical miles": "nmi",
    "nautical mile": "nmi",
    "морських миль": "nmi",
    "морські милі": "nmi",
    "морська миля": "nmi",
    "морської милі": "nmi",
    "морську милю": "nmi",
    "millas nauticas": "nmi",
    "milla nautica": "nmi",
    "cubic meters": "m3",
    "cubic meter": "m3",
    "cubic metres": "m3",
    "cubic metre": "m3",
    "кубічних метрів": "m3",
    "кубічні метри": "m3",
    "кубічний метр": "m3",
    "кубічного метра": "m3",
    "кубометрів": "m3",
    "кубометри": "m3",
    "кубометр": "m3",
    "metros cubicos": "m3",
    "metro cubico": "m3",
    "imperial fluid ounces": "imp_floz",
    "imperial fluid ounce": "imp_floz",
    "fluid ounces": "floz",
    "fluid ounce": "floz",
    "fl oz": "floz",
    "fl. oz.": "floz",
    "fl. oz": "floz",
    "рідких унцій": "floz",
    "рідкі унції": "floz",
    "рідка унція": "floz",
    "рідкої унції": "floz",
    "onzas liquidas": "floz",
    "onza liquida": "floz",
    "imperial gallons": "imp_gal",
    "imperial gallon": "imp_gal",
    "uk gallons": "imp_gal",
    "uk gallon": "imp_gal",
    "імперських галонів": "imp_gal",
    "імперський галон": "imp_gal",
    "galones imperiales": "imp_gal",
    "galon imperial": "imp_gal",
    "imperial pints": "imp_pt",
    "imperial pint": "imp_pt",
    "imperial quarts": "imp_qt",
    "imperial quart": "imp_qt",
    "us gallons": "gal",
    "us gallon": "gal",
    "us cups": "cup",
    "us cup": "cup",
    "us pints": "pt",
    "us pint": "pt",
    "us quarts": "qt",
    "us quart": "qt",
    "teaspoons": "tsp",
    "teaspoon": "tsp",
    "чайних ложок": "tsp",
    "чайні ложки": "tsp",
    "чайна ложка": "tsp",
    "чайної ложки": "tsp",
    "cucharaditas": "tsp",
    "cucharadita": "tsp",
    "tablespoons": "tbsp",
    "tablespoon": "tbsp",
    "столових ложок": "tbsp",
    "столові ложки": "tbsp",
    "столова ложка": "tbsp",
    "столової ложки": "tbsp",
    "cucharadas": "tbsp",
    "cucharada": "tbsp",
    "metric tons": "t",
    "metric ton": "t",
    "metric tonnes": "t",
    "metric tonne": "t",
    "метричних тонн": "t",
    "метрична тонна": "t",
}

# Data words: "<prefix>bits" and "<prefix>bytes" in three languages.
_DATA_PREFIX_BITS = {
    "kilo": "kbit",
    "mega": "Mbit",
    "giga": "Gbit",
    "tera": "Tbit",
    "kibi": "Kibit",
    "mebi": "Mibit",
    "gibi": "Gibit",
}
_DATA_PREFIX_BYTES = {
    "kilo": "KB",
    "mega": "MB",
    "giga": "GB",
    "tera": "TB",
    "peta": "PB",
    "kibi": "KiB",
    "mebi": "MiB",
    "gibi": "GiB",
    "tebi": "TiB",
    "pebi": "PiB",
}
_UK_PREFIX_BITS = {
    "кіло": "kbit",
    "мега": "Mbit",
    "гіга": "Gbit",
    "тера": "Tbit",
    "кібі": "Kibit",
    "мебі": "Mibit",
    "гібі": "Gibit",
}
_UK_PREFIX_BYTES = {
    "кіло": "KB",
    "мега": "MB",
    "гіга": "GB",
    "тера": "TB",
    "пета": "PB",
    "кібі": "KiB",
    "мебі": "MiB",
    "гібі": "GiB",
    "тебі": "TiB",
    "пебі": "PiB",
}

# Single-word names, folded (lower case, accents removed).
_WORDS: dict[str, str] = {}


def _words(unit: str, *names: str) -> None:
    for name in names:
        _WORDS[_fold(name)] = unit


def _fold(word: str) -> str:
    text = unicodedata.normalize("NFD", word.lower())
    kept = []
    for i, c in enumerate(text):
        if unicodedata.combining(c) and not (c == "\u0306" and i and text[i - 1] in "иу"):
            continue
        kept.append(c)
    return unicodedata.normalize("NFC", "".join(kept))


for _p, _u in _DATA_PREFIX_BITS.items():
    _words(_u, _p + "bit", _p + "bits")
for _p, _u in _DATA_PREFIX_BYTES.items():
    _words(_u, _p + "byte", _p + "bytes")
for _p, _u in _UK_PREFIX_BITS.items():
    _words(_u, _p + "біт", _p + "біта", _p + "бітів", _p + "біти")
for _p, _u in _UK_PREFIX_BYTES.items():
    _words(_u, _p + "байт", _p + "байта", _p + "байтів", _p + "байти")

_words("mm", "millimeter", "millimeters", "millimetre", "millimetres", "міліметр")
_words("mm", "міліметра", "міліметрів", "міліметри", "milimetro", "milimetros")
_words("cm", "centimeter", "centimeters", "centimetre", "centimetres", "сантиметр")
_words("cm", "сантиметра", "сантиметрів", "сантиметри", "centimetro", "centimetros")
_words("m", "meter", "meters", "metre", "metres", "метр", "метра", "метрів", "метри")
_words("m", "metro", "metros")
_words("km", "kilometer", "kilometers", "kilometre", "kilometres", "кілометр")
_words("km", "кілометра", "кілометрів", "кілометри", "kilometro", "kilometros")
_words("in", "inch", "inches", "дюйм", "дюйма", "дюймів", "дюйми", "pulgada", "pulgadas")
_words("ft", "foot", "feet", "фут", "фута", "футів", "фути", "pie", "pies")
_words("yd", "yard", "yards", "ярд", "ярда", "ярдів", "ярди", "yarda", "yardas")
_words("mi", "mile", "miles", "миля", "милі", "миль", "милю", "milla", "millas")

_words("mg", "milligram", "milligrams", "milligramme", "milligrammes", "міліграм")
_words("mg", "міліграма", "міліграмів", "міліграми", "miligramo", "miligramos")
_words("g", "gram", "grams", "gramme", "grammes", "грам", "грама", "грамів", "грами")
_words("g", "gramo", "gramos")
_words("kg", "kilogram", "kilograms", "kilogramme", "kilogrammes", "kilo", "kilos")
_words("kg", "кілограм", "кілограма", "кілограмів", "кілограми", "кіло", "kilogramo")
_words("kg", "kilogramos")
_words("t", "tonne", "tonnes", "тонна", "тонни", "тонн", "тону", "tonelada", "toneladas")
_words("lb", "lbs", "pound", "pounds", "фунт", "фунта", "фунтів", "фунти", "libra", "libras")

_words("ml", "milliliter", "milliliters", "millilitre", "millilitres", "мілілітр")
_words("ml", "мілілітра", "мілілітрів", "мілілітри", "mililitro", "mililitros")
_words("cl", "centiliter", "centiliters", "centilitre", "centilitres", "сантилітр")
_words("cl", "сантилітра", "сантилітрів", "сантилітри", "centilitro", "centilitros")
_words("l", "liter", "liters", "litre", "litres", "літр", "літра", "літрів", "літри")
_words("l", "litro", "litros")
_words("cup", "cup", "cups", "чашка", "чашки", "чашок", "чашку", "taza", "tazas")
_words("pt", "pint", "pints", "пінта", "пінти", "пінт", "пінту", "pinta", "pintas")
_words("qt", "quart", "quarts", "кварта", "кварти", "кварт", "кварту")
_words("gal", "gallon", "gallons", "галон", "галона", "галонів", "галони", "galon", "galones")

_words("bit", "bit", "bits", "біт", "біта", "бітів", "біти")
_words("B", "byte", "bytes", "байт", "байта", "байтів", "байти")

# Temperature names (folded). A bare "c", "f", "k" is read only with a degree sign
# or next to a temperature.
_words("C", "celsius", "centigrade", "цельсій", "цельсія", "цельсію", "цельсієм", "celsio")
_words("F", "fahrenheit", "фаренгейт", "фаренгейта", "фаренгейту", "фаренгейтом")
_words("K", "kelvin", "kelvins", "кельвін", "кельвіна", "кельвінів", "кельвіни", "кельвінах")

# Symbols, case-sensitive. Latin "m", "g", "l", "t" are symbols too.
_SYMBOLS: dict[str, str] = {
    "mm": "mm",
    "cm": "cm",
    "km": "km",
    "ft": "ft",
    "yd": "yd",
    "mi": "mi",
    "nmi": "nmi",
    "mg": "mg",
    "kg": "kg",
    "lb": "lb",
    "ml": "ml",
    "mL": "ml",
    "cl": "cl",
    "cL": "cl",
    "m3": "m3",
    "m³": "m3",
    "tsp": "tsp",
    "tbsp": "tbsp",
    "pt": "pt",
    "qt": "qt",
    "gal": "gal",
    "floz": "floz",
    "imp_floz": "imp_floz",
    "imp_pt": "imp_pt",
    "imp_qt": "imp_qt",
    "imp_gal": "imp_gal",
    # data: bit is lower-case b, byte is upper-case B
    "b": "bit",
    "B": "B",
    "kb": "kbit",
    "Kb": "kbit",
    "kbit": "kbit",
    "Mb": "Mbit",
    "Mbit": "Mbit",
    "Gb": "Gbit",
    "Gbit": "Gbit",
    "Tb": "Tbit",
    "Tbit": "Tbit",
    "kB": "KB",
    "KB": "KB",
    "MB": "MB",
    "GB": "GB",
    "TB": "TB",
    "PB": "PB",
    "Kib": "Kibit",
    "Mib": "Mibit",
    "Gib": "Gibit",
    "KiB": "KiB",
    "MiB": "MiB",
    "GiB": "GiB",
    "TiB": "TiB",
    "PiB": "PiB",
    # Cyrillic symbols
    "мм": "mm",
    "см": "cm",
    "км": "km",
    "мг": "mg",
    "кг": "kg",
    "мл": "ml",
    "сл": "cl",
    "м³": "m3",
    "м3": "m3",
    "КБ": "KB",
    "кБ": "KB",
    "МБ": "MB",
    "ГБ": "GB",
    "ТБ": "TB",
    "ПБ": "PB",
    "КіБ": "KiB",
    "КІБ": "KiB",
    "МіБ": "MiB",
    "МІБ": "MiB",
    "ГіБ": "GiB",
    "ГІБ": "GiB",
    "ТіБ": "TiB",
    "ТІБ": "TiB",
    "ПіБ": "PiB",
    "ПІБ": "PiB",
    "кбіт": "kbit",
    "Кбіт": "kbit",
    "Мбіт": "Mbit",
    "Гбіт": "Gbit",
    "Тбіт": "Tbit",
}

# Symbols whose meaning depends on the other unit, a degree sign or the context.
# "?x" marks them until _resolve.
_MAYBE: dict[str, str] = {
    "m": "m",  # metre, or minute
    "g": "g",
    "l": "l",
    "L": "l",
    "t": "t",
    "oz": "oz",  # mass ounce or fluid ounce
    "C": "C",
    "F": "F",
    "K": "K",
    "c": "C",
    "f": "F",
    "k": "K",
    "м": "m",
    "г": "g",
    "л": "l",
    "т": "t",
}
_OZ_WORDS = frozenset({"унція", "унції", "унцій", "унцію", "onza", "onzas", "ounce", "ounces"})
_DEGREE_WORDS = frozenset(
    {"degree", "degrees", "deg", "градус", "градуса", "градусів", "градуси", "grado", "grados"}
)

# --- phrase words ------------------------------------------------------------------------

_PREFIX = {
    "en": (
        "how many",
        "how much is",
        "how much",
        "what is",
        "what's",
        "convert",
        "please convert",
    ),
    "uk": (
        "скільки це",
        "скільки буде",
        "скільки",
        "переведи",
        "переведіть",
        "перевести",
        "конвертуй",
    ),
    "es": (
        "cuántos",
        "cuántas",
        "cuantos",
        "cuantas",
        "cuánto es",
        "cuanto es",
        "cuánto son",
        "cuanto son",
        "convierte",
        "convertir",
        "pasa",
    ),
}
_LINK = {
    "en": frozenset({"to", "in", "into", "is", "are", "=", "→"}),
    "uk": frozenset({"у", "в", "це", "буде", "дорівнює", "=", "→", "—"}),
    "es": frozenset({"a", "en", "son", "es", "=", "→"}),
}
_TAIL = {
    "en": ("please",),
    "uk": ("будь ласка",),
    "es": ("por favor",),
}

_CURRENCY = re.compile(
    r"[$€£¥₴₽]|\b(?:usd|eur|uah|gbp|pln|czk|ron|huf|chf|jpy|dollars?|euros?|hryvnias?|"
    r"долар\w*|євро|гривень|гривні|гривня|злотих|d[oó]lares?)\b",
    re.IGNORECASE,
)
# Ingredients: a volume of flour is not a plain unit conversion.
_INGREDIENT = re.compile(
    r"\b(?:flour|sugar|butter|rice|milk|salt|oil|honey|борошн\w*|цукр\w*|масл\w*|рис\w*|"
    r"молок\w*|сол\w*|олі\w*|мед\w*|harina|az[uú]car|mantequilla|arroz|leche|sal|aceite|miel)\b",
    re.IGNORECASE,
)
_TIME = re.compile(
    r"\b(?:minutes?|mins?|hours?|hrs?|seconds?|secs?|хвилин\w*|хв|годин\w*|год|"
    r"секунд\w*|minutos?|horas?|segundos?)\b",
    re.IGNORECASE,
)

_BAD_CHARS = re.compile(
    "[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]"
)
_SPACES = " \u00a0\u202f\u2009"
_NUMBER = re.compile(
    r"(?<![\w.,])(?P<sign>[-+−]?)\s?(?P<num>\d{1,3}(?:[" + _SPACES + r"]\d{3})+(?:[.,]\d+)?"
    r"|\d+(?:[.,]\d+)*|[.,]\d+)(?![\w]|[.,]\d)"
)
_TOKEN = re.compile(r"[^\W\d_]+\w*|\d+|[^\s\w]")


@dataclass(frozen=True)
class Conversion:
    """A parsed conversion: the amount, the two units and the language of the message."""

    amount: Decimal
    source: str
    target: str
    lang: str


def _detect_language(text: str, lang: str | None) -> str | None:
    if lang is not None:
        return lang if lang in LANGUAGES else None
    if re.search("[а-яіїєґА-ЯІЇЄҐ]", text):
        return "uk"
    folded = _fold(text)
    if re.search("[ñ¿¡]", text.lower()) or re.search(
        r"\b(?:cuantos|cuantas|cuanto|convierte|convertir|son|grados|millas|libras|pulgadas|"
        r"kilometros|metros|litros|gramos|a)\b",
        folded,
    ):
        return "es"
    return "en"


def _clean(text: str) -> str | None:
    if not isinstance(text, str) or not text.strip():
        return None
    if len(text) > MAX_CHARS or _BAD_CHARS.search(text):
        return None
    text = unicodedata.normalize("NFC", text)
    text = text.replace("℃", "°C").replace("℉", "°F").replace("º", "°")
    text = text.replace("\u2019", "'").replace("\u02bc", "'")
    return " ".join(text.split())


def _replace_phrases(text: str) -> str:
    for phrase, symbol in sorted(_PHRASES.items(), key=lambda p: -len(p[0])):
        pattern = r"(?<!\w)" + r"\s+".join(re.escape(p) for p in phrase.split()) + r"(?!\w)"
        text = re.sub(pattern, f" {symbol} ", text, flags=re.IGNORECASE)
    return " ".join(text.split())


def _parse_number(raw: str, sign: str, lang: str) -> Decimal | None:
    body = re.sub("[" + _SPACES + "]", "", raw)
    if sum(c.isdigit() for c in body) > MAX_DIGITS:
        return None
    if "," in body and "." in body:
        return None
    sep = "," if "," in body else "." if "." in body else ""
    if sep == "." and lang == "es":
        head, _, tail = body.partition(sep)
        if len(tail) == 3 and head and not head.startswith("0"):
            return None
    if sep and body.count(sep) > 1:
        # "1,000,000" (en) or "1.000.000" (es): thousands groups of three digits.
        groups = body.split(sep)
        thousands_lang = (sep == "," and lang == "en") or (sep == "." and lang == "es")
        if (
            thousands_lang
            and 1 <= len(groups[0]) <= 3
            and not groups[0].startswith("0")
            and all(len(g) == 3 for g in groups[1:])
        ):
            body = "".join(groups)
            sep = ""
        else:
            return None
    if sep:
        head, _, tail = body.partition(sep)
        # "1,500" in English is fifteen hundred; in uk/es the comma is the decimal mark.
        if sep == "," and lang == "en" and len(tail) == 3 and head:
            body = head + tail
        else:
            body = (head or "0") + "." + tail
    value = D(body)
    return -value if sign in {"-", "−"} else value


# Stems of Ukrainian unit names; a case ending may follow ("милях", "кілометрів").
_UK_STEMS: tuple[tuple[str, str], ...] = tuple(
    sorted(
        {
            "міліметр": "mm",
            "сантиметр": "cm",
            "метр": "m",
            "кілометр": "km",
            "дюйм": "in",
            "фут": "ft",
            "ярд": "yd",
            "мил": "mi",
            "міліграм": "mg",
            "грам": "g",
            "кілограм": "kg",
            "тонн": "t",
            "фунт": "lb",
            "мілілітр": "ml",
            "сантилітр": "cl",
            "літр": "l",
            "чашк": "cup",
            "чашок": "cup",
            "пінт": "pt",
            "кварт": "qt",
            "галон": "gal",
            "біт": "bit",
            "байт": "B",
            "цельсі": "C",
            "цельсія": "C",
            "фаренгейт": "F",
            "кельвін": "K",
            "градус": "?deg",
            "унці": "?oz",
            "кілобайт": "KB",
            "мегабайт": "MB",
            "гігабайт": "GB",
            "терабайт": "TB",
            "петабайт": "PB",
            "кібібайт": "KiB",
            "мебібайт": "MiB",
            "гібібайт": "GiB",
            "тебібайт": "TiB",
            "пебібайт": "PiB",
            "кілобіт": "kbit",
            "мегабіт": "Mbit",
            "гігабіт": "Gbit",
        }.items(),
        key=lambda p: -len(p[0]),
    )
)
_UK_NOT_UNITS = frozenset({"мила", "милу", "милом", "милами", "милах"})
_UK_ENDINGS = frozenset(
    {
        "",
        "а",
        "я",
        "у",
        "ю",
        "і",
        "и",
        "ї",
        "е",
        "єм",
        "ом",
        "ою",
        "ею",
        "ів",
        "їв",
        "ах",
        "ях",
        "ам",
        "ям",
        "ами",
        "ями",
    }
)


def _uk_stem(folded: str) -> str | None:
    if folded in _UK_NOT_UNITS:
        return None
    for stem, unit in _UK_STEMS:
        if folded.startswith(stem) and folded[len(stem) :] in _UK_ENDINGS:
            return unit
    return None


def _unit_of(token: str) -> str | None:
    """The canonical unit of a token, "?x" for an ambiguous one, "?deg", or None."""
    if token in _SYMBOLS:
        return _SYMBOLS[token]
    if token in _MAYBE:
        return "?" + _MAYBE[token]
    folded = _fold(token)
    if folded in _OZ_WORDS:
        return "?oz"
    if folded in _DEGREE_WORDS:
        return "?deg"
    found = _WORDS.get(folded)
    if found is None and re.fullmatch(r"[а-яіїєґ]+", folded):
        found = _uk_stem(folded)
    return found


def _resolve(units: list[str], degrees: list[bool]) -> list[str] | None:
    """Resolve ambiguous symbols using the other unit; None when still unclear."""
    out: list[str] = []
    for i, unit in enumerate(units):
        if not unit.startswith("?"):
            out.append(unit)
            continue
        sym = unit[1:]
        other = units[1 - i]
        other_plain = other[1:] if other.startswith("?") else other
        other_family = _FAMILY_OF.get(other_plain)
        if sym == "deg":
            return None
        if sym in {"C", "F", "K"}:
            other_temp = other_family == "temp" or other_plain in {"C", "F", "K"}
            if degrees[i] or other_temp:
                out.append(sym)
            else:
                return None
        elif sym == "oz":
            if other == "?oz" or (other_family == "mass"):
                out.append("oz")
            elif other_family == "volume":
                out.append("floz")
            else:
                return None
        else:  # m, g, l, t
            out.append(sym)
    return out


class _Side:
    def __init__(self) -> None:
        self.units: list[tuple[str, bool]] = []
        self.links = 0
        self.order: list[str] = []  # "u" or "l"


def _read_side(tokens: list[str], lang: str, after_number: bool) -> _Side | None:
    side = _Side()
    links = _LINK[lang]
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        degree = tok.startswith("°") and len(tok) > 1
        if degree:
            tok = tok[1:]
        low = tok.lower()
        if not degree and (low in links or tok in links):
            # "5 in to cm": "in" right after the number, followed by a link, is an inch.
            if (
                after_number
                and i == 0
                and tok == "in"
                and lang == "en"
                and len(tokens) > 1
                and (tokens[1].lower() in links or tokens[1] in links)
                and (tokens[1] != "in" or len(tokens) > 2)
            ):
                side.units.append(("in", False))
                side.order.append("u")
                i += 1
                continue
            side.links += 1
            side.order.append("l")
            i += 1
            continue
        unit = _unit_of(tok)
        if unit is None:
            return None
        if degree:
            if unit.startswith("?") and unit[1:] in {"C", "F", "K"}:
                unit = unit[1:]
            if unit not in {"C", "F", "K"}:
                return None
            side.units.append((unit, True))
            side.order.append("u")
            i += 1
            continue
        if unit == "?deg":
            if i + 1 >= len(tokens):
                return None
            nxt_tok = tokens[i + 1]
            nxt = _unit_of(nxt_tok[1:] if nxt_tok.startswith("°") else nxt_tok)
            if nxt is None:
                return None
            if nxt.startswith("?") and nxt[1:] in {"C", "F", "K"}:
                nxt = nxt[1:]
            if nxt not in {"C", "F", "K"}:
                return None
            side.units.append((nxt, True))
            side.order.append("u")
            i += 2
            continue
        side.units.append((unit, False))
        side.order.append("u")
        i += 1
    if side.links > 2:
        return None
    return side


def _attach_degrees(tokens: list[str]) -> list[str] | None:
    out: list[str] = []
    i = 0
    while i < len(tokens):
        if tokens[i] == "°":
            if i + 1 >= len(tokens):
                return None
            out.append("°" + tokens[i + 1])
            i += 2
        else:
            out.append(tokens[i])
            i += 1
    return out


def parse(text: str, lang: str | None = None) -> Conversion | None:
    """The conversion a message asks for, or None when it is not a plain conversion."""
    cleaned = _clean(text)
    if cleaned is None:
        return None
    language = _detect_language(cleaned, None)
    if language is None:
        return None
    reply = language if lang is None else lang
    if reply not in LANGUAGES:
        return None
    if _CURRENCY.search(cleaned) or _INGREDIENT.search(cleaned):
        return None
    if re.search(r"\b(?:nan|inf|infinity|infinite)\b", cleaned, re.IGNORECASE):
        return None
    if re.search(r"\d\s*(?:[eE]|\^|\*\*)\s*[-+]?\d", cleaned):
        return None

    body = cleaned.lstrip("¿¡ ").rstrip(" ?!.").strip()
    lowered = body.lower()
    for prefix in sorted(_PREFIX[language], key=len, reverse=True):
        if lowered.startswith(prefix.lower() + " "):
            body = body[len(prefix) :].strip()
            break
    for tail in _TAIL[language]:
        if body.lower().endswith(" " + tail):
            body = body[: -len(tail)].strip().rstrip(" ?!.")
            break
    body = body.rstrip(" ?!.").strip()
    if language == "uk":
        body = re.sub(r"(?<!\w)(?:за|по)\s+(?=[ЦцКкФф]ельс|[Кк]ельв|[Фф]аренг)", "", body)

    numbers = list(_NUMBER.finditer(body))
    if len(numbers) != 1:
        return None
    match = numbers[0]
    amount = _parse_number(match.group("num"), match.group("sign"), language)
    if amount is None:
        return None

    rest = body[: match.start()] + " │ " + body[match.end() :]
    rest = _replace_phrases(rest)
    # "°" glued to a unit is split by the token regex anyway.
    tokens = _TOKEN.findall(rest)
    if "".join(tokens) != re.sub(r"\s+", "", rest):
        return None
    if (
        language == "en"
        and len(tokens) >= 3
        and tokens[-1] == "in"
        and (tokens[-2].lower() in _LINK["en"] or tokens[-2] in _LINK["en"])
        and tokens[-2] != "in"
    ):
        tokens[-1] = "inch"
    if tokens.count("│") != 1 or any(t.isdigit() for t in tokens):
        return None
    cut = tokens.index("│")
    before = _attach_degrees(tokens[:cut])
    after = _attach_degrees(tokens[cut + 1 :])
    if before is None or after is None:
        return None
    left = _read_side(before, language, False)
    right = _read_side(after, language, True)
    if left is None or right is None:
        return None
    if left.links + right.links == 0:
        return None

    if not left.units and len(right.units) == 2:
        # "10 km to miles": the source is the unit right after the number.
        if right.order[0] != "u" or "l" not in right.order:
            return None
        source, target = right.units
    elif len(left.units) == 1 and len(right.units) == 1:
        if left.order[0] != "u":
            return None
        if right.order[0] == "u":
            # "how many miles is 10 km" / "скільки миль у 10 км"
            source, target = right.units[0], left.units[0]
        elif right.order[-1] == "u":
            # "скільки це 10 км у милях": the target follows a link after the source.
            source, target = right.units[0], left.units[0]
        else:
            return None
    else:
        return None

    units = [source[0], target[0]]
    degrees = [source[1], target[1]]
    resolved = _resolve(units, degrees)
    if resolved is None:
        return None
    src, dst = resolved
    fam_s, fam_t = _FAMILY_OF.get(src), _FAMILY_OF.get(dst)
    if fam_s is None or fam_t is None or fam_s != fam_t:
        return None
    if fam_s == "length" and "m" in (src, dst) and _TIME.search(cleaned):
        return None
    if amount < 0 and src not in {"C", "F", "K"}:
        return None
    return Conversion(amount, src, dst, reply)


# --- arithmetic --------------------------------------------------------------------------

_ABS_ZERO = {"C": D("-273.15"), "F": D("-459.67"), "K": D(0)}


def _to_kelvin(value: Decimal, unit: str) -> Decimal:
    if unit == "C":
        return value + D("273.15")
    if unit == "F":
        return (value - D(32)) * D(5) / D(9) + D("273.15")
    return value


def _from_kelvin(value: Decimal, unit: str) -> Decimal:
    if unit == "C":
        return value - D("273.15")
    if unit == "F":
        return (value - D("273.15")) * D(9) / D(5) + D(32)
    return value


def convert(amount: Decimal, source: str, target: str) -> Decimal | None:
    """The converted value, or None when it is below absolute zero or out of range."""
    with localcontext() as ctx:
        ctx.prec = _PREC
        if source in _ABS_ZERO:
            if amount < _ABS_ZERO[source]:
                return None
            value = _from_kelvin(_to_kelvin(amount, source), target)
        else:
            family = _FAMILY_OF[source]
            value = amount * _FACTORS[family][source] / _FACTORS[family][target]
        if abs(value) >= D(10) ** MAX_WHOLE_DIGITS:
            return None
        rounded = value.quantize(D(1).scaleb(-RESULT_DECIMALS), rounding=ROUND_HALF_UP)
        if rounded == 0 and value != 0:
            # Keep small results readable: more decimals until something shows.
            for places in range(RESULT_DECIMALS + 1, 16):
                rounded = value.quantize(D(1).scaleb(-places), rounding=ROUND_HALF_UP)
                if rounded != 0:
                    break
            if rounded == 0:
                return None
        return rounded


def _format(value: Decimal, lang: str) -> str:
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    if text in {"-0", ""}:
        text = "0"
    if lang in {"uk", "es"}:
        text = text.replace(".", ",")
    if lang == "uk":
        text = text.replace("-", "−")
    return text


_BELOW = {
    "uk": "Це нижче за абсолютний нуль ({limit}), тож такої температури не буває.",
    "en": "That is below absolute zero ({limit}), so there is no such temperature.",
    "es": "Eso está por debajo del cero absoluto ({limit}), así que esa temperatura no existe.",
}
_LIMIT = {"C": "−273,15 °C", "F": "−459,67 °F", "K": "0 K"}
_LIMIT_EN = {"C": "-273.15 °C", "F": "-459.67 °F", "K": "0 K"}


def quick_answer(text: str, lang: str | None = None) -> str | None:
    """A fixed answer for a message that is only a unit conversion, else None.

    None while the flag is off, and for anything that is not a plain conversion
    in Ukrainian, English or Spanish; the model then answers as before. A
    temperature below absolute zero gets an honest refusal.
    """
    if not enabled():
        return None
    found = parse(text, lang)
    if found is None:
        return None
    language = found.lang
    if found.source in _ABS_ZERO and found.amount < _ABS_ZERO[found.source]:
        limit = (_LIMIT_EN if language == "en" else _LIMIT)[found.source]
        return _BELOW[language].format(limit=limit)
    value = convert(found.amount, found.source, found.target)
    if value is None:
        return None
    left = f"{_format(found.amount, language)} {_show(found.source, language)}"
    right = f"{_format(value, language)} {_show(found.target, language)}"
    return f"{left} = {right}"


__all__ = ["FLAG_ENVS", "Conversion", "convert", "enabled", "parse", "quick_answer"]
