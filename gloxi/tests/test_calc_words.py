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
    # Coverage: digit questions in the ten languages; not chains, "ninth", or an added "as a decimal".
    assert read >= 35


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
