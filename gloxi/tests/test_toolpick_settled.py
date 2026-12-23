# SPDX-License-Identifier: GPL-3.0-or-later
"""One message gets one set of program functions, however many times it is asked about.

The request, each round after a function ran and the check of hidden functions
all ask ``definitions(text)``. If the set moved between those calls, the local
model read the whole conversation again after every function (KLX, 20.12.2026).
"""

from __future__ import annotations

import pytest
from helpers import needs_checkout

from gloxi.bench import pick


@pytest.fixture(autouse=True)
def _bm25_picker(monkeypatch):
    monkeypatch.setenv("GLOXI_TOOLS_PICKER", "bm25")


@needs_checkout
def test_asking_again_about_the_same_message_keeps_the_set():
    listed = pick.listed_programs()
    cases = pick.load_cases()[:120]  # enough messages for a fast test
    moved = []
    for case in cases:
        tools = pick.file_tools(listed)
        first = pick.offered_names(tools, case.text)
        later = [pick.offered_names(tools, case.text) for _ in range(3)]
        if any(names != first for names in later):
            moved.append(case.text)
    assert not moved


@needs_checkout
def test_a_new_message_can_still_change_the_set():
    listed = pick.listed_programs()
    tools = pick.file_tools(listed)
    warm = pick.offered_names(tools)
    cases = pick.load_cases()
    changed = any(pick.offered_names(tools, case.text) != warm for case in cases[:40])
    assert changed


@needs_checkout
def test_a_function_the_model_just_called_stays_through_a_vague_reply(monkeypatch):
    from gloxi.tools import MAX_PROGRAM_FUNCTIONS, FileTools, ToolOutcome

    monkeypatch.setattr(
        FileTools,
        "_call_program",
        lambda self, program, raw, turn: ToolOutcome("op", None, "done", "ok", "", ""),
    )

    listed = pick.listed_programs()
    tools = pick.file_tools(listed)
    tools.definitions()
    tools.definitions("Turn on the dark theme")
    called = "settings_set_color_scheme"
    assert called in pick.offered_names(tools, "Turn on the dark theme")
    tools.call(called, "{}", user_turn=1)
    # A reply that names many other things (their words, none of them the theme).
    noise = "ok do it: backup, text size, accent colour, cloud folders, app update, sound"
    assert called in pick.offered_names(tools, noise)
    assert len(pick.offered_names(tools, noise)) > MAX_PROGRAM_FUNCTIONS  # files_* too
