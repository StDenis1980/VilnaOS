# SPDX-License-Identifier: GPL-3.0-or-later
"""The secretary's fixed steps with a model and programs that answer anything."""

from __future__ import annotations

import json
from datetime import date, datetime

import pytest
from test_secretary import PROGRAMS, Tools

from gloxi.secretary import Secretary, State

REQUESTS = [
    "What's in my calendar tomorrow?",
    "Add a meeting with Ola to my calendar on Friday at 10",
    "Cancel the meeting with Marta in my calendar",
    "Remind me in 20 minutes to call Ola",
    "Reply to Marta's email and say yes",
    "Find the email from Marta",
    "Find the file about the budget",
    "What's the weather in Valencia now?",
    "Show me the news",
    "When was the last backup?",
    "Make a backup now",
]

ANSWERS = [
    "",
    "not json",
    "[]",
    "null",
    "7",
    '{"id": ["x"], "action": 5, "shift_minutes": "9", "reply": 3, "text": null}',
    '{"title": "x", "date": "9999-99-99", "start_time": "99:99", "in_minutes": 1e999}',
    '{"title": "' + "x" * 100_000 + '", "text": "' + "y" * 100_000 + '", "days": 10**6}',
    '{"in_minutes": true, "days": true, "day_of_month": [1], "weekday": {"a": 1}}',
    "[" * 5000,
]

RESULTS = [None, [], "text", 5, {"events": "x"}, {"events": [None, 1, "a", {"id": 7}]},
           {"messages": [{"uid": "1"}, 3, None]}, {"matches": [{"path": 5}, None]},
           {"sources": [{"id": None}], "headlines": "x"}, {"available": True, "days": "x"},
           {"last_backup": "x", "enabled": 1}]  # fmt: skip


class Raw:
    def __init__(self, text: str):
        self.text = text

    def __call__(self, messages, schema):
        return self.text


@pytest.mark.parametrize("answer", ANSWERS)
@pytest.mark.parametrize("result", RESULTS)
def test_no_request_crashes_or_calls_a_program_it_was_not_offered(answer, result):
    operations = {op for _, op in PROGRAMS}
    for text in REQUESTS:
        tools = Tools({op: result for op in operations})
        told = "".join(
            Secretary(
                tools,
                Raw(answer),
                today=date(2026, 12, 16),
                user_turn=1,
                state=State(events=[{"id": "ev-1", "title": "x"}]),
                now=lambda: datetime(2026, 12, 16, 15, 30),
            ).run(text)
        )
        assert isinstance(told, str)
        assert all(name in PROGRAMS.values() or name == "files_search" for name in tools.names())
        for _, args in tools.calls:
            json.dumps(args)  # whatever went to a program is plain data
            assert "mail_send" not in args


def test_a_send_is_never_among_the_functions_a_recipe_calls():
    from gloxi import secretary

    with open(secretary.__file__, encoding="utf-8") as handle:
        source = handle.read()
    assert '"send"' not in source
