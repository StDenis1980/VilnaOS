# SPDX-License-Identifier: GPL-3.0-or-later
"""D289: numbers in the formats of the ten main languages (uk en es pl de fr it ro cs lt).

Three modules read numbers, and each meets the same locale formats:

* ``gloxi.numbers`` takes numbers, dates, times, percentages and formulas out of a text
  before a translator sees it and puts them back afterwards; a value must go out as one
  marker, or the translator sees its pieces and may change or reorder them;
* ``gloxi.calc_words`` reads short arithmetic questions in words and must never answer
  with a wrong number: either the right one, or None (the model answers then);
* ``gloxi.own.calc`` evaluates the expression and must never return a wrong number.

Covered: decimal comma and dot, mixed and grouped separators, thousands spaces (ASCII,
no-break, narrow no-break, thin), apostrophes, percentages (sign, space before %, word
forms, decimal percentages, increase and decrease), numbers and operations in words,
date-like, time-like, phone, version and IP strings at the boundary of the calculator
(only that they are not computed as arithmetic; date parsing itself is not tested here),
and hostile input (huge exponents, long strings, Unicode digits and operators, invisible
and bidirectional characters, division by zero, NaN and infinity).

A test marked ``xfail(strict=True)`` records a defect found while writing this file: it
asserts the correct behaviour and fails today, and turns red once the defect is fixed.
Everything is local, offline and invented; Python 3.11+ and pytest only.
"""

from __future__ import annotations

import re
import time
from decimal import Decimal

import pytest

from gloxi.calc_words import expression, quick_answer
from gloxi.numbers import mask, unmask
from gloxi.own.calc import calculate_report

LANGS = ("uk", "en", "es", "pl", "de", "fr", "it", "ro", "cs", "lt")

NBSP = "\u00a0"
NNBSP = "\u202f"
THIN = "\u2009"
RSQUO = "\u2019"
MINUS = "\u2212"

# "What is 3 <plus> 4?" and "What is 7 <times> 8?" in the ten languages.
PLUS_QUESTIONS = {
    "uk": "Скільки буде 3 плюс 4?",
    "en": "What is 3 plus 4?",
    "es": "¿Cuánto es 3 más 4?",
    "pl": "Ile to jest 3 plus 4?",
    "de": "Wie viel ist 3 plus 4?",
    "fr": "Combien font 3 plus 4 ?",
    "it": "Quanto fa 3 più 4?",
    "ro": "Cât face 3 plus 4?",
    "cs": "Kolik je 3 plus 4?",
    "lt": "Kiek yra 3 plius 4?",
}
TIMES_QUESTIONS = {
    "uk": "Скільки буде 7 помножити на 8?",
    "en": "What is 7 times 8?",
    "es": "¿Cuánto es 7 por 8?",
    "pl": "Ile to jest 7 razy 8?",
    "de": "Wie viel ist 7 mal 8?",
    "fr": "Combien font 7 fois 8 ?",
    "it": "Quanto fa 7 per 8?",
    "ro": "Cât face 7 ori 8?",
    "cs": "Kolik je 7 krát 8?",
    "lt": "Kiek yra 7 padauginta iš 8?",
}
DIVIDED_QUESTIONS = {
    "uk": "Скільки буде 84 поділити на 7?",
    "en": "What is 84 divided by 7?",
    "es": "¿Cuánto es 84 dividido entre 7?",
    "pl": "Ile to jest 84 podzielone przez 7?",
    "de": "Wie viel ist 84 geteilt durch 7?",
    "fr": "Combien font 84 divisé par 7 ?",
    "it": "Quanto fa 84 diviso per 7?",
    "ro": "Cât face 84 împărțit la 7?",
    "cs": "Kolik je 84 děleno 7?",
    "lt": "Kiek yra 84 padalinta iš 7?",
}
MINUS_QUESTIONS = {
    "uk": "Скільки буде 9 мінус 4?",
    "en": "What is 9 minus 4?",
    "es": "¿Cuánto es 9 menos 4?",
    "pl": "Ile to jest 9 minus 4?",
    "de": "Wie viel ist 9 minus 4?",
    "fr": "Combien font 9 moins 4 ?",
    "it": "Quanto fa 9 meno 4?",
    "ro": "Cât face 9 minus 4?",
    "cs": "Kolik je 9 minus 4?",
    "lt": "Kiek yra 9 minus 4?",
}
# "What is 15 % of 200?" with the percent sign, in the ten languages.
PERCENT_SIGN_QUESTIONS = {
    "uk": "Скільки буде 15% від 200?",
    "en": "What is 15% of 200?",
    "es": "¿Cuánto es el 15% de 200?",
    "pl": "Ile to jest 15% z 200?",
    "de": "Wie viel sind 15% von 200?",
    "fr": "Combien font 15 % de 200 ?",
    "it": "Quanto fa il 15% di 200?",
    "ro": "Cât este 15% din 200?",
    "cs": "Kolik je 15% z 200?",
    "lt": "Kiek yra 15% nuo 200?",
}
# The same question with the word for percent, as people write it.
PERCENT_WORD_QUESTIONS = {
    "uk": ("Скільки буде 15 відсотків від 200?",),
    "en": ("What is 15 percent of 200?", "What is 15 per cent of 200?"),
    "es": ("¿Cuánto es el 15 por ciento de 200?",),
    "pl": ("Ile to jest 15 procent z 200?",),
    "de": ("Wie viel sind 15 Prozent von 200?",),
    "fr": ("Combien font 15 pour cent de 200 ?",),
    "it": ("Quanto fa il 15 per cento di 200?", "Quanto fa il 15 percento di 200?"),
    "ro": ("Cât este 15 la sută din 200?", "Cât este 15 procente din 200?"),
    "cs": ("Kolik je 15 procent z 200?",),
    "lt": ("Kiek yra 15 procentų nuo 200?",),
}
INCREASE_ORDERS = {
    "uk": "Збільш 200 на 15%",
    "en": "Increase 200 by 15%",
    "es": "Aumenta 200 en un 15%",
    "pl": "Zwiększ 200 o 15%",
    "de": "Erhöhe 200 um 15%",
    "fr": "Augmente 200 de 15%",
    "it": "Aumenta 200 del 15%",
    "ro": "Mărește 200 cu 15%",
    "cs": "Zvyš 200 o 15%",
    "lt": "Padidink 200 15%",
}
DECREASE_ORDERS = {
    "uk": "Зменш 200 на 20%",
    "en": "Decrease 200 by 20%",
    "es": "Disminuye 200 en un 20%",
    "pl": "Zmniejsz 200 o 20%",
    "de": "Verringere 200 um 20%",
    "fr": "Diminue 200 de 20%",
    "it": "Diminuisci 200 del 20%",
    "ro": "Micșorează 200 cu 20%",
    "cs": "Sniž 200 o 20%",
    "lt": "Sumažink 200 20%",
}
# "seven times eight" in words.
WORD_TIMES_QUESTIONS = {
    "uk": "Скільки буде сім помножити на вісім?",
    "en": "What is seven times eight?",
    "es": "¿Cuánto es siete por ocho?",
    "pl": "Ile to jest siedem razy osiem?",
    "de": "Wie viel ist sieben mal acht?",
    "fr": "Combien font sept fois huit ?",
    "it": "Quanto fa sette per otto?",
    "ro": "Cât face șapte ori opt?",
    "cs": "Kolik je sedm krát osm?",
    "lt": "Kiek yra septyni padauginta iš aštuonių?",
}
# A sentence with a grouped number, a decimal comma or dot, and a percentage.
LOCALE_SENTENCES = {
    "uk": "Населення міста 1 234 567 осіб, ціна 3,50, знижка 15 %.",
    "en": "The town has 1,234,567 people, the price is 3.50, the discount is 15%.",
    "es": "En la ciudad viven 1.234.567 habitantes, el precio es 3,50, el descuento es 15 %.",
    "pl": "Miasto ma 1 234 567 mieszkańców, cena to 3,50, rabat to 15%.",
    "de": "Die Stadt hat 1.234.567 Einwohner, der Preis ist 3,50, der Rabatt ist 15 %.",
    "fr": "La ville compte 1 234 567 habitants, le prix est 3,50, la remise est de 15 %.",
    "it": "La città ha 1.234.567 abitanti, il prezzo è 3,50, lo sconto è del 15%.",
    "ro": "Orașul are 1.234.567 de locuitori, prețul este 3,50, reducerea este de 15%.",
    "cs": "Město má 1 234 567 obyvatel, cena je 3,50, sleva je 15 %.",
    "lt": "Mieste gyvena 1 234 567 gyventojai, kaina 3,50, nuolaida 15 %.",
}


