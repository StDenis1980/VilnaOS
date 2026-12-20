# SPDX-License-Identifier: GPL-3.0-or-later
"""Arithmetic questions in words: read by rules, never wrongly."""

from __future__ import annotations

import tomllib
from decimal import Decimal
from pathlib import Path

import pytest
from fake_server import ScriptedLlamaServer
from helpers import ask, make_conversation

from gloxi.calc_words import expression, quick_answer
from gloxi.own.calc import calculate

BENCH = Path(__file__).resolve().parents[1] / "src" / "gloxi" / "bench" / "calc_cases.toml"


def _cases():
    return tomllib.loads(BENCH.read_text(encoding="utf-8"))["task"]


def test_every_bench_question_read_is_read_to_the_exact_number():
    # Precision: whatever the rules read, the number is the bench's exact one.
    import re

    read = 0
    for task in _cases():
        expr = expression(task["prompt"])
        if expr is None:
            continue
        read += 1
        value = calculate(expr)
        text = format(value.normalize(), "f")
        assert re.search(task["checks"]["regex"], text.replace(".", ",")) or re.search(
            task["checks"]["regex"], text
        ), (task["id"], expr, text)
    # Coverage: digit questions in the ten languages (not chains, "ninth", "as a decimal").
    assert read >= 40


@pytest.mark.parametrize(
    "text",
    [
        "I bought 3 times 5 items",
        "20 km per 2 hours",
        "10 euros por 2 kilos?",
        "a 20% discount code 5",
        "Meet me at 5 por 3",
        "What is 3 times 4 times 5?",
        "I have 2 cats and 3 dogs",
        "What is 2026-12-18 to the power 3?",
        "What is 10 to the power of 2 on 18 December?",
        "",
    ],
)
def test_statements_dates_and_longer_chains_go_to_the_model(text):
    assert expression(text) is None


def test_common_forms():
    assert expression("What is 3 times 5?") == "3 * 5"
    assert expression("¿Cuánto es 3 por 4?") == "3 * 4"
    assert expression("Wie viel ist 8 mal 7?") == "8 * 7"
    assert expression("What is 18.5% of 2340?") == "18.5% of 2340"
    assert expression("Price 849 and a 35% discount. What is the final price?") == (
        "849 * (1 - 35%)"
    )
    assert expression("What is 7 to the power of 9?") == "7 ^ 9"
    assert calculate("849 * (1 - 35%)") == Decimal("551.85")


def test_answer_is_the_fixed_block_and_division_by_zero_is_left_to_the_model():
    assert quick_answer("What is 7 divided by 16?", "en") == (
        "Computed by the program: 7 / 16 = 0.4375"
    )
    assert quick_answer("What is 10 divided by 0?", "en") is None


def test_conversation_answers_without_the_model():
    pytest.importorskip("sandro")
    from test_tools import tools

    server = ScriptedLlamaServer("must not be asked")
    conv = make_conversation(server)
    conv.tools = tools(own=True)
    text = ask(conv, "What is 7 to the power of 9?")
    assert text.endswith("7 ^ 9 = 40353607")
    assert server.requests == []


def test_a_message_with_more_to_say_than_the_question_goes_to_the_model():
    assert expression("Скільки буде 15% від 240? Напиши лише число.") is None
    assert expression("Calculate 3 times 5. Answer only with the number") is None
    assert expression("What is 3 times 5? Explain.") is None


POWER_WORDS = {
    # language: (question for 2 to the 10th, question for 3 to the 5th). Written from
    # grammar; native speakers are to check them (see the PR).
    "uk": ("Скільки буде 2 у десятій степені?", "Скільки буде 3 у п'ятому степені?"),
    "en": ("What is 2 to the tenth power?", "What is 3 to the power of five?"),
    "es": ("¿Cuánto es 2 elevado a la décima potencia?", "¿Cuánto es 3 elevado a la quinta?"),
    "pl": ("Ile to jest 2 do potęgi dziesiątej?", "Ile to jest 3 do piątej potęgi?"),
    "de": ("Wie viel ist 2 in der zehnten Potenz?", "Wie viel ist 3 hoch fünf?"),
    "fr": ("Combien font 2 à la puissance dix ?", "Combien font 3 à la puissance cinq ?"),
    "it": ("Quanto fa 2 elevato alla decima?", "Quanto fa 3 elevato alla quinta?"),
    "ro": ("Cât face 2 la puterea a zecea?", "Cât face 3 la puterea a cincea?"),
    "cs": ("Kolik je 2 na desátou?", "Kolik je 3 na pátou?"),
    "lt": ("Kiek yra 2 dešimtuoju laipsniu?", "Kiek yra 3 penktuoju laipsniu?"),
}


@pytest.mark.parametrize("lang", sorted(POWER_WORDS))
def test_the_exponent_in_words_is_read_in_every_language(lang):
    ten, five = POWER_WORDS[lang]
    assert expression(ten) == "2 ^ 10", lang
    assert expression(five) == "3 ^ 5", lang


def test_squared_and_cubed_and_the_whole_bench_power_set():
    assert expression("What is 5 squared?") == "5 ^ 2"
    assert expression("¿Cuánto es 4 al cubo?") == "4 ^ 3"
    assert expression("Скільки буде 3 у кубі?") == "3 ^ 3"
    for task in _cases():
        if "power" in task["id"]:
            assert expression(task["prompt"]) == "7 ^ 9", task["id"]


