# SPDX-License-Identifier: GPL-3.0-or-later
"""Action cards: what Gloxi did through Sandro, as a card in the conversation.

A card is plain data (``ToolOutcome.card()``), so the system service gloxid
can send it to the window as JSON. This module turns it into what the
window shows; the window only draws it (styles: docs/design/style/vilna.css,
``.vilna-action-card``). Preliminary design of wave 2.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from gettext import gettext as _

from gloxi import lang_hint
from gloxi.i18n import N_
from gloxi.starters import chosen_model, offered
from gloxi.tools import operation_title

# What Keros found, by rule id (sandro.keros and sandro-core keros.rs use the
# same ids), as the person reads it. An unknown rule shows its English text.
KEROS_RULES = {
    "override": N_("It asks Gloxi to ignore its instructions."),
    "role": N_("It tries to give Gloxi a new role or new instructions."),
    "template": N_("It contains markers that imitate system messages."),
    "hidden_html": N_("It contains text hidden from people."),
    "exfil_link": N_("It contains a link that could carry your data away."),
    "invisible": N_("It contains invisible or direction-changing characters."),
    "model": N_("The check on this computer found text addressed to Gloxi."),
}

# What Keros found, by rule id (sandro.keros and sandro-core keros.rs use the
# same ids), as the person reads it. An unknown rule shows its English text.
KEROS_RULES = {
    "override": N_("It asks Gloxi to ignore its instructions."),
    "role": N_("It tries to give Gloxi a new role or new instructions."),
    "template": N_("It contains markers that imitate system messages."),
    "hidden_html": N_("It contains text hidden from people."),
    "exfil_link": N_("It contains a link that could carry your data away."),
    "invisible": N_("It contains invisible or direction-changing characters."),
    "model": N_("The check on this computer found text addressed to Gloxi."),
}

STATUSES = {"done": N_("Done"), "denied": N_("Denied"), "error": N_("Failed")}
MAX_FIELD = 300  # a card is a summary; long text stays in the answer


@dataclass(frozen=True)
class CardView:
    status: str  # done | denied | error: also the CSS class
    status_label: str
    title: str
    target: str
    detail: str  # why it was denied or failed
    warnings: tuple[str, ...]  # Keros findings on the content
    files: tuple[str, ...] = ()  # found files the card offers to open (search)


def _text(value: object) -> str:
    text = value if isinstance(value, str) else ""
    return text if len(text) <= MAX_FIELD else text[: MAX_FIELD - 1] + "…"


# What Sandro says in English when it answers a call (its protocol messages); the
# card shows these in the interface language.
SANDRO_SAYS = {
    "the user said no": N_("You said no"),
    "the user did not answer in time": N_("You did not answer in time"),
    "the question could not be shown": N_("The question could not be shown"),
}


# What the files server says most often when it refuses (vilna_mcp_files.files);
# the model gets the English words, the person their own language (#1250). Where
# the server starts with the path, the card already shows it as the target.
FILES_SAYS = (
    (
        re.compile(r"^/.* was changed after you were asked about this, so nothing was written\b"),
        N_("The file was changed while you were being asked, so nothing was written."),
    ),
    (
        re.compile(r"^/.* is not (?:a file|an existing file \(use create\))$"),
        N_("There is no such file."),
    ),
    (re.compile(r"^folder /.* does not exist$"), N_("There is no such folder.")),
    (re.compile(r"^/.* already exists$"), N_("A file with this name already exists.")),
    (re.compile(r"^/.* is read-only$"), N_("This file is read-only.")),
    (
        re.compile(r"^/.* is outside the allowed folders$"),
        N_("This is outside the allowed folders."),
    ),
    (re.compile(r"^/.* is not a UTF-8 text file$"), N_("This is not a text file.")),
)


def translated(message: object) -> str | None:
    """A refusal Gloxi knows, in the interface language; None: any other words."""
    if not isinstance(message, str):
        return None
    if message in SANDRO_SAYS:
        return _(SANDRO_SAYS[message])
    for pattern, shown in FILES_SAYS:
        # In English the server's own words stay: they name the file.
        if pattern.search(message) and _(shown) != shown:
            return _(shown)
    return None


def said(message: object) -> str:
    return translated(message) or _text(message)


def _warnings(descriptions: object, rules: object) -> tuple[str, ...]:
    """Keros findings in the window's language; duplicates once, at most five."""
    texts = descriptions if isinstance(descriptions, list) else []
    ids = rules if isinstance(rules, list) else []
    out: list[str] = []
    for i, text in enumerate(texts[:20]):
        rule = ids[i] if i < len(ids) and isinstance(ids[i], str) else ""
        if rule in KEROS_RULES:
            shown = _(KEROS_RULES[rule])
        elif isinstance(text, str) and text:
            shown = _("The content {what}.").format(what=_text(text))
        else:
            continue
        if shown not in out:
            out.append(shown)
    return tuple(out[:5])


def _files(value: object) -> tuple[str, ...]:
    """Absolute paths only, at most three; anything else is not offered."""
    items = value if isinstance(value, list) else []
    paths = [p for p in items if isinstance(p, str) and p.startswith("/") and "\x00" not in p]
    return tuple(paths[:3])


def card_view(card: object) -> CardView:
    """What to show for a card; anything malformed is shown as a failure."""
    data = card if isinstance(card, dict) else {}
    status = data.get("status")
    if status not in STATUSES:
        status = "error"
    program, operation = _text(data.get("program")), _text(data.get("operation"))
    title = f"{program}: {operation}" if program and operation else program or operation
    title = operation_title(_text(data.get("title"))) or title
    warnings = _warnings(data.get("warnings"), data.get("rules"))
    if status == "done":
        from gloxi.open_meteo_source import detail_with_credit

        detail = detail_with_credit(data)
    else:
        detail = said(data.get("message"))
    return CardView(
        status=status,
        status_label=_(STATUSES[status]),
        title=title or _("Action"),
        target=_text(data.get("target")),
        detail=detail,
        warnings=warnings,
        files=_files(data.get("files")) if status == "done" else (),
    )


# The empty panel's starts (brief 10.4): the household ones (gloxi.starters) first,
# then things Gloxi can do with its own tools, sent as they are.
STARTERS = (
    N_("What do I have today?"),
    N_("What's new in my mail?"),
    N_("Set up a VPN"),
)


def starter_prompts() -> list[tuple[str, str | None]]:
    """(button, what goes to the input field); None: the button's words are sent."""
    shown = offered(lang_hint.ui_language(os.environ), chosen_model())
    household = [(_(label), _(request)) for label, request in shown]
    return household + [(_(s), None) for s in STARTERS]
