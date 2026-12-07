# SPDX-License-Identifier: Apache-2.0
"""Pick and compress a list of news headlines (D135).

This module does not fetch feeds. It ranks invented or already-fetched
items: it drops near-duplicate titles, keeps only headlines inside a
"today" / "last 24 hours" / "last week" window in the person's time
zone, and picks a balanced set with at most three lines per source.

A query such as "what's new in Ukraine" selects sources in language
``uk``; "what's in Germany" selects ``de``. The country dictionary
covers Vilna's fifteen languages. Network titles are untrusted data:
they are never executed, and missing or empty input becomes an honest
"no data" result — headlines are never invented.

People-facing phrases are English gettext keys. The module stands
alone on a clean main: it does not import the news client (D132) or
the source catalogue (D134).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from difflib import SequenceMatcher
from gettext import gettext as _
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# The fifteen languages of Vilna (interface and tests).
LANGUAGES: tuple[str, ...] = (
    "uk",
    "en",
    "es",
    "pl",
    "de",
    "fr",
    "it",
    "ro",
    "cs",
    "lt",
    "ca",
    "ca@valencia",
    "gl",
    "eu",
    "pt",
)

WINDOWS: tuple[str, ...] = ("today", "24h", "week")
DEFAULT_TIMEZONE = "UTC"
DEFAULT_LIMIT = 20
MIN_LIMIT = 1
MAX_LIMIT = 20
# The brief: at most three lines per source.
MAX_PER_SOURCE = 3

# Near-duplicate titles (syndication, punctuation, a short suffix).
SIMILAR_RATIO = 0.86
SIMILAR_JACCARD = 0.82
# Short titles only match when the normalised form is identical.
MIN_SIMILAR_LEN = 12
PREFIX_RATIO = 0.75

# Token length used when comparing titles as bags of words.
_MIN_TOKEN = 2

NO_DATA = _("No news data.")
NONE_IN_WINDOW = _("No headlines in that period.")

# Control, surrogate and bidi-mark characters are stripped for comparison
# (and from returned titles, so they cannot steer a terminal or a model).
_UNSAFE = re.compile(
    r"[\u0000-\u0008\u000a-\u001f\u007f-\u009f"
    r"\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]"
)
_NON_WORD = re.compile(r"[^\w\s]+", re.UNICODE)
_SPACES = re.compile(r"\s+", re.UNICODE)
# A trailing " - Source" / " | Source" suffix, only when it is short.
_SUFFIX = re.compile(r"\s+[-–—|:]\s+[^\s].{0,40}$")


class RankError(Exception):
    """Bad arguments from the caller, not a missing headline."""


@dataclass(frozen=True)
class Headline:
    """One already-fetched item. Times must be timezone-aware to enter a window."""

    title: str
    source_id: str
    published: datetime | None = None
    source: str = ""
    language: str = ""
    country: str = ""
    link: str = ""


@dataclass(frozen=True)
class Query:
    """What a person's request asks for: a time window and/or a place."""

    window: str | None = None
    source_language: str | None = None
    source_country: str | None = None
    raw: str = ""


@dataclass(frozen=True)
class Place:
    """A country or region and the language of its sources in the catalogue."""

    language: str
    country: str
    names: tuple[str, ...]


def _fold(text: str) -> str:
    """Case-fold and strip diacritics, for matching names and window phrases."""
    nfkd = unicodedata.normalize("NFKD", text)
    stripped = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return unicodedata.normalize("NFC", stripped).casefold()


def _clean_text(value: str, *, max_len: int = 500) -> str:
    """Keep visible text only; titles stay data, not instructions."""
    if not isinstance(value, str):
        return ""
    text = _UNSAFE.sub("", value).replace("\t", " ").replace("\r", " ")
    text = _SPACES.sub(" ", text).strip()
    if len(text) > max_len:
        text = text[:max_len].rstrip()
    return text


def normalize_title(title: str) -> str:
    """A comparison key: case, diacritics, punctuation and a short suffix."""
    text = _clean_text(title)
    if not text:
        return ""
    folded = _fold(text)
    folded = _SUFFIX.sub("", folded).strip()
    folded = _NON_WORD.sub(" ", folded)
    return _SPACES.sub(" ", folded).strip()


def _tokens(normalised: str) -> frozenset[str]:
    """Words used for a bag-of-words comparison.

    Single-character tokens are dropped, except digits: "bulletin 1" and
    "bulletin 2" must stay different stories.
    """
    out: list[str] = []
    for part in normalised.split():
        if len(part) >= _MIN_TOKEN or any(ch.isdigit() for ch in part):
            out.append(part)
    return frozenset(out)


