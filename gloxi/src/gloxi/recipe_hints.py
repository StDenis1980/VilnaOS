# SPDX-License-Identifier: GPL-3.0-or-later
"""Short hints for the model, taken from the rollback and backup-now recipes.

These are not new actions and they do not run the recipes themselves. The
model already sees the system and backup functions; the hint only says in
which order to call them, and that a rollback must use a snapshot value
the program returned, never one the model made up.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from gloxi.recipes import ROLLBACK, which
from gloxi.tools import SYSTEM_TOOL

BACKUP_TOOL = "org.vilna.mcp.backup"

# The line is only added when the message matches. Keep it short: it sits
# in the system prompt of that request.
ROLLBACK_HINT = (
    "To take the system back to a saved state, call {list_fn} first, then "
    "{roll_fn} with a snapshot value that {list_fn} returned, never a value "
    "you invent and never 1, 2, 3 by row."
)
BACKUP_HINT = (
    "To make a backup now, call {status_fn} first, then {run_fn}. Use only "
    "those operations; do not invent another."
)

# Words that name a backup (same idea as gloxi.recipes, kept here so this
# module does not depend on the recipes' private lists).
_BACKUP = (
    "резерв",
    "backup",
    "sicherung",
    "sauvegard",
    "zapasow",
    "zaloh",
    "atsargin",
    "seguridad",
    "seguranca",
    "segurança",
    "segurtasun",
    "seguretat",
    "seguridade",
    "rezerv",
)
# A request to run one now, not to ask when the last one was.
_RUN = (
    "зроби",
    "зробити",
    "зараз",
    "запусти",
    "make",
    "run",
    "start",
    "create",
    "now",
    "haz",
    "ahora",
    "crea",
    "zrób",
    "zrob",
    "teraz",
    "uruchom",
    "mach",
    "jetzt",
    "starte",
    "erstelle",
    "fais",
    "maintenant",
    "lance",
    "crée",
    "fai",
    "adesso",
    "avvia",
    "fă",
    "acum",
    "pornește",
    "porneste",
    "udělej",
    "udelej",
    "teď",
    "ted",
    "spusť",
    "spust",
    "padaryk",
    "dabar",
    "paleisk",
    "fes",
    "fai",
    "faz",
    "ara",
    "agora",
    "egin",
    "orain",
)
_WORD = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)*", re.UNICODE)


def hint(tools: Any, text: object) -> str:
    """System-prompt lines for a matching rollback or backup-now request.

    Empty when the message matches neither, or when the needed functions
    are not listed. Never invents a function name the model cannot call.
    """
    if not isinstance(text, str) or not text.strip():
        return ""
    parts: list[str] = []
    if which(tools, text) is ROLLBACK:
        list_fn = tools.function_for(SYSTEM_TOOL, "list_snapshots")
        roll_fn = tools.function_for(SYSTEM_TOOL, "rollback")
        if list_fn and roll_fn:
            parts.append(ROLLBACK_HINT.format(list_fn=list_fn, roll_fn=roll_fn))
    if backup_now(text):
        status_fn = tools.function_for(BACKUP_TOOL, "status")
        run_fn = tools.function_for(BACKUP_TOOL, "run_now")
        if status_fn and run_fn:
            parts.append(BACKUP_HINT.format(status_fn=status_fn, run_fn=run_fn))
    return "".join(f"\n\n{p}" for p in parts)


def backup_now(text: object) -> bool:
    """True when the message asks to make a backup now, in any of the 15 languages."""
    if not isinstance(text, str) or not text.strip():
        return False
    words = _words(text)
    if not words or not _said(words, _BACKUP):
        return False
    # "When was the last backup?" has no make/run/now word, so it is out.
    return _said(words, _RUN)


def _fold(text: str) -> str:
    """Lower case without accents, so "zálohu" matches the stem "zaloh"."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _words(text: str) -> set[str]:
    return set(_WORD.findall(_fold(text)))


def _said(words: set[str], stems: tuple[str, ...]) -> bool:
    folded_stems = tuple(_fold(s) for s in stems)
    for word in words:
        for stem in folded_stems:
            if stem.endswith("$"):
                if word == stem[:-1]:
                    return True
            elif word.startswith(stem) or (stem.startswith(word) and len(word) >= 4):
                return True
    return False


__all__ = [
    "BACKUP_HINT",
    "BACKUP_TOOL",
    "ROLLBACK_HINT",
    "backup_now",
    "hint",
]
