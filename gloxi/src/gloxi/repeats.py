# SPDX-License-Identifier: GPL-3.0-or-later
"""Notice an answer that goes round and round, while it is still being written (#1147).

The small local model sometimes repeats a sentence or a few of them until the
window is full: 5 to 8 minutes on the reference laptop (night run of
gloxi-bench, 2026-12-30). ``repeat_penalty`` does not stop it, because it looks
only at the last few words. So the end of the answer is checked as it grows: the
same passage several times in a row, to the letter, means it will not end.

Only exact copies count; the numbers of a numbered list do not. A second look
takes words said twice in a row as said once, for lines that each grow by the
same words ("of the family of the family", #1162). A passage that merely says the
same in other words is not caught.
"""

from __future__ import annotations

import re

# The same passage this many times in a row ...
MIN_COPIES = 3
# ... covering at least this much text. Short passages need many more copies.
MIN_CHARS = 600
# A run without a single letter (rules of a table, "0 0 0") may be what was asked.
MIN_CHARS_NO_LETTERS = 2000
# The longest passage looked for, and how much of the end is kept to find it.
MAX_PERIOD = 1500
TAIL = MIN_COPIES * MAX_PERIOD
# New text between two looks.
STEP = 100

_LIST_NUMBER = re.compile(r"(?m)^([ \t]*)\d{1,4}(?=[.)] )")
# Up to six words and their copies right after them, on one line.
_ECHO = re.compile(r"((?: [^ \n]{1,20}){1,6}?)\1+(?![^ \n])")
# "40 times", in the 15 languages of Vilna. Below 4 the answer is never stopped anyway.
_TIMES = re.compile(
    r"\b(?:[4-9]|[1-9]\d{1,3})[ -]?"
    r"(?:times|раз(?:и|ів)?|veces|razy|mal|fois|volte|(?:de )?ori|krát|kart(?:us|ai|ų)"
    r"|vegades|cops|aldiz|vezes)\b",
    re.IGNORECASE,
)


def asked_for(request: str) -> bool:
    """True if the person asked for the same thing many times over: let it repeat."""
    return _TIMES.search(request) is not None


def repeating(text: str, min_chars: int = MIN_CHARS, *, words_only: bool = False) -> bool:
    """True if ``text`` ends in the same passage over and over.

    ``words_only``: a passage without a single letter never counts.
    """
    plain = _LIST_NUMBER.sub(r"\1#", text[-TAIL:])
    if _period(plain, min_chars, words_only) is not None:
        return True
    less = _ECHO.sub(r"\1", plain)
    return less != plain and _period(less, min_chars, True) is not None


def trimmed(text: str) -> str:
    """``text`` with only the first copy of the passage it ends in over and over.

    For the conversation: a model that reads its own loop tends to go on with it.
    """
    plain = _LIST_NUMBER.sub(r"\1#", text)
    period = _period(plain[-TAIL:], MIN_CHARS, False)
    if period is None:
        # Lines that grow: the echoes go first, then the copies of the lines.
        less = _ECHO.sub(r"\1", plain)
        period = _period(less[-TAIL:], MIN_CHARS, True)
        if period is None:
            return text
        text, plain = _ECHO.sub(r"\1", text), less
    start = len(plain) - period
    while start and plain[start - 1] == plain[start - 1 + period]:
        start -= 1
    end = start + period
    # A list number is one "#" in ``plain``: count the digits back in.
    removed = 0
    for number in _LIST_NUMBER.finditer(text):
        if number.end(1) - removed >= end:
            break
        removed += number.end() - number.end(1) - 1
    return text[: end + removed].rstrip() + " …"


def _period(text: str, min_chars: int, words_only: bool) -> int | None:
    """The length of the passage ``text`` ends in over and over, or None."""
    size = len(text)
    for period in range(1, min(MAX_PERIOD, size // MIN_COPIES) + 1):
        need = max(min_chars, MIN_COPIES * period)
        if need > size or text[-1] != text[-1 - period]:
            continue
        # The last ``need`` characters repeat every ``period`` characters.
        if text[size - need + period :] != text[size - need : size - period]:
            continue
        if any(c.isalpha() for c in text[-period:]):
            return period
        if words_only:
            continue
        long = max(MIN_CHARS_NO_LETTERS, need)
        if long <= size and text[size - long + period :] == text[size - long : size - period]:
            return period
    return None


class Watch:
    """Feed the pieces of one answer; ``add`` says when to stop it."""

    def __init__(self, min_chars: int = MIN_CHARS, *, words_only: bool = False) -> None:
        self.min_chars = min_chars
        self.words_only = words_only
        self._tail = ""
        self._new = 0

    def add(self, piece: str) -> bool:
        self._tail = (self._tail + piece)[-TAIL:]
        self._new += len(piece)
        if self._new < STEP:
            return False
        self._new = 0
        return repeating(self._tail, self.min_chars, words_only=self.words_only)
