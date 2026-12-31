# SPDX-License-Identifier: GPL-3.0-or-later
"""Say when Gloxi did not read or write the whole of something (#1063).

The local model reads 4096 tokens at once. A long result of a function is cut
before the model gets it, and an answer that no longer fits stops in the middle
of a word (measured in Ukrainian on the reference laptop). Neither was shown, so
the person could take a part for the whole. The words are fixed and Gloxi's own:
the model cannot be asked to report what it did not see.
"""

from __future__ import annotations

# (only parts were read, the answer was cut off)
_NOTES = {
    "en": (
        "Note: the text the program returned is too long, so I read only parts of it.",
        "Note: my answer was cut off, it did not fit. Ask about a smaller part.",
    ),
    "uk": (
        "Зауважте: текст від програми задовгий, тому прочитано лише його частини.",
        "Зауважте: відповідь обірвано, вона не вмістилася. Запитайте про меншу частину.",
    ),
    "es": (
        "Nota: el texto que devolvió el programa es demasiado largo, solo he leído algunas partes.",
        "Nota: mi respuesta se ha cortado, no cabía. Pregunta por una parte más pequeña.",
    ),
    "pl": (
        "Uwaga: tekst z programu jest za długi, więc przeczytane zostały tylko jego fragmenty.",
        "Uwaga: odpowiedź została ucięta, nie zmieściła się. Zapytaj o mniejszą część.",
    ),
    "de": (
        "Hinweis: Der Text des Programms ist zu lang, ich habe nur Teile davon gelesen.",
        "Hinweis: Meine Antwort wurde abgeschnitten, sie passte nicht. Fragen Sie nach einem "
        "kleineren Teil.",
    ),
    "fr": (
        "Remarque : le texte renvoyé par le programme est trop long, "
        "je n'en ai lu que des extraits.",
        "Remarque : ma réponse a été coupée, elle ne tenait pas. Demandez une partie plus courte.",
    ),
    "it": (
        "Nota: il testo restituito dal programma è troppo lungo, ne ho letto solo alcune parti.",
        "Nota: la mia risposta è stata troncata, non ci stava. Chiedi una parte più piccola.",
    ),
    "ro": (
        "Notă: textul primit de la program este prea lung, am citit doar unele părți.",
        "Notă: răspunsul meu a fost tăiat, nu a încăput. Întreabă despre o parte mai mică.",
    ),
    "cs": (
        "Poznámka: text od programu je příliš dlouhý, takže byly přečteny jen jeho části.",
        "Poznámka: moje odpověď byla useknuta, nevešla se. Zeptejte se na menší část.",
    ),
    "lt": (
        "Pastaba: programos grąžintas tekstas per ilgas, perskaičiau tik jo dalis.",
        "Pastaba: mano atsakymas nutrūko, jis netilpo. Paklauskite apie mažesnę dalį.",
    ),
    "ca": (
        "Nota: el text que ha retornat el programa és massa llarg, "
        "només n'he llegit algunes parts.",
        "Nota: la meva resposta s'ha tallat, no hi cabia. Pregunta per una part més petita.",
    ),
    "gl": (
        "Nota: o texto que devolveu o programa é demasiado longo, só lin algunhas partes.",
        "Nota: a miña resposta cortouse, non cabía. Pregunta por unha parte máis pequena.",
    ),
    "eu": (
        "Oharra: programak itzulitako testua luzeegia da, zati batzuk baino ez ditut irakurri.",
        "Oharra: nire erantzuna moztu egin da, ez zen sartzen. Galdetu zati txikiago bati buruz.",
    ),
    "pt": (
        "Nota: o texto devolvido pelo programa é demasiado longo, li apenas algumas partes.",
        "Nota: a minha resposta foi cortada, não cabia. Pergunte sobre uma parte mais pequena.",
    ),
}


def _words(lang: str) -> tuple[str, str]:
    return _NOTES.get(lang) or _NOTES.get(lang.split("@")[0].split("_")[0], _NOTES["en"])


def notes(lang: str, *, read_part: bool, cut_off: bool) -> str:
    """The lines to add under an answer, or an empty string."""
    part, cut = _words(lang)
    return "\n".join(w for w, wanted in ((part, read_part), (cut, cut_off)) if wanted)