def _digits(text: str) -> list[str]:
    """The digit runs of ``text`` outside the markers."""
    return re.findall(r"\d+", re.sub(r"\{\d+\}", "", text))


def _round_trip(text: str) -> None:
    masked = mask(text)
    if masked.values:
        assert unmask(masked, masked.text) == text


def _answered(message: str) -> Decimal | None:
    """The number the fixed answer gives, or None when the question goes to the model."""
    answer = quick_answer(message, "en")
    if answer is None:
        return None
    tail = answer.rsplit("=", 1)[-1].strip().split()[0]
    return Decimal(tail.replace(",", "."))


def _right_or_unanswered(message: str, expected: str) -> None:
    got = _answered(message)
    assert got is None or got == Decimal(expected), f"{message!r} answered {got}, not {expected}"


def _calc(expr: str) -> Decimal | None:
    report = calculate_report(expr)
    assert "Traceback" not in str(report)
    return Decimal(str(report["result"])) if report["status"] == "done" else None


def _calc_right_or_refused(expr: str, expected: str) -> None:
    got = _calc(expr)
    assert got is None or got == Decimal(expected), f"{expr!r} gave {got}, not {expected}"


# --- the ten languages are all covered ---------------------------------------------------


def test_every_table_covers_the_ten_languages():
    for table in (
        PLUS_QUESTIONS,
        TIMES_QUESTIONS,
        DIVIDED_QUESTIONS,
        MINUS_QUESTIONS,
        PERCENT_SIGN_QUESTIONS,
        PERCENT_WORD_QUESTIONS,
        INCREASE_ORDERS,
        DECREASE_ORDERS,
        WORD_TIMES_QUESTIONS,
        LOCALE_SENTENCES,
    ):
        assert tuple(sorted(table)) == tuple(sorted(LANGS))


# --- gloxi.numbers: a value goes out as one marker ---------------------------------------

GROUPED_WHOLE = [
    f"1{NBSP}234",
    f"1{NNBSP}234",
    "1'234",
    f"12{NBSP}345{NBSP}678",
    f"12{NNBSP}345{NNBSP}678",
    "12'345'678",
    f"1{NBSP}234{NBSP}567,89",
    f"1{NNBSP}234{NNBSP}567,89",
    "1'234'567.89",
    "1.234.567",
    "1,234,567",
    "1.234.567,89",
    "1,234,567.89",
    "1.234,56",
    "1,234.56",
]


@pytest.mark.parametrize("number", GROUPED_WHOLE)
def test_a_grouped_number_is_one_marker(number):
    masked = mask(f"Total: {number} units.")
    assert masked.values == (number,)
    _round_trip(f"Total: {number} units.")