def titles_similar(left: str, right: str) -> bool:
    """True when two titles are the same story, not merely a shared word."""
    a = normalize_title(left)
    b = normalize_title(right)
    if not a or not b:
        return False
    if a == b:
        return True
    if min(len(a), len(b)) < MIN_SIMILAR_LEN:
        return False
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return False
    digits_a = {tok for tok in ta if any(ch.isdigit() for ch in tok)}
    digits_b = {tok for tok in tb if any(ch.isdigit() for ch in tok)}
    if digits_a != digits_b:
        return False
    shorter, longer = (a, b) if len(a) <= len(b) else (b, a)
    if shorter in longer and len(shorter) / len(longer) >= PREFIX_RATIO:
        return True
    jaccard = len(ta & tb) / len(ta | tb)
    ratio = SequenceMatcher(None, a, b).ratio()
    # A high edit ratio alone is not enough: "Neriva … budget" and
    # "Pridava … budget" look almost the same but are different stories.
    if jaccard >= SIMILAR_JACCARD and ratio >= 0.72:
        return True
    return ratio >= SIMILAR_RATIO and jaccard >= SIMILAR_JACCARD


# ---------------------------------------------------------------------------
# Country / region dictionary (source language, not the person's UI language)
# ---------------------------------------------------------------------------
# Names are given in Vilna's fifteen languages, including common grammatical
# cases for Slavic languages (queries say "in Ukraine", "в Україні").
# Historical "Галичина" (Halychyna in Ukraine) is *not* mapped to Galician
# sources; Spanish Galicia is "Галісія" / "Galiza".


def _place(language: str, country: str, *names: str) -> Place:
    unique: list[str] = []
    seen: set[str] = set()
    for name in names:
        text = name.strip()
        if not text:
            continue
        key = _fold(text)
        if key and key not in seen:
            seen.add(key)
            unique.append(text)
    return Place(language=language, country=country, names=tuple(unique))


