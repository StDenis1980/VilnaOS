# SPDX-License-Identifier: GPL-3.0-or-later
"""Arithmetic and a small unit table, parsed without eval, so the model need not count.

``calculate`` accepts digits, the operators + - * / ** (and ^ for power),
parentheses, a trailing % (meaning /100), and a comma or a period as the
decimal separator. Names, attributes, calls and currency are refused. Unit
conversion is a separate phrase: ``10 km to mi``, ``100 C to F``.
"""

from __future__ import annotations

import ast
import math
import re
from decimal import (
    ROUND_CEILING,
    ROUND_FLOOR,
    ROUND_HALF_UP,
    Decimal,
    DivisionByZero,
    InvalidOperation,
    Overflow,
    localcontext,
)
from typing import Any

# Tight limits: a 4B model may send a huge or deeply nested string.
MAX_EXPRESSION_LENGTH = 200
MAX_DEPTH = 16
MAX_EXPONENT_ABS = 32
MAX_RESULT_DIGITS = 16
# Functions and one constant, read by name; everything else with letters is refused.
MAX_ARGUMENTS = 50
MAX_PERIODS = 1200  # compound() and pmt(): 100 years of months
_PI = Decimal("3.14159265358979323846264338327950")
FUNCTION_NAMES = (
    "sqrt", "abs", "round", "floor", "ceil", "min", "max", "sum", "avg", "compound", "pmt",
)  # fmt: skip
# Names the model writes for avg(): "average(4; 8)", "mean(4; 8)".
_ALIASES = {"average": "avg", "mean": "avg"}
_ALLOWED_NAMES = re.compile(rf"\b(?:{'|'.join(FUNCTION_NAMES + tuple(_ALIASES))})(?=\s*\()|\bpi\b")
# Precision high enough for the exact unit factors, low enough to bound work.
_PREC = 28

# Length in metres, mass in kilograms, volume in litres (exact SI factors).
_KM = Decimal("1000")
_MILE = Decimal("1609.344")  # international mile
_POUND = Decimal("0.45359237")  # international avoirdupois pound
_US_GALLON = Decimal("3.785411784")  # US liquid gallon
_IMP_GALLON = Decimal("4.54609")  # imperial gallon

# Each alias maps to (family, scale). Temperature is handled apart.
_UNITS: dict[str, tuple[str, Decimal]] = {}


def _add(family: str, scale: Decimal, *names: str) -> None:
    for name in names:
        _UNITS[name] = (family, scale)


_add("length", _KM, "km", "kilometre", "kilometres", "kilometer", "kilometers")
_add("length", _MILE, "mi", "mile", "miles")
_add("mass", Decimal(1), "kg", "kilogram", "kilograms", "kilo", "kilos")
_add("mass", _POUND, "lb", "lbs", "pound", "pounds")
_add("volume", Decimal(1), "l", "liter", "liters", "litre", "litres")
_add("volume", _US_GALLON, "gal", "gallon", "gallons", "us_gal", "us_gallon", "us_gallons")
_add(
    "volume",
    _IMP_GALLON,
    "imp_gal",
    "imperial_gal",
    "imperial_gallon",
    "imperial_gallons",
    "uk_gal",
    "uk_gallon",
    "uk_gallons",
)

# Temperature: affine, not a scale. Canonical name is the second item.
_TEMP = {
    "c": "C",
    "celsius": "C",
    "centigrade": "C",
    "degc": "C",
    "degreec": "C",
    "f": "F",
    "fahrenheit": "F",
    "degf": "F",
    "degreef": "F",
}

# Words that look like money: refused, never converted.
_CURRENCY = frozenset(
    {
        "usd",
        "eur",
        "uah",
        "gbp",
        "pln",
        "czk",
        "ron",
        "huf",
        "dollar",
        "dollars",
        "euro",
        "euros",
        "poundsterling",
        "hryvnia",
        "hryvnias",
        "zloty",
        "yen",
        "yuan",
        "franc",
        "francs",
    }
)
_CURRENCY_MARK = frozenset("$€£¥₴")

