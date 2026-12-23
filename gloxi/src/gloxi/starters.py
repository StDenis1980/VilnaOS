# SPDX-License-Identifier: GPL-3.0-or-later
"""The household starts of the empty panel (issue #777).

Each needs the person's own text, so its button sends nothing: it puts a
request in the input field, and the person pastes the text under it. That
text is someone's letter or bill, so the whole message goes to the model
alone: a date or "please call back" in it must not start an action of
Gloxi's own (a reminder, an event, a mail search).
"""

from __future__ import annotations

import re
from gettext import gettext as _
from pathlib import Path

from gloxi.engine import LARGE_MODEL, START_ORDER, ModelFile, models_dir, verified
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


_LETTER, _TRANSLATE, _BILL = MATERIAL_STARTERS

# Interface languages in which the local model's translation is not fit to offer
# (KLX, 22.12.2026, Qwen3 4B, into Ukrainian: "Dear sender", a lost meaning).
NO_TRANSLATE_START = ("uk",)

# The one model measured to translate into those languages (KLX, 23.12.2026).
TRANSLATES_WELL = LARGE_MODEL

# For the model, under a pasted bill. KLX, 22.12.2026: left alone it multiplied
# wrongly, blamed the bill for the difference and invented a late fee as charged.
BILL_SHORT = (
    "Gloxi itself shows the person the amount to pay and the due date under your answer. "
    "So give no amounts, dates or calculations: say in at most three short sentences "
    "only what this bill is for. Do not say that a late fee has already been charged."
)
# KLX, 22.12.2026: words dropped or swapped in a letter, a line before a translation.
_NOTES = (
    "Correct only spelling, grammar and punctuation: keep every word that is not a mistake. "
    "Reply with the corrected letter only.",
    "Reply with the translation only, with no line before or after it.",
)

# A sentence of a bill about paying late, in the languages of bill_block.
_LATE = re.compile(
    r"\bпен[яюіе]\b|штраф|late (?:payment )?fee|late payment|penalt|recargo|demora|odsetki"
    r"|mahngebühr|verzug|pénalit|majoration|penalit|delspinig|recàrrec|recárrego|recargu"
    r"|berandutza|juros|multa|úrok|penále",
    re.IGNORECASE,
)
_SENTENCE_END = re.compile(r"(?<=[.!?…])\s+(?=[^\d\s])|\n+")
_LINK = re.compile(r"://|www\.|@|\]\(|<")
_YEAR = re.compile(r"\b20\d\d\b")
BILL_AS_WRITTEN = (
    "Copy every amount and date exactly as the bill writes it. Do not add, multiply or "
    "check them, and do not say that a late fee has already been charged."
)


def offered(language: str | None, model: ModelFile | None = None) -> list[tuple[str, str]]:
    """The household starts shown in this interface language with this local model."""
    if language in NO_TRANSLATE_START and model != TRANSLATES_WELL:
        return [s for s in MATERIAL_STARTERS if s != _TRANSLATE]
    return list(MATERIAL_STARTERS)


def chosen_model(folder: Path | None = None) -> ModelFile | None:
    """The downloaded model Gloxi starts (gloxi.engine.plan), or None."""
    folder = folder or models_dir()
    return next((m for m in START_ORDER if verified(m, folder) is not None), None)


def _under(request: str, text: str) -> str | None:
    text = text.lstrip()
    return text.removeprefix(_(request)).strip() if text.startswith(_(request)) else None


def pasted_bill(text: str) -> str | None:
    """What is pasted under the bill request, or None for any other message."""
    return _under(_BILL[1], text)


def pasted_letter(text: str) -> str | None:
    """What is pasted under the letter request, or None for any other message."""
    return _under(_LETTER[1], text)


def note_for(text: str) -> str:
    """What the model is also told under a pasted letter or document."""
    text = text.lstrip()
    for (_label, request), note in zip(MATERIAL_STARTERS, _NOTES, strict=False):
        if text.startswith(_(request)):
            return note
    return ""


def late_fee(bill: str) -> list[str]:
    """The sentences of the bill about paying late, as written.

    Someone else's text in Gloxi's own answer: only short plain ones, no links or addresses.
    """
    return [
        s
        for s in map(str.strip, _SENTENCE_END.split(bill))
        if _LATE.search(s) and len(s) <= 200 and not _LINK.search(s)
    ]


def without_figures(answer: str) -> str:
    """The model's words about a bill, less every sentence with a figure or on a late fee.

    Sums and dates are the program's to show. A year alone stays ("for November 2026").
    """
    kept = [
        s.strip()
        for s in _SENTENCE_END.split(answer)
        if not re.search(r"\d", _YEAR.sub("", s)) and not _LATE.search(s)
    ]
    return " ".join(s for s in kept if s)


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
