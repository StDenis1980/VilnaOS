# SPDX-License-Identifier: GPL-3.0-or-later
"""The words and sentences of the "mute the sound" recipe of ``gloxi.secretary``.

In the agent bench (29-30.12.2026, ``mute/lt``) the model repeated the request
in 6 runs of 13 and did not mute (#1059). So Gloxi makes the call itself.

Only a message that is nothing but the request is taken: "turn off event
sounds", "mute the notifications" or "do not mute" stay with the model.
"""

from __future__ import annotations

import re

_PHRASES: dict[str, str] = {
    "uk": r"(?:вимкни|вимкніть) (?:(?:увесь|весь) )?звук",
    "en": r"mute(?: the)?(?: sound| volume| audio)?|turn(?: the)? sound off"
    r"|turn off(?: the)? (?:sound|audio)",
    "es": r"silencia|(?:silencia|quita|apaga)(?: el)? (?:sonido|audio)",
    "pl": r"wycisz(?: dźwięk)?|wyłącz dźwięk",
    "de": r"(?:schalte?|stell(?:e)?) (?:den )?ton (?:stumm|aus|ab)|ton (?:aus|stumm)"
    r"|stummschalten",
    "fr": r"coupe[zr]? le son",
    "it": r"(?:disattiva|togli|silenzia) l'audio|silenzia",
    "ro": r"(?:oprește|dezactivează) sunetul",
    "cs": r"(?:ztlum|ztlumte|vypni|vypněte) zvuk",
    "lt": r"(?:išjunk|išjunkite|nutildyk|nutildykite) garsą|nutildyk",
    "ca": r"(?:silencia|treu|apaga|desactiva) el so",
    "gl": r"(?:silencia|apaga|quita) o son",
    "eu": r"(?:isildu|itzali) soinua",
    "pt": r"(?:silencia|silencie|desativa|desative|desliga|desligue) o som",
}
_PLEASE = (
    r"(?:будь ласка|please|por favor|proszę|bitte|s'il te plaît|s'il vous plaît|per favore"
    r"|te rog|prosím|prašau|si us plau|mesedez)"
)
_REQUEST = {
    lang: re.compile(rf"(?:{_PLEASE},? )?(?:{phrase})(?:,? {_PLEASE})?")
    for lang, phrase in _PHRASES.items()
}

SAY: dict[str, dict[str, str]] = {
    lang: {"muted": sentence}
    for lang, sentence in {
        "uk": "Звук вимкнено.",
        "en": "The sound is muted.",
        "es": "El sonido está silenciado.",
        "pl": "Dźwięk jest wyciszony.",
        "de": "Der Ton ist stumm.",
        "fr": "Le son est coupé.",
        "it": "L'audio è disattivato.",
        "ro": "Sunetul este oprit.",
        "cs": "Zvuk je ztlumený.",
        "lt": "Garsas išjungtas.",
        "ca": "El so està silenciat.",
        "gl": "O son está silenciado.",
        "eu": "Soinua isilduta dago.",
        "pt": "O som está desativado.",
    }.items()
}
SAY["ca@valencia"] = SAY["ca"]


def language(text: str) -> str | None:
    """The language of a request to mute the sound; None for any other message."""
    said = " ".join(text.replace("’", "'").lower().split()).strip(" .!")
    return next((lang for lang, rx in _REQUEST.items() if rx.fullmatch(said)), None)
