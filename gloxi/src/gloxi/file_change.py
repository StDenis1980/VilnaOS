# SPDX-License-Identifier: GPL-3.0-or-later
"""A note for a request to change what a file says (#952).

Asked to change a date in a notes file, a small local model sometimes answered
"I will change it, please wait" and called no function. The request now says
next to the person's words that nothing has been changed.

The note goes out only when no function can write. With one, a note made the
model replace a whole notes file with one line, without reading it (measured).

The rules need both a verb that changes text and a word or name for a file, so
"change the theme" or "what is in this file" get no note.
"""

from __future__ import annotations

import re

from gloxi import lang_hint

_VERBS = (
    # uk
    "зміни|змініть|змінити|заміни|замініть|замінити|виправ|виправте|виправити|відредагуй|"
    "відредагуйте|відредагувати|допиши|допишіть|дописати|додай|додайте|додати|перепиши|"
    "перепишіть|онови|оновіть|встав|вставте|"
    # en
    "change|replace|edit|fix|add|append|update|rewrite|insert|correct|"
    # es, ca, gl, pt
    "cambia|cambie|reemplaza|sustituye|corrige|añade|agrega|actualiza|reescribe|inserta|"
    "canvia|canviï|substitueix|corregeix|afegeix|actualitza|reescriu|substitúe|corrixe|engade|"
    "muda|mude|altera|altere|substitui|substitua|edite|corrija|acrescenta|adiciona|adicione|"
    "atualiza|atualize|"
    # fr, it
    "changez|modifie|modifiez|remplace|remplacez|corrigez|ajoute|ajoutez|modifica|sostituisci|"
    "correggi|aggiungi|aggiorna|edita|"
    # de, pl, cs
    "ändere|ändern|ersetze|bearbeite|korrigiere|füge|aktualisiere|zmień|zamień|edytuj|popraw|"
    "dodaj|dopisz|zaktualizuj|změň|nahraď|uprav|oprav|přidej|dopiš|aktualizuj|"
    # ro, lt, eu
    "schimbă|înlocuiește|editează|corectează|adaugă|actualizează|modifică|pakeisk|pataisyk|"
    "redaguok|pridėk|įrašyk|atnaujink|aldatu|ordeztu|editatu|zuzendu|gehitu|eguneratu"
)
_VERB = re.compile(rf"(?<![\w.'-])(?:{_VERBS})(?![\w.'-])")
_FILE = re.compile(
    r"(?<![\w-])(?:файл\w*|files?|archivos?|ficheros?|fitxers?|ficheiros?|arquivos?|fichiers?|"
    r"datei\w*|plik\w*|soubor\w*|fișier\w*|fail(?:as|ą|o|e|ai|us|ų|uose)|fitxategi\w*)(?![\w-])"
    r"|\b[\w-]+\.(?:txt|md|csv|json|toml|ya?ml|ini|conf|cfg|sh|py|log|odt|docx?|ods|xlsx?)\b"
)

_CANNOT = (
    "(You cannot change files now, and nothing has been changed. Say that you cannot "
    "change it; do not promise to.)"
)
# A reminder, a calendar event or an app's settings that only mention files are
# not a change to a file: the note would make the model refuse them.
_ELSEWHERE = re.compile(
    r"(?<![\w-])(?:нагад\w*|поді[яюї]\w*|календар\w*|програм\w*|застосун\w*|"
    r"reminders?|remind|events?|calendar\w*|apps?|applications?|programs?|"
    r"recordatorios?|recordatoris?|recuérdame|recorda\w*|esdeveniment\w*|eventos?|aplicaci[oó]n\w*|aplicativo|"
    r"meetings?|зустріч\w*|reunión\w*|reunion\w*|reunió\w*|"
    r"rappelle\w*|événement\w*|promemoria|erinner\w*|termin|przypom\w*|wydarzeni\w*|"
    r"připom\w*|událost\w*|mementos?|eveniment\w*|primin\w*|įvyk\w*|gogora\w*)(?![\w-])"
)


# "Fix the typo in this sentence: I has a file." asks for words, not for a file.
_WORDS_ONLY = re.compile(
    r"(?<![\w-])(?:sentence|phrase|paragraph|word|речен\w*|фраз\w*|абзац\w*|слов[оіа]\w*|"
    r"oración|frase|párrafo|palabra|paraula|palavra|parola|zdani\w*|satz|"
    r"věta|větu|propoziți\w*|sakin\w*|esaldi\w*)(?![\w-])"
)


