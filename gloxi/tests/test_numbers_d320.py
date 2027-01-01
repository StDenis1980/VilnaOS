# SPDX-License-Identifier: GPL-3.0-or-later
"""D320: numbers.py keeps locale numbers, signs, percents and month dates whole (D289 N1-N6).

The strict xfails of ``test_numbers_10langs_d289.py`` record six defects of ``gloxi.numbers``:

* N1-N3: thousands written with an ASCII space, a thin space (U+2009) or a typographic
  apostrophe (U+2019) were split into several markers;
* N4: the "%" after an expression ("200 + 15%") stayed outside the marker;
* N5: a minus sign right before a number ("-5", U+2212) stayed outside the marker;
* N6: a day beside a Czech, German or Lithuanian month name, or a Ukrainian ordinal day
  ("3-тє березня"), was masked, although such a text is left to the translator.

This file repeats the fixed cases and adds neighbouring and hostile cases: groups that are
not thousands, phone numbers, hyphens that are not signs, ordinals that are not dates, and
long or odd input. Every case checks that the text comes back unchanged after unmasking.
On ``main`` the cases that describe a defect fail; they pass with the proposed change.
Everything is local, offline and invented; Python 3.11+ and pytest only.
"""

from __future__ import annotations

import time

import pytest

from gloxi.numbers import mask, unmask

NBSP = " "
NNBSP = " "
THIN = " "
RSQUO = "’"
MINUS = "−"


def _values(text: str) -> tuple[str, ...]:
    masked = mask(text)
    if masked.values:
        assert unmask(masked, masked.text) == text
    else:
        assert masked.text == text
    return masked.values


# --- N1-N3: thousands with a space, a thin space or U+2019 are one marker ----------------

GROUPED_ONE = [
    "1 234",
    "1 234 567",
    "12 345 678,90",
    "1 000",
    "10 000",
    "100 000",
    "123 456",
    "1 000 000",
    "1 234 567 890",
    "1 234,56",
    "1 234,5",
    "12 345,678",
    "1 234.5",
    "1 234 567.89",
    "1 234%",
    "1 234 %",
    "1 234 €",
    "€1 234",
    "-1 234",
    f"{MINUS}1 234",
    f"1{THIN}234",
    f"1{THIN}234{THIN}567",
    f"12{THIN}345{THIN}678,90",
    f"1{THIN}234,56",
    f"1{RSQUO}234",
    f"1{RSQUO}234{RSQUO}567",
    f"12{RSQUO}345{RSQUO}678.90",
    f"1{RSQUO}234,5",
    # Already one marker on main: no-break and narrow no-break spaces, ASCII apostrophe.
    f"1{NBSP}234",
    f"1{NNBSP}234",
    "1'234",
    "1.234.567",
    "1,234,567",
]


@pytest.mark.parametrize("number", GROUPED_ONE)
def test_a_grouped_number_is_one_marker(number):
    assert _values(f"Total: {number} units.") == (number,)


@pytest.mark.parametrize(
    "text",
    [
        "Населення міста 1 234 567 осіб, ціна 3,50, знижка 15 %.",
        "Miasto ma 1 234 567 mieszkańców, cena to 3,50, rabat to 15%.",
        "La ville compte 1 234 567 habitants, le prix est 3,50, la remise est de 15 %.",
        "Město má 1 234 567 obyvatel, cena je 3,50, sleva je 15 %.",
        "Mieste gyvena 1 234 567 gyventojai, kaina 3,50, nuolaida 15 %.",
        "Population 1 000 000 people",
        "Разом до сплати: 1 200,00 грн",
        "Do zapłaty: 1 234 567,89 zł",
    ],
)
def test_a_locale_sentence_leaves_no_digit_outside_the_markers(text):
    masked = mask(text)
    assert masked.values
    assert unmask(masked, masked.text) == text
    outside = masked.text
    for i in range(len(masked.values), 0, -1):
        outside = outside.replace("{" + str(i) + "}", "")
    assert not any(ch.isdigit() for ch in outside), masked


def test_a_grouped_number_before_an_operation_is_kept_whole():
    # On main "1 000 + 1" gave ("1", "000 + 1").
    assert _values("1 000 + 1") == ("1 000", "1")
    assert _values("1 234 - 5") == ("1 234", "5")


