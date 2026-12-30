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
    r"rappelle\w*|événement\w*|promemoria|erinner\w*|termin|przypom\w*|wydarzeni\w*|"
    r"připom\w*|událost\w*|mementos?|eveniment\w*|primin\w*|įvyk\w*|gogora\w*)(?![\w-])"
)


# "Fix the typo in this sentence: I has a file." asks for words, not for a file.
_WORDS_ONLY = re.compile(
    r"(?<![\w-])(?:sentence|phrase|paragraph|word|речен\w*|фраз\w*|абзац\w*|слов[оіа]\w*|"
    r"oración|frase|párrafo|palabra|paraula|palavra|parola|zdani\w*|satz|"
    r"věta|větu|propoziți\w*|sakin\w*|esaldi\w*)(?![\w-])"
)


def wants(text: str) -> bool:
    """Whether ``text`` asks to change what a file says."""
    # What follows a colon is usually the text to work on, not the request.
    low = lang_hint.prose(text).lower().split(": ", 1)[0]
    if _ELSEWHERE.search(low) or _WORDS_ONLY.search(low):
        return False
    return bool(_VERB.search(low) and _FILE.search(low))


def note(text: str, *, can_write: bool) -> str | None:
    """The note for a request to change a file, or None for any other message."""
    if not wants(text):
        return None
    return None if can_write else _CANNOT
