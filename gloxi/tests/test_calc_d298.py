# SPDX-License-Identifier: GPL-3.0-or-later
"""D298: arithmetic in words and ``calculate`` never answer a signed number, a leading
decimal separator, a Spanish or Italian percentage, a date or a time wrongly.

The D289 set (``test_numbers_10langs_d289.py``) recorded these defects as strict xfails:

* W1: "el 15 por ciento de 200" and "il 15 per cento di 200" were read as a product (3000);
* W2: a minus sign or a minus word before a number was dropped ("-3 plus 5" gave 8);
* W3: a decimal separator before the first digit was dropped (".5 plus 1" gave 6);
* W4, W5: a date with slashes or a time with a colon was answered as a division;
* C1, C2: ``calculate`` computed a date with slashes or hyphens as arithmetic.

Here the fixed behaviour is asserted: the right number, or None (the model answers then).
Neighbouring cases that must keep working are asserted too: binary "minus", plain
fractions such as "1/2" and "1/2/3", differences such as "5-3", and "por"/"per" as times.
Everything is local, offline and invented.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from gloxi.calc_block import quick_answer as block_answer
from gloxi.calc_words import expression, quick_answer
from gloxi.own.calc import calculate_report

MINUS = "−"
EN_DASH = "–"
EM_DASH = "—"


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


# --- W1: Spanish and Italian percentages in words ---------------------------------------

PERCENT_PHRASE_CASES = [
    ("¿Cuánto es el 15 por ciento de 200?", "30"),
    ("Cuanto es 15 por ciento de 200", "30"),
    ("¿Cuánto es el 12,5 por ciento de 200?", "25"),
    ("¿Cuánto es el 50 por ciento de 80?", "40"),
    ("Calcula el 10 por ciento de 350", "35"),
    ("Quanto fa il 15 per cento di 200?", "30"),
    ("Quanto fa 15 per cento di 200?", "30"),
    ("Quanto fa il 12,5 per cento di 200?", "25"),
    ("Calcola il 20 per cento di 50", "10"),
    ("Quanto fa il 15 percento di 200?", "30"),
]


@pytest.mark.parametrize(
    ("question", "expected"),
    PERCENT_PHRASE_CASES,
)
def test_spanish_and_italian_percent_in_words_is_a_percentage(question, expected):
    assert _answered(question) == Decimal(expected)


PERCENT_PHRASE_UNCLEAR = [
    "¿Cuánto es el 15 por ciento?",
    "¿Cuánto es 200 más el 15 por ciento?",
    "What is 3 times 4 por ciento?",
    "¿Cuánto es el 15 por ciento de 200 de 300?",
]


@pytest.mark.parametrize("question", PERCENT_PHRASE_UNCLEAR)
def test_an_unclear_percent_phrase_is_never_a_product(question):
    # Not a plain "X por ciento de Y": no fixed answer, or a percentage, never a product.
    expr = expression(question)
    assert expr is None or "% of" in expr, expr


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("¿Cuánto es 3 por 4?", "12"),
        ("Quanto fa 3 per 4?", "12"),
        ("What is 15 percent of 200?", "30"),
        ("What is 15 per cent of 200?", "30"),
        ("Combien font 15 pour cent de 200 ?", "30"),
    ],
)
def test_por_and_per_as_times_and_other_percent_words_still_work(question, expected):
    # "per cent" and "pour cent" are not read today (None); they must never be a product.
    _right_or_unanswered(question, expected)


# --- W2: a minus sign or a minus word before a number -----------------------------------

SIGNED_CASES = [
    ("What is -3 plus 5?", "2"),
    (f"What is {MINUS}3 plus 5?", "2"),
    (f"What is {EN_DASH}3 plus 5?", "2"),
    (f"What is {EM_DASH}3 plus 5?", "2"),
    ("What is - 3 plus 5?", "2"),
    ("What is minus 3 plus 5?", "2"),
    ("What is minus three plus five?", "2"),
    ("What is negative 3 plus 5?", "2"),
    (
        "Скільки буде мінус 3 плюс 5?",
        "2",
    ),
    ("¿Cuánto es menos 3 más 5?", "2"),
    ("Wie viel ist minus 3 plus 5?", "2"),
    ("What is minus seven plus eight?", "1"),
    ("What is 3 times -4?", "-12"),
    (f"What is 3 times {MINUS}4?", "-12"),
    ("What is 15% of -200?", "-30"),
    ("What is -15% of 200?", "-30"),
    ("What is -0,5 plus 1?", "0.5"),
    ("What is -.5 plus 1?", "0.5"),
    ("What is 2 to the power of -3?", "0.125"),
    ("What is -2 squared?", "4"),
]


@pytest.mark.parametrize(("question", "expected"), SIGNED_CASES)
def test_a_sign_before_a_number_is_never_dropped(question, expected):
    _right_or_unanswered(question, expected)


@pytest.mark.parametrize(
    "question",
    ["What is 5 plus -3?", "What is 5 minus -3?", "What is 5 - -3?", "What is 10 minus minus 3?"],
)
def test_a_minus_after_the_operator_still_goes_to_the_model(question):
    assert quick_answer(question) is None


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("What is 7 minus 3?", "4"),
        ("What is 10 minus 3?", "7"),
        (
            "Скільки буде 10 мінус 3?",
            "7",
        ),
        ("Wie viel ist drei mal vier minus zwei?", "10"),
        ("What is seven plus eight minus three?", "12"),
        ("What is 9 minus 4?", "5"),
    ],
)
def test_binary_minus_in_words_still_works(question, expected):
    assert _answered(question) == Decimal(expected)


# --- W3: a decimal separator before the first digit -------------------------------------

LEADING_CASES = [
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
    (
        "Скільки буде ,5 плюс 1?",
        "1.5",
    ),
    ("Wie viel ist ,5 plus 1?", "1.5"),
    ("What is .5% of 200?", "1"),
    ("What is ,5% of 200?", "1"),
    ("Calculate .5 plus 1", "1.5"),
    ("What is .25 plus 1?", "1.25"),
]


@pytest.mark.parametrize(("question", "expected"), LEADING_CASES)
def test_a_leading_decimal_separator_is_never_dropped(question, expected):
    _right_or_unanswered(question, expected)


def test_leading_separators_on_both_numbers_still_go_to_the_model():
    assert quick_answer("What is .5 plus .5?") is None
    assert quick_answer("What is .25 plus .25?") is None


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("What is 0.5 plus 1?", "1.5"),
        ("What is 0,5 plus 1?", "1.5"),
        ("What is 3.5 plus 4.5?", "8"),
        ("What is 3 plus 4.", "7"),
    ],
)
def test_decimals_with_a_zero_before_the_separator_still_work(question, expected):
    assert _answered(question) == Decimal(expected)


# --- W4, W5: a date with slashes or a time with a colon in words -------------------------

SLASH_DATE_QUESTIONS = [
    "What is 25/12/2026?",
    "What is 12/25/2026?",
    "What is 2026/12/25?",
    "What is 25/12/2026 plus 1?",
    "What is 12/25/2026 plus 1?",
    "What is 12/25/26?",
    "What is 1/2/26?",
    "What is 25 / 12 / 2026?",
    "Скільки буде 25/12/2026?",
    "Ile to jest 25/12/2026?",
    "Kolik je 25/12/2026?",
    "Wie viel ist 25/12/2026?",
    "¿Cuánto es 25/12/2026?",
    "Combien font 25/12/2026 ?",
    "Quanto fa 25/12/2026?",
    "Cât face 25/12/2026?",
    "Kiek yra 25/12/2026?",
]


@pytest.mark.parametrize("question", SLASH_DATE_QUESTIONS)
def test_a_date_with_slashes_in_words_is_not_a_division(question):
    assert expression(question) is None
    assert quick_answer(question) is None, quick_answer(question)


TIME_QUESTIONS = [
    "What is 14:30?",
    "What is 14:30 plus 1?",
    "What is 14:30 minus 1?",
    "What is 14:30 plus 1:15?",
    "What is 9:05 plus 1?",
    "What is 14 : 30?",
    "Скільки буде 14:30?",
]


@pytest.mark.parametrize("question", TIME_QUESTIONS)
def test_a_time_with_a_colon_in_words_is_not_a_division(question):
    assert quick_answer(question) is None, quick_answer(question)


@pytest.mark.parametrize(
    "question",
    [
        "What is 2026-12-25?",
        "What is 25.12.2026?",
        "What is 25-12-2026?",
        "What is 01/05/2026?",
        "What is 09:05?",
        "What is 3 plus 4 on 25/12/2026?",
    ],
)
def test_dates_already_left_to_the_model_stay_there(question):
    assert quick_answer(question) is None


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("What is 1/2?", "0.5"),
        ("What is 1/2/3?", "0.166666666666667"),
        ("What is 100 / 4 / 2?", "12.5"),
        ("What is 20/5/2?", "2"),
        ("What is 3/4 times 8?", "6"),
        ("What is 1/2 plus 1/4?", "0.75"),
        ("What is 7 / 16?", "0.4375"),
        ("What is 3:4?", "0.75"),
    ],
)
def test_plain_fractions_and_ratios_in_words_still_work(question, expected):
    assert _answered(question) == Decimal(expected)


# --- C1, C2: calculate refuses a date with slashes or hyphens ----------------------------

SLASH_DATES = [
    "25/12/2026",
    "12/25/2026",
    "2026/12/25",
    "1/1/2026",
    "3/3/2026",
    "12/12/2026",
    "1/2/2026",
    "25 / 12 / 2026",
    "12/25/26",
    "1/2/26",
    "(25/12/2026)",
    "25/12/2026 + 1",
    "1 + 25/12/2026",
    "25/12/2026%",
    "2026/12/25/1",
]


@pytest.mark.parametrize("expr", SLASH_DATES)
def test_calc_a_date_with_slashes_is_refused(expr):
    assert _calc(expr) is None, f"{expr!r} gave {_calc(expr)}"


HYPHEN_DATES = [
    "2026-12-25",
    "25-12-2026",
    "12-25-2026",
    "12-5-2026",
    "2026-12-25 + 1",
    f"2026{EN_DASH}12{EN_DASH}25",
    f"2026{MINUS}12{MINUS}25",
    "2026 - 12 - 25",
    "2026-12-25-1",
    "-2026-12-25",
    "2026-12-25/2",
]


@pytest.mark.parametrize("expr", HYPHEN_DATES)
def test_calc_a_date_with_hyphens_is_refused(expr):
    assert _calc(expr) is None, f"{expr!r} gave {_calc(expr)}"


def test_calc_a_date_message_is_not_answered_by_the_block():
    assert block_answer("25/12/2026", "en") is None
    assert block_answer("25 / 12 / 2026", "en") is None


@pytest.mark.parametrize(
    ("expr", "expected"),
    [
        ("1/2", "0.5"),
        ("1/2 + 1/3", "0.833333333333333"),
        ("1/2/3", "0.166666666666667"),
        ("10/4", "2.5"),
        ("7/16", "0.4375"),
        ("100/4/2", "12.5"),
        ("5-3", "2"),
        ("5 - 3", "2"),
        ("1-2-3", "-4"),
        ("5-3-1", "1"),
        ("-3 + 1", "-2"),
        (f"{MINUS}3 + 1", "-2"),
        (".5", "0.5"),
        ("-.5", "-0.5"),
        ("3 - 4", "-1"),
    ],
)
def test_calc_plain_fractions_differences_and_signs_still_work(expr, expected):
    assert _calc(expr) == Decimal(expected)


@pytest.mark.parametrize("expr", ["25.12.2026", "14:30", "12-05-2026", "01/05/2026", "1.2.3"])
def test_calc_dotted_dates_and_times_are_still_refused(expr):
    assert _calc(expr) is None


def test_calc_a_date_refusal_is_an_error_report_not_an_exception():
    report = calculate_report("25/12/2026")
    assert report["status"] in {"done", "error"}
