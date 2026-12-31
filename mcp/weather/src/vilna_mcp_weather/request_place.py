# SPDX-License-Identifier: Apache-2.0
"""The place of a weather request, read from the person's own words (#700, D338).

The weather recipe asks the model for the place. When the model leaves the place
out, the recipe asks for the weather "where you are": the place picked for the
weather widget, or the capital of the time zone. When the model writes another
town, that town is asked for. Either way a person who named a place can get the
weather of another one.

This module lives in the weather server, next to the city directory it uses
(vilna_mcp_weather.cities, the GeoNames list data/city_names.txt.gz), so it
needs no import across packages. It builds no list of its own. Gloxi does not
import vilna_mcp_weather anywhere, and its Flatpak does not ship it.

The directory lists names only, without coordinates, and covers cities of 5000
people or more (1000 or more in Europe) with their alternate names. A real
smaller town can be missing, so a name the directory does not know is not
rejected: it is looked up by the geocoder, and taken only when the geocoder
returns a place with that very name.

* found: the named place is in the directory (as written, or as the
  nominative of a grammatical case). query is the name to look up, and the
  coordinates come from the existing geocoder (locate with a lookup).
* unlisted: a place is named, but the directory does not list it (or the
  directory cannot be read). locate asks the geocoder and keeps the answer
  only when its name is the asked one.
* unknown: a place is named, and neither the directory nor the geocoder
  found it under that name. The answer
  is honest and names what was written; nothing else is used instead.
* ambiguous: the request names two places, or the lookup found several
  places with that name and none is clearly meant.
* here: no place is named ("the weather here", "яка погода?"). Only then may
  the caller use the picked place or the capital of the time zone.
* off: the flag is off (the default), so the caller keeps its behaviour.

Off until GLOXI_WEATHER_PLACE_CHECK is set to 1/true/yes/on. Offline, stdlib
only, no model. Nothing here reads the picked place or the time zone.
"""

from __future__ import annotations

import argparse
import itertools
import json
import os
import re
import sys
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from vilna_mcp_weather import cities

FLAG_ENV = "GLOXI_WEATHER_PLACE_CHECK"
MAX_TEXT = 500
MAX_STDIN_BYTES = 65_536
MAX_NAME_WORDS = 4
MAX_NAME = 80

FOUND = "found"
UNKNOWN = "unknown"
AMBIGUOUS = "ambiguous"
HERE = "here"
UNLISTED = "unlisted"
OFF = "off"

_TRUTHY = frozenset({"1", "true", "yes", "on"})

# Answers for the person, by language of the request. {name} is what they wrote.
SAY: dict[str, dict[str, str]] = {
    "uk": {
        UNKNOWN: "Не знайшов місця «{name}», тому не показую погоду іншого "
        "міста. Перевір назву або напиши її інакше.",
        AMBIGUOUS: "Назва «{name}» підходить кільком місцям. Уточни, яке саме: {choices}.",
        "two": "У проханні названо кілька місць: {choices}. Скажи, для якого потрібна погода.",
        "nodir": "Довідник міст зараз недоступний, тому не можу перевірити місце «{name}».",
    },
    "en": {
        UNKNOWN: 'I could not find the place "{name}", so I do not show '
        "the weather of another city. Check the name or write it differently.",
        AMBIGUOUS: 'The name "{name}" fits several places. Say which one: {choices}.',
        "two": "The request names several places: {choices}. Say which one you want the "
        "weather for.",
        "nodir": 'The city directory is not available now, so I cannot check the place "{name}".',
    },
    "es": {
        UNKNOWN: "No encontré el lugar «{name}», así que no "
        "muestro el tiempo de otra ciudad. Revisa el nombre o escríbelo de otra forma.",
        AMBIGUOUS: "El nombre «{name}» corresponde a varios lugares. Di cuál: {choices}.",
        "two": "La petición nombra varios lugares: {choices}. Di de cuál quieres el tiempo.",
        "nodir": "El directorio de ciudades no está disponible ahora, así que no puedo "
        "comprobar el lugar «{name}».",
    },
}


