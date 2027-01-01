# SPDX-License-Identifier: GPL-3.0-or-later
"""Wiring of calculate and date_math: schemas, JSON calls, and the bench tasks."""

from __future__ import annotations

import json

import pytest
from fake_server import ScriptedLlamaServer
from helpers import LOCAL, TODAY, ask

from gloxi.bench import load_tasks, run_checks
from gloxi.llm import ChatClient
from gloxi.own import (
    DEFINITIONS,
    OWN_NAMES,
    call,
    call_outcome,
    definitions_json,
    is_own,
    token_estimate,
)

TASKS = {t.id: t for t in load_tasks()}


def test_definitions_are_short_english_and_name_the_two_functions():
    names = [d["function"]["name"] for d in DEFINITIONS]
    assert names == ["calculate", "date_math"]
    assert set(names) == OWN_NAMES
    for d in DEFINITIONS:
        fn = d["function"]
        assert d["type"] == "function"
        assert fn["description"].isascii() and len(fn["description"]) < 100
        assert "type" in fn["parameters"]
    calc = DEFINITIONS[0]["function"]["parameters"]
    assert calc["required"] == ["expression"]
    date = DEFINITIONS[1]["function"]["parameters"]
    assert date["required"] == ["base", "op"]
    assert set(date["properties"]["op"]["enum"]) == {
        "add",
        "subtract",
        "next_weekday",
        "this_weekday",
        "diff",
        "weekday",
    }
    # characters/4, rounded up: both functions together stay a short prefills.
    blob = definitions_json()
    tokens = token_estimate(blob)
    assert len(blob) < 1200 and tokens <= 300
    assert is_own("calculate") and is_own("date_math") and not is_own("files_read")


def test_call_accepts_json_and_refuses_bad_arguments_without_a_traceback():
    out = call("calculate", json.dumps({"expression": "15% of 240"}))
    assert out["status"] == "done" and out["result"] == "36"
    date = call("date_math", json.dumps({"base": "2026-11-17", "op": "add", "days": 3}))
    assert date["status"] == "done" and date["date"] == "2026-11-20"
    assert date["weekday"] == "Friday"
    for raw, text in (
        ("{not json", "not valid JSON"),
        ("[1]", "JSON object"),
        (json.dumps({"expression": 15}), "must be text"),
        (json.dumps({}), "must be text"),
        ("{" * 40, "not valid JSON"),
        (json.dumps({"expression": "1+1", "extra": 1}), "unknown field"),
    ):
        err = call("calculate", raw)
        assert err["status"] == "error" and text in err["message"]
        assert "Traceback" not in err["message"]
    missing = call("date_math", json.dumps({"base": "2026-11-17"}))
    assert missing["status"] == "error"
    no_such = call("files_read", "{}")
    assert no_such["status"] == "error" and "no function" in no_such["message"]
    outcome = call_outcome("calculate", json.dumps({"expression": "1/0"}))
    assert outcome.status == "error" and outcome.label == "gloxi"
    assert "zero" in outcome.message and "Traceback" not in outcome.for_model


def test_math_and_date_bench_tasks_pass_when_a_model_calls_the_functions():
    """The built-in tasks, with a fake model that calls calculate / date_math."""
    math = TASKS["math-uk-percent"]
    date = TASKS["date-uk-weekday"]
    assert math.prompt and date.prompt

    math_args = json.dumps({"expression": "15% of 240"})
    math_result = call("calculate", math_args)
    assert math_result["status"] == "done"
    math_answer = math_result["result"]  # "36", as the task asks: only the number
    assert run_checks(math_answer, math.checks) == []

    # Today in the system prompt is a Tuesday; three days later is Friday.
    today = TODAY().isoformat()
    assert TODAY().strftime("%A") == "Tuesday"
    date_args = json.dumps({"base": today, "op": "add", "days": 3})
    date_result = call("date_math", date_args)
    assert date_result["status"] == "done" and date_result["weekday"] == "Friday"
    date_answer = "п'ятниця"
    assert run_checks(date_answer, date.checks) == []


