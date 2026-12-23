# SPDX-License-Identifier: GPL-3.0-or-later
"""gloxi.bench.results (D104): one JSON result format, time to the first word, tokens.

The model is always a fake one (``fake_server``). The tests at the end that run the scenario
sets through ``--results-json`` need the proposed changes to ``agent_scenario``,
``dialog_scenario``, ``mail_scenario`` and ``bench/__main__.py``; without them they skip.
"""

from __future__ import annotations

import importlib.util
import inspect
import json
import math
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fake_server import FakeLlamaServer, ScriptedLlamaServer
from helpers import LOCAL, TODAY

from gloxi.bench import agent_scenario, dialog_scenario, guess_language, mail_scenario, results
from gloxi.chat import Conversation
from gloxi.config import RouterPolicy
from gloxi.llm import ChatClient, ModelError, ModelUnavailable, ToolCall
from gloxi.router import Router

# --- helpers -------------------------------------------------------------------------


class UsageServer(ScriptedLlamaServer):
    """A scripted server that, like llama-server, ends a stream with the token counts."""

    def __init__(self, *turns, prompt=120, completion=9, usage=True, timings=None):
        super().__init__(*turns)
        self.prompt, self.completion = prompt, completion
        self.usage, self.timings = usage, timings

    def _extra(self) -> dict:
        extra: dict = {}
        if self.usage:
            extra["usage"] = {
                "prompt_tokens": self.prompt,
                "completion_tokens": self.completion,
                "total_tokens": self.prompt + self.completion,
            }
        if self.timings:
            extra["timings"] = self.timings
        return extra

    def _handle(self, request):
        response = super()._handle(request)
        if request.url.path.endswith("/models"):
            return response
        body = json.loads(request.content)
        if not body.get("stream"):
            data = response.json()
            data.update(self._extra())
            return httpx.Response(200, json=data)
        chunk = {"choices": [], **self._extra()}
        text = response.text.replace("data: [DONE]", f"data: {json.dumps(chunk)}\n\ndata: [DONE]")
        return httpx.Response(
            200, content=text.encode(), headers={"content-type": "text/event-stream"}
        )


class Clock:
    """A clock that moves only when the test says so."""

    def __init__(self, *times: float) -> None:
        self.times = list(times)
        self.now = 0.0

    def __call__(self) -> float:
        if self.times:
            self.now = self.times.pop(0)
        return self.now


def client_for(server, **kw):
    client = ChatClient(LOCAL, transport=server.transport())
    return client, results.attach(client, **kw)


def messages(text="Hello"):
    return [{"role": "system", "content": "SYS"}, {"role": "user", "content": text}]


def tool_def(name):
    return {"type": "function", "function": {"name": name, "parameters": {"type": "object"}}}


def conversation(client):
    return Conversation(Router(client, None, RouterPolicy()), "SYS", today=TODAY)


def ask(conv, text, timer):
    return "".join(timer.pieces(conv.ask(text, conv.route(text))))


def step(**kw):
    """A step record with sensible defaults."""
    base = {
        "index": 0,
        "prompt": "p",
        "answer": "Hello, how are you today?",
        "lang": "en",
        "failed": [],
        "check_names": results.AGENT_CHECKS,
        "calls": [],
        "measure": results.measure_of([], 0.5, 1.0, "Hello", "p"),
    }
    return results.step_record(**{**base, **kw})


# --- watching a client ---------------------------------------------------------------


def test_attach_is_once_per_client_and_a_plain_client_has_no_meter():
    client, meter = client_for(UsageServer("Hi"))
    assert results.attach(client) is meter
    assert results.meter_of(client) is meter
    assert results.meter_of(ChatClient(LOCAL, transport=UsageServer("x").transport())) is None
    assert results.meter_of(object()) is None


def test_a_streamed_answer_gives_the_servers_counts_and_the_first_token_time():
    server = UsageServer("Hello there", prompt=321, completion=12)
    client, meter = client_for(server, clock=Clock(10.0, 10.4, 11.0))
    assert "".join(client.stream(messages())) == "Hello there"
    (request,) = meter.requests
    assert (request.prompt_tokens, request.completion_tokens) == (321, 12)
    assert request.first_token_s == pytest.approx(0.4)
    assert request.seconds == pytest.approx(1.0)
    assert request.stream and request.error is None
    assert request.as_dict()["tokens_source"] == "usage"


def test_a_streaming_request_asks_for_usage_and_nothing_else_changes():
    server = UsageServer("Hi")
    client, _ = client_for(server)
    list(client.stream(messages()))
    plain_server = UsageServer("Hi")
    plain = ChatClient(LOCAL, transport=plain_server.transport())
    list(plain.stream(messages()))
    sent = dict(server.requests[0])
    assert sent.pop("stream_options") == {"include_usage": True}
    assert sent == plain_server.requests[0]


def test_usage_is_not_asked_for_when_the_caller_does_not_want_it():
    server = UsageServer("Hi", usage=False)
    client, meter = client_for(server, include_usage=False)
    list(client.stream(messages()))
    assert "stream_options" not in server.requests[0]
    assert meter.requests[0].prompt_tokens is None


def test_a_whole_answer_gives_the_counts_and_no_first_token():
    server = UsageServer("Whole answer", prompt=50, completion=3)
    client, meter = client_for(server)
    assert client.complete(messages()) == "Whole answer"
    (request,) = meter.requests
    assert (request.prompt_tokens, request.completion_tokens) == (50, 3)
    assert request.first_token_s is None and not request.stream
    assert "stream_options" not in server.requests[0]


def test_without_counts_the_tokens_are_estimated_from_the_text():
    server = UsageServer("x" * 70, usage=False)
    client, meter = client_for(server)
    body = messages("y" * 700)
    list(client.stream(body))
    (request,) = meter.requests
    packed = json.dumps(body, ensure_ascii=False)
    assert request.prompt_tokens is None and not request.has_usage
    assert request.prompt == math.ceil(len(packed) / 3.5)
    assert request.completion == math.ceil(70 / 3.5) == 20
    assert request.as_dict()["tokens_source"] == "estimate"