def enabled(env: Mapping[str, str] | None = None) -> bool:
    """Whether the check is on. Off unless GLOXI_WEATHER_PLACE_CHECK says otherwise."""
    env = os.environ if env is None else env
    return str(env.get(FLAG_ENV, "")).strip().lower() in _TRUTHY


# -- the city directory ---------------------------------------------------------------

_cities: Any = None


def directory() -> Any:
    """The city directory of this package, or None when its list cannot be read."""
    global _cities
    if _cities is not None:
        return _cities
    try:
        from vilna_mcp_weather import cities
    except ImportError:
        return None
    if not cities._names():  # the list is missing or unreadable
        return None
    _cities = cities
    return cities


def known_city(name: str, lang: str | None = None) -> str | None:
    """The directory name of name: itself, or its nominative; None if unknown."""
    cities = directory()
    if cities is None or not name:
        return None
    if cities.is_city(name):
        return name
    read = cities.nominative(name, lang)
    return read[0] if read else None


# -- reading the place from the request -----------------------------------------------

_WORD = r"[^\W\d_]+(?:[-'’ʼ][^\W\d_]+)*"
_TOKEN = re.compile(_WORD)

# Words that introduce a place. "a" is Spanish/Catalan "to"; in English it is an
# article, so it counts only before a capital letter.
_PREP_RE = re.compile(
    r"\b(?P<p>в|у|во|in|en|at|near|для|for|para|de|w|we|na|do|a|à)\s+", re.IGNORECASE
)
_LATE_PREP = frozenset({"de", "para", "for", "для", "do", "na"})

# A weather request in uk, en or es (and a few neighbours).
_WEATHER = re.compile(
    r"погод|прогноз|дощ|температур|weather|forecast|\brain|temperature|tiempo|clima|"
    r"llover|lluvia|\bllov|pogod|wetter",
    re.IGNORECASE,
)

# "Here": the person asks for where they are, not for a named place.
_HERE = re.compile(
    r"\b(?:тут|у мене|в мене|here|near me|where i am|my (?:city|town|location|place)|"
    r"aqu[ií]|donde estoy|mi ciudad)\b",
    re.IGNORECASE,
)

# Words that end a place name or are never one: days, times, question words.
_STOP = frozenset(
    word.casefold()
    for word in (
        # uk
        "сьогодні", "завтра", "післязавтра", "вчора", "зараз", "тепер", "ввечері", "вранці",
        "увечері", "уранці", "вночі", "на", "і", "й", "та", "чи", "буде", "погода", "прогноз",
        "тиждень", "тижні", "вихідні", "через", "о", "об", "по", "з", "понеділок", "вівторок",
        "середу", "середа", "четвер", "п'ятницю", "п'ятниця", "суботу", "субота", "неділю",
        "неділя", "будь", "ласка", "мені", "там", "це", "цей", "ця", "яка", "який", "яке",
        "що", "як", "коли", "надворі", "вулиці",
        # en
        "today", "tomorrow", "tonight", "now", "yesterday", "on", "the", "this", "next",
        "week", "weekend", "and", "or", "please", "morning", "evening", "night", "afternoon",
        "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
        "weather", "forecast", "like", "is", "will", "be", "it", "what", "whats", "how's",
        "how", "going", "there", "currently", "later", "over", "during",
        # es
        "hoy", "mañana", "pasado", "ahora", "anoche", "noche", "tarde", "el", "la", "los",
        "las", "esta", "este", "próxima", "proxima", "semana", "fin", "y", "o", "por",
        "favor", "lunes", "martes", "miércoles", "miercoles", "jueves", "viernes", "sábado",
        "sabado", "domingo", "tiempo", "clima", "qué", "que", "hace", "hará", "hara",
        "cómo", "como", "está", "va", "lloverá", "llovera",
    )
)  # fmt: skip

# Filler words that may follow the preposition before the name ("in the city of Lviv").
_FILLER = frozenset(
    {"місті", "місто", "селі", "city", "town", "of", "ciudad", "pueblo", "the", "la", "el"}
)

_FILLER_END = frozenset({"city", "town", "місто", "ciudad"})

