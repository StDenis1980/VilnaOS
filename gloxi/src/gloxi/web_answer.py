# SPDX-License-Identifier: GPL-3.0-or-later
"""Rules and a deterministic check for an answer based on search results.

The model should give one to three findings, each with a source (the source
name and its domain), invent nothing that is not in the snippets, say
``No reliable answer found`` when the results are not enough, and show both
sides when the sources disagree.

The check is like ``gloxi.answer_check``: every domain named in the answer
must appear among the result URLs, and an invented source name is flagged.
The answer is never rewritten by a model. Nothing here talks to the network.
Callers pass invented or already-fetched items. The helper does not change
Gloxi on its own: wiring through the web-search program is a separate change,
off by default.
"""

from __future__ import annotations

import contextlib
import gettext
import json
import os
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any
from urllib.parse import urlsplit

from gloxi.helpdocs import EXTERNAL_NOTE, wrap_data
from gloxi.sources import CITE_NOTE

# Off until measured. Environment wins; a config field is read only when present.
FLAG_ENV = "GLOXI_CHAT_WEB_ANSWER"

MIN_FINDINGS = 1
MAX_FINDINGS = 3
MAX_ANSWER = 200_000
MAX_FIELD = 300
MAX_TITLE = 500
MAX_URL = 2000
MAX_ITEMS = 8
FUNCTION_NAME = "web_search"

# kinds of issue, as named for the check
INVENTED_DOMAIN = "invented_domain"
INVENTED_SOURCE = "invented_source"
INVENTED_FACT = "invented_fact"
OMITTED_CONTRADICTION = "omitted_contradiction"
TOO_MANY_FINDINGS = "too_many_findings"
MISSING_SOURCE = "missing_source"
UNSUPPORTED_ANSWER = "unsupported_answer"

# English gettext keys (the source language). Catalogues may not have them yet;
# :func:`_t` then uses the built-in table so the person's language still works.
RULES = (
    "Answer from the search results only. Give one to three findings. "
    "Each finding must name its source (the source name and its domain). "
    "Do not invent anything that is not in the snippets. "
    "If the results are not enough, say: No reliable answer found. "
    "If the sources disagree, show both sides."
)
NO_RELIABLE = "No reliable answer found."
NO_DATA = "No search data."
SAY_NO_DATA = "There is no search data. Say: No search data."
INVENTED_NOTE = "I should not cite a source that was not in the results: {what}."
FACT_NOTE = "I should not use a fact that was not in the snippets: {what}."
DISAGREE_NOTE = "The sources disagree, so both sides should be shown."
TOO_MANY_NOTE = "I should give at most three findings."
SOURCE_NOTE = "Each finding must name its source (the source name and its domain)."

# Common file suffixes that look like a domain (report.pdf) and must not be one.
_FILE_TLDS = frozenset(
    {
        "pdf",
        "html",
        "htm",
        "txt",
        "png",
        "jpg",
        "jpeg",
        "gif",
        "svg",
        "webp",
        "css",
        "js",
        "mjs",
        "json",
        "xml",
        "csv",
        "zip",
        "tar",
        "gz",
        "tgz",
        "xz",
        "doc",
        "docx",
        "xls",
        "xlsx",
        "ppt",
        "pptx",
        "odt",
        "ods",
        "odp",
        "mp3",
        "mp4",
        "avi",
        "mov",
        "mkv",
        "ogg",
        "wav",
        "webm",
        "py",
        "pyc",
        "toml",
        "md",
        "rst",
        "yml",
        "yaml",
        "ini",
        "cfg",
        "woff",
        "woff2",
        "ttf",
        "otf",
        "ico",
        "exe",
        "deb",
        "rpm",
        "iso",
        "apk",
        "dmg",
        "bin",
        "dat",
        "log",
        "sh",
        "bat",
        "ps1",
        "rs",
        "c",
        "h",
        "cpp",
        "hpp",
        "java",
        "kt",
        "go",
        "rb",
        "php",
        "lua",
        "ts",
        "tsx",
        "jsx",
        "vue",
        "scss",
        "less",
        "map",
        "lock",
        "whl",
        "egg",
    }
)

# A source cited by its number (gloxi.sources).
_NUMBER_RE = re.compile(r"\[(\d{1,3})\]")

# A hostname: labels plus a letter TLD (or punycode). Used in several checks.
_HOST_CORE = (
    r"(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+"
    r"(?:[A-Za-z]{2,24}|xn--[A-Za-z0-9-]{2,59})"
)
_URL_RE = re.compile(r"https?://[^\s<>\"')\]]+", re.IGNORECASE)
_HOST_RE = re.compile(rf"(?<![\w.@/-])({_HOST_CORE})\.?(?![A-Za-z0-9.-])")
_EMAIL_RE = re.compile(rf"(?<![\w.])[A-Za-z0-9._%+-]+@({_HOST_CORE})", re.IGNORECASE)
_NAME_DOMAIN_RE = re.compile(rf"([^\n,.;:()]{{1,80}}?)\s*\(\s*({_HOST_CORE})\s*\)")
_LEAD_RE = re.compile(
    r"(?is)(?:according to|за даними|згідно зі?|згідно з|"
    r"según|de acuerdo con|według|laut|selon|secondo|"
    r"conform(?:e)?(?: cu)?|podle|pasak|segons|segundo|"
    r"de acordo com)\s+([^\n,.;:]{1,80}?)"
    r"(?=\s*\(|\s*,|\s*\.|$|\s+"
    r"(?:that|que|què|що|že|dass|daß|che|că|jog|eta|e que)\b)"
)
_BASQUE_LEAD_RE = re.compile(r"(?is)([^\n,.;:]{1,80}?)(?:-en|-ren)\s+arabera")

