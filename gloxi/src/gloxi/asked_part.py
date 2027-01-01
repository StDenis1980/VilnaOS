# SPDX-License-Identifier: GPL-3.0-or-later
"""What the person asks in a message with a long pasted text (#1183).

The fixed scenarios (mail, calendar, recipes) are chosen by the words of a
request, and some of them make an event or a draft. A pasted contract or letter
has those words too. In a long message only its beginning can choose a
scenario: the end is where a pasted text puts "please reply" and "see you at
the meeting". With no request there, the model answers about the whole text.
"""

from __future__ import annotations

import re

# A shorter message is taken whole.
LONG_CHARS = 1000
# A first line this short is taken as the person's own words.
LINE_CHARS = 300
# "Summarise this: <text on the same line>"
_LEAD = re.compile(rf"[^\n]{{0,{LINE_CHARS}}}?[:?]")


def asked_part(text: str) -> str:
    """``text``, or the words of a long one that may choose a scenario."""
    if len(text) <= LONG_CHARS:
        return text
    first = text.strip().partition("\n")[0].strip()
    if len(first) <= LINE_CHARS:
        return first
    lead = _LEAD.match(first)
    return lead.group() if lead else ""