_NUMBER = r"(?:[+-]?(?:(?:\d+(?:[.,]\d+)?)|(?:[.,]\d+)))"
_UNIT_CHARS = r"[A-Za-z°℃℉]+"
_CONVERT = re.compile(
    rf"^\s*({_NUMBER})\s*({_UNIT_CHARS}(?:[ _-]?{_UNIT_CHARS})*)\s+"
    rf"(?:to|in|into)\s+({_UNIT_CHARS}(?:[ _-]?{_UNIT_CHARS})*)\s*$",
    re.IGNORECASE,
)
# A % followed by "of" is multiplication: "15% of 240".
_PERCENT_OF = re.compile(r"%\s*of\b\s*", re.IGNORECASE)
# Unicode minus and the degree glyphs people type.
_REWRITE = str.maketrans(
    {
        "\u2212": "-",
        "\u2013": "-",
        "\u2014": "-",
        "\u00a0": " ",
        "\u202f": " ",
        "℃": "C",
        "℉": "F",
    }
)


class CalcError(ValueError):
    """The expression is refused; ``str(err)`` is the message for the model."""


def calculate(expression: str) -> Decimal:
    """The value of ``expression``, or ``CalcError`` with a short English message."""
    value, _unit = _calculate(expression)
    return value


def calculate_report(expression: str) -> dict[str, Any]:
    """A JSON-safe result: ``status`` is ``done`` or ``error``."""
    try:
        value, unit = _calculate(expression)
        text = _format(value)
        out: dict[str, Any] = {"status": "done", "result": text, "message": text}
        if unit is not None:
            out["unit"] = unit
            out["message"] = f"{text} {unit}"
        return out
    except CalcError as exc:
        return {"status": "error", "message": str(exc)}


def _calculate(expression: str) -> tuple[Decimal, str | None]:
    if not isinstance(expression, str):
        raise CalcError("the expression must be text")
    text = expression.translate(_REWRITE).strip()
    if not text:
        raise CalcError("the expression is empty")
    if len(text) > MAX_EXPRESSION_LENGTH:
        raise CalcError(f"the expression is longer than {MAX_EXPRESSION_LENGTH} characters")
    if "\x00" in text or any(ord(c) < 32 and c not in "\t " for c in text):
        raise CalcError("the expression has a character that is not allowed")
    if any(c in _CURRENCY_MARK for c in text):
        raise CalcError("currency conversion is not supported")
    converted = _try_convert(text)
    if converted is not None:
        return converted
    if _DATE_LIKE.search(text):
        raise CalcError("a date is not arithmetic")
    text = _ROUNDED_TO.sub(r"round(\1; \2)", text)
    return _evaluate(_to_python(text)), None


# "3.14159 rounded to 2 decimals": the form a model writes for round(3.14159; 2).
_ROUNDED_TO = re.compile(
    r"(?i)\s*(-?\d+(?:[.,]\d+)?)\s+rounded\s+to\s+(\d+)\s+(?:decimal\s+places?|decimals?|places?)\s*\.?\s*"
)


def _try_convert(text: str) -> tuple[Decimal, str] | None:
    match = _CONVERT.fullmatch(text)
    if match is None:
        return None
    raw_value, src, dst = match.group(1), match.group(2), match.group(3)
    amount = _number(raw_value)
    from_key, from_temp = _unit(src)
    to_key, to_temp = _unit(dst)
    if from_temp or to_temp:
        if not (from_temp and to_temp):
            raise CalcError("temperature can only be converted to a temperature")
        value = _temperature(amount, from_key, to_key)
        return value, to_key
    if from_key[0] != to_key[0]:
        raise CalcError("those units do not measure the same thing")
    family_from, scale_from = from_key
    _, scale_to = to_key
    value = _bounded((amount * scale_from) / scale_to)
    return value, _canonical(dst)


def _unit(raw: str) -> tuple[tuple[str, Decimal] | str, bool]:
    key = _norm_unit(raw)
    if key in _CURRENCY or key.rstrip("s") in _CURRENCY:
        raise CalcError("currency conversion is not supported")
    if key in _TEMP:
        return _TEMP[key], True
    if key in _UNITS:
        return _UNITS[key], False
    raise CalcError(f"the unit '{_brief(raw)}' is not supported")


def _norm_unit(raw: str) -> str:
    text = raw.strip().translate(_REWRITE)
    text = text.replace("°", " ").replace("deg.", "deg").replace("degree", "deg")
    text = re.sub(r"[\s_\-]+", "_", text.strip()).strip("_").lower()
    # "deg_c" / "us_gal" stay; a lone "c" is celsius.
    return text