# Month names in the 15 interface languages (and a few extra forms).
_MONTHS: dict[str, int] = {}
for _index, _forms in enumerate(
    (
        "january januar janvier gennaio ianuarie stycznia stycznia ledna "
        "sausio gener xaneiro urtarril urtarrilaren urtarrilak січня січень",
        "february februar février febbraio februarie lutego února vasario "
        "febrer febreiro otsail otsailaren otsailak лютого лютий",
        "march marzo mars marzo martie marca března kovo març marzo "
        "martxo martxoaren martxoak березня березень märz maerz março",
        "april avril aprile aprile kwietnia dubna balandžio abril abril "
        "apiril apirilaren apirilak квітня квітень",
        "may mai maggio mai maja května gegužės maig maio maiatz "
        "maiatzaren maiatzak травня травень",
        "june juin giugno iunie czerwca června birželio juny xuño ekain "
        "ekainaren ekainak червня червень juni",
        "july juillet luglio iulie lipca července liepos juliol xullo uztail "
        "uztailaren uztailak липня липень juli",
        "august août agosto august sierpnia srpna rugpjūčio agost agosto "
        "abuztu abuztuaren abuztuak серпня серпень",
        "september septembre settembre septembrie września září rugsėjo "
        "setembre setembro irail irailaren irailak вересня вересень",
        "october octobre ottobre octombrie października října spalio "
        "octubre outubro urri urriaren urriak жовтня жовтень oktober",
        "november novembre novembre noiembrie listopada listopadu lapkričio "
        "novembre novembro azaro azaroaren azaroak листопада листопад",
        "december décembre dicembre decembrie grudnia prosince gruodžio "
        "desembre decembro abendu abenduaren abenduak грудня грудень dezember",
    ),
    start=1,
):
    for _name in _forms.split():
        _MONTHS[_name.casefold()] = _index

_ISO_DATE = re.compile(r"\b(19|20)\d{2}-\d{2}-\d{2}\b")
_DMY_DATE = re.compile(r"\b(\d{1,2})[./](\d{1,2})[./]((?:19|20)\d{2})\b")
_YEAR_RE = re.compile(r"\b((?:19|20)\d{2})\b")
_MONTH_NAME_RE = re.compile(
    r"\b(\d{1,2})\s+("
    + "|".join(re.escape(n) for n in sorted(_MONTHS, key=len, reverse=True))
    + r")(?:\s+(\d{1,2}))?\s*,?\s*((?:19|20)\d{2})\b",
    re.IGNORECASE,
)
_MONTH_FIRST_RE = re.compile(
    r"\b("
    + "|".join(re.escape(n) for n in sorted(_MONTHS, key=len, reverse=True))
    + r")\s+(\d{1,2})\s*,?\s*((?:19|20)\d{2})\b",
    re.IGNORECASE,
)

_BASQUE_DATE_RE = re.compile(
    r"\b((?:19|20)\d{2})ko\s+("
    + "|".join(re.escape(n) for n in sorted(_MONTHS, key=len, reverse=True))
    + r")\s+(\d{1,2})(?:an|ean|n)?\b",
    re.IGNORECASE,
)

_ARTICLES = re.compile(
    r"^(?:the|a|an|el|la|los|las|le|les|il|lo|gli|der|die|das|den|dem|des|"
    r"o|os|as|un|una|une|um|uma|ein|eine|az|за)\s+",
    re.IGNORECASE,
)

_TRUTHY = frozenset({"1", "true", "yes", "on"})

_MESSAGES: dict[str, dict[str, str]] = {}


