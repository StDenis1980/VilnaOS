# SPDX-License-Identifier: GPL-3.0-or-later
"""Word-for-word excerpts of a text that does not fit the window (#1063).

The beginning of a long document often does not hold what the person asked
about. The excerpts are the beginning and the pieces that share words with the
question (or pieces from all over the text), in its order; nothing is rephrased.
Every place where something is left out is marked, the end included.
"""

from __future__ import annotations

import re

# Between two excerpts: something was left out here.
GAP = " […] "
# A piece is about this long: a sentence or a few lines.
PIECE_CHARS = 250
# Less than this is too little to take from several places: the beginning is kept.
SHORTEST_EXCERPTS = 600
# A longer text is not looked through further than this.
MAX_CHARS = 200_000
# Words are compared by their start, so that an inflected word still matches.
STEM_CHARS = 5

# The ends of lines and sentences; a function's result is JSON, where a new
# line is written as the two characters \\n.
_BREAK = re.compile(r"(?<=\\n)|(?<=\n)|(?<=[.!?;] )")
_WORD = re.compile(r"\w{3,}")


def _stems(text: str) -> set[str]:
    return {word[:STEM_CHARS] for word in _WORD.findall(text.casefold())}


def _pieces(text: str, size: int) -> list[str]:
    """``text`` in pieces of at most ``size`` characters, cut at line or sentence ends."""
    pieces: list[str] = []
    piece = ""
    for part in _BREAK.split(text):
        if piece and len(piece) + len(part) > size:
            pieces.append(piece)
            piece = ""
        piece += part
        while len(piece) > size:
            space = piece.rfind(" ", size // 2, size)
            end = space + 1 if space > 0 else size
            pieces.append(piece[:end])
            piece = piece[end:]
    if piece:
        pieces.append(piece)
    return pieces


def _beginning(text: str, keep: int) -> str:
    """The first ``keep`` characters of a longer ``text``, marked as not all of it."""
    return text[: keep - len(GAP)] + GAP if keep > len(GAP) else text[: max(0, keep)]


def excerpt(text: str, question: str, keep: int) -> str:
    """At most ``keep`` characters of ``text``, chosen for ``question``."""
    if len(text) <= keep:
        return text
    if keep < SHORTEST_EXCERPTS:
        return _beginning(text, keep)
    end_of_text = text[-MAX_CHARS // 4 :] if len(text) > MAX_CHARS else ""
    text = text[: MAX_CHARS - len(end_of_text)] + end_of_text
    pieces = _pieces(text, max(40, min(PIECE_CHARS, keep // 4)))
    stems = [_stems(piece) for piece in pieces]
    asked = _stems(question)
    # A word of the question found in few pieces says more about where to look.
    seen = {word: sum(word in found for found in stems) for word in asked}
    score = [sum(1 / seen[word] for word in asked & found) for found in stems]
    last = len(pieces) - 1
    best = sorted((i for i in range(1, last + 1) if score[i]), key=lambda i: -score[i])
    # With room to spare, or no word in common: pieces from all over the text.
    spread = []
    step = last
    while step > 1:
        step //= 2
        spread.extend(range(step, last, max(1, step * 2)))
    chosen: set[int] = set()
    used = len(GAP)  # the mark at the end
    for i in [0, *best, *spread, *range(1, last + 1)]:
        cost = len(pieces[i]) + len(GAP)
        if i not in chosen and used + cost <= keep:
            chosen.add(i)
            used += cost
    if 0 not in chosen:
        return _beginning(text, keep)
    out = ""
    before = -1
    for i in sorted(chosen):
        out += (GAP if i != before + 1 else "") + pieces[i]
        before = i
    return out if before == last else out + GAP