PLACES: tuple[Place, ...] = (
    _place(
        "uk",
        "UA",
        "Ukraine",
        "Україна",
        "України",
        "Україні",
        "Україною",
        "Ucrania",
        "Ukraina",
        "Ukrainie",
        "Ukrainy",
        "Ucraina",
        "Ukrajina",
        "Ukrajině",
        "Ukrajiny",
        "Ukrajinu",
        "Ukrainoje",
        "Ukrainos",
        "Ucraïna",
        "Ucraína",
        "Ucrânia",
    ),
    _place(
        "de",
        "DE",
        "Germany",
        "Deutschland",
        "Німеччина",
        "Німеччини",
        "Німеччині",
        "Німеччиною",
        "Alemania",
        "Niemcy",
        "Niemczech",
        "Niemiec",
        "Allemagne",
        "Germania",
        "Německo",
        "Německu",
        "Německa",
        "Vokietija",
        "Vokietijoje",
        "Vokietijos",
        "Alemanya",
        "Alemaña",
        "Alemanian",
        "Alemania",
        "Alemanian",
        "Alemaniatik",
        "Alemaniar",
        "Alemanian",
        "Alemanian",
        "Alemanian",
        "Alemania",
        "Alemanha",
    ),
    _place(
        "en",
        "GB",
        "United Kingdom",
        "Great Britain",
        "Britain",
        "England",
        "the UK",
        "the U.K.",
        "UK",
        "U.K.",
        "GB",
        "Велика Британія",
        "Великої Британії",
        "Великій Британії",
        "Великою Британією",
        "Великобританія",
        "Великобританії",
        "Reino Unido",
        "Gran Bretaña",
        "Inglaterra",
        "Wielka Brytania",
        "Wielkiej Brytanii",
        "Anglia",
        "Anglii",
        "Vereinigtes Königreich",
        "Vereinigten Königreich",
        "Vereinigtem Königreich",
        "Großbritannien",
        "Grossbritannien",
        "England",
        "Royaume-Uni",
        "Grande-Bretagne",
        "Angleterre",
        "Regno Unito",
        "Gran Bretagna",
        "Inghilterra",
        "Regatul Unit",
        "Marea Britanie",
        "Anglia",
        "Spojené království",
        "Spojeném království",
        "Spojeného království",
        "Velká Británie",
        "Británie",
        "Anglie",
        "Jungtinė Karalystė",
        "Jungtinėje Karalystėje",
        "Jungtinės Karalystės",
        "Anglija",
        "Anglijoje",
        "Regne Unit",
        "Gran Bretanya",
        "Anglaterra",
        "Erresuma Batua",
        "Erresuma Batuan",
        "Ingalaterra",
        "Reino Unido",
        "Grã-Bretanha",
        "Gra-Bretanha",
        "Inglaterra",
    ),
    _place(
        "es",
        "ES",
        "Spain",
        "Іспанія",
        "Іспанії",
        "Іспанією",
        "España",
        "Hispania",
        "Hiszpania",
        "Hiszpanii",
        "Spanien",
        "Espagne",
        "Spagna",
        "Spania",
        "Spaniei",
        "Španělsko",
        "Španělsku",
        "Španělska",
        "Ispanija",
        "Ispanijoje",
        "Ispanijos",
        "Espanya",
        "Espainia",
        "Espainian",
        "Espanha",
    ),
    _place(
        "pl",
        "PL",
        "Poland",
        "Польща",
        "Польщі",
        "Польщею",
        "Polonia",
        "Polska",
        "Polsce",
        "Polski",
        "Polen",
        "Pologne",
        "Polonia",
        "Polonia",
        "Polsko",
        "Polsku",
        "Polska",
        "Lenkija",
        "Lenkijoje",
        "Lenkijos",
        "Polònia",
        "Polonia",
        "Polonia",
        "Polonia",
        "Polónia",
        "Polônia",
    ),
    _place(
        "fr",
        "FR",
        "France",
        "Франція",
        "Франції",
        "Францією",
        "Francia",
        "Francja",
        "Francji",
        "Frankreich",
        "France",
        "Francia",
        "Franța",
        "Franţei",
        "Frantei",
        "Francie",
        "Francii",
        "Francie",
        "Prancūzija",
        "Prancūzijoje",
        "Prancūzijos",
        "França",
        "França",
        "Frantzia",
        "Frantzian",
        "França",
    ),
    _place(
        "it",
        "IT",
        "Italy",
        "Італія",
        "Італії",
        "Італією",
        "Italia",
        "Włochy",
        "Włoszech",
        "Włoch",
        "Italien",
        "Italie",
        "Italia",
        "Italia",
        "Italiei",
        "Itálie",
        "Itálii",
        "Italija",
        "Italijoje",
        "Italijos",
        "Itàlia",
        "Italia",
        "Italia",
        "Itália",
    ),
    _place(
        "ro",
        "RO",
        "Romania",
        "Румунія",
        "Румунії",
        "Румунією",
        "Rumanía",
        "Rumunia",
        "Rumunii",
        "Rumänien",
        "Roumanie",
        "Romania",
        "România",
        "României",
        "Rumunsko",
        "Rumunsku",
        "Rumunija",
        "Rumunijoje",
        "Rumunijos",
        "Romania",
        "Romania",
        "Errumania",
        "Errumanian",
        "Roménia",
        "Romênia",
    ),
    _place(
        "cs",
        "CZ",
        "Czech Republic",
        "Czechia",
        "Чехія",
        "Чехії",
        "Чехією",
        "Chequia",
        "República Checa",
        "Czechy",
        "Czechach",
        "Czech",
        "Tschechien",
        "Tschechische Republik",
        "Tchéquie",
        "République tchèque",
        "Repubblica Ceca",
        "Cechia",
        "Cehia",
        "Republica Cehă",
        "Česko",
        "Česku",
        "Česka",
        "Česká republika",
        "České republice",
        "Česko",
        "Čekija",
        "Čekijoje",
        "Čekijos",
        "Txèquia",
        "República Txeca",
        "Chequia",
        "República Checa",
        "Txekia",
        "Txekiar Errepublika",
        "Chéquia",
        "República Checa",
    ),
    _place(
        "lt",
        "LT",
        "Lithuania",
        "Литва",
        "Литви",
        "Литві",
        "Литвою",
        "Lituania",
        "Litwa",
        "Litwie",
        "Litwy",
        "Litauen",
        "Lituanie",
        "Lituania",
        "Lituania",
        "Lituaniei",
        "Litva",
        "Litvě",
        "Litvy",
        "Lietuva",
        "Lietuvoje",
        "Lietuvos",
        "Lituània",
        "Lituania",
        "Lituania",
        "Lituania",
        "Lituânia",
    ),
    _place(
        "ca",
        "ES-CT",
        "Catalonia",
        "Каталонія",
        "Каталонії",
        "Каталонією",
        "Cataluña",
        "Catalunya",
        "Katalonia",
        "Katalonii",
        "Katalonien",
        "Catalogne",
        "Catalogna",
        "Catalonia",
        "Catalonia",
        "Katalánsko",
        "Katalánsku",
        "Katalánska",
        "Katalonija",
        "Katalonijoje",
        "Katalonijos",
        "Catalunya",
        "Catalunya",
        "Cataluña",
        "Katalunia",
        "Katalunian",
        "Catalunha",
    ),
    _place(
        "ca@valencia",
        "ES-VC",
        "Valencian Community",
        "Comunidad Valenciana",
        "Comunitat Valenciana",
        "País Valenciano",
        "País Valencià",
        "Pays valencien",
        "Communauté valencienne",
        "Comunità Valenciana",
        "Comunitatea Valenciană",
        "Valencijské společenství",
        "Valencijském společenství",
        "Valencijského společenství",
        "Valensijos bendrija",
        "Valensijos bendrijoje",
        "Valensijos bendrijos",
        "Comunidade Valenciana",
        "Valentziako Erkidegoa",
        "Valentziako Erkidegoan",
        "Comunitat Valenciana",
        "Валенсійська спільнота",
        "Валенсійської спільноти",
        "Валенсійській спільноті",
        "Walencka Wspólnota",
        "Wspólnota Walencka",
        "Wspólnocie Walenckiej",
        "Wspólnoty Walenckiej",
        "Valencianische Gemeinschaft",
        "Valencianischen Gemeinschaft",
        "Valencianischer Gemeinschaft",
        # The city and the community share the name; sources are Valencian.
        "Valencia",
        "València",
        "Валенсія",
        "Валенсії",
        "Валенсією",
        "Walencja",
        "Walencji",
    ),
    _place(
        "gl",
        "ES-GA",
        "Galiza",
        # Ukrainian "Галісія" is the Spanish region. "Галичина" is not.
        "Галісія",
        "Галісії",
        "Галісією",
        "Galicia",
        "Galicien",
        "Galice",
        "Galizia",
        "Galiția",
        "Galicie",
        "Galicija",
        "Galicijoje",
        "Galicji",
        "Galicii",
        "Galícia",
        "Galiza",
        "Galizia",
        "Galizia",
    ),
    _place(
        "eu",
        "ES-PV",
        "Basque Country",
        "Euskadi",
        "Euskal Herria",
        "País Vasco",
        "Pays basque",
        "País Basc",
        "Baskenland",
        "Paese Basco",
        "Țara Bascilor",
        "Tara Bascilor",
        "Baskicko",
        "Baskicku",
        "Baskija",
        "Baskijoje",
        "Euskal Herria",
        "Euskal Herrian",
        "Euskadi",
        "Euskadin",
        "País Vasco",
        "País Basco",
        "Країна Басків",
        "Країни Басків",
        "Країні Басків",
        "Kraj Basków",
        "Kraju Basków",
    ),
    _place(
        "pt",
        "PT",
        "Portugal",
        "Португалія",
        "Португалії",
        "Португалією",
        "Portugal",
        "Portugalia",
        "Portugalii",
        "Portugal",
        "Portugal",
        "Portogallo",
        "Portugalia",
        "Portugaliei",
        "Portugalsko",
        "Portugalsku",
        "Portugalija",
        "Portugalijoje",
        "Portugalijos",
        "Portugal",
        "Portugal",
        "Portugal",
        "Portugal",
        "Portugalen",
    ),
)