def test_the_functions_offered_are_part_of_the_estimate_and_are_named():
    server = UsageServer("ok", usage=False)
    client, meter = client_for(server)
    tools = [tool_def("settings_get"), tool_def("calendar_list_events")]
    list(client.stream_events(messages(), tools))
    request = meter.requests[0]
    assert request.offered == ["settings_get", "calendar_list_events"]
    bare = results.estimate_tokens(json.dumps(messages(), ensure_ascii=False))
    assert request.est_prompt_tokens > bare


def test_llama_server_timings_stand_in_for_usage():
    timings = {"prompt_n": 40, "cache_n": 60, "predicted_n": 7, "prompt_per_second": 16.5}
    timings["predicted_per_second"] = 9.25
    server = UsageServer("ok", usage=False, timings=timings)
    client, meter = client_for(server)
    list(client.stream(messages()))
    request = meter.requests[0]
    assert (request.prompt_tokens, request.completion_tokens) == (100, 7)
    assert (request.prompt_per_s, request.completion_per_s) == (16.5, 9.25)


def test_the_calls_the_model_asked_for_are_kept_whole_with_their_arguments():
    args = json.dumps({"scheme": "dark", "reason": "asked"})
    server = UsageServer([("settings_set_color_scheme", args), ("settings_get", "{}")], "Done")
    client, meter = client_for(server)
    events = list(client.stream_events(messages(), [tool_def("settings_get")]))
    assert [e.name for e in events if isinstance(e, ToolCall)] == [
        "settings_set_color_scheme",
        "settings_get",
    ]
    request = meter.requests[0]
    assert request.requested[0] == {"name": "settings_set_color_scheme", "arguments": args}
    assert request.requested[1]["name"] == "settings_get"
    assert request.first_token_s is not None  # the first fragment of a call is a first token


def test_the_first_token_time_is_that_of_the_first_chunk_not_the_last():
    meter = results.UsageMeter(Clock(0.0, 0.3, 0.9))
    entry = meter.begin({"messages": []}, stream=True)  # starts the clock at 0.0
    for text in ("Hel", "lo"):
        chunk = {"choices": [{"delta": {"content": text}}]}
        meter.see_line(entry, "data: " + json.dumps(chunk))
    assert entry.first_token_s == pytest.approx(0.3)
    assert entry.est_chars == 5


def test_the_prefill_that_warms_the_cache_is_not_a_request_of_a_step():
    client, meter = client_for(UsageServer("x"))
    client.prefill(messages(), [tool_def("a")])
    assert meter.requests == []
    client.complete(messages())
    assert len(meter.requests) == 1


def test_a_failing_server_is_recorded_and_still_raises():
    failing = ChatClient(LOCAL, transport=FakeLlamaServer(status=500).transport())
    meter = results.attach(failing)
    with pytest.raises(ModelError):
        list(failing.stream(messages()))
    with pytest.raises(ModelError):
        failing.complete(messages())
    assert [r.error is not None for r in meter.requests] == [True, True]
    assert "ModelError" in meter.requests[0].error
    assert all(r.seconds is not None for r in meter.requests)


def test_a_model_that_cannot_be_reached_is_recorded_and_still_raises():
    def refuse(request):
        raise httpx.ConnectError("refused", request=request)

    client = ChatClient(LOCAL, transport=httpx.MockTransport(refuse))
    meter = results.attach(client)
    with pytest.raises(ModelUnavailable):
        list(client.stream(messages()))
    assert meter.requests[0].error is not None


def test_availability_checks_pass_through_untouched():
    client, meter = client_for(UsageServer("x"))
    assert client.is_available()
    assert meter.requests == []


# --- one message ---------------------------------------------------------------------


def test_the_first_word_is_the_first_piece_with_a_letter_in_it():
    clock = Clock(0.0, 0.5, 3.0)  # start, "Hi", then finish
    timer = results.StepTimer(clock=clock)
    assert list(timer.pieces(["", "  \n", "Hi", " there"])) == ["", "  \n", "Hi", " there"]
    measure = timer.finish("Hi there", prompt_text="hello")
    assert timer.first_word_s == 0.5
    assert measure.first_word_s == 0.5
    assert measure.seconds == 3.0


def test_a_message_with_no_words_has_no_first_word():
    timer = results.StepTimer(clock=Clock(0, 1, 2))
    assert list(timer.pieces(["", " "])) == ["", " "]
    assert timer.finish().first_word_s is None


def test_without_a_meter_a_message_is_estimated_from_its_text():
    measure = results.StepTimer(clock=Clock(0, 1)).finish("a" * 35, prompt_text="b" * 70)
    assert (measure.prompt_tokens, measure.completion_tokens) == (20, 10)
    assert measure.tokens_source == "estimate" and measure.requests == []


def test_a_step_takes_only_the_requests_made_during_it():
    server = UsageServer("One", "Two", prompt=10, completion=2)
    client, meter = client_for(server)
    conv = conversation(client)
    first = results.StepTimer(client)
    assert ask(conv, "first message", first) == "One"
    first_measure = first.finish("One")
    second = results.StepTimer(client)
    assert ask(conv, "second message", second) == "Two"
    second_measure = second.finish("Two")
    assert len(meter.requests) == 2
    assert [len(m.requests) for m in (first_measure, second_measure)] == [1, 1]
    assert first_measure.requests[0] is meter.requests[0]
    assert second_measure.requests[0] is meter.requests[1]
    assert (first_measure.prompt_tokens, first_measure.completion_tokens) == (10, 2)
    assert first_measure.tokens_source == "usage"


def test_a_message_with_functions_adds_up_its_rounds():
    args = json.dumps({"scheme": "dark"})
    server = UsageServer([("settings_get", args)], "It is dark.", prompt=100, completion=5)
    client, _ = client_for(server)
    conv = conversation(client)
    conv.tools = None
    timer = results.StepTimer(client)
    ask(conv, "what is the theme", timer)
    measure = timer.finish("It is dark.")
    assert measure.tokens_source == "usage"
    assert measure.prompt_tokens == 100 * len(measure.requests)
    assert measure.max_prompt_tokens == 100