_CONJ = frozenset({"і", "й", "та", "and", "y", "or", "чи", "o"})

# Capitalised words that start a sentence and are never a place.
_SENTENCE_START = frozenset(
    word.casefold()
    for word in (
        "what's", "whats", "what", "how's", "how", "will", "is", "tell", "show", "can", "could",
        "does", "do", "please", "gloxi", "hey", "hi", "hello", "ok", "and", "dime", "dame",
        "muéstrame", "muestrame", "cuál", "cual", "скажи", "покажи", "привіт", "а", "і", "ну",
    )
)  # fmt: skip

_JOINERS = frozenset({"de", "del", "da", "do", "am", "upon", "la", "le", "les", "sur", "of"})

_AFTER_COMMA = re.compile(r"^\s*,\s*(?P<c>" + _WORD + r"(?:\s+" + _WORD + r"){0,2})")


def _clean(text: str) -> str:
    text = unicodedata.normalize("NFC", text)
    text = "".join(ch if unicodedata.category(ch)[0] != "C" else " " for ch in text)
    return " ".join(text.split())


def _norm(word: str) -> str:
    return word.casefold().replace("’", "'").replace("ʼ", "'")


def _language(text: str, lang: str | None) -> str:
    if lang in SAY:
        return str(lang)
    if re.search(r"[\u0400-\u04ff]", text):
        return "uk"
    if re.search(r"[¿¡ñáéíóú]|\b(?:tiempo|clima|hace|mañana|hoy)\b", text, re.IGNORECASE):
        return "es"
    return "en"


@dataclass(frozen=True)
class Named:
    """A place as the person wrote it, with an optional country or region after a comma."""

    written: str
    country: str = ""

    @property
    def full(self) -> str:
        return f"{self.written}, {self.country}" if self.country else self.written


def _take_name(text: str, start: int) -> tuple[str, int]:
    """The place name starting at start: up to MAX_NAME_WORDS words, stopped by
    punctuation, a stop word or a conjunction. Returns the name and where it ends."""
    words: list[str] = []
    pos = start
    while len(words) < MAX_NAME_WORDS:
        while text[pos : pos + 1] == " ":
            pos += 1
        m = _TOKEN.match(text, pos)
        if not m:
            break
        word = m.group(0)
        low = _norm(word)
        if not words and low in _FILLER:
            pos = m.end()
            if text[pos : pos + 1] == ",":
                pos += 1
            continue
        if low in _CONJ:
            break
        if low in _STOP and not (words and low in _JOINERS and _TOKEN.match(text, m.end() + 1)):
            break
        # Lowercase continuation only while the name itself is lowercase.
        if (
            words
            and word[0].islower()
            and low not in _JOINERS
            and any(w[0].isupper() for w in words)
        ):
            break
        words.append(word)
        pos = m.end()
        if text[pos : pos + 1] in ",.;:!?":
            break
    # "Castellón de la Plana": a joiner at the end is not part of the name.
    while words and _norm(words[-1]) in _JOINERS:
        words.pop()
    return " ".join(words), pos


def named_places(text: str) -> list[Named]:
    """Every place the request names after a preposition, in order, without repeats."""
    found: list[Named] = []
    last_end: int | None = None

    def add(item: Named) -> None:
        if all(_norm(item.written) != _norm(f.written) for f in found):
            found.append(item)

    for m in _PREP_RE.finditer(text):
        if last_end is not None and m.start() < last_end:
            continue  # inside a name already read
        prep = m.group("p").casefold()
        name, end = _take_name(text, m.end())
        if not name:
            continue
        if prep == "de" and found and last_end is not None:
            between = text[last_end : m.start()].strip()
            if between == "":
                # "Castellón de la Plana": "de" continues the name before it.
                joined = f"{found[-1].written} de {name}"
                found[-1] = replace(found[-1], written=joined[:MAX_NAME])
                last_end = end
                continue
        last_end = end
        if prep == "a" and not name[0].isupper():
            continue
        if prep in _LATE_PREP and not _WEATHER.search(text[: m.start()]):
            continue
        country = ""
        c = _AFTER_COMMA.match(text[end:])
        if c and _norm(c.group("c").split()[0]) not in _STOP:
            country = c.group("c").strip()
        words = name.split()
        while len(words) > 1 and _norm(words[-1]) in _FILLER_END:
            words.pop()  # "zorbania city"
        add(Named(" ".join(words)[:MAX_NAME], country[:MAX_NAME]))
        # "у Львові та Києві": a second place joined by a conjunction.
        rest = text[end:]
        j = re.match(r"^\s*(?:" + "|".join(sorted(_CONJ)) + r")\s+", rest, re.IGNORECASE)
        if j:
            second, _ = _take_name(rest, j.end())
            if second:
                add(Named(second[:MAX_NAME]))
    if not found and not _HERE.search(text) and _WEATHER.search(text):
        bare = _bare_name(text)
        if bare:
            found.append(bare)
    return found


