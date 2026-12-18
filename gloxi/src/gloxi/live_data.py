# SPDX-License-Identifier: GPL-3.0-or-later
"""Questions about live data that Gloxi cannot see: it says so instead of guessing.

The chat has no weather, exchange-rate or news function. A small local model
asked "what is the weather in Sagunto?" still writes an answer, with numbers it
made up (5.12.2026: «Температура води 12 °C», the same for today and tomorrow).
For such a question, with no function offered that could answer it, Gloxi
answers in fixed words: it has no such data here, and where to look.

This is a keyword guess over the 15 languages, not a classifier. It errs
towards saying nothing: a word has to point at the thing itself ("weather",
"погода", "wetter"), not at a word that also means something else ("time").
``[chat] live_data = "off"`` turns it off.
"""

from __future__ import annotations

import gettext
import re
from gettext import gettext as _

from gloxi.i18n import N_

MODES = ("off", "honest")

WEATHER = "weather"
RATES = "rates"
NEWS = "news"

# Word beginnings (after lower-casing), in the 15 languages of Gloxi. Several
# words are phrases, so that "tiempo" (time) or "temps" does not match alone.
_PATTERNS: dict[str, tuple[str, ...]] = {
    WEATHER: (
        r"weather",
        r"погод",  # uk (and ru)
        r"clima\b",  # es, pt, ca, gl
        r"qu[eé] tiempo",  # es
        r"tiempo (?:hace|har[aá])",
        r"previs[aã]o do tempo",  # pt
        r"que tempo",  # pt, gl
        r"quin temps",  # ca
        r"quin oratge",
        r"oratge\b",
        r"wetter",  # de
        r"m[eé]t[eé]o",  # fr, it, ca, es
        r"quel temps",  # fr
        r"che tempo",  # it
        r"pogod",  # pl
        r"po[cč]as[ií]",  # cs
        r"vremea",  # ro
        r"\bor[aų]i?\b",  # lt: orai, orų (word alone)
        r"eguraldi",  # eu
    ),
    RATES: (
        r"exchange rate",
        r"курс (?:долар|євро|гривн|валют|біткоїн|bitcoin)",
        r"курс\w* валют",
        r"tipo de cambio",
        r"cambio (?:del?|de la) (?:euro|d[oó]lar|libra|yen|peso|franco|bitcoin|moneda|divisa)",
        r"(?:valor|precio) (?:del?|de la) (?:euro|d[oó]lar|bitcoin)",
        r"cu[aá]nto (?:vale|est[aá]) (?:el|la) (?:euro|d[oó]lar|libra|bitcoin)",
        r"cotizaci[oó]n",
        r"wechselkurs",
        r"taux de change",
        r"tasso di cambio",
        r"kurs (?:dolara|euro|walut)",
        r"sm[eě]nn[yý] kurz",
        r"curs valutar",
        r"valiut[uų] kurs",
        r"truke",
        r"taxa de c[aâ]mbio",
        r"tipus de canvi",
        r"cambio de moeda",
    ),
    NEWS: (
        r"\bnews\b",
        r"новин",
        r"noticias",
        r"not[ií]cias",
        r"not[ií]cies",
        r"nachrichten",
        r"actualit[eé]s",
        r"notizie",
        r"wiadomo[sś]ci",
        r"zpr[aá]v",
        r"[sș]tiri",
        r"naujien",
        r"albiste",
    ),
}

# After a question of one of these kinds, a short follow-up about the same
# thing ("and tomorrow?", "на завтра маєш прогноз?") counts for it too.
_FOLLOW_UP = re.compile(
    r"forecast|прогноз|temperatur|температур|previsi|prévis|vorhersage|"
    r"prognoz|předpov|prognoz|lluvia|pluja|дощ|rain|завтра|tomorrow|"
    r"mañana|demà|amanhã|morgen|demain|domani|jutro|zítra|mâine|rytoj"
)
_FOLLOW_UP_WORDS = 12

_COMPILED = {kind: re.compile("|".join(pats)) for kind, pats in _PATTERNS.items()}

_WEATHER_SAYS = N_(
    "I have no weather data in the chat, so anything I said would be a guess. "
    "Look at a weather service."
)
_RATES_SAYS = N_(
    "I have no live exchange rates in the chat, so anything I said would be a guess. "
    "Look at your bank or a currency service."
)
_NEWS_SAYS = N_(
    "I cannot read the news from the chat, so anything I said would be a guess. "
    "Look at a news site you trust."
)
_SAYS = {WEATHER: _WEATHER_SAYS, RATES: _RATES_SAYS, NEWS: _NEWS_SAYS}

# A function of this name part could answer the question: then it is not ours to refuse.
_TOOL_HINT = {WEATHER: ("weather",), RATES: ("rate", "currency"), NEWS: ("news",)}


def kind(text: str, previous: str | None = None) -> str | None:
    """The kind of live data ``text`` asks for, or None."""
    low = text.lower()
    for name, pattern in _COMPILED.items():
        if pattern.search(low):
            return name
    if previous and len(low.split()) <= _FOLLOW_UP_WORDS and _FOLLOW_UP.search(low):
        return previous
    return None


def covered(name: str, offered_names: list[str]) -> bool:
    """True when one of the functions offered this time could answer ``name``."""
    hints = _TOOL_HINT.get(name, ())
    return any(h in n.lower() for n in offered_names for h in hints)


def says(name: str, lang: str | None = None) -> str:
    """What Gloxi answers: in ``lang`` (the language of the question), else the interface language.

    VM check 14.12: a Ukrainian question was answered in English, the language
    of the interface, although the words were right.
    """
    return translate(_SAYS[name], lang)


def translate(text: str, lang: str | None) -> str:
    """``text`` (English source) in ``lang`` if Gloxi has its catalogue, else in the UI language."""
    if not lang or lang == "en":
        return text if lang == "en" else _(text)
    from gloxi.i18n import DOMAIN, LOCALE_DIR

    catalogue = gettext.translation(DOMAIN, str(LOCALE_DIR), languages=[lang], fallback=True)
    return catalogue.gettext(text)
