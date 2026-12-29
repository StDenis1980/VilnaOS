# SPDX-License-Identifier: GPL-3.0-or-later
"""After a program opened a document, say that its text is still to be read (#1051).

``open_document`` of Tinta Texto answers without the text, and the local model
then often told the person the file was open and nothing of what is in it
(measured on the reference laptop: English 2 of 3, Spanish 3 of 3). The note
names the reading function, only when the model is offered it.
"""

from __future__ import annotations

from collections.abc import Collection

_OPEN, _READ = "open_document", "get_text"


def note(function: str, offered: Collection[str]) -> str | None:
    """What to add to the result of ``function``, or None."""
    if not function.endswith(_OPEN):
        return None
    reader = function.removesuffix(_OPEN) + _READ
    if reader not in offered:
        return None
    return (
        "The document is open, but this result does not have its text. If the person asks "
        f"what is in it, call {reader} now, before you answer; do not guess from the name."
    )