def _bare_name(text: str) -> Named | None:
    """A place written without a preposition ("погода Львів", "weather Lviv").

    Only a run of capitalised words that is not a stop word; a lowercase word is not
    taken, because it cannot be told from an ordinary word.
    """
    run: list[str] = []
    for m in _TOKEN.finditer(text):
        word = m.group(0)
        if (
            word[0].isupper()
            and _norm(word) not in _STOP
            and _norm(word) not in _SENTENCE_START
            and not _WEATHER.fullmatch(word)
        ):
            run.append(word)
            if len(run) == MAX_NAME_WORDS:
                break
        elif run:
            break
    return Named(" ".join(run)[:MAX_NAME]) if run else None


# -- the answer -----------------------------------------------------------------------


@dataclass(frozen=True)
class PlaceCheck:
    """What the request says about the place. status is one of the constants above."""

    status: str
    written: str = ""
    query: str = ""
    country: str = ""
    lang: str = "en"
    message: str = ""
    choices: tuple[str, ...] = ()
    latitude: float | None = None
    longitude: float | None = None
    candidates: tuple[dict[str, Any], ...] = field(default_factory=tuple)

    @property
    def may_use_here(self) -> bool:
        """Only a request without a named place may fall back to the person's own place."""
        return self.status == HERE

    def as_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "status": self.status,
            "written": self.written,
            "query": self.query,
            "country": self.country,
            "lang": self.lang,
            "message": self.message,
            "choices": list(self.choices),
        }
        if self.latitude is not None and self.longitude is not None:
            data["latitude"] = self.latitude
            data["longitude"] = self.longitude
        if self.candidates:
            data["candidates"] = list(self.candidates)
        return data


def _say(lang: str, key: str, **values: str) -> str:
    return SAY.get(lang, SAY["en"])[key].format(**values)


def check(
    text: object, *, lang: str | None = None, env: Mapping[str, str] | None = None
) -> PlaceCheck:
    """Read the place of the weather request text and check it in the city directory."""
    if not isinstance(text, str):
        raise TypeError("text must be a string")
    if not enabled(env):
        return PlaceCheck(OFF)
    text = _clean(text[: MAX_TEXT * 4])[:MAX_TEXT]
    language = _language(text, lang)
    places = named_places(text)
    if not places:
        return PlaceCheck(HERE, lang=language)
    if len(places) > 1:
        names = [p.full for p in places]
        return PlaceCheck(
            AMBIGUOUS,
            written=places[0].full,
            lang=language,
            choices=tuple(names),
            message=_say(language, "two", choices=", ".join(names)),
        )
    place = places[0]
    query = known_city(place.written, language)
    if query is None and _norm(place.written).startswith(("the ", "la ", "el ")):
        query = known_city(place.written.split(" ", 1)[1], language)
    if query is None:
        # Not in the directory, or no directory: the geocoder decides (locate).
        return PlaceCheck(
            UNLISTED,
            written=place.full,
            query=place.written,
            country=place.country,
            lang=language,
        )
    return PlaceCheck(FOUND, written=place.full, query=query, country=place.country, lang=language)


# A lookup gets the name to search and the country hint, and returns the geocoder's
# answer: an object with places (geocode.GeocodeResult), or None.
Lookup = Callable[[str, str | None], Any]


