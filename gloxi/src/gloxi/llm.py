# SPDX-License-Identifier: GPL-3.0-or-later
"""Minimal client for OpenAI-compatible chat APIs.

Gloxi talks to every model, local or cloud, through this one interface
(ADR 0004). A local llama-server is an endpoint with the key Gloxi gave it (gloxi.localkey).
"""

from __future__ import annotations

import contextlib
import json
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from gettext import gettext as _
from typing import Any, Literal, NotRequired, TypedDict

import httpx

from gloxi import localkey, repeats
from gloxi.config import ModelEndpoint

Role = Literal["system", "user", "assistant", "tool"]


class Message(TypedDict):
    role: Role
    content: str | None
    # Only in the short-lived exchange of one turn with tools (OpenAI format).
    tool_calls: NotRequired[list[dict[str, Any]]]
    tool_call_id: NotRequired[str]


@dataclass(frozen=True)
class ToolStarted:
    """The model began a function call: ``name`` is known, the arguments are still coming.

    The whole call (``ToolCall``) follows at the end of the stream, seconds later on a slow
    computer; this lets the window say what is happening meanwhile.
    """

    name: str


@dataclass(frozen=True)
class CutOff:
    """The answer stopped because it no longer fitted (``finish_reason`` "length")."""


@dataclass(frozen=True)
class Looped(CutOff):
    """The answer began to repeat itself and was stopped here (gloxi.repeats)."""


@dataclass(frozen=True)
class ToolCall:
    """A function call the model asked for; ``arguments`` is raw JSON text."""

    id: str
    name: str
    arguments: str

    def as_message_part(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": "function",
            "function": {"name": self.name, "arguments": self.arguments},
        }


# Seconds to wait for llama-server to read a whole prompt (prefill): about
# 2,300 tokens at 16 tokens a second is two and a half minutes.
PREFILL_TIMEOUT = 600.0


class ModelError(Exception):
    """The model endpoint failed or returned something we cannot use."""


class ModelUnavailable(ModelError):
    """The model endpoint cannot be reached (e.g. llama-server is not running)."""


