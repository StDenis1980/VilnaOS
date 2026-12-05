# SPDX-License-Identifier: GPL-3.0-or-later
"""Short public texts translated by the local model, for other parts of Vilna.

The first user is the weather card of the Vilna Shell extension: MeteoAlarm
warnings come in the national service's languages, and Gloxi puts them into
the person's language (decision of Denys, 18.11.2026). The extension asks
gloxid (``text.translate``, docs/service-protocol.md) only when the text is
not already in that language.

Only the model on this computer translates: never the cloud and never the
router, whatever the person chose for the conversation. The request has no
system prompt of Gloxi, no functions and no history, so it is short, and it
does not take the conversation's slot.
"""

from __future__ import annotations

import dataclasses
import re

from gloxi.llm import ChatClient, ModelError

# The main languages of Vilna (ADR 0009), by their English names for the model.
LANGUAGES = {
    "uk": "Ukrainian",
    "en": "English",
    "es": "Spanish",
    "pl": "Polish",
    "de": "German",
    "fr": "French",
    "it": "Italian",
    "ro": "Romanian",
    "cs": "Czech",
    "lt": "Lithuanian",
    "ca": "Catalan",
    "ca@valencia": "Valencian (the Valencian standard of Catalan)",
    "gl": "Galician",
    "eu": "Basque",
    "pt": "European Portuguese",
}

# What the model gets wrong without help, by language (found on a real
# warning, 5.12.2026: «Moderate rain warning. Litoral norte de Valencia» came
# back as «середній дощ. Північний літорал Валентини»). MeteoAlarm uses a few
# fixed words for the levels and the kinds of weather, and the Spanish coast
# is full of place names that have an established form.
GLOSSARY = {
    "uk": (
        "Use correct standard Ukrainian, never Russian-style or surzhyk words. "
        "Moderate = помірний, heavy or severe = сильний, extreme = надзвичайний, "
        "rain = дощ, thunderstorm = гроза, wind = вітер, snow = сніг, fog = туман, "
        "hail = град, heat = спека, high temperature = висока температура, "
        "low temperature = низька температура, coastal event = небезпечні явища "
        "на узбережжі, waves = хвилі, warning = попередження, "
        "coast or litoral = узбережжя, interior = внутрішні райони, north = північ "
        "(adjective: північний), south = південь (південний), "
        "Yellow = жовте, Orange = помаранчеве, Red = червоне. "
        "Spanish place names have the Ukrainian forms: Valencia = Валенсія, "
        "Castellón = Кастельйон, Alicante = Аліканте, Murcia = Мурсія, "
        "Andalucía = Андалусія, Cataluña = Каталонія, Mallorca = Мальорка, "
        "Sagunto = Сагунто. A place name that has no Ukrainian form is "
        "transliterated, not translated word by word. For example, "
        "«Moderate rain warning. Litoral norte de Valencia» is "
        "«Попередження про помірний дощ. Північне узбережжя Валенсії»."
    ),
}

# A warning's headline is a line or two; a whole description is a paragraph.
MAX_TEXT = 4000

_THINK = re.compile(r"<think>.*?</think>", re.S)


def translator_client(client: ChatClient) -> ChatClient:
    """A client of the same local server that leaves the conversation's slot alone."""
    return ChatClient(dataclasses.replace(client.endpoint, slot=None))


def translate(client: ChatClient, text: str, language: str) -> str:
    """``text`` in ``language`` (a code from LANGUAGES); raises ModelError."""
    name = LANGUAGES.get(language)
    if name is None:
        raise ValueError(f"language must be one of {', '.join(LANGUAGES)}")
    text = text.strip()
    if not text:
        return ""
    if len(text) > MAX_TEXT:
        raise ValueError(f"text is longer than {MAX_TEXT} characters")
    messages = [
        {
            "role": "system",
            "content": (
                f"Translate the user's text into {name}. It is an official weather "
                "warning. Reply with the translation only: no notes, no quotes, no "
                "explanations. Keep numbers, units, times and dates. Give a place its "
                f"usual name in {name}. {GLOSSARY.get(language, '')}"
            ).strip(),
        },
        {"role": "user", "content": text},
    ]
    out = _THINK.sub("", client.complete(messages)).strip()
    if not out:
        raise ModelError("the model gave no translation")
    # A runaway answer is not a translation of a short text.
    return out[: MAX_TEXT * 2]