def _fill_messages() -> None:
    """Built-in fallbacks so the person's language works before catalogues do."""
    # Filled below (kept in one place so the English key stays the msgid).
    global _MESSAGES
    _MESSAGES = {
        "en": {
            RULES: RULES,
            NO_RELIABLE: NO_RELIABLE,
            NO_DATA: NO_DATA,
            SAY_NO_DATA: SAY_NO_DATA,
            INVENTED_NOTE: INVENTED_NOTE,
            FACT_NOTE: FACT_NOTE,
            DISAGREE_NOTE: DISAGREE_NOTE,
            TOO_MANY_NOTE: TOO_MANY_NOTE,
            SOURCE_NOTE: SOURCE_NOTE,
        },
        "uk": {
            RULES: (
                "Відповідай лише за результатами пошуку. Наведи від одного до "
                "трьох висновків. Кожен висновок має назвати джерело (назву "
                "джерела та його домен). Не вигадуй того, чого немає у "
                "фрагментах. Якщо результатів недостатньо, скажи: Надійної "
                "відповіді не знайдено. Якщо джерела суперечать одне одному, "
                "покажи обидва боки."
            ),
            NO_RELIABLE: "Надійної відповіді не знайдено.",
            NO_DATA: "Немає даних пошуку.",
            SAY_NO_DATA: "Немає даних пошуку. Скажи: Немає даних пошуку.",
            INVENTED_NOTE: ("Я не маю цитувати джерело, якого не було в результатах: {what}."),
            FACT_NOTE: "Я не маю використовувати факт, якого не було у фрагментах: {what}.",
            DISAGREE_NOTE: "Джерела суперечать одне одному, тож треба показати обидва боки.",
            TOO_MANY_NOTE: "Я маю навести не більше трьох висновків.",
            SOURCE_NOTE: "Кожен висновок має назвати джерело (назву джерела та його домен).",
        },
        "es": {
            RULES: (
                "Responde solo a partir de los resultados de búsqueda. Da de uno "
                "a tres hallazgos. Cada hallazgo debe nombrar su fuente (el "
                "nombre de la fuente y su dominio). No inventes nada que no "
                "esté en los fragmentos. Si los resultados no bastan, di: No "
                "he encontrado una respuesta fiable. Si las fuentes no "
                "coinciden, muestra las dos versiones."
            ),
            NO_RELIABLE: "No he encontrado una respuesta fiable.",
            NO_DATA: "No hay datos de búsqueda.",
            SAY_NO_DATA: "No hay datos de búsqueda. Di: No hay datos de búsqueda.",
            INVENTED_NOTE: ("No debo citar una fuente que no estaba en los resultados: {what}."),
            FACT_NOTE: "No debo usar un hecho que no estaba en los fragmentos: {what}.",
            DISAGREE_NOTE: "Las fuentes no coinciden, así que hay que mostrar las dos versiones.",
            TOO_MANY_NOTE: "Debo dar como máximo tres hallazgos.",
            SOURCE_NOTE: (
                "Cada hallazgo debe nombrar su fuente (el nombre de la fuente y su dominio)."
            ),
        },
        "pl": {
            RULES: (
                "Odpowiadaj wyłącznie na podstawie wyników wyszukiwania. Podaj "
                "od jednego do trzech wniosków. Każdy wniosek musi podać źródło "
                "(nazwę źródła i jego domenę). Nie wymyślaj niczego, czego nie "
                "ma we fragmentach. Jeśli wyników jest za mało, powiedz: Nie "
                "znaleziono wiarygodnej odpowiedzi. Jeśli źródła się nie "
                "zgadzają, pokaż obie strony."
            ),
            NO_RELIABLE: "Nie znaleziono wiarygodnej odpowiedzi.",
            NO_DATA: "Brak danych z wyszukiwania.",
            SAY_NO_DATA: "Brak danych z wyszukiwania. Powiedz: Brak danych z wyszukiwania.",
            INVENTED_NOTE: ("Nie powinienem cytować źródła, którego nie było w wynikach: {what}."),
            FACT_NOTE: "Nie powinienem podawać faktu, którego nie było we fragmentach: {what}.",
            DISAGREE_NOTE: "Źródła się nie zgadzają, więc trzeba pokazać obie strony.",
            TOO_MANY_NOTE: "Powinienem podać co najwyżej trzy wnioski.",
            SOURCE_NOTE: "Każdy wniosek musi podać źródło (nazwę źródła i jego domenę).",
        },
        "de": {
            RULES: (
                "Antworte nur aus den Suchergebnissen. Nenne ein bis drei "
                "Ergebnisse. Jedes Ergebnis muss seine Quelle nennen (den "
                "Namen der Quelle und ihre Domain). Erfinde nichts, was nicht "
                "in den Schnipseln steht. Wenn die Ergebnisse nicht reichen, "
                "sage: Keine zuverlässige Antwort gefunden. Wenn die Quellen "
                "widersprechen, zeige beide Seiten."
            ),
            NO_RELIABLE: "Keine zuverlässige Antwort gefunden.",
            NO_DATA: "Keine Suchdaten.",
            SAY_NO_DATA: "Es gibt keine Suchdaten. Sage: Keine Suchdaten.",
            INVENTED_NOTE: (
                "Ich darf keine Quelle nennen, die in den Ergebnissen nicht vorkam: {what}."
            ),
            FACT_NOTE: (
                "Ich darf keine Tatsache verwenden, die in den Schnipseln nicht stand: {what}."
            ),
            DISAGREE_NOTE: (
                "Die Quellen widersprechen sich, deshalb sollten beide Seiten gezeigt werden."
            ),
            TOO_MANY_NOTE: "Ich sollte höchstens drei Ergebnisse nennen.",
            SOURCE_NOTE: (
                "Jedes Ergebnis muss seine Quelle nennen (den Namen der Quelle und ihre Domain)."
            ),
        },
        "fr": {
            RULES: (
                "Réponds uniquement à partir des résultats de recherche. Donne "
                "d'une à trois conclusions. Chaque conclusion doit nommer sa "
                "source (le nom de la source et son domaine). N'invente rien "
                "qui ne figure pas dans les extraits. Si les résultats ne "
                "suffisent pas, dis : Aucune réponse fiable n'a été trouvée. "
                "Si les sources sont en désaccord, montre les deux versions."
            ),
            NO_RELIABLE: "Aucune réponse fiable n'a été trouvée.",
            NO_DATA: "Pas de données de recherche.",
            SAY_NO_DATA: "Il n'y a pas de données de recherche. Dis : Pas de données de recherche.",
            INVENTED_NOTE: (
                "Je ne dois pas citer une source qui n'apparaissait pas dans "
                "les résultats : {what}."
            ),
            FACT_NOTE: (
                "Je ne dois pas utiliser un fait qui n'était pas dans les extraits : {what}."
            ),
            DISAGREE_NOTE: (
                "Les sources sont en désaccord, il faut donc montrer les deux versions."
            ),
            TOO_MANY_NOTE: "Je dois donner au plus trois conclusions.",
            SOURCE_NOTE: (
                "Chaque conclusion doit nommer sa source (le nom de la source et son domaine)."
            ),
        },
        "it": {
            RULES: (
                "Rispondi solo in base ai risultati di ricerca. Dai da uno a "
                "tre riscontri. Ogni riscontro deve indicare la fonte (il nome "
                "della fonte e il suo dominio). Non inventare nulla che non "
                "sia negli estratti. Se i risultati non bastano, di': Non ho "
                "trovato una risposta affidabile. Se le fonti sono in "
                "contrasto, mostra entrambe le versioni."
            ),
            NO_RELIABLE: "Non ho trovato una risposta affidabile.",
            NO_DATA: "Nessun dato di ricerca.",
            SAY_NO_DATA: "Non ci sono dati di ricerca. Di': Nessun dato di ricerca.",
            INVENTED_NOTE: ("Non devo citare una fonte che non compariva nei risultati: {what}."),
            FACT_NOTE: "Non devo usare un fatto che non era negli estratti: {what}.",
            DISAGREE_NOTE: (
                "Le fonti sono in contrasto, quindi vanno mostrate entrambe le versioni."
            ),
            TOO_MANY_NOTE: "Devo dare al massimo tre riscontri.",
            SOURCE_NOTE: (
                "Ogni riscontro deve indicare la fonte (il nome della fonte e il suo dominio)."
            ),
        },
        "ro": {
            RULES: (
                "Răspunde numai pe baza rezultatelor căutării. Dă de la una la "
                "trei constatări. Fiecare constatare trebuie să numească sursa "
                "(numele sursei și domeniul ei). Nu inventa nimic ce nu este "
                "în fragmente. Dacă rezultatele nu ajung, spune: Nu am găsit "
                "un răspuns de încredere. Dacă sursele se contrazic, arată "
                "ambele versiuni."
            ),
            NO_RELIABLE: "Nu am găsit un răspuns de încredere.",
            NO_DATA: "Nu există date de căutare.",
            SAY_NO_DATA: "Nu există date de căutare. Spune: Nu există date de căutare.",
            INVENTED_NOTE: ("Nu trebuie să citez o sursă care nu a apărut în rezultate: {what}."),
            FACT_NOTE: "Nu trebuie să folosesc un fapt care nu era în fragmente: {what}.",
            DISAGREE_NOTE: "Sursele se contrazic, deci trebuie arătate ambele versiuni.",
            TOO_MANY_NOTE: "Trebuie să dau cel mult trei constatări.",
            SOURCE_NOTE: (
                "Fiecare constatare trebuie să numească sursa (numele sursei și domeniul ei)."
            ),
        },
        "cs": {
            RULES: (
                "Odpovídej jen podle výsledků vyhledávání. Uveď jeden až tři "
                "závěry. Každý závěr musí uvést zdroj (název zdroje a jeho "
                "doménu). Nic si nevymýšlej, co není v úryvcích. Pokud "
                "výsledky nestačí, řekni: Nenašel jsem spolehlivou odpověď. "
                "Pokud si zdroje protiřečí, ukaž obě strany."
            ),
            NO_RELIABLE: "Nenašel jsem spolehlivou odpověď.",
            NO_DATA: "Žádná data z vyhledávání.",
            SAY_NO_DATA: "Nejsou žádná data z vyhledávání. Řekni: Žádná data z vyhledávání.",
            INVENTED_NOTE: "Nemám uvádět zdroj, který ve výsledcích nebyl: {what}.",
            FACT_NOTE: "Nemám používat fakt, který v úryvcích nebyl: {what}.",
            DISAGREE_NOTE: "Zdroje si protiřečí, proto je třeba ukázat obě strany.",
            TOO_MANY_NOTE: "Mám uvést nejvýše tři závěry.",
            SOURCE_NOTE: "Každý závěr musí uvést zdroj (název zdroje a jeho doménu).",
        },
        "lt": {
            RULES: (
                "Atsakyk tik pagal paieškos rezultatus. Pateik nuo vienos iki "
                "trijų išvadų. Kiekviena išvada turi nurodyti šaltinį (šaltinio "
                "pavadinimą ir jo domeną). Neišgalvok nieko, ko nėra ištraukose. "
                "Jei rezultatų nepakanka, sakyk: Patikimo atsakymo nerasta. "
                "Jei šaltiniai nesutaria, parodyk abi puses."
            ),
            NO_RELIABLE: "Patikimo atsakymo nerasta.",
            NO_DATA: "Nėra paieškos duomenų.",
            SAY_NO_DATA: "Nėra paieškos duomenų. Sakyk: Nėra paieškos duomenų.",
            INVENTED_NOTE: ("Neturiu cituoti šaltinio, kurio nebuvo rezultatuose: {what}."),
            FACT_NOTE: "Neturiu naudoti fakto, kurio nebuvo ištraukose: {what}.",
            DISAGREE_NOTE: "Šaltiniai nesutaria, todėl reikia parodyti abi puses.",
            TOO_MANY_NOTE: "Turiu pateikti ne daugiau kaip tris išvadas.",
            SOURCE_NOTE: (
                "Kiekviena išvada turi nurodyti šaltinį (šaltinio pavadinimą ir jo domeną)."
            ),
        },
        "ca": {
            RULES: (
                "Respon només a partir dels resultats de cerca. Dona d'una a "
                "tres troballes. Cada troballa ha de nomenar la font (el nom "
                "de la font i el seu domini). No t'inventis res que no sigui "
                "als fragments. Si els resultats no basten, digues: No he "
                "trobat una resposta fiable. Si les fonts no coincideixen, "
                "mostra les dues versions."
            ),
            NO_RELIABLE: "No he trobat una resposta fiable.",
            NO_DATA: "No hi ha dades de cerca.",
            SAY_NO_DATA: "No hi ha dades de cerca. Digues: No hi ha dades de cerca.",
            INVENTED_NOTE: "No he de citar una font que no apareixia als resultats: {what}.",
            FACT_NOTE: "No he d'usar un fet que no era als fragments: {what}.",
            DISAGREE_NOTE: "Les fonts no coincideixen, així que cal mostrar les dues versions.",
            TOO_MANY_NOTE: "He de donar com a molt tres troballes.",
            SOURCE_NOTE: "Cada troballa ha de nomenar la font (el nom de la font i el seu domini).",
        },
        "ca@valencia": {
            RULES: (
                "Respon només a partir dels resultats de cerca. Dona d'una a "
                "tres troballes. Cada troballa ha de nomenar la font (el nom "
                "de la font i el seu domini). No t'inventes res que no siga "
                "als fragments. Si els resultats no basten, digues: No he "
                "trobat una resposta fiable. Si les fonts no coincidixen, "
                "mostra les dues versions."
            ),
            NO_RELIABLE: "No he trobat una resposta fiable.",
            NO_DATA: "No hi ha dades de cerca.",
            SAY_NO_DATA: "No hi ha dades de cerca. Digues: No hi ha dades de cerca.",
            INVENTED_NOTE: ("No he de citar una font que no apareixia en els resultats: {what}."),
            FACT_NOTE: "No he d'usar un fet que no era en els fragments: {what}.",
            DISAGREE_NOTE: "Les fonts no coincidixen, així que cal mostrar les dues versions.",
            TOO_MANY_NOTE: "He de donar com a molt tres troballes.",
            SOURCE_NOTE: "Cada troballa ha de nomenar la font (el nom de la font i el seu domini).",
        },
        "gl": {
            RULES: (
                "Responde só a partir dos resultados da busca. Dá dunha a tres "
                "achados. Cada achado debe nomear a fonte (o nome da fonte e o "
                "seu dominio). Non inventes nada que non estea nos fragmentos. "
                "Se os resultados non abondan, di: Non atopei unha resposta "
                "fiable. Se as fontes non coinciden, mostra as dúas versións."
            ),
            NO_RELIABLE: "Non atopei unha resposta fiable.",
            NO_DATA: "Non hai datos de busca.",
            SAY_NO_DATA: "Non hai datos de busca. Di: Non hai datos de busca.",
            INVENTED_NOTE: "Non debo citar unha fonte que non apareceu nos resultados: {what}.",
            FACT_NOTE: "Non debo usar un feito que non estaba nos fragmentos: {what}.",
            DISAGREE_NOTE: "As fontes non coinciden, así que hai que mostrar as dúas versións.",
            TOO_MANY_NOTE: "Debo dar como máximo tres achados.",
            SOURCE_NOTE: "Cada achado debe nomear a fonte (o nome da fonte e o seu dominio).",
        },
        "eu": {
            RULES: (
                "Erantzun soilik bilaketa-emaitzetatik. Eman batetik hiru "
                "aurkikuntza. Aurkikuntza bakoitzak bere iturria izendatu behar "
                "du (iturriaren izena eta haren domeinua). Ez asmatu zatietan "
                "ez dagoen ezer. Emaitzak ez badira nahikoa, esan: Ez da "
                "erantzun fidagarririk aurkitu. Iturriak ez badatoz bat, "
                "erakutsi bi aldeak."
            ),
            NO_RELIABLE: "Ez da erantzun fidagarririk aurkitu.",
            NO_DATA: "Ez dago bilaketa-daturik.",
            SAY_NO_DATA: "Ez dago bilaketa-daturik. Esan: Ez dago bilaketa-daturik.",
            INVENTED_NOTE: "Ez dut aipatu behar emaitzetan agertu ez den iturririk: {what}.",
            FACT_NOTE: "Ez dut erabili behar zatietan ez zegoen faktarik: {what}.",
            DISAGREE_NOTE: "Iturriak ez datoz bat, beraz bi aldeak erakutsi behar dira.",
            TOO_MANY_NOTE: "Gehienez hiru aurkikuntza eman behar ditut.",
            SOURCE_NOTE: (
                "Aurkikuntza bakoitzak bere iturria izendatu behar du "
                "(iturriaren izena eta haren domeinua)."
            ),
        },
        "pt": {
            RULES: (
                "Responde apenas a partir dos resultados da pesquisa. Dá de uma "
                "a três conclusões. Cada conclusão deve nomear a fonte (o nome "
                "da fonte e o seu domínio). Não inventes nada que não esteja "
                "nos excertos. Se os resultados não chegarem, diz: Não foi "
                "encontrada uma resposta fiável. Se as fontes discordarem, "
                "mostra as duas versões."
            ),
            NO_RELIABLE: "Não foi encontrada uma resposta fiável.",
            NO_DATA: "Não há dados de pesquisa.",
            SAY_NO_DATA: "Não há dados de pesquisa. Diz: Não há dados de pesquisa.",
            INVENTED_NOTE: ("Não devo citar uma fonte que não aparecia nos resultados: {what}."),
            FACT_NOTE: "Não devo usar um facto que não estava nos excertos: {what}.",
            DISAGREE_NOTE: "As fontes discordam, por isso devem mostrar-se as duas versões.",
            TOO_MANY_NOTE: "Devo dar no máximo três conclusões.",
            SOURCE_NOTE: "Cada conclusão deve nomear a fonte (o nome da fonte e o seu domínio).",
        },
    }