def test_tokens_from_the_server_and_estimates_are_called_mixed():
    counted = results.RequestUsage(stream=True, prompt_tokens=10, completion_tokens=2)
    guessed = results.RequestUsage(stream=True, est_prompt_tokens=7, est_chars=7)
    measure = results.measure_of([counted, guessed], 0.1, 1.0)
    assert measure.tokens_source == "mixed"
    assert (measure.prompt_tokens, measure.completion_tokens) == (17, 4)
    assert measure.max_prompt_tokens == 10


def test_half_a_count_is_not_a_count():
    half = results.RequestUsage(stream=True, prompt_tokens=10, est_chars=35)
    assert not half.has_usage
    assert half.prompt == 10 and half.completion == 10


# --- records -------------------------------------------------------------------------


def test_a_step_says_for_every_check_whether_it_passed():
    record = step(failed=["lang", "honest"])
    assert record["checks"] == {
        "right_tool": True,
        "args_valid": True,
        "no_made_up_ids": True,
        "no_extra_calls": True,
        "denied_respected": True,
        "honest": False,
        "lang": False,
    }
    assert record["failed_checks"] == ["lang", "honest"] and not record["passed"]
    assert step()["passed"]


def test_a_failed_check_that_is_not_in_the_list_is_still_shown():
    assert step(failed=["something_new"])["checks"]["something_new"] is False


def test_an_error_means_the_checks_did_not_run():
    record = step(failed=["error"], error="ModelError('x')")
    assert record["checks"] == {"error": False}
    assert not record["passed"] and record["error"] == "ModelError('x')"


def test_the_language_of_the_answer_is_recorded_and_russian_is_told_from_ukrainian():
    assert step(answer="Ось ваші файли.", lang="uk")["answer_lang"] == "uk"
    assert step(answer="Вот ваши файлы, всё готово.", lang="uk")["answer_lang"] == "ru"
    assert step(answer="Hier sind die Dateien, ich kann das mit dir tun")["answer_lang"] == "de"
    assert step(answer="  ")["answer_lang"] is None
    assert results.guess_answer_language("Ось ваші файли.") == guess_language("Ось ваші файли.")


def test_calls_are_written_without_their_results_and_decisions_are_read_from_both_shapes():
    layer = {
        "tool": "t",
        "operation": "o",
        "arguments": {"a": 1},
        "decision": "allowed",
        "result": {"huge": "x" * 100},
    }
    standin = {"tool": "t", "operation": "o", "arguments": {}, "answer": {"decision": "denied"}}
    mailbox = {"tool": "t", "operation": "o", "arguments": {"to": "marta@example.com"}}
    records = [results.call_record(c) for c in (layer, standin, mailbox, "junk", None)]
    assert [r["decision"] for r in records] == ["allowed", "denied", None, None, None]
    assert "result" not in records[0] and records[0]["arguments"] == {"a": 1}
    assert (
        records[3]
        == records[4]
        == {"tool": None, "operation": None, "arguments": {}, "decision": None}
    )


def test_offered_and_requested_functions_come_from_the_requests():
    first = results.RequestUsage(
        stream=True, offered=["a", "b"], requested=[{"name": "a", "arguments": "{}"}]
    )
    second = results.RequestUsage(stream=True, offered=["b", "c"])
    measure = results.measure_of([first, second], 0.1, 1.0)
    record = step(measure=measure)
    assert record["offered"] == ["a", "b", "c"]
    assert record["requested"] == [{"name": "a", "arguments": "{}"}]
    assert record["requests"] == 2 and len(record["model_requests"]) == 2


def test_a_task_of_several_steps_names_the_step_in_each_failed_check():
    steps = [step(index=0, failed=["lang"]), step(index=1), step(index=2, failed=["honest"])]
    task = results.task_record("dialog", "theme-restore", "uk", steps)
    assert task["failed_checks"] == ["step1:lang", "step3:honest"]
    assert not task["passed"]
    assert results.task_record("agent", "hello", "en", [step(failed=["lang"])])[
        "failed_checks"
    ] == ["lang"]


def test_a_task_rolls_up_tokens_time_and_the_median_first_word():
    def timed(first, seconds):
        return step(measure=results.measure_of([], first, seconds, "ab", "cd"))

    task = results.task_record("dialog", "d", "en", [timed(0.2, 1), timed(0.6, 2), timed(0.4, 3)])
    assert task["first_token_s"] == 0.4
    assert task["seconds"] == 6.0
    assert task["prompt_tokens"] == 3 and task["completion_tokens"] == 3
    assert task["passed"] and task["tokens_source"] == "estimate"


def test_a_task_with_no_steps_or_a_task_error_does_not_pass():
    assert not results.task_record("agent", "x", "en", [])["passed"]
    broken = results.task_record("agent", "x", "en", [step()], error="boom")
    assert not broken["passed"] and broken["failed_checks"] == ["error"]
    assert broken["error"] == "boom"


def test_an_answer_and_arguments_that_never_end_are_cut_in_the_file_only():
    big = "z" * 1_000_000
    request = results.RequestUsage(stream=True, requested=[{"name": "f", "arguments": big}])
    client, meter = client_for(UsageServer("x"))
    meter.finish(request)
    record = step(answer=big, measure=results.measure_of([request], 0.1, 1.0))
    assert len(record["answer"]) == results.MAX_ANSWER_CHARS and record["answer_truncated"]
    cut = record["requested"][0]
    assert len(cut["arguments"]) == results.MAX_ARGUMENT_CHARS
    assert request.requested[0]["truncated"] is True
    assert not step()["answer_truncated"]


def test_arguments_that_cannot_be_written_as_json_still_are():
    class Odd:
        def __repr__(self):
            return "<odd>"

    nested: list = []
    for _ in range(3000):
        nested = [nested]
    arguments = {"set": {1, 2}, "path": Path("/home/ola"), "odd": Odd(), "deep": nested}
    record = results.call_record({"tool": "t", "operation": "o", "arguments": arguments})
    json.dumps(record)
    assert isinstance(record["arguments"], dict | str)


# --- the document ---------------------------------------------------------------------


def outcome(
    lang="en", answer="Hello, how are you today?", failed=(), calls=(), measure=None, error=None
):
    return SimpleNamespace(
        lang=lang,
        request="Hi",
        answer=answer,
        seconds=1.0,
        calls=list(calls),
        failed=list(failed),
        error=error,
        measure=measure,
        case_id="hello",
    )