SPACE_SPLIT = pytest.mark.xfail(
    strict=True, reason="D289-N1: an ASCII space between thousands splits the number"
)
THIN_SPLIT = pytest.mark.xfail(
    strict=True, reason="D289-N2: a thin space U+2009 between thousands splits the number"
)
APOS_SPLIT = pytest.mark.xfail(
    strict=True,
    reason="D289-N3: a typographic apostrophe U+2019 between thousands splits the number",
)
GROUPED_SPLIT = [
    pytest.param("1 234", marks=SPACE_SPLIT),
    pytest.param("1 234 567", marks=SPACE_SPLIT),
    pytest.param("12 345 678,90", marks=SPACE_SPLIT),
    pytest.param(f"1{THIN}234", marks=THIN_SPLIT),
    pytest.param(f"1{THIN}234{THIN}567", marks=THIN_SPLIT),
    pytest.param(f"1{RSQUO}234", marks=APOS_SPLIT),
    pytest.param(f"1{RSQUO}234{RSQUO}567", marks=APOS_SPLIT),
]


@pytest.mark.parametrize("number", GROUPED_SPLIT)
def test_a_grouped_number_with_a_space_or_apostrophe_is_one_marker(number):
    masked = mask(f"Total: {number} units.")
    assert masked.values == (number,)
    _round_trip(f"Total: {number} units.")


PLAIN_VALUES = [
    "3,14",
    "3.14",
    "0,5",
    "0.5",
    "1,234",
    "1.234",
    "1.2345",
    "1,2345",
    "12,50",
    "12.50",
    "3,14159265358979",
    "3.14159265358979",
]


@pytest.mark.parametrize("number", PLAIN_VALUES)
def test_a_decimal_with_comma_or_dot_is_one_marker(number):
    assert mask(f"Value {number} here").values == (number,)


PERCENT_VALUES = [
    "15%",
    "15 %",
    f"15{NBSP}%",
    f"15{NNBSP}%",
    f"15{THIN}%",
    "12,5%",
    "12.5%",
    "12,5 %",
    "12.5 %",
    "0,5%",
    "0.5%",
    "100%",
    "0%",
    "15‰",
]


@pytest.mark.parametrize("value", PERCENT_VALUES)
def test_a_percentage_is_one_marker_with_its_sign(value):
    assert mask(f"A rate of {value} applies").values == (value,)


PERCENT_OUTSIDE = pytest.mark.xfail(
    strict=True, reason="D289-N4: the % after an expression is left outside the marker"
)
PERCENT_EXPRESSIONS = [
    pytest.param(text, marks=PERCENT_OUTSIDE)
    for text in ("200 + 15%", "200 - 20%", "200+15%", "200-20%", "200 + 15 %", "200 * 15%")
]


@pytest.mark.parametrize("text", PERCENT_EXPRESSIONS)
def test_a_percent_sign_after_an_expression_stays_inside_the_marker(text):
    masked = mask(f"Price {text} today")
    assert "%" not in masked.text, masked
    _round_trip(f"Price {text} today")


def test_a_percent_sign_before_an_expression_stays_with_its_number():
    assert mask("Take 15% + 200").values == ("15%", "200")
    assert mask("Take 15% of 200").values == ("15%", "200")


SIGN_OUTSIDE = pytest.mark.xfail(
    strict=True, reason="D289-N5: the sign before a number is left outside the marker"
)
SIGNED_VALUES = [
    pytest.param(text, value, marks=SIGN_OUTSIDE)
    for text, value in (
        ("-5", "-5"),
        (f"{MINUS}5", f"{MINUS}5"),
        ("-1,5", "-1,5"),
        ("-15%", "-15%"),
        (f"{MINUS}15%", f"{MINUS}15%"),
        ("-40 °C", "-40 °C"),
        (f"{MINUS}40°C", f"{MINUS}40°C"),
    )
]


@pytest.mark.parametrize(("text", "value"), SIGNED_VALUES)
def test_a_sign_before_a_number_is_inside_the_marker(text, value):
    assert mask(f"Result {text} today").values == (value,)


DATE_LIKE_VALUES = [
    "25.12.2026",
    "25/12/2026",
    "2026-12-25",
    "12/25/2026",
    "2026/12/25",
    "25.12.26",
    "12-25-2026",
    "25-12-2026",
    "01/05/2026",
    "12.03",
    "14:30",
    "14:30:45",
    "1.2.3",
    "2.3.1",
    "192.168.0.1",
    "10.0.0.1/24",
    "044-000-00-00",
]


@pytest.mark.parametrize("value", DATE_LIKE_VALUES)
def test_a_date_time_version_ip_or_phone_is_one_marker(value):
    text = f"See {value} in the note"
    assert mask(text).values == (value,)
    _round_trip(text)


@pytest.mark.parametrize("lang", LANGS)
def test_locale_sentences_come_back_unchanged_and_leave_no_digit_visible(lang):
    text = LOCALE_SENTENCES[lang]
    masked = mask(text)
    assert masked.values
    _round_trip(text)
    # Grouped with dots or commas the number is one marker; with spaces it is split today
    # (D289-N1), so only the round trip is asserted for every language.
    if lang in ("en", "es", "de", "it", "ro"):
        assert not _digits(masked.text)


DATED_MONTH_MASKED = [
    pytest.param(
        text,
        marks=pytest.mark.xfail(
            strict=True,
            reason="D289-N6: a day before a Czech or German month name is masked",
        ),
    )
    for text in (
        "25. prosince 2026",
        "25. prosince",
        "3. června",
        "25. Dezember 2026",
        "25. Dezember",
        "am 3. Dezember",
    )
] + [
    pytest.param(
        text,
        marks=pytest.mark.xfail(
            strict=True,
            reason="D289-N6: a day beside a Lithuanian or ordinal Ukrainian month is masked",
        ),
    )
    for text in ("3 kovą", "kovo 3 d.", "3-тє березня", "3-го березня")
]


@pytest.mark.parametrize("text", DATED_MONTH_MASKED)
def test_a_day_beside_its_month_name_is_left_to_the_translator(text):
    # numbers.py leaves such a text unmasked so the translator can inflect the month.
    assert mask(text).values == ()


@pytest.mark.parametrize(
    "text",
    [
        "3 March",
        "March 3, 2026",
        "3 березня",
        "25 grudnia 2026",
        "3 marca",
        "le 25 décembre 2026",
        "25 dicembre 2026",
        "25 decembrie 2026",
        "25 de diciembre de 2026",
        "3. März",
        "3. března 2026",
    ],
)
def test_a_day_beside_a_known_month_name_is_left_to_the_translator(text):
    assert mask(text).values == ()


