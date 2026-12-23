# SPDX-License-Identifier: GPL-3.0-or-later
"""Fit a conversation into the local model's context window (D120).

``context_budget.fit`` already chooses which history to send. This module is
the hook for ``Conversation``: the window is llama-server ``--ctx-size``
(4096 by default), minus the system prompt, the function definitions and a
reserve for the reply of at least 512 tokens.

Off by default. ``[chat] context_budget = true`` in Gloxi's config file, or
``GLOXI_CHAT_CONTEXT_BUDGET=1`` in the environment (the environment wins),
turns it on. The cloud is left alone: long messages go there against a much
larger window, not against the local 4096.
"""

from __future__ import annotations

import math
import os
from collections.abc import Callable, Mapping, Sequence
from functools import cache
from typing import Any

from gloxi.context_budget import (
    DEFAULT_ANSWER_RESERVE,
    DEFAULT_CONTEXT_SIZE,
    MESSAGE_OVERHEAD_TOKENS,
    FitResult,
    estimate_tokens,
    first_diff_index,
    fit,
    message_tokens,
    request_text,
    tools_tokens,
)
from gloxi.llm import Message

# The environment variable that turns fitting on (off by default).
FLAG_ENV = "GLOXI_CHAT_CONTEXT_BUDGET"
# A laptop CPU without a graphics card reads the request at about this speed.
DEFAULT_SPEED = 32.0
# The reserve must never be smaller than this (the brief, and the default).
MIN_ANSWER_RESERVE = DEFAULT_ANSWER_RESERVE


def _truthy(value: object) -> bool:
    if isinstance(value, bool):
        return value
    return isinstance(value, str) and value.strip().lower() in ("1", "true", "yes", "on")


def _settings_flag(env: dict[str, str] | None = None) -> bool:
    """The value of [chat] context_budget, ignoring this module's environment variable.

    An empty GLOXI_CHAT_CONTEXT_BUDGET must defer to the file; load_settings
    would otherwise treat the empty string as false and hide the file.
    """
    try:
        from gloxi.config import load_settings

        cleaned = dict(os.environ if env is None else env)
        cleaned.pop(FLAG_ENV, None)
        return bool(getattr(load_settings(env=cleaned), "chat_context_budget", False))
    except Exception:  # a broken or unreadable config leaves the old max_turns trim
        return False


@cache
def _config_flag() -> bool:
    return _settings_flag()


def clear_cache() -> None:
    """Forget a cached config flag (tests that change the file or the environment)."""
    _config_flag.cache_clear()


def enabled(env: dict[str, str] | None = None) -> bool:
    """Whether ``Conversation`` should take the history from :func:`fit`.

    ``GLOXI_CHAT_CONTEXT_BUDGET`` in the environment wins; otherwise
    ``[chat] context_budget`` of Gloxi's config file, read once per process.
    An empty environment value defers to the config. Any value other than
    1 / true / yes / on (any case, with spaces) is off.
    """
    lookup = os.environ if env is None else env
    value = lookup.get(FLAG_ENV)
    if value is not None and value.strip():
        return _truthy(value)
    if env is not None:
        return _config_flag_for(env)
    return _config_flag()


def _config_flag_for(env: dict[str, str]) -> bool:
    """Read the config flag with an explicit environment (tests, no cache)."""
    return _settings_flag(env)


def context_size() -> int:
    """The local window: ``--ctx-size`` from ``engine.SERVER_ARGS``, or 4096."""
    try:
        from gloxi.engine import SERVER_ARGS

        args = list(SERVER_ARGS)
        for i, item in enumerate(args):
            if item == "--ctx-size" and i + 1 < len(args):
                parsed = int(args[i + 1])
                if parsed > 0:
                    return parsed
                return DEFAULT_CONTEXT_SIZE
    except (TypeError, ValueError, ImportError):
        pass
    return DEFAULT_CONTEXT_SIZE