def _ask(lookup: Lookup, query: str, country: str | None) -> Any:
    """Ask the lookup; pass the country hint when the lookup takes one (Geocoder.lookup)."""
    if country:
        try:
            return lookup(query, country=country)  # type: ignore[call-arg]
        except TypeError:
            pass
    return lookup(query)


def _region_matches(country: str, place: Any) -> bool:
    """Whether a candidate is in the country or region written after the comma."""
    want = _fold(country)
    names = {_fold(str(getattr(place, "country", ""))), _fold(str(getattr(place, "region", "")))}
    code = geocode_country_code(country)
    if code and str(getattr(place, "country_code", "")).upper() == code:
        return True
    return want in names


def geocode_country_code(country: str) -> str | None:
    from vilna_mcp_weather import geocode

    return geocode.country_code(country)


def _fold(name: str) -> str:
    text = unicodedata.normalize("NFD", name).casefold()
    return " ".join("".join(c for c in text if not unicodedata.combining(c)).split())


def _exact_name(asked: str, got: str) -> bool:
    """For a name the directory does not list: only the same name, not a longer one."""
    a, g = _fold(asked), _fold(got)
    return bool(a) and a == g


def _same_name(asked: str, got: str) -> bool:
    a, g = _fold(asked), _fold(got)
    return bool(a) and bool(g) and (a == g or g.startswith(a + " ") or a.startswith(g + " "))


MAX_CASE_FORMS = 12


def case_forms(name: str, lang: str | None = None) -> list[str]:
    """The name as written, then the base forms the ending rules of the directory allow.

    cities.nominative keeps a form only when it is listed, so a town the directory
    does not list gets no base form from it. Here the same rules make the candidates,
    and the geocoder decides which one, if any, is a place of that name.
    """
    forms = [name]
    text = cities.fold(name)
    pieces = cities._SPLIT.split(text)
    if not text or len(text) > MAX_NAME or len(pieces) > 2 * cities.MAX_WORDS - 1:
        return forms
    for code in cities.rule_languages(text, lang):
        rules = cities.RULES[code]
        options = [
            [piece] if i % 2 else cities._forms(piece, rules)[: cities.MAX_WORD_FORMS]
            for i, piece in enumerate(pieces)
        ]
        ranked = itertools.product(*(range(len(o)) for o in options))
        for picks in sorted(
            itertools.islice(ranked, cities.MAX_TRIES), key=lambda p: (max(p), sum(p))
        ):
            if not any(picks):
                continue
            found = "".join(o[i] for o, i in zip(options, picks, strict=True))
            found = cities._capitalized(found, name)
            if found.casefold() not in {f.casefold() for f in forms}:
                forms.append(found)
            if len(forms) > MAX_CASE_FORMS:
                return forms
    return forms