def test_markers_never_change_a_value_even_when_it_is_split():
    for text in ("Population 1 000 000 people", "Call +34 600 000 000", "At 14h30 sharp"):
        _round_trip(text)


HOSTILE_TEXTS = [
    "\u202e123",
    "123\u202c",
    "\u2066123\u2069",
    "1\u200b000",
    "1\u00ad000",
    "1\ufeff000",
    "1\x00000",
    "1\x07000",
    "\uff11\uff12\uff13",
    "\u0661\u0662\u0663",
    "9" * 5000,
    "1," * 2000 + "1",
    "(" * 500 + "1" + ")" * 500,
    "",
    "no digits here",
]


@pytest.mark.parametrize("text", HOSTILE_TEXTS)
def test_hostile_texts_are_masked_without_error_and_come_back(text):
    started = time.monotonic()
    masked = mask(text)
    assert time.monotonic() - started < 5
    if masked.values:
        assert unmask(masked, masked.text) == text
    else:
        assert masked.text == text


def test_a_lost_or_doubled_marker_is_refused_for_locale_numbers():
    masked = mask("Total 1.234,56 and 3,14")
    assert unmask(masked, masked.text) == "Total 1.234,56 and 3,14"
    assert unmask(masked, "{1}") is None
    assert unmask(masked, "{1} {1}") is None
    assert unmask(masked, "{1} {2} {3}") is None


# --- gloxi.calc_words: the right number or none ------------------------------------------


@pytest.mark.parametrize("lang", LANGS)
def test_plus_times_divided_and_minus_in_every_language(lang):
    assert _answered(PLUS_QUESTIONS[lang]) == 7, lang
    assert _answered(TIMES_QUESTIONS[lang]) == 56, lang
    assert _answered(DIVIDED_QUESTIONS[lang]) == 12, lang
    assert _answered(MINUS_QUESTIONS[lang]) == 5, lang


@pytest.mark.parametrize("lang", LANGS)
def test_seven_times_eight_in_words_in_every_language(lang):
    assert _answered(WORD_TIMES_QUESTIONS[lang]) == 56, lang


@pytest.mark.parametrize("lang", LANGS)
def test_percent_sign_of_a_number_in_every_language(lang):
    assert _answered(PERCENT_SIGN_QUESTIONS[lang]) == 30, lang


ES_POR_CIENTO = pytest.mark.xfail(
    strict=True,
    reason="D289-W1: Spanish 'por ciento' is read as 'por' (times): 15 * 200 = 3000",
)
IT_PER_CENTO = pytest.mark.xfail(
    strict=True,
    reason="D289-W1: Italian 'per cento' is read as 'per' (times): 15 * 200 = 3000",
)
PERCENT_WORD_CASES = [
    ("uk", "Скільки буде 15 відсотків від 200?"),
    ("en", "What is 15 percent of 200?"),
    ("en", "What is 15 per cent of 200?"),
    pytest.param("es", "¿Cuánto es el 15 por ciento de 200?", marks=ES_POR_CIENTO),
    ("pl", "Ile to jest 15 procent z 200?"),
    ("de", "Wie viel sind 15 Prozent von 200?"),
    ("fr", "Combien font 15 pour cent de 200 ?"),
    pytest.param("it", "Quanto fa il 15 per cento di 200?", marks=IT_PER_CENTO),
    ("it", "Quanto fa il 15 percento di 200?"),
    ("ro", "Cât este 15 la sută din 200?"),
    ("ro", "Cât este 15 procente din 200?"),
    ("cs", "Kolik je 15 procent z 200?"),
    ("lt", "Kiek yra 15 procentų nuo 200?"),
]


@pytest.mark.parametrize(("lang", "question"), PERCENT_WORD_CASES)
def test_percent_in_words_of_a_number_in_every_language(lang, question):
    _right_or_unanswered(question, "30")


DECIMAL_PERCENT_WORD_CASES = [
    pytest.param(
        "¿Cuánto es el 12,5 por ciento de 200?",
        marks=pytest.mark.xfail(
            strict=True,
            reason="D289-W1: Spanish 'por ciento' is read as 'por' (times): 12.5 * 200 = 2500",
        ),
    ),
    pytest.param(
        "Quanto fa il 12,5 per cento di 200?",
        marks=pytest.mark.xfail(
            strict=True,
            reason="D289-W1: Italian 'per cento' is read as 'per' (times): 12.5 * 200 = 2500",
        ),
    ),
]


@pytest.mark.parametrize("question", DECIMAL_PERCENT_WORD_CASES)
def test_decimal_percent_in_words_is_not_a_product(question):
    _right_or_unanswered(question, "25")


@pytest.mark.parametrize("lang", LANGS)
def test_increase_and_decrease_by_a_percent_in_every_language(lang):
    assert _answered(INCREASE_ORDERS[lang]) == 230, lang
    assert _answered(DECREASE_ORDERS[lang]) == 160, lang


DECIMAL_QUESTIONS = [
    ("What is 3,14 plus 2?", "5.14"),
    ("What is 3.14 plus 2?", "5.14"),
    ("Скільки буде 1,5 помножити на 2?", "3"),
    ("Wie viel ist 1,5 mal 2?", "3"),
    ("What is 1,5 times 2?", "3"),
    ("What is 1.5 times 2?", "3"),
    ("What is 0,1 plus 0,2?", "0.3"),
    ("What is 0.1 plus 0.2?", "0.3"),
    ("What is 3,5 plus 4,5?", "8"),
    ("What is 3.5 plus 4.5?", "8"),
    ("What is 12,50 plus 1?", "13.5"),
    ("What is 12.50 plus 1?", "13.5"),
    ("What is 2,5 divided by 0,5?", "5"),
    ("What is 2.5 divided by 0.5?", "5"),
    ("What is 12.03 plus 1?", "13.03"),
]