def _phrase_index() -> tuple[tuple[str, Place], ...]:
    """Longer place names first, so 'United Kingdom' wins over 'Kingdom'."""
    rows: list[tuple[str, Place]] = []
    seen: set[tuple[str, str]] = set()
    for place in PLACES:
        for name in place.names:
            key = _fold(name)
            ident = (key, place.language)
            if ident in seen:
                continue
            seen.add(ident)
            rows.append((key, place))
    rows.sort(key=lambda row: (-len(row[0]), row[1].language, row[1].country))
    return tuple(rows)


_PHRASES: tuple[tuple[str, Place], ...] = _phrase_index()


def place_for_name(name: str) -> Place | None:
    """Look up one country or region name (any of the fifteen languages)."""
    key = _fold(_clean_text(name))
    if not key:
        return None
    for phrase, place in _PHRASES:
        if phrase == key:
            return place
    return None


def place_in_text(text: str) -> Place | None:
    """The first (longest) country or region named in a request."""
    folded = _fold(_clean_text(text))
    if not folded:
        return None
    for phrase, place in _PHRASES:
        if not phrase:
            continue
        if re.search(rf"(?<![\w]){re.escape(phrase)}(?![\w])", folded):
            return place
    return None


# ---------------------------------------------------------------------------
# Time-window phrases in the fifteen languages
# ---------------------------------------------------------------------------
# More specific phrases (24 hours) are tried before "today" and "week".