def test_fake_model_round_trip_calls_the_functions_and_passes_the_checks():
    """A scripted model calls the function, sees the result, and answers."""
    math = TASKS["math-uk-percent"]
    server = ScriptedLlamaServer(
        [("calculate", json.dumps({"expression": "15% of 240"}))],
        "36",
    )
    answer = _ask_with_own(server, math.prompt)
    assert answer == "36"
    assert run_checks(answer, math.checks) == []
    # The second request is the one after the function result.
    tool_msg = server.requests[1]["messages"][-1]
    assert tool_msg["role"] == "tool"
    body = json.loads(tool_msg["content"])
    assert body["status"] == "done" and body["result"] == "36"

    date = TASKS["date-uk-weekday"]
    today = TODAY().isoformat()
    server = ScriptedLlamaServer(
        [("date_math", json.dumps({"base": today, "op": "add", "days": 3}))],
        "п'ятниця",
    )
    answer = _ask_with_own(server, date.prompt)
    assert "п'ятниця" in answer
    assert run_checks(answer, date.checks) == []


def _ask_with_own(server: ScriptedLlamaServer, prompt: str) -> str:
    """One or two rounds: offer the own functions, run what the model calls."""
    client = ChatClient(LOCAL, transport=server.transport())
    messages = [{"role": "user", "content": prompt}]
    tools = DEFINITIONS
    parts: list[str] = []
    for _ in range(3):
        calls = []
        said: list[str] = []
        # ChatClient.stream_events if it exists; otherwise stream text only.
        stream_events = getattr(client, "stream_events", None)
        if stream_events is not None:
            from gloxi.llm import ToolCall

            for event in stream_events(messages, tools):
                if isinstance(event, ToolCall):
                    calls.append(event)
                elif isinstance(event, str):
                    said.append(event)
        else:
            said.append("".join(client.stream(messages, tools=tools)))
        parts.extend(said)
        if not calls:
            break
        messages.append(
            {
                "role": "assistant",
                "content": "".join(said) or None,
                "tool_calls": [c.as_message_part() for c in calls],
            }
        )
        for c in calls:
            result = call(c.name, c.arguments)
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": c.id,
                    "content": json.dumps(result, ensure_ascii=False),
                }
            )
        tools = None  # last round: the model must answer in words
    return "".join(parts)


def test_file_tools_offers_and_runs_them_without_the_security_layer():
    """Needs the proposed tools.py change; skipped on an unchanged main."""
    pytest.importorskip("sandro")
    import inspect

    from test_tools import tools

    from gloxi.tools import FileTools

    if "own" not in inspect.signature(FileTools.__init__).parameters:
        pytest.skip("needs the proposed tools.py change that adds FileTools(own=...)")
    t = tools(own=True)
    names = [d["function"]["name"] for d in t.definitions("15% of 240")]
    assert names[:5] == [
        "files_list",
        "files_search",
        "files_read",
        "files_create",
        "files_replace",
    ]
    assert names[-2:] == ["calculate", "date_math"]
    out = t.call("calculate", json.dumps({"expression": "15% of 240"}), user_turn=1)
    assert out.status == "done" and "36" in out.for_model
    # The fake security layer must not have been asked.
    assert t._client is None or getattr(t._client, "calls", []) == []
    # A greeting gets the same list: the cached start of the request must not move.
    assert [d["function"]["name"] for d in t.definitions("привіт")] == names


def test_conversation_answers_the_bench_tasks_through_the_own_functions():
    """Needs the proposed chat.py / tools.py change; skipped on an unchanged main."""
    pytest.importorskip("sandro")
    import inspect

    from test_tools import Connector, conversation, tools

    from gloxi.tools import FileTools

    if "own" not in inspect.signature(FileTools.__init__).parameters:
        pytest.skip("needs the proposed tools.py change that adds FileTools(own=...)")

    math = TASKS["math-uk-percent"]
    conn = Connector()
    ft = tools(conn, own=True)
    server = ScriptedLlamaServer(
        [("calculate", json.dumps({"expression": "15% of 240"}))],
        "36",
    )
    conv = conversation(server, ft)
    answer = ask(conv, math.prompt)
    assert run_checks(answer, math.checks) == []
    assert conn.made[0].calls == []  # no request_action

    date = TASKS["date-uk-weekday"]
    conn = Connector()
    ft = tools(conn, own=True)
    today = TODAY().isoformat()
    server = ScriptedLlamaServer(
        [("date_math", json.dumps({"base": today, "op": "add", "days": 3}))],
        "п'ятниця",
    )
    conv = conversation(server, ft)
    answer = ask(conv, date.prompt)
    assert run_checks(answer, date.checks) == []
    assert conn.made[0].calls == []
