# SPDX-License-Identifier: GPL-3.0-or-later
"""GLOXI_BENCH_MEMORY gives a bench conversation made-up facts, and off gives none."""

from __future__ import annotations

from gloxi.bench import chat_options, memory_fixture


def test_off_by_default():
    assert "memory" not in chat_options({})


def test_full_holds_more_than_few_and_reaches_the_prompt():
    few = chat_options({"GLOXI_BENCH_MEMORY": "few"})["memory"]
    full = chat_options({"GLOXI_BENCH_MEMORY": "full"})["memory"]
    assert len(full.facts()) > len(few.facts()) > 0
    assert len(full.block_for("local")) > len(few.block_for("local")) > 0


def test_an_unknown_value_is_off():
    assert chat_options({"GLOXI_BENCH_MEMORY": "maybe"})["memory"] is None
    assert memory_fixture.build("off") is None