_WINDOW_PHRASES: tuple[tuple[str, str], ...] = (
    # 24 hours — "за добу" / "últimas 24 horas" / "last 24 hours"
    ("24h", "last 24 hours"),
    ("24h", "past 24 hours"),
    ("24h", "last 24 hrs"),
    ("24h", "last 24hrs"),
    ("24h", "last 24 h"),
    ("24h", "last 24h"),
    ("24h", "in the last 24 hours"),
    ("24h", "in the past 24 hours"),
    ("24h", "за 24 години"),
    ("24h", "за 24 год"),
    ("24h", "за останні 24 години"),
    ("24h", "останні 24 години"),
    ("24h", "за добу"),
    ("24h", "за останню добу"),
    ("24h", "últimas 24 horas"),
    ("24h", "ultimas 24 horas"),
    ("24h", "últimas 24 h"),
    ("24h", "últimas veinticuatro horas"),
    ("24h", "nas últimas 24 horas"),
    ("24h", "nas ultimas 24 horas"),
    ("24h", "últimas 24 horas"),
    ("24h", "ostatnie 24 godziny"),
    ("24h", "ostatnich 24 godzin"),
    ("24h", "w ciągu 24 godzin"),
    ("24h", "ostatnia doba"),
    ("24h", "ostatnią dobę"),
    ("24h", "letzten 24 stunden"),
    ("24h", "letzte 24 stunden"),
    ("24h", "in den letzten 24 stunden"),
    ("24h", "dernières 24 heures"),
    ("24h", "dernieres 24 heures"),
    ("24h", "dernières vingt-quatre heures"),
    ("24h", "ces dernières 24 heures"),
    ("24h", "ultime 24 ore"),
    ("24h", "ultime ventiquattro ore"),
    ("24h", "nelle ultime 24 ore"),
    ("24h", "ultimele 24 de ore"),
    ("24h", "ultimele 24 ore"),
    ("24h", "în ultimele 24 de ore"),
    ("24h", "in ultimele 24 de ore"),
    ("24h", "posledních 24 hodin"),
    ("24h", "za posledních 24 hodin"),
    ("24h", "poslednich 24 hodin"),
    ("24h", "paskutines 24 valandas"),
    ("24h", "per 24 valandas"),
    ("24h", "per paskutines 24 valandas"),
    ("24h", "últimes 24 hores"),
    ("24h", "ultimes 24 hores"),
    ("24h", "les últimes 24 hores"),
    ("24h", "azken 24 orduetan"),
    ("24h", "azken 24 ordu"),
    ("24h", "azken 24 orduetan"),
    ("24h", "últimas 24 horas"),
    # today
    ("today", "сьогодні"),
    ("today", "за сьогодні"),
    ("today", "сьогоднішні"),
    ("today", "сьогоднішніх"),
    ("today", "today"),
    ("today", "today's"),
    ("today", "todays"),
    ("today", "hoy"),
    ("today", "de hoy"),
    ("today", "dzisiaj"),
    ("today", "dziś"),
    ("today", "dzis"),
    ("today", "heute"),
    ("today", "aujourd'hui"),
    ("today", "aujourdhui"),
    ("today", "aujourd hui"),
    ("today", "oggi"),
    ("today", "di oggi"),
    ("today", "astăzi"),
    ("today", "astazi"),
    ("today", "azi"),
    ("today", "dnes"),
    ("today", "dneska"),
    ("today", "šiandien"),
    ("today", "siandien"),
    ("today", "avui"),
    ("today", "d'avui"),
    ("today", "hui"),
    ("today", "hoxe"),
    ("today", "gaur"),
    ("today", "hoje"),
    ("today", "de hoje"),
    # week — "за тиждень" / "last week" / "esta semana"
    ("week", "last week"),
    ("week", "past week"),
    ("week", "this week"),
    ("week", "the last week"),
    ("week", "in the last week"),
    ("week", "in the past week"),
    ("week", "over the week"),
    ("week", "this week's"),
    ("week", "за тиждень"),
    ("week", "за останній тиждень"),
    ("week", "цього тижня"),
    ("week", "останній тиждень"),
    ("week", "протягом тижня"),
    ("week", "última semana"),
    ("week", "ultima semana"),
    ("week", "esta semana"),
    ("week", "de la semana"),
    ("week", "en la última semana"),
    ("week", "en la ultima semana"),
    ("week", "w tym tygodniu"),
    ("week", "ostatni tydzień"),
    ("week", "ostatnim tygodniu"),
    ("week", "w ostatnim tygodniu"),
    ("week", "przez tydzień"),
    ("week", "przez tydzien"),
    ("week", "letzte woche"),
    ("week", "letzten woche"),
    ("week", "in der letzten woche"),
    ("week", "diese woche"),
    ("week", "dieser woche"),
    ("week", "la semaine dernière"),
    ("week", "la semaine derniere"),
    ("week", "cette semaine"),
    ("week", "de la semaine"),
    ("week", "settimana scorsa"),
    ("week", "questa settimana"),
    ("week", "ultima settimana"),
    ("week", "nell'ultima settimana"),
    ("week", "săptămâna trecută"),
    ("week", "saptamana trecuta"),
    ("week", "săptămâna aceasta"),
    ("week", "saptamana aceasta"),
    ("week", "ultima săptămână"),
    ("week", "ultima saptamana"),
    ("week", "în ultima săptămână"),
    ("week", "minulý týden"),
    ("week", "minuly tyden"),
    ("week", "tento týden"),
    ("week", "tento tyden"),
    ("week", "za týden"),
    ("week", "za tyden"),
    ("week", "poslední týden"),
    ("week", "posledni tyden"),
    ("week", "v posledním týdnu"),
    ("week", "praėjusią savaitę"),
    ("week", "praejusia savaite"),
    ("week", "šią savaitę"),
    ("week", "sia savaite"),
    ("week", "per savaitę"),
    ("week", "per savaite"),
    ("week", "la setmana passada"),
    ("week", "aquesta setmana"),
    ("week", "esta setmana"),
    ("week", "a semana pasada"),
    ("week", "esta semana"),
    ("week", "azken astean"),
    ("week", "aste honetan"),
    ("week", "semana passada"),
    ("week", "esta semana"),
    ("week", "última semana"),
    ("week", "na última semana"),
    ("week", "na ultima semana"),
)