@pytest.mark.parametrize(("question", "expected"), DECIMAL_QUESTIONS)
def test_decimal_comma_and_dot_in_questions(question, expected):
    assert _answered(question) == Decimal(expected)


MIXED_SEPARATOR_QUESTIONS = [
    "What is 1.234,56 plus 1?",
    "What is 1,234.56 plus 1?",
    "What is 1.234,5 plus 1?",
    "What is 1,234.5 plus 1?",
    "What is 1,5,5 plus 1?",
    "What is 1.5.5 plus 1?",
    "What is 1,,5 plus 1?",
    "What is 1..5 plus 1?",
    "What is 1.23,4 plus 1?",
    "What is 5,. plus 1?",
    "What is 5., plus 1?",
]


@pytest.mark.parametrize("question", MIXED_SEPARATOR_QUESTIONS)
def test_mixed_or_repeated_separators_go_to_the_model(question):
    assert expression(question) is None
    assert quick_answer(question) is None


GROUPED_QUESTIONS = [
    ("What is 1 000 plus 1?", "1001"),
    (f"What is 1{NBSP}000 plus 1?", "1001"),
    (f"What is 1{NNBSP}000 plus 1?", "1001"),
    (f"What is 1{THIN}000 plus 1?", "1001"),
    ("What is 1'000 plus 1?", "1001"),
    (f"What is 1{RSQUO}000 plus 1?", "1001"),
    ("What is 1 000 000 plus 1?", "1000001"),
    ("What is 1.000.000 plus 1?", "1000001"),
    ("What is 1,000,000 plus 1?", "1000001"),
    ("What is 1 234,56 plus 1?", "1235.56"),
    (f"What is 1{NBSP}234,56 plus 1?", "1235.56"),
    ("What is 1 000 000 divided by 2?", "500000"),
    ("What is 1.000.000 divided by 2?", "500000"),
    ("What is 1,000,000 divided by 2?", "500000"),
    ("What is 15% of 1 000?", "150"),
]


@pytest.mark.parametrize(("question", "expected"), GROUPED_QUESTIONS)
def test_thousands_separators_are_never_misread(question, expected):
    # Today these go to the model (None); they must never be read as another number.
    _right_or_unanswered(question, expected)


AMBIGUOUS_GROUP_QUESTIONS = [
    ("What is 1,000 plus 1?", "2"),
    ("What is 1.000 plus 1?", "2"),
    ("What is 1,000 times 2?", "2"),
    ("What is 3 times 1,000?", "3"),
    ("What is 1,000 divided by 2?", "0.5"),
    ("What is 15% of 1,000?", "0.15"),
    ("What is 15% of 1.000?", "0.15"),
]


@pytest.mark.parametrize(("question", "expected"), AMBIGUOUS_GROUP_QUESTIONS)
def test_one_separator_before_three_digits_is_read_as_a_decimal(question, expected):
    # "1,000" is 1000 in English and 1 in most other languages; the rules read a decimal
    # separator, as own.calc documents. Recorded as an ambiguity, not asserted as a defect.
    assert _answered(question) == Decimal(expected)


DECIMAL_PERCENT_QUESTIONS = [
    ("What is 12,5% of 200?", "25"),
    ("What is 12.5% of 200?", "25"),
    ("What is 12,5 percent of 200?", "25"),
    ("What is 12.5 percent of 200?", "25"),
    ("What is 0,5 percent of 200?", "1"),
    ("What is 0.5% of 200?", "1"),
    ("What is 15 % of 200?", "30"),
    (f"What is 15{NBSP}% of 200?", "30"),
    (f"What is 15{NNBSP}% of 200?", "30"),
    ("What is 10 percent of 200?", "20"),
    ("What is ten percent of two hundred?", "20"),
    ("Wie viel sind 10 Prozent von 200?", "20"),
    ("What is 100% of 200?", "200"),
    ("What is 0% of 200?", "0"),
    ("What is 150% of 200?", "300"),
    ("What is 15% of 0?", "0"),
]


@pytest.mark.parametrize(("question", "expected"), DECIMAL_PERCENT_QUESTIONS)
def test_decimal_percentages_and_spaces_before_the_sign(question, expected):
    assert _answered(question) == Decimal(expected)


PLUS_MINUS_PERCENT_QUESTIONS = [
    ("What is 200 + 15%?", "230"),
    ("What is 200 plus 15%?", "230"),
    ("What is 200 - 20%?", "160"),
    ("What is 200 minus 20%?", "160"),
    ("Скільки буде 200 плюс 15%?", "230"),
    ("Скільки буде 200 мінус 20%?", "160"),
    ("What is 200 plus 15 percent?", "230"),
    ("What is 200 minus 20 percent?", "160"),
    ("Increase 200 by 15 percent", "230"),
    ("Decrease 200 by 20 percent", "160"),
]


@pytest.mark.parametrize(("question", "expected"), PLUS_MINUS_PERCENT_QUESTIONS)
def test_plus_or_minus_a_percent_is_never_answered_wrongly(question, expected):
    # Not read today (None): the model answers. A fixed answer would have to be the right one.
    _right_or_unanswered(question, expected)


SIGN_DROPPED = pytest.mark.xfail(
    strict=True, reason="D289-W2: a minus sign before a number is dropped"
)
SIGNED_QUESTIONS = [
    pytest.param(question, expected, marks=SIGN_DROPPED)
    for question, expected in (
        ("What is -3 plus 5?", "2"),
        (f"What is {MINUS}3 plus 5?", "2"),
        ("What is minus 3 plus 5?", "2"),
        ("What is minus three plus five?", "2"),
        ("What is negative 3 plus 5?", "2"),
        ("Скільки буде мінус 3 плюс 5?", "2"),
        ("What is minus seven plus eight?", "1"),
        ("What is 3 times -4?", "-12"),
        ("What is 15% of -200?", "-30"),
        ("What is -15% of 200?", "-30"),
    )
]


