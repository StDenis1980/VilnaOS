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
    cases = pick.load_cases()[::7]  # every seventh: enough messages, a fast test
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