def answer_reserve(value: int | None = None) -> int:
    """Tokens kept free for the model's reply; at least :data:`MIN_ANSWER_RESERVE`."""
    if value is None:
        return MIN_ANSWER_RESERVE
    if type(value) is not int or value < 0:
        raise ValueError(f"reserve_for_answer must be a non-negative whole number, got {value!r}")
    return max(MIN_ANSWER_RESERVE, value)


def request_tokens(
    messages: Sequence[Mapping[str, Any]],
    tools: Sequence[Mapping[str, Any]] | str | None = None,
    count_tokens: Callable[[str], int] | None = None,
) -> int:
    """Tokens of a request (messages and function definitions, not the reserve)."""
    return sum(message_tokens(m, count_tokens) for m in messages) + tools_tokens(
        tools, count_tokens
    )


def remaining_budget(
    ctx_size: int,
    system: str,
    tools: Sequence[Mapping[str, Any]] | str | None,
    reserve: int | None,
    count_tokens: Callable[[str], int] | None = None,
) -> int:
    """Tokens left for the history and the new message: ctx − system − tools − reserve."""
    if type(ctx_size) is not int or ctx_size < 0:
        raise ValueError(f"ctx_size must be a non-negative whole number, got {ctx_size!r}")
    used = (
        estimate_tokens(system, count_tokens)
        + MESSAGE_OVERHEAD_TOKENS
        + tools_tokens(tools, count_tokens)
        + answer_reserve(reserve)
    )
    return ctx_size - used


def first_token_seconds(tokens: int, speed: float = DEFAULT_SPEED) -> float:
    """Seconds until the first word, if the processor reads ``speed`` tokens a second."""
    if type(tokens) is not int or tokens < 0:
        raise ValueError(f"tokens must be a non-negative whole number, got {tokens!r}")
    if (
        type(speed) is bool
        or not isinstance(speed, int | float)
        or not math.isfinite(speed)
        or speed <= 0
    ):
        raise ValueError("speed must be a finite number above zero")
    return tokens / float(speed)


def first_diff_positions(serializations: Sequence[str]) -> list[int]:
    """:func:`first_diff_index` between each consecutive pair of request texts."""
    return [
        first_diff_index(serializations[i], serializations[i + 1])
        for i in range(len(serializations) - 1)
    ]


def fit_request(
    *,
    system: str,
    tools_prompt: str = "",
    tools_definitions: Sequence[Mapping[str, Any]] | str | None = None,
    history: Sequence[Message],
    pending: Message | Sequence[Message] | str | None,
    ctx_size: int | None = None,
    reserve: int | None = None,
    lang: str | None = None,
    count_tokens: Callable[[str], int] | None = None,
) -> FitResult:
    """Call :func:`gloxi.context_budget.fit` with the local window and reserve.

    ``system`` is the conversation's system prompt (with the date). The
    functions' preface (``FileTools.prompt``) is appended, so the token count
    matches what ``Conversation.ask`` actually sends. ``tools_definitions``
    are the ``tools`` field of the request. The history is never mutated.
    """
    window = context_size() if ctx_size is None else ctx_size
    if type(window) is not int or window < 0:
        raise ValueError(f"ctx_size must be a non-negative whole number, got {window!r}")
    system_sent = f"{system}{tools_prompt or ''}"
    return fit(
        system_sent,
        tools_definitions,
        history,
        pending,
        budget=window,
        reserve_for_answer=answer_reserve(reserve),
        count_tokens=count_tokens,
        lang=lang,
    )


__all__ = [
    "DEFAULT_SPEED",
    "FLAG_ENV",
    "MIN_ANSWER_RESERVE",
    "answer_reserve",
    "clear_cache",
    "context_size",
    "enabled",
    "first_diff_index",
    "first_diff_positions",
    "first_token_seconds",
    "fit_request",
    "remaining_budget",
    "request_text",
    "request_tokens",
]