class ChatClient:
    def __init__(
        self, endpoint: ModelEndpoint, *, transport: httpx.BaseTransport | None = None
    ) -> None:
        headers = localkey.headers_for(endpoint.url, endpoint.api_key)
        self.endpoint = endpoint
        self._prefilling: httpx.Response | None = None
        self._stop_prefill = False
        base_url, socket = localkey.connection(endpoint.url)
        if transport is None and socket is not None:
            transport = httpx.HTTPTransport(uds=socket)
        self._http = httpx.Client(
            base_url=base_url,
            headers=headers,
            timeout=httpx.Timeout(endpoint.timeout, connect=5.0),
            transport=transport,
        )

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> ChatClient:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def _payload(
        self, messages: Sequence[Message], stream: bool, tools: Sequence[dict] | None = None
    ) -> dict:
        payload = {"model": self.endpoint.model, "messages": list(messages), "stream": stream}
        if tools:
            payload["tools"] = list(tools)
        if self.endpoint.slot is not None:
            payload["id_slot"] = self.endpoint.slot
        if self.endpoint.repeat_penalty is not None:
            payload["repeat_penalty"] = self.endpoint.repeat_penalty
        return payload

    def count_tokens(
        self, messages: Sequence[Message], tools: Sequence[dict] | None = None
    ) -> int | None:
        """The tokens of this request as the model's own tokenizer counts them.

        llama-server applies the chat template, functions included, before it
        counts. None when the server cannot say (another program, or it is not
        ready): the request then goes as it is.
        """
        payload = self._payload(messages, False, tools)
        try:
            response = self._http.post(
                "/chat/completions/input_tokens", json=payload, timeout=COUNT_TIMEOUT
            )
            count = response.json()["input_tokens"] if response.status_code == 200 else None
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            return None
        return count if type(count) is int and count >= 0 else None

    def window(self) -> int | None:
        """The tokens the server holds at once (``n_ctx``), if it says."""
        root = str(self._http.base_url).rstrip("/").removesuffix("/v1")
        try:
            response = self._http.get(f"{root}/props", timeout=COUNT_TIMEOUT)
            size = response.json()["default_generation_settings"]["n_ctx"]
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            return None
        return size if type(size) is int and size > 0 else None

    def is_available(self) -> bool:
        """True if the endpoint answers ``GET /models``."""
        try:
            return self._http.get("/models").status_code == 200
        except httpx.HTTPError:
            return False

    def complete(
        self,
        messages: Sequence[Message],
        schema: dict | None = None,
        temperature: float | None = None,
    ) -> str:
        """Return the whole reply at once.

        ``schema``: a JSON schema the reply must follow. llama-server turns it
        into a grammar, so even a small model answers with that JSON object
        and nothing else (gloxi.mail_flow).
        """
        payload = self._payload(messages, False)
        if temperature is not None:
            payload["temperature"] = temperature
        if schema is not None:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "answer", "schema": schema, "strict": True},
            }
        try:
            response = _post_waiting(self._http, "/chat/completions", json=payload)
        except httpx.TransportError as exc:
            raise ModelUnavailable(self._unavailable_text(exc)) from exc
        _raise_for_status(response)
        try:
            return response.json()["choices"][0]["message"]["content"] or ""
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ModelError(f"unexpected response: {response.text[:200]}") from exc

    def prefill(self, messages: Sequence[Message], tools: Sequence[dict] | None = None) -> None:
        """Have llama-server read ``messages`` and ``tools`` now and keep them cached.

        The next request that starts the same way reuses what was read
        (``cache_prompt``), so the person does not wait for the model to read
        the system prompt and the functions after their first message. One
        token is generated and thrown away. Reading may take minutes on a slow
        processor, so this waits longer than a normal request.
        """
        payload = self._payload(messages, False, tools)
        payload.update(max_tokens=1, cache_prompt=True)
        timeout = httpx.Timeout(max(self.endpoint.timeout, PREFILL_TIMEOUT), connect=5.0)
        self._stop_prefill = False
        deadline = time.monotonic() + LOADING_WAIT
        try:
            while True:
                with self._http.stream(
                    "POST", "/chat/completions", json=payload, timeout=timeout
                ) as r:
                    self._prefilling = r
                    try:
                        r.read()
                    finally:
                        self._prefilling = None
                    # The model is still loading (the window was opened soon after
                    # the computer started): wait for it, so the prompt is read
                    # before the first message and not after it. Giving up here
                    # made the first answer wait for the whole reading (#410).
                    # A message that arrives meanwhile stops the waiting.
                    if (
                        _loading(r.status_code, r.text)
                        and not self._stop_prefill
                        and time.monotonic() < deadline
                    ):
                        wait = True
                    else:
                        _raise_for_status(r)  # the warm-up is only best effort
                        return
                if wait:
                    time.sleep(LOADING_STEP)
        except (httpx.TransportError, httpx.StreamError) as exc:
            raise ModelUnavailable(self._unavailable_text(exc)) from exc

    def cancel_prefill(self) -> None:
        """Stop a prefill in progress: a message came while the model was warming up.

        Closing the connection makes llama-server drop the task, so the
        message does not wait behind it (on 8 GB the first question asked
        during the warm-up waited minutes, VM check 2026-12-09).
        """
        self._stop_prefill = True
        response = self._prefilling
        if response is not None:
            with contextlib.suppress(Exception):
                response.close()

    def stream(self, messages: Sequence[Message]) -> Iterator[str]:
        """Yield the reply in pieces as the model produces them (SSE)."""
        for event in self.stream_events(messages):
            if isinstance(event, str):
                yield event

    def stream_events(
        self, messages: Sequence[Message], tools: Sequence[dict] | None = None
    ) -> Iterator[str | ToolStarted | ToolCall | CutOff]:
        """Like ``stream``, offering ``tools``: text pieces first, then any tool calls.

        For a local model, llama-server needs a chat template that knows tools
        (``--jinja``, the default in current builds).
        """
        payload = self._payload(messages, True, tools)
        if self.endpoint.max_tokens is not None:
            payload["max_tokens"] = self.endpoint.max_tokens
        deadline = time.monotonic() + LOADING_WAIT
        try:
            while True:
                with self._http.stream("POST", "/chat/completions", json=payload) as response:
                    if response.status_code >= 400:
                        response.read()
                        if _loading(response.status_code, response.text) and (
                            time.monotonic() < deadline
                        ):
                            wait = True
                        else:
                            _raise_for_status(response)
                            wait = False
                    else:
                        yield from _parse_sse(response.iter_lines(), _wants_repeats(messages))
                        return
                if wait:
                    time.sleep(LOADING_STEP)
        except httpx.TransportError as exc:
            raise ModelUnavailable(self._unavailable_text(exc)) from exc

    def _unavailable_text(self, exc: Exception) -> str:
        return _("cannot reach the model at {url}: {reason}").format(
            url=self.endpoint.url, reason=exc
        )


# Counting tokens reads no model weights: it answers at once or not at all.
COUNT_TIMEOUT = 5.0

# llama-server answers 503 "Loading model" for the first seconds after it listens
# (seen on a laptop 2026-12-09: a message sent then was lost). A request waits
# for it instead of failing.
LOADING_WAIT = 90.0
LOADING_STEP = 1.0


def _loading(status: int, body: str) -> bool:
    return status == 503 and "loading model" in body.lower()


