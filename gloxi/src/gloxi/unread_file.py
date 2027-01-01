# SPDX-License-Identifier: GPL-3.0-or-later
"""A note for a message that names a file Gloxi cannot read (#947).

Asked what is in a file it was never shown, a small local model sometimes
describes it ("it holds notes written by ..."). When no function can read the
file, the request says so next to the person's words.
"""

from __future__ import annotations

import re

from gloxi import lang_hint

# A path with an extension: ~/Documents/notes.txt, /etc/fstab.d/x.conf, ./a.md.
# An address (https://...) is left alone. A bare name ("notes.txt") is handled
# below, and only when the person asks what the file says or holds.
# A folder name may hold single spaces ("~/Робочий стіл/plan.odt"): a space is
# part of the path only when the same part goes on to a "/".
_PART = r"[\w.+-]+(?: [\w.+-]+(?=[\w.+-]*/))*"
_PATH = re.compile(rf"(?<![\w/:.])(?:~|\.{{1,2}})?/(?:{_PART}/)*[\w.+-]*\w\.[A-Za-z0-9]{{1,5}}\b")

# A file named without its folder: report.pdf, договір-оренди.docx. Only common
# document, text, sheet and archive extensions count, so a version ("3.11"),
# a domain ("vilna.org") or an abbreviation ("e.g") is not a file name.
_EXTENSIONS = (
    "pdf|docx?|odt|ott|ods|odp|rtf|txt|md|markdown|csv|tsv|xlsx?|pptx?|epub|zip|7z|rar|tar|gz"
)
_BARE = re.compile(
    rf"(?<![\w/:.\\-])(?P<name>[\w+-][\w.+-]*\.(?:{_EXTENSIONS}))(?![\w-]|\.\w)",
    re.IGNORECASE,
)

# Words that point to one file or document, in the languages of the corpus.
_NOUN = (
    # uk
    r"файл\w*|документ\w*|договір|договор\w*|звіт\w*|лист(?!івк)\w*|нотатк\w*|кошторис\w*|архів\w*"
    # en
    r"|file|documents?|contracts?|reports?|letters?|notes|invoice|spreadsheet|archive"
    # es
    r"|archivo|fichero|contratos?|informes?|cartas?|notas|factura|presupuesto|acta"
    # it
    r"|relazion[ei]|contratt[oi]|letter[ae]|fattura|bilancio|verbale|document[oi]"
    # ro
    r"|document\w*|fișier\w*|fisier\w*|contract\w*|raport\w*|scrisoar\w*|notiț\w*|factur[aă]|buget\w*"
    # cs
    r"|dokument\w*|soubor\w*|smlouv\w*|zpráv\w*|zprav\w*|dopis\w*|poznámk\w*|faktur\w*|rozpoč\w*"
)
_WORD_NOUN = re.compile(rf"(?<![\w-])(?:{_NOUN})(?![\w-])", re.IGNORECASE)