def locate(
    text: object,
    lookup: Lookup | None = None,
    *,
    lang: str | None = None,
    home: str | None = None,
    env: Mapping[str, str] | None = None,
) -> PlaceCheck:
    """check and, for a known place, its coordinates from lookup.

    lookup is the existing geocoder (Geocoder.lookup); without it the result
    only names the place. A result of the lookup whose name is not the asked one is
    not taken: a place never turns into another city.
    """
    result = check(text, lang=lang, env=env)
    if result.status not in (FOUND, UNLISTED) or lookup is None:
        return result
    unlisted = result.status == UNLISTED
    # An unlisted name may be in a grammatical case the directory cannot undo.
    queries = case_forms(result.query, result.lang) if unlisted else [result.query]
    places: list[Any] = []
    for query in queries:
        try:
            answer = _ask(lookup, query, result.country or None)
        except Exception:  # noqa: BLE001 - a failing lookup is "no data", never another place
            answer = None
        places = [
            p
            for p in (getattr(answer, "places", ()) or ())
            if (
                _exact_name(query, str(getattr(p, "name", "")))
                if unlisted
                else _same_name(query, str(getattr(p, "name", "")))
            )
        ]
        if places:
            break
    if result.country and places:
        # "Paris, Texas": only a candidate in that country or region is the one meant.
        places = [p for p in places if _region_matches(result.country, p)]
    base: dict[str, Any] = {
        "written": result.written,
        "query": result.query,
        "country": result.country,
        "lang": result.lang,
    }
    if not places:
        return PlaceCheck(UNKNOWN, **base, message=_say(result.lang, UNKNOWN, name=result.written))
    chosen = places[0] if len(places) == 1 else None
    if chosen is None and home:
        at_home = [p for p in places if str(getattr(p, "country_code", "")).upper() == home]
        chosen = at_home[0] if len(at_home) == 1 else None
    if chosen is None:
        from vilna_mcp_weather import geocode

        chosen = geocode.obvious_place(places, home)
    rows = tuple(
        {
            "name": str(getattr(p, "name", "")),
            "country": str(getattr(p, "country", "")),
            "region": str(getattr(p, "region", "")),
            "latitude": float(p.latitude),
            "longitude": float(p.longitude),
        }
        for p in places
    )
    if chosen is None:
        labels = [", ".join(x for x in (r["name"], r["region"], r["country"]) if x) for r in rows]
        return PlaceCheck(
            AMBIGUOUS,
            **base,
            choices=tuple(labels),
            candidates=rows,
            message=_say(result.lang, AMBIGUOUS, name=result.written, choices="; ".join(labels)),
        )
    return PlaceCheck(
        FOUND,
        **{**base, "query": str(getattr(chosen, "name", "")) or result.query},
        latitude=float(chosen.latitude),
        longitude=float(chosen.longitude),
        candidates=rows,
    )


def main(argv: Sequence[str] | None = None) -> int:
    """python -m vilna_mcp_weather.request_place [--lang uk|en|es] [TEXT]; JSON on stdout.

    Exit codes: 0 found, unlisted or here, 1 unknown or ambiguous, 2 bad input or flag off.
    Without a geocoder an unlisted name is not yet known to be unknown.
    """
    parser = argparse.ArgumentParser(description="Check the place of a weather request.")
    parser.add_argument("text", nargs="?", help="the request; read from stdin when missing")
    parser.add_argument("--lang", choices=sorted(SAY))
    args = parser.parse_args(argv)
    if args.text is None:
        raw = sys.stdin.buffer.read(MAX_STDIN_BYTES + 1)
        if len(raw) > MAX_STDIN_BYTES:
            print("input too large", file=sys.stderr)
            return 2
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            print("input is not UTF-8", file=sys.stderr)
            return 2
    else:
        text = args.text
    if len(text) > MAX_TEXT:
        print("input too long", file=sys.stderr)
        return 2
    result = check(text, lang=args.lang)
    print(json.dumps(result.as_dict(), ensure_ascii=False))
    if result.status in (FOUND, HERE, UNLISTED):
        return 0
    if result.status in (UNKNOWN, AMBIGUOUS):
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())


# -- the place argument of the weather server ------------------------------------------

# Extra geocoder lookups for a name the directory does not list: the name as written
# and at most this many base forms made by the ending rules.
MAX_UNLISTED_LOOKUPS = 6

PLACE_UNKNOWN = "place_unknown"
PLACE_AMBIGUOUS = "place_ambiguous"


@dataclass(frozen=True)
class ServerPlace:
    """What the server should do with a place argument when the flag is on.

    coords is set when the place is resolved. Otherwise reason is
    place_unknown or place_ambiguous and message says why. unchanged
    means the caller keeps its own resolution (the directory cannot be read).
    """

    coords: tuple[float, float] | None = None
    reason: str | None = None
    message: str = ""
    unchanged: bool = False
    lookups: int = 0


def _pick(geocoder: Any, places: list[Any], *, from_case: bool = False) -> Any:
    if len(places) == 1:
        return places[0]
    return geocoder._obvious(places, from_case=from_case)


