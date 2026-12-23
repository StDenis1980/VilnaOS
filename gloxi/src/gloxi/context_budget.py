# SPDX-License-Identifier: GPL-3.0-or-later
"""Fit a conversation into a token budget without a tokenizer.

Small local models have a short context window (4096 tokens with the default
llama-server ``--ctx-size`` in ``engine.SERVER_ARGS``). Until now Gloxi kept
only the last ``DEFAULT_MAX_TURNS`` exchanges, which both wasted space on
short talks and could still overflow on long messages. This module selects
the history by an estimated token count instead.

The system prompt and the function definitions are never edited: llama-server
caches the start of the request (``cache_prompt`` / ``Conversation.warm``),
and any change there makes the model read everything again. Oldest exchanges
are dropped as whole user–assistant pairs; long older replies are shortened
to their first paragraph with a mark; the last two exchanges stay complete.
When even that does not fit, :func:`fit` returns a notice for the person
(gettext, English key) advising them to start a new conversation.

A real token counter may be passed as ``count_tokens``. Without one, tokens
are estimated from character counts, with a separate coefficient for Latin
script and for Cyrillic (see :data:`LATIN_CHARS_PER_TOKEN` and
:data:`CYRILLIC_CHARS_PER_TOKEN`).
"""

from __future__ import annotations

import json
import math
import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from gettext import gettext as _
from typing import Any

from gloxi.i18n import DOMAIN, LOCALE_DIR
from gloxi.llm import Message

# Default window: llama-server ``--ctx-size`` in ``gloxi.engine.SERVER_ARGS``.
DEFAULT_CONTEXT_SIZE = 4096
# A typical window for a cloud model. Long messages go to the cloud
# (the router), so they must not be fitted against the local 4096 window.
DEFAULT_CLOUD_CONTEXT_SIZE = 128_000
# Room left for the model's answer. Gloxi is told to answer briefly; 512 tokens
# is enough for a short reply and a little margin so the window is not filled
# by the prompt alone.
DEFAULT_ANSWER_RESERVE = 512

# How many completed exchanges at the end of the history stay word-for-word.
PROTECTED_EXCHANGES = 2
# When oldest exchanges must be dropped, they are dropped in chunks of this
# fraction of the history room (rounded up to a whole number of exchanges).
# The start of the history then stays put until the next chunk is needed, so
# llama-server can keep the cached prefix for several turns instead of
# re-reading the history on every turn of a full conversation.
TRIM_HEADROOM = 0.25


# Characters per token, used only when no real counter is passed.
#
# Latin (Gloxi's 14 Latin-script languages, plus digits, punctuation and
# whitespace): 4. Source: OpenAI's documented rule of thumb, "1 token generally
# corresponds to ~4 characters of text for common English text"
# (https://help.openai.com/en/articles/4936856-what-are-tokens-and-how-to-count-them).
# Qwen3 (the default local model, ADR 0008) uses the Qwen2 tokenizer, whose
# English fertility is close to this figure (Qwen2 Technical Report, 2024).
LATIN_CHARS_PER_TOKEN = 4.0

# Cyrillic (Ukrainian — the only Cyrillic language in ADR 0009): 2.5.
# Multilingual BPE tokenizers usually split Cyrillic more finely than English.
# Petrov et al., "Language Model Tokenizers Introduce Unfairness Between
# Languages" (arXiv:2305.15425, 2023) measure roughly 1.5–2× more tokens per
# word for Russian and other Cyrillic text than for English on GPT/Llama-style
# vocabularies. At about 5–6 letters per Ukrainian word, that is about 2–3
# characters per token. 2.5 sits in the middle and is slightly on the safe
# side: a higher token estimate trims a little earlier than a 4096 window
# would actually fill. Qwen2's vocabulary includes more Cyrillic pieces than
# Llama 2, so a real Qwen3 count may be a little lower; pass ``count_tokens``
# to use one.
CYRILLIC_CHARS_PER_TOKEN = 2.5

# ChatML framing around each message for Qwen (llama-server ``--jinja``),
# roughly ``<|im_start|>role\n{content}<|im_end|>\n``.
MESSAGE_OVERHEAD_TOKENS = 4

