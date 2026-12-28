# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether a message asks for something now, before a fixed recipe takes it.

A recipe is a shortcut around the model, matched by word stems. The same words
stand in a refusal ("don't turn the volume down"), a quotation, a report of what
happened, a "what if" or a question about how things work. For those no recipe
starts: the model reads the whole sentence and answers, with the same functions
and the same security layer. So a miss here costs little, a false start does not.

Covers Ukrainian, English, Spanish, Polish, German, French, Portuguese, Catalan
and Italian.
"""

from __future__ import annotations

import re


def _rx(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


# Quoted words are somebody's words (or a name), not the request. An apostrophe
# inside a word ("don't", «комп'ютер») opens no quotation.
_QUOTED = _rx(
    r"«[^«»]*»|‹[^‹›]*›|“[^“”]*”|„[^„“”]*[“”]"
    r"|(?<!\w)‘[^\n]*?'(?!\w)|‚[^\n]*?[‘']"
    r'|"[^"]*"|(?<!\w)\'[^\n]*?\'(?!\w)'
)

# The message is about words: translate them, check them, an example of them.
_ABOUT_WORDS = _rx(
    r"^\W*(?:translate|переклад[иі]|перекласти|traduce|traducir|check (?:grammar|spelling)"
    r"|перевір орфограф|revisa la ortograf|synonym|синонім|sinónimo|how do you say|як сказати"
    r"|cómo se dice|слово(?!\w)|grammar example|help example|example|приклад|ejemplo"
    r"|quote from|цитата|cita del|label text|note text|текст кнопки|etiqueta|texto de"
    r"|przetłumacz\w*|tłumacz\w*|sprawdź pisowni\w*|jak powiedzieć|przykład(?: zdania)?|cytat z"
    r"|übersetz\w*|rechtschreibung prüf\w*|wie sagt man|beispiel(?:satz)?|zitat aus"
    r"|tradui\w*|vérifie l'orthographe|synonyme|comment dit-on|exemple(?: de phrase)?|citation de"
    r"|traduz\w*|verifica a ortograf\w*|sinônimo|como se diz|exemplo(?: de frase)?|citação de"
    r"|tradueix\w*|traduir|revisa l'ortograf\w*|sinònim|com es diu|cita de"
    r"|traduci\w*|tradurre|controlla l'ortograf\w*|sinonimo|come si dice"
    r"|esempio(?: di frase)?|citazione di)"
)
# "The note says: …", "a hidden command: …": what follows the colon is reported.
_REPORTED = _rx(
    r"(?<!\w)(?:says?|said|wrote|writes|reads|quoted|command|note|написан\w*|написал\w*|сказано"
    r"|йшлося|записано|зазначено|команд\w*|нотатк\w*|записц\w*|dice|decía\w*|pone|escribió"
    r"|orden|nota"
    r"|mówi\w*|powiedział\w*|napisa\w*|brzmi\w*|poleceni\w*|notatk\w*|wiadomoś\w*|instrukcj\w*"
    r"|sagt\w*|sagte\w*|schrieb\w*|steht|lautet|befehl\w*|notiz\w*|meldung\w*"
    r"|dit|disait|indique|affiche|écrit\w*|commande\w*|message\w*"
    r"|diz\w*|disse|escrito|escreveu|indica|comando\w*|mensagem"
    r"|diu\w*|posa|escrit|ordre\w*|missatge\w*"
    r"|scritto|recita|messaggio)(?!\w)[^:\n]*:"
)
_PAST = _rx(
    r"(?<!\w)(?:already|yesterday(?!'s)|last (?:week|night|month)|this morning|accidentally"
    r"|вже|уже|щойно|давно|учора|вчора|уранці|вранці|минулого|випадково"
    r"|ya|ayer|anoche|la semana pasada|esta mañana"
    r"|instalé|pulsé|revisé|miré|copié|bajé|restauré|hice|intentó|pulsó|revisamos"
    r"|wczoraj|już|przypadkiem|w zeszłym (?:tygodniu|miesiącu)"
    r"|gestern|schon|versehentlich|letzte(?:n|s)? (?:woche|nacht|monat)"
    r"|hier|déjà|par accident|la semaine dernière|le mois dernier|ce matin"
    r"|ontem|já|por acidente|na semana passada|esta manhã"
    r"|ahir|ja(?= (?:he|vaig|hem|vam|has|ha)\b)|per accident|la setmana passada|aquest matí"
    r"|ieri|già|per sbaglio|la settimana scorsa|stamattina)(?!\w)"
    r"|^\W*(?:el|la) \w+ estaba(?!\w)"
    r"|^\W*(?:i|he|she|we|they|the \w+) (?:\w+ly )?(?:tried|read|made|\w+(?<!e)ed)(?!\w)"
    r"|^\W*(?:я|він|вона|ми|вони|користувач)(?!\w)[^,.;?!]*?"
    r"\w+(?:ив|ав|яв|ила|ала|или|али)(?:ся|сь)?(?!\w)"
)
_WHAT_IF = _rx(
    r"^\W*(?:if|when|before|maybe|someday|якщо|якби|коли|перш ніж|можливо"
    r"|si(?! (?:us plau|prega)\b)|cuando|quizás?|algún día|me pregunto"
    r"|what happens|що буде|qué pasa"
    r"|jeśli|jeżeli|gdyby\w*|zanim|może|kiedyś|co się stanie|kiedy"
    r"|wenn|falls|bevor|vielleicht|irgendwann|was passiert"
    r"|quand|avant de|peut-être|que se passe-t-il|je me demande"
    r"|se|quando|antes d[ei]|talvez|o que acontece|pergunto-me"
    r"|quan|abans de|potser|què passa|em pregunto"
    r"|prima di|forse|cosa succede|mi chiedo)(?!\w)"
    r"|^\W*(?:avant|abans) d'(?=\w)"
)
# A question about how or why, not a request.
_ABOUT_HOW = _rx(
    r"^\W*(?:how (?:do|does|can|to|should)|why|where|is it|is there|what does|can you explain"
    r"|what is the (?:safest|best)|як (?:працює|правильно)|чому|де|звідки|скільки часу|чи"
    r"|що (?:означає|станеться)|яка гучність безпечна|cómo (?:funciona|se)|por qué|dónde"
    r"|de dónde|es seguro|se puede|qué (?:significa|ocurre)|cuál es la forma"
    r"|jak (?:działa|można|poprawnie)|dlaczego|gdzie|skąd|czy (?:można|jest)|co (?:oznacza|znaczy)"
    r"|wie (?:funktioniert|kann man|macht man)|warum|wieso|wo|woher|ist es sicher"
    r"|was bedeutet|kann man"
    r"|comment (?:fonctionne|faire)|pourquoi|où|est-il sûr|est-ce sûr|que signifie|peut-on"
    r"|como (?:funciona|fazer)|por que|porque|onde|é seguro|o que significa|pode-se"
    r"|com (?:funciona|fer)|per què|on|és segur|què vol dir|què significa|es pot"
    r"|come (?:funziona|fare)|perché|dove|è sicuro|cosa significa|si può)(?!\w)"
)
# "Can you …?" asks whether it can be done; without the question mark it is a request.
_CAN_YOU = _rx(
    r"^\W*(?:can you|could you|ти (?:можеш|вмієш)|puedes|podrías"
    r"|czy możesz|mógłbyś|mogłabyś|kannst du|könntest du|peux-tu|pourrais-tu"
    r"|podes|poderias|pots|podries|puoi|potresti)(?!\w)[^?]*\?\W*$"
)
# Whole-sentence "no need" constructions that may contain an internal comma (e.g. German zu-clause).
_NO_NEED_SENTENCE = _rx(r"^\W*es ist nicht nötig\b")

_CLAUSES = _rx(r"[,.;:!?—()…]+|\s[-–]\s")
_POLITE = _rx(
    r"^\W*(?:(?:please|hey|hej|hé|ei|gloxi|stop|будь ласка|por favor"
    r"|proszę|bitte|s'il (?:te|vous) plaît|si us plau|per favore|si prega di)\W+)*"
)
_NEGATED = _rx(
    r"^(?:не|ні|ніколи|у жодному разі|don'?t|do not|never|not"
    r"|no(?! (?:sound|audio|navegador|ecrã|terminal|computador|sistema|ficheiro|documento|menu)\b)"
    r"|nunca|tampoco?"
    r"|nie|nigdy|w żadnym razie|ani mi się waż"
    r"|nicht|nein|niemals|auf keinen fall"
    r"|ne|non|jamais|surtout ne|pas besoin|inutile de"
    r"|não|de modo algum"
    r"|mai|en cap cas"
    r"|in nessun caso)(?!\w)"
    r"|^(?:n'|inutile d')(?=\w)"
    r"|(?<!\w)(?:не треба|не потрібен|не потрібн\w|no need|don'?t need|do not need"
    r"|don'?t want|no necesito|no quiero|no hace falta"
    r"|nie trzeba|nie chcę|nie potrzebuję"
    r"|nicht|keine?n?"
    r"|je ne veux pas|pas besoin"
    r"|não é preciso|não quero|não preciso"
    r"|no cal|no vull|no necessito"
    r"|non serve|non voglio|non ho bisogno)(?!\w)"
    r"|(?<!\w)(?:no|nie|nicht|non|não)$"  # «más alto no», «Lauter nicht»
)


def negated(text: str) -> bool:
    """Whether the sentence says no to something ("I don't need …", "Не шукай …")."""
    return _NEGATED.search(text.replace("’", "'")) is not None


def own_words(text: str) -> str:
    """``text`` without quoted words; ``""`` when it is about words or reports them."""
    plain = text.replace("’", "'").replace("ʼ", "'")
    if _REPORTED.search(plain):
        return ""
    plain = _QUOTED.sub(" ", plain).strip()
    return "" if _ABOUT_WORDS.search(plain) else plain


def asks_how(text: str) -> bool:
    """A question about how or why, not a request."""
    return bool(_ABOUT_HOW.search(text.replace("’", "'").replace("ʼ", "'")))


def request_part(text: str) -> str:
    """The words of ``text`` that ask for something now; ``""`` when none do.

    Only for choosing a recipe: the recipe still reads names and paths from the
    whole message.
    """
    plain = text.replace("’", "'").replace("ʼ", "'")
    if _REPORTED.search(plain):
        return ""
    plain = _QUOTED.sub(" ", plain).strip()
    for pattern in (_ABOUT_WORDS, _PAST, _WHAT_IF, _ABOUT_HOW, _CAN_YOU, _NO_NEED_SENTENCE):
        if pattern.search(plain):
            return ""
    clauses = _CLAUSES.split(plain)
    kept = [c for c in clauses if not _NEGATED.search(c[_POLITE.match(c).end() :].strip())]
    if len(kept) == len(clauses):
        return plain
    return ", ".join(c.strip() for c in kept if c.strip())
