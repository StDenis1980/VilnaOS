# SPDX-License-Identifier: GPL-3.0-or-later
"""Model router: decide whether a message goes to the local model or the cloud.

Rules, in order (roadmap 2.3):

1. The cloud is used only if the user allowed it and configured their own
   provider. ``cloud_allowed = false`` means nothing ever leaves the device.
2. An explicit choice for one message (``/local`` or ``/cloud``) wins.
3. ``mode = "local"`` or ``"cloud"`` pins every message.
4. ``mode = "auto"``: simple messages stay local; long ones go to the cloud.

Passwords and keys the user types are hidden from every model, the local one
too, and are never put back into an answer: models repeat them (ADR 0008).

The router does not fall back to the cloud on its own when the local model
fails: sending data somewhere the user did not choose is worse than an error.
These heuristics are a starting point and will be tuned on the November
measurements (roadmap 2.4).
"""

from __future__ import annotations

import re
import threading
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from gettext import gettext as _
from typing import Literal, Protocol
from urllib.parse import urlsplit

from gloxi import chat_budget
from gloxi.config import ROUTER_MODES, RouterPolicy
from gloxi.i18n import N_
from gloxi.llm import ChatClient, CutOff, Message, ToolCall, ToolStarted
from gloxi.localkey import is_local_url

Target = Literal["local", "cloud"]


class CloudGuard(Protocol):
    """Masks what goes to the cloud and puts the real values back in the answer.

    ``privacy_gateway.Masker`` is one. A guard lives as long as one
    conversation, so the same value keeps the same placeholder across turns.
    """

    def mask_messages(self, messages: Iterable[Message]) -> list[Message]: ...

    def unmask_stream(self, chunks: Iterable[str]) -> Iterator[str]: ...


GuardFactory = Callable[[], CloudGuard]


class CloudNotAllowed(Exception):
    """The user asked for the cloud, but it is off or not configured."""


class NetworkRefused(CloudNotAllowed):
    """The cloud is on, but Gloxi may not reach the internet (ADR 0025, section 3).

    ``str(exc)`` is already in the person's language.
    """


class MaskingError(CloudNotAllowed, RuntimeError):
    """Cloud masking is enabled but unavailable or returned an unusable result."""


# Opens the way to the internet before the first message to the cloud, or
# raises NetworkRefused. The system service asks Sandro (gloxi.network).
NetworkGate = Callable[[], None]


@dataclass(frozen=True)
class Route:
    target: Target
    reason: str
    # Where the data goes, for showing to the user (Risk-9 in the roadmap).
    destination: str