@pytest.mark.parametrize(("question", "expected"), SIGNED_QUESTIONS)
def test_a_minus_sign_before_a_number_is_kept(question, expected):
    _right_or_unanswered(question, expected)


def test_a_minus_after_the_operator_is_not_answered_wrongly():
    for question in ("What is 5 plus -3?", "What is 5 minus -3?", "What is 5 - -3?"):
        assert quick_answer(question) is None


LEADING_DROPPED = pytest.mark.xfail(
    strict=True,
    reason="D289-W3: a decimal separator before the first digit is dropped (.5 is read as 5)",
)
LEADING_SEPARATOR_QUESTIONS = [
    pytest.param(question, expected, marks=LEADING_DROPPED)
    for question, expected in (
        ("What is ,5 plus ,5?", "1"),
        ("What is ,5 plus 1?", "1.5"),
        ("What is .5 plus 1?", "1.5"),
        ("What is .5 plus 1.5?", "2"),
        ("What is .5 plus 2?", "2.5"),
        ("What is .5 times 2?", "1"),
        ("What is 2 times .5?", "1"),
        ("What is .5 divided by 2?", "0.25"),
        ("What is 1 divided by .5?", "2"),
        ("What is 1 plus ,5?", "1.5"),
        ("Скільки буде ,5 плюс 1?", "1.5"),
        ("Wie viel ist ,5 plus 1?", "1.5"),
        ("What is .5% of 200?", "1"),
        ("What is ,5% of 200?", "1"),
    )
]


@pytest.mark.parametrize(("question", "expected"), LEADING_SEPARATOR_QUESTIONS)
def test_a_leading_decimal_separator_is_not_dropped(question, expected):
    _right_or_unanswered(question, expected)


def test_a_leading_separator_on_both_numbers_goes_to_the_model():
    assert quick_answer("What is .5 plus .5?") is None
    assert quick_answer("What is .25 plus .25?") is None


SLASH_DATE_WORDS = pytest.mark.xfail(
    strict=True, reason="D289-W4: a date written with slashes is answered as a division"
)
SLASH_DATE_QUESTIONS = [
    "What is 01/05/2026?",  # leading zeros: calculate refuses it, so no answer
    *[
        pytest.param(question, marks=SLASH_DATE_WORDS)
        for question in (
            "What is 25/12/2026?",
            "What is 12/25/2026?",
            "What is 2026/12/25?",
            "What is 25/12/2026 plus 1?",
            "What is 12/25/2026 plus 1?",
            "Скільки буде 25/12/2026?",
            "Ile to jest 25/12/2026?",
            "Kolik je 25/12/2026?",
            "Wie viel ist 25/12/2026?",
            "¿Cuánto es 25/12/2026?",
            "Combien font 25/12/2026 ?",
            "Quanto fa 25/12/2026?",
            "Cât face 25/12/2026?",
            "Kiek yra 25/12/2026?",
        )
    ],
]


@pytest.mark.parametrize("question", SLASH_DATE_QUESTIONS)
def test_a_date_with_slashes_is_not_answered_as_a_division(question):
    assert quick_answer(question) is None, quick_answer(question)


TIME_WORDS = pytest.mark.xfail(
    strict=True, reason="D289-W5: a time written with a colon is answered as a division"
)
TIME_QUESTIONS = [
    "What is 09:05?",  # leading zero: calculate refuses it, so no answer
    *[
        pytest.param(question, marks=TIME_WORDS)
        for question in (
            "What is 14:30?",
            "What is 14:30 plus 1?",
            "What is 14:30 minus 1?",
            "What is 14:30 plus 1:15?",
            "Скільки буде 14:30?",
        )
    ],
]


@pytest.mark.parametrize("question", TIME_QUESTIONS)
def test_a_time_with_a_colon_is_not_answered_as_a_division(question):
    assert quick_answer(question) is None, quick_answer(question)


NOT_ARITHMETIC_QUESTIONS = [
    "What is 2026-12-25?",
    "What is 2026-12-25 plus 1?",
    "What is 2026-12-25 minus 1?",
    "What is 25.12.2026?",
    "What is 25.12.2026 plus 1?",
    "What is 25-12-2026?",
    "What is 12-5-2026?",
    "What is 1-2-3?",
    "What is 25.12.2026 on Monday?",
    "What is version 1.2.3?",
    "What is 192.168.0.1?",
    "What is +34 600 000 000?",
    "What is 3 plus 4 on 25.12.2026?",
    "What is 3 plus 4 on 25/12/2026?",
    "What is 3 plus 4 on 2026-12-25?",
    "What is 2026-12-18 to the power 3?",
]


@pytest.mark.parametrize("question", NOT_ARITHMETIC_QUESTIONS)
def test_dates_versions_addresses_and_phones_in_words_are_not_computed(question):
    assert expression(question) is None
    assert quick_answer(question) is None


def test_division_by_zero_in_words_is_left_to_the_model():
    assert quick_answer("What is 10 divided by 0?") is None
    assert quick_answer("What is 7 divided by 0?") is None
    assert quick_answer("What is 1/0?") is None


UNICODE_OPERATOR_QUESTIONS = [
    ("What is 2×3?", "6"),
    ("What is 8÷2?", "4"),
    ("What is 3 × 4?", "12"),
    ("What is 3 ÷ 4?", "0.75"),
    ("What is 3 x 4?", "12"),
    ("What is 2x3?", "6"),
    ("What is 3 + 4?", "7"),
    ("What is 9 minus 4?", "5"),
    ("What is 3 * 4 + 5?", "17"),
    ("What is 3*4+5?", "17"),
    ("What is 3 + 4 * 5?", "23"),
    ("What is 1/2 plus 1/4?", "0.75"),
    ("What is 3/4 times 8?", "6"),
]


@pytest.mark.parametrize(("question", "expected"), UNICODE_OPERATOR_QUESTIONS)
def test_unicode_and_ascii_operators_in_questions(question, expected):
    assert _answered(question) == Decimal(expected)