def _canonical(raw: str) -> str:
    key, is_temp = _unit(raw)
    if is_temp:
        return str(key)
    # Prefer a short usual name for the family+scale the person asked for.
    wanted = _norm_unit(raw)
    aliases = {name: pair for name, pair in _UNITS.items() if pair == key}
    for short in ("km", "mi", "kg", "lb", "l", "gal", "imp_gal", "us_gal"):
        if short in aliases and (wanted == short or aliases.get(wanted) == aliases[short]):
            if wanted in ("us_gal", "us_gallon", "us_gallons"):
                return "us_gal"
            if wanted.startswith("imp") or wanted.startswith("uk") or wanted.startswith("imperial"):
                return "imp_gal"
            return short
    return wanted


def _temperature(amount: Decimal, src: str, dst: str) -> Decimal:
    if src == dst:
        return _bounded(amount)
    if src == "C" and dst == "F":
        return _bounded(amount * Decimal(9) / Decimal(5) + Decimal(32))
    if src == "F" and dst == "C":
        return _bounded((amount - Decimal(32)) * Decimal(5) / Decimal(9))
    raise CalcError("temperature can only be converted between C and F")


# D298: three numbers joined by the same "/" or "-" with a year (four digits, or two at
# the end): "25/12/2026", "2026/12/25", "12/25/26", "2026-12-25", "25-12-2026". Such a
# date is refused, not computed as a division or a subtraction, also with more after it
# ("2026-12-25 + 1", "2026-12-25-1"). "1/2/3" and "5-3-1" stay.
_DATE_LIKE = re.compile(
    r"(?<![\d/.,])(?:"
    r"\d{4}\s*/\s*\d{1,2}\s*/\s*\d{1,2}"
    r"|\d{1,2}\s*/\s*\d{1,2}\s*/\s*(?:\d{4}|\d{2})"
    r"|\d{4}\s*-\s*\d{1,2}\s*-\s*\d{1,2}"
    r"|\d{1,2}\s*-\s*\d{1,2}\s*-\s*(?:\d{4}|\d{2})"
    r")(?!\d|[.,]\d)"
)

# A scientific number such as 1e2 or 3,14E-2: the letter is part of the number.
_SCI = re.compile(r"\d+(?:[.,]\d+)?[eE][+-]?\d+")


def _mask_scientific(text: str) -> str:
    return _SCI.sub("0", text)


def _to_python(text: str) -> str:
    words = [w.lower() for w in re.findall(r"[A-Za-z]+", text)]
    # Letters that belong to a scientific number are not currency words.
    leftover_words = [w for w in words if w not in {"e"} or not _SCI.search(text)]
    if any(w in _CURRENCY or _norm_unit(w) in _CURRENCY for w in leftover_words):
        raise CalcError("currency conversion is not supported")
    # "% of" is the only English the arithmetic path accepts; anything else
    # with a letter is a name or a unit phrase we did not recognise. "e" in
    # 1e2 is part of the number.
    stripped = _ALLOWED_NAMES.sub("0", _mask_scientific(_PERCENT_OF.sub(" ", text)))
    if re.search(r"[A-Za-z_°$€£¥₴]", stripped):
        raise CalcError(
            "names are not allowed; use numbers, operators, functions like round(3.14159; 2),"
            " or '10 km to mi'"
        )
    if "(" in text and re.search(r"\b[a-z]+\s*\(", text.lower()) and _ALLOWED_NAMES.search(text):
        # Arguments are separated by ";" or by a comma and a space; a decimal comma has
        # no space after it.
        text = re.sub(r"\s*;\s*|,\s+", ";", text)
        if "." in text:
            # "round(3.14159,2)": a dot decimal means a comma can only separate arguments.
            text = text.replace(",", ";")
    if "." in text and "," in text:
        raise CalcError("use only one kind of decimal separator, either ',' or '.'")
    if re.search(r"\d+[.,]\d+[.,]\d+", text):
        raise CalcError("a number may have only one decimal separator")
    expr = text.replace(",", ".").replace(";", ",")
    expr = _PERCENT_OF.sub("/100*", expr)
    expr = expr.replace("^", "**")
    expr = re.sub(r"%", "/100", expr)
    if re.search(r"[A-Za-z_]", _ALLOWED_NAMES.sub("0", _mask_scientific(expr))):
        raise CalcError("names are not allowed; use numbers, operators, or '10 km to mi'")
    if len(expr) > MAX_EXPRESSION_LENGTH * 2:
        raise CalcError("the expression is too long")
    return expr


def _paren_depth(expr: str) -> int:
    """Parentheses do not appear as AST nodes, so depth is counted in the text."""
    depth = most = 0
    for char in expr:
        if char == "(":
            depth += 1
            most = max(most, depth)
        elif char == ")":
            depth -= 1
            if depth < 0:
                raise CalcError("the expression is not valid arithmetic")
    if depth != 0:
        raise CalcError("the expression is not valid arithmetic")
    return most