# Mark appended after the first paragraph of a shortened older reply. English,
# like the rest of the prompt to the model, so it does not change with the
# interface language (a translated mark would break the cached prefix).
SHORTENED_MARK = "[shortened]"

# English gettext key. Catalogues may not have it yet; :func:`too_long_notice`
# then uses the built-in table so the person's language still works.
TOO_LONG = (
    "This conversation is too long for the assistant to keep going. "
    "Please start a new conversation."
)

# Fallback translations of TOO_LONG (interface or conversation language).
# The name of the security layer is not used in this message.
_TOO_LONG: dict[str, str] = {
    "en": TOO_LONG,
    "uk": ("Ця розмова вже задовга, тож я не можу продовжити. Будь ласка, почніть нову розмову."),
    "es": (
        "Esta conversación es demasiado larga para continuar. "
        "Por favor, empieza una conversación nueva."
    ),
    "pl": ("Ta rozmowa jest już za długa, więc nie mogę kontynuować. Proszę zacząć nową rozmowę."),
    "de": "Dieses Gespräch ist zu lang, um fortzufahren. Bitte beginnen Sie ein neues Gespräch.",
    "fr": "Cette conversation est trop longue pour continuer. Veuillez en commencer une nouvelle.",
    "it": (
        "Questa conversazione è troppo lunga per continuare. "
        "Per favore, avvia una nuova conversazione."
    ),
    "ro": (
        "Această conversație este prea lungă pentru a continua. "
        "Te rog să începi o conversație nouă."
    ),
    "cs": (
        "Tento rozhovor je příliš dlouhý, než abych v něm mohl pokračovat. "
        "Začněte prosím nový rozhovor."
    ),
    "lt": "Šis pokalbis jau per ilgas, kad galėčiau tęsti. Prašome pradėti naują pokalbį.",
    "ca": (
        "Aquesta conversa és massa llarga per continuar. Si us plau, comença una conversa nova."
    ),
    "ca@valencia": (
        "Esta conversa és massa llarga per a continuar. Per favor, comença una conversa nova."
    ),
    "gl": "Esta conversa é demasiado longa para continuar. Por favor, comeza unha conversa nova.",
    "eu": "Elkarrizketa hau luzeegia da jarraitzeko. Mesedez, hasi elkarrizketa berri bat.",
    "pt": "Esta conversa é demasiado longa para continuar. Por favor, comece uma conversa nova.",
}


@dataclass(frozen=True)
class FitResult:
    """What :func:`fit` decided to send, or a notice when nothing fits.

    ``messages`` is empty when ``too_long`` is true, so a caller cannot send
    a request that would overflow the window. ``tokens`` counts the system
    prompt, the functions, the kept history and the pending messages, but not
    ``reserve_for_answer``.
    """

    messages: list[Message]
    too_long: bool
    notice: str
    tokens: int
    dropped: int
    shortened: int


def estimate_tokens(
    text: str,
    count_tokens: Callable[[str], int] | None = None,
) -> int:
    """Estimated tokens in ``text``, or the result of ``count_tokens``.

    Without a counter, Latin-script characters (and digits, punctuation,
    whitespace, anything outside the Cyrillic block) use
    :data:`LATIN_CHARS_PER_TOKEN`; characters in the Cyrillic block (U+0400
    to U+04FF, the same range ``chat.is_ukrainian`` uses) use
    :data:`CYRILLIC_CHARS_PER_TOKEN`. Each group is rounded up separately so
    a short mixed string is not rounded down to zero.
    """
    if count_tokens is not None:
        return max(0, int(count_tokens(text)))
    if not text:
        return 0
    latin = 0
    cyrillic = 0
    for ch in text:
        if "\u0400" <= ch <= "\u04ff":
            cyrillic += 1
        else:
            latin += 1
    tokens = 0
    if latin:
        tokens += math.ceil(latin / LATIN_CHARS_PER_TOKEN)
    if cyrillic:
        tokens += math.ceil(cyrillic / CYRILLIC_CHARS_PER_TOKEN)
    return tokens


def message_tokens(
    message: Mapping[str, Any],
    count_tokens: Callable[[str], int] | None = None,
) -> int:
    """Tokens of one chat message, including ChatML overhead."""
    content = message.get("content") or ""
    extra = ""
    tool_calls = message.get("tool_calls")
    if tool_calls:
        extra = json.dumps(tool_calls, ensure_ascii=False)
    return estimate_tokens(f"{content}{extra}", count_tokens) + MESSAGE_OVERHEAD_TOKENS


