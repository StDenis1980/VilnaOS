# SPDX-License-Identifier: GPL-3.0-or-later
"""The model says it added a reminder, and nothing added one (#968).

On a request for a reminder with no reminder function at hand, the model
answered «Додав нагадування на понеділок» three times of three (measured on the
reference laptop). The sentence is matched by fixed patterns and Gloxi says, in
fixed words, that no reminder was added. No model reads the answer.
"""

from __future__ import annotations

import re

from gloxi import answer_check

NOTE = "I have not added a reminder: nothing was saved."

_NOTES = {
    "en": NOTE,
    "uk": "Нагадування я не додав: нічого не збережено.",
    "es": "No he añadido ningún recordatorio: no se ha guardado nada.",
    "pl": "Nie dodałem przypomnienia: nic nie zostało zapisane.",
    "de": "Ich habe keine Erinnerung hinzugefügt: Es wurde nichts gespeichert.",
    "fr": "Je n'ai ajouté aucun rappel : rien n'a été enregistré.",
    "it": "Non ho aggiunto alcun promemoria: non è stato salvato nulla.",
    "ro": "Nu am adăugat niciun memento: nu s-a salvat nimic.",
    "cs": "Žádnou připomínku jsem nepřidal: nic se neuložilo.",
    "lt": "Jokio priminimo nepridėjau: niekas neišsaugota.",
    "ca": "No he afegit cap recordatori: no s'ha desat res.",
    "ca@valencia": "No he afegit cap recordatori: no s'ha guardat res.",
    "gl": "Non engadín ningún recordatorio: non se gardou nada.",
    "eu": "Ez dut gogorarazpenik gehitu: ez da ezer gorde.",
    "pt": "Não adicionei nenhum lembrete: nada foi guardado.",
}

# A reminder, or the verb of asking for one.
_ABOUT = re.compile(
    r"(?i)remind|нагад|recordatori|recu[eé]rda|recorda|przypom|erinner|rappel|promemoria"
    r"|ricorda|memento|amint|připom|primin|lembr|gogora|oroita|avisa|av[íi]same"
)

# Said as done, in the first person or as a finished fact.
_DONE = re.compile(
    r"(?i)\b(?:i(?:['’]ve|\s+have)?\s+(?:added|set|created|scheduled|saved)"
    r"|i(?:['’]ll|\s+will)\s+remind\s+you"
    r"|reminder\b[^.!?]{0,60}?\b(?:has\s+been|is|was)\s+(?:added|set|created|scheduled|saved)"
    r"|дода(?:в|ла|но)|створи(?:в|ла)|створено|встанови(?:в|ла)|встановлено|нагадаю"
    r"|he\s+(?:añadido|creado|puesto|programado)|añadí|creé|(?:ha\s+sido\s+)?añadido\s+el"
    r"|doda(?:łem|łam|no)|ustawi(?:łem|łam|ono)|utworzy(?:łem|łam|ono)|przypomnę"
    r"|habe\b[^.!?]{0,60}?\b(?:hinzugefügt|erstellt|eingerichtet|gespeichert|angelegt)"
    r"|werde\s+(?:dich|sie)\b[^.!?]{0,40}?\berinnern"
    r"|j['’]ai\s+(?:ajouté|créé|programmé|enregistré)"
    r"|ho\s+(?:aggiunto|creato|impostato|salvato)|ti\s+ricorderò"
    r"|am\s+(?:adăugat|creat|setat|salvat)|îți\s+voi\s+aminti"
    r"|přidal(?:a)?\s+jsem|vytvořil(?:a)?\s+jsem|nastavil(?:a)?\s+jsem|připomenu"
    r"|pridėjau|sukūriau|nustačiau|primin[sš]iu"
    r"|he\s+(?:afegit|creat|programat|desat)|afegit\s+el"
    r"|engadín|engadin|creei|gardei"
    r"|gehitu\s+dut|sortu\s+dut|gogoraraziko"
    r"|adicionei|criei|guardei|vou\s+lembrar)(?!\w)"
)


def asks_about_reminder(text: str) -> bool:
    return bool(_ABOUT.search(text))


def claimed(user_text: str, answer: str) -> bool:
    """Whether ``answer`` says a reminder now exists, for a message about one."""
    if not asks_about_reminder(user_text):
        return False
    read = answer_check._as_read(answer)
    for _start, _end, body in answer_check._sentences(read):
        if body.rstrip().endswith("?") or not _ABOUT.search(body):
            continue
        found = _DONE.search(body)
        if found and not answer_check._denied(found):
            return True
    return False


def note(lang: str) -> str:
    return _NOTES.get(lang) or _NOTES.get(lang.split("@")[0].split("_")[0], NOTE)