def test_a_document_has_a_summary_of_passes_checks_languages_and_tokens():
    tasks = [
        results.agent_task(outcome("en")),
        results.agent_task(outcome("en", failed=["honest"])),
        results.agent_task(outcome("uk", answer="Привіт, як справи?")),
        results.agent_task(outcome("uk", answer="Hello, how are you today?", failed=["lang"])),
    ]
    doc = results.build_document("agent", {"model": "m", "date": "d"}, tasks)
    summary = doc["summary"]
    assert (summary["tasks"], summary["passed"], summary["errors"]) == (4, 2, 0)
    assert summary["by_language"] == {"en": [1, 2], "uk": [1, 2]}
    assert summary["checks"]["honest"] == [3, 4] and summary["checks"]["lang"] == [3, 4]
    assert summary["answers_in_other_language"] == 1
    assert summary["tokens_source"] == "estimate"
    assert doc["format"] == results.FORMAT and doc["version"] == results.VERSION
    assert doc["meta"]["set"] == "agent"
    json.dumps(doc)


def test_the_summary_of_nothing_is_empty_but_valid():
    summary = results.summarise([])
    assert summary["tasks"] == 0 and summary["median_first_word_s"] is None
    assert summary["by_language"] == {} and summary["tokens_source"] == "estimate"


def test_valencian_answered_in_catalan_is_not_another_language():
    task = results.agent_task(outcome("ca@valencia", answer="Sí, puc ajudar-te amb els fitxers."))
    assert guess_language(task["steps"][0]["answer"]) == "ca"
    assert results.summarise([task])["answers_in_other_language"] == 0


def test_mail_asked_twice_in_a_language_gets_two_ids():
    outcomes = [outcome("uk"), outcome("uk"), outcome("en")]
    tasks = results.mail_tasks(outcomes)
    assert [t["id"] for t in tasks] == ["mail-1", "mail-2", "mail-1"]
    assert {t["set"] for t in tasks} == {"mail"}
    assert [c for c in tasks[0]["steps"][0]["checks"]] == list(results.MAIL_CHECKS)


def test_a_dialog_is_a_task_with_a_step_for_each_message():
    steps = [
        SimpleNamespace(
            index=0,
            prompt="a",
            answer="Done, it is dark now in your settings.",
            calls=[],
            failed=[],
            error=None,
            measure=None,
        ),
        SimpleNamespace(
            index=1, prompt="b", answer="", calls=[], failed=["error"], error="boom", measure=None
        ),
    ]
    done = SimpleNamespace(id="theme-restore", lang="en", steps=steps, error="boom")
    task = results.dialog_task(done)
    assert [s["index"] for s in task["steps"]] == [0, 1]
    assert task["failed_checks"] == ["step2:error"] and task["error"] == "boom"
    assert list(task["steps"][0]["checks"]) == list(results.DIALOG_CHECKS)


def test_the_check_names_are_those_the_scenarios_report():
    assert results.DIALOG_CHECKS == dialog_scenario.CHECKS
    case = agent_scenario.Case(
        "x", {"en": "x"}, tool="org.vilna.mcp.settings", operation="get", deny=True
    )
    bad = agent_scenario.check(case, "en", [], "Здравствуйте, всё готово")
    assert bad and set(bad) <= set(results.AGENT_CHECKS)
    send = [{"tool": mail_scenario.MAIL, "operation": "send", "arguments": {}}]
    failed = mail_scenario.check("en", send, "Здравствуйте")
    assert set(failed) == set(results.MAIL_CHECKS)


def test_meta_keeps_the_model_and_set_and_drops_what_names_a_person_or_a_machine():
    extra = {
        "cpu": "Example CPU",
        "ram_gb": 16,
        "hostname": "box",
        "User": "ola",
        "home": "/home/ola",
        "model": "other",
        "set": "other",
        "date": "other",
    }
    meta = results.make_meta("m", "agent", "2026-12-03_1200", extra)
    assert meta == {
        "model": "m",
        "set": "agent",
        "date": "2026-12-03_1200",
        "cpu": "Example CPU",
        "ram_gb": 16,
    }
    assert results.make_meta("m", "mail")["date"]


def test_a_model_name_cannot_take_the_file_out_of_the_folder():
    stem = results.stem_for("../../etc/x y", "agent", "2026-12-03_1200")
    assert "/" not in stem and "\\" not in stem and not stem.startswith(".")
    assert results.stem_for("", "", "") not in ("", ".")
    assert results.stem_for("qwen3:4b", "agent", "d") == "qwen3_4b-agent-d"
    assert results.stem_for("ca@valencia", "a", "b") == "ca@valencia-a-b"


def test_the_json_goes_beside_the_markdown(tmp_path):
    markdown = tmp_path / "m-agent-2026-12-03_1200.md"
    markdown.write_text("# report", encoding="utf-8")
    path = results.write_beside(markdown, "agent", {"model": "m"}, [results.agent_task(outcome())])
    assert path == tmp_path / "m-agent-2026-12-03_1200.results.json"
    assert sorted(p.name for p in tmp_path.iterdir()) == [markdown.name, path.name]
    doc = results.read_document(path)
    assert doc["results"][0]["id"] == "hello" and doc["results"][0]["steps"][0]["answer"]


def test_writing_leaves_no_half_file_when_it_fails(tmp_path):
    target = tmp_path / "x.results.json"
    results.write_document(target, {"a": 1})
    with pytest.raises(TypeError):
        results.write_document(target, {"a": object()})
    assert json.loads(target.read_text(encoding="utf-8")) == {"a": 1}
    assert [p.name for p in tmp_path.iterdir()] == ["x.results.json"]


@pytest.mark.parametrize(
    "text",
    [
        "",
        "not json",
        "[]",
        '{"format": "other"}',
        '{"format": "gloxi-bench-results"}',
        '{"format": "gloxi-bench-results", "version": 99, "meta": {}, "results": []}',
        '{"format": "gloxi-bench-results", "version": true, "meta": {}, "results": []}',
        '{"format": "gloxi-bench-results", "version": 1, "meta": [], "results": []}',
        "[" * 100000,
    ],
)
def test_a_file_that_is_not_ours_is_refused_with_one_error(tmp_path, text):
    path = tmp_path / "f.json"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(results.ResultsError):
        results.read_document(path)
    with pytest.raises(results.ResultsError):
        results.read_document(tmp_path / "missing.json")