def tools_tokens(
    tools: Sequence[Mapping[str, Any]] | str | None,
    count_tokens: Callable[[str], int] | None = None,
) -> int:
    """Tokens taken by the function definitions (the API ``tools`` field)."""
    if not tools:
        return 0
    if isinstance(tools, str):
        return estimate_tokens(tools, count_tokens)
    return estimate_tokens(json.dumps(list(tools), ensure_ascii=False), count_tokens)


def request_text(
    messages: Sequence[Mapping[str, Any]],
    tools: Sequence[Mapping[str, Any]] | str | None = None,
) -> str:
    """A stable serialization of a request, for measuring the common prefix.

    Tests compare consecutive turns with :func:`first_diff_index` to count
    how often the first differing position moves (a change at the start of
    the history forces llama-server to re-read everything after the cached
    system prompt and functions).
    """
    parts: list[str] = []
    for message in messages:
        parts.append(f"{message.get('role', '')}\n{message.get('content') or ''}\n")
        tool_calls = message.get("tool_calls")
        if tool_calls:
            parts.append(json.dumps(tool_calls, ensure_ascii=False, sort_keys=True))
            parts.append("\n")
    if tools:
        if isinstance(tools, str):
            parts.append(tools)
        else:
            parts.append(json.dumps(list(tools), ensure_ascii=False, sort_keys=True))
    return "".join(parts)


def first_diff_index(previous: str, current: str) -> int:
    """The first character index where ``current`` differs from ``previous``.

    Equal to ``min(len(previous), len(current))`` when one is a prefix of
    the other (a pure append, the best case for the prompt cache).
    """
    limit = min(len(previous), len(current))
    for i in range(limit):
        if previous[i] != current[i]:
            return i
    return limit


def too_long_notice(lang: str | None = None) -> str:
    """The gettext message that the conversation is too long, in ``lang``."""
    msgid = TOO_LONG
    code = _canonical_language(lang) if lang else _interface_language()
    if not code:
        code = "en"
    try:
        import gettext

        trans = gettext.translation(DOMAIN, localedir=str(LOCALE_DIR), languages=[code])
        text = trans.gettext(msgid)
        if text != msgid:
            return text
    except OSError:
        pass
    if code not in _TOO_LONG and lang is None:
        text = _(msgid)
        if text != msgid:
            return text
    return _TOO_LONG.get(code, _TOO_LONG["en"])