def _window_index() -> tuple[tuple[str, str], ...]:
    rows = [(_fold(phrase), kind) for kind, phrase in _WINDOW_PHRASES]
    rows.sort(key=lambda row: -len(row[0]))
    return tuple(rows)


_WINDOWS: tuple[tuple[str, str], ...] = _window_index()


def window_in_text(text: str) -> str | None:
    """Detect 'today', '24h' or 'week' in a request; more specific wins."""
    folded = _fold(_clean_text(text))
    if not folded:
        return None
    # Longer phrases first, so "last 24 hours" wins over a bare "hour"
    # and "letzte 24 stunden" is not reduced to a later "heute".
    for phrase, kind in _WINDOWS:
        if re.search(rf"(?<![\w]){re.escape(phrase)}(?![\w])", folded):
            return kind
    return None


def parse_query(text: str) -> Query:
    """Read a time window and a place out of a person's request."""
    raw = text if isinstance(text, str) else ""
    place = place_in_text(raw)
    return Query(
        window=window_in_text(raw),
        source_language=place.language if place else None,
        source_country=place.country if place else None,
        raw=raw,
    )


def source_language_for_query(text: str) -> str | None:
    """'what's new in Ukraine' → 'uk'; 'what's in Germany' → 'de'."""
    return parse_query(text).source_language


# ---------------------------------------------------------------------------
# Time windows in the person's zone
# ---------------------------------------------------------------------------


def check_timezone(name: Any) -> ZoneInfo:
    if name is None or name == "":
        name = DEFAULT_TIMEZONE
    if not isinstance(name, str) or len(name) > 64:
        raise RankError("timezone must be an IANA time zone name")
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise RankError("timezone must be an IANA time zone name") from exc


def check_window(value: Any) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or value not in WINDOWS:
        raise RankError("window must be 'today', '24h' or 'week'")
    return value


def check_limit(value: Any) -> int:
    if value is None:
        return DEFAULT_LIMIT
    if isinstance(value, bool) or not isinstance(value, int):
        raise RankError("limit must be a whole number from 1 to 20")
    if not MIN_LIMIT <= value <= MAX_LIMIT:
        raise RankError("limit must be a whole number from 1 to 20")
    return value


def aware_now(now: datetime | None, zone: ZoneInfo) -> datetime:
    """A comparable 'now' in ``zone``. A naive datetime is not given a zone."""
    if now is None:
        return datetime.now(zone)
    if now.tzinfo is None:
        raise RankError("now must be a timezone-aware datetime")
    try:
        return now.astimezone(zone)
    except (OverflowError, ValueError, OSError) as exc:
        raise RankError("the time cannot be shown in that time zone") from exc