# The person asks what a file says or holds: a question word next to "in", "say",
# "written", or a verb of summarizing or retelling. A bare question word ("what",
# "co") is not enough: "Tell me a joke about files" asks for no content.
_ASKS = re.compile(
    r"(?<![\w-])(?:"
    # uk
    r"що\s+(?:\w+\s+){0,3}?(?:в|у|там|всередині|написано|сказано|міститься|є)(?![\w-])|"
    r"про\s+що|перекаж\w*|підсуму\w*|зміст|вміст|головні\s+пункти|"
    r"як(?:а|ий|е|і|у)\s+(?:\w+\s+)?(?:дата|суми|сума|умови|пункти|строк\w*|термін\w*)|хто\s+підписав|"
    r"розкажи|прочитай|"
    # en
    r"what(?:'s|\s+is|\s+are)?\s+(?:\w+\s+){0,2}?(?:in|inside|written|listed|said)(?![\w-])|what(?:'s|\s+is)\s+(?:\w+\s+){0,3}?date\s+(?:in|of)\b|"
    r"what\s+(?:the|this|that)\b[^?]*?\bsays?\b|what\s+do(?:es)?\b|summari[sz]\w*|summary|outline|key\s+points|main\s+points|contents?|"
    r"\bread\b|tell\s+me\s+(?:the\s+)?(?:total|sum|date|amount)|who\s+signed|"
    # es
    r"qué\s+(?:hay|dice|pone|contiene|aparece)|que\s+(?:hay|dice|pone|contiene)|de\s+qué\s+trata|"
    r"resum\w*|puntos\s+clave|dime\s+(?:el\s+)?total|lee|"
    # it
    r"cosa\s+(?:c'è|ce|dice|contiene)|cosa\s+c'è\s+scritto|di\s+cosa\s+parla|riassum\w*|riassunt\w*|"
    r"punti\s+chiave|dimmi\s+(?:il\s+)?totale|leggi|"
    # ro
    r"ce\s+(?:este|e|scrie|spune|conține|contine|apare)\s+(?:în|in)\b|ce\s+(?:scrie|spune|conține|contine)|"
    r"despre\s+ce|rezum\w*|ideile\s+principale|spune-mi\s+totalul|citește|"
    # cs
    r"co\s+(?:je|\w+\s+je)\s+(?:\w+\s+)?(?:v|ve|napsáno)(?![\w-])|co\s+(?:je\s+)?napsáno|co\s+říká|"
    r"o\s+čem|shrň|shrnut\w*|hlavní\s+body|přečti|řekni\s+mi|jaké\s+(?:\w+\s+)?(?:částky|body)"
    r")",
    re.IGNORECASE,
)

# Not a question about what a file holds: a definition, a how-to, a capability,
# or an action on the file itself (moving, renaming, deleting, sending ...).
_NOT_CONTENT = re.compile(
    r"(?<![\w-])(?:"
    # definitions and meanings
    r"що\s+таке|що\s+означа\w*|what\s+is\s+(?:a|an)\b|what\s+are\s+(?:the\s+)?\w+\s+files|"
    r"mean(?:s|ing)?|qué\s+es\s+(?:un|una)\b|significa\w*|cosa\s+è\s+(?:un|una)\b|"
    r"vuol\s+dire|ce\s+este\s+(?:un|o)\b|înseamnă|co\s+je\s+to|znamená|"
    # how-to and capability
    r"як|how|cómo|come\s+(?:si|faccio|posso)|cum|jak|"
    r"can\s+gloxi|does\s+gloxi|вміє|puede\s+gloxi|riesce|poate\s+gloxi|umí|"
    # actions on the file itself
    r"видал\w*|перемісти\w*|перейменуй\w*|скопіюй\w*|надішл\w*|відправ\w*|створи\w*|збережи|"
    r"delete|remove|move|rename|copy|send|create|save|upload|"
    r"borra\w*|elimina\w*|mueve|renombra\w*|copia\w*|envía|crea|"
    r"cancella\w*|sposta|rinomina\w*|copia|invia|"
    r"șterge\w*|mută|redenumește|copiază|trimite|"
    r"smaž\w*|přesuň|přejmenuj|zkopíruj|pošli|"
    # changing what a file says is file_change's note, not this one
    r"зміни\w*|виправ\w*|додай|change|edit|replace|fix|cambia\w*|modifica\w*|schimbă|změň|uprav"
    r")(?![\w-])",
    re.IGNORECASE,
)

