# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether a message asks how or why, as opposed to asking to do something."""

from __future__ import annotations

import re

from gloxi import helpdocs

# The start of a "how", "what is" or "why" question in the 15 languages, after
# folding (no accents, lower case). Only such a question gets HELP_NOTE.
_HOWTO_START = re.compile(
    r"^\W*(?:"
    r"як|що таке|що це|чому|навіщо|"
    r"how|what is|what are|what's|why|"
    r"como|com|que es|qué es|por que|"
    r"jak|co to|co jest|dlaczego|czemu|"
    r"wie|was ist|was sind|warum|"
    r"comment|qu'est|qu est|pourquoi|"
    r"come|cos'e|cos e|che cos|perche|"
    r"cum|ce este|ce e|de ce|"
    r"co je|proc|"
    r"kaip|kas yra|kodel|"
    r"que es|per que|què és|"
    r"que e|por que|"
    r"nola|zer da|zergatik|"
    r"o que e|o que é"
    r")\b",
    re.IGNORECASE,
)


def is_howto(text: str) -> bool:
    """A question that asks how or why, as opposed to a request to do something."""
    return bool(_HOWTO_START.match(helpdocs.fold(text).strip()))


# "And how do I …?", "Gloxi, як …?": the question word comes after these.
_BEFORE = re.compile(
    r"^\W*(?:(?:а|і|and|so|y|e|i|et|und|hey|gloxi|підкажи|підкажіть|скажи|скажіть|будь ласка"
    r"|please tell me|tell me|proszę|por favor|bitte|dime|powiedz)\W+)+",
    re.IGNORECASE,
)
# "How do I …?" in the 15 languages, on folded text. Narrower than ``is_howto``: "what is in
# a.txt?" and "why …?" may need a function that acts, and so may "як тільки буде 18:00,
# нагадай" or "how about dark mode?".
_HOW = re.compile(
    r"^\W*(?!як тільки|як буде|як щодо|як на рахунок|як можна (?:швидше|скоріше)|як найшвидше"
    r"|how about|como no |jak tylko|jak naj|wie gesagt|come on\b)"
    r"(?:як|how|como|com|jak|wie|comment|come|cum|kaip|nola)\b"
)


def asks_how_to(text: str) -> bool:
    """A question that must change nothing: what answers it is words (#1074)."""
    return bool(_HOW.match(helpdocs.fold(_BEFORE.sub("", text)).strip()))
