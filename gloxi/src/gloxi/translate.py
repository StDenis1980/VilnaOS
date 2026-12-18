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

# The same help for the other languages, from the words of the levels and kinds
# of weather (found with the bench of 6.12.2026: Qwen3 4B turned "orange" into
# "amarilla" in Spanish and "moderate rain" into "light rain" in four languages).
# Words and place names were written for this and are not yet reviewed by
# native speakers (ADR 0009); a wrong word here shows in the bench, not in code.
_WORD_KEYS = (
    "moderate",
    "heavy or severe",
    "extreme",
    "rain",
    "thunderstorm",
    "wind",
    "snow",
    "fog",
    "hail",
    "heat",
    "coast or litoral",
    "interior",
    "Yellow",
    "Orange",
    "Red",
    "warning",
)
_WORDS = {
    "es": (
        "moderado",
        "fuerte",
        "extremo",
        "lluvia",
        "tormenta",
        "viento",
        "nieve",
        "niebla",
        "granizo",
        "calor",
        "litoral",
        "interior",
        "amarillo",
        "naranja",
        "rojo",
        "aviso",
    ),
    "pl": (
        "umiarkowany",
        "silny",
        "ekstremalny",
        "deszcz",
        "burza",
        "wiatr",
        "śnieg",
        "mgła",
        "grad",
        "upał",
        "wybrzeże",
        "obszary śródlądowe",
        "żółty",
        "pomarańczowy",
        "czerwony",
        "ostrzeżenie",
    ),
    "de": (
        "mäßig",
        "stark",
        "extrem",
        "Regen",
        "Gewitter",
        "Wind",
        "Schnee",
        "Nebel",
        "Hagel",
        "Hitze",
        "Küste",
        "Binnenland",
        "Gelb",
        "Orange",
        "Rot",
        "Warnung",
    ),
    "fr": (
        "modéré",
        "fort",
        "extrême",
        "pluie",
        "orage",
        "vent",
        "neige",
        "brouillard",
        "grêle",
        "chaleur",
        "littoral",
        "intérieur",
        "jaune",
        "orange",
        "rouge",
        "avertissement",
    ),
    "it": (
        "moderato",
        "forte",
        "estremo",
        "pioggia",
        "temporale",
        "vento",
        "neve",
        "nebbia",
        "grandine",
        "caldo",
        "costa",
        "entroterra",
        "giallo",
        "arancione",
        "rosso",
        "avviso",
    ),
    "ro": (
        "moderat",
        "puternic",
        "extrem",
        "ploaie",
        "furtună",
        "vânt",
        "ninsoare",
        "ceață",
        "grindină",
        "caniculă",
        "litoral",
        "interior",
        "galben",
        "portocaliu",
        "roșu",
        "avertizare",
    ),
    "cs": (
        "mírný",
        "silný",
        "extrémní",
        "déšť",
        "bouřka",
        "vítr",
        "sníh",
        "mlha",
        "krupobití",
        "horko",
        "pobřeží",
        "vnitrozemí",
        "žlutý",
        "oranžový",
        "červený",
        "výstraha",
    ),
    "lt": (
        "vidutinis",
        "stiprus",
        "ekstremalus",
        "lietus",
        "perkūnija",
        "vėjas",
        "sniegas",
        "rūkas",
        "kruša",
        "karštis",
        "pakrantė",
        "žemyninė dalis",
        "geltonas",
        "oranžinis",
        "raudonas",
        "įspėjimas",
    ),
    "ca": (
        "moderat",
        "fort",
        "extrem",
        "pluja",
        "tempesta",
        "vent",
        "neu",
        "boira",
        "calabruix",
        "calor",
        "litoral",
        "interior",
        "groc",
        "taronja",
        "vermell",
        "avís",
    ),
    "ca@valencia": (
        "moderat",
        "fort",
        "extrem",
        "pluja",
        "tempesta",
        "vent",
        "neu",
        "boira",
        "calabruix",
        "calor",
        "litoral",
        "interior",
        "groc",
        "taronja",
        "vermell",
        "avís",
    ),
    "gl": (
        "moderado",
        "forte",
        "extremo",
        "chuvia",
        "treboada",
        "vento",
        "neve",
        "néboa",
        "sarabia",
        "calor",
        "litoral",
        "interior",
        "amarelo",
        "laranxa",
        "vermello",
        "aviso",
    ),
    "eu": (
        "moderatu",
        "indartsu",
        "muturreko",
        "euri",
        "trumoi-ekaitz",
        "haize",
        "elur",
        "lainoa",
        "txingor",
        "bero",
        "kosta",
        "barnealde",
        "horia",
        "laranja",
        "gorria",
        "abisu",
    ),
    "pt": (
        "moderado",
        "forte",
        "extremo",
        "chuva",
        "trovoada",
        "vento",
        "neve",
        "nevoeiro",
        "granizo",
        "calor",
        "litoral",
        "interior",
        "amarelo",
        "laranja",
        "vermelho",
        "aviso",
    ),
}
# Spanish places with their established form; a place without one stays as it is.
_PLACES = {
    "pl": "Valencia = Walencja, Murcia = Murcja",
    "fr": "Valencia = Valence, Murcia = Murcie",
    "cs": "Valencia = Valencie, Murcia = Murcie",
    "lt": "Valencia = Valensija, Castellón = Kasteljonas, Alicante = Alikantė, Murcia = Mursija",
    "ca": "Valencia = València, Castellón = Castelló, Alicante = Alacant, Murcia = Múrcia",
    "ca@valencia": "Valencia = València, Castellón = Castelló, Alicante = Alacant, Murcia = Múrcia",
    "gl": "Alicante = Alacant, Castellón = Castelló",
    "eu": "Valencia = Valentzia, Alicante = Alacant, Murcia = Murtzia",
    "pt": "Valencia = Valência, Murcia = Múrcia",
}


def _glossary(language: str) -> str:
    words = ", ".join(f"{k} = {v}" for k, v in zip(_WORD_KEYS, _WORDS[language], strict=True))
    places = _PLACES.get(language, "")
    return (
        f"Use these words for the levels and the kinds of weather: {words}. "
        + (f"Place names: {places}. " if places else "Keep Spanish place names as they are. ")
        + "Translate every word of the text, but never add a sentence that is not in it."
    )


for _language in _WORDS:
    GLOSSARY.setdefault(_language, _glossary(_language))

# A warning's headline is a line or two; a whole description is a paragraph.
MAX_TEXT = 4000

_THINK = re.compile(r"<think>.*?</think>", re.S)


def translator_client(client: ChatClient) -> ChatClient:
    """A client of the same local server that leaves the conversation's slot alone."""
    return ChatClient(dataclasses.replace(client.endpoint, slot=None))


# What the chat model is told the text is. Weather warnings were the first user; a document
# of Tinta Texto is another (gloxi.document_flow).
WARNING_SUBJECT = "an official weather warning"
DOCUMENT_SUBJECT = "a paragraph of a document"


def translate(client: ChatClient, text: str, language: str, subject: str = WARNING_SUBJECT) -> str:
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
                f"Translate the user's text into {name}. It is {subject}. "
                "Reply with the translation only: no notes, no quotes, no "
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