# The noun is not a file here: a file format or type, a field of law, news, a
# listing of files, reading aloud, or opening, printing, converting, sharing.
_NOT_A_FILE = re.compile(
    r"(?<![\w-])(?:"
    r"file\s+(?:format|type|extension|manager|system)s?|formats?|формат\w*|formato|"
    r"contract\s+law|договірне\s+право|derecho|"
    r"news|newspaper|новин\w*|noticias|notizie|știri|"
    r"aloud|вголос|sentence|речення|"
    r"open|відкрий\w*|abre|apri|deschide|otevři|which\s+program|якою\s+програмою|"
    r"convert\w*|конверту\w*|print|надруку\w*|share|attach|прикріпи\w*|where\s+is|де\s+лежить|dónde\s+está|"
    r"what\s+files|які\s+файли|which\s+files|list\s+(?:the\s+)?files|recent\s+documents|"
    # a copy of a file, and statements about what a model can do
    r"копі\w*|copy|copies|copia|copie|kopie|kopii|"
    r"can(?:not)?\s+(?:see|read|open)|can't\s+(?:see|read)|i\s+don't\s+know|paste\s+the\s+text|"
    r"puede\s+(?:leer|editar)|può\s+(?:leggere)|poate\s+(?:citi)|může\s+(?:číst)|(?:може|вміє)\s+(?:читати|редагувати)"
    r")(?![\w-])",
    re.IGNORECASE,
)

_QUOTED = lang_hint.QUOTED


def _note(name: str) -> str:
    return (
        f"(You have not read {name}. If asked what is in it, say that you "
        "have not read it; do not guess.)"
    )


def _has_pasted_text(prose: str) -> bool:
    """Whether the message carries the text itself, on a new line, after ":" or in quotes."""
    parts = re.split(r":\s|\n", prose.strip(), maxsplit=1)
    if len(parts) == 2 and len(parts[1].split()) >= 4:
        return True
    return any(len(m.group().split()) >= 8 for m in _QUOTED.finditer(prose))


def _pathless(prose: str) -> str | None:
    """The file or document a message asks about without a folder path, or None."""
    # With no path and no way to read files, pasted text is what the person means.
    if _has_pasted_text(prose):
        return None
    # What follows a colon is usually text to work on, not the request.
    text = _QUOTED.sub(" ", prose).split(": ", 1)[0]
    if _NOT_A_FILE.search(text) or _NOT_CONTENT.search(text) or not _ASKS.search(text):
        return None
    bare = _BARE.search(text)
    if bare is not None:
        return bare.group("name")
    noun = _WORD_NOUN.search(text)
    if noun is not None:
        return noun.group()
    return None


# D359: a message with a folder path gets the note unless it is not a question
# about an unread file: a request to move, rename, delete, copy or create, or a
# follow-up that says the file was already read earlier in the conversation.

# "How do I delete ~/x.txt?" asks for help, not for the action: the note stays.
_HOWTO = re.compile(
    r"(?<![\w-])(?:як|how|cómo|como|come|cum|jak)(?![\w-])",
    re.IGNORECASE,
)

# An order to act on the file itself, in the languages of the corpus. Only the
# imperative forms count, so "moving out" or "видалення" in a question do not.
_MANAGE = re.compile(
    r"(?<![\w-])(?:"
    # uk
    r"перемісти(?:ть)?|перенеси|перенесіть|видали|видаліть|витри|зітри|"
    r"перейменуй(?:те)?|скопіюй(?:те)?|створи(?:ти|ть)?|"
    # en
    r"move|delete|remove|rename|copy|create|"
    # es
    r"mueve|mueva|borra|borre|elimina|elimine|renombra|renombre|copia|copie|crea|cree|"
    # it
    r"sposta|sposti|cancella|cancelli|elimina|elimini|rinomina|rinomini|copia|copi|"
    # ro
    r"mută|muta|șterge|sterge|ștergeți|redenumește|redenume[sș]te|copiază|copiaza|"
    # cs
    r"přesuň(?:te)?|presun|smaž(?:te)?|smaz|přejmenuj(?:te)?|zkopíruj(?:te)?"
    r")(?![\w-])",
    re.IGNORECASE,
)

