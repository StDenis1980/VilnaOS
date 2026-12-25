# SPDX-License-Identifier: Apache-2.0
"""A city name in a grammatical case back to its nominative (#836).

«погода у Львові», «pogoda we Wrocławiu»: the model often keeps the ending of
the message, and the geocoder does not know «Львові». Endings of a language
are swapped for the nominative ones, and a result is taken only when it is a
city name of ``data/city_names.txt.gz``. Nothing is guessed beyond that list
and nothing goes on the network.

The names are from GeoNames (https://www.geonames.org/), CC BY 4.0;
``tools/build_city_names.py`` builds the list.

Ukrainian, Polish, Czech, Lithuanian and Basque change the name of a town.
Catalan and Romanian mostly do not, so they have no rules.
"""

from __future__ import annotations

import functools
import gzip
import itertools
import re
import unicodedata
from importlib import resources

DATA = "data/city_names.txt.gz"
MAX_WORDS = 6
MAX_WORD_FORMS = 8
MAX_TRIES = 4096


def _rules(table: str) -> tuple[tuple[str, str], ...]:
    """``"ові>ів і>"`` as (ending, nominative ending), longest ending first.

    Among endings of one length the order as written is kept: the first one
    that gives a known name wins, so the more common change stands first.
    """
    pairs = [tuple(item.split(">")) for item in table.split()]
    return tuple(sorted(pairs, key=lambda pair: -len(pair[0])))


RULES: dict[str, tuple[tuple[str, str], ...]] = {
    # Locative («у Львові»), then genitive («для Львова»).
    "uk": _rules(
        "ові>ів єві>їв ова>ів єва>їв ову>ів єву>їв озі>іг олі>іль ені>інь "
        "еві>ів еві>ево ові>ово ому>е ому>ий ій>а ій>ий ої>а ім>ій "
        "цях>ці ках>ки гах>ги хах>хи ах>и ах>а ях>і ях>я "
        "ках>кі ків>ки "
        "зі>га цi>ка ці>ка ці>ць ці>ця ці>ець сі>ха "
        "уці>ук иці>иця "
        "ані>ань ві>ва ві>во ї>я і>а і> і>я і>ь і>о і>е "
        "у> ю>й ю>ь ю>я и>а и>я а> а>о я>ь я>"
    ),
    "pl": _rules(
        "owie>ów owa>ów odzi>ódź ymstoku>ystok niu>ń dze>ga ce>ka órze>óra "
        "cie>t dzie>d rze>ra le>ła "
        "ach>e ach>y ach>i ej>a ym>y "
        "wie>wa wie>w nie>n nie>no nie>na dniu>deń em>e mie>m bie>b pie>p ie> ie>a "
        "iu> iu>ie u> u>e y>a y> i>ia i> i>a a>"
    ),
    "cs": _rules(
        "stě>st icích>ice ých>é ých>y ech>y aze>aha ze>ha zni>zeň rci>rec dci>dec "
        "dni>deň ře>r ře>ra ce>ka "
        "ně>no ně>n ně>ň ě>a ě>o ě> "
        "i> i>e u> u>o y>a a>o a> e>"
    ),
    "lt": _rules(
        "iuje>ius iuose>iai uose>ai yje>ys uje>us oje>a ėje>ė ėse>ės "
        "iaus>ius aus>us os>a ės>ė io>is o>as e>as e>is yne>ynas"
    ),
    "eu": _rules("eko> ko> ean>ea ian>ia en> an>a n> ra>"),
}

_CYRILLIC = re.compile(r"[\u0400-\u04ff]")
_SPLIT = re.compile(r"([ -])")