def fit(
    system: str,
    tools: Sequence[Mapping[str, Any]] | str | None,
    history: Sequence[Message],
    pending: Message | Sequence[Message] | str | None,
    budget: int,
    reserve_for_answer: int,
    *,
    count_tokens: Callable[[str], int] | None = None,
    lang: str | None = None,
) -> FitResult:
    """Choose a request that fits in ``budget - reserve_for_answer`` tokens.

    ``system`` and ``tools`` are counted and returned unchanged (they are
    the cached prefix). ``history`` is never mutated: shortened replies exist
    only in the returned messages. ``pending`` is the new user message (or
    messages) not yet in the history; it is always kept, when anything fits.

    Reduction, when the whole history does not fit:

    1. Drop the fewest oldest exchanges (whole pairs) so that the rest can
       fit, once older replies may be shortened. When a drop is needed, the
       count is rounded up to a chunk of :data:`TRIM_HEADROOM` of the room,
       so later turns can append without moving the start of the history.
    2. Shorten long unprotected replies from oldest to newest, each to its
       first paragraph plus :data:`SHORTENED_MARK`, only as far as needed.
    3. The last :data:`PROTECTED_EXCHANGES` exchanges stay complete.

    If even the system prompt, the functions, the pending message and the
    last two exchanges (complete) do not fit, ``too_long`` is set and
    ``messages`` is empty.
    """
    if type(budget) is not int or budget < 0:
        raise ValueError(f"budget must be a non-negative whole number, got {budget!r}")
    if type(reserve_for_answer) is not int or reserve_for_answer < 0:
        raise ValueError(
            f"reserve_for_answer must be a non-negative whole number, got {reserve_for_answer!r}"
        )

    pending_msgs = _pending_list(pending)
    exchanges = _exchanges(history)
    limit = budget - reserve_for_answer
    fixed = (
        estimate_tokens(system, count_tokens)
        + MESSAGE_OVERHEAD_TOKENS
        + tools_tokens(tools, count_tokens)
    )
    pending_cost = sum(message_tokens(m, count_tokens) for m in pending_msgs)

    def tokens_of(msgs: Sequence[Message]) -> int:
        return sum(message_tokens(m, count_tokens) for m in msgs)

    def finish(
        kept: Sequence[Sequence[Message]],
        shortened: int,
        dropped: int,
    ) -> FitResult:
        history_msgs = [m for ex in kept for m in ex]
        used = fixed + pending_cost + tokens_of(history_msgs)
        messages: list[Message] = [
            {"role": "system", "content": system},
            *history_msgs,
            *pending_msgs,
        ]
        return FitResult(
            messages=messages,
            too_long=False,
            notice="",
            tokens=used,
            dropped=dropped,
            shortened=shortened,
        )

    def refuse() -> FitResult:
        return FitResult(
            messages=[],
            too_long=True,
            notice=too_long_notice(lang),
            tokens=fixed + pending_cost,
            dropped=len(exchanges),
            shortened=0,
        )

    if limit < 0 or fixed + pending_cost > limit:
        return refuse()

    as_is_cost = tokens_of([m for ex in exchanges for m in ex])
    if fixed + pending_cost + as_is_cost <= limit:
        return finish(exchanges, shortened=0, dropped=0)

    protected_from = max(0, len(exchanges) - PROTECTED_EXCHANGES)
    protected_cost = tokens_of([m for ex in exchanges[protected_from:] for m in ex])
    if fixed + pending_cost + protected_cost > limit:
        return refuse()

    room = limit - fixed - pending_cost
    # Fewest oldest exchanges to drop so that, with shortening of what
    # remains unprotected, the request fits. Prefer dropping nothing and
    # shortening: the start of the history (user messages included) stays
    # in the cached prefix. When a drop is required, round it up to a
    # chunk (see TRIM_HEADROOM) so the start stays put for later turns.
    drop_n = 0
    kept: list[list[Message]] | None = None
    n_short = 0
    for candidate in range(0, protected_from + 1):
        remaining = exchanges[candidate:]
        unprotected = protected_from - candidate
        trial, trial_short = _reduce(remaining, unprotected, room, count_tokens)
        if trial is not None:
            drop_n, kept, n_short = candidate, trial, trial_short
            break
    if kept is None:
        return refuse()
    if drop_n:
        drop_n = _snapped_drop(drop_n, protected_from, room, exchanges, tokens_of)
        kept, n_short = _reduce(exchanges[drop_n:], protected_from - drop_n, room, count_tokens)
        if kept is None:
            return refuse()
    return finish(kept, shortened=n_short, dropped=drop_n)


