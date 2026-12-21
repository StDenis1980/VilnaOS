# SPDX-License-Identifier: GPL-3.0-or-later
"""Date questions with ISO dates: read by rules, never wrongly."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from gloxi.calc_dates import answer
from gloxi.calc_words import quick_answer

BENCH = Path(__file__).resolve().parents[1] / "src" / "gloxi" / "bench" / "calc_date_cases.toml"


def _cases():
    return tomllib.loads(BENCH.read_text(encoding="utf-8"))["task"]


def test_every_bench_date_question_is_answered_by_the_rules_with_the_block():
    for case in _cases():
        lang = case["id"].split("-")[1]
        got = quick_answer(case["prompt"], lang)
        assert got, case["id"]
        assert ":" in got, case["id"]


def test_three_forms_in_english():
    assert "Sunday" in quick_answer("What day of the week is 2027-03-14?", "en")
    assert "2027-02-01" in quick_answer("What date is 45 days after 2026-12-18?", "en")
    assert "73" in quick_answer("How many days between 2026-12-18 and 2027-03-01?", "en")


@pytest.mark.parametrize(
    "text",
    [
        "I will see her on 2027-03-14 and then 45 days later we meet",  # statement
        "What is 2026-12-18 minus 5?",  # arithmetic, not a date question
        "What date is 45 days after before 2026-12-18?",  # both directions
        "What day of the week is 2027-02-30?",  # not a date
        "What day of the week is next Monday?",  # no ISO date
        "What day of the week is 2027-03-14? Then write me a poem about it.",
    ],
)
def test_other_messages_go_to_the_model(text):
    assert answer(text, "en") is None