def test_fullwidth_digits_are_read_as_digits():
    assert _answered("What is \uff13 plus \uff14?") == 7


def test_arabic_indic_digits_go_to_the_model():
    assert quick_answer("What is \u0663 plus \u0664?") is None


HOSTILE_QUESTIONS = [
    "What is 3\u200b plus 4?",
    "What is 3\u00ad plus 4?",
    "What is 3\u2060 plus 4?",
    "What is 3\ufeff plus 4?",
    "What is 3\u202e plus 4?",
    "What is 3 plus 4?\x00",
    "What is 3 plus\n4?",
    "What is (3 + 4) times 5?",
    "What is (3+4)*5?",
    "What is 2^3?",
    "What is 2 ** 3?",
    "What is " + "9" * 190 + " plus 1?",
    "What is 3 plus 4? " + "x" * 300,
    "",
    "?",
    "What is?",
]


@pytest.mark.parametrize("question", HOSTILE_QUESTIONS)
def test_hostile_questions_never_raise_and_never_answer_wrongly(question):
    started = time.monotonic()
    try:
        answer = quick_answer(question)
    except Exception as exc:  # pragma: no cover - a crash is the defect
        pytest.fail(f"{question!r} raised {type(exc).__name__}: {exc}")
    assert time.monotonic() - started < 5
    assert answer is None or isinstance(answer, str)


def test_a_huge_exponent_in_words_is_not_answered():
    assert quick_answer("What is 2 to the power of 999999?") is None
    assert quick_answer("What is 10 to the power of 20?") is None


def test_a_very_long_number_in_words_is_not_answered():
    assert quick_answer("What is " + "9" * 150 + " plus 1?") is None


# --- gloxi.own.calc: the right number or a refusal ---------------------------------------


@pytest.mark.parametrize(
    ("expr", "expected"),
    [
        ("3,14", "3.14"),
        ("3.14", "3.14"),
        ("3,14 + 2,86", "6"),
        ("3.14 + 2.86", "6"),
        ("0,5 * 10", "5"),
        ("0.5 * 10", "5"),
        (",5", "0.5"),
        (".5", "0.5"),
        ("1,5% of 200", "3"),
        ("1.5% of 200", "3"),
        ("12,50", "12.5"),
        ("12.50", "12.5"),
        ("1,2345", "1.2345"),
        ("1.2345", "1.2345"),
    ],
)
def test_calc_decimal_comma_and_dot(expr, expected):
    assert _calc(expr) == Decimal(expected)


@pytest.mark.parametrize(
    "expr",
    [
        "1.234,56",
        "1,234.56",
        "1.234.567,89",
        "1,234,567.89",
        "1.234.567",
        "1,234,567",
        "1,5 + 2.5",
        "1.5 + 2,5",
        "1.,2",
        "1,.2",
    ],
)
def test_calc_mixed_or_repeated_separators_are_refused(expr):
    assert _calc(expr) is None


@pytest.mark.parametrize(
    ("expr", "expected"),
    [
        ("1 000", "1000"),
        (f"1{NBSP}000", "1000"),
        (f"1{NNBSP}000", "1000"),
        (f"1{THIN}000", "1000"),
        ("1'000", "1000"),
        (f"1{RSQUO}000", "1000"),
        ("1 000 000", "1000000"),
        (f"1{NBSP}234,56", "1234.56"),
        (f"1{NNBSP}234,56", "1234.56"),
        ("1 000 + 1", "1001"),
        ("1_000", "1000"),
    ],
)
def test_calc_thousands_separators_are_never_misread(expr, expected):
    # Refused today; if they are ever read, it must be as the grouped number.
    _calc_right_or_refused(expr, expected)


def test_calc_one_separator_before_three_digits_is_a_decimal():
    # Documented: a comma or a period is the decimal separator. See ambiguities.
    assert _calc("1,000") == Decimal(1)
    assert _calc("1.000") == Decimal(1)


@pytest.mark.parametrize(
    ("expr", "expected"),
    [
        ("15% of 200", "30"),
        ("15 % of 200", "30"),
        ("15%*200", "30"),
        ("200*15%", "30"),
        ("12,5%", "0.125"),
        ("12.5%", "0.125"),
        ("0.5%", "0.005"),
        ("0,5%", "0.005"),
        ("15 %", "0.15"),
        (f"15{NBSP}%", "0.15"),
        (f"15{NNBSP}%", "0.15"),
        ("15%", "0.15"),
        ("200 + 15%", "200.15"),
        ("200 - 20%", "199.8"),
        ("200 + 15 %", "200.15"),
        ("200 - 20 %", "199.8"),
        ("100%", "1"),
        ("0%", "0"),
    ],
)
def test_calc_percentages(expr, expected):
    assert _calc(expr) == Decimal(expected)


def test_calc_plus_or_minus_a_percent_adds_the_fraction():
    # "200 + 15%" is 200.15 here, while "200 plus 15%" in words usually means 230.
    # Recorded as an ambiguity.
    assert _calc("200 + 15%") == Decimal("200.15")


@pytest.mark.parametrize(
    "expr",
    [
        "25.12.2026",
        "12.03.2026",
        "25.12.26",
        "1.2.3",
        "192.168.0.1",
        "10.0.0.1",
        "14:30",
        "14:30:45",
        "1:2",
        "12-05-2026",
        "01-05-2026",
        "01/05/2026",
        "1/05/2026",
        "01/5/2026",
        "+34 600 000 000",
        "044 000 00 00",
    ],
)
def test_calc_dotted_dates_leading_zero_dates_times_and_phones_are_refused(expr):
    assert _calc(expr) is None


SLASH_DATE_CALC = pytest.mark.xfail(
    strict=True, reason="D289-C1: a date written with slashes is computed as a division"
)
SLASH_DATES = [
    pytest.param(expr, marks=SLASH_DATE_CALC)
    for expr in (
        "25/12/2026",
        "12/25/2026",
        "2026/12/25",
        "1/1/2026",
        "3/3/2026",
        "12/12/2026",
        "1/2/2026",
        "25 / 12 / 2026",
        "12/25/26",
    )
]