# Groups that do not have the thousands shape, or are followed by another group of digits,
# stay as they were on main: they may be several numbers, a phone number or a table row.
GROUPED_NOT_JOINED = [
    ("1 2", ("1", "2")),
    ("1 23", ("1", "23")),
    ("1 2345", ("1", "2345")),
    ("1234 567", ("1234", "567")),
    ("1  234", ("1", "234")),
    ("1\t234", ("1", "234")),
    ("1\n234", ("1", "234")),
    ("1 2 3", ("1", "2", "3")),
    ("pages 10 20", ("10", "20")),
    ("rooms 2 3 4", ("2", "3", "4")),
    ("12 34 56 78", ("12", "34", "56", "78")),
    ("2026 12 25", ("2026", "12", "25")),
    ("1 234 5", ("1", "234", "5")),
    ("1 234 567 8", ("1", "234", "567", "8")),
    ("Call +1 202 555 0143", ("1", "202", "555", "0143")),
    ("044 000 00 00", ("044", "000", "00", "00")),
    ("1 1 000,00", ("1", "1 000,00")),
    ("v1 234", ("1", "234")),
    ("A1 234", ("A1", "234")),
    ("1.5 234", ("1.5", "234")),
    ("1,5 234", ("1,5", "234")),
    (f"1{THIN}2", ("1", "2")),
    (f"1{THIN}1{THIN}234", ("1", "1", "234")),
]


@pytest.mark.parametrize(("text", "expected"), GROUPED_NOT_JOINED)
def test_groups_that_are_not_thousands_are_not_joined(text, expected):
    assert _values(text) == expected


# --- N4: "%" after an expression is inside the marker ------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "200 + 15%",
        "200 - 20%",
        "200+15%",
        "200-20%",
        "200 + 15 %",
        "200 * 15%",
        "200*15%",
        "200 - 20 %",
        "200 + 15‰",
        "1200 * (1 - 23%)",
        "250 * (1 + 18%)",
        "-200 + 15%",
    ],
)
def test_a_percent_sign_after_an_expression_is_inside_the_marker(text):
    masked = mask(f"Price {text} today")
    assert "%" not in masked.text and "‰" not in masked.text, masked
    assert unmask(masked, masked.text) == f"Price {text} today"


def test_a_percent_sign_before_an_expression_stays_with_its_number():
    assert _values("Take 15% + 200") == ("15%", "200")
    assert _values("Take 15% of 200") == ("15%", "200")
    assert _values("200 % 15") == ("200 %", "15")


def test_a_percent_sign_followed_by_a_digit_is_not_taken_into_the_expression():
    assert _values("200 + 15%3") == ("200 + 15", "3")


# --- N5: a minus sign right before a number is inside the marker -------------------------

SIGNED_ONE = [
    "-5",
    f"{MINUS}5",
    "-1,5",
    "-15%",
    f"{MINUS}15%",
    "-40 °C",
    f"{MINUS}40°C",
    "-0,5",
    "-12.75",
    "-15 %",
    "-€5",
    "-€ 5",
    "-5 €",
    "-5 + 3",
    f"{MINUS}5 + 3",
    "-2026-12-25",
    "-25.12.2026",
]


@pytest.mark.parametrize("value", SIGNED_ONE)
def test_a_sign_before_a_number_is_inside_the_marker(value):
    assert _values(f"Result {value} today") == (value,)
    assert _values(value) == (value,)


def test_a_sign_after_an_operator_is_inside_the_marker_of_its_number():
    assert _values("5 - -3") == ("5", "-3")
    assert _values("5 + -3") == ("5", "-3")
    assert _values("3 times -4") == ("3", "-4")
    assert _values(f"3 {MINUS}5") == ("3", f"{MINUS}5")


@pytest.mark.parametrize("text", ["(-5)", "[-5]", "«-5»"])
def test_a_sign_inside_brackets_is_inside_the_marker(text):
    assert _values(text) == ("-5",)
    assert mask(text).text == text[0] + "{1}" + text[-1]


# A hyphen glued to a word or a digit, a dash, or a sign separated by a space is not a sign.
NOT_A_SIGN = [
    ("COVID-19", ("19",)),
    ("UTF-8", ("8",)),
    ("x-5", ("5",)),
    ("pages 10-20", ("10-20",)),
    ("3-5", ("3-5",)),
    ("--5", ("5",)),
    (f"-{MINUS}5", ("5",)),
    ("–5", ("5",)),
    ("—5", ("5",)),
    ("- 5", ("5",)),
    (f"{MINUS} 5", ("5",)),
    ("3 -5", ("3 -5",)),
]