def _evaluate(expr: str) -> Decimal:
    if _paren_depth(expr) > MAX_DEPTH:
        raise CalcError(f"the expression is nested deeper than {MAX_DEPTH}")
    try:
        tree = ast.parse(expr, mode="eval")
    except (SyntaxError, ValueError, UnicodeError):
        # ValueError: a NUL byte; UnicodeError: a lone surrogate (D102).
        raise CalcError("the expression is not valid arithmetic") from None
    with localcontext() as ctx:
        ctx.prec = _PREC
        ctx.Emax = MAX_RESULT_DIGITS * 2
        ctx.Emin = -MAX_RESULT_DIGITS * 2
        ctx.traps[DivisionByZero] = True
        ctx.traps[Overflow] = True
        ctx.traps[InvalidOperation] = True
        try:
            return _eval(tree, depth=0, source=expr)
        except DivisionByZero:
            raise CalcError("division by zero") from None
        except (Overflow, OverflowError):
            raise CalcError("the result is too large") from None
        except InvalidOperation:
            raise CalcError("the result is not a real number") from None


def _eval(node: ast.AST, depth: int, source: str = "") -> Decimal:
    if depth > MAX_DEPTH:
        raise CalcError(f"the expression is nested deeper than {MAX_DEPTH}")
    if isinstance(node, ast.Expression):
        return _eval(node.body, depth, source)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, float) and source:
            if node.value == 0.0:
                # A tiny nonzero literal underflows to the float 0.0; the written literal
                # tells it apart from a genuine zero.
                literal = ast.get_source_segment(source, node)
                if literal is not None:
                    mantissa = re.split("[eE]", literal, maxsplit=1)[0]
                    if any(ch != "0" and ch.isdecimal() for ch in mantissa):
                        raise CalcError(f"the result has more than {MAX_RESULT_DIGITS} digits")
            elif abs(node.value) >= 1e14 and math.isfinite(node.value):
                # A large integer written as 9151910284501533.0 or with an exponent
                # loses digits as a float: read it as it was written.
                literal = ast.get_source_segment(source, node)
                if literal is not None:
                    exact = Decimal(literal)
                    if exact == exact.to_integral_value() and exact >= 10 ** (
                        MAX_RESULT_DIGITS - 1
                    ):
                        return _bounded(exact)
        return _constant(node.value)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.UAdd):
        return _eval(node.operand, depth + 1, source)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -_eval(node.operand, depth + 1, source)
    if isinstance(node, ast.BinOp):
        left = _eval(node.left, depth + 1, source)
        right = _eval(node.right, depth + 1, source)
        if isinstance(node.op, ast.Add):
            return _bounded(left + right)
        if isinstance(node.op, ast.Sub):
            return _bounded(left - right)
        if isinstance(node.op, ast.Mult):
            return _bounded(left * right)
        if isinstance(node.op, ast.Div):
            if right == 0:
                raise CalcError("division by zero")
            return _bounded(left / right)
        if isinstance(node.op, ast.Pow):
            return _power(left, right)
        raise CalcError("this operator is not allowed")
    if isinstance(node, ast.Name) and node.id == "pi":
        return _PI
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and (node.func.id in FUNCTION_NAMES or node.func.id in _ALIASES)
        and not node.keywords
    ):
        if len(node.args) > MAX_ARGUMENTS:
            raise CalcError(f"at most {MAX_ARGUMENTS} arguments")
        args = [_eval(a, depth + 1, source) for a in node.args]
        return _bounded(_call(_ALIASES.get(node.func.id, node.func.id), args))
    # Other names, attributes, calls, subscripts, lambdas, strings, waits: refused.
    raise CalcError(
        "only numbers, + - * / ** (or ^), parentheses, % and the functions "
        + ", ".join(FUNCTION_NAMES)
        + " are allowed"
    )