# A verb typed with a Latin i or a Ukrainian и for і, or without its accent
# ("Anade"), is still that verb. Only verbs are compared this way.
_PLAIN_VOWELS = str.maketrans("íï", "ii")
_FOLDED_VERBS = frozenset(
    verb.translate(_PLAIN_VOWELS).replace("ñ", "n") for verb in _VERBS.split("|") if len(verb) >= 4
)


def _fold(word: str) -> str:
    """``word`` with a Latin i between Cyrillic letters read as і, and no accents."""
    letters = list(word)
    for i, ch in enumerate(letters):
        if ch == "i":
            before = letters[i - 1] if i else ""
            after = letters[i + 1] if i + 1 < len(letters) else ""
            if ("\u0400" <= before <= "\u04ff") or ("\u0400" <= after <= "\u04ff"):
                letters[i] = "і"
    return "".join(letters).translate(_PLAIN_VOWELS).replace("ñ", "n")


def _one_edit_apart(word: str, verb: str) -> bool:
    """Whether ``word`` is ``verb`` with one letter swapped for another, or и for і."""
    if len(word) != len(verb):
        return False
    diff = [i for i in range(len(word)) if word[i] != verb[i]]
    if len(diff) != 1:
        return False
    i = diff[0]
    # Only the Ukrainian и/і mix-up: any other swapped vowel often makes a
    # past form or another word ("engado", "cambio", "modificó").
    return {word[i], verb[i]} == {"и", "і"}


def _transposed(word: str, verb: str) -> bool:
    """Whether ``word`` is ``verb`` with two neighbouring letters swapped: "chnage"."""
    if len(word) != len(verb) or word == verb or word in _REAL_WORDS:
        return False
    for i in range(len(word) - 1):
        if word[i] != word[i + 1] and word[:i] + word[i + 1] + word[i] + word[i + 2 :] == verb:
            return True
    return False


# Words that are a verb of the list with two letters swapped.
_REAL_WORDS = frozenset({"odpisz"})
_EXACT_VERBS = frozenset(_VERBS.split("|"))


def _near_verb(low: str) -> bool:
    """A verb of the list typed with one wrong vowel, a missing accent or a Latin i."""
    for match in _WORD.finditer(low):
        word = match.group(0)
        before = low[match.start() - 1] if match.start() else " "
        after = low[match.end()] if match.end() < len(low) else " "
        # The same boundaries as the verb list: "files.append(" or "update.log"
        # is code or a name, not a verb.
        if before in ".'-" or after in ".'-" or before.isalnum() or after.isalnum():
            continue
        folded = _fold(word)
        if folded in _FOLDED_VERBS:
            # An exact verb is decided by the verb list; a folded one ("anade",
            # "canvía", a Latin i) is this verb without its accent.
            if word not in _EXACT_VERBS:
                return True
            continue
        if len(folded) >= 5 and any(
            len(verb) == len(folded) and _one_edit_apart(folded, verb) for verb in _FOLDED_VERBS
        ):
            return True
        if len(folded) >= 5 and any(_transposed(folded, verb) for verb in _FOLDED_VERBS):
            return True
        # A soft sign typed after a Ukrainian imperative: "Зміниь".
        if folded.endswith("ь") and folded[:-1] in _FOLDED_VERBS:
            return True
    return False


_WORD = re.compile(r"[^\W\d_]+")

# Other verbs that change what a file says, when the thing changed is part of
# the text: a date, an amount, a line.
_OTHER_VERBS = re.compile(
    r"(?<![\w.'-])(?:"
    # uk
    r"встанови|встановіть|встановити|постав|поставте|поставити|видали|видаліть|видалити|"
    r"поміняй|поміняйте|поміняти|прибери|приберіть|"
    # en
    r"set|put|delete|remove|modify|"
    # es, ca
    r"pon|ponga|establece|establezca|borra|elimina|modifica|modifique|"
    r"posa|posi|estableix|esborra|elimini|modifiqui"
    r")(?![\w.'-])"
)

# Spanish and Catalan polite requests use the infinitive: "¿Puedes cambiar ...?".
# The infinitive counts only right after such an opening, so a question about
# what Gloxi can do ("¿Puede Gloxi cambiar mis archivos?") gets no note.
_INFINITIVE_REQUEST = re.compile(
    r"(?<![\w'-])(?:puedes|podrías|podrias|quiero|quisiera|necesito|me gustaría|"
    r"pots|podries|vull|voldria|necessito)\s+(?:por favor\s+|si us plau\s+)?"
    r"(?:cambiar|corregir|reemplazar|sustituir|añadir|agregar|actualizar|reescribir|editar|"
    r"modificar|canviar|corregir|substituir|afegir|actualitzar|reescriure|modificar)(?![\w'-])"
)

