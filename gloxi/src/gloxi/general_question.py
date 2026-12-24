# SPDX-License-Identifier: GPL-3.0-or-later
"""A comparison of things in the world is not a question about this computer.

KLX, 22.12.2026 (Qwen3 4B): "можеш порівняти dell 5290 та thinkpad x280?" was answered
"Unknown. I have no access to information about your devices." The system prompt of a chat
with functions is mostly about this computer, and a note added to the message did not help
(refused 3 times of 3 in the next run). So such a message goes with its own short system
prompt and no functions, and Gloxi adds in fixed words that the answer is from the model's
memory and not from a search.

The match is a guess by words and errs towards the usual prompt: a message about the person's own
things, files, mail, copies or a path is left as it was.
"""

from __future__ import annotations

import re

SYSTEM = (
    "You are Gloxi, a helpful assistant. Answer the question from your general knowledge, "
    "briefly, in the language of the question. Compare the things the person names. If you "
    "are not sure of a detail, say so instead of inventing it."
)

# Word beginnings of "compare" and "difference between", in the ten main languages.
_COMPARE = re.compile(
    r"\b(?:порівня|compar(?!t)|porówn|vergleich|confront|paragon|porovn|srovn|palygin"
    r"|difference between|what's better|which is better|чим відрізня|яка різниця|що краще"
    r"|diferencia entre|en qu[eé] se diferencia|qu[eé] es mejor|cuál es mejor"
    r"|różnic[aę] między|unterschied zwischen|différence entre"
    r"|differenza tra|diferența dintre|rozdíl mezi|kuo skiriasi)"
)
# The person's own things, and things Gloxi has functions for: then the usual prompt.
_OURS = re.compile(
    r"[/~\\]|\.\w{2,4}\b"
    r"|\b(?:мій|моя|моє|мої|моїх|моїми|мого|моєї|ці|цих|my|mine|these|mis?|moje|mojej|meine\w*"
    r"|mes|mon|ma|miei|mie|mio|mele|moji|mano)\b"
    r"|\b(?:файл|документ|тек[аиуо]|папк|копі|знімк|лист|пошт|поді[юї]|календар|file|folder"
    r"|document|backup|snapshot|mail|calendar|archivo|carpeta|copia|plik|folder|datei|ordner"
    r"|fichier|dossier|cartella|fișier|soubor|složk|fail|aplank)"
)

SAYS = {
    "uk": "Це з пам'яті мовної моделі, а не з пошуку: перевірте подробиці на сайті виробника.",
    "en": "This is from the model's memory, not from a search: check the details at the source.",
    "es": "Esto sale de la memoria del modelo, no de una búsqueda: comprueba los detalles.",
    "pl": "To z pamięci modelu, nie z wyszukiwania: sprawdź szczegóły u źródła.",
    "de": "Das stammt aus dem Gedächtnis des Modells, nicht aus einer Suche: bitte prüfen.",
    "fr": "Cela vient de la mémoire du modèle, pas d'une recherche : vérifiez les détails.",
    "it": "Viene dalla memoria del modello, non da una ricerca: controlla i dettagli.",
    "ro": "Din memoria modelului, nu dintr-o căutare: verificați detaliile.",
    "cs": "To je z paměti modelu, ne z vyhledávání: podrobnosti si ověřte.",
    "lt": "Tai iš modelio atminties, ne iš paieškos: patikrinkite detales.",
}  # fmt: skip


def is_comparison(text: str) -> bool:
    """The message asks to compare things that are not the person's own."""
    low = (text or "").lower().replace("’", "'")
    return len(low) <= 300 and bool(_COMPARE.search(low)) and not _OURS.search(low)


def says(lang: str | None) -> str:
    return SAYS.get(lang or "en", SAYS["en"])
