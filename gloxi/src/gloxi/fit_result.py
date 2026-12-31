# SPDX-License-Identifier: GPL-3.0-or-later
"""Make a request fit the local model's window before it is sent (#1063).

A Ukrainian document of 3,000 characters made a request of about 4,350 tokens
for a window of 4,096 (reference laptop), and the person got an error instead
of an answer. llama-server counts the whole request with the model's own
tokenizer, so before every call Gloxi counts it and keeps room for the answer:
a long result is cut to excerpts, old exchanges are left out, and a very long
message is cut to excerpts too. A server that cannot count says by how many
tokens a request is too long, and the longest result is cut by that much.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Any

from gloxi.context_budget import estimate_tokens
from gloxi.excerpts import GAP, excerpt
from gloxi.llm import ContextFull, Message

# Tokens kept free for the answer (Grok G216: 1,024 of 4,096).
ANSWER_RESERVE = 1024
# The answer's room that is kept even when the request cannot give the whole
# reserve. More, or a margin on top, left 0-145 characters of a Ukrainian
# document with 1,000 tokens of the window empty.
ANSWER_ROOM = 400
TRIES = 3
# Never cut a text below this: there would be nothing left to answer from.
LEAST_CHARS = 300
# The reserve alone does not cut a result below this.
RESERVE_LEAST_CHARS = 1200
# A message of the person is cut only above this length.
LONG_MESSAGE_CHARS = 2000
# The boundary around content from outside (sandro.keros): its end stays, and
# the least that is kept is counted inside it.
_OPENING = re.compile(r"<external-data[^>]*>\n?")
_CLOSING = "</external"


@dataclass(frozen=True)
class Shortened:
    """Something the model was to read was cut to make the request fit."""


def _question(request: list[Message]) -> str:
    for message in reversed(request):
        if message.get("role") == "user":
            return str(message.get("content") or "")
    return ""


def _cut(
    request: list[Message], at: int, question: str, tokens: int, least: int, per_token: float = 0
) -> bool:
    """Cut message ``at`` by about ``tokens`` tokens, not below ``least`` characters.

    ``per_token``: the characters of this text in one token, when the model has
    counted them; else they are estimated.
    """
    content = str(request[at].get("content") or "")
    closing = content.rfind(_CLOSING)
    tail = content[closing:] if closing >= 0 else ""
    body = content[: len(content) - len(tail)]
    opened = _OPENING.search(body)
    head = body[: opened.end()] if opened else ""
    body = body[len(head) :]
    per_token = per_token or len(body) / max(1, estimate_tokens(body))
    # ``least`` counts the text; the mark of what was left out comes on top.
    keep = max(len(body) - int(tokens * per_token), least + len(GAP))
    if keep >= len(body) - len(GAP):
        return False
    request[at] = {**request[at], "content": head + excerpt(body, question, keep) + tail}
    return True


def _longest_result(request: list[Message]) -> int | None:
    results = [i for i, m in enumerate(request) if m.get("role") == "tool"]
    return max(results, key=lambda i: len(str(request[i].get("content") or "")), default=None)


def shorten(
    request: list[Message], tokens: int, least: int = LEAST_CHARS, per_token: float = 0
) -> bool:
    """Cut the longest function result in ``request`` by about ``tokens`` tokens."""
    at = _longest_result(request)
    if at is None:
        return False
    return _cut(request, at, _question(request), tokens, least, per_token)


def forget(request: list[Message]) -> bool:
    """Leave out the oldest exchange before the person's last message."""
    users = [i for i, m in enumerate(request) if m.get("role") == "user"]
    if len(users) < 2:
        return False
    del request[users[0] : users[1]]
    return True


def shorten_message(request: list[Message], tokens: int) -> bool:
    """Cut the person's last message, a long pasted text, to excerpts."""
    for i in range(len(request) - 1, -1, -1):
        if request[i].get("role") == "user":
            content = str(request[i].get("content") or "")
            if len(content) <= LONG_MESSAGE_CHARS:
                return False
            # What was asked is at the start or the end of such a message.
            question = f"{content[:300]} {content[-300:]}"
            return _cut(request, i, question, tokens, LONG_MESSAGE_CHARS)
    return False


def fit(router: Any, request: list[Message], route: Any, offered: Sequence[dict] | None) -> bool:
    """Count ``request`` and cut it until the answer has room. True if a text was cut."""
    count_room = getattr(router, "room", None)
    cut = False
    # Forgetting an exchange is cheap and there can be many, so the loop is long.
    for _ in range(64):
        room = count_room(request, route, offered) if count_room else None
        if room is None:
            break
        count, window = room
        over = count + ANSWER_RESERVE - window
        if over <= 0:
            break
        must = count + ANSWER_ROOM - window
        per_token = 0.0
        if (at := _longest_result(request)) is not None:
            empty = [*request[:at], {**request[at], "content": ""}, *request[at + 1 :]]
            without = count_room(empty, route, offered)
            if without and count > without[0]:
                per_token = len(str(request[at].get("content") or "")) / (count - without[0])
        if shorten(request, over, RESERVE_LEAST_CHARS, per_token):
            cut = True
        elif forget(request):
            continue
        elif must > 0 and (
            shorten(request, must, per_token=per_token) or shorten_message(request, over)
        ):
            cut = True
        else:
            break
    return cut


def events(
    router: Any, request: list[Message], route: Any, offered: Sequence[dict] | None
) -> Iterator[Any]:
    """``router.stream_events`` with a request that fits, counted before the call.

    A server that cannot count refuses a long request before the first word, so
    it is sent again with a shorter result and nothing is said twice.
    """
    if fit(router, request, route, offered):
        yield Shortened()
    for _ in range(TRIES):
        try:
            yield from router.stream_events(request, route, offered)
            return
        except ContextFull as full:
            if not shorten(request, full.over + ANSWER_ROOM):
                raise
            yield Shortened()
    yield from router.stream_events(request, route, offered)