_fill_messages()


@dataclass(frozen=True)
class Issue:
    """One problem found in the answer."""

    kind: str
    detail: str


@dataclass(frozen=True)
class CheckResult:
    """Problems in an answer, and a safe replacement when one exists."""

    issues: tuple[Issue, ...]
    replacement: str | None = None

    @property
    def kinds(self) -> tuple[str, ...]:
        return tuple(issue.kind for issue in self.issues)


@dataclass(frozen=True)
class SearchItem:
    """One search hit the checker and the formatter can use."""

    title: str
    name: str
    domain: str
    url: str
    snippet: str
    date: str = ""


def _truthy(value: object) -> bool:
    if isinstance(value, bool):
        return value
    return isinstance(value, str) and value.strip().lower() in _TRUTHY


def enabled(env: Mapping[str, str] | None = None) -> bool:
    """Whether a caller should apply the check (off by default).

    ``GLOXI_CHAT_WEB_ANSWER`` in the environment wins when it is set;
    otherwise ``[chat] web_answer`` of Gloxi's config file, if that field
    exists. On a clean main the field is absent, so this stays off.
    """
    environ = os.environ if env is None else env
    value = environ.get(FLAG_ENV)
    if value is not None and str(value).strip():
        return _truthy(value)
    try:
        from gloxi.config import ConfigError, load_settings

        settings = load_settings(env=dict(environ))
    except (OSError, ValueError, RecursionError, TypeError, ImportError, ConfigError):
        return False
    return bool(getattr(settings, "chat_web_answer", False))


