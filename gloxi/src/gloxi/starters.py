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


_TRANSLATE, _BILL = MATERIAL_STARTERS[1], MATERIAL_STARTERS[2]

# Interface languages in which the local model's translation is not fit to offer
# (KLX, 22.12.2026, Qwen3 4B, into Ukrainian: "Dear sender", a lost meaning).
NO_TRANSLATE_START = ("uk",)

# For the model, under a pasted bill. KLX, 22.12.2026: left alone it multiplied
# wrongly, blamed the bill for the difference and invented a late fee as charged.
BILL_SHORT = (
    "Gloxi itself shows the person the amount to pay and the due date under your answer. "
    "So give no amounts, dates or calculations: say in at most three short sentences "
    "only what this bill is for. Do not say that a late fee has already been charged."
)
BILL_AS_WRITTEN = (
    "Copy every amount and date exactly as the bill writes it. Do not add, multiply or "
    "check them, and do not say that a late fee has already been charged."
)


def offered(language: str | None) -> list[tuple[str, str]]:
    """The household starts shown in this interface language."""
    if language in NO_TRANSLATE_START:
        return [s for s in MATERIAL_STARTERS if s != _TRANSLATE]
    return list(MATERIAL_STARTERS)


def pasted_bill(text: str) -> str | None:
    """What is pasted under the bill request, or None for any other message."""
    request = _(_BILL[1])
    text = text.lstrip()
    return text.removeprefix(request).strip() if text.startswith(request) else None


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