class Router:
    def __init__(
        self,
        local: ChatClient,
        cloud: ChatClient | None,
        policy: RouterPolicy,
        *,
        guard_factory: GuardFactory | None = None,
        network: NetworkGate | None = None,
    ) -> None:
        self.local = local
        self.network = network
        self.cloud = cloud
        self.policy = policy
        self._guard_factory = guard_factory
        self.guard: CloudGuard | None = guard_factory() if guard_factory else None
        self.secrets = _secret_hider()
        # The models asked for the answer this thread is making (gloxi.origin).
        self._used = threading.local()

    def begin_answer(self) -> None:
        self._used.models = []

    def models_used(self) -> list[tuple[str, str]]:
        """``(target, destination)`` of each model asked since ``begin_answer``."""
        return list(getattr(self._used, "models", []))

    def note_model(self, target: Target) -> None:
        """Record that a model is being asked (also one the router does not call)."""
        models = getattr(self._used, "models", None)
        if models is not None:
            models.append((target, self._route(target, "").destination))

    @property
    def cloud_enabled(self) -> bool:
        return self.policy.cloud_allowed and self.cloud is not None

    @property
    def masks_cloud(self) -> bool:
        return self.guard is not None

    @property
    def mode(self) -> str:
        return self.policy.mode

    def set_mode(self, mode: str) -> None:
        """Pick the model by hand, also in the middle of a conversation.

        It holds from the next message until changed again or Gloxi closes;
        the config file is not touched.
        """
        if mode not in ROUTER_MODES:
            raise ValueError(f"unknown mode {mode!r}")
        if mode == "cloud" and not self.cloud_enabled:
            raise CloudNotAllowed("the cloud is turned off")
        self.policy = replace(self.policy, mode=mode)

    def new_conversation(self) -> None:
        """Forget the masked values of the previous conversation."""
        self.secrets = _secret_hider()
        self.guard = None
        if self._guard_factory:
            self.guard = self._guard_factory()

    def decide(self, text: str, *, force: Target | None = None) -> Route:
        if force == "cloud" or (force is None and self.policy.mode == "cloud"):
            if not self.cloud_enabled:
                raise CloudNotAllowed(
                    "the cloud is turned off; set cloud_allowed = true and configure [cloud]"
                )
            why = "asked for this message" if force else "mode = cloud"
            return self._route("cloud", why)
        if force == "local":
            return self._route("local", "asked for this message")
        if self.policy.mode == "local":
            return self._route("local", "mode = local")
        if not self.cloud_enabled:
            return self._route("local", "cloud is off")
        if len(text) > self.policy.long_message_chars:
            return self._route("cloud", f"longer than {self.policy.long_message_chars} characters")
        return self._route("local", "simple message")

    def stream(self, messages: Sequence[Message], route: Route) -> Iterator[str]:
        # Passwords are only shown as dots in the answer, so the model needs no
        # hint about their placeholders (and the local model no extra prompt).
        messages = self.secrets.mask_messages(messages, hint=False)
        yield from self.secrets.conceal_stream(self._stream(messages, route))

    def _stream(self, messages: Sequence[Message], route: Route) -> Iterator[str]:
        if route.target == "local":
            self.note_model("local")
            yield from self.local.stream(messages)
            return
        if route.target != "cloud":
            raise ValueError(f"unknown route target {route.target!r}")
        if not self.cloud_enabled:
            raise CloudNotAllowed("the cloud is turned off")
        cloud_messages = _strip_tool_context(messages)
        if self.guard is None:
            # With no factory wired in, the answer says it was not masked. A
            # factory that gave nothing is a broken gateway: send nothing.
            if self.policy.mask_cloud and self._guard_factory:
                raise MaskingError("cloud masking is enabled but no privacy guard is configured")
            if self.network is not None:
                self.network()
            self.note_model("cloud")
            yield from self.cloud.stream(cloud_messages)
            return
        masked = _mask_for_cloud(self.guard, cloud_messages)
        if self.network is not None:
            self.network()
        answer = []
        self.note_model("cloud")
        for piece in self.guard.unmask_stream(self.cloud.stream(masked)):
            answer.append(piece)
            yield piece
        # The model may have changed a placeholder beyond recognition, so a
        # real value is missing from the answer: say so rather than hide it.
        unresolved = getattr(self.guard, "unresolved", None)
        if unresolved and unresolved(self.secrets.conceal("".join(answer))):
            yield "\n\n" + _(MISSING_VALUES_NOTE)

    def complete_local(
        self, messages: Sequence[Message], schema: dict, temperature: float | None = None
    ) -> str:
        """One whole answer from the local model, as JSON that follows ``schema``.

        Only the local model: what Gloxi asks this way (gloxi.mail_flow)
        carries an email, which stays on this computer.
        """
        self.note_model("local")
        sent = self.secrets.mask_messages(messages, hint=False)
        extra = {} if temperature is None else {"temperature": temperature}
        return self.secrets.conceal(self.local.complete(sent, schema, **extra))

    def room(
        self, messages: Sequence[Message], route: Route, tools: Sequence[dict] | None = None
    ) -> tuple[int, int] | None:
        """(tokens of the request, tokens of the window) for the local model, if known."""
        if route.target != "local":
            return None
        sent = self.secrets.mask_messages(messages, hint=False)
        count = self.local.count_tokens(sent, tools)
        if count is None:
            return None
        return count, self.local.window() or chat_budget.context_size()

    def stream_events(
        self, messages: Sequence[Message], route: Route, tools: Sequence[dict] | None = None
    ) -> Iterator[str | ToolStarted | ToolCall | CutOff]:
        """``stream`` with tools. Tools are offered to the local model only.

        File contents and paths from tools stay on this computer: the cloud
        model gets no tools, and the conversation keeps no tool messages.
        """
        if route.target == "cloud":
            yield from self.stream(messages, route)
            return
        if route.target != "local":
            raise ValueError(f"unknown route target {route.target!r}")
        held = ""
        self.note_model("local")
        for event in self.local.stream_events(
            self.secrets.mask_messages(messages, hint=False), tools
        ):
            if isinstance(event, str):
                held += event
                # Hold back a tail that may still become a placeholder: "[SEC".
                tail = _PARTIAL_PLACEHOLDER.search(held)
                cut = tail.start() if tail else len(held)
                if cut:
                    yield self.secrets.conceal(held[:cut])
                    held = held[cut:]
                continue
            if held:
                yield self.secrets.conceal(held)
                held = ""
            yield event
        if held:
            yield self.secrets.conceal(held)

    def _route(self, target: Target, reason: str) -> Route:
        client = self.local if target == "local" else self.cloud
        url = client.endpoint.url
        # A [local] address on another computer is not "this computer": say where.
        here = target == "local" and is_local_url(url)
        destination = "this computer" if here else _host(url)
        return Route(target=target, reason=reason, destination=destination)


