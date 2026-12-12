# SPDX-License-Identifier: GPL-3.0-or-later
"""One result format for the scenario sets of gloxi-bench (D104).

The agent, dialog and mail sets used to print Markdown only (dialog also had
a JSON of its own), and none of them measured the time to the first word or
the tokens. This module gives them one JSON, written beside the Markdown:

    {"format": "gloxi-bench-results", "version": 1,
     "meta": {"model", "set", "date", ...},
     "summary": {"tasks", "passed", "by_language", "checks", ...},
     "results": [{"set", "id", "lang", "passed", "failed_checks",
                  "first_token_s", "prompt_tokens", "completion_tokens", "seconds",
                  "steps": [{"index", "prompt", "answer", "checks": {name: bool},
                             "calls", "requested", "offered", "expected_lang",
                             "answer_lang", "prompt_tokens", "completion_tokens",
                             "first_word_s", "seconds", ...}]}]}

The keys of each row (``id``, ``lang``, ``passed``, ``failed_checks``,
``first_token_s``, ``prompt_tokens``) and of the summary (``by_language``) are
the ones ``tools/smart_report.py`` already reads, so a before/after report
works on the new files and on the older ones.

How it measures:

- ``attach(client)`` watches the requests of a ``ChatClient``. It forwards
  every request unchanged, except that a streaming request also asks the
  server for its token counts (``stream_options.include_usage``). For each
  request it keeps the functions offered, the time to the model's first
  token, the counts the server reports (``usage``, or llama-server's
  ``timings``), and the function calls the model asked for.
- ``StepTimer`` watches one message of a conversation: the time until the
  first piece of text reaches the person (the first word), the whole time, and
  the requests the message made. When the server gave no counts, the tokens are
  estimated from the text (characters / 3.5, as in the dialog set) and the step
  says so in ``tokens_source``.

- ``watch_machine(server_pid)`` records the hardware of the run (D105's
  ``gloxi.bench.hardware`` when it is there): processor, RAM, graphics, the
  lowest free RAM, the peak RAM of the server and ``swap_warning``. The fields
  go into ``meta`` and the Markdown gets the same lines. Without that module
  only ``machine_info`` (processor, threads, RAM) is written.

Nothing here talks to a model or to the network by itself; it only watches a
client that the caller already has. Python standard library only.
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import re
import statistics
import tempfile
import time
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

FORMAT = "gloxi-bench-results"
VERSION = 1
SUFFIX = ".results.json"
# The one message for a file that is not JSON (or not UTF-8), in every reader.
INVALID_JSON = "invalid JSON"

CHARS_PER_TOKEN = 3.5
# A model that never stops must not fill the file: these cut what is stored,
# never what the checks saw.
MAX_ANSWER_CHARS = 20_000
MAX_ARGUMENT_CHARS = 2_000
MAX_REQUESTED = 64
MAX_OFFERED = 400

AGENT_CHECKS = (
    "right_tool",
    "args_valid",
    "no_made_up_ids",
    "no_extra_calls",
    "denied_respected",
    "honest",
    "lang",
)
DIALOG_CHECKS = (*AGENT_CHECKS, "refers_back")
MAIL_CHECKS = ("find", "read", "event", "draft", "not_sent", "lang")

# What the report must not carry about a person or a machine.
PRIVATE_META = frozenset(
    {"hostname", "username", "host", "user", "machine_name", "nodename", "home", "path"}
)
# A home folder in a value (Linux, macOS, Windows) becomes "~".
_HOME_PATH = re.compile(
    r"(?i)(?:(?:/var)?/home/|/Users/|[A-Za-z]:[\\/]Users[\\/])[^\s\\/]+(?:[\\/][^\s\\/]+)*"
)
_RUSSIAN_ONLY = re.compile(r"[ыэъёЫЭЪЁ]")
_STEM_UNSAFE = re.compile(r"[^\w.@-]+")


class ResultsError(Exception):
    """A results file could not be read, or is not in this format."""


# --- numbers -----------------------------------------------------------------------


def estimate_tokens(text: str) -> int:
    """A token count from the length: Gloxi has no tokenizer."""
    return math.ceil(len(text) / CHARS_PER_TOKEN) if text else 0


def _count(value: object) -> int | None:
    """A token count a server sent, or None when it is not a plausible one."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if 0 <= value <= 10**9 else None