def _post_waiting(client: httpx.Client, path: str, **kwargs: Any) -> httpx.Response:
    deadline = time.monotonic() + LOADING_WAIT
    while True:
        response = client.post(path, **kwargs)
        if not _loading(response.status_code, response.text) or time.monotonic() >= deadline:
            return response
        time.sleep(LOADING_STEP)


class ModelLoading(ModelError):
    """llama-server is still loading the model, longer than we waited."""


class ContextFull(ModelError):
    """llama-server refused a request that does not fit its window."""

    def __init__(self, message: str, over: int) -> None:
        super().__init__(message)
        self.over = over  # tokens above the window


def _raise_for_status(response: httpx.Response) -> None:
    if response.status_code < 400:
        return
    detail = response.text[:200]
    with contextlib.suppress(ValueError, KeyError, TypeError):
        detail = response.json()["error"]["message"]
    text = f"model endpoint returned HTTP {response.status_code}: {detail}"
    if _loading(response.status_code, response.text):
        raise ModelLoading(text)
    with contextlib.suppress(ValueError, KeyError, TypeError):
        error = response.json()["error"]
        if error["type"] == "exceed_context_size_error":
            raise ContextFull(text, int(error["n_prompt_tokens"]) - int(error["n_ctx"]))
    raise ModelError(text)


MAX_STREAM_CALLS = 64  # tool calls kept from one answer
MAX_CALL_ID = 64


def _list(value: object) -> list:
    """A list the model sent, or nothing: ``null``, a string or a number are no list."""
    return value if isinstance(value, list) else []


# A file the model is asked to write may repeat itself on purpose, so the arguments
# of a function are stopped much later than words to the person, and never for a
# run of signs or numbers alone (that is data).
ARGUMENTS_MIN_CHARS = 2000


def _wants_repeats(messages: Sequence[Message]) -> bool:
    """Whether the person's last message asks for the same words many times."""
    for message in reversed(messages):
        if message.get("role") == "user":
            return repeats.asked_for(str(message.get("content") or ""))
    return False


def _parse_sse(
    lines: Iterator[str], wanted: bool = False
) -> Iterator[str | ToolStarted | ToolCall | CutOff]:
    # Tool calls arrive in fragments keyed by index; hand them out whole at the end.
    calls: dict[int, dict[str, str]] = {}
    cut = False
    said = repeats.Watch()
    written = repeats.Watch(ARGUMENTS_MIN_CHARS, words_only=True)
    for line in lines:
        if not line.startswith("data:"):
            continue
        data = line[len("data:") :].strip()
        if data == "[DONE]":
            break
        try:
            chunk = json.loads(data)
        except (ValueError, RecursionError) as exc:
            raise ModelError(f"bad stream chunk: {data[:200]}") from exc
        if not isinstance(chunk, dict):
            raise ModelError(f"bad stream chunk: {data[:200]}")
        if "error" in chunk:
            raise ModelError(str(chunk["error"])[:500])
        for choice in _list(chunk.get("choices")):
            if isinstance(choice, dict) and choice.get("finish_reason") == "length":
                cut = True  # the last chunk: its delta is empty or missing
            delta = choice.get("delta") if isinstance(choice, dict) else None
            if not isinstance(delta, dict):
                continue
            piece = delta.get("content")
            if isinstance(piece, str) and piece:
                yield piece
                if not wanted and said.add(piece):
                    # Returning closes the connection: llama-server stops writing.
                    # A call that was still coming is not whole, so none is made.
                    yield Looped()
                    return
            for part in _list(delta.get("tool_calls")):
                if not isinstance(part, dict):
                    continue
                index = part.get("index", 0)
                if type(index) is not int or not 0 <= index < MAX_STREAM_CALLS:
                    continue
                slot = calls.setdefault(index, {"id": "", "name": "", "args": ""})
                if isinstance(part.get("id"), str) and part["id"]:
                    slot["id"] = part["id"][:MAX_CALL_ID]
                fn = part.get("function")
                fn = fn if isinstance(fn, dict) else {}
                if isinstance(fn.get("name"), str):
                    slot["name"] += fn["name"]
                if isinstance(fn.get("arguments"), str):
                    slot["args"] += fn["arguments"]
                    if not wanted and written.add(fn["arguments"]):
                        yield Looped()
                        return
                    # The name is whole by the time the arguments start.
                    if fn["arguments"].strip() and not slot.get("told") and slot["name"].strip():
                        slot["told"] = "1"
                        yield ToolStarted(slot["name"][:MAX_CALL_ID])
    for index in sorted(calls):
        slot = calls[index]
        yield ToolCall(slot["id"] or f"call_{index}", slot["name"], slot["args"] or "{}")
    if cut:
        yield CutOff()