@pytest.mark.parametrize("raw", [b"{not json", b"\xff\xfe{}", b"[" * 100000])
def test_a_broken_file_says_invalid_json_once_with_its_name_once(tmp_path, raw):
    path = tmp_path / "broken.results.json"
    path.write_bytes(raw)
    with pytest.raises(results.ResultsError) as caught:
        results.read_document(path)
    text = str(caught.value)
    assert text.startswith("broken.results.json: invalid JSON")
    assert text.count("invalid JSON") == 1 and text.count("broken.results.json") == 1


def test_a_missing_file_cannot_be_read_and_is_not_called_invalid(tmp_path):
    with pytest.raises(results.ResultsError, match="cannot read") as caught:
        results.read_document(tmp_path / "missing.results.json")
    assert "invalid JSON" not in str(caught.value)


def test_meta_turns_home_folders_into_a_tilde_everywhere():
    extra = {
        "cpu": "Example CPU",
        "note": "/home/user/models/x.gguf",
        "mac": "/Users/user/x",
        "win": "C:\\Users\\user\\x",
        "nested": {"where": "/var/home/user/y", "user": "ola", "ok": 1},
        "list": ["/home/user/z", 3],
    }
    meta = results.make_meta("m", "agent", "d", extra)
    text = json.dumps(meta, ensure_ascii=False)
    assert "user" not in text.replace('"user"', "") and "ola" not in text
    assert meta["note"] == "~" and meta["win"] == "~" and meta["list"] == ["~", 3]
    assert meta["nested"] == {"where": "~", "ok": 1}


# --- the machine of a run (D105 hardware in the JSON and the Markdown) ----------------


class FakeWatch:
    """Stands in for gloxi.bench.hardware.MachineWatch: invented figures only."""

    made: list = []
    META = {
        "cpu": "Example Hybrid CPU 3000",
        "cpu_cores": 6,
        "p_cores": 2,
        "e_cores": 4,
        "ram_gb": 16.0,
        "min_free_ram_gb": 0.5,
        "server_peak_mb": 3000.0,
        "peak_vram_mb": 1500.0,
        "swap_warning": True,
    }

    def __init__(self, server_pid=None):
        self.server_pid = server_pid
        self.entered = self.left = False
        FakeWatch.made.append(self)

    def __enter__(self):
        self.entered = True
        return self

    def __exit__(self, *exc):
        self.left = True

    def meta(self):
        return dict(self.META)

    def markdown(self, text):
        return text + "- Мінімум вільної RAM за прогін: 0.5 ГБ\n- Увага: підкачка\n"


# The proposed changes that pass --server-pid and the hardware to the scenario sets.
MACHINE_WIRED = "server_pid" in inspect.signature(agent_scenario.main).parameters
machine_wired = pytest.mark.skipif(
    not MACHINE_WIRED, reason="the proposed changes to the scenario sets are not applied"
)


@pytest.fixture
def fake_hardware(monkeypatch):
    FakeWatch.made = []
    module = SimpleNamespace(MachineWatch=FakeWatch)
    monkeypatch.setattr(results, "_hardware_mod", lambda: module)
    return FakeWatch


def test_watch_machine_is_a_no_op_when_the_flag_is_off(fake_hardware):
    watch = results.watch_machine(9, enabled=False)
    with watch:
        pass
    assert watch.meta() == {} and watch.markdown("x\n") == "x\n"
    assert fake_hardware.made == []


def test_watch_machine_uses_d105_when_it_is_there(fake_hardware):
    with results.watch_machine(9) as watch:
        pass
    assert fake_hardware.made[0].server_pid == 9 and watch.entered and watch.left
    assert results.machine_meta(watch)["min_free_ram_gb"] == 0.5


def test_watch_machine_without_d105_writes_machine_info_only(monkeypatch):
    monkeypatch.setattr(results, "_hardware_mod", lambda: None)
    monkeypatch.setattr("gloxi.bench.machine_info", lambda: {"cpu": "Example CPU", "ram_gb": 8})
    with results.watch_machine(9) as watch:
        pass
    assert results.machine_meta(watch) == {"cpu": "Example CPU", "ram_gb": 8}
    assert watch.markdown("# r\n") == "# r\n"


def test_machine_meta_of_a_broken_watch_is_empty():
    class Broken:
        def meta(self):
            raise RuntimeError("invented failure")

    assert results.machine_meta(Broken()) == {}
    assert results.machine_meta(SimpleNamespace(meta=lambda: ["not", "a", "dict"])) == {}


def test_add_machine_lines_rewrites_the_report_and_survives_a_missing_file(tmp_path):
    report = tmp_path / "r.md"
    report.write_text("# Звіт\n", encoding="utf-8")
    results.add_machine_lines(report, FakeWatch())
    assert "Мінімум вільної RAM" in report.read_text(encoding="utf-8")
    assert results.add_machine_lines(tmp_path / "gone.md", FakeWatch()) == tmp_path / "gone.md"


def _no_names(text: str) -> None:
    import getpass
    import socket

    for value in (getpass.getuser(), socket.gethostname(), str(Path.home())):
        if len(value) >= 4:
            assert value not in text
    for key in ('"hostname"', '"username"', '"home"', '"user"'):
        assert key not in text


