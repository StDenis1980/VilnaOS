# SPDX-License-Identifier: GPL-3.0-or-later
"""Which words the model changed in a pasted letter (#777).

KLX, 23.12.2026: asked to fix only mistakes, Qwen3 4B and Ministral 3 8B also
swapped right words and added new mistakes. The program compares the two texts
word by word and shows the differences, so the person sees them before sending
the letter. Punctuation is not compared.
"""

from __future__ import annotations

import difflib
import re
from gettext import gettext as _

MAX_SHOWN = 15
_WORD = re.compile(r"[^\W_]+(?:['\-][^\W_]+)*")
_APOSTROPHES = str.maketrans({"’": "'", "ʼ": "'"})


def _words(text: str) -> list[str]:
    return _WORD.findall(text.translate(_APOSTROPHES))


def block(letter: str, answer: str) -> str:
    """The lines to add under the model's corrected letter."""
    before, after = _words(letter), _words(answer)
    if not before or not after:
        return ""
    matcher = difflib.SequenceMatcher(a=before, b=after, autojunk=False)
    if matcher.ratio() < 0.5:
        return "\n\n" + _("Much of the text is different: compare it with yours.")
    changes = [
        f"«{' '.join(before[i1:i2]) or '—'}» → «{' '.join(after[j1:j2]) or '—'}»"
        for tag, i1, i2, j1, j2 in matcher.get_opcodes()
        if tag != "equal"
    ]
    if not changes:
        return "\n\n" + _("No words were changed.")
    more = ["…"] if len(changes) > MAX_SHOWN else []
    return "\n\n" + "\n".join([_("Changed words:"), *changes[:MAX_SHOWN], *more])