# "No quiero cambiar el archivo": the person does not want the change.
_NO_WANT = re.compile(r"(?<![\w'-])(?:no|ni|nunca|tampoco|mai|tampoc)(?![\w'-])")

# A note in a notes app is not a file.
_NOTE = re.compile(r"(?<![\w-])(?:нотат\w*|заміт\w*|notes?|notas?|nota)(?![\w-])")

# A document named by its kind, with no file word and no file name.
_DOCUMENT = re.compile(
    r"(?<![\w-])(?:"
    r"договір\w*|договор\w*|рахун(?:ок|к\w*)|спис(?:ок|к\w*)|документ\w*|анкет\w*|заяв\w*|"
    r"contract|invoice|list|document|form|"
    r"contrato|factura|lista|documento|formulario|solicitud|"
    r"contracte|llista|formulari|sol·licitud"
    r")(?![\w-])"
)
# What in the document is changed: a date, an amount, a line, an address.
_CONTENT = re.compile(
    r"(?<![\w-])(?:"
    r"дат\w*|сум\w*|підсум\w*|ряд(?:ок|к\w*)|адрес\w*|цін\w*|номер\w*|текст\w*|"
    r"date|amount|total|line|address|price|number|text|sum|"
    r"fecha|importe|línea|linea|dirección|direccion|precio|número|numero|"
    r"import|línia|linia|adreça|adreca|preu"
    r")(?![\w-])"
    # Catalan "data" (date), not the English or Spanish "data".
    r"|(?<![\w-])(?:la|una|aquesta|aquella)\s+data(?![\w-])"
    r"|(?<![\w-])data\s+(?:del|de|d'|al|a\s+l')(?![\w-])"
)

# The file itself is moved, renamed or removed, or its name is changed: not
# what the file says.
_MANAGE = re.compile(
    # "назви" is also the imperative "name it", so the Ukrainian noun counts
    # only as "назву" or in the plural.
    r"(?<![\w-])(?:назву|назви\s+файл\w*\s+на|ім'я|імена|name|nombre|nom)\s+(?:(?:of|del|de\s+la|de\s+l'|de|цього|the|el|la)\s+)?"
    r"(?:файл\w*|files?|archivos?|ficheros?|fitxers?)(?![\w-])"
    r"|(?<![\w-])(?:name|nombre|nom)\s+(?:of\s+)?(?:the\s+|el\s+|la\s+)?(?:file|archivo|fichero|fitxer)s?(?![\w-])"
    r"|(?<![\w-])(?:file\s*name|filename)(?![\w-])"
)

# "дата зміни файлу": the date a file was changed, a question, not a request.
_CHANGED_ON = re.compile(
    r"(?<![\w-])(?:дат\w*|date|fecha|data)\s+(?:зміни|изменения|of\s+(?:the\s+)?(?:last\s+)?change)"
)

# "Don't change the date in notes.txt": the person asks not to change it.
_DONT = re.compile(
    r"(?<![\w'-])(?:не|don't|do\s+not|never|no|nunca|mai)(?:\s+\w+){0,2}?\s+"
    r"(?:змінюй\w*|міняй\w*|виправляй\w*|чіпай\w*|change|edit|modify|alter|touch|"
    r"cambies|cambie|toques|modifiques|canviïs|canviis|toquis|modifiquis)(?![\w'-])"
)


# "application form" is a document, not an app.
_FORM = re.compile(r"(?<![\w-])application\s+form(?![\w-])")


def wants(text: str) -> bool:
    """Whether ``text`` asks to change what a file says."""
    # What follows a colon is usually the text to work on, not the request.
    low = lang_hint.prose(text).lower().split(": ", 1)[0]
    if _ELSEWHERE.search(_FORM.sub("form", low)) or _WORDS_ONLY.search(low):
        return False
    if _MANAGE.search(low) or _CHANGED_ON.search(low) or _DONT.search(low):
        return False
    named = bool(_FILE.search(low))
    document = bool(_DOCUMENT.search(low) and _CONTENT.search(low) and not _NOTE.search(low))
    if not (named or document):
        return False
    if _VERB.search(low):
        return True
    asked = _INFINITIVE_REQUEST.search(low)
    if asked and not _NO_WANT.search(low[: asked.start()]):
        return True
    if _OTHER_VERBS.search(low) and _CONTENT.search(low):
        return True
    return _near_verb(low)


def note(text: str, *, can_write: bool) -> str | None:
    """The note for a request to change a file, or None for any other message."""
    if not wants(text):
        return None
    return None if can_write else _CANNOT
