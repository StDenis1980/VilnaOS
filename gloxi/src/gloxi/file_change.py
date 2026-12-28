# SPDX-License-Identifier: GPL-3.0-or-later
"""A note for a request to change what a file says (#952).

Asked to change a date in a notes file, a small local model sometimes answered
"I will change it, please wait" and called no function. The request now says
next to the person's words that nothing has been changed.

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
    r"datei\w*|plik\w*|soubor\w*|fișier\w*|fail\w?|fitxategi\w*)(?![\w-])"
    r"|\b[\w-]+\.(?:txt|md|csv|json|toml|ya?ml|ini|conf|cfg|sh|py|log|odt|docx?)\b"
)

_CANNOT = (
    "(You cannot change files now, and nothing has been changed. Say that you cannot "
    "change it; do not promise to.)"
)
_NOT_YET = (
    "(Nothing has been changed yet. Only a function call changes a file: call one, or "
    "say that you have not changed it. Do not promise to change it later.)"
)


def wants(text: str) -> bool:
    """Whether ``text`` asks to change what a file says."""
    low = lang_hint.prose(text).lower()
    return bool(_VERB.search(low) and _FILE.search(low))


def note(text: str, *, can_write: bool) -> str | None:
    """The note for a request to change a file, or None for any other message."""
    if not wants(text):
        return None
    return _NOT_YET if can_write else _CANNOT