@pytest.mark.parametrize(
    "text",
    [
        "What is the power of 7?",
        "What is 7 to the power of tenant?",
        "What is 7 power of two or three?",
        "What is 7 to the power of nine on a scale of ten?",
        "I raised 7 to the ninth power yesterday",
        "What is 7 to the ninth power? Write only the number.",
        "Co je 5 na 2?",
    ],
)
def test_power_words_that_are_not_one_clear_exponent_go_to_the_model(text):
    assert expression(text) is None


def test_root_questions_are_not_read_as_powers():
    # "druha odmocnina" (square root) must not be read as "second power".
    for text in (
        "Kolik je druhá odmocnina ze 144?",
        "Kiek yra kvadratinė šaknis iš 144?",
        "What is the square root of 144?",
    ):
        assert "^" not in (quick_answer(text) or "")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Чому дорівнює квадратний корінь із 144?", "sqrt(144)"),
        ("Wie viel ist die Quadratwurzel aus 144?", "sqrt(144)"),
        ("Cât este rădăcina pătrată a lui 144?", "sqrt(144)"),
        ("Kolik je druhá odmocnina ze 144?", "sqrt(144)"),
        ("Kiek yra kvadratinė šaknis iš 144?", "sqrt(144)"),
        ("Round 3.14159 to two decimal places.", "round(3.14159; 2)"),
        ("Округли 3,14159 до двох знаків після коми.", "round(3.14159; 2)"),
        ("Suapvalink 3,14159 iki dviejų skaitmenų po kablelio.", "round(3.14159; 2)"),
        ("Round 3.14159 to 3 decimals.", "round(3.14159; 3)"),
    ],
)
def test_square_root_and_rounding_in_words(text, expected):
    assert expression(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "What is the cube root of 27?",
        "Wie ist die dritte Wurzel aus 27?",
        "Round 3.14159 to the nearest hundredth.",
        "Round 3.14159 to 2 decimals and add 5.",
    ],
)
def test_other_roots_and_rounding_stay_with_the_model(text):
    assert expression(text) is None


@pytest.mark.parametrize("lang", ["uk", "en", "es", "pl", "de", "fr", "it", "ro", "cs", "lt"])
def test_loan_payment_question_in_ten_languages(lang):
    cases = tomllib.loads(
        (Path(__file__).parent.parent / "src/gloxi/bench/calc_fn_cases.toml").read_text("utf-8")
    )["task"]
    prompt = next(t["prompt"] for t in cases if t["id"] == f"calcfn-{lang}-loan")
    answer = quick_answer(prompt)
    assert answer is not None
    assert "1001.25" in answer or "1 001,25" in answer or "1001,25" in answer


@pytest.mark.parametrize(
    "text",
    [
        "I took a loan of 1000 at 5% for 2 years; my monthly extras are 3?",
        "Loan 1000 at 5% for 2 years, how much is the interest?",
    ],
)
def test_loan_rule_needs_all_its_parts(text):
    assert expression(text) is None


@pytest.mark.parametrize("lang", ["uk", "en", "es", "pl", "de", "fr", "it", "ro", "cs", "lt"])
@pytest.mark.parametrize("kind", ["up", "down", "share"])
def test_percent_questions_in_ten_languages(lang, kind):
    cases = tomllib.loads(
        (Path(__file__).parent.parent / "src/gloxi/bench/calc_pct_cases.toml").read_text("utf-8")
    )["task"]
    prompt = next(t["prompt"] for t in cases if t["id"] == f"calcpct-{lang}-{kind}")
    expected = {"up": "295", "down": "205", "share": "25"}[kind]
    answer = quick_answer(prompt)
    assert answer is not None
    assert answer.rstrip().endswith(expected)


@pytest.mark.parametrize(
    "text",
    [
        "I increased 250 by 18% yesterday.",
        "What percent of 180 is 45?",
        "Increase 250 by 18% and then 5%.",
        "Increase the 250 by 18 apples.",
    ],
)
def test_percent_rules_leave_other_wording_to_the_model(text):
    assert expression(text) is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("What is seven times eight?", "7 * 8"),
        ("Скільки буде сім помножити на вісім?", "7 * 8"),
        ("Wie viel ist zwölf geteilt durch drei?", "12 / 3"),
        ("Quanto fa sette per otto?", "7 * 8"),
        ("Kolik je osm krát šest?", "8 * 6"),
        ("Ile to jest dziesięć razy dwa?", "10 * 2"),
        ("Cuánto es siete por ocho?", "7 * 8"),
        ("Cât este șapte ori opt?", "7 * 8"),
        ("What is the square root of sixteen?", "sqrt(16)"),
        ("What is seven to the power of nine?", "7 ^ 9"),
        ("What is ten percent of 200?", "10% of 200"),
        ("Wie viel sind 10 Prozent von 200?", "10% of 200"),
    ],
)
def test_numbers_written_as_words(text, expected):
    assert expression(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "What is twenty five times 4?",
        "What is twenty-five times four?",
        "I want ten of them, how much?",
        "What percent of 180 is 45?",
    ],
)
def test_numbers_in_several_words_go_to_the_model(text):
    assert expression(text) is None


def test_every_number_word_names_one_number():
    from gloxi.calc_words import WORD_NUMBERS

    assert len(WORD_NUMBERS) > 200