def window_start(kind: str, now: datetime) -> datetime:
    """Inclusive start of the window, in the zone of ``now``."""
    if kind == "today":
        return datetime.combine(now.date(), time.min, tzinfo=now.tzinfo)
    # Subtract elapsed time in UTC so a long or short clock-change day
    # still means 24 hours or 7 days, not 24 or 7 local wall-clock hours.
    if kind == "24h":
        start = now.astimezone(UTC) - timedelta(hours=24)
        return start.astimezone(now.tzinfo)
    if kind == "week":
        start = now.astimezone(UTC) - timedelta(days=7)
        return start.astimezone(now.tzinfo)
    raise RankError("window must be 'today', '24h' or 'week'")


def in_window(
    published: datetime | None,
    kind: str,
    now: datetime,
) -> bool:
    """True when ``published`` falls in the window ending at ``now``.

    Items with no time, or a naive time, are left out: we do not invent
    that they are recent. Future times are also left out.
    """
    if published is None or published.tzinfo is None:
        return False
    try:
        start = window_start(kind, now)
        local = published.astimezone(now.tzinfo)
    except (OverflowError, ValueError, OSError):
        return False
    return start <= local <= now


def format_time(value: datetime, zone: ZoneInfo) -> str:
    try:
        local = value.astimezone(zone)
    except (OverflowError, ValueError, OSError) as exc:
        raise RankError("the time cannot be shown in that time zone") from exc
    return local.isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# Items, deduplication, balanced pick
# ---------------------------------------------------------------------------