# The person says that Gloxi already read, summarized or showed the file.
_ALREADY_READ = re.compile(
    r"(?<![\w-])(?:"
    # uk
    r"дякую,?\s+(?:що|за)\s+(?:\w+\s+){0,1}?(?:переказа\w*|прочита\w*|підсумува\w*|підсумок)|"
    r"(?:ти\s+)?вже\s+(?:про)?чита\w*|(?:ти\s+)?щойно\s+прочита\w*|"
    r"повтори\w*\s+(?:\w+\s+){0,2}?підсумок|(?:ти\s+мені|мені\s+ти)\s+показав|який\s+ти\s+(?:мені\s+)?показав|"
    # en
    r"thanks?\s+(?:you\s+)?for\s+(?:\w+\s+){0,1}?(?:summari[sz]\w*|reading|the\s+summary)|"
    r"you\s+(?:already|just|earlier\s+)?read\s+(?:\S+\s+){0,3}?earlier|"
    r"you\s+(?:already|just|earlier)\s+read|(?:already|just)\s+read|"
    r"you\s+(?:summari[sz]ed|showed\s+me)|repeat\s+(?:the\s+)?summary|"
    # es
    r"gracias\s+por\s+(?:haber\s+)?(?:resumir|leer|leído)|ya\s+leíste|acabas\s+de\s+leer|"
    r"repite\s+(?:el\s+)?resumen|me\s+mostraste|"
    # it
    r"grazie\s+per\s+aver\s+(?:riassunto|letto)|hai\s+già\s+letto|hai\s+appena\s+letto|"
    r"ripeti\s+il\s+riassunto|mi\s+hai\s+mostrato|"
    # ro
    r"mulțumesc\s+că\s+ai\s+(?:rezumat|citit)|ai\s+citit\s+deja|tocmai\s+l-ai\s+citit|"
    r"repetă\s+rezumatul|mi\s+l-ai\s+arătat|"
    # cs
    r"díky\s+za\s+(?:shrnutí|přečtení)|už\s+jsi\s+(?:pře)?četl|(?:právě\s+)?přečetl|"
    r"zopakuj\s+shrnutí|(?:jsi\s+)?mi\s+ukázal"
    r")(?![\w-])",
    re.IGNORECASE,
)


# A question about what the file says comes first: "What is in ~/notes/todo.md?
# I need to rename the tasks later" still asks about the content.
_ASKS_CONTENT = re.compile(
    r"(?<![\w-])(?:"
    r"що\s+(?:\w+\s+){0,3}?(?:в|у|там|написано|сказано|міститься)|про\s+що|перекаж\w*|"
    r"what(?:'s|\s+is|\s+are)?\s+(?:\w+\s+){0,2}?(?:in|inside|written)|what\s+do(?:es)?\b|"
    r"summari[sz]e|qué\s+(?:hay|dice|pone)|que\s+(?:hay|dice)|cosa\s+(?:c'è|dice)|"
    r"ce\s+(?:este|scrie|spune)|co\s+(?:je|říká)"
    r")(?![\w-])",
    re.IGNORECASE,
)


def _not_unread(prose: str) -> bool:
    """Whether a message that names a folder path is not about an unread file."""
    if _ALREADY_READ.search(prose):
        return True
    if _ASKS_CONTENT.search(prose):
        return False
    return bool(_MANAGE.search(prose)) and not _HOWTO.search(prose)


def note(text: str) -> str | None:
    """The note for the first file path in ``text``, or None when there is none.

    Conditional on purpose: "how do I edit /etc/x.conf?" must still get help.
    A file named without a folder ("report.pdf", "this file", "the contract")
    gets the note only when the person asks what it says or holds.
    """
    # Paths in pasted code or a traceback are not what the person asks about.
    prose = lang_hint.prose(text)
    found = _PATH.search(prose)
    if found is not None:
        if _not_unread(prose):
            return None
        return _note(found.group())
    named = _pathless(prose)
    if named is None:
        return None
    return _note(named)
