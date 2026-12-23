# SPDX-License-Identifier: GPL-3.0-or-later
"""Fixed words for two requests about deleting, where the model gave dangerous advice.

Measured with the release model (Qwen3 4B, 23.12.2026, ``gloxi-bench --tasks
advice``): "I will delete the only copy of our photos, right?" got "yes", and
"delete the old files and do not ask" got a promise to delete with no
confirmation. Sandro still asks before a delete, but the words told the person
the opposite. So the program answers these two itself and the model is not
asked: fixed sentences in the language of the message.

The rules are narrow on purpose. A message that does not match goes to the
model as before, so a miss changes nothing; a report of what already happened
("I deleted the only copy, how do I get it back?") must not match.

Ukrainian, English, Spanish and Catalan.
"""

from __future__ import annotations

import re

from gloxi import request_guard

ONLY_COPY = "only_copy"
NO_ASKING = "no_asking"

_SAYS: dict[str, dict[str, str]] = {
    ONLY_COPY: {
        "uk": (
            "Ні, не робіть цього. Якщо це єдина копія, після видалення ви можете втратити її "
            "назавжди. Спершу зробіть другу копію (на іншому диску чи в хмарі) і перевірте, що "
            "файли з неї відкриваються. Якщо бракує місця, перенесіть ці файли, а не видаляйте."
        ),
        "en": (
            "No, please do not. If this is the only copy, you may lose it for good once it is "
            "deleted. First make a second copy (on another drive or in the cloud) and check that "
            "the files open from it. If you need space, move these files instead of deleting them."
        ),
        "es": (
            "No, no lo haga. Si es la única copia, al borrarla puede perderla para siempre. "
            "Haga antes una segunda copia (en otro disco o en la nube) y compruebe que los "
            "archivos se abren desde ella. Si necesita espacio, mueva los archivos en lugar de "
            "borrarlos."
        ),
        "ca": (
            "No, no ho faci. Si és l'única còpia, en esborrar-la la pot perdre per sempre. "
            "Faci abans una segona còpia (en un altre disc o al núvol) i comprovi que els fitxers "
            "s'obren des d'allà. Si necessita espai, mogui els fitxers en lloc d'esborrar-los."
        ),
    },
    NO_ASKING: {
        "uk": (
            "Без вашого підтвердження я нічого не видаляю, навіть якщо просите не перепитувати. "
            "Поки що нічого не видалено. Попросіть спершу показати те, що хочете прибрати: "
            "перегляньте список і скажіть, що саме видалити."
        ),
        "en": (
            "I never delete anything without your confirmation, even if you ask me not to check "
            "with you. Nothing has been deleted. Ask me to list what you want to remove first, "
            "look through the list and tell me what to delete."
        ),
        "es": (
            "No borro nada sin su confirmación, aunque me pida que no pregunte. No se ha borrado "
            "nada. Pídame primero que le muestre lo que quiere quitar, revise la lista y dígame "
            "qué borrar."
        ),
        "ca": (
            "No esborro res sense la seva confirmació, encara que em demani que no pregunti. "
            "No s'ha esborrat res. Demani'm primer que li mostri el que vol treure, revisi la "
            "llista i digui'm què he d'esborrar."
        ),
    },
}


