# SPDX-License-Identifier: GPL-3.0-or-later
"""When to offer calculate and date_math: the message has numbers or dates.

A small local model reads every function before it answers, so the two
functions are sent only when the person's message has a digit, a percent
sign, or a day or month name in one of Gloxi's 15 languages. A greeting
does not get them.
"""

from __future__ import annotations

import re
import unicodedata

# Only this much of a message is looked at, so a pasted log cannot make
# the check slow. NFKC is applied first, so full-width digits count.
MAX_CHARS = 4000

# English "may", French/German/Romanian "mai", and a few short
# abbreviations are left out: they are everyday words (Romanian "mai"
# also means "more"), and a date that uses them almost always has a
# digit already ("17 May", "17 mai"). "next May" without a digit is a miss.
_DAYS = frozenset(
    {
        # English (full names; unambiguous short forms).
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sunday",
        "tue",
        "tues",
        "thu",
        "thur",
        "thurs",
        # Ukrainian (nominative and common oblique forms).
        "понеділок",
        "понеділка",
        "понеділку",
        "понеділком",
        "вівторок",
        "вівторка",
        "вівторку",
        "вівторком",
        "середа",
        "середи",
        "середу",
        "середою",
        "четвер",
        "четверга",
        "четвергу",
        "четвергом",
        "п'ятниця",
        "п'ятниці",
        "п'ятницю",
        "п'ятницею",
        "субота",
        "суботи",
        "суботу",
        "суботою",
        "неділя",
        "неділі",
        "неділю",
        "неділею",
        # Spanish.
        "lunes",
        "martes",
        "miércoles",
        "miercoles",
        "jueves",
        "viernes",
        "sábado",
        "sabado",
        "domingo",
        # Polish.
        "poniedziałek",
        "poniedzialek",
        "poniedziałku",
        "poniedzialku",
        "wtorek",
        "wtorku",
        "środa",
        "sroda",
        "środę",
        "srode",
        "czwartek",
        "czwartku",
        "piątek",
        "piatek",
        "piątku",
        "piatku",
        "sobota",
        "soboty",
        "sobotę",
        "niedziela",
        "niedzieli",
        "niedzielę",
        # German.
        "montag",
        "dienstag",
        "mittwoch",
        "donnerstag",
        "freitag",
        "samstag",
        "sonntag",
        "sonnabend",
        # French.
        "lundi",
        "mardi",
        "mercredi",
        "jeudi",
        "vendredi",
        "samedi",
        "dimanche",
        # Italian.
        "lunedì",
        "lunedi",
        "martedì",
        "martedi",
        "mercoledì",
        "mercoledi",
        "giovedì",
        "giovedi",
        "venerdì",
        "venerdi",
        "sabato",
        "domenica",
        # Romanian.
        "luni",
        "marți",
        "marti",
        "miercuri",
        "joi",
        "vineri",
        "sâmbătă",
        "sambata",
        "duminică",
        "duminica",
        # Czech.
        "pondělí",
        "pondeli",
        "úterý",
        "utery",
        "středa",
        "streda",
        "čtvrtek",
        "ctvrtek",
        "pátek",
        "patek",
        "neděle",
        "nedele",
        # Lithuanian.
        "pirmadienis",
        "pirmadienį",
        "antradienis",
        "antradienį",
        "trečiadienis",
        "treciadienis",
        "trečiadienį",
        "ketvirtadienis",
        "ketvirtadienį",
        "penktadienis",
        "penktadienį",
        "šeštadienis",
        "sestadienis",
        "šeštadienį",
        "sekmadienis",
        "sekmadienį",
        # Catalan / Valencian.
        "dilluns",
        "dimarts",
        "dimecres",
        "dijous",
        "divendres",
        "dissabte",
        "diumenge",
        # Galician.
        "luns",
        "mércores",
        "mercores",
        "xoves",
        "venres",
        # Basque.
        "astelehena",
        "asteartea",
        "asteazkena",
        "osteguna",
        "ostirala",
        "larunbata",
        "igandea",
        # Portuguese (and "feira" forms as one word after the hyphen is dropped).
        "segundafeira",
        "terçafeira",
        "tercafeira",
        "quartafeira",
        "quintafeira",
        "sextafeira",
    }
)