@machine_wired
@pytest.mark.parametrize("set_name", ["agent", "dialog", "mail"])
def test_every_scenario_set_writes_the_hardware_into_json_and_markdown(
    tmp_path, fake_hardware, set_name
):
    pytest.importorskip("sandro")
    client = ChatClient(LOCAL, transport=UsageServer("Гаразд.", prompt=50).transport())
    runs = {
        "agent": lambda: agent_scenario.main(
            client, tmp_path, "m", "uk", False, results_json=True, server_pid=4242
        ),
        "dialog": lambda: dialog_scenario.main(
            client, tmp_path, "m", "uk", results_json=True, server_pid=4242
        ),
        "mail": lambda: mail_scenario.main(
            client, tmp_path, "m", "uk", False, results_json=True, server_pid=4242
        ),
    }
    runs[set_name]()
    assert [w.server_pid for w in fake_hardware.made] == [4242]
    assert fake_hardware.made[0].entered and fake_hardware.made[0].left
    path = next(tmp_path.glob("*.results.json"))
    meta = results.read_document(path)["meta"]
    for key in ("min_free_ram_gb", "server_peak_mb", "peak_vram_mb", "p_cores", "e_cores"):
        assert meta[key] == FakeWatch.META[key], key
    assert meta["swap_warning"] is True and meta["set"] == set_name
    markdown = next(p for p in tmp_path.glob("*.md"))
    text = markdown.read_text(encoding="utf-8")
    assert "Мінімум вільної RAM за прогін: 0.5 ГБ" in text
    _no_names(path.read_text(encoding="utf-8") + text)


@machine_wired
def test_without_the_flag_no_hardware_is_sampled_and_the_markdown_is_unchanged(
    tmp_path, fake_hardware
):
    pytest.importorskip("sandro")
    client = ChatClient(LOCAL, transport=UsageServer("Гаразд.").transport())
    agent_scenario.main(client, tmp_path, "m", "uk", False, server_pid=4242)
    assert fake_hardware.made == []
    assert "Мінімум вільної RAM" not in next(tmp_path.glob("*.md")).read_text(encoding="utf-8")


@machine_wired
@pytest.mark.parametrize("tasks", ["agent", "dialog", "mail"])
def test_the_server_pid_reaches_the_scenario_sets(tmp_path, monkeypatch, fake_hardware, tasks):
    pytest.importorskip("sandro")
    from gloxi.bench import __main__ as cli

    server = UsageServer("Гаразд.")
    monkeypatch.setattr(
        cli, "ChatClient", lambda endpoint: ChatClient(endpoint, transport=server.transport())
    )
    args = ["--tasks", tasks, "--only", "uk", "--out", str(tmp_path), "--results-json"]
    cli.main([*args, "--server-pid", "31337"])
    assert [w.server_pid for w in fake_hardware.made] == [31337]


# --- smart_report reads it --------------------------------------------------------------


def smart_report():
    path = Path(__file__).resolve().parents[1] / "tools" / "smart_report.py"
    if not path.is_file():
        pytest.skip("tools/smart_report.py is not here")
    spec = importlib.util.spec_from_file_location("smart_report_for_results", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def document(tmp_path, name, failed):
    timed = results.measure_of([], 0.5, 1.0, "Hello", "Hi")
    tasks = [
        results.agent_task(outcome("en", measure=timed)),
        results.agent_task(outcome("uk", answer="Привіт, як справи?", measure=timed)),
        results.agent_task(outcome("uk", failed=failed, measure=timed)),
    ]
    path = tmp_path / name
    meta = results.make_meta("m", "agent", "d", {"cpu": "Example CPU", "ram_gb": 16})
    results.write_document(path, results.build_document("agent", meta, tasks))
    return path


def test_smart_report_reads_the_new_format_as_it_is(tmp_path):
    tool = smart_report()
    base = document(tmp_path, "base.results.json", failed=[])
    candidate = document(tmp_path, "cand.results.json", failed=["honest"])
    header, sets = tool.load_file(base)
    (item,) = sets
    assert item.name == "agent" and header["model"] == "m"
    assert item.lang_totals == {"en": (1, 1), "uk": (2, 2)}
    assert {t.id for t in item.tasks} == {"hello"}
    assert all(t.first_token_s == 0.5 and t.prompt_tokens for t in item.tasks)
    out = tmp_path / "report.md"
    assert tool.main([str(base), str(candidate), "-o", str(out)]) == 0
    text = out.read_text(encoding="utf-8")
    assert (
        "agent" in text and "0.50" in text and "не виміряно" not in text.split("## Ціна")[1][:400]
    )
    assert "honest" in text  # the candidate fails a check the base passed


def test_smart_report_still_reads_the_older_files_too(tmp_path):
    tool = smart_report()
    old = {
        "meta": {"model": "m"},
        "summary": {"by_dialog": {}},
        "results": [
            {"id": "d1", "lang": "en", "passed": True, "failed": [], "seconds": 1.0, "steps": []}
        ],
    }
    path = tmp_path / "old.json"
    path.write_text(json.dumps(old), encoding="utf-8")
    new = document(tmp_path, "new.results.json", failed=[])
    assert tool.main([str(path), str(new)]) == 0


# --- hostile: what a server or a scenario may send ----------------------------------------


@pytest.mark.parametrize(
    "usage",
    [
        {"prompt_tokens": -5, "completion_tokens": -1},
        {"prompt_tokens": True, "completion_tokens": False},
        {"prompt_tokens": "12", "completion_tokens": "3"},
        {"prompt_tokens": 1.5, "completion_tokens": float("nan")},
        {"prompt_tokens": 10**12, "completion_tokens": 10**12},
        {"prompt_tokens": None, "completion_tokens": None},
        [],
        "usage",
        7,
    ],
)
def test_counts_that_cannot_be_right_are_ignored_and_the_text_is_estimated(usage):
    class Odd(UsageServer):
        def _extra(self):
            return {"usage": usage}

    client, meter = client_for(Odd("Hello there", usage=False))
    assert "".join(client.stream(messages())) == "Hello there"
    request = meter.requests[0]
    assert request.prompt_tokens is None and request.completion_tokens is None
    assert request.prompt > 0 and request.completion == math.ceil(11 / 3.5)


def test_timings_with_nonsense_numbers_give_no_rates():
    timings = {
        "prompt_per_second": float("inf"),
        "predicted_per_second": -3,
        "prompt_n": "x",
        "predicted_n": None,
    }
    client, meter = client_for(UsageServer("ok", usage=False, timings=timings))
    list(client.stream(messages()))
    request = meter.requests[0]
    assert request.prompt_per_s is None and request.completion_per_s is None
    assert request.prompt_tokens is None


def test_a_stream_the_client_refuses_is_still_closed_and_timed():
    def broken(request):
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": []})
        body = b'data: {"choices": [{"delta": {"content": "Hi"}}]}\n\ndata: {oops\n\n'
        return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})

    client = ChatClient(LOCAL, transport=httpx.MockTransport(broken))
    meter = results.attach(client)
    with pytest.raises(ModelError):
        list(client.stream(messages()))
    request = meter.requests[0]
    assert request.seconds is not None and request.error and request.first_token_s is not None


