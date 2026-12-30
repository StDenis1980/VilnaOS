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
