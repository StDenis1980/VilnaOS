# SPDX-License-Identifier: GPL-3.0-or-later
"""A note for a message that names a file Gloxi cannot read (#947).

Asked what is in a file it was never shown, a small local model sometimes
describes it ("it holds notes written by ..."). When no function can read the
file, the request says so next to the person's words.
"""

from __future__ import annotations

import re

from gloxi import lang_hint

# A path with an extension: ~/Documents/notes.txt, /etc/fstab.d/x.conf, ./a.md.
# A bare name ("notes.txt") or an address (https://...) is left alone.
# A folder name may hold single spaces ("~/Робочий стіл/plan.odt"): a space is
# part of the path only when the same part goes on to a "/".
_PART = r"[\w.+-]+(?: [\w.+-]+(?=[\w.+-]*/))*"
_PATH = re.compile(rf"(?<![\w/:.])(?:~|\.{{1,2}})?/(?:{_PART}/)*[\w.+-]*\w\.[A-Za-z0-9]{{1,5}}\b")


def note(text: str) -> str | None:
    """The note for the first file path in ``text``, or None when there is none.

    Conditional on purpose: "how do I edit /etc/x.conf?" must still get help.
    """
    # Paths in pasted code or a traceback are not what the person asks about.
    found = _PATH.search(lang_hint.prose(text))
    if found is None:
        return None
    return (
        f"(You have not read {found.group()}. If asked what is in it, say that you "
        "have not read it; do not guess.)"
    )
