# SPDX-License-Identifier: GPL-3.0-or-later
"""Shorten a function's result when the request does not fit the window (#1063).

A Ukrainian document of 3,000 characters made a request of about 4,350 tokens
for a window of 4,096 (reference laptop), and the person got an error instead
of an answer. How much fits cannot be counted here without the model's
tokenizer, but llama-server says by how many tokens a request is too long:
the longest result is cut by that much and the request is sent again.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Any

from gloxi.context_budget import estimate_tokens
from gloxi.llm import ContextFull, Message

# Tokens left for the answer after the cut. More, or a margin on top, left 0-145
# characters of a Ukrainian document with 1,000 tokens of the window empty.
ANSWER_ROOM = 400
TRIES = 3
# Never cut a result below this: there would be nothing left to answer from.
LEAST_CHARS = 300
CUT_MARK = " … [the rest of the text was left out] "
# The boundary around content from outside (sandro.keros): its end stays, and
# the least that is kept is counted inside it.
_OPENING = re.compile(r"<external-data[^>]*>\n?")
_CLOSING = "</external"


@dataclass(frozen=True)
class Shortened:
    """A result was cut to make the request fit."""


def shorten(request: list[Message], over: int) -> bool:
    """Cut the longest function result in ``request`` by ``over`` tokens and the answer's room."""
    results = [i for i, m in enumerate(request) if m.get("role") == "tool"]
    if not results:
        return False
    at = max(results, key=lambda i: len(str(request[i].get("content") or "")))
    content = str(request[at].get("content") or "")
    closing = content.rfind(_CLOSING)
    tail = content[closing:] if closing >= 0 else ""
    body = content[: len(content) - len(tail)].removesuffix(CUT_MARK)
    per_token = len(body) / max(1, estimate_tokens(body))
    opened = _OPENING.search(body)
    least = (opened.end() if opened else 0) + LEAST_CHARS
    keep = max(len(body) - int((over + ANSWER_ROOM) * per_token), least)
    if keep >= len(body):
        return False
    request[at] = {**request[at], "content": body[:keep] + CUT_MARK + tail}
    return True


def events(
    router: Any, request: list[Message], route: Any, offered: Sequence[dict] | None
) -> Iterator[Any]:
    """``router.stream_events``, sent again with a shorter result when it does not fit.

    The refusal comes before the first word, so nothing is said twice.
    """
    for _ in range(TRIES):
        try:
            yield from router.stream_events(request, route, offered)
            return
        except ContextFull as full:
            if not shorten(request, full.over):
                raise
            yield Shortened()
    yield from router.stream_events(request, route, offered)
