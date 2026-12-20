# SPDX-License-Identifier: GPL-3.0-or-later
"""Gloxi's own calculate function: arithmetic, limits, and a small unit table."""

from __future__ import annotations

from decimal import Decimal

import pytest

from gloxi.own.calc import (
    MAX_DEPTH,
    MAX_EXPONENT_ABS,
    MAX_EXPRESSION_LENGTH,
    MAX_RESULT_DIGITS,
    CalcError,
    calculate,
    calculate_report,
)


def test_percent_of_two_hundred_and_forty_is_thirty_six():
    assert calculate("15% of 240") == Decimal(36)
    assert calculate("240*15%") == Decimal(36)
    assert calculate("15%*240") == Decimal(36)
    assert calculate_report("15% of 240")["result"] == "36"


def test_arithmetic_and_parentheses():
    assert calculate("1+2*3") == Decimal(7)
    assert calculate("(1+2)*3") == Decimal(9)
    assert calculate("-(2+3)*-4") == Decimal(20)
    assert calculate("10/4") == Decimal("2.5")
    assert calculate("2**8") == Decimal(256)
    assert calculate("2^8") == Decimal(256)
    assert calculate("2^(3+1)") == Decimal(16)


def test_decimal_comma_and_period():
    assert calculate("3.14 + 2.86") == Decimal(6)
    assert calculate("3,14 + 2,86") == Decimal(6)
    assert calculate("0,5 * 10") == Decimal(5)


def test_mixed_or_repeated_separators_are_refused():
    with pytest.raises(CalcError, match="one kind of decimal separator"):
        calculate("3.14 + 2,86")
    with pytest.raises(CalcError, match="only one decimal separator"):
        calculate("1.000.000")
    with pytest.raises(CalcError, match="only one decimal separator"):
        calculate("1,000,000")


def test_report_has_no_trailing_zeros_and_no_traceback_on_error():
    assert calculate_report("10/4") == {
        "status": "done",
        "result": "2.5",
        "message": "2.5",
    }
    err = calculate_report("1/0")
    assert err["status"] == "error"
    assert "zero" in err["message"]
    assert "Traceback" not in err["message"]
    assert "File " not in err["message"]


@pytest.mark.parametrize(
    ("expression", "expected", "unit"),
    [
        ("1 km to mi", Decimal("1000") / Decimal("1609.344"), "mi"),
        ("1 mile to km", Decimal("1.609344"), "km"),
        ("10 km to miles", Decimal("10000") / Decimal("1609.344"), "mi"),
        ("100 C to F", Decimal(212), "F"),
        ("212 F to C", Decimal(100), "C"),
        ("0 C to F", Decimal(32), "F"),
        ("32 °F to °C", Decimal(0), "C"),
        ("-40 C to F", Decimal(-40), "F"),
        ("1 kg to lb", Decimal(1) / Decimal("0.45359237"), "lb"),
        ("1 pound to kg", Decimal("0.45359237"), "kg"),
        ("1 l to gal", Decimal(1) / Decimal("3.785411784"), "gal"),
        ("1 gal to l", Decimal("3.785411784"), "l"),
        ("1 imperial_gal to l", Decimal("4.54609"), "l"),
        ("1 uk_gal to litres", Decimal("4.54609"), "l"),
    ],
)
def test_unit_table(expression, expected, unit):
    got = calculate(expression)
    assert isinstance(got, Decimal)
    assert got == expected
    report = calculate_report(expression)
    assert report["status"] == "done" and report["unit"] == unit


def test_unknown_or_mismatched_units_and_currency_are_refused():
    with pytest.raises(CalcError, match="not supported"):
        calculate("10 parsec to mi")
    with pytest.raises(CalcError, match="same thing"):
        calculate("10 km to kg")
    with pytest.raises(CalcError, match="currency"):
        calculate("10 USD to EUR")
    with pytest.raises(CalcError, match="currency"):
        calculate("10$ to EUR")
    with pytest.raises(CalcError, match="currency"):
        calculate("10 euro to usd")


@pytest.mark.parametrize(
    "expression",
    [
        "__import__('os')",
        "().__class__",
        "eval('1')",
        "exec('1')",
        "lambda: 1",
        "len(1)",
        "pow(2, 3)",
        "sqrt",
        "abs.real",
        "sqrt(1)(2)",
        "min(1, key=2)",
        "min(*[1])",
        "e",
        "(1).__class__",
        "1 if 1 else 2",
        "[1]+[2]",
        "{1}",
        "'a'*3",
        "1 and 2",
        "1 << 2",
        "1 // 2",
        "1 % 2",  # leftover % is a postfix percent; "1 % 2" is 0.01 * 2? or invalid
    ],
)
def test_names_calls_and_other_nodes_are_refused(expression):
    with pytest.raises(CalcError):
        calculate(expression)
    err = calculate_report(expression)
    assert err["status"] == "error"
    assert "Traceback" not in err["message"]