def resolve_server_place(geocoder: Any, place: str) -> ServerPlace:
    """Resolve the place argument of weather_now/weather_forecast.

    The server gets only the place, never the request text. A name the directory knows
    (as written, an alternate name, or a case form it can undo) is resolved exactly as
    before, with the same geocoder calls. A name it does not list is looked up as
    written and in up to MAX_UNLISTED_LOOKUPS - 1 base forms, and an answer counts
    only when its name is the asked one. Nothing falls back to another city, the saved
    place or the capital of the time zone.
    """
    text = " ".join(place.split())
    lang = getattr(geocoder, "lang", None)
    if directory() is None:
        return ServerPlace(unchanged=True)
    if geocode_is_my_place(text, lang):
        # As before: a named "here" is not resolved to the saved place.
        return ServerPlace(reason=PLACE_UNKNOWN, message=_server_message(PLACE_UNKNOWN, text))
    name, country = geocode_split_country(text)
    if country is None and "," in text:
        # "Paris, Texas": a region after a comma, which split_country does not read.
        head, tail = text.rsplit(",", 1)
        if head.strip() and tail.strip():
            name, country = head.strip(), tail.strip()
    listed = known_city(name, lang) is not None
    if listed and country and geocode_split_country(text)[1] is None:
        # A listed name with a region after a comma: ask with that region and keep
        # only a candidate in it, never the namesake somewhere else.
        try:
            answer = geocoder.lookup(name, country=country)
        except Exception:  # noqa: BLE001
            answer = None
        places = [
            p
            for p in (getattr(answer, "places", ()) or ())
            if _same_name(name, str(getattr(p, "name", ""))) and _region_matches(country, p)
        ]
        chosen = _pick(geocoder, places) if places else None
        if chosen is None:
            reason = PLACE_AMBIGUOUS if len(places) > 1 else PLACE_UNKNOWN
            return ServerPlace(reason=reason, message=_server_message(reason, text), lookups=1)
        return ServerPlace(coords=(chosen.latitude, chosen.longitude), lookups=1)
    if listed:
        found = geocoder.resolve(text)
        if found is not None:
            return ServerPlace(coords=(found[0], found[1]), lookups=1)
        try:
            answer = geocoder.lookup(text)
        except Exception:  # noqa: BLE001
            answer = None
        if getattr(answer, "reason", None) == "ambiguous" and getattr(answer, "places", ()):
            return ServerPlace(
                reason=PLACE_AMBIGUOUS, message=_server_message(PLACE_AMBIGUOUS, text), lookups=2
            )
        return ServerPlace(
            reason=PLACE_UNKNOWN, message=_server_message(PLACE_UNKNOWN, text), lookups=2
        )
    forms = case_forms(name, lang)[:MAX_UNLISTED_LOOKUPS]
    lookups = 0
    ambiguous = False
    for i, form in enumerate(forms):
        lookups += 1
        try:
            answer = geocoder.lookup(form, country=country) if country else geocoder.lookup(form)
        except Exception:  # noqa: BLE001
            answer = None
        places = [
            p
            for p in (getattr(answer, "places", ()) or ())
            if _exact_name(form, str(getattr(p, "name", "")))
        ]
        if country and places:
            places = [p for p in places if _region_matches(country, p)]
        if not places:
            continue
        chosen = _pick(geocoder, places, from_case=i > 0)
        if chosen is None:
            ambiguous = True
            continue
        if i > 0:
            read = getattr(geocoder, "_read", None)
            if isinstance(read, dict):
                read[place] = str(getattr(chosen, "name", "")) or form
        return ServerPlace(coords=(chosen.latitude, chosen.longitude), lookups=lookups)
    reason = PLACE_AMBIGUOUS if ambiguous else PLACE_UNKNOWN
    return ServerPlace(reason=reason, message=_server_message(reason, text), lookups=lookups)


def geocode_is_my_place(text: str, lang: str | None) -> bool:
    from vilna_mcp_weather import geocode

    return geocode.is_my_place(text, lang)


def geocode_split_country(text: str) -> tuple[str, str | None]:
    from vilna_mcp_weather import geocode

    return geocode.split_country(text)


def _server_message(reason: str, name: str) -> str:
    shown = name[:MAX_NAME]
    if reason == PLACE_AMBIGUOUS:
        return f'The place "{shown}" matches several places. Name the country or region.'
    return f'The place "{shown}" was not found. No other place was used instead.'
