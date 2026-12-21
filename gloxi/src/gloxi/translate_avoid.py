# SPDX-License-Identifier: GPL-3.0-or-later
"""Words the translation model must not use for a word of the source (MADLAD-400).

The model reads no instructions, so a glossary cannot steer it. Measured on the bench
of 20.12.2026 (KLX), it turns "moderate rain" into "light rain" in four languages and
reads "Interior of Castellón" as a room or a town centre in four more. A word that
means something else in this very place is forbidden to the decoder (``suppress_sequences``
of CTranslate2) for the sentences that have the source word, and only for them: "weak"
stays a good word elsewhere. The other word the model then picks is its own next best.

The lists were written for this and are not reviewed by native speakers (ADR 0009);
a form that is missing only means the model may still use it.
"""

from __future__ import annotations

import re
from collections.abc import Callable

# source word -> language -> words (lower case; the capital form is added) that are wrong for it
AVOID: tuple[tuple[re.Pattern[str], dict[str, tuple[str, ...]]], ...] = (
    (
        re.compile(r"\bmoderate\b", re.I),
        {
            # "light", "weak" for "moderate"
            "ro": (
                "uşoară", "uşoare", "uşor", "ușoară", "ușoare", "ușor", "slabă", "slabe", "slab",
            ),
            "cs": ("slabý", "slabé", "slabého", "slabém", "slabým", "slabá", "slabou", "slabě"),
            "eu": ("arin", "arina", "arinaren", "arinak", "arinen"),
            "pt": ("fraca", "fraco", "fracas", "fracos", "leve", "leves", "ligeira", "ligeiro"),
        },
    ),
    (
        re.compile(r"\binterior\b", re.I),
        {
            # the inside of a room or the centre of a town for "inland"
            "uk": (
                "інтер'єр", "інтер'єру", "інтер’єр", "інтер’єру", "інтерʼєр", "інтерʼєру",
            ),
            "de": ("innenstadt", "innenraum", "innenräume", "innenstädte", "zentrum"),
            "cs": ("interiér", "interiéru"),
            "lt": ("centras", "centre", "centro", "interjeras", "interjero"),
        },
    ),
)  # fmt: skip


def avoided(sentence: str, language: str) -> tuple[str, ...]:
    """The words wrong in ``language`` for this source sentence, capital forms included."""
    words: list[str] = []
    for pattern, by_language in AVOID:
        if pattern.search(sentence):
            for word in by_language.get(language, ()):
                words += [word, word[:1].upper() + word[1:]]
    return tuple(words)


def sequences(sentence: str, language: str, encode: Callable[[str], list[str]]) -> list[list[str]]:
    """``suppress_sequences`` for CTranslate2: each wrong word as its pieces."""
    return [encode(word) for word in avoided(sentence, language)]