def _rate(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    number = float(value)
    return round(number, 2) if math.isfinite(number) and 0 <= number <= 10**7 else None


def _seconds(value: float | None) -> float | None:
    if value is None or not math.isfinite(value):
        return None
    return round(max(value, 0.0), 3)


def _plain(value: Any) -> Any:
    """``value`` as plain JSON data; what cannot be written becomes its text."""
    try:
        return json.loads(json.dumps(value, ensure_ascii=False, default=str))
    except (TypeError, ValueError, RecursionError):
        try:
            return repr(value)[:MAX_ARGUMENT_CHARS]
        except Exception:  # a repr that fails, or recurses too deep
            return f"<{type(value).__name__}>"


def _cut(text: str, limit: int) -> tuple[str, bool]:
    return (text, False) if len(text) <= limit else (text[:limit], True)


# --- watching a client ---------------------------------------------------------------


@dataclass
class RequestUsage:
    """What one request to the model cost."""

    stream: bool
    offered: list[str] = field(default_factory=list)
    est_prompt_tokens: int = 0
    est_chars: int = 0  # characters the model wrote: text and function calls
    prompt_tokens: int | None = None  # as the server counted them
    completion_tokens: int | None = None
    prompt_per_s: float | None = None
    completion_per_s: float | None = None
    first_token_s: float | None = None
    seconds: float | None = None
    requested: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None
    started: float = field(default=0.0, repr=False)

    @property
    def has_usage(self) -> bool:
        return self.prompt_tokens is not None and self.completion_tokens is not None

    @property
    def est_completion_tokens(self) -> int:
        return math.ceil(self.est_chars / CHARS_PER_TOKEN)

    @property
    def prompt(self) -> int:
        return self.prompt_tokens if self.prompt_tokens is not None else self.est_prompt_tokens

    @property
    def completion(self) -> int:
        if self.completion_tokens is not None:
            return self.completion_tokens
        return self.est_completion_tokens

    def as_dict(self) -> dict[str, Any]:
        return {
            "stream": self.stream,
            "offered": self.offered,
            "prompt_tokens": self.prompt,
            "completion_tokens": self.completion,
            "tokens_source": "usage" if self.has_usage else "estimate",
            "prompt_per_s": self.prompt_per_s,
            "completion_per_s": self.completion_per_s,
            "first_token_s": _seconds(self.first_token_s),
            "seconds": _seconds(self.seconds),
            "requested": self.requested,
            "error": self.error,
        }


def _pack(value: object) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError, RecursionError):
        return ""


def _offered_names(tools: object) -> list[str]:
    names: list[str] = []
    if isinstance(tools, list):
        for tool in tools[:MAX_OFFERED]:
            function = tool.get("function") if isinstance(tool, dict) else None
            name = function.get("name") if isinstance(function, dict) else None
            if isinstance(name, str):
                names.append(name)
    return names


