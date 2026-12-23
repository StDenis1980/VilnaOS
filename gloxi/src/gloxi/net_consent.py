# SPDX-License-Identifier: GPL-3.0-or-later
"""Ask once per session before live data goes to the internet (D144, D146).

The weather program sends the name of the place and its coordinates to Open-Meteo. In the
``[network] live_data = "ask"`` mode Gloxi asks in the chat before the first such call; "yes"
is kept by ``net_permission`` until Gloxi's service ends, at most eight hours. The question is
asked and the answer read here, by fixed words, never by the model. ``tools.py`` refuses the
call without a grant, whatever led to it.
"""

from __future__ import annotations

import os
import re

from gloxi import net_prompt_texts
from gloxi.net_permission import FIRST_UID, LAST_UID, NetPermission

# The model is told this when it calls a live-data function without a grant.
NOT_ALLOWED = (
    "not run: the person has not allowed the internet yet; Gloxi asks them itself, "
    "say nothing about the result"
)

HINT = {
    "uk": "Напишіть «так», щоб дозволити, або «ні».",
    "en": "Reply “yes” to allow it, or “no”.",
    "es": "Escribe «sí» para permitirlo, o «no».",
    "pl": "Napisz „tak”, żeby zezwolić, albo „nie”.",
    "de": "Schreiben Sie „ja“, um es zu erlauben, oder „nein“.",
    "fr": "Répondez « oui » pour autoriser, ou « non ».",
    "it": "Scrivi «sì» per consentire, oppure «no».",
    "ro": "Scrieți „da” pentru a permite sau „nu”.",
    "cs": "Napište „ano“ pro povolení, nebo „ne“.",
    "lt": "Parašykite „taip“, kad leistumėte, arba „ne“.",
    "ca": "Escriu «sí» per permetre-ho, o «no».",
    "gl": "Escribe «si» para permitilo, ou «non».",
    "eu": "Idatzi «bai» baimentzeko, edo «ez».",
    "pt": "Escreva «sim» para permitir, ou «não».",
}
REFUSED = {
    "uk": "Добре, в інтернет нічого не відправляю.",
    "en": "All right, nothing goes to the internet.",
    "es": "De acuerdo, no envío nada a internet.",
    "pl": "Dobrze, nic nie wysyłam do internetu.",
    "de": "In Ordnung, nichts geht ins Internet.",
    "fr": "D'accord, rien n'est envoyé sur Internet.",
    "it": "Va bene, non invio nulla su internet.",
    "ro": "Bine, nu trimit nimic pe internet.",
    "cs": "Dobře, na internet nic neposílám.",
    "lt": "Gerai, į internetą nieko nesiunčiu.",
    "ca": "D'acord, no envio res a internet.",
    "gl": "De acordo, non envío nada a internet.",
    "eu": "Ados, ez dut ezer internetera bidaliko.",
    "pt": "Está bem, não envio nada para a internet.",
}

_YES = frozenset(("так", "yes", "y", "sí", "si", "tak", "ja", "oui", "sì", "da", "ano", "taip",
                  "bai", "sim"))  # fmt: skip
_NO = frozenset(("ні", "no", "n", "nie", "nein", "non", "nu", "ne", "ez", "não", "nao"))
# Words that may stand beside the yes or the no and change nothing.
_EXTRA = frozenset(("дозволяю", "дозволити", "дякую", "будь", "ласка", "please", "allow",
                    "thanks", "permito", "vale", "zezwalam", "bitte", "merci"))  # fmt: skip
_WORD = re.compile(r"[^\W\d_]+")


def person_permission() -> NetPermission:
    """The grant of this process, kept in memory: it ends with Gloxi's service."""
    uid = os.getuid()
    return NetPermission(uid if FIRST_UID <= uid <= LAST_UID else FIRST_UID)


def reply(text: str) -> bool | None:
    """True for a plain yes, False for a plain no, None for anything else."""
    words = _WORD.findall((text or "").lower())
    if not words or len(words) > 3:
        return None
    said = [w for w in words if w not in _EXTRA]
    if not said:
        return None
    if all(w in _YES for w in said):
        return True
    if all(w in _NO for w in said):
        return False
    return None


def _base(lang: str | None) -> str:
    code = (lang or "en").split("@")[0].split("_")[0].split("-")[0]
    return code if code in HINT else "en"


def question(scope: str, lang: str | None) -> str:
    return f"{net_prompt_texts.default().request(scope, lang or 'en')} {HINT[_base(lang)]}"


def refused(lang: str | None) -> str:
    return REFUSED[_base(lang)]