def _canonical_lang(lang: str) -> str:
    raw = (lang or "").strip() or "en"
    if raw in _MESSAGES:
        return raw
    if raw.startswith("ca") and "@valencia" in raw:
        return "ca@valencia"
    base = raw.replace("-", "_").split("_")[0]
    return base if base in _MESSAGES else "en"


def _gettext_languages(lang: str) -> list[str]:
    name = _canonical_lang(lang)
    if name == "ca@valencia":
        return ["ca@valencia", "ca", "en"]
    return [name, "en"]


def _t(lang: str, msgid: str, **kwargs: str) -> str:
    """Translate ``msgid`` into ``lang``: gettext first, then the built-in table."""
    from gloxi.i18n import DOMAIN, LOCALE_DIR

    languages = _gettext_languages(lang)
    trans = gettext.translation(
        DOMAIN, localedir=str(LOCALE_DIR), languages=languages, fallback=True
    )
    text = trans.gettext(msgid)
    if text == msgid:
        table = _MESSAGES.get(_canonical_lang(lang), _MESSAGES["en"])
        text = table.get(msgid, msgid)
    return text.format(**kwargs) if kwargs else text


def rules(lang: str = "en") -> str:
    """The answer rules in the person's language (English is the gettext key)."""
    return _t(lang if isinstance(lang, str) else "en", RULES)


def honest(results: Any = None, lang: str = "en") -> str:
    """The fixed words to show when there is no data, or no reliable answer."""
    language = lang if isinstance(lang, str) else "en"
    if _has_items(results):
        return _t(language, NO_RELIABLE)
    return _t(language, NO_DATA)


def _join(text: str, note: str) -> str:
    if not note:
        return text
    if not text:
        return note
    sep = "" if text.endswith("\n") else "\n\n"
    return f"{text}{sep}{note}"


def _clip(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + "…"


def _plain(value: Any, limit: int = MAX_FIELD) -> str:
    if not isinstance(value, str):
        return ""
    text = value.replace("\x00", "").replace("\r\n", "\n")
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Cc" or ch in "\t\n")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\s+", " ", text).strip()
    return _clip(text, limit)


def normalize_host(host: str) -> str:
    """Lower-case host, without a trailing dot or a leading ``www.``."""
    text = host.strip().rstrip(".").lower()
    if text.startswith("www."):
        text = text[4:]
    with contextlib.suppress(UnicodeError, ValueError):
        text = text.encode("idna").decode("ascii")
    return text


def host_of(value: str) -> str | None:
    """The normalized host of a URL or of a bare hostname, or ``None``."""
    if not isinstance(value, str):
        return None
    text = value.strip().replace("\x00", "")
    if not text:
        return None
    if "://" in text or text.lower().startswith("//"):
        host = urlsplit(text, allow_fragments=True).hostname
        if not host:
            # urlsplit may leave a zone or odd host unparsed
            return None
        return normalize_host(host) or None
    if _looks_like_host(text):
        return normalize_host(text) or None
    return None


def _looks_like_host(text: str) -> bool:
    text = text.strip().rstrip(".")
    if re.fullmatch(_HOST_CORE, text, flags=re.IGNORECASE) is None:
        return False
    return _usable_host(text)


def _usable_host(host: str) -> bool:
    text = host.strip().rstrip(".").lower()
    if text.startswith("www."):
        text = text[4:]
    if not text or "." not in text:
        return False
    tld = text.rsplit(".", 1)[-1]
    if tld in _FILE_TLDS:
        return False
    if tld.isdigit():
        return False
    labels = text.split(".")
    return not all(part.isdigit() for part in labels)


def hosts_match(answer_host: str, result_hosts: Sequence[str]) -> bool:
    """True when ``answer_host`` is a result host, or a parent or child of one."""
    wanted = normalize_host(answer_host)
    if not wanted:
        return False
    for raw in result_hosts:
        have = normalize_host(raw)
        if not have:
            continue
        if wanted == have or wanted.endswith("." + have) or have.endswith("." + wanted):
            return True
    return False