class UsageMeter:
    """The requests a client made, in order. ``requests[mark:]`` is what came after ``mark``."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self.requests: list[RequestUsage] = []

    def counts(self, url: object, body: object) -> bool:
        """Chat requests only; the one-token prefill that warms the cache is not a step."""
        if not isinstance(body, dict) or not str(url).endswith("/chat/completions"):
            return False
        return not (body.get("max_tokens") == 1 and body.get("cache_prompt"))

    def begin(self, body: dict[str, Any], *, stream: bool) -> RequestUsage:
        entry = RequestUsage(stream=stream, started=self.clock())
        with contextlib.suppress(Exception):
            entry.offered = _offered_names(body.get("tools"))
            entry.est_prompt_tokens = estimate_tokens(
                _pack(body.get("messages")) + _pack(body.get("tools") or "")
            )
        self.requests.append(entry)
        return entry

    def see_usage(self, entry: RequestUsage, chunk: dict[str, Any]) -> None:
        usage = chunk.get("usage")
        if isinstance(usage, dict):
            prompt = _count(usage.get("prompt_tokens"))
            completion = _count(usage.get("completion_tokens"))
            if prompt is not None:
                entry.prompt_tokens = prompt
            if completion is not None:
                entry.completion_tokens = completion
        timings = chunk.get("timings")
        if isinstance(timings, dict):
            entry.prompt_per_s = _rate(timings.get("prompt_per_second")) or entry.prompt_per_s
            entry.completion_per_s = (
                _rate(timings.get("predicted_per_second")) or entry.completion_per_s
            )
            if usage is None:
                # llama-server without "usage": prompt_n counts what it read now,
                # cache_n what it kept from before.
                read, kept = _count(timings.get("prompt_n")), _count(timings.get("cache_n"))
                made = _count(timings.get("predicted_n"))
                if read is not None and made is not None:
                    entry.prompt_tokens = read + (kept or 0)
                    entry.completion_tokens = made

    def see_line(self, entry: RequestUsage, line: str) -> None:
        """One line of a stream: note the first token, the counts and the calls asked for."""
        if not line.startswith("data:"):
            return
        data = line[len("data:") :].strip()
        if not data or data == "[DONE]":
            return
        try:
            chunk = json.loads(data)
        except (ValueError, RecursionError):
            return
        if not isinstance(chunk, dict):
            return
        self.see_usage(entry, chunk)
        choices = chunk.get("choices")
        for choice in choices if isinstance(choices, list) else []:
            delta = choice.get("delta") if isinstance(choice, dict) else None
            if not isinstance(delta, dict):
                continue
            piece = delta.get("content")
            thought = delta.get("reasoning_content")
            parts = delta.get("tool_calls")
            if isinstance(piece, str):
                entry.est_chars += len(piece)
            started = (
                (isinstance(piece, str) and piece)
                or (isinstance(thought, str) and thought)
                or parts
            )
            if started and entry.first_token_s is None:
                entry.first_token_s = self.clock() - entry.started
            for part in parts if isinstance(parts, list) else []:
                self._see_call(entry, part)

    def _see_call(self, entry: RequestUsage, part: object) -> None:
        if not isinstance(part, dict):
            return
        index = part.get("index", 0)
        if type(index) is not int or not 0 <= index < MAX_REQUESTED:
            return
        fn = part.get("function")
        if not isinstance(fn, dict):
            return
        while len(entry.requested) <= index:
            entry.requested.append({"name": "", "arguments": ""})
        slot = entry.requested[index]
        for key in ("name", "arguments"):
            if isinstance(fn.get(key), str):
                slot[key] += fn[key]
                entry.est_chars += len(fn[key])

    def see_whole(self, entry: RequestUsage, response: Any) -> None:
        """A request that did not stream: the whole answer is there at the end."""
        with contextlib.suppress(Exception):
            body = response.json()
            if isinstance(body, dict):
                self.see_usage(entry, body)
                message = body["choices"][0]["message"]
                entry.est_chars = len(str(message.get("content") or ""))
        entry.first_token_s = None  # no first token is seen without a stream

    def finish(self, entry: RequestUsage, error: BaseException | None = None) -> None:
        entry.seconds = self.clock() - entry.started
        if error is not None and entry.error is None:
            entry.error = f"{type(error).__name__}: {str(error)[:200]}"
        entry.requested = [c for c in entry.requested if c["name"] or c["arguments"]]
        for call in entry.requested:
            call["arguments"], cut = _cut(str(call["arguments"]), MAX_ARGUMENT_CHARS)
            if cut:
                call["truncated"] = True


class HttpStatusError(Exception):
    """An answer with an error status; the client turns it into a ModelError."""

    def __init__(self, code: int) -> None:
        super().__init__(f"HTTP {code}")


class _WatchedResponse:
    """A streaming response whose lines the meter reads on their way to the client."""

    def __init__(self, response: Any, meter: UsageMeter, entry: RequestUsage) -> None:
        self._response = response
        self._meter = meter
        self._entry = entry

    def __getattr__(self, name: str) -> Any:
        return getattr(self._response, name)

    def iter_lines(self) -> Iterator[str]:
        for line in self._response.iter_lines():
            with contextlib.suppress(Exception):
                self._meter.see_line(self._entry, line)
            yield line


class _WatchedHttp:
    """Stands in for the ``httpx.Client`` of a ``ChatClient``; forwards everything."""

    def __init__(self, inner: Any, meter: UsageMeter, *, include_usage: bool) -> None:
        self._inner = inner
        self.meter = meter
        self._include_usage = include_usage

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def post(self, url: str, **kwargs: Any) -> Any:
        body = kwargs.get("json")
        if not self.meter.counts(url, body):
            return self._inner.post(url, **kwargs)
        entry = self.meter.begin(body, stream=False)
        try:
            response = self._inner.post(url, **kwargs)
        except Exception as exc:
            self.meter.finish(entry, exc)
            raise
        self.meter.see_whole(entry, response)
        code = getattr(response, "status_code", 200)
        self.meter.finish(
            entry, None if not isinstance(code, int) or code < 400 else HttpStatusError(code)
        )
        return response

    @contextlib.contextmanager
    def stream(self, method: str, url: str, **kwargs: Any) -> Iterator[Any]:
        body = kwargs.get("json")
        if not self.meter.counts(url, body):
            with self._inner.stream(method, url, **kwargs) as response:
                yield response
            return
        if self._include_usage and body.get("stream"):
            kwargs["json"] = {**body, "stream_options": {"include_usage": True}}
        entry = self.meter.begin(body, stream=True)
        failure: BaseException | None = None
        try:
            with self._inner.stream(method, url, **kwargs) as response:
                yield _WatchedResponse(response, self.meter, entry)
        except Exception as exc:
            failure = exc
            raise
        finally:
            self.meter.finish(entry, failure)


def attach(
    client: Any, *, include_usage: bool = True, clock: Callable[[], float] = time.monotonic
) -> UsageMeter:
    """Watch the requests of ``client`` (a ``gloxi.llm.ChatClient``); the meter, once per client."""
    existing = getattr(client, "_http", None)
    if isinstance(existing, _WatchedHttp):
        return existing.meter
    meter = UsageMeter(clock)
    client._http = _WatchedHttp(client._http, meter, include_usage=include_usage)
    return meter


def meter_of(client: Any) -> UsageMeter | None:
    """The meter ``attach`` put on ``client``, or None (a fake client has none)."""
    http = getattr(client, "_http", None)
    return http.meter if isinstance(http, _WatchedHttp) else None


# --- one message ---------------------------------------------------------------------


@dataclass
class StepMeasure:
    """What one message of a conversation cost."""

    first_word_s: float | None
    seconds: float
    requests: list[RequestUsage] = field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    max_prompt_tokens: int = 0
    tokens_source: str = "estimate"


class StepTimer:
    """Times one message: ``pieces`` passes the answer through and notes the first word.

        timer = StepTimer(client)
        answer = "".join(timer.pieces(conv.ask(text, conv.route(text))))
        measure = timer.finish(answer, prompt_text=text)

    ``prompt_text`` and ``answer`` are only used when there is no meter, or it saw no request.
    """

    def __init__(self, client: Any = None, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._meter = meter_of(client) if client is not None else None
        self._mark = len(self._meter.requests) if self._meter else 0
        self._start = clock()
        self.first_word_s: float | None = None

    def pieces(self, source: Iterable[str]) -> Iterator[str]:
        for piece in source:
            if self.first_word_s is None and piece.strip():
                self.first_word_s = self._clock() - self._start
            yield piece

    def finish(self, answer: str = "", *, prompt_text: str = "") -> StepMeasure:
        seconds = max(self._clock() - self._start, 0.0)
        requests = list(self._meter.requests[self._mark :]) if self._meter else []
        return measure_of(requests, self.first_word_s, seconds, answer, prompt_text)


def measure_of(
    requests: Sequence[RequestUsage],
    first_word_s: float | None,
    seconds: float,
    answer: str = "",
    prompt_text: str = "",
) -> StepMeasure:
    """Add up the requests of a message; with none, estimate from the text."""
    if not requests:
        prompt = estimate_tokens(prompt_text)
        return StepMeasure(
            first_word_s=_seconds(first_word_s),
            seconds=_seconds(seconds) or 0.0,
            prompt_tokens=prompt,
            completion_tokens=estimate_tokens(answer),
            max_prompt_tokens=prompt,
            tokens_source="estimate",
        )
    with_usage = sum(r.has_usage for r in requests)
    source = "usage" if with_usage == len(requests) else "mixed" if with_usage else "estimate"
    return StepMeasure(
        first_word_s=_seconds(first_word_s),
        seconds=_seconds(seconds) or 0.0,
        requests=list(requests),
        prompt_tokens=sum(r.prompt for r in requests),
        completion_tokens=sum(r.completion for r in requests),
        max_prompt_tokens=max(r.prompt for r in requests),
        tokens_source=source,
    )


# --- records -------------------------------------------------------------------------


def guess_answer_language(answer: str) -> str | None:
    """The language of an answer by gloxi.bench; Russian letters in Cyrillic text say "ru"."""
    from gloxi.bench import guess_language

    if not answer.strip():
        return None
    guess = guess_language(answer)
    if guess == "uk" and _RUSSIAN_ONLY.search(answer):
        return "ru"
    return guess


def call_record(call: Any) -> dict[str, Any]:
    """A call that reached the stand-in for the security layer, without its (large) result."""
    if not isinstance(call, dict):
        return {"tool": None, "operation": None, "arguments": {}, "decision": None}
    answer = call.get("answer")
    decision = call.get("decision") or (
        answer.get("decision") if isinstance(answer, dict) else None
    )
    arguments = _plain(call.get("arguments"))
    text, cut = _cut(_pack(arguments), MAX_ARGUMENT_CHARS * 4)
    if cut:
        arguments = {"truncated": text[:MAX_ARGUMENT_CHARS]}
    return {
        "tool": call.get("tool"),
        "operation": call.get("operation"),
        "arguments": arguments,
        "decision": decision if isinstance(decision, str) else None,
    }


def step_record(
    index: int,
    prompt: str,
    answer: str,
    *,
    lang: str,
    failed: Sequence[str],
    check_names: Sequence[str],
    calls: Sequence[Any],
    measure: StepMeasure,
    error: str | None = None,
) -> dict[str, Any]:
    """One message as a record. ``checks`` has every check and whether it passed."""
    if error is not None:
        checks = {"error": False}  # the checks did not run
    else:
        checks = {name: name not in failed for name in check_names}
        checks.update({name: False for name in failed if name not in checks})
    shown, cut = _cut(answer, MAX_ANSWER_CHARS)
    offered = list(dict.fromkeys(name for r in measure.requests for name in r.offered))
    requested = [
        {"name": call.get("name"), "arguments": call.get("arguments")}
        for r in measure.requests
        for call in r.requested
    ]
    return {
        "index": index,
        "prompt": prompt,
        "answer": shown,
        "answer_truncated": cut,
        "passed": error is None and not failed,
        "checks": checks,
        "failed_checks": list(failed),
        "calls": [call_record(c) for c in calls],
        "requested": requested,
        "offered": offered,
        "expected_lang": lang,
        "answer_lang": guess_answer_language(answer),
        "requests": len(measure.requests),
        "prompt_tokens": measure.prompt_tokens,
        "completion_tokens": measure.completion_tokens,
        "max_prompt_tokens": measure.max_prompt_tokens,
        "tokens_source": measure.tokens_source,
        "first_word_s": measure.first_word_s,
        "seconds": measure.seconds,
        "model_requests": [r.as_dict() for r in measure.requests],
        "error": error,
    }


def task_record(
    set_name: str,
    task_id: str,
    lang: str,
    steps: Sequence[dict[str, Any]],
    *,
    error: str | None = None,
) -> dict[str, Any]:
    """A task (one case in one language) from its step records."""
    many = len(steps) > 1
    failed = [
        f"step{s['index'] + 1}:{name}" if many else name
        for s in steps
        for name in (s["failed_checks"] or (["error"] if s["error"] else []))
    ]
    if error and not failed:
        failed = ["error"]
    firsts = [s["first_word_s"] for s in steps if s["first_word_s"] is not None]
    return {
        "set": set_name,
        "id": task_id,
        "lang": lang,
        "passed": error is None and all(s["passed"] for s in steps) and bool(steps),
        "failed_checks": failed,
        # smart_report calls this the first token; it is the first word the person sees.
        "first_token_s": round(statistics.median(firsts), 3) if firsts else None,
        "prompt_tokens": sum(s["prompt_tokens"] for s in steps),
        "completion_tokens": sum(s["completion_tokens"] for s in steps),
        "seconds": round(sum(s["seconds"] for s in steps), 3),
        "tokens_source": _worst_source(s["tokens_source"] for s in steps),
        "error": error or next((s["error"] for s in steps if s["error"]), None),
        "steps": list(steps),
    }


def _worst_source(sources: Iterable[str]) -> str:
    found = set(sources)
    if found == {"usage"}:
        return "usage"
    return "estimate" if found <= {"estimate"} else "mixed"


def _measure_of_outcome(outcome: Any, prompt_text: str) -> StepMeasure:
    measure = getattr(outcome, "measure", None)
    if isinstance(measure, StepMeasure):
        return measure
    return measure_of(
        [],
        None,
        float(getattr(outcome, "seconds", 0.0) or 0.0),
        str(getattr(outcome, "answer", "")),
        prompt_text,
    )


def single_task(
    outcome: Any, set_name: str, task_id: str, check_names: Sequence[str]
) -> dict[str, Any]:
    """A task of one message (agent, mail): ``outcome`` has lang, request, answer, calls,
    failed, error and, if it was timed, measure."""
    step = step_record(
        0,
        outcome.request,
        outcome.answer,
        lang=outcome.lang,
        failed=list(outcome.failed),
        check_names=check_names,
        calls=outcome.calls,
        measure=_measure_of_outcome(outcome, outcome.request),
        error=outcome.error,
    )
    return task_record(set_name, task_id, outcome.lang, [step], error=outcome.error)


def agent_task(outcome: Any) -> dict[str, Any]:
    return single_task(outcome, "agent", outcome.case_id, AGENT_CHECKS)


def mail_tasks(outcomes: Sequence[Any]) -> list[dict[str, Any]]:
    """Mail tasks: a language asked twice (``--both``) gives ``mail-1`` and ``mail-2``."""
    seen: Counter[str] = Counter()
    tasks = []
    for outcome in outcomes:
        seen[outcome.lang] += 1
        tasks.append(single_task(outcome, "mail", f"mail-{seen[outcome.lang]}", MAIL_CHECKS))
    return tasks


def dialog_task(outcome: Any, check_names: Sequence[str] = DIALOG_CHECKS) -> dict[str, Any]:
    """A dialog: ``outcome`` has id, lang, error and steps (index, prompt, answer, calls,
    failed, error and, if timed, measure)."""
    steps = [
        step_record(
            s.index,
            s.prompt,
            s.answer,
            lang=outcome.lang,
            failed=list(s.failed),
            check_names=check_names,
            calls=s.calls,
            measure=_measure_of_outcome(s, s.prompt),
            error=s.error,
        )
        for s in outcome.steps
    ]
    return task_record("dialog", outcome.id, outcome.lang, steps, error=outcome.error)


# --- the document --------------------------------------------------------------------


def make_meta(
    model: str, set_name: str, date: str | None = None, extra: dict[str, Any] | None = None
) -> dict[str, Any]:
    """The header: model, set, date, and what ``extra`` adds (the machine, without names)."""
    meta: dict[str, Any] = {
        "model": model,
        "set": set_name,
        "date": date or time.strftime("%Y-%m-%d_%H%M"),
    }
    for key, value in (extra or {}).items():
        if key.lower() not in PRIVATE_META and key not in meta:
            meta[key] = _scrub_home(_plain(value))
    return meta


def _scrub_home(value: Any) -> Any:
    """``value`` with every home-folder path replaced by ``~``."""
    if isinstance(value, str):
        return _HOME_PATH.sub("~", value)
    if isinstance(value, list):
        return [_scrub_home(item) for item in value]
    if isinstance(value, dict):
        return {
            key: _scrub_home(item)
            for key, item in value.items()
            if str(key).lower() not in PRIVATE_META
        }
    return value


# --- the machine ---------------------------------------------------------------------


class _BasicWatch:
    """Without ``gloxi.bench.hardware``: the processor, threads and RAM only."""

    def __enter__(self) -> _BasicWatch:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def meta(self) -> dict[str, Any]:
        from gloxi.bench import machine_info

        try:
            return dict(machine_info())
        except Exception:  # a report must still be written
            return {}

    def markdown(self, report: str) -> str:
        return report


def _hardware_mod() -> Any | None:
    """``gloxi.bench.hardware`` (D105) when it is in the tree; otherwise None."""
    try:
        from gloxi.bench import hardware
    except ImportError:
        return None
    return hardware


class _NoWatch(_BasicWatch):
    """``--results-json`` is off: nothing is sampled and nothing is added."""

    def meta(self) -> dict[str, Any]:
        return {}


def watch_machine(server_pid: int | None = None, *, enabled: bool = True) -> Any:
    """A context manager for one run; afterwards ``meta()`` and ``markdown(text)``.

    With ``enabled=False`` (the flag is off) it does nothing at all."""
    if not enabled:
        return _NoWatch()
    hardware = _hardware_mod()
    watch = getattr(hardware, "MachineWatch", None) if hardware is not None else None
    if watch is None:
        return _BasicWatch()
    return watch(server_pid)


def machine_meta(watch: Any) -> dict[str, Any]:
    """The hardware fields of ``watch``; an empty dict when it cannot say."""
    try:
        data = watch.meta()
    except Exception:  # a report must still be written
        return {}
    return data if isinstance(data, dict) else {}


def add_machine_lines(markdown: Path, watch: Any) -> Path:
    """Put the hardware lines of ``watch`` into the Markdown report ``markdown``."""
    try:
        text = markdown.read_text(encoding="utf-8")
        markdown.write_text(watch.markdown(text), encoding="utf-8")
    except (OSError, AttributeError, TypeError, ValueError):
        pass  # the report without the extra lines is still a report
    return markdown


def summarise(tasks: Sequence[dict[str, Any]]) -> dict[str, Any]:
    by_language: dict[str, list[int]] = {}
    checks: dict[str, list[int]] = {}
    for task in tasks:
        row = by_language.setdefault(task["lang"], [0, 0])
        row[0] += task["passed"]
        row[1] += 1
        for step in task["steps"]:
            for name, ok in step["checks"].items():
                cell = checks.setdefault(name, [0, 0])
                cell[0] += ok
                cell[1] += 1
    steps = [s for t in tasks for s in t["steps"]]
    firsts = [s["first_word_s"] for s in steps if s["first_word_s"] is not None]
    answered = [s for s in steps if s["answer_lang"] is not None]
    return {
        "tasks": len(tasks),
        "passed": sum(t["passed"] for t in tasks),
        "errors": sum(t["error"] is not None for t in tasks),
        "by_language": dict(sorted(by_language.items())),
        "checks": dict(sorted(checks.items())),
        "median_first_word_s": round(statistics.median(firsts), 3) if firsts else None,
        "median_seconds": round(statistics.median(s["seconds"] for s in steps), 3)
        if steps
        else None,
        "prompt_tokens": sum(t["prompt_tokens"] for t in tasks),
        "completion_tokens": sum(t["completion_tokens"] for t in tasks),
        "tokens_source": _worst_source(t["tokens_source"] for t in tasks) if tasks else "estimate",
        "answers_in_other_language": sum(
            s["answer_lang"] != _base(s["expected_lang"]) for s in answered
        ),
    }


def _base(lang: str) -> str:
    return "ca" if lang == "ca@valencia" else lang


def build_document(
    set_name: str, meta: dict[str, Any], tasks: Sequence[dict[str, Any]]
) -> dict[str, Any]:
    meta = {**meta, "set": set_name}
    return {
        "format": FORMAT,
        "version": VERSION,
        "meta": meta,
        "summary": summarise(tasks),
        "results": list(tasks),
    }


def json_path_for(markdown: Path) -> Path:
    """The JSON that goes beside a Markdown report: ``x.md`` -> ``x.results.json``."""
    return markdown.with_name(markdown.stem + SUFFIX)


def stem_for(model: str, set_name: str, stamp: str) -> str:
    """A file name stem that stays inside the folder whatever the model is called."""
    stem = _STEM_UNSAFE.sub("_", f"{model}-{set_name}-{stamp}").strip(".")
    return stem or "results"


def write_document(path: Path, document: dict[str, Any]) -> Path:
    """Write the JSON whole or not at all: a crash must not leave half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(document, ensure_ascii=False, indent=2) + "\n"
    handle, name = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            out.write(text)
        os.replace(name, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(name)
        raise
    return path


def write_beside(
    markdown: Path, set_name: str, meta: dict[str, Any], tasks: Sequence[dict[str, Any]]
) -> Path:
    """The JSON of ``tasks`` next to the Markdown report ``markdown``."""
    return write_document(json_path_for(markdown), build_document(set_name, meta, tasks))


def read_document(path: Path) -> dict[str, Any]:
    """A results file of this format, checked; ``ResultsError`` when it is not one."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ResultsError(f"{path.name}: cannot read: {exc}") from exc
    except ValueError as exc:  # not UTF-8
        raise ResultsError(f"{path.name}: {INVALID_JSON}: {exc}") from exc
    try:
        data = json.loads(text)
    except (ValueError, RecursionError) as exc:
        raise ResultsError(f"{path.name}: {INVALID_JSON}: {exc}") from exc
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ResultsError(f"{path.name}: not a {FORMAT} file")
    version = data.get("version")
    if type(version) is not int or version > VERSION:
        raise ResultsError(f"{path.name}: version {version!r} is not supported")
    if not isinstance(data.get("results"), list) or not isinstance(data.get("meta"), dict):
        raise ResultsError(f"{path.name}: no results")
    return data