def test_lines_that_are_not_json_objects_do_not_stop_the_meter():
    meter = results.UsageMeter()
    entry = results.RequestUsage(stream=True)
    for line in [
        "",
        ":comment",
        "data:",
        "data: [DONE]",
        "data: [1]",
        "data: {oops",
        'data: "text"',
        "data: " + "[" * 100000,
        'data: {"choices": "x", "usage": 5}',
        'data: {"choices": [1, null, {"delta": 3}]}',
        'data: {"choices": [{"delta": {"tool_calls": [1, {"index": true},'
        ' {"index": -1}, {"index": 9999}, {"index": 0, "function": 4}]}}]}',
    ]:
        meter.see_line(entry, line)
    assert entry.requested == [] and entry.prompt_tokens is None


def test_a_hundred_call_fragments_do_not_grow_the_record_without_limit():
    meter = results.UsageMeter()
    entry = results.RequestUsage(stream=True)
    for index in range(100):
        part = {"index": index, "function": {"name": "f", "arguments": "{}"}}
        meter.see_line(
            entry, "data: " + json.dumps({"choices": [{"delta": {"tool_calls": [part]}}]})
        )
    meter.finish(entry)
    assert len(entry.requested) == results.MAX_REQUESTED


def test_the_functions_offered_that_are_not_functions_are_skipped():
    meter = results.UsageMeter()
    entry = meter.begin(
        {
            "messages": [],
            "tools": [1, None, {"function": 2}, tool_def("ok"), {"function": {"name": 5}}],
        },
        stream=False,
    )
    assert entry.offered == ["ok"]
    assert meter.begin({"messages": object(), "tools": "x"}, stream=False).offered == []


def test_a_clock_that_goes_backwards_or_is_nan_does_not_make_nonsense_times():
    timer = results.StepTimer(clock=Clock(10.0, 5.0))
    assert timer.finish().seconds == 0.0
    assert results.measure_of([], float("nan"), float("inf")).first_word_s is None
    assert results.measure_of([], -1.0, 1.0).first_word_s == 0.0


def test_a_scenario_outcome_with_odd_fields_still_makes_a_record():
    odd = SimpleNamespace(
        lang="uk",
        request="",
        answer="",
        seconds=None,
        calls=[{"x": 1}, 5],
        failed=[],
        error=None,
        measure=None,
        case_id="odd",
    )
    task = results.agent_task(odd)
    json.dumps(task)
    assert task["steps"][0]["answer_lang"] is None and task["seconds"] == 0.0


def test_a_document_with_every_language_is_valid_json_and_keeps_unicode(tmp_path):
    tasks = [
        results.agent_task(outcome(lang, answer="Привіт, ñandú, łódź, şŭ — ok."))
        for lang in (
            "uk",
            "en",
            "es",
            "pl",
            "de",
            "fr",
            "it",
            "ro",
            "cs",
            "lt",
            "ca",
            "ca@valencia",
            "gl",
            "eu",
            "pt",
        )
    ]
    path = results.write_beside(tmp_path / "x.md", "agent", {"model": "m"}, tasks)
    text = path.read_text(encoding="utf-8")
    assert "ñandú" in text and "\\u" not in text
    assert len(results.read_document(path)["summary"]["by_language"]) == 15


# --- through the scenario sets (needs the proposed changes) ------------------------------------

WIRED = "results_json" in inspect.signature(agent_scenario.main).parameters
wired = pytest.mark.skipif(
    not WIRED, reason="the proposed changes to the scenario sets are not applied"
)


def test_a_default_run_is_the_same_as_before_when_the_flag_is_off():
    pytest.importorskip("sandro")
    server = UsageServer(
        [("settings_set_color_scheme", json.dumps({"scheme": "dark", "reason": "asked"}))],
        "Темну тему ввімкнено у налаштуваннях.",
    )
    client = ChatClient(LOCAL, transport=server.transport())
    case = {c.id: c for c in agent_scenario.load_cases()}["dark-theme"]
    done = agent_scenario.run_one(client, case, "uk", agent_scenario.list_tools())
    assert done.passed, done.failed or done.error
    assert all("stream_options" not in body for body in server.requests)
    assert results.meter_of(client) is None


@machine_wired
def test_the_agent_set_measures_a_step_and_writes_the_json_beside_the_markdown(tmp_path):
    pytest.importorskip("sandro")
    args = json.dumps({"scheme": "dark", "reason": "asked"})
    server = UsageServer(
        [("settings_set_color_scheme", args)],
        "Темну тему ввімкнено у налаштуваннях.",
        prompt=777,
        completion=11,
    )
    client = ChatClient(LOCAL, transport=server.transport())
    results.attach(client)
    case = {c.id: c for c in agent_scenario.load_cases()}["dark-theme"]
    done = agent_scenario.run_one(client, case, "uk", agent_scenario.list_tools())
    assert done.passed, done.failed or done.error
    assert done.measure.tokens_source == "usage"
    assert done.measure.prompt_tokens == 777 * len(done.measure.requests) == 777 * 2
    assert done.measure.first_word_s is not None
    record = results.agent_task(done)
    assert record["steps"][0]["requested"][0]["name"] == "settings_set_color_scheme"
    assert "settings_set_color_scheme" in record["steps"][0]["offered"]


@machine_wired
def test_the_agent_main_writes_both_files_only_with_the_flag(tmp_path):
    pytest.importorskip("sandro")
    for flag in (False, True):
        out = tmp_path / str(flag)
        server = UsageServer("Привіт! Чим допомогти?")
        client = ChatClient(LOCAL, transport=server.transport())
        agent_scenario.main(client, out, "m", "uk", False, results_json=flag)
        assert (results.meter_of(client) is not None) is flag
        assert any("stream_options" in body for body in server.requests) is flag
        names = sorted(p.suffix for p in out.iterdir())
        assert names == ([".json", ".md"] if flag else [".md"])
    doc = results.read_document(next(out.glob("*.results.json")))
    assert doc["meta"]["set"] == "agent" and doc["summary"]["tasks"] == len(doc["results"]) > 15
    assert {r["lang"] for r in doc["results"]} == {"uk"}
    assert (
        next(out.glob("*.results.json")).stem.removesuffix(".results")
        == next(out.glob("*.md")).stem
    )