@pytest.mark.parametrize("expr", SLASH_DATES)
def test_calc_a_date_with_slashes_is_not_computed_as_a_division(expr):
    assert _calc(expr) is None, f"{expr!r} gave {_calc(expr)}"


HYPHEN_DATE_CALC = pytest.mark.xfail(
    strict=True, reason="D289-C2: a date written with hyphens is computed as a subtraction"
)
HYPHEN_DATES = [
    pytest.param(expr, marks=HYPHEN_DATE_CALC)
    for expr in (
        "2026-12-25",
        "25-12-2026",
        "12-25-2026",
        "12-5-2026",
        "2026-12-25 + 1",
        "2026\u201312\u201325",
    )
]


@pytest.mark.parametrize("expr", HYPHEN_DATES)
def test_calc_a_date_with_hyphens_is_not_computed_as_a_subtraction(expr):
    assert _calc(expr) is None, f"{expr!r} gave {_calc(expr)}"


def test_calc_plain_fractions_and_differences_still_work():
    assert _calc("1/2") == Decimal("0.5")
    assert _calc("1/2 + 1/3") == Decimal("0.833333333333333")
    assert _calc("5-3") == 2
    assert _calc("5 - 3") == 2
    assert _calc("1/2/3") == Decimal("0.166666666666667")


@pytest.mark.parametrize(
    ("expr", "expected"),
    [
        (f"{MINUS}3 + 1", "-2"),
        (f"5{MINUS}3", "2"),
        ("\u20133", "-3"),
        ("\u20143", "-3"),
        ("5\u20133", "2"),
        ("-3 + 1", "-2"),
        ("--3", "3"),
    ],
)
def test_calc_unicode_minus_and_dashes(expr, expected):
    assert _calc(expr) == Decimal(expected)


@pytest.mark.parametrize("expr", ["2×3", "8÷2", "2⋅3", "8∕2", "2x3", "2X3"])
def test_calc_other_multiplication_and_division_signs_are_refused_not_misread(expr):
    assert _calc(expr) is None


@pytest.mark.parametrize("expr", ["\uff13+\uff14", "\u0663+\u0664", "\u06f3+\u06f4"])
def test_calc_non_ascii_digits_are_refused(expr):
    assert _calc(expr) is None


@pytest.mark.parametrize(
    "expr",
    [
        "1\u200b+2",
        "1\u00ad+2",
        "1\ufeff+2",
        "1\u2060+2",
        "\u202e1+2",
        "1\u2066+2",
        "1+2\x00",
        "1\x07+2",
        "1+2\x7f",
        "1+\udcff",
        "1\u3000+\u30002",
    ],
)
def test_calc_invisible_bidi_and_control_characters_are_refused(expr):
    assert _calc(expr) is None


@pytest.mark.parametrize(
    "expr",
    [
        "1/0",
        "0/0",
        "1/(2-2)",
        "1% / 0",
        "NaN",
        "nan",
        "Infinity",
        "inf",
        "-inf",
        "sqrt(-1)",
        "(-8)**0.5",
        "0**-1",
        "0**0",
    ],
)
def test_calc_division_by_zero_nan_and_infinity_are_refused(expr):
    assert _calc(expr) is None


@pytest.mark.parametrize(
    "expr",
    [
        "2**999",
        "2^99999999999",
        "9**9**9",
        "1e999",
        "1e999999999",
        "10**16",
        "1e16",
        "1e20",
        "9" * 17,
        "9" * 190,
        "1+" * 101 + "1",
        "(" * 20 + "1" + ")" * 20,
        "9" * 100000,
    ],
)
def test_calc_huge_exponents_and_long_expressions_are_refused_quickly(expr):
    started = time.monotonic()
    assert _calc(expr) is None
    assert time.monotonic() - started < 5


def test_calc_non_text_input_is_an_error_report():
    for value in (None, 5, 3.5, ["1+2"], {"expression": "1+2"}):
        report = calculate_report(value)  # type: ignore[arg-type]
        assert report["status"] == "error"


ROUNDED_INTEGER = pytest.mark.xfail(
    strict=True,
    reason="D289-C3: a 16-digit integer within the digit limit is shown rounded",
)
ROUNDED_INTEGERS = [
    pytest.param(expr, marks=ROUNDED_INTEGER)
    for expr in ("1234567890123456", "9999999999999999", "1234567890123456 + 0")
]


@pytest.mark.parametrize("expr", ROUNDED_INTEGERS)
def test_calc_an_exact_integer_within_the_limit_is_not_rounded(expr):
    report = calculate_report(expr)
    assert report["status"] == "done"
    assert Decimal(str(report["result"])) == Decimal(expr.split()[0])


def test_calc_a_15_digit_integer_is_exact():
    assert calculate_report("123456789012345")["result"] == "123456789012345"
    assert calculate_report("999999999999999")["result"] == "999999999999999"


UNDERFLOW_ZERO = pytest.mark.xfail(
    strict=True,
    reason="D289-C4: a tiny scientific number underflows and is reported as 0",
)
UNDERFLOW = [
    pytest.param(expr, marks=UNDERFLOW_ZERO)
    for expr in ("1e-999999999", "1E-999999999", "2e-999999999", "1e-999999999 * 2")
]


@pytest.mark.parametrize("expr", UNDERFLOW)
def test_calc_a_tiny_nonzero_number_is_not_reported_as_zero(expr):
    report = calculate_report(expr)
    assert report["status"] == "error" or Decimal(str(report["result"])) != 0, report


def test_calc_small_numbers_below_the_digit_limit_are_refused_not_zeroed():
    assert _calc("1e-16") is None
    assert _calc("1e-100") is None
    assert _calc("1e-15") == Decimal("0.000000000000001")