@pytest.mark.parametrize(("text", "expected"), NOT_A_SIGN)
def test_a_hyphen_or_dash_that_is_not_a_sign_stays_outside(text, expected):
    assert _values(text) == expected


def test_a_hyphen_glued_to_a_word_is_left_in_the_text():
    assert mask("COVID-19").text == "COVID-{1}"
    assert mask("x-5").text == "x-{1}"
    assert mask("--5").text == "--{1}"
    assert mask("- 5").text == "- {1}"


# --- N6: a day beside a month name is left to the translator -----------------------------

DATED_UNMASKED = [
    "25. prosince 2026",
    "25. prosince",
    "3. června",
    "3. července",
    "12. prosince",
    "25. Dezember 2026",
    "25. Dezember",
    "am 3. Dezember",
    "3. Dezember",
    "10. Oktober",
    "3. oktober 2026",
    "3 kovą",
    "kovo 3 d.",
    "3 kovą 2026",
    "sausio 3 d.",
    "vasario 3 d.",
    "balandžio 3 d.",
    "gegužės 3 d.",
    "birželio 3 d.",
    "liepos 3 d.",
    "rugpjūčio 3 d.",
    "rugsėjo 3 d.",
    "spalio 3 d.",
    "lapkričio 27 d.",
    "3 sausio",
    "3 vasario",
    "3 balandžio",
    "3 spalio",
    "3 lapkričio",
    "3-тє березня",
    "3-го березня",
    "1-ше січня",
    "2-ге лютого",
    "5-те травня",
    "7-ме липня",
    "21-го грудня",
    "15-го лютого 2027",
    "березня 3-го",
    "3-ТЄ БЕРЕЗНЯ",
    "25. PROSINCE",
    "KOVO 3 D.",
    # Already left to the translator on main.
    "3 March",
    "3 березня",
    "3. März",
    "3. března 2026",
    "gruodžio 3 d.",
]


@pytest.mark.parametrize("text", DATED_UNMASKED)
def test_a_day_beside_its_month_name_is_left_to_the_translator(text):
    assert _values(text) == ()


# An ordinal that is not followed by a month, or a word that only looks like a month.
NOT_A_DATED_MONTH = [
    ("3-тє місце", ("3",)),
    ("3-го поверху", ("3",)),
    ("3-тя кімната", ("3",)),
    ("3-й поверх", ("3",)),
    ("до 3-го", ("3",)),
    ("3-тє", ("3",)),
    ("3 kova", ("3",)),
    ("3 liepa", ("3",)),
    ("3 vasara", ("3",)),
    ("3 dezert", ("3",)),
    ("Pay 3 apples", ("3",)),
]


@pytest.mark.parametrize(("text", "expected"), NOT_A_DATED_MONTH)
def test_an_ordinal_or_a_word_without_a_month_is_still_masked(text, expected):
    assert _values(text) == expected


# --- hostile input -----------------------------------------------------------------------

HOSTILE = [
    "\u202e123",
    "1\u200b000",
    "1\u00ad000",
    "1\ufeff000",
    "１ ２３４",
    "١ ٢٣٤",
    "9" * 5000,
    "1 " * 500 + "1",
    "1 234 " * 300,
    "1" + " 234" * 300,
    "-" * 500 + "5",
    "-5 " * 300,
    ("1 234," * 300) + "5",
    "3-го " * 300,
    " " * 3000,
    "",
    " ",
    RSQUO,
    "-",
    MINUS,
    "%",
    "1 234%",
    "-\u200b5",
    "-٣",
]


@pytest.mark.parametrize("text", HOSTILE)
def test_hostile_texts_are_masked_without_error_and_come_back(text):
    started = time.monotonic()
    _values(text)
    assert time.monotonic() - started < 5


def test_a_text_with_markers_of_its_own_is_not_masked():
    assert mask("Dear {1}, pay 1 234 euros, -5 today.").values == ()


def test_markers_are_numbered_in_order_with_grouped_and_signed_numbers():
    masked = mask("From -5 to 1 234 and 200 + 15%.")
    assert masked.values == ("-5", "1 234", "200 + 15%")
    assert masked.text == "From {1} to {2} and {3}."
    assert unmask(masked, "{3} {2} {1}") == "200 + 15% 1 234 -5"
