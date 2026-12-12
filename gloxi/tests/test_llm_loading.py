# SPDX-License-Identifier: GPL-3.0-or-later
"""A request that meets "Loading model" waits for the server instead of failing."""

import httpx
import pytest

from gloxi import llm
from gloxi.config import ModelEndpoint

ENDPOINT = ModelEndpoint(url="http://127.0.0.1:9/v1", model="m")
LOADING = {"error": {"message": "Loading model", "code": 503}}
SSE = (
    'data: {"choices":[{"delta":{"content":"Привіт"}}]}\n\n'
    'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n'
)


def client(fail_times, other=None):
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) <= fail_times:
            return httpx.Response(other or 503, json=LOADING if not other else {})
        if b'"stream":true' in request.content.replace(b" ", b""):
            return httpx.Response(200, text=SSE, headers={"content-type": "text/event-stream"})
        body = {"choices": [{"message": {"content": "ok"}}]}
        return httpx.Response(200, json=body)

    return llm.ChatClient(ENDPOINT, transport=httpx.MockTransport(handler)), calls


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(llm, "LOADING_STEP", 0.0)


MESSAGES = [{"role": "user", "content": "hi"}]


def test_a_complete_waits_while_the_model_loads():
    c, calls = client(3)
    assert c.complete(MESSAGES) == "ok"
    assert len(calls) == 4


def test_a_stream_waits_while_the_model_loads():
    c, calls = client(2)
    assert "".join(e for e in c.stream_events(MESSAGES) if isinstance(e, str)) == "Привіт"
    assert len(calls) == 3


def test_another_error_is_not_retried():
    c, calls = client(5, other=500)
    with pytest.raises(llm.ModelError):
        c.complete(MESSAGES)
    assert len(calls) == 1


def test_it_gives_up_when_the_model_never_loads(monkeypatch):
    monkeypatch.setattr(llm, "LOADING_WAIT", 0.0)
    c, calls = client(99)
    with pytest.raises(llm.ModelError, match="503"):
        c.complete(MESSAGES)
    assert len(calls) == 1


def test_a_warm_up_waits_while_the_model_loads_and_then_reads_the_prompt():
    c, calls = client(3)
    c.prefill(MESSAGES)
    assert len(calls) == 4
    assert b'"max_tokens":1' in calls[-1].content.replace(b" ", b"")


def test_a_warm_up_stops_waiting_when_a_message_arrives(monkeypatch):
    c, calls = client(99)
    slept = []

    def sleep(_seconds):
        slept.append(True)
        c.cancel_prefill()  # the person typed while the model was loading

    monkeypatch.setattr(llm.time, "sleep", sleep)
    with pytest.raises(llm.ModelError):
        c.prefill(MESSAGES)
    assert len(slept) == 1 and len(calls) == 2