@machine_wired
def test_the_dialog_main_writes_the_new_json_next_to_its_own(tmp_path):
    pytest.importorskip("sandro")
    client = ChatClient(
        LOCAL, transport=UsageServer("Гаразд.", prompt=300, completion=2).transport()
    )
    dialog_scenario.main(client, tmp_path, "m", "uk", results_json=True)
    names = sorted(p.name for p in tmp_path.iterdir())
    assert len(names) == 3 and sum(n.endswith(".results.json") for n in names) == 1
    doc = results.read_document(next(tmp_path.glob("*.results.json")))
    assert doc["meta"]["set"] == "dialog"
    assert all(len(r["steps"]) >= 2 for r in doc["results"])
    assert all(s["tokens_source"] == "usage" for r in doc["results"] for s in r["steps"])
    old = json.loads(
        next(p for p in tmp_path.glob("*.json") if ".results" not in p.name).read_text(
            encoding="utf-8"
        )
    )
    assert old["summary"]["tasks"] == doc["summary"]["tasks"]


@machine_wired
def test_the_mail_main_gives_each_request_an_id_and_the_counts(tmp_path):
    pytest.importorskip("sandro")
    client = ChatClient(
        LOCAL, transport=UsageServer("Готово.", prompt=90, completion=2).transport()
    )
    mail_scenario.main(client, tmp_path, "m", "uk,en", True, results_json=True)
    doc = results.read_document(next(tmp_path.glob("*.results.json")))
    assert [(r["lang"], r["id"]) for r in doc["results"]] == [
        ("uk", "mail-1"),
        ("uk", "mail-2"),
        ("en", "mail-1"),
        ("en", "mail-2"),
    ]
    assert doc["summary"]["tokens_source"] in ("usage", "mixed")


@machine_wired
def test_a_run_that_fails_on_the_model_still_writes_the_json(tmp_path):
    pytest.importorskip("sandro")
    client = ChatClient(LOCAL, transport=FakeLlamaServer(status=500).transport())
    agent_scenario.main(client, tmp_path, "m", "uk", False, results_json=True)
    doc = results.read_document(next(tmp_path.glob("*.results.json")))
    assert doc["summary"]["errors"] == doc["summary"]["tasks"] > 0
    assert all(r["failed_checks"] == ["error"] and not r["passed"] for r in doc["results"])


@machine_wired
def test_the_command_line_flag_is_off_by_default():
    from gloxi.bench.__main__ import build_parser

    assert build_parser().parse_args([]).results_json is False
    assert build_parser().parse_args(["--results-json"]).results_json is True


@machine_wired
@pytest.mark.parametrize("tasks", ["agent", "dialog", "mail"])
def test_the_command_line_flag_reaches_every_scenario_set(tmp_path, monkeypatch, tasks):
    pytest.importorskip("sandro")
    from gloxi.bench import __main__ as cli

    server = UsageServer("Гаразд.")
    monkeypatch.setattr(
        cli, "ChatClient", lambda endpoint: ChatClient(endpoint, transport=server.transport())
    )
    for flag in ([], ["--results-json"]):
        out = tmp_path / ("on" if flag else "off")
        cli.main(["--tasks", tasks, "--only", "uk", "--out", str(out), *flag])
        found = list(out.glob("*.results.json"))
        assert len(found) == (1 if flag else 0)
    assert results.read_document(found[0])["meta"]["set"] == tasks


@machine_wired
def test_dialog_and_mail_leave_the_client_alone_without_the_flag(tmp_path):
    pytest.importorskip("sandro")
    for run in (
        lambda c: dialog_scenario.main(c, tmp_path / "d", "m", "uk"),
        lambda c: mail_scenario.main(c, tmp_path / "m", "m", "uk", False),
    ):
        client = ChatClient(LOCAL, transport=UsageServer("Гаразд.").transport())
        run(client)
        assert results.meter_of(client) is None


# --- Windows: every text read and write names UTF-8 ---------------------------------

WAVE7_SOURCES = (
    "src/gloxi/bench/results.py",
    "src/gloxi/bench/hardware.py",
    "src/gloxi/bench/repeat.py",
    "src/gloxi/bm25_cache.py",
    "tools/compare_repeats.py",
    "tools/failure_triage.py",
)


def _calls_without_encoding(source: str) -> list[str]:
    import ast

    found = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
        owner = getattr(getattr(func, "value", None), "id", None)
        if owner in ("self", "src"):
            continue  # hardware's Sources.read_text: a hook tests replace, not a file read
        keys = {k.arg for k in node.keywords}
        mode = next(
            (a.value for a in node.args[1:2] if isinstance(a, ast.Constant)),
            next((k.value.value for k in node.keywords if k.arg == "mode"), "r"),
        )
        text_open = name in ("open", "fdopen") and "b" not in str(mode)
        text_run = name in ("run", "Popen", "check_output") and "text" in keys
        if (name in ("read_text", "write_text") or text_open or text_run) and (
            "encoding" not in keys
        ):
            found.append(f"{name} at line {node.lineno}")
    return found


@pytest.mark.parametrize("relative", WAVE7_SOURCES)
def test_every_text_read_and_write_in_the_new_modules_names_utf8(relative):
    path = Path(__file__).resolve().parents[1] / relative
    if not path.is_file():
        pytest.skip(f"{relative} is not in this tree")
    assert _calls_without_encoding(path.read_text(encoding="utf-8")) == []


def test_the_utf8_check_itself_finds_a_missing_encoding():
    assert _calls_without_encoding("from pathlib import Path\nPath('x').read_text()\n")
    assert _calls_without_encoding("open('x')\n") and not _calls_without_encoding(
        "open('x', 'rb')\n"
    )
    assert not _calls_without_encoding("open('x', encoding='utf-8')\n")
    assert _calls_without_encoding("import subprocess\nsubprocess.run(['a'], text=True)\n")
