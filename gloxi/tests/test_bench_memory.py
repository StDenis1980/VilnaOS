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


def test_a_full_memory_fits_its_share_of_the_window_and_keeps_the_newest():
    from gloxi.context_budget import estimate_tokens
    from gloxi.memory import CONTEXT_SHARE, KNOWN_HEADER, OLDER_NOT_SHOWN

    mem = chat_options({"GLOXI_BENCH_MEMORY": "full"})["memory"]
    facts = mem.facts()
    mem.share_with_cloud = True
    small = mem.block_for("local", 4096)
    assert estimate_tokens(small) <= 4096 * CONTEXT_SHARE
    assert small.startswith(KNOWN_HEADER) and OLDER_NOT_SHOWN in small
    assert facts[-1] in small and facts[0] not in small
    assert small == mem.block_for("local", 4096)  # stable: the cached prompt start holds
    # A bigger window or the cloud shows more, or all.
    assert len(mem.block_for("local", 32768)) > len(small)
    assert OLDER_NOT_SHOWN not in mem.block_for("cloud", 4096)


def test_a_few_facts_are_never_cut():
    from gloxi.memory import OLDER_NOT_SHOWN

    mem = chat_options({"GLOXI_BENCH_MEMORY": "few"})["memory"]
    block = mem.block_for("local", 4096)
    assert all(f in block for f in mem.facts()) and OLDER_NOT_SHOWN not in block