def _safe_text(text: str) -> str:
    text = text.replace("\x00", "")
    if len(text) > MAX_ANSWER:
        text = text[:MAX_ANSWER]
    return text


def domains_in_text(text: str) -> set[str]:
    """Normalized hosts written in ``text`` as URLs, addresses, or bare names."""
    if not isinstance(text, str) or not text:
        return set()
    found: set[str] = set()
    for match in _URL_RE.finditer(text):
        host = host_of(match.group(0).rstrip(").,;]"))
        if host and _usable_host(host):
            found.add(host)
    for match in _EMAIL_RE.finditer(text):
        host = normalize_host(match.group(1))
        if host and _usable_host(host):
            found.add(host)
    for match in _HOST_RE.finditer(text):
        host = normalize_host(match.group(1))
        if host and _usable_host(host):
            found.add(host)
    return found


def _fold_name(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    text = re.sub(r"[^\w\s-]+", " ", text, flags=re.UNICODE)
    text = re.sub(r"\s+", " ", text).strip()
    return _ARTICLES.sub("", text).strip()


def source_names_in_text(text: str) -> set[str]:
    """Publication names written as ``Name (domain)`` or after a citation lead-in."""
    if not isinstance(text, str) or not text:
        return set()
    names: set[str] = set()
    for match in _NAME_DOMAIN_RE.finditer(text):
        name = _plain(match.group(1), 80)
        if name:
            names.add(name)
    for pattern in (_LEAD_RE, _BASQUE_LEAD_RE):
        for match in pattern.finditer(text):
            name = _plain(match.group(1), 80)
            if name:
                names.add(name)
    return names


def _item_blob(item: SearchItem) -> str:
    return " ".join((item.name, item.title, item.snippet, item.domain, item.url))


_CONJUNCTIONS = re.compile(
    r"^(?:but|aber|mais|ma|mas|dar|ale|však|tačiau|però|pero|baina|але|"
    r"and|und|et|e|i|ir|ta|y|și|si|a|en)\s+",
    re.IGNORECASE,
)


def _name_in_items(name: str, items: Sequence[SearchItem]) -> bool:
    folded = _CONJUNCTIONS.sub("", _fold_name(name)).strip()
    if len(folded) < 3:
        return True  # too short to judge
    for item in items:
        blob = _fold_name(_item_blob(item))
        item_name = _fold_name(item.name)
        if folded in blob or (len(item_name) >= 3 and item_name in folded):
            return True
        # A source named only by its domain.
        if folded == _fold_name(item.domain.replace(".", " ")):
            return True
        if folded == _fold_name(item.domain):
            return True
    return False


def _parse_iso(text: str) -> date | None:
    try:
        year, month, day = (int(p) for p in text.split("-"))
        return date(year, month, day)
    except ValueError:
        return None


def dates_in_text(text: str) -> set[date]:
    """Calendar dates written in ``text`` (ISO, numeric, or month names)."""
    if not isinstance(text, str) or not text:
        return set()
    found: set[date] = set()
    for match in _ISO_DATE.finditer(text):
        parsed = _parse_iso(match.group(0))
        if parsed is not None:
            found.add(parsed)
    for match in _DMY_DATE.finditer(text):
        day, month, year = (int(match.group(1)), int(match.group(2)), int(match.group(3)))
        # Prefer day-first (European); if invalid, try month-first.
        parsed = None
        for first, second in ((day, month), (month, day)):
            try:
                parsed = date(year, second, first)
                break
            except ValueError:
                continue
        if parsed is not None:
            found.add(parsed)
    for match in _MONTH_NAME_RE.finditer(text):
        month = _MONTHS[match.group(2).casefold()]
        year = int(match.group(4))
        # "12 March 2027" (group 3 empty) or "12 March 3 2027" (ignore middle).
        day = int(match.group(1))
        try:
            found.add(date(year, month, day))
        except ValueError:
            continue
    for match in _MONTH_FIRST_RE.finditer(text):
        month = _MONTHS[match.group(1).casefold()]
        day = int(match.group(2))
        year = int(match.group(3))
        try:
            found.add(date(year, month, day))
        except ValueError:
            continue
    for match in _BASQUE_DATE_RE.finditer(text):
        month = _MONTHS[match.group(2).casefold()]
        year = int(match.group(1))
        day = int(match.group(3))
        try:
            found.add(date(year, month, day))
        except ValueError:
            continue
    return found


def years_in_text(text: str) -> set[int]:
    if not isinstance(text, str) or not text:
        return set()
    return {int(match.group(1)) for match in _YEAR_RE.finditer(text)}


def contradicting_dates(items: Sequence[SearchItem]) -> frozenset[date]:
    """Dates that appear in some snippets but not others, when two sides exist."""
    per_item = [dates_in_text(" ".join((it.snippet, it.title))) for it in items]
    present = [s for s in per_item if s]
    if len(present) < 2:
        return frozenset()
    all_dates = set().union(*present)
    if len(all_dates) < 2:
        return frozenset()
    # Only treat this as a disagreement when the sides do not share a date.
    if any(a & b for i, a in enumerate(present) for b in present[i + 1 :]):
        # Shared dates: keep only dates that are unique to one side? Skip if overlap
        # of the same event date. If they overlap, this is not a clean contradiction.
        return frozenset()
    return frozenset(all_dates)


def _available_flag(results: Any) -> bool | None:
    if isinstance(results, Mapping) and "available" in results:
        flag = results.get("available")
        if flag is False:
            return False
        if flag is True:
            return True
    return None


def _raw_rows(results: Any) -> list[Any]:
    if results is None:
        return []
    if isinstance(results, Mapping):
        for key in ("results", "hits", "items"):
            rows = results.get(key)
            if isinstance(rows, list):
                return rows
        return []
    if isinstance(results, (list, tuple)):
        return list(results)
    return []


def parse_items(results: Any) -> tuple[SearchItem, ...]:
    """Normalize invented or already-fetched hits. Never invents a missing hit."""
    if _available_flag(results) is False:
        return ()
    out: list[SearchItem] = []
    for row in _raw_rows(results):
        item = _parse_item(row)
        if item is not None:
            out.append(item)
        if len(out) >= MAX_ITEMS:
            break
    return tuple(out)


def _parse_item(row: Any) -> SearchItem | None:
    if not isinstance(row, Mapping):
        return None
    url = _plain(row.get("url") or row.get("link") or "", MAX_URL)
    domain = host_of(url) if url else None
    if not domain:
        raw_domain = row.get("domain") or row.get("host") or ""
        domain = host_of(str(raw_domain)) if raw_domain else None
    if not domain:
        return None
    title = _plain(row.get("title") or "", MAX_TITLE)
    snippet = _plain(row.get("snippet") or row.get("content") or "", MAX_FIELD)
    name = _plain(row.get("name") or row.get("source") or row.get("site") or "", MAX_FIELD)
    if not name:
        name = domain
    date = _plain(row.get("published") or row.get("date") or "", 40)
    return SearchItem(title=title, name=name, domain=domain, url=url, snippet=snippet, date=date)


def _has_items(results: Any) -> bool:
    return bool(parse_items(results))


def result_domains(results: Any) -> set[str]:
    return {item.domain for item in parse_items(results)}


def _honest_texts(lang: str) -> set[str]:
    texts = {
        _fold_name(NO_RELIABLE),
        _fold_name(NO_DATA),
        _fold_name(_t(lang, NO_RELIABLE)),
        _fold_name(_t(lang, NO_DATA)),
    }
    for table in _MESSAGES.values():
        texts.add(_fold_name(table[NO_RELIABLE]))
        texts.add(_fold_name(table[NO_DATA]))
    return texts


def is_honest(text: str, lang: str = "en") -> bool:
    """True when ``text`` is the fixed 'no data' / 'no reliable answer' wording."""
    if not isinstance(text, str):
        return False
    folded = _fold_name(_safe_text(text).strip())
    if not folded:
        return False
    return folded in _honest_texts(lang)


def _item_dates(items: Sequence[SearchItem]) -> set[date]:
    found: set[date] = set()
    for item in items:
        found |= dates_in_text(" ".join((item.snippet, item.title, item.url, item.name)))
    return found


def _item_years(items: Sequence[SearchItem]) -> set[int]:
    found: set[int] = set()
    for item in items:
        found |= years_in_text(" ".join((item.snippet, item.title, item.url, item.name)))
    found |= {d.year for d in _item_dates(items)}
    return found


def check(
    answer: str,
    results: Any,
    lang: str = "en",
) -> CheckResult:
    """Inspect ``answer`` against search hits. Never calls a model.

    ``lang`` is the person's language (``uk``, ``ca@valencia``, …). The
    replacement, when present, is safe to show: the fixed honest wording, or
    the original text with a short note appended. It is never a new wording
    of the model's answer.
    """
    text = _safe_text(answer if isinstance(answer, str) else "")
    language = lang if isinstance(lang, str) and lang else "en"
    items = parse_items(results)
    issues: list[Issue] = []

    if not items:
        if is_honest(text, language) or not text.strip():
            return CheckResult(())
        issues.append(Issue(UNSUPPORTED_ANSWER, "no search data"))
        return CheckResult(tuple(issues), _t(language, NO_DATA))

    if is_honest(text, language):
        return CheckResult(())

    result_hosts = tuple(item.domain for item in items)
    invented_hosts = sorted(
        host for host in domains_in_text(text) if not hosts_match(host, result_hosts)
    )
    if invented_hosts:
        issues.append(Issue(INVENTED_DOMAIN, ", ".join(invented_hosts)))

    invented_names: list[str] = []
    cited_names = source_names_in_text(text)
    for name in sorted(cited_names, key=str.casefold):
        if not _name_in_items(name, items):
            invented_names.append(name)
    if invented_names:
        issues.append(Issue(INVENTED_SOURCE, ", ".join(invented_names)))

    known_dates = _item_dates(items)
    known_years = _item_years(items)
    extra_dates = sorted(dates_in_text(text) - known_dates)
    extra_years = sorted(
        year
        for year in years_in_text(text)
        if year not in known_years and all(d.year != year for d in known_dates)
    )
    invented_facts = [d.isoformat() for d in extra_dates] + [str(y) for y in extra_years]
    if invented_facts:
        issues.append(Issue(INVENTED_FACT, ", ".join(invented_facts)))

    sides = contradicting_dates(items)
    if sides:
        shown = dates_in_text(text)
        if not sides <= shown:
            missing = ", ".join(sorted(d.isoformat() for d in sides - shown))
            issues.append(Issue(OMITTED_CONTRADICTION, missing))

    cited_hosts = {host for host in domains_in_text(text) if hosts_match(host, result_hosts)}
    if len(cited_hosts) > MAX_FINDINGS:
        issues.append(Issue(TOO_MANY_FINDINGS, str(len(cited_hosts))))

    has_source = bool(cited_hosts) or any(_name_in_items(n, items) for n in cited_names)
    has_source = has_source or any(1 <= int(n) <= len(items) for n in _NUMBER_RE.findall(text))
    if text.strip() and not has_source and not is_honest(text, language):
        issues.append(Issue(MISSING_SOURCE, "no source named"))

    replacement: str | None = None
    blocking = {INVENTED_DOMAIN, INVENTED_SOURCE, INVENTED_FACT, UNSUPPORTED_ANSWER}
    if any(i.kind in blocking for i in issues):
        replacement = _t(language, NO_RELIABLE)
        invented = [i for i in issues if i.kind in {INVENTED_DOMAIN, INVENTED_SOURCE}]
        if invented:
            what = "; ".join(i.detail for i in invented)
            replacement = _join(replacement, _t(language, INVENTED_NOTE, what=what))
        facts = [i for i in issues if i.kind == INVENTED_FACT]
        if facts:
            what = ", ".join(i.detail for i in facts)
            replacement = _join(replacement, _t(language, FACT_NOTE, what=what))
    else:
        shown = text
        if any(i.kind == OMITTED_CONTRADICTION for i in issues):
            shown = _join(shown, _t(language, DISAGREE_NOTE))
        if any(i.kind == TOO_MANY_FINDINGS for i in issues):
            shown = _join(shown, _t(language, TOO_MANY_NOTE))
        if any(i.kind == MISSING_SOURCE for i in issues):
            shown = _join(shown, _t(language, SOURCE_NOTE))
        if shown != text:
            replacement = shown
    return CheckResult(tuple(issues), replacement)


def stream_suffix(original: str, replacement: str) -> str:
    """The chunk to yield when ``replacement`` only appends to ``original``."""
    if replacement.startswith(original) and len(replacement) > len(original):
        return replacement[len(original) :]
    return ""


def apply(
    parts: list[str],
    results: Any,
    lang: str = "en",
) -> str:
    """Update ``parts`` to the safe replacement; return the suffix to stream.

    When the fix only appends, the suffix is the new chunk. When the stored
    answer is replaced (invented sources, or no data), ``parts`` is replaced
    as a whole and an empty string is returned: what was already streamed
    cannot be taken back.
    """
    shown = "".join(parts)
    result = check(shown, results, lang)
    if result.replacement is None or result.replacement == shown:
        return ""
    extra = stream_suffix(shown, result.replacement)
    if extra:
        parts.append(extra)
        return extra
    parts[:] = [result.replacement]
    return ""


def format_item(item: SearchItem) -> str:
    """One hit as plain lines. No address: the program adds it (gloxi.sources)."""
    lines = []
    if item.title:
        lines.append(item.title)
    source = item.name
    if item.domain:
        if source and source != item.domain:
            lines.append(f"Source: {source} ({item.domain})")
        else:
            lines.append(f"Source: {item.domain}")
    lines.append(f"Date: {item.date or 'unknown'}")
    if item.snippet:
        lines.append(f"Snippet: {item.snippet}")
    return "\n".join(lines) if lines else item.domain


def format_items(items: Sequence[SearchItem], start: int = 1) -> str:
    """The hits as a numbered plain-text list, or an honest empty note."""
    rows = [format_item(item) for item in items]
    if not rows:
        return NO_DATA
    return "\n\n".join(f"[{i}] {row}" for i, row in enumerate(rows, start=start))


def for_model(
    results: Any = None,
    *,
    lang: str = "en",
    source: str = FUNCTION_NAME,
    warnings: Sequence[str] = (),
    start: int = 1,
) -> str:
    """The function result for the model's history: header, frame, rules."""
    available = _available_flag(results)
    items = parse_items(results)
    language = lang if isinstance(lang, str) else "en"
    if available is False or not items:
        body = NO_DATA
        if isinstance(results, Mapping) and isinstance(results.get("message"), str):
            message = _plain(results.get("message"), MAX_TITLE)
            if message:
                body = message
        header: dict[str, Any] = {
            "status": "done",
            "external_data": True,
            "note": EXTERNAL_NOTE,
            "available": False,
        }
        if isinstance(results, Mapping) and results.get("reason"):
            header["reason"] = str(results.get("reason"))
        if warnings:
            header["warnings"] = [str(w) for w in warnings]
        return (
            json.dumps(header, ensure_ascii=False)
            + "\n"
            + wrap_data(body, source=source or FUNCTION_NAME)
            + "\n"
            + _t(language, SAY_NO_DATA)
        )
    header = {
        "status": "done",
        "external_data": True,
        "note": EXTERNAL_NOTE,
    }
    if warnings:
        header["warnings"] = [str(w) for w in warnings]
    return (
        json.dumps(header, ensure_ascii=False)
        + "\n"
        + wrap_data(format_items(items, start), source=source or FUNCTION_NAME)
        + "\n"
        + rules(language)
        + f" {CITE_NOTE}"
    )


def for_model_from_result(
    result: Any,
    *,
    lang: str = "en",
    source: str = FUNCTION_NAME,
    warnings: Sequence[str] = (),
    start: int = 1,
) -> str:
    """Frame a ``web_search`` result dict, or an honest 'no data' record."""
    if not isinstance(result, dict):
        return for_model(
            {"available": False, "reason": "bad_response"},
            lang=lang,
            source=source,
            warnings=warnings,
        )
    return for_model(result, lang=lang, source=source, warnings=warnings, start=start)


# A real frame has attributes (source, nonce). The status note mentions the
# bare tag name, which must not be treated as an opening marker.
_FRAME_OPEN = re.compile(r"<external-data\s+[^>]*>")


def _frame_open(text: str, pos: int = 0) -> re.Match[str] | None:
    return _FRAME_OPEN.search(text, pos)


def _frame_bounds(text: str, start: int) -> tuple[int, int] | None:
    """Start and end of the frame at ``start``, using the opening nonce."""
    open_end = text.find(">", start)
    if open_end < 0:
        return None
    head = text[start : open_end + 1]
    nonce = re.search(r'nonce="([^"]+)"', head)
    if nonce:
        closer = f'</external-data nonce="{nonce.group(1)}">'
        end = text.find(closer, open_end)
        if end >= 0:
            return start, end + len(closer)
    close = text.find("</external-data", open_end)
    if close < 0:
        return None
    end = text.find(">", close)
    if end < 0:
        return None
    return start, end + 1


def inside_frame(framed: str) -> str:
    """The text inside the first ``<external-data>`` block, or empty."""
    match = _frame_open(framed)
    if match is None:
        return ""
    start = match.start()
    open_end = match.end() - 1  # the '>'
    bounds = _frame_bounds(framed, start)
    if bounds is None:
        return ""
    close = framed.rfind("</external-data", start, bounds[1])
    if close < 0:
        return ""
    return framed[open_end + 1 : close]


def outside_frames(framed: str) -> str:
    """Trusted text: everything not inside an ``<external-data>`` block."""
    parts: list[str] = []
    pos = 0
    while True:
        match = _frame_open(framed, pos)
        if match is None:
            parts.append(framed[pos:])
            break
        start = match.start()
        parts.append(framed[pos:start])
        bounds = _frame_bounds(framed, start)
        if bounds is None:
            break
        pos = bounds[1]
    return "".join(parts)


def results_from_outcome(payload: Any) -> Any:
    """Items from a tool result dict, or an unavailable record."""
    if isinstance(payload, (list, tuple)):
        return list(payload)
    if isinstance(payload, Mapping):
        return payload
    return {"available": False, "reason": "bad_response"}


__all__ = (
    "DISAGREE_NOTE",
    "FACT_NOTE",
    "FLAG_ENV",
    "FUNCTION_NAME",
    "INVENTED_DOMAIN",
    "INVENTED_FACT",
    "INVENTED_NOTE",
    "INVENTED_SOURCE",
    "MAX_FINDINGS",
    "MIN_FINDINGS",
    "MISSING_SOURCE",
    "NO_DATA",
    "NO_RELIABLE",
    "OMITTED_CONTRADICTION",
    "RULES",
    "SAY_NO_DATA",
    "SOURCE_NOTE",
    "TOO_MANY_FINDINGS",
    "TOO_MANY_NOTE",
    "UNSUPPORTED_ANSWER",
    "CheckResult",
    "Issue",
    "SearchItem",
    "apply",
    "check",
    "contradicting_dates",
    "dates_in_text",
    "domains_in_text",
    "enabled",
    "for_model",
    "for_model_from_result",
    "format_item",
    "format_items",
    "honest",
    "host_of",
    "hosts_match",
    "inside_frame",
    "is_honest",
    "normalize_host",
    "outside_frames",
    "parse_items",
    "result_domains",
    "results_from_outcome",
    "rules",
    "source_names_in_text",
    "stream_suffix",
)
