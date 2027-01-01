# SPDX-License-Identifier: GPL-3.0-or-later
"""D364: 16-digit integers are shown exactly; tiny nonzero literals are never shown as zero.

The "unchanged" cases must not be affected: ordinary decimals, amounts with two decimal
places, scientific notation within the limits, genuine zeros, negative numbers and the
locale separators of the ten main languages. Everything is local, offline and invented.
"""

from __future__ import annotations

import random
from decimal import Decimal

import pytest

from gloxi.calc_words import quick_answer
from gloxi.numbers import mask, unmask
from gloxi.own.calc import CalcError, calculate, calculate_report

# Language, a question template, the decimal separator and the thousands separator.
LOCALES = {
    "uk": ("Скільки буде {a} плюс {b}?", ",", "\u00a0"),
    "en": ("What is {a} plus {b}?", ".", ","),
    "es": ("¿Cuánto es {a} más {b}?", ",", "."),
    "pl": ("Ile to jest {a} plus {b}?", ",", "\u00a0"),
    "de": ("Wie viel ist {a} plus {b}?", ",", "."),
    "fr": ("Combien font {a} plus {b} ?", ",", "\u202f"),
    "it": ("Quanto fa {a} più {b}?", ",", "."),
    "ro": ("Cât face {a} plus {b}?", ",", "."),
    "cs": ("Kolik je {a} plus {b}?", ",", "\u00a0"),
    "lt": ("Kiek yra {a} plius {b}?", ",", "\u00a0"),
}


def _done(expr: str) -> str:
    report = calculate_report(expr)
    assert report["status"] == "done", (expr, report)
    result = str(report["result"])
    assert report["message"] == result
    return result


@pytest.mark.parametrize(
    ("expr", "expected"),
    [
        ("1000000000000001", "1000000000000001"),
        ("-1000000000000001", "-1000000000000001"),
        ("−8765432109876543", "-8765432109876543"),
        ("9999999999999999", "9999999999999999"),
        ("-9999999999999999", "-9999999999999999"),
        ("8765432109876543,0", "8765432109876543"),
        ("8765432109876543.000", "8765432109876543"),
        ("8,765432109876543e15", "8765432109876543"),
        ("4503599627370496 * 2", "9007199254740992"),
        ("5000000000000000 - 3", "4999999999999997"),
        ("9007199254740993 / 3", "3002399751580331"),
        ("sum(4000000000000001; 4000000000000002)", "8000000000000003"),
        ("9151910284501533.0", "9151910284501533"),
        ("-9151910284501533,00", "-9151910284501533"),
        ("9.151910284501533E15", "9151910284501533"),
        ("9999999999999999.0", "9999999999999999"),
    ],
)
def test_a_16_digit_integer_is_shown_exactly(expr: str, expected: str) -> None:
    assert _done(expr) == expected


@pytest.mark.parametrize(
    "expr",
    [
        "3e-324",
        "-3e-324",
        "4,25E-450",
        "4.25e-450",
        ".5e-450",
        "0.0007e-800",
        "7e-999999999999999999999",
        "abs(-6e-700)",
        "min(0; 6e-700)",
        "1 + 6e-700",
    ],
)
def test_a_tiny_nonzero_literal_is_refused_like_other_tiny_numbers(expr: str) -> None:
    report = calculate_report(expr)
    assert report == calculate_report("1e-100"), (expr, report)
    assert report["status"] == "error"
    with pytest.raises(CalcError):
        calculate(expr)


# Must stay as they were before D364.
UNCHANGED = [
    # Ordinary decimals and repeating fractions.
    ("0.1 + 0.2", "0.3"),
    ("3,1415", "3.1415"),
    ("1 / 3", "0.333333333333333"),
    ("-2 / 3", "-0.666666666666667"),
    ("sqrt(2)", "1.4142135623731"),
    # Amounts like money: sums, percentages, explicit rounding.
    ("19,99 + 5,01", "25"),
    ("12.49 * 3", "37.47"),
    ("15% of 249,90", "37.485"),
    ("round(10,005; 2)", "10.01"),
    ("round(2 / 3; 2)", "0.67"),
    ("-48,75 + 0,50", "-48.25"),
    # Scientific notation is accepted as input; the output remains plain decimal.
    ("1.25e3", "1250"),
    ("6,02E+5", "602000"),
    ("-4.5e-4", "-0.00045"),
    ("9.9E14", "990000000000000"),
    ("1e15", "1000000000000000"),
    ("1,5e-15", "0.0000000000000015"),
    ("-1.5e-15", "-0.0000000000000015"),
    # Up to 15 digits, including values that round up.
    ("999999999999999", "999999999999999"),
    ("-999999999999999", "-999999999999999"),
    ("1234567890.123456", "1234567890.12346"),
    ("999999999999999.4", "999999999999999"),
    ("-12345678901234.5", "-12345678901234.5"),
    # Genuine zeros.
    ("0", "0"),
    ("-0.0", "0"),
    ("0e-400", "0"),
    ("-0,000E-999999999", "0"),
    (".0e-999999999999999999999", "0"),
    ("0e999999999999999999999", "0"),
    ("7,5 - 7,50", "0"),
]


