# SPDX-License-Identifier: GPL-3.0-or-later
"""The household starts of the empty panel (issue #777).

Each needs the person's own text, so its button sends nothing: it puts a
request in the input field, and the person pastes the text under it. That
text is someone's letter or bill, so the whole message goes to the model
alone: a date or "please call back" in it must not start an action of
Gloxi's own (a reminder, an event, a mail search).
"""

from __future__ import annotations

from gettext import gettext as _

from gloxi.i18n import N_

# (the button, what it puts in the input field)
MATERIAL_STARTERS = (
    (N_("Fix my letter"), N_("Fix the mistakes in my letter. Here is its text:")),
    (N_("Translate a document"), N_("Translate this document into English. Here is its text:")),
    (
        N_("Explain this bill"),
        N_(
            "Explain this bill in simple words: what it is for, how much to pay and by "
            "when. Here is its text:"
        ),
    ),
)


def material_requests() -> list[str]:
    return [_(request) for _label, request in MATERIAL_STARTERS]


def carries_material(text: str) -> bool:
    """The message starts with one of the requests above."""
    return text.lstrip().startswith(tuple(material_requests()))


def with_material(request: str, typed: str) -> str:
    """The request, with what is already in the input field under it.

    Another of these requests already there is replaced, not stacked.
    """
    for old in material_requests():
        typed = typed.lstrip().removeprefix(old)
    return f"{request}\n{typed.strip()}"