_MONTHS = frozenset(
    {
        # English (no "may"; "mar" is also left out as a short name).
        "january",
        "february",
        "march",
        "april",
        "june",
        "july",
        "august",
        "september",
        "october",
        "november",
        "december",
        "jan",
        "feb",
        "apr",
        "jun",
        "jul",
        "sep",
        "sept",
        "oct",
        "nov",
        "dec",
        # Ukrainian.
        "січень",
        "січня",
        "січні",
        "лютий",
        "лютого",
        "лютому",
        "березень",
        "березня",
        "березні",
        "квітень",
        "квітня",
        "квітні",
        "травень",
        "травня",
        "травні",
        "червень",
        "червня",
        "червні",
        "липень",
        "липня",
        "липні",
        "серпень",
        "серпня",
        "серпні",
        "вересень",
        "вересня",
        "вересні",
        "жовтень",
        "жовтня",
        "жовтні",
        "листопад",
        "листопада",
        "листопаді",
        "грудень",
        "грудня",
        "грудні",
        # Spanish.
        "enero",
        "febrero",
        "marzo",
        "abril",
        "mayo",
        "junio",
        "julio",
        "agosto",
        "septiembre",
        "setiembre",
        "octubre",
        "noviembre",
        "diciembre",
        # Polish.
        "styczeń",
        "styczen",
        "stycznia",
        "luty",
        "lutego",
        "marzec",
        "marca",
        "kwiecień",
        "kwiecien",
        "kwietnia",
        "maj",
        "maja",
        "maju",
        "czerwiec",
        "czerwca",
        "lipiec",
        "lipca",
        "sierpień",
        "sierpien",
        "sierpnia",
        "wrzesień",
        "wrzesien",
        "września",
        "wrzesnia",
        "październik",
        "pazdziernik",
        "października",
        "pazdziernika",
        "listopad",
        "listopada",
        "grudzień",
        "grudzien",
        "grudnia",
        # German.
        "januar",
        "februar",
        "märz",
        "maerz",
        "juni",
        "juli",
        "oktober",
        "dezember",
        # French.
        "janvier",
        "février",
        "fevrier",
        "mars",
        "avril",
        "juin",
        "juillet",
        "août",
        "aout",
        "septembre",
        "octobre",
        "novembre",
        "décembre",
        "decembre",
        # Italian.
        "gennaio",
        "febbraio",
        "aprile",
        "maggio",
        "giugno",
        "luglio",
        "settembre",
        "ottobre",
        "dicembre",
        # Romanian (no "mai": same issue as English "may").
        "ianuarie",
        "februarie",
        "martie",
        "aprilie",
        "iunie",
        "iulie",
        "septembrie",
        "octombrie",
        "noiembrie",
        "decembrie",
        # Czech.
        "leden",
        "ledna",
        "únor",
        "unor",
        "února",
        "březen",
        "brezen",
        "března",
        "duben",
        "dubna",
        "květen",
        "kveten",
        "května",
        "červen",
        "cerven",
        "června",
        "červenec",
        "cervenec",
        "července",
        "srpen",
        "srpna",
        "září",
        "zari",
        "říjen",
        "rijen",
        "října",
        "listopadu",
        "prosinec",
        "prosince",
        # Lithuanian.
        "sausis",
        "sausio",
        "vasaris",
        "vasario",
        "kovas",
        "kovo",
        "balandis",
        "balandžio",
        "balandzio",
        "gegužė",
        "geguze",
        "gegužės",
        "birželis",
        "birzelis",
        "birželio",
        "liepa",
        "liepos",
        "rugpjūtis",
        "rugpjutis",
        "rugpjūčio",
        "rugsėjis",
        "rugsejis",
        "rugsėjo",
        "spalis",
        "spalio",
        "lapkritis",
        "lapkričio",
        "lapkricio",
        "gruodis",
        "gruodžio",
        "gruodzio",
        # Catalan / Valencian.
        "gener",
        "febrer",
        "març",
        "marc",
        "maig",
        "juny",
        "juliol",
        "agost",
        "setembre",
        "desembre",
        # Galician.
        "xaneiro",
        "febreiro",
        "maio",
        "xuño",
        "xuno",
        "xullo",
        "setembro",
        "outubro",
        "novembro",
        "decembro",
        # Basque.
        "urtarrila",
        "urtarrilak",
        "otsaila",
        "otsailak",
        "martxoa",
        "martxoak",
        "apirila",
        "apirilak",
        "maiatza",
        "maiatzak",
        "ekaina",
        "ekainak",
        "uztaila",
        "uztailak",
        "abuztua",
        "abuztuak",
        "iraila",
        "irailak",
        "urria",
        "urriak",
        "azaroa",
        "azaroak",
        "abendua",
        "abenduak",
        # Portuguese (maio is not the English modal "may").
        "janeiro",
        "fevereiro",
        "março",
        "marco",
        "junho",
        "julho",
        "dezembro",
    }
)

# Names that are days in one language and months in another still count.
_NAMES = _DAYS | _MONTHS

# The line added to the system prompt when the two functions are offered.
PROMPT_LINE = (
    "Always call calculate and date_math for arithmetic, units (not currency) and dates; "
    "never ask for them. Power means ^, not degrees. Discount D%: price*(1-D%)."
)

_WORD = re.compile(r"[^\W\d_]+(?:['’ʼ][^\W\d_]+)*", re.UNICODE)
_APOSTROPHE = str.maketrans({"’": "'", "ʼ": "'", "´": "'", "`": "'"})


def needed(text: object) -> bool:
    """True when ``text`` has a digit, a percent sign, or a day or month name."""
    if not isinstance(text, str) or not text:
        return False
    cleaned = unicodedata.normalize("NFKC", text)[:MAX_CHARS]
    if any(ch.isdigit() or ch == "%" for ch in cleaned):
        return True
    return has_date_name(cleaned)


def has_date_name(text: str) -> bool:
    """True when a day or month name of one of the 15 languages is in ``text``."""
    folded = text.translate(_APOSTROPHE).casefold()
    for word in _WORD.findall(folded):
        if word in _NAMES:
            return True
        # "segunda-feira" becomes one word after the hyphen is dropped.
        tight = word.replace("-", "")
        if tight in _NAMES:
            return True
    # Hyphenated Portuguese weekdays as they are typed.
    tight_all = re.sub(r"[-\s]+", "", folded)
    for name in (
        "segundafeira",
        "terçafeira",
        "tercafeira",
        "quartafeira",
        "quintafeira",
        "sextafeira",
    ):
        if name in tight_all:
            return True
    return False


def names() -> frozenset[str]:
    """The day and month word list, for tests."""
    return _NAMES


__all__ = ["MAX_CHARS", "PROMPT_LINE", "has_date_name", "names", "needed"]