@pytest.mark.parametrize(("expr", "expected"), UNCHANGED)
def test_other_numbers_keep_their_display(expr: str, expected: str) -> None:
    assert _done(expr) == expected


@pytest.mark.parametrize(
    "expr",
    [
        "10000000000000000",
        "-9999999999999999 - 1",
        "1e20",
        "6.02e23",
        "-6,02E23",
        "1e999999999",
        "1e-16",
        "-1e-100",
        "2.5e-320",
        "1.234,56",
        "1,234.56",
        "12,50 EUR",
        "€12.50",
    ],
)
def test_values_outside_the_limits_are_still_refused(expr: str) -> None:
    assert calculate_report(expr)["status"] == "error"


def test_unit_conversion_shows_a_16_digit_integer_exactly() -> None:
    report = calculate_report("7654321098765431 C to C")
    assert report["status"] == "done"
    assert report["result"] == "7654321098765431"
    assert report["unit"]


def test_unit_conversion_keeps_ordinary_values() -> None:
    report = calculate_report("21,5 C to C")
    assert report["status"] == "done"
    assert report["result"] == "21.5"


@pytest.mark.parametrize("lang", LOCALES)
def test_locale_decimals_keep_their_meaning(lang: str) -> None:
    question, decimal, group = LOCALES[lang]
    for sep in {decimal, ".", ","}:
        answer = quick_answer(question.format(a=f"24{sep}75", b=f"3{sep}50"), lang)
        assert answer is not None, (lang, sep)
        assert answer.rsplit("=", 1)[-1].strip() == "28.25"
        assert _done(f"-24{sep}75 + 3{sep}50") == "-21.25"

    grouped = f"1{group}234{group}567{decimal}89"
    text = f"-{grouped}"
    masked = mask(text)
    assert masked.text == "{1}"
    assert masked.values == (text,)
    assert unmask(masked, masked.text) == text

    # A calculator must not read grouped thousands as a different number.
    report = calculate_report(grouped)
    if report["status"] == "done":
        assert Decimal(str(report["result"])) == Decimal("1234567.89")


@pytest.mark.parametrize("lang", LOCALES)
def test_locale_questions_show_16_digit_integers_exactly(lang: str) -> None:
    question, _, _ = LOCALES[lang]
    answer = quick_answer(question.format(a="3456789012345678", b="3"), lang)
    assert answer is not None
    assert answer.rsplit("=", 1)[-1].strip() == "3456789012345681"


# Held-out values: generated separately from the D289 examples, with a fixed seed.
_RNG = random.Random(3642026)
HELD_INTEGERS = [_RNG.randrange(10**15, 10**16) for _ in range(12)]
HELD_DECIMALS = [(_RNG.randrange(100, 99999), _RNG.randrange(100, 99999)) for _ in range(12)]
HELD_TINY = [
    (_RNG.randrange(11, 99), _RNG.randrange(330, 5000), sign)
    for sign in ("", "-")
    for _ in range(4)
]


@pytest.mark.parametrize("n", HELD_INTEGERS)
def test_held_out_16_digit_integers(n: int) -> None:
    assert _done(f"{n} + 0") == str(n)
    assert _done(f"-{n}") == str(-n)
    assert _done(f"{n}.0") == str(n)
    assert _done(f"-{n},0") == str(-n)
    text = f"Total: -{n}."
    masked = mask(text)
    assert masked.values == (f"-{n}",)
    assert unmask(masked, masked.text) == text


@pytest.mark.parametrize(("m", "exponent", "sign"), HELD_TINY)
def test_held_out_tiny_numbers(m: int, exponent: int, sign: str) -> None:
    sep = "," if m % 2 else "."
    report = calculate_report(f"{sign}{m // 10}{sep}{m % 10}e-{exponent} * 3")
    assert report["status"] == "error" or Decimal(str(report["result"])) != 0, report


@pytest.mark.parametrize(("a", "b"), HELD_DECIMALS)
def test_held_out_ordinary_amounts_are_unchanged(a: int, b: int) -> None:
    cents = a + b
    expected = f"{cents // 100}.{cents % 100:02d}".rstrip("0").rstrip(".")
    first = f"{a // 100},{a % 100:02d}"
    second = f"{b // 100},{b % 100:02d}"
    assert _done(f"{first} + {second}") == expected
    assert _done(f"-{first} - {second}") == ("-" + expected)

    # Scientific input below the 16-digit limit, written in plain decimal output.
    assert _done(f"{a}e10") == str(a * 10**10)
