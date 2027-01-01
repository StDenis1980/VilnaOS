# SPDX-License-Identifier: GPL-3.0-or-later
"""The news sources the person chose, read from what they asked Gloxi to remember (#700).

"Remember that I read news from BBC and Ukrainska Pravda" is an ordinary remembered fact
(ADR 0040): the person sees it, and removes it with "forget". A later "show the news" takes
the sources of such facts instead of the first ones of the catalogue. A fact counts only when
it is about news, so "I work at the BBC" chooses nothing; one that says no ("I don't want
news from NV") leaves that source out. Nothing here is sent anywhere: only the chosen ids go
to the news program, as with any other headlines.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from typing import Any

from gloxi.tools import _folded_words, _has, _stems

NEWS_TOOL = "org.vilna.mcp.news"

# Where a thought ends, so that "from BBC, but not NV" says no to NV alone. A comma or a colon
# does not end it by itself: "I don't want news from: BBC, NV" refuses both (_negated_parts).
_CLAUSE = re.compile(r"[;.!?()]|(?<!\w)(?:а|але|but|pero|ale|aber|mais|però|bet)(?!\w)", re.I)
_LIST = re.compile(r"[,:]")
# Words that only join the names in a list.
_JOINING = frozenset(
    [
        "і",
        "й",
        "та",
        "ні",
        "з",
        "від",
        "and",
        "or",
        "nor",
        "from",
        "y",
        "o",
        "ni",
        "i",
        "und",
        "oder",
        "noch",
        "et",
        "ou",
        "de",
        "e",
        "a",
        "ir",
        "ar",
        "nei",
        "nebo",
        "lub",
        "sau",
        "si",
    ]
)

# Words in a source's name that say nothing about which source it is.
_GENERIC = frozenset({"news", "novyny", "noticias", "notícias", "nachrichten", "the"})
# The word that tells one edition of an outlet from another ("BBC News Ukrainian").
_EDITION = frozenset({"ukrainian"})
# Names people write in Cyrillic, by catalogue id: each tuple is one spelling, by word starts.
_ALIASES: dict[str, tuple[tuple[str, ...], ...]] = {
    "suspilne-novyny": (("суспільн",),),
    "ukrainska-pravda": (("українськ", "правд"),),
    "bbc-ukrainian": (("бібісі",), ("бі", "сі")),
    "bbc-news": (("бібісі",), ("бі", "сі")),
}
# A fact with one of these words is about what the person does not want.
_NO = frozenset(
    [
        "не",
        "without",
        "без",
        "not",
        "don",
        "no",
        "never",
        "nie",
        "nicht",
        "kein",
        "keine",
        "ne",
        "pas",
        "non",
        "não",
        "nunca",
        "sin",
        "sem",
        "sense",
        "senza",
        "fără",
        "bez",
        "ez",
    ]
)


def about_news(facts: Iterable[str]) -> list[str]:
    """The remembered facts that speak of news."""
    stems = _stems(NEWS_TOOL, "")
    found = []
    for fact in facts:
        words = _folded_words(fact)
        if any(_has(words, stem) for stem in stems):
            found.append(fact)
    return found


def names(source: dict[str, Any], words: set[str]) -> bool:
    """Whether the folded ``words`` name ``source``."""
    name = _folded_words(str(source.get("name") or ""))
    wanted = [w for w in name if len(w) >= 2 and w not in _GENERIC | _EDITION]
    if wanted and all(w in words for w in wanted):
        return True
    for spelling in _ALIASES.get(str(source.get("id")), ()):
        stems = [next(iter(_folded_words(part))) for part in spelling]
        if all(any(w.startswith(stem) for w in words) for stem in stems):
            return True
    return False


def chosen(
    sources: list[dict[str, Any]], facts: Iterable[str], lang: str
) -> tuple[list[dict[str, Any]], set[str]]:
    """The chosen sources, and the ids the person said no to.

    When one spelling names editions in several languages (BBC), the one in ``lang`` is
    taken, else all of them.
    """
    wanted: list[dict[str, Any]] = []
    refused: set[str] = set()
    for fact in about_news(facts):
        for no, words, found in _negated_parts(fact, sources):
            if no:
                refused.update(s["id"] for s in _editions(found, words, lang))
            else:
                wanted += _editions(found, words, lang)
    seen: set[str] = set()
    rows = []
    for source in wanted:
        if source["id"] not in seen and source["id"] not in refused:
            seen.add(source["id"])
            rows.append(source)
    return rows, refused


def _negated_parts(
    fact: str, sources: list[dict[str, Any]]
) -> Iterator[tuple[bool, set[str], list[dict[str, Any]]]]:
    """Each part of ``fact``: whether it is said no to, its words and the sources it names.

    A "no" goes on to the next part of a list when that part is only names.
    """
    for clause in _CLAUSE.split(fact):
        no = False
        for part in _LIST.split(clause):
            words = _folded_words(part)
            found = [s for s in sources if names(s, words)]
            if words & _NO:
                no = True
            elif not _only_names(words, found):
                no = False
            yield no, words, found


def _only_names(words: set[str], found: list[dict[str, Any]]) -> bool:
    """Whether ``words`` say nothing beyond the names of ``found`` and what joins them."""
    rest = words - _JOINING
    for source in found:
        rest -= _folded_words(str(source.get("name") or ""))
        for spelling in _ALIASES.get(str(source.get("id")), ()):
            stems = tuple(next(iter(_folded_words(part))) for part in spelling)
            rest = {w for w in rest if not w.startswith(stems)}
    return not rest


def _editions(found: list[dict[str, Any]], words: set[str], lang: str) -> list[dict[str, Any]]:
    """One edition of each outlet: the one the words name, else the one in ``lang``, else the
    English one."""
    by_outlet: dict[str, list[dict[str, Any]]] = {}
    for source in found:
        by_outlet.setdefault(_key(source), []).append(source)
    out = []
    for editions in by_outlet.values():
        said = [s for s in editions if _folded_words(str(s.get("name"))) & _EDITION & words]
        own = [s for s in editions if s.get("language") == lang]
        english = [s for s in editions if s.get("language") == "en"]
        out += said or own or english or editions
    return out


def _key(source: dict[str, Any]) -> str:
    """The outlet, without its edition: the id up to the first hyphen."""
    return str(source["id"]).split("-", 1)[0]