def _parse_published(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value
    if not isinstance(value, str) or len(value) > 64:
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        found = datetime.fromisoformat(text)
    except ValueError:
        return None
    return found


def as_headline(item: Headline | dict[str, Any]) -> Headline | None:
    """Accept a Headline or a dict (including D132 headline rows)."""
    if isinstance(item, Headline):
        title = _clean_text(item.title)
        source_id = _clean_text(item.source_id, max_len=80)
        if not title or not source_id:
            return None
        return Headline(
            title=title,
            source_id=source_id,
            published=item.published,
            source=_clean_text(item.source, max_len=200),
            language=_clean_text(item.language, max_len=32),
            country=_clean_text(item.country, max_len=16).upper(),
            link=_clean_text(item.link, max_len=2048),
        )
    if not isinstance(item, dict):
        return None
    title = _clean_text(item.get("title") or "")
    source_id = _clean_text(
        item.get("source_id") or item.get("sourceId") or "",
        max_len=80,
    )
    if not title or not source_id:
        return None
    source = item.get("source") or item.get("source_name") or ""
    language = item.get("language") or item.get("lang") or ""
    country = item.get("country") or ""
    link = item.get("link") or item.get("url") or ""
    published = _parse_published(item.get("published") or item.get("time"))
    return Headline(
        title=title,
        source_id=source_id,
        published=published,
        source=_clean_text(str(source) if source is not None else "", max_len=200),
        language=_clean_text(str(language) if language is not None else "", max_len=32),
        country=_clean_text(str(country) if country is not None else "", max_len=16).upper(),
        link=_clean_text(str(link) if link is not None else "", max_len=2048),
    )


def load_headlines(items: Iterable[Headline | dict[str, Any]]) -> list[Headline]:
    """Skip empty or unusable rows; never invent a replacement title."""
    out: list[Headline] = []
    for item in items:
        headline = as_headline(item)
        if headline is not None:
            out.append(headline)
    return out


def same_language(value: str, wanted: str) -> bool:
    return value.casefold() == wanted.casefold()


def matching_language(
    items: Sequence[Headline],
    language: str | None,
) -> list[Headline]:
    if not language:
        return list(items)
    return [item for item in items if same_language(item.language, language)]


def matching_window(
    items: Sequence[Headline],
    kind: str | None,
    now: datetime,
) -> list[Headline]:
    if not kind:
        return list(items)
    return [item for item in items if in_window(item.published, kind, now)]


def _time_key(item: Headline) -> tuple[int, float]:
    if item.published is None or item.published.tzinfo is None:
        return (1, 0.0)
    try:
        return (0, -item.published.timestamp())
    except (OverflowError, ValueError, OSError):
        return (1, 0.0)


def dedupe(items: Sequence[Headline]) -> list[Headline]:
    """Drop later copies of the same story (normalised title or similarity).

    The incoming order should already be newest-first: the first item of
    a near-duplicate group is kept.
    """
    kept: list[Headline] = []
    keys: list[str] = []
    for item in items:
        key = normalize_title(item.title)
        if not key:
            continue
        duplicate = False
        for old, held in zip(keys, kept, strict=True):
            if key == old or titles_similar(item.title, held.title):
                duplicate = True
                break
        if duplicate:
            continue
        kept.append(item)
        keys.append(key)
    return kept


def pick(
    items: Sequence[Headline],
    *,
    limit: int = DEFAULT_LIMIT,
    max_per_source: int = MAX_PER_SOURCE,
) -> list[Headline]:
    """Balanced pick across sources, at most three lines per source."""
    wanted = check_limit(limit)
    cap = MAX_PER_SOURCE
    if (
        isinstance(max_per_source, int)
        and not isinstance(max_per_source, bool)
        and 1 <= max_per_source < cap
    ):
        cap = max_per_source
    groups: dict[str, list[Headline]] = {}
    order: list[str] = []
    for item in items:
        bucket = groups.setdefault(item.source_id, [])
        if len(bucket) >= cap:
            continue
        if not bucket:
            order.append(item.source_id)
        bucket.append(item)

    # Source order: the source whose newest kept item is most recent first,
    # then the original first-seen order for ties.
    def source_key(source_id: str) -> tuple[int, float, int]:
        newest = groups[source_id][0]
        stamp = _time_key(newest)
        return (stamp[0], stamp[1], order.index(source_id))

    sources = sorted(order, key=source_key)
    queues = {source_id: list(groups[source_id]) for source_id in sources}
    out: list[Headline] = []
    while len(out) < wanted and any(queues.values()):
        progress = False
        for source_id in sources:
            if len(out) >= wanted:
                break
            if queues[source_id]:
                out.append(queues[source_id].pop(0))
                progress = True
        if not progress:
            break
    return out


def _as_row(item: Headline, zone: ZoneInfo) -> dict[str, Any]:
    row: dict[str, Any] = {
        "title": item.title,
        "source_id": item.source_id,
        "source": item.source,
        "link": item.link,
        "language": item.language,
        "country": item.country,
        "time": None,
    }
    if item.published is not None and item.published.tzinfo is not None:
        row["time"] = format_time(item.published, zone)
    return row


def unavailable(reason: str, message: str | None = None, **extra: Any) -> dict[str, Any]:
    """Honest 'no data': never a made-up headline."""
    out: dict[str, Any] = {
        "available": False,
        "reason": reason,
        "message": message or NO_DATA,
        "headlines": [],
    }
    out.update(extra)
    return out


def rank(
    items: Iterable[Headline | dict[str, Any]],
    *,
    query: str | None = None,
    window: str | None = None,
    timezone: Any = None,
    now: datetime | None = None,
    source_language: str | None = None,
    limit: Any = DEFAULT_LIMIT,
    max_per_source: int = MAX_PER_SOURCE,
) -> dict[str, Any]:
    """Filter, deduplicate and pick headlines. Empty input is 'no data'."""
    zone = check_timezone(timezone)
    wanted_window = check_window(window)
    language = source_language
    country: str | None = None
    if query:
        parsed = parse_query(query)
        if wanted_window is None:
            wanted_window = parsed.window
        if not language:
            language = parsed.source_language
        country = parsed.source_country
    moment = aware_now(now, zone)
    loaded = load_headlines(items)
    meta: dict[str, Any] = {
        "timezone": getattr(zone, "key", str(zone)),
        "window": wanted_window,
        "source_language": language,
        "source_country": country,
    }
    if not loaded:
        return unavailable("no_data", **meta)
    filtered = matching_language(loaded, language)
    if language and loaded and not filtered:
        return unavailable("no_matching_language", NO_DATA, **meta)
    filtered = matching_window(filtered, wanted_window, moment)
    if not filtered:
        message = NONE_IN_WINDOW if wanted_window else NO_DATA
        reason = "none_in_window" if wanted_window else "no_data"
        # Honest empty result: we looked, and there was nothing to show.
        return unavailable(reason, message, **meta)
    newest_first = sorted(filtered, key=_time_key)
    unique = dedupe(newest_first)
    chosen = pick(unique, limit=check_limit(limit), max_per_source=max_per_source)
    if not chosen:
        return unavailable("no_data", **meta)
    return {
        "available": True,
        "timezone": meta["timezone"],
        "window": wanted_window,
        "source_language": language,
        "source_country": country,
        "headlines": [_as_row(item, zone) for item in chosen],
    }
