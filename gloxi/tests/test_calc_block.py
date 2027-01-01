# SPDX-License-Identifier: GPL-3.0-or-later
"""The computed number is shown by the program, and a wrong number in the text is flagged."""

from __future__ import annotations

import json

import pytest
from fake_server import ScriptedLlamaServer
from helpers import ask, make_conversation

from gloxi.calc_block import LABEL, Computation, block, record, shows


def test_block_names_expression_and_result_in_the_language_of_the_message():
    comp = record(json.dumps({"expression": "849 * (1 - 35%)"}), "551.85")
    assert comp is not None
    out = block("Ціна — 551,85.", [comp], "uk")
    assert out.startswith("\n\n") and LABEL["uk"] in out
    assert "849 * (1 - 35%) = 551.85" in out
    assert "\n" not in out.strip()  # the number matches: no warning line


def test_a_wrong_number_in_the_text_gets_a_warning_and_the_right_one_does_not():
    comp = Computation("48371 * 927", "44839917", "44839917")
    assert shows("It is 44 839 917.", comp) and shows("= 44,839,917", comp)
    assert not shows("It is 44839971.", comp) and not shows("no numbers", comp)
    wrong = block("It is 44839971.", [comp], "en")
    assert wrong.count("\n") == 3 and wrong.rstrip().endswith("trust the computed one.")
    assert block("It is 44839917.", [comp], "en").count("\n") == 2


def test_unit_results_compare_on_the_number_and_bad_input_records_nothing():
    comp = record(json.dumps({"expression": "10 km to mi"}), "6.2137119223733 mi")
    assert comp is not None and comp.result == "6.2137119223733"
    assert shows("10 km is about 6.2137119223733 miles", comp)
    assert record("{not json", "1") is None
    assert record(json.dumps({"expression": 5}), "1") is None
    assert record(json.dumps({"expression": "1+1"}), "") is None
    assert block("x", [], "uk") == ""


def test_conversation_adds_the_block_after_a_model_that_gets_the_number_wrong():
    pytest.importorskip("sandro")
    from test_tools import tools

    # Two calls in one answer: the model still words the answer, and is checked.
    server = ScriptedLlamaServer(
        [
            ("calculate", json.dumps({"expression": "48371 * 927"})),
            ("calculate", json.dumps({"expression": "2 + 2"})),
        ],
        "The product is 44839971.",
    )
    conv = make_conversation(server)
    conv.tools = tools(own=True)
    text = ask(conv, "What is the product of 48371 and 927, and 2 and 2?")
    assert "The product is 44839971." in text
    assert "Computed by the program: 48371 * 927 = 44839917" in text
    assert "trust the computed one" in text
    # The stored answer is the same text, so the next turn sees the block too.
    assert conv.history[-1]["content"] == text


def test_a_lone_calculate_is_answered_by_the_program_without_a_second_model_round():
    pytest.importorskip("sandro")
    from test_tools import tools

    server = ScriptedLlamaServer(
        [("calculate", json.dumps({"expression": "48371 * 927"}))],
        "must not be asked again",
    )
    conv = make_conversation(server)
    conv.tools = tools(own=True)
    text = ask(conv, "What is the product of 48371 and 927?")
    assert text == "Computed by the program: 48371 * 927 = 44839917"
    assert len(server.requests) == 1  # only the round that chose the function
    assert conv.history[-1]["content"] == text


def test_direct_answer_is_one_line_and_only_for_one_computation():
    from gloxi.calc_block import direct_answer

    one = Computation("2 + 2", "4", "4")
    assert direct_answer([one], "en") == "Computed by the program: 2 + 2 = 4"
    assert direct_answer([one, one], "en") == "" and direct_answer([], "en") == ""


def test_only_a_pure_sum_is_answered_without_the_model():
    from gloxi.calc_block import pure_expression, quick_answer

    assert pure_expression("48371 * 927 =") == "48371 * 927"
    assert pure_expression("(1250 - 387) × 14 + 96 ÷ 8") == "(1250 - 387) * 14 + 96 / 8"
    assert pure_expression("18,5% * 2340") == "18,5% * 2340"
    # Dates, phone numbers, plain numbers, words and lists are not sums.
    for text in (
        "2026-12-18",
        "18-12-2026",
        "+" + " ".join(["000"] * 4),
        "-".join(["000"] * 3),
        "1234",
        "",
        "what is 2+2",
        "1, 2, 3",
        "3.5",
        "12 / 5 / 2026 and more",
    ):
        assert pure_expression(text) is None, text
    answer = quick_answer("7 / 16", "en")
    assert answer == "Computed by the program: 7 / 16 = 0.4375"
    assert quick_answer("1 / 0", "en") is None  # refused: the model path decides


def test_conversation_answers_a_pure_sum_without_calling_the_model():
    pytest.importorskip("sandro")
    from test_tools import tools

    server = ScriptedLlamaServer("must not be asked")
    conv = make_conversation(server)
    conv.tools = tools(own=True)
    text = ask(conv, "48371 * 927")
    assert text == "Обчислено програмою: 48371 * 927 = 44839917" or text.endswith(
        "48371 * 927 = 44839917"
    )
    assert server.requests == []
    assert conv.history[-1]["content"] == text
    # Without the own functions the message goes to the model as before.
    conv2 = make_conversation(ScriptedLlamaServer("ok"))
    assert ask(conv2, "48371 * 927") == "ok"


def test_a_rounded_number_shows_the_computed_one_and_a_wrong_one_does_not():
    comp = Computation("pmt(3.5%/12, 300, 200000)", "1001.24714051899", "1001.24714051899")
    for fine in ("Payment 1001.25", "1 001,25 per month", "about 1001", "1001.2471"):
        assert shows(fine, comp), fine
    for wrong in ("Payment 1002.25", "1001.30", "1000"):
        assert not shows(wrong, comp), wrong


def test_the_status_line_is_shown_while_the_call_is_prepared_and_never_enters_the_answer():
    pytest.importorskip("sandro")
    from test_tools import tools

    server = ScriptedLlamaServer([("calculate", json.dumps({"expression": "2 + 2"}))], "x")
    conv = make_conversation(server)
    conv.tools = tools(own=True)
    seen: list[str | None] = []
    conv.on_status = seen.append
    text = ask(conv, "What is two plus two, in a sentence?")
    assert seen[0] and "…" in seen[0]  # said first, before the function ran
    assert seen[-1] is None  # and always cleared
    assert seen[0] not in text and seen[0] not in conv.history[-1]["content"]


def test_a_plain_answer_shows_no_status_line_but_still_clears_it():
    from helpers import make_conversation as make

    conv = make(ScriptedLlamaServer("hello"))
    seen: list[str | None] = []
    conv.on_status = seen.append
    assert ask(conv, "hi") == "hello"
    assert [s for s in seen if s is not None] == []


def test_a_lone_number_is_not_a_computation_and_the_model_still_answers():
    pytest.importorskip("sandro")
    from test_tools import tools

    server = ScriptedLlamaServer(
        [("calculate", json.dumps({"expression": "23"}))], "The deposit is returned in 14 days."
    )
    conv = make_conversation(server)
    conv.tools = tools(own=True)
    said = ask(conv, "Within how many days is the deposit returned?")
    assert "14 days" in said
    assert "23 = 23" not in said