MISSING_VALUES_NOTE = N_(
    "Note: the cloud model changed some masked values, so they could not be "
    "put back. Check the answer before you use it."
)

_PARTIAL_PLACEHOLDER = re.compile(r"\[[A-Z_]{0,12}\d{0,4}$")


def _secret_hider():
    from privacy_gateway import Kind, Masker

    return Masker(kinds=[Kind.SECRET])


def _host(url: str) -> str:
    return urlsplit(url).hostname or url


def _strip_tool_context(messages: Sequence[Message]) -> list[Message]:
    """Drop tool-role messages and tool_calls payloads before any cloud request."""
    cleaned: list[Message] = []
    for msg in messages:
        if msg.get("role") == "tool":
            continue
        copy = {k: v for k, v in msg.items() if k != "tool_calls"}
        cleaned.append(copy)  # type: ignore[arg-type]
    return cleaned


def _mask_for_cloud(guard: CloudGuard, messages: Sequence[Message]) -> list[Message]:
    """Mask messages (including structured text parts) and validate output fail-closed."""
    prepared: list[Message] = []
    for msg in messages:
        content = msg.get("content")
        if isinstance(content, list):
            parts = []
            for part in content:
                if (
                    isinstance(part, Mapping)
                    and part.get("type") == "text"
                    and isinstance(part.get("text"), str)
                ):
                    masked_part = _validated_mask(
                        guard, [{"role": "user", "content": part["text"]}]
                    )
                    parts.append({**part, "text": masked_part[-1]["content"]})
                else:
                    raise MaskingError("unsupported structured content part for cloud masking")
            prepared.append({**msg, "content": parts})  # type: ignore[arg-type]
        elif content is None or isinstance(content, str):
            prepared.append(msg)
        else:
            raise MaskingError(f"unsupported message content type: {type(content).__name__}")
    return _validated_mask(guard, prepared)


def _validated_mask(guard: CloudGuard, messages: Sequence[Message]) -> list[Message]:
    raw = guard.mask_messages(messages)
    if raw is None or isinstance(raw, (str, bytes, Mapping)):
        raise MaskingError("mask_messages returned invalid output")
    try:
        masked = list(raw)
    except TypeError as exc:
        raise MaskingError("mask_messages output is not iterable") from exc
    if messages and len(masked) < len(messages):
        raise MaskingError("mask_messages returned truncated output")
    for item in masked:
        if not isinstance(item, Mapping) or not isinstance(item.get("role"), str):
            raise MaskingError("mask_messages returned malformed message")
        if "content" not in item:
            raise MaskingError("mask_messages dropped message content")
    return masked  # type: ignore[return-value]