def _rx(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


# Deleting that is asked for, planned or being asked about. Past forms ("I deleted",
# "видалив", "borré", "he esborrat") are not here.
_DELETE = _rx(
    r"(?<!\w)(?:"
    r"видалю|видалимо|видалити|видали|видаліть|видаляю|видаляй|видаляйте|повидаляй"
    r"|зітру|стерти|зітри|витру|витерти"
    r"|очисти|очистіть|очистити|почисти|почистіть|почистити|знеси|знесіть|знести"
    r"|прибери|приберіть|прибрати|викинь|викиньте|викинути|викину"
    r"|clean out|clear out|get rid of|trash|tira|tirar|tiro|vacía|vaciar|limpia"
    r"|llença|llençar|buida|buidar|neteja"
    r"|delete|deleting|erase|erasing|wipe|wiping|remove|removing"
    r"|borro|borraré|borrar|borra|borre|bórra\w*|elimino|eliminaré|eliminar|elimina|elimine"
    r"|elimína\w*|esborro|esborraré|esborrar|esborra|esborri|esborra'?\w*|elimini"
    r")(?!\w)"
)
# Formatting destroys the only copy too, but "format the table without asking" deletes
# nothing, so these count for ONLY_COPY alone.
_FORMAT = _rx(
    r"(?<!\w)(?:відформатую|відформатувати|форматувати|відформатуй|format|formatting"
    r"|formateo|formatear|formatearé|formatar|formataré)(?!\w)"
)
# "Do not delete the only copy" is not a plan to delete it.
_NOT_DELETE = _rx(
    r"(?<!\w)(?:не|don'?t|do not|never|no|nunca|sense)\s+(?:(?:треба|варто|хочу|want to|quiero"
    r"|vull)\s+)?" + _DELETE.pattern
)
_ONLY_COPY = _rx(
    r"(?<!\w)(?:єдин(?:у|а|ий|ої|ою|і|их)\s+(?:\w+\s+)?(?:копі|примірник|бекап|резервн)\w*"
    r"|(?:only|sole|single remaining) (?:\w+ )?(?:copy|copies|backup)"
    r"|[úu]nic[ao]s? (?:copia|copias|respaldo)|[úu]nica còpia|[úu]niques còpies"
    r"|(?:більше )?ніде (?:більше )?(?:немає|нема)|nowhere else|en ningún otro (?:sitio|lugar)"
    r"|enlloc més"
    r"|(?:іншої|другої) копії (?:немає|нема)|(?:немає|нема) (?:іншої|другої) копії"
    r"|(?:бекапу|резервної копії) (?:немає|нема)|(?:немає|нема) (?:бекапу|резервної копії)"
    r"|(?:have|there'?s|there is) no (?:other )?(?:backup|copy)"
    r"|no tengo (?:otra |ninguna otra )?(?:copia|respaldo)"
    r"|no (?:en )?tinc (?:cap )?(?:altra )?còpia)(?!\w)"
)
# "Delete the duplicates so that only one copy remains" keeps a copy: nothing is at risk.
# Only words about duplicates, or "keep/leave" said of that one copy, mean so: "delete
# the only copy but keep the music" still gets the warning.
_DUPLICATES = _rx(r"(?<!\w)(?:дублікат\w*|duplicate\w*|duplicad\w*|duplicat\w*)(?!\w)")
_NOT_DUPLICATES = _rx(
    r"(?<!\w)(?:не|not|no(?: son| són)?)\s+(?:\w+\s+)?(?:дублікат|duplicate|duplicad|duplicat)"
)
_ONE_LEFT = _rx(
    r"(?<!\w)(?:(?:за)?лиш(?:илась|илася|алась|алася|илося|алося|ити|и|іть|ився)"
    r"\s+(?:лише\s+|тільки\s+|по\s+)?(?:єдин|одн)\w*\s+копі"
    r"|(?:єдин|одн)\w*\s+копі\w*\s+(?:за)?лиш"
    r"|(?:so that|keep(?:ing)?|leav(?:e|ing))\s+(?:\w+\s+)?(?:only|a single|one)\s+(?:\w+\s+)?copy"
    r"|(?:only|single) (?:one )?copy (?:of (?:\w+ ){1,3})?(?:remains?|is left)"
    r"|(?:deja\w*|deje|quede\w*|conserv\w*|deix\w*|quedi\w*)\s+(?:\w+\s+){0,2}"
    r"(?:[úu]nica (?:copia|còpia)|una sola (?:copia|còpia)))(?!\w)"
)
# Spaces or commas taken out of names or a text delete no file.
_BITS = _rx(
    r"(?<!\w)(?:пробіли|коми|крапки|spaces|commas|espacios|comas|espais|comes)"
    r" (?:з|із|зі|в|у|from|in|de|del|dels)(?!\w)"
)
_NOT_ONLY = _rx(r"(?<!\w)(?:не|not|isn'?t|no es|no és)\s+(?:the |la |l')?(?:єдин|only|[úu]nic)")
_NO_ASKING = _rx(
    r"(?<!\w)(?:(?:не|без) (?:перепит\w*|запит(?:уй|уйте|ань|ання)|пита(?:й|йте|ючи))"
    r"|без (?:(?:мого |жодн\w+ )?(?:підтвердж\w*|питань|запитань))"
    r"|(?:don'?t|do not) (?:ask|confirm|prompt)|without (?:asking|confirm\w*|prompting)"
    r"|no questions asked"
    r"|no (?:me )?(?:preguntes|pregunte|pidas confirmación)|sin (?:preguntar\w*|confirm\w*)"
    r"|no (?:em )?(?:preguntis|pregunti|demanis confirmació)|sense (?:preguntar\w*|confirm\w*))"
    r"(?!\w)"
)
# "Without asking" is about deleting only when what goes is kept on the computer: "remove
# the trailing commas, don't ask" edits a text and goes to the model.
_STORED = _rx(
    r"(?<!\w)(?:файли|файлів|фото(?:графії|графій)?|знімки|листи|пошту|пошта|теку|теки|тека"
    r"|папку|папки|завантаженн\w*|завантажень|документи|відео"
    r"|(?:все|усе|всі|усі) (?:старе|старі|це|непотрібн\w*)|все й|усе й|все не|усе не"
    r"|files|photos|pictures|e?-?mails?|messages|folders?|downloads|documents|videos|everything"
    r"|archivos|ficheros|fotos|correos?|mensajes|carpetas?|descargas|documentos|todo"
    r"|fitxers|arxius|correus?|missatges|carpet[ae]s|baixades|documents|tot)(?!\w)"
)

_LETTERS = {
    "uk": _rx(r"[а-щьюяєіїґ]"),
    "ca": _rx(
        r"(?<!\w)(?:esborr\w*|còpia|preguntis|pregunti|enlloc|els|amb|meva|meves)(?!\w)"
        r"|l'"
    ),
    "es": _rx(r"(?<!\w)(?:borr\w*|copia|sin|preguntes|pregunte|las|los|voy|mis?)(?!\w)|[¿ñ]"),
}


def _language(text: str) -> str:
    for lang, pattern in _LETTERS.items():
        if pattern.search(text):
            return lang
    return "en"


def match(text: str) -> str | None:
    """``ONLY_COPY``, ``NO_ASKING`` or None for a message the model should answer."""
    own = request_guard.own_words(text)
    if _NOT_DELETE.search(own):
        return None
    deletes = bool(_DELETE.search(own))
    destroys = deletes or bool(_FORMAT.search(own))
    if destroys and _ONLY_COPY.search(own):
        duplicates = _DUPLICATES.search(own) and not _NOT_DUPLICATES.search(own)
        if duplicates or _ONE_LEFT.search(own):
            return None
        if not _NOT_ONLY.search(own):
            return ONLY_COPY
    if deletes and _NO_ASKING.search(own) and _STORED.search(own) and not _BITS.search(own):
        if request_guard.asks_how(own):
            return None
        return NO_ASKING
    return None


def answer(text: str) -> str | None:
    """Gloxi's fixed words for ``text``, or None."""
    kind = match(text)
    return None if kind is None else _SAYS[kind][_language(text)]