# Day, month, season and time words whose endings the case rules would otherwise
# turn into a listed town name: "monday" -> "monda", "today" -> "toda",
# "środy" -> "środa". Written as folded by ``fold``; compared without diacritics.
_NOT_PLACES = frozenset(
    [
        "monday",
        "today",
        "noon",
        "lundi",
        "mardi",
        "jeudi",
        "matin",
        "hoy",
        "june",
        "july",
        "junio",
        "julio",
        "domani",
        "ieri",
        "srody",
        "soboty",
        "березні",
        "липні",
        "зими",
    ]
)


def _plain(text: str) -> str:
    """``text`` without diacritics, so that "środy" and "srody" are one word."""
    decomposed = unicodedata.normalize("NFD", text).replace("ł", "l")
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


_NOT_PLACES_PLAIN = frozenset(_plain(word) for word in _NOT_PLACES)


def fold(name: str) -> str:
    text = unicodedata.normalize("NFC", name).casefold()
    return " ".join(text.replace("’", "'").replace("ʼ", "'").split())


@functools.lru_cache(maxsize=1)
def _names() -> bytes:
    """The list as one block, a newline around every name; empty when unreadable."""
    try:
        packed = resources.files("vilna_mcp_weather").joinpath(DATA).read_bytes()
        return gzip.decompress(packed)
    except (OSError, EOFError, ValueError):
        return b""


def is_city(name: str) -> bool:
    key = fold(name)
    if not key or "\n" in key:
        return False
    return f"\n{key}\n".encode("utf-8", "surrogatepass") in _names()


def rule_languages(name: str, language: str | None = None) -> tuple[str, ...]:
    """Which rules to try for ``name``: Cyrillic is Ukrainian, else the Latin ones,
    with ``language`` (of the computer or the request) first when it is one of them."""
    if _CYRILLIC.search(name):
        return ("uk",)
    code = (language or "").replace("_", "-").split("-")[0].casefold()
    latin = [c for c in RULES if c != "uk"]
    return tuple(sorted(latin, key=lambda c: c != code))


def _forms(word: str, rules: tuple[tuple[str, str], ...]) -> list[str]:
    """The word as written, then every nominative its ending allows."""
    forms = [word]
    for ending, nominative in rules:
        if len(word) > len(ending) and word.endswith(ending):
            form = word[: -len(ending)] + nominative
            if form not in forms:
                forms.append(form)
    return forms


def nominative(place: str, language: str | None = None) -> tuple[str, str] | None:
    """The nominative of ``place`` and the language whose rules gave it, or ``None``
    to keep the name as written.

    ``None`` when the text already is a city name, and when no change of endings
    gives one. Each word of «Кривому Розі» changes on its own; the fewest and the
    most likely changes are tried first.
    """
    if not isinstance(place, str):
        return None
    text = fold(place)
    if not text or len(text) > 100 or is_city(text):
        return None
    if _plain(text) in _NOT_PLACES_PLAIN:
        return None
    pieces = _SPLIT.split(text)
    if len(pieces) > 2 * MAX_WORDS - 1:
        return None
    for code in rule_languages(text, language):
        rules = RULES[code]
        # Separators stay; the last word changes before the ones ahead of it.
        options = [
            [piece] if i % 2 else _forms(piece, rules)[:MAX_WORD_FORMS]
            for i, piece in enumerate(pieces)
        ]
        ranked = itertools.product(*(range(len(o)) for o in options))
        tries = itertools.islice(ranked, MAX_TRIES)
        for picks in sorted(tries, key=lambda p: (max(p), sum(p))):
            if not any(picks):
                continue
            found = "".join(o[i] for o, i in zip(options, picks, strict=True))
            if is_city(found):
                return _capitalized(found, place), code
    return None


def _capitalized(found: str, written: str) -> str:
    """The found name with the capital letters of what the person wrote."""
    theirs = _SPLIT.split(" ".join(written.split()))
    ours = _SPLIT.split(found)
    if len(theirs) != len(ours):
        return found
    return "".join(
        mine[:1].upper() + mine[1:] if their[:1].isupper() else mine
        for mine, their in zip(ours, theirs, strict=True)
    )
