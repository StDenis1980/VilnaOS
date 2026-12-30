# SPDX-License-Identifier: GPL-3.0-or-later
"""Say when Gloxi did not read or write the whole of something (#1063).

The local model reads 4096 tokens at once. A long result of a function is cut
before the model gets it, and an answer that no longer fits stops in the middle
of a word (measured in Ukrainian on the reference laptop). Neither was shown, so
the person could take a part for the whole. The words are fixed and Gloxi's own:
the model cannot be asked to report what it did not see.
"""

from __future__ import annotations

# (only the beginning was read, the answer was cut off)
_NOTES = {
    "en": (
        "Note: the text the program returned is too long, so I read only its beginning.",
        "Note: my answer was cut off, it did not fit. Ask about a smaller part.",
    ),
    "uk": (
        "Зауважте: текст від програми задовгий, тому прочитано лише його початок.",
        "Зауважте: відповідь обірвано, вона не вмістилася. Запитайте про меншу частину.",
    ),
    "es": (
        "Nota: el texto que devolvió el programa es demasiado largo, solo he leído el principio.",
        "Nota: mi respuesta se ha cortado, no cabía. Pregunta por una parte más pequeña.",
    ),
    "pl": (
        "Uwaga: tekst z programu jest za długi, więc przeczytany został tylko jego początek.",
        "Uwaga: odpowiedź została ucięta, nie zmieściła się. Zapytaj o mniejszą część.",
    ),
    "de": (
        "Hinweis: Der Text des Programms ist zu lang, ich habe nur den Anfang gelesen.",
        "Hinweis: Meine Antwort wurde abgeschnitten, sie passte nicht. Fragen Sie nach einem "
        "kleineren Teil.",
    ),
    "fr": (
        "Remarque : le texte renvoyé par le programme est trop long, je n'en ai lu que le début.",
        "Remarque : ma réponse a été coupée, elle ne tenait pas. Demandez une partie plus courte.",
    ),
    "it": (
        "Nota: il testo restituito dal programma è troppo lungo, ne ho letto solo l'inizio.",
        "Nota: la mia risposta è stata troncata, non ci stava. Chiedi una parte più piccola.",
    ),
    "ro": (
        "Notă: textul primit de la program este prea lung, am citit doar începutul.",
        "Notă: răspunsul meu a fost tăiat, nu a încăput. Întreabă despre o parte mai mică.",
    ),
    "cs": (
        "Poznámka: text od programu je příliš dlouhý, takže byl přečten jen jeho začátek.",
        "Poznámka: moje odpověď byla useknuta, nevešla se. Zeptejte se na menší část.",
    ),
    "lt": (
        "Pastaba: programos grąžintas tekstas per ilgas, perskaičiau tik jo pradžią.",
        "Pastaba: mano atsakymas nutrūko, jis netilpo. Paklauskite apie mažesnę dalį.",
    ),
    "ca": (
        "Nota: el text que ha retornat el programa és massa llarg, només n'he llegit el principi.",
        "Nota: la meva resposta s'ha tallat, no hi cabia. Pregunta per una part més petita.",
    ),
    "gl": (
        "Nota: o texto que devolveu o programa é demasiado longo, só lin o comezo.",
        "Nota: a miña resposta cortouse, non cabía. Pregunta por unha parte máis pequena.",
    ),
    "eu": (
        "Oharra: programak itzulitako testua luzeegia da, hasiera baino ez dut irakurri.",
        "Oharra: nire erantzuna moztu egin da, ez zen sartzen. Galdetu zati txikiago bati buruz.",
    ),
    "pt": (
        "Nota: o texto devolvido pelo programa é demasiado longo, li apenas o início.",
        "Nota: a minha resposta foi cortada, não cabia. Pergunte sobre uma parte mais pequena.",
    ),
}


def _words(lang: str) -> tuple[str, str]:
    return _NOTES.get(lang) or _NOTES.get(lang.split("@")[0].split("_")[0], _NOTES["en"])


def notes(lang: str, *, read_part: bool, cut_off: bool) -> str:
    """The lines to add under an answer, or an empty string."""
    part, cut = _words(lang)
    return "\n".join(w for w, wanted in ((part, read_part), (cut, cut_off)) if wanted)