def test_percent_is_not_modulo():
    # "1 % 2" rewrites both? Only one % : "1 /100 2" which is invalid, not 1.
    with pytest.raises(CalcError):
        calculate("1 % 2")
    assert calculate("1%") == Decimal("0.01")


def test_limits_are_clear_errors():
    with pytest.raises(CalcError, match="longer than"):
        calculate("1+" * (MAX_EXPRESSION_LENGTH // 2 + 1) + "1")
    with pytest.raises(CalcError, match="nested deeper"):
        calculate("(" * (MAX_DEPTH + 2) + "1" + ")" * (MAX_DEPTH + 2))
    with pytest.raises(CalcError, match="exponent"):
        calculate(f"2**{MAX_EXPONENT_ABS + 1}")
    with pytest.raises(CalcError, match="too large"):
        calculate(f"10**{MAX_RESULT_DIGITS}")
    with pytest.raises(CalcError, match="zero"):
        calculate("0**0")
    with pytest.raises(CalcError, match="zero"):
        calculate("1/0")
    with pytest.raises(CalcError, match="negative base"):
        calculate("(-2)**0.5")
    with pytest.raises(CalcError, match="empty"):
        calculate("   ")


def test_control_characters_are_refused():
    with pytest.raises(CalcError, match="not allowed"):
        calculate("1+2\x00")
    with pytest.raises(CalcError, match="not allowed"):
        calculate("1+2\n3")


def test_scientific_notation_within_limits():
    assert calculate("1e2") == Decimal(100)
    with pytest.raises(CalcError, match="too large|more than"):
        calculate("1e20")


def test_functions_and_pi_are_read_by_name_and_nothing_else():
    assert calculate("abs(-5)") == 5
    assert calculate("sqrt(144) + 1") == 13
    assert calculate("round(3.14159, 2)") == Decimal("3.14")
    assert calculate("round(3,14159; 2)") == Decimal("3.14")  # a decimal comma and a ;
    assert calculate("floor(2.7) + ceil(2.1)") == 5
    assert calculate("min(3, 1, 2)") == 1 and calculate("max(3; 1; 2)") == 3
    assert calculate("sum(1, 2, 3)") == 6 and calculate("avg(1, 2, 3, 4)") == Decimal("2.5")
    assert abs(calculate("2 * pi") - Decimal("6.283185307179586")) < Decimal("1e-12")
    for bad in ("sqrt(-4)", "sqrt()", "round(1, 2, 3)", "round(1; 1,5)", "avg()"):
        with pytest.raises(CalcError):
            calculate(bad)


def test_compound_interest_and_loan_payment_are_exact_past_the_power_limit():
    # ** stops at MAX_EXPONENT_ABS; a loan of 25 years has 300 periods.
    assert calculate("compound(1000, 5%, 10)") == Decimal("1628.89462677744140625")
    payment = calculate("pmt(3.5%/12, 300, 200000)")
    assert Decimal("1001.2471") < payment < Decimal("1001.2472")
    assert calculate("pmt(0, 12, 1200)") == 100
    # The payments pay the loan back: 300 payments are more than the loan, by the interest.
    assert 300 * payment > 200000
    with pytest.raises(CalcError, match="whole number"):
        calculate("pmt(1%, 12.5, 100)")
    with pytest.raises(CalcError, match="whole number"):
        calculate("compound(1, 1%, 5000)")
    with pytest.raises(CalcError, match="-100%"):
        calculate("pmt(-100%, 12, 100)")


def test_results_show_fifteen_significant_digits():
    assert calculate_report("1/3")["result"] == "0.333333333333333"
    assert calculate_report("123456789 * 10")["result"] == "1234567890"


def test_function_arguments_with_dot_decimals_and_bare_commas():
    assert calculate("round(3.14159,2)") == Decimal("3.14")
    assert calculate("max(1.5,2.5)") == Decimal("2.5")
    assert calculate("round(3,14159; 2)") == Decimal("3.14")


def test_rounded_to_phrase_and_compound_growth_expression():
    assert calculate("3.14159 rounded to 2 decimals") == Decimal("3.14")
    assert calculate("3,14159 rounded to 2 decimal places") == Decimal("3.14")
    # A base near 1 raised to a modest power is a small number, not "too large".
    assert Decimal("1628.89") < calculate("1000*(1+0.05)^10") < Decimal("1628.90")
    with pytest.raises(CalcError):
        calculate("10^20")


def test_average_and_mean_are_avg():
    assert calculate("average(4, 8, 15, 16, 23, 42)") == Decimal(18)
    assert calculate("mean(1; 2)") == Decimal("1.5")
