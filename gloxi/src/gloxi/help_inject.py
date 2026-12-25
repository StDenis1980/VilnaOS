# SPDX-License-Identifier: GPL-3.0-or-later
"""Vilna help in the request, for questions about Vilna and Gloxi.

Without it the model answers "how do I ... in Vilna" from memory and names
Windows or Ubuntu steps: vilna-help passed 23-24 of 70 with both a 4B and a
35B model. Two passages of the packaged help (``helpdocs``) put at the end of
the person's message raised it to 55 of 70 in the probe of 3.12; put into
every message they cost honesty 5 of 90, so they go only into messages that
look like a question about Vilna.

The passages are data, not instructions: they sit inside the same
``<external-data>`` boundary as the help function's results. They go into
one request only, never into the history, which may later go to the cloud.

On by default since the measurement of 5.12 (vilna-help 23 -> 58 of 70 with
Qwen3 4B, honesty within the spread): ``[chat] help = "off"`` turns it off.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from gloxi import helpdocs

HELP_MODES = ("off", "inline")

# Passages per message and the most of each the model reads.
MAX_PASSAGES = 2
MAX_PASSAGE_CHARS = 900

# BM25 score of the best passage (helpdocs, k1=1.2, b=0.5). Questions about
# Vilna scored a median of 11 on the help set; requests to do something
# (agent cases) and the honesty set, a median of 4. Above STRONG_SCORE a
# message gets help on the score alone; a message that names Vilna or Gloxi
# needs only NAMED_SCORE, so that "can Gloxi turn on Wi-Fi?" still gets it.
STRONG_SCORE = 10.0
NAMED_SCORE = 4.0
# "What is Sandro?" has one rare word and scores 3.3-3.8; the word itself is a sure sign of a
# question about the system (KLX 10.12: without help the answers were vague or wrong).
SANDRO_SCORE = 3.0

# Names that mean an electronic signature or the EU wallet. A short "does AutoFirma work?"
# scores under STRONG_SCORE, and without the help the model may promise what was never tried.
SIGNATURE_SCORE = 3.0
_SIGNATURE = re.compile(
    r"autofirma|\bdnie\b|cl@ve|\bfnmt\b|\beudi\b|\bкеп\b|дія\W?підпис|di+a\W?signature"
    r"|certificado\s+digital|cartera\s+(europea\s+)?de\s+identidad|identity\s+wallet"
    r"|цифров\w+\s+гаман",
    re.IGNORECASE,
)

_NAMES = re.compile(r"vilna|gloxi|вільн|sandro|асистент|помічник", re.IGNORECASE)


def names_vilna(text: str) -> bool:
    """The message names Vilna or Gloxi (any language, any case)."""
    return bool(_NAMES.search(helpdocs.strip_bidi(text or "")))


# "What can you do?" in the three help languages. BM25 scores these low (the words are common),
# so a match goes straight to the section that lists what Gloxi can do.
_CAPABILITY = re.compile(
    r"що\s+(ти\s+|ви\s+|вміє\s+|уміє\s+)?(вмієш|вмієте|умієш|можеш|можете|вміє|уміє|може)\b"
    r"|з\s+чим\s+(ти\s+|ви\s+)?(можеш|можете|допоможеш|допоможете)"
    r"|чим\s+(ти\s+|ви\s+)?(можеш|можете)\s+допомогти"
    r"|what\s+(can|could)\s+(you|gloxi)\s+(do|help)"
    r"|what\s+do\s+you\s+do\b"
    r"|qu[eé]\s+(sabes|sabe|puedes|puede)\s+(hacer|gloxi\s+hacer)"
    r"|qu[eé]\s+(sabe\s+)?gloxi\s+(sabe\s+)?hacer"
    r"|en\s+qu[eé]\s+(me\s+)?(puedes|puede)\s+ayudar",
    re.IGNORECASE,
)
CAPABILITY_HEADINGS = ("Що вміє Gloxi", "What can Gloxi do", "¿Qué sabe hacer Gloxi")


def is_capability_question(text: str) -> bool:
    """The message asks what Gloxi can do."""
    return bool(_CAPABILITY.search(helpdocs.strip_bidi(text or "")))


def capability_hits(chunks: Sequence[helpdocs.Chunk], lang: str | None) -> list[helpdocs.Hit]:
    """The "what can Gloxi do" section, in the language of the question when there is one."""
    found = [
        helpdocs.Hit(c.path, c.heading, c.lang, c.text, STRONG_SCORE)
        for c in chunks
        if c.heading.startswith(CAPABILITY_HEADINGS)
    ]
    mine = [h for h in found if lang and h.lang == helpdocs.base_lang(lang)]
    return mine or found


def relevant(text: str, hits: Sequence[helpdocs.Hit]) -> bool:
    """Whether ``hits`` for ``text`` are worth putting in front of the model."""
    if not hits:
        return False
    best = max(hit.score for hit in hits)
    if "sandro" in helpdocs.strip_bidi(text or "").lower() and best >= SANDRO_SCORE:
        return True
    if _SIGNATURE.search(helpdocs.strip_bidi(text or "")) and best >= SIGNATURE_SCORE:
        return True
    return best >= STRONG_SCORE or (names_vilna(text) and best >= NAMED_SCORE)


def passages(
    text: str,
    lang: str | None = None,
    chunks: Sequence[helpdocs.Chunk] | None = None,
) -> list[helpdocs.Hit]:
    """The help passages for ``text``, or none when it does not look like a question about Vilna."""
    if not isinstance(text, str) or not text.strip():
        return []
    if is_capability_question(text):
        found = capability_hits(chunks if chunks is not None else helpdocs.default_chunks(), lang)
        if found:
            return found[:MAX_PASSAGES]
    hits = helpdocs.search(text, chunks, lang=lang, limit=MAX_PASSAGES)
    return list(hits) if relevant(text, hits) else []


def block(hits: Sequence[helpdocs.Hit]) -> str | None:
    """The passages as one bounded block of data for the model, or None."""
    if not hits:
        return None
    parts = []
    for hit in hits[:MAX_PASSAGES]:
        body = hit.text.strip()
        if len(body) > MAX_PASSAGE_CHARS:
            body = body[:MAX_PASSAGE_CHARS].rstrip() + " …"
        parts.append(f"[{hit.path} — {hit.heading}]\n{body}")
    note = (
        "Vilna help that may answer the question above. Use it if it does; "
        "say so plainly if it does not."
    )
    return helpdocs.wrap_data(note + "\n\n" + "\n\n".join(parts), source="vilna_help")


def for_message(
    text: str,
    lang: str | None = None,
    chunks: Sequence[helpdocs.Chunk] | None = None,
) -> str | None:
    """The block to add after the person's message, or None."""
    return block(passages(text, lang, chunks))