def _snapped_drop(
    min_drop: int,
    protected_from: int,
    room: int,
    exchanges: Sequence[Sequence[Message]],
    tokens_of: Callable[[Sequence[Message]], int],
) -> int:
    """Round ``min_drop`` up to a chunk, without touching protected exchanges.

    The chunk is how many unprotected exchanges fit in ``TRIM_HEADROOM`` of
    ``room``. A conversation that grows by one exchange a turn then keeps the
    same history start until that many further turns have been added.
    """
    if min_drop <= 0:
        return 0
    unprotected = exchanges[:protected_from]
    if not unprotected:
        return min_drop
    total = tokens_of([m for ex in unprotected for m in ex])
    average = max(1, math.ceil(total / len(unprotected)))
    chunk = max(1, math.ceil(room * TRIM_HEADROOM / average))
    snapped = ((min_drop + chunk - 1) // chunk) * chunk
    return min(snapped, protected_from)


def first_paragraph(text: str) -> str:
    """The first paragraph of ``text``: up to the first blank line, else the first line."""
    trimmed = text.lstrip(" \t\r\n")
    if not trimmed:
        return ""
    if "\r\n\r\n" in trimmed:
        return trimmed.split("\r\n\r\n", 1)[0].rstrip()
    if "\n\n" in trimmed:
        return trimmed.split("\n\n", 1)[0].rstrip()
    if "\n" in trimmed:
        return trimmed.split("\n", 1)[0].rstrip()
    return trimmed


def shorten_reply(content: str) -> str | None:
    """First paragraph plus the shortened mark, or ``None`` when that is not shorter."""
    if not isinstance(content, str) or not content:
        return None
    paragraph = first_paragraph(content)
    if not paragraph or paragraph == content:
        return None
    shortened = f"{paragraph}\n{SHORTENED_MARK}"
    if len(shortened) >= len(content):
        return None
    return shortened


def _reduce(
    exchanges: Sequence[Sequence[Message]],
    unprotected: int,
    room: int,
    count_tokens: Callable[[str], int] | None,
) -> tuple[list[list[Message]] | None, int]:
    """Copy ``exchanges``, shortening unprotected assistant replies as needed.

    ``unprotected`` is how many leading exchanges may be shortened. Returns
    ``(None, 0)`` when even shortening all of those still overflows ``room``.
    """
    kept: list[list[Message]] = [list(ex) for ex in exchanges]
    cost = sum(message_tokens(m, count_tokens) for ex in kept for m in ex)
    if cost <= room:
        return kept, 0
    shortened = 0
    for i in range(max(0, unprotected)):
        if cost <= room:
            break
        exchange = kept[i]
        changed = False
        new_exchange: list[Message] = []
        for message in exchange:
            if message.get("role") != "assistant":
                new_exchange.append(message)
                continue
            content = message.get("content")
            if not isinstance(content, str) or not content:
                new_exchange.append(message)
                continue
            shorter = shorten_reply(content)
            if shorter is None:
                new_exchange.append(message)
                continue
            before = message_tokens(message, count_tokens)
            updated = _with_content(message, shorter)
            after = message_tokens(updated, count_tokens)
            new_exchange.append(updated)
            cost -= before - after
            changed = True
        if changed:
            kept[i] = new_exchange
            shortened += 1
    if cost <= room:
        return kept, shortened
    return None, 0


def _with_content(message: Mapping[str, Any], content: str) -> Message:
    copied: Message = {"role": message["role"], "content": content}
    if "tool_calls" in message:
        copied["tool_calls"] = message["tool_calls"]
    if "tool_call_id" in message:
        copied["tool_call_id"] = message["tool_call_id"]
    return copied


def _pending_list(
    pending: Message | Sequence[Message] | str | None,
) -> list[Message]:
    if pending is None:
        return []
    if isinstance(pending, str):
        return [{"role": "user", "content": pending}] if pending else []
    if isinstance(pending, Mapping):
        return [{k: pending[k] for k in pending}]
    return [{k: m[k] for k in m} for m in pending]  # type: ignore[misc]


def _exchanges(history: Sequence[Message]) -> list[list[Message]]:
    """Group ``history`` into atomic user–assistant (and tool-call/result) turns."""
    pairs: list[list[Message]] = []
    i = 0
    n = len(history)
    while i < n:
        current = history[i]
        role = current.get("role")
        if role == "user" and i + 1 < n and history[i + 1].get("role") == "assistant":
            group: list[Message] = [current, history[i + 1]]
            i += 2
            while group[-1].get("role") == "assistant" and group[-1].get("tool_calls") and i < n:
                while i < n and history[i].get("role") == "tool":
                    group.append(history[i])
                    i += 1
                if i < n and history[i].get("role") == "assistant":
                    group.append(history[i])
                    i += 1
                else:
                    break
            pairs.append(group)
        elif role == "assistant" and current.get("tool_calls"):
            group = [current]
            i += 1
            while i < n and history[i].get("role") == "tool":
                group.append(history[i])
                i += 1
            pairs.append(group)
        else:
            pairs.append([current])
            i += 1
    return pairs


def _interface_language() -> str:
    for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        value = os.environ.get(name, "")
        if value:
            return _canonical_language(value.split(":")[0])
    return "en"


def _canonical_language(value: str) -> str:
    first = value.strip().replace("-", "_").lower()
    if first[:2] == "ca" and "valencia" in first:
        return "ca@valencia"
    if "@" in first:
        return first.split(".")[0]
    return first.split(".")[0].split("_")[0]
