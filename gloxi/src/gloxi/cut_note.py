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


# Said instead of "did not fit" when the answer was stopped (gloxi.repeats).
_LOOPED = {
    "en": "Note: I began to repeat myself, so I stopped the answer. Try asking in other words.",
    "uk": "Зауважте: відповідь почала повторюватися, тому її зупинено. Спробуйте запитати іншими "
    "словами.",
    "es": "Nota: la respuesta empezó a repetirse y la he detenido. Prueba a preguntar de otra "
    "forma.",
    "pl": "Uwaga: odpowiedź zaczęła się powtarzać, więc została zatrzymana. Spróbuj zapytać "
    "innymi słowami.",
    "de": "Hinweis: Die Antwort begann sich zu wiederholen, deshalb habe ich sie abgebrochen. "
    "Fragen Sie mit anderen Worten.",
    "fr": "Remarque : la réponse commençait à se répéter, je l'ai arrêtée. Essayez de demander "
    "autrement.",
    "it": "Nota: la risposta cominciava a ripetersi, quindi l'ho fermata. Prova a chiedere con "
    "altre parole.",
    "ro": "Notă: răspunsul începuse să se repete, așa că l-am oprit. Încearcă să întrebi cu alte "
    "cuvinte.",
    "cs": "Poznámka: odpověď se začala opakovat, proto byla zastavena. Zkuste se zeptat jinými "
    "slovy.",
    "lt": "Pastaba: atsakymas pradėjo kartotis, todėl jį sustabdžiau. Pabandykite paklausti "
    "kitais žodžiais.",
    "ca": "Nota: la resposta començava a repetir-se i l'he aturada. Prova de preguntar-ho d'una "
    "altra manera.",
    "gl": "Nota: a resposta comezaba a repetirse e detívena. Proba a preguntar con outras "
    "palabras.",
    "eu": "Oharra: erantzuna errepikatzen hasi da, eta gelditu egin dut. Saiatu beste hitz "
    "batzuekin galdetzen.",
    "pt": "Nota: a resposta começou a repetir-se e parei-a. Tente perguntar por outras palavras.",
}


# Said when the model wrote nothing at all, so that the place is never empty.
_NO_ANSWER = {
    "en": (
        "I got no answer from the model this time. Ask again in other words, or start a new "
        "conversation."
    ),
    "uk": (
        "Цього разу модель не дала відповіді. Запитайте іншими словами або почніть нову розмову."
    ),
    "es": (
        "Esta vez el modelo no ha dado respuesta. Pregunta de otra forma o empieza una "
        "conversación nueva."
    ),
    "pl": ("Tym razem model nie dał odpowiedzi. Zapytaj innymi słowami albo zacznij nową rozmowę."),
    "de": (
        "Diesmal hat das Modell nicht geantwortet. Fragen Sie mit anderen Worten oder beginnen "
        "Sie ein neues Gespräch."
    ),
    "fr": (
        "Cette fois, le modèle n'a pas donné de réponse. Demandez autrement ou commencez une "
        "nouvelle conversation."
    ),
    "it": (
        "Questa volta il modello non ha dato risposta. Chiedi con altre parole o inizia una nuova "
        "conversazione."
    ),
    "ro": (
        "De data aceasta modelul nu a dat niciun răspuns. Întreabă cu alte cuvinte sau începe o "
        "conversație nouă."
    ),
    "cs": (
        "Tentokrát model nedal žádnou odpověď. Zeptejte se jinými slovy nebo začněte nový rozhovor."
    ),
    "lt": (
        "Šį kartą modelis nepateikė atsakymo. Paklauskite kitais žodžiais arba pradėkite naują "
        "pokalbį."
    ),
    "ca": (
        "Aquesta vegada el model no ha donat cap resposta. Pregunta-ho d'una altra manera o "
        "comença una conversa nova."
    ),
    "gl": (
        "Esta vez o modelo non deu resposta. Pregunta con outras palabras ou comeza unha conversa "
        "nova."
    ),
    "eu": (
        "Oraingo honetan modeloak ez du erantzunik eman. Galdetu beste hitz batzuekin edo hasi "
        "elkarrizketa berri bat."
    ),
    "pt": (
        "Desta vez o modelo não deu resposta. Pergunte por outras palavras ou comece uma nova "
        "conversa."
    ),
}


# The same after a change was made: asked again, it would be made twice.
_NO_ANSWER_ACTED = {
    "en": "The action was carried out, but the model gave no answer. Check the result "
    "before asking for it again.",
    "uk": "Дію виконано, але модель не дала відповіді. Перевірте результат, перш ніж "
    "просити про це знову.",
    "es": "La acción se ha realizado, pero el modelo no ha dado respuesta. Comprueba el "
    "resultado antes de volver a pedirla.",
    "pl": "Działanie wykonano, ale model nie dał odpowiedzi. Sprawdź wynik, zanim "
    "poprosisz o to ponownie.",
    "de": "Die Aktion wurde ausgeführt, aber das Modell hat nicht geantwortet. Prüfen Sie "
    "das Ergebnis, bevor Sie erneut darum bitten.",
    "fr": "L'action a été effectuée, mais le modèle n'a pas donné de réponse. Vérifiez le "
    "résultat avant de la redemander.",
    "it": "L'azione è stata eseguita, ma il modello non ha dato risposta. Controlla il "
    "risultato prima di chiederla di nuovo.",
    "ro": "Acțiunea a fost efectuată, dar modelul nu a dat niciun răspuns. Verificați "
    "rezultatul înainte de a o cere din nou.",
    "cs": "Akce byla provedena, ale model nedal žádnou odpověď. Než o ni požádáte znovu, "
    "zkontrolujte výsledek.",
    "lt": "Veiksmas atliktas, bet modelis nepateikė atsakymo. Prieš prašydami vėl, "
    "patikrinkite rezultatą.",
    "ca": "L'acció s'ha fet, però el model no ha donat cap resposta. Comproveu el resultat "
    "abans de tornar-la a demanar.",
    "gl": "A acción realizouse, pero o modelo non deu resposta. Comproba o resultado antes "
    "de pedila outra vez.",
    "eu": "Ekintza egin da, baina modeloak ez du erantzunik eman. Egiaztatu emaitza berriro "
    "eskatu aurretik.",
    "pt": "A ação foi realizada, mas o modelo não deu resposta. Verifique o resultado antes "
    "de a pedir de novo.",
}


def _of(table: dict, lang: str):
    return table.get(lang) or table.get(lang.split("@")[0].split("_")[0], table["en"])


def no_answer(lang: str | None, *, acted: bool = False) -> str:
    """What is said in place of an answer the model did not give."""
    return _of(_NO_ANSWER_ACTED if acted else _NO_ANSWER, lang or "en")


def notes(lang: str, *, read_part: bool, cut_off: bool, looped: bool = False) -> str:
    """The lines to add under an answer, or an empty string."""
    part, cut = _of(_NOTES, lang)
    if looped:
        cut = _of(_LOOPED, lang)
    return "\n".join(w for w, wanted in ((part, read_part), (cut, cut_off)) if wanted)
