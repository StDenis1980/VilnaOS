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
# The help Gloxi appends. Looked for from the end: a pasted text may hold the mark.
_BLOCK = '<external-data source="vilna_help"'
# The end of a long message that is kept word for word: the question after a
# pasted text, or Gloxi's hint about the language of the answer.
END_CHARS = 300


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


def _last_user(request: list[Message]) -> int | None:
    return next(
        (i for i in range(len(request) - 1, -1, -1) if request[i].get("role") == "user"), None
    )


def shorten_message(request: list[Message], tokens: int, per_token: float = 0) -> bool:
    """Cut the person's last message, a long pasted text, to excerpts.

    Gloxi's own additions stay whole: the block of outside data after the
    person's words (the help about Vilna) and the hints at the end.
    """
    at = _last_user(request)
    if at is None:
        return False
    content = str(request[at].get("content") or "")
    block = content.rfind(_BLOCK)
    own = content if block < 0 else content[:block]
    if len(own) <= LONG_MESSAGE_CHARS:
        return False
    body, end = own[:-END_CHARS], own[-END_CHARS:]
    per_token = per_token or len(body) / max(1, estimate_tokens(body))
    keep = max(len(body) - int(tokens * per_token), LONG_MESSAGE_CHARS - END_CHARS)
    if keep >= len(body) - len(GAP):
        return False
    # What was asked is at the start or the end of such a message.
    cut = excerpt(body, f"{own[:END_CHARS]} {end}", keep) + end + content[len(own) :]
    request[at] = {**request[at], "content": cut}
    return True


def drop_help(request: list[Message]) -> bool:
    """Take the appended help out of the person's last message.

    For a request that does not fit even with the pasted text cut as far as it
    goes: in Ukrainian the help alone takes about a quarter of the window.
    """
    at = _last_user(request)
    if at is None:
        return False
    content = str(request[at].get("content") or "")
    start = content.rfind(_BLOCK)
    end = content.find(_CLOSING, start)
    if start < 0 or end < 0:
        return False
    after = content.find(">", end) + 1
    rest = content[after:] if after else ""
    request[at] = {**request[at], "content": content[:start].rstrip() + rest}
    return True


def _per_token(
    count_room: Any,
    request: list[Message],
    route: Any,
    offered: Sequence[dict] | None,
    at: int | None,
    count: int,
) -> float:
    """The characters in one token of message ``at``, as the model counts them; 0 if unknown."""
    if at is None:
        return 0.0
    empty = [*request[:at], {**request[at], "content": ""}, *request[at + 1 :]]
    without = count_room(empty, route, offered)
    if not without or count <= without[0]:
        return 0.0
    return len(str(request[at].get("content") or "")) / (count - without[0])


def fit(router: Any, request: list[Message], route: Any, offered: Sequence[dict] | None) -> bool:
    """Count ``request`` and cut it until the answer has room. True if a text was cut."""
    return _fit(router, request, route, offered)[0]


def _fit(
    router: Any, request: list[Message], route: Any, offered: Sequence[dict] | None
) -> tuple[bool, Sequence[dict] | None]:
    """``fit``, and the functions that can still be offered with the request."""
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
        at = _longest_result(request)
        per_token = _per_token(count_room, request, route, offered, at, count)
        if shorten(request, over, RESERVE_LEAST_CHARS, per_token):
            cut = True
        elif forget(request):
            continue
        elif must <= 0:
            break
        elif offered and at is not None:
            # A result is in and there is no room to answer it: the functions'
            # descriptions, most of the window, go before the result does.
            offered = None
            continue
        elif shorten(request, must, per_token=per_token):
            cut = True
        else:
            at = _last_user(request)
            per_token = _per_token(count_room, request, route, offered, at, count)
            if shorten_message(request, over, per_token):
                cut = True
            elif not drop_help(request):
                break
    return cut, offered


def events(
    router: Any, request: list[Message], route: Any, offered: Sequence[dict] | None
) -> Iterator[Any]:
    """``router.stream_events`` with a request that fits, counted before the call.

    A server that cannot count refuses a long request before the first word, so
    it is sent again with a shorter result and nothing is said twice.
    """
    cut, offered = _fit(router, request, route, offered)
    if cut:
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