def _call(name: str, args: list[Decimal]) -> Decimal:
    """One of ``FUNCTION_NAMES`` on already evaluated arguments."""

    def count(low: int, high: int | None = None) -> None:
        if not low <= len(args) <= (high if high is not None else low):
            raise CalcError(
                f"{name} takes {low if high is None else f'{low} to {high}'} argument(s)"
            )

    def whole(value: Decimal, low: int, high: int, what: str) -> int:
        if value != value.to_integral_value() or not low <= value <= high:
            raise CalcError(f"{what} must be a whole number from {low} to {high}")
        return int(value)

    if name == "sqrt":
        count(1)
        if args[0] < 0:
            raise CalcError("the square root of a negative number is not a real number")
        return args[0].sqrt()
    if name == "abs":
        count(1)
        return abs(args[0])
    if name in ("floor", "ceil"):
        count(1)
        return args[0].to_integral_value(rounding=ROUND_FLOOR if name == "floor" else ROUND_CEILING)
    if name == "round":
        count(1, 2)
        places = whole(args[1], 0, 12, "the places") if len(args) == 2 else 0
        return args[0].quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
    if name in ("min", "max", "sum", "avg"):
        count(1, MAX_ARGUMENTS)
        if name == "min":
            return min(args)
        if name == "max":
            return max(args)
        total = sum(args, Decimal(0))
        return total if name == "sum" else total / len(args)
    if name == "compound":
        # compound(principal, rate per period, periods) = principal * (1 + rate) ** periods
        count(3)
        periods = whole(args[2], 0, MAX_PERIODS, "the periods")
        return args[0] * (1 + args[1]) ** periods
    # pmt(rate per period, periods, loan): the payment of one period, as a positive number
    count(3)
    periods = whole(args[1], 1, MAX_PERIODS, "the periods")
    rate, loan = args[0], args[2]
    if rate == 0:
        return loan / periods
    if rate <= -1:
        raise CalcError("the rate must be above -100%")
    return loan * rate / (1 - (1 + rate) ** -periods)


def _constant(value: object) -> Decimal:
    if isinstance(value, bool) or value is None:
        raise CalcError("only numbers are allowed")
    if isinstance(value, int):
        return _bounded(Decimal(value))
    if isinstance(value, float):
        # Take the decimal the person wrote, not a binary float, when we can.
        return _bounded(Decimal(str(value)))
    if isinstance(value, complex):
        raise CalcError("the result is not a real number")
    raise CalcError("only numbers are allowed")


def _power(base: Decimal, exp: Decimal) -> Decimal:
    if base == 0 and exp <= 0:
        raise CalcError("zero cannot be raised to a zero or negative power")
    if exp == 0:
        return Decimal(1)
    if abs(exp) > MAX_EXPONENT_ABS:
        raise CalcError(f"the exponent may be at most {MAX_EXPONENT_ABS} in absolute value")
    if base < 0 and exp != exp.to_integral_value():
        raise CalcError("a negative base to a non-integer power is not allowed")
    if base != 0:
        # integer digits of |base|**exp: exp * log10|base| (a base near 1, as in 1.05**10, is small)
        digits = abs(float(exp)) * abs(math.log10(abs(float(base)))) + 1
        if digits > MAX_RESULT_DIGITS:
            raise CalcError("the result would be too large")
    try:
        result = base**exp
    except (InvalidOperation, Overflow, OverflowError, ValueError):
        raise CalcError("the result is too large") from None
    if not result.is_finite():
        raise CalcError("the result is too large")
    return _bounded(result)


def _number(raw: str) -> Decimal:
    if "." in raw and "," in raw:
        raise CalcError("use only one kind of decimal separator, either ',' or '.'")
    try:
        return _bounded(Decimal(raw.replace(",", ".")))
    except (InvalidOperation, ValueError):
        raise CalcError("the number is not valid") from None


def _bounded(value: Decimal) -> Decimal:
    if not value.is_finite():
        raise CalcError("the result is too large")
    # Significand digits plus the exponent, so 10**20 is refused too.
    digits = abs(value.adjusted()) + 1 if value != 0 else 1
    if digits > MAX_RESULT_DIGITS:
        raise CalcError(f"the result has more than {MAX_RESULT_DIGITS} digits")
    return value


def _format(value: Decimal) -> str:
    # 15 significant digits: the 28 of the working precision are noise to read
    # (1/3 is 0.333333333333333, a loan payment is 1001.24714051899).
    # An integer of 16 digits is within the limit: all of its digits are shown.
    exact_integer = (
        value.is_finite()
        and value.adjusted() == MAX_RESULT_DIGITS - 1
        and value == value.to_integral_value()
    )
    if value != 0 and value.adjusted() + 1 + 15 > 0 and not exact_integer:
        value = value.quantize(Decimal(1).scaleb(value.adjusted() - 14), rounding=ROUND_HALF_UP)
    text = format(value.normalize(), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    if text in {"-0", "+0", ""}:
        return "0"
    return text


def _brief(raw: str) -> str:
    text = " ".join(raw.split())
    return text if len(text) <= 20 else text[:19] + "…"
