# SPDX-License-Identifier: Apache-2.0
"""Mask personal data in a web-search query before it is sent (D141).

The query is a single string. Conversation history must not be passed in,
and this module never reads it. After cleaning, the query may be at most
200 characters.

Names, addresses, numbers and email addresses are found in the query.
Identifiers (email, phone, government and bank numbers, cards, secrets,
profile links, IP addresses, dates of birth) are replaced with placeholders
and never leave this computer in the clear. Names and addresses stay in
the outgoing text only after the person has been shown exactly what will
be sent and has answered yes. A name in lower case is noticed when its given
name or patronymic is known (``given_names``); a bare surname is not.

The privacy gateway finds labelled fields, IDs, cards, secrets and
checksummed numbers; without it nothing is sent. Free-text names and street
addresses, which the gateway does not look for, are found here.

This module does not talk to the network. Callers decide whether to send.
People-facing strings are English gettext keys; catalogues are not updated
in this change.
"""

from __future__ import annotations

import re
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from vilna_mcp_websearch.given_names import (
    AMBIGUOUS,
    GIVEN_NAMES,
    looks_like_patronymic,
    looks_like_surname,
)

MAX_QUERY = 200

READY = "ready"
NEEDS_CONFIRM = "needs_confirm"
TOO_LONG = "too_long"
EMPTY = "empty"
REFUSED = "refused"

# English gettext keys (shown to the person). The source string is the key.
NO_GATEWAY_TEXT = "The search was not sent: the check for personal data is not available."
TOO_LONG_TEXT = "The search query is too long. Use at most 200 characters."
EMPTY_TEXT = "The search query is empty."
REFUSED_TEXT = "The search was not sent."
PROMPT = (
    "This is the search query that will be sent:\n\n"
    "{query}\n\n"
    "It contains {kinds}. Send this search? Answer yes or no."
)

# Friendly English labels, also used as gettext keys, in display order.
KIND_LABELS = (
    ("name", "a name"),
    ("address", "an address"),
    ("email", "an email address"),
    ("phone", "a phone number"),
    ("number", "a number"),
    ("tax_id", "a tax number"),
    ("national_id", "a personal ID number"),
    ("card", "a card number"),
    ("iban", "an account number"),
    ("passport", "a passport number"),
    ("secret", "a secret"),
    ("ip", "an IP address"),
    ("profile", "a profile link"),
    ("birth_date", "a date of birth"),
)
_KIND_ORDER = {kind: i for i, (kind, _) in enumerate(KIND_LABELS)}
_KIND_TEXT = dict(KIND_LABELS)

# Identifiers never go out in the clear, even after the person says yes.
MASK_KINDS = frozenset(
    {
        "email",
        "phone",
        "number",
        "tax_id",
        "national_id",
        "card",
        "iban",
        "passport",
        "secret",
        "ip",
        "profile",
        "birth_date",
    }
)
# Names and addresses may go out only after the person has seen them and said yes.
KEEP_KINDS = frozenset({"name", "address"})

# Yes/no in Vilna's 15 languages (and a short form). Compared after casefold.
YES_WORDS = frozenset(
    {
        "y",
        "yes",
        "1",
        "так",
        "т",
        "sí",
        "si",
        "sì",
        "tak",
        "ja",
        "oui",
        "ano",
        "taip",
        "bai",
        "sim",
        "da",
    }
)
NO_WORDS = frozenset(
    {
        "n",
        "no",
        "2",
        "ні",
        "н",
        "nie",
        "nein",
        "non",
        "ne",
        "nu",
        "ez",
        "não",
        "nao",
    }
)

# Bidirectional controls that could spoof the confirm prompt.
_BIDI = frozenset(
    {
        0x061C,
        0x200E,
        0x200F,
        0x202A,
        0x202B,
        0x202C,
        0x202D,
        0x202E,
        0x2066,
        0x2067,
        0x2068,
        0x2069,
    }
)

# An address written so as not to be read by programs: "name [at] host.org".
_HIDDEN_EMAIL_RE = re.compile(
    r"(?<![\w.+-])[A-Za-z0-9._%+-]+?(?:[ \t]*(?:\[at\]|\(at\))[ \t]*|%40|[ \t]+@[ \t]+)"
    r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}",
    re.IGNORECASE,
)
_IBAN_DASHED_RE = re.compile(
    r"(?<![A-Za-z0-9-])[A-Za-z]{2}\d{2}(?:-\d{4}){2,7}(?:-\d{1,3})?(?![A-Za-z0-9-])"
)
# A national number written with dots: 612.345.678.
_DOTTED_PHONE_RE = re.compile(r"(?<![\w.])[6-9]\d{2}\.\d{3}\.\d{3}(?![\w]|\.\d)")
# A US social security number.
_SSN_RE = re.compile(r"(?<![\w-])\d{3}-\d{2}-\d{4}(?![\w-])")
# A key shorter than the shapes the gateway knows.
_SHORT_KEY_RE = re.compile(r"(?<![\w-])sk-(?=[A-Za-z0-9_-]*\d)[A-Za-z0-9_-]{12,}")
_BIRTH_RE = re.compile(
    r"(?:date of birth|born on|дата народження|дата рождения|fecha de nacimiento"
    r"|data de naixement|data urodzenia)(?: is)?[ \t]*[:\-]?[ \t]*"
    r"(?P<date>\d{1,4}[./-]\d{1,2}[./-]\d{1,4})",
    re.IGNORECASE,
)
_EMAIL_RE = re.compile(
    r"(?<![\w.+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"
)
# A run of 6 or more digits, not part of a longer run, optional spaces or hyphens
# inside. Years and short counts stay visible.
_LONG_NUMBER_RE = re.compile(r"(?<![\d+.])\d{6,18}(?!\d)")
# International or grouped phone. Groups are 1-4 digits so a following
# account number (6+ digits in one group) is not swallowed.
# An IBAN, also one cut short or with a wrong check digit: the gateway takes only
# valid ones.
_IBAN_RE = re.compile(
    r"(?<![A-Za-z0-9])[A-Za-z]{2}\d{2}(?:(?: ?\d{4}){2,7}(?: ?\d{1,3})?|[A-Za-z0-9]{11,30})"
    r"(?![A-Za-z0-9])"
)
_PHONE_RE = re.compile(
    r"(?<![\w\d])(?:\+|00)[ \t-]*(?:\(?\d{1,4}\)?[ \t.-]*){2,5}\d{2,4}(?!\d)"
    r"|(?<![\w\d])\(\d{3}\)[ \t-]?\d{3}[ \t-]?\d{4}(?!\d)"
)

# Street words in the 15 languages, longest first. Abbreviations keep the
# trailing dot; a word boundary is required before them, not after the dot
# (otherwise "вул. Квіткова" would not match).
_STREET_WORD = (
    r"вулиця|проспект|провулок|набережна|мікрорайон|бульвар|площа|площі|"
    r"проїзд|шосе|"
    r"boulevards?|boulevard|avenues?|avenue|streets?|street|squares?|square|"
    r"courts?|court|drives?|drive|lanes?|lane|roads?|road|"
    r"avenida|calle|plaza|paseo|carrera|camino|ronda|"
    r"ulica|aleja|osiedle|plac|"
    r"straße|strasse|platz|allee|gasse|ring|damm|ufer|"
    r"impasse|allée|chemin|cours|quai|rue|"
    r"piazzale|piazza|viale|vicolo|corso|largo|strada|via|"
    r"bulevardul|șoseaua|soseaua|piața|piata|aleea|"
    r"náměstí|namesti|třída|trida|nábřeží|nabrezi|ulice|"
    r"prospektas|aikštė|aikste|alėja|gatvė|gatve|"
    r"avinguda|travessia|passeig|carrer|rambla|plaça|placa|"
    r"camiño|estrada|praza|rúa|"
    r"etorbidea|pasealekua|kalea|"
    r"travessa|alameda|praça|praca|rua"
)
_STREET_ABBR = (
    r"просп\.|вул\.|пров\.|бул\.|пл\.|"
    r"blvd\.|ave\.|str\.|rd\.|ln\.|dr\.|sq\.|ct\.|st\.|avda\.|av\.|"
    r"ul\.|al\.|bd\.|nám\.|tř\."
)
# "my address: Kvitkova 5", with no street word.
_LABELLED_ADDRESS_RE = re.compile(
    r"(?:my address|home address|моя адреса|мій адрес|mi dirección|la meva adreça)"
    r"(?: is)?[ \t]*[:\-]?[ \t]*"
    r"(?P<address>(?:[^\W\d_][\w'’-]{0,40}[ \t]+){1,3}\d{1,4}\w?)\b",
    re.IGNORECASE,
)
# A keyword is a full street word (boundaries on both sides) or an abbreviation
# that ends with a dot (no boundary after the dot).
_KEYWORD = rf"(?:(?:{_STREET_WORD})\b|\b(?:{_STREET_ABBR}))"
_KEYWORD_RE = re.compile(rf"\b{_KEYWORD}", re.IGNORECASE)
# German-style compounds: Musterstraße, Hauptweg 5. "weg" is only a suffix
# here, so ordinary words are not streets.
_COMPOUND = r"[^\W\d_]{2,40}(?:straße|strasse|platz|gasse|allee|ring|damm|ufer|weg|str\.)"
_COMPOUND_RE = re.compile(rf"\b{_COMPOUND}\b", re.IGNORECASE)
_WORD = r"[^\W\d_][^\W\d_''’\-]{0,40}(?:[-'’][^\W\d_][^\W\d_]{0,40})*"
_WORD_RE = re.compile(_WORD)
_NUM = r"\d{1,4}[A-Za-zА-ЯІЇЄҐа-яіїєґ]?"
# "вул. Квіткова, буд. 5", "Kvitkova street, number 5".
_NUM_WORD = r"(?:(?:буд\.|будинок|дім|number|no\.|номер|número|núm\.|nº|№)[ \t]*)?"

# Tokens that look like a given name or surname when written in title case.
_TOKEN_RE = re.compile(rf"(?P<tok>{_WORD})|\S")

# Lowercased words that are not used as a personal name (function words,
# common nouns, geographic modifiers, short all-caps tags). German nouns
# that are often capitalised are included so two of them are not a name.
_STOP = frozenset(
    {
        # Search / questions / common (Latin, several languages)
        "a",
        "an",
        "the",
        "and",
        "or",
        "of",
        "for",
        "to",
        "in",
        "on",
        "at",
        "from",
        "with",
        "by",
        "as",
        "is",
        "are",
        "was",
        "be",
        "this",
        "that",
        "what",
        "how",
        "where",
        "when",
        "who",
        "why",
        "which",
        "find",
        "search",
        "look",
        "about",
        "please",
        "show",
        "tell",
        "give",
        "get",
        "make",
        "new",
        "old",
        "best",
        "open",
        "source",
        "north",
        "south",
        "east",
        "west",
        "united",
        "national",
        "international",
        "world",
        "city",
        "town",
        "country",
        "state",
        "county",
        "san",
        "los",
        "las",
        "santa",
        "saint",
        "são",
        "sao",
        "santo",
        "nova",
        "novo",
        "nueva",
        "nuevo",
        "grande",
        "grand",
        "great",
        "little",
        "york",
        "francisco",
        "angeles",
        "diego",
        "paulo",
        "mode",
        "night",
        "system",
        "python",
        "linux",
        "windows",
        "google",
        "wikipedia",
        "vilna",
        "gloxi",
        "searxng",
        "http",
        "https",
        "www",
        "com",
        "org",
        "net",
        "pdf",
        "api",
        "usb",
        "cpu",
        "gpu",
        "gps",
        "os",
        "uk",
        "usa",
        "eu",
        "un",
        "id",
        # Ukrainian
        "знайди",
        "знайти",
        "покажи",
        "шукай",
        "пошук",
        "мені",
        "мене",
        "моє",
        "моя",
        "мій",
        "цей",
        "ця",
        "це",
        "як",
        "що",
        "де",
        "коли",
        "хто",
        "чому",
        "та",
        "і",
        "й",
        "або",
        "на",
        "у",
        "в",
        "із",
        "з",
        "до",
        "для",
        "про",
        "після",
        "перед",
        "без",
        "над",
        "під",
        "при",
        "режим",
        "систему",
        "увімкнути",
        "вимкнути",
        "встановити",
        # Spanish / Catalan / Galician / Portuguese
        "busca",
        "buscar",
        "encuentra",
        "encontrar",
        "cómo",
        "como",
        "qué",
        "que",
        "dónde",
        "donde",
        "quién",
        "quien",
        "el",
        "la",
        "una",
        "de",
        "del",
        "en",
        "con",
        "por",
        "para",
        "activ",
        "activar",
        "modo",
        "nocturno",
        "nocturn",
        "noturno",
        "rua",
        "procura",
        "procurar",
        "encontre",
        "o",
        "do",
        "da",
        "dos",
        "das",
        "em",
        "ao",
        "sactiva",
        "s'activa",
        "activa",
        "troba",
        "trobar",
        "atopa",
        "atopar",
        "praza",
        "rúa",
        # Polish
        "znajdź",
        "znajdz",
        "szukaj",
        "jak",
        "co",
        "gdzie",
        "kiedy",
        "kto",
        "dlaczego",
        "i",
        "oraz",
        "w",
        "we",
        "na",
        "dla",
        "z",
        "ze",
        "od",
        "po",
        "przy",
        "tryb",
        "nocny",
        "włączyć",
        "wlaczyc",
        # German (including common capitalised nouns)
        "finde",
        "finden",
        "suche",
        "suchen",
        "wie",
        "wo",
        "wann",
        "wer",
        "warum",
        "und",
        "oder",
        "der",
        "die",
        "den",
        "dem",
        "des",
        "ein",
        "eine",
        "einem",
        "einen",
        "einer",
        "im",
        "am",
        "auf",
        "aus",
        "mit",
        "für",
        "fur",
        "von",
        "zu",
        "zum",
        "zur",
        "über",
        "uber",
        "nach",
        "bei",
        "ist",
        "sind",
        "nicht",
        "bitte",
        "bericht",
        "wetter",
        "nachricht",
        "zeitung",
        "leute",
        "stadt",
        "land",
        "haus",
        "arbeit",
        "programm",
        "datei",
        "fenster",
        "fehler",
        "hilfe",
        "frage",
        "antwort",
        "woche",
        "jahr",
        "monat",
        "tag",
        "zeit",
        "uhr",
        "seite",
        "beitrag",
        "artikel",
        "video",
        "foto",
        "bild",
        "musik",
        "spiel",
        "buch",
        "schule",
        "universität",
        "universitat",
        "regierung",
        "partei",
        "wahl",
        "markt",
        "preis",
        "geld",
        "konto",
        "nummer",
        "adresse",
        "name",
        "person",
        "freund",
        "familie",
        "kind",
        "frau",
        "mann",
        "herr",
        "nachtmodus",
        "einschalten",
        "schalten",
        "man",
        # French / Italian / Romanian
        "trouve",
        "trouver",
        "cherche",
        "chercher",
        "comment",
        "quoi",
        "où",
        "ou",
        "quand",
        "qui",
        "pourquoi",
        "le",
        "les",
        "une",
        "du",
        "au",
        "aux",
        "dans",
        "sur",
        "sous",
        "avec",
        "sans",
        "pour",
        "par",
        "est",
        "sont",
        "activer",
        "nuit",
        "trova",
        "trovare",
        "cerca",
        "cercare",
        "come",
        "cosa",
        "dove",
        "quando",
        "perché",
        "perche",
        "il",
        "lo",
        "gli",
        "uno",
        "di",
        "della",
        "dei",
        "delle",
        "su",
        "per",
        "è",
        "e",
        "attivare",
        "modalità",
        "modalita",
        "notturna",
        "găsește",
        "gaseste",
        "caută",
        "cauta",
        "cum",
        "ce",
        "unde",
        "când",
        "cand",
        "cine",
        "de ce",
        "și",
        "si",
        "sau",
        "în",
        "pe",
        "din",
        "pentru",
        "cu",
        "unei",
        "unui",
        "modul",
        "noapte",
        "activez",
        # Czech / Lithuanian / Basque
        "najdi",
        "najít",
        "najit",
        "hledej",
        "kde",
        "kdy",
        "kdo",
        "proč",
        "proc",
        "nebo",
        "v",
        "ve",
        "pro",
        "při",
        "pri",
        "režim",
        "rezim",
        "noční",
        "nocni",
        "zapnout",
        "rask",
        "rasti",
        "ieškok",
        "ieskok",
        "kaip",
        "kas",
        "kur",
        "kada",
        "kodėl",
        "kodel",
        "ir",
        "ar",
        "į",
        "nuo",
        "ant",
        "apie",
        "režimą",
        "rezima",
        "naktinį",
        "naktini",
        "įjungti",
        "ijungti",
        "bilatu",
        "aurkitu",
        "nola",
        "zer",
        "non",
        "noiz",
        "nor",
        "zergatik",
        "eta",
        "ala",
        "gaueko",
        "modua",
        "pizten",
    }
)

# Words that often stand next to a name without being a surname. They only
# matter for names in lower case.
_NOT_SURNAME_WORDS = """
чи або не а але вірші пісні фільм фільми книга книги новини погода рецепт рецепти
ціна купити відео фото день народження святий свята вулиця площа
weather news recipe recipes song songs movie book books price buy video photo
day birthday vs not but street square saint
"""
_NOT_SURNAME = frozenset(_NOT_SURNAME_WORDS.split())

# Lowercase particles allowed between name tokens (not themselves a name).
_PARTICLES = frozenset(
    {
        "de",
        "del",
        "della",
        "dos",
        "das",
        "van",
        "von",
        "der",
        "den",
        "ter",
        "ten",
        "bin",
        "da",
        "do",
        "du",
        "di",
        "la",
        "le",
        "el",
        "al",
        "y",
        "i",
        "e",
        "of",
        "d",
    }
)

_GATEWAY_KIND = {
    "EMAIL": "email",
    "PHONE": "phone",
    "TAX_ID": "tax_id",
    "NATIONAL_ID": "national_id",
    "CARD": "card",
    "IBAN": "iban",
    "PASSPORT": "passport",
    "SECRET": "secret",
    "IP": "ip",
    "PROFILE": "profile",
    "BIRTH_DATE": "birth_date",
    "NAME": "name",
    "ADDRESS": "address",
}


@dataclass(frozen=True)
class Span:
    """A stretch of the query that looks personal."""

    kind: str
    start: int
    end: int
    value: str
    mask: bool


@dataclass(frozen=True)
class Decision:
    """What may be sent, or what the person must confirm or shorten.

    ``outgoing`` is exactly the text that would leave this computer.
    ``original`` is the cleaned query before placeholders. It is kept only
    in this in-memory object so a caller can compare; it is never a network
    payload.
    """

    status: str
    outgoing: str
    original: str
    findings: tuple[Span, ...]
    prompt: str
    kinds: tuple[str, ...]

    @property
    def may_send(self) -> bool:
        return self.status == READY


class QueryGate:
    """Hold at most one pending confirmation. No conversation history."""

    def __init__(self) -> None:
        self._pending: Decision | None = None

    @property
    def pending(self) -> Decision | None:
        return self._pending

    def before_send(self, query: str) -> Decision:
        """Inspect a fresh query. A previous pending confirmation is dropped."""
        decision = inspect(query)
        self._pending = decision if decision.status == NEEDS_CONFIRM else None
        return decision

    def on_reply(self, text: str) -> Decision | None:
        """Consume a yes/no reply when a confirmation is waiting, else ``None``."""
        if self._pending is None:
            return None
        decision = resolve(self._pending, text)
        if decision.status in {READY, REFUSED}:
            self._pending = None
        else:
            self._pending = decision
        return decision


def inspect(query: str, *, confirmed: bool = False) -> Decision:
    """Decide whether ``query`` may be sent, must be confirmed, or is refused.

    ``query`` must be a single text. A list or dict (a conversation) is
    rejected. When ``confirmed`` is true, the person has already said yes
    to this outgoing text; identifiers are still masked.
    """
    if isinstance(query, (list, tuple, dict)):
        raise TypeError("the search query must be a single text, not a conversation")
    if not isinstance(query, str):
        raise TypeError("the search query must be a single text, not a conversation")
    text = _clean(query)
    if not text:
        return Decision(EMPTY, "", "", (), EMPTY_TEXT, ())
    if len(text) > MAX_QUERY:
        return Decision(TOO_LONG, "", text, (), TOO_LONG_TEXT, ())
    try:
        findings = tuple(_merge(_find(text)))
    except GatewayUnavailable:
        return Decision(REFUSED, "", text, (), NO_GATEWAY_TEXT, ())
    outgoing = _mask(text, findings)
    if len(outgoing) > MAX_QUERY:
        return Decision(TOO_LONG, "", text, findings, TOO_LONG_TEXT, _kinds_of(findings))
    kinds = _kinds_of(findings)
    if not findings:
        return Decision(READY, outgoing, text, (), "", ())
    if confirmed:
        return Decision(READY, outgoing, text, findings, "", kinds)
    prompt = PROMPT.format(query=outgoing, kinds=_join_kinds(kinds))
    return Decision(NEEDS_CONFIRM, outgoing, text, findings, prompt, kinds)


def resolve(decision: Decision, answer: str) -> Decision:
    """Apply the person's reply to a confirmation prompt."""
    if decision.status != NEEDS_CONFIRM:
        return decision
    if said_yes(answer):
        return Decision(
            READY,
            decision.outgoing,
            decision.original,
            decision.findings,
            "",
            decision.kinds,
        )
    if said_no(answer):
        return Decision(
            REFUSED,
            "",
            decision.original,
            decision.findings,
            REFUSED_TEXT,
            decision.kinds,
        )
    return decision


def said_yes(text: str) -> bool:
    """True when the person clearly said yes, in any of the 15 languages."""
    return _reply_word(text) in YES_WORDS


def said_no(text: str) -> bool:
    """True when the person clearly said no, in any of the 15 languages."""
    return _reply_word(text) in NO_WORDS


def _reply_word(text: str) -> str:
    if not isinstance(text, str):
        return ""
    folded = _clean(text).casefold().rstrip(".!,;")
    if not folded:
        return ""
    if folded in YES_WORDS or folded in NO_WORDS:
        return folded
    first = folded.split()[0].rstrip(".!,;")
    return first


def _clean(text: str) -> str:
    """NFKC, drop bidi and control characters, fold newlines into spaces."""
    text = unicodedata.normalize("NFKC", text)
    out: list[str] = []
    for i, ch in enumerate(text):
        if ch in "\t\n\r":
            out.append(" ")
            continue
        code = ord(ch)
        # "Name<invisible>Surname" stays two words, so that it is seen as a name.
        if unicodedata.category(ch) == "Cf" and _joins_two_words(text, i):
            out.append(" ")
            continue
        if code in _BIDI or unicodedata.category(ch) in {"Cf", "Cc", "Cs"}:
            continue
        out.append(ch)
    return re.sub(r" {2,}", " ", "".join(out)).strip()


def _joins_two_words(text: str, i: int) -> bool:
    """A small letter before the character at ``i`` and a capitalised word after it."""
    return 0 < i < len(text) - 2 and (
        text[i - 1].islower() and text[i + 1].isupper() and text[i + 2].islower()
    )


class GatewayUnavailable(Exception):
    """The privacy gateway cannot be imported or did not answer."""


def _find(text: str) -> list[Span]:
    # Identifiers first: a looser rule must not take a part of one and leave
    # the rest in the clear.
    # The gateway's labelled names and addresses are shown, not masked: they come last.
    gateway = _gateway_spans(text, [])
    # Whole valid IBANs, then anything shaped like one (before "phone" takes its
    # digits), then the other identifiers.
    found = [s for s in gateway if s.kind == "iban"]
    found.extend(_ibans(text, [(s.start, s.end) for s in found]))
    for span in gateway:
        if span.mask and not _overlaps(span.start, span.end, [(s.start, s.end) for s in found]):
            found.append(span)
    found.extend(_identifiers(text, [(s.start, s.end) for s in found]))
    taken = [(s.start, s.end) for s in found]
    found.extend(s for s in _addresses(text) if not _overlaps(s.start, s.end, taken))
    taken = [(s.start, s.end) for s in found]
    found.extend(_names(text, taken))
    taken = [(s.start, s.end) for s in found]
    found.extend(_lowercase_names(text, taken))
    taken = [(s.start, s.end) for s in found]
    found.extend(_emails(text, taken))
    found.extend(_phones(text, taken))
    found.extend(_long_numbers(text, taken))
    taken = [(s.start, s.end) for s in found]
    found.extend(s for s in gateway if not s.mask and not _overlaps(s.start, s.end, taken))
    return found


def _ibans(text: str, taken: list[tuple[int, int]]) -> list[Span]:
    return [
        Span("iban", m.start(), m.end(), m.group(0), mask=True)
        for m in _IBAN_RE.finditer(text)
        if not _overlaps(m.start(), m.end(), taken)
    ]


def _identifiers(text: str, taken: list[tuple[int, int]]) -> list[Span]:
    """Shapes of identifiers that the rules above and the gateway pass over."""
    out: list[Span] = []
    for kind, pattern, group in (
        ("email", _HIDDEN_EMAIL_RE, 0),
        ("iban", _IBAN_DASHED_RE, 0),
        ("phone", _DOTTED_PHONE_RE, 0),
        ("national_id", _SSN_RE, 0),
        ("secret", _SHORT_KEY_RE, 0),
        ("birth_date", _BIRTH_RE, "date"),
    ):
        for m in pattern.finditer(text):
            start, end = m.span(group)
            if not _overlaps(start, end, taken + [(s.start, s.end) for s in out]):
                out.append(Span(kind, start, end, text[start:end], mask=True))
    return out


def _overlaps(start: int, end: int, taken: list[tuple[int, int]]) -> bool:
    return any(start < other_end and other_start < end for other_start, other_end in taken)


def _addresses(text: str) -> list[Span]:
    """Street keyword or compound plus a nearby house number and name."""
    out: list[Span] = []
    for match in _COMPOUND_RE.finditer(text):
        span = _around_street(text, match.start(), match.end(), number_only=True)
        if span is not None:
            out.append(span)
    for match in _KEYWORD_RE.finditer(text):
        span = _around_street(text, match.start(), match.end(), number_only=False)
        if span is not None:
            out.append(span)
    for match in _LABELLED_ADDRESS_RE.finditer(text):
        start, end = match.span("address")
        out.append(Span("address", start, end, text[start:end], mask=False))
    return _merge(out)


def _around_street(text: str, kw_start: int, kw_end: int, *, number_only: bool) -> Span | None:
    """Extend a street word to the house number and the street's own name.

    The person's name is not pulled in: only the word next to the
    keyword (the street's own name) is taken on the side opposite the number.
    """
    after = text[kw_end:]
    before = text[:kw_start]
    # Keyword, then the street name, then a number: "вулиця Шевченка 5".
    right_full = re.match(
        rf"(?:[ \t]+{_WORD}){{1,3}}[ \t,]+{_NUM_WORD}{_NUM}\b", after, re.IGNORECASE
    )
    right_num = re.match(rf"[ \t,]+{_NUM_WORD}{_NUM}\b", after, re.IGNORECASE)
    # Number, then optional street name, then the keyword: "5 Shevchenko Street".
    left_full = re.search(rf"{_NUM}\b(?:[ \t]+{_WORD}){{0,3}}[ \t]+$", before, re.IGNORECASE)
    # Street name before the keyword, number after: "Ševčenkos gatvė 5".
    left_name = re.search(rf"(?:{_WORD}[ \t]+)$", before, re.IGNORECASE)

    start, end = kw_start, kw_end
    if right_full:
        end = kw_end + right_full.end()
    elif right_num and left_name:
        start = left_name.start()
        end = kw_end + right_num.end()
    elif right_num and number_only:
        end = kw_end + right_num.end()
    elif left_full:
        start = left_full.start()
    else:
        return None
    piece = text[start:end]
    return Span("address", start, end, piece, mask=False)


# A name the person says is theirs, however it is written.
_SAID_NAME_RE = re.compile(
    r"(?:my name is|мене звати|моє ім'я|me llamo|mi nombre es|em dic|nazywam się)[ \t]+"
    r"(?P<name>[^\W\d_][\w'’-]{1,40}(?:[ \t]+[^\W\d_][\w'’-]{1,40})?)",
    re.IGNORECASE,
)


def _names(text: str, taken: list[tuple[int, int]]) -> list[Span]:
    tokens: list[tuple[int, int, str, str]] = []
    for match in _TOKEN_RE.finditer(text):
        raw = match.group("tok")
        if not raw:
            continue
        tokens.append((match.start(), match.end(), raw, raw.casefold()))
    out: list[Span] = [
        Span("name", *m.span("name"), m.group("name"), mask=False)
        for m in _SAID_NAME_RE.finditer(text)
        if m.group("name").split()[0].casefold() not in _STOP
        and not _overlaps(*m.span("name"), taken)
    ]
    i = 0
    while i < len(tokens):
        start, end, raw, folded = tokens[i]
        if not _name_token(raw, folded) or _overlaps(start, end, taken):
            i += 1
            continue
        run = [(start, end, raw)]
        j = i + 1
        while j < len(tokens):
            n_start, n_end, n_raw, n_folded = tokens[j]
            if _overlaps(n_start, n_end, taken):
                break
            # Only join tokens that stand next to each other (a space or
            # particle between them, no punctuation gap longer than 3).
            gap = text[run[-1][1] : n_start]
            if not re.fullmatch(r"[ \t]+", gap) and not (
                n_folded in _PARTICLES and re.fullmatch(r"[ \t]+", gap)
            ):
                break
            if n_folded in _PARTICLES:
                # Look ahead: a particle counts only when a name token follows.
                if j + 1 < len(tokens) and _name_token(tokens[j + 1][2], tokens[j + 1][3]):
                    next_gap = text[n_end : tokens[j + 1][0]]
                    if re.fullmatch(r"[ \t]+", next_gap):
                        run.append((n_start, n_end, n_raw))
                        j += 1
                        continue
                break
            if _name_token(n_raw, n_folded):
                run.append((n_start, n_end, n_raw))
                j += 1
                continue
            break
        title_parts = [p for p in run if p[2].casefold() not in _PARTICLES]
        if len(title_parts) >= 2:
            span_start, span_end = run[0][0], run[-1][1]
            if not _overlaps(span_start, span_end, taken) and not _overlaps(
                span_start, span_end, [(s.start, s.end) for s in out]
            ):
                out.append(
                    Span("name", span_start, span_end, text[span_start:span_end], mask=False)
                )
            i = j
            continue
        i += 1
    return out


def _lowercase_names(text: str, taken: list[tuple[int, int]]) -> list[Span]:
    """Names that the title-case rule misses: «іван петренко», "marta viltova".

    A listed given name or a patronymic, with another word beside it that can
    be the rest of the name. One word alone is not a name, as in title case.
    """
    words = [
        (m.start(), m.end(), m.group(0).casefold().replace("’", "'"))
        for m in _WORD_RE.finditer(text)
    ]
    out = _initials(text, words, taken)
    for i, (start, end, word) in enumerate(words):
        given = word in GIVEN_NAMES or word in AMBIGUOUS
        if not given and not looks_like_patronymic(word):
            continue
        for step in (1, -1):
            j = i + step
            # "maria de santos": look past the particle.
            while 0 <= j < len(words) and words[j][2] in _PARTICLES:
                j += step
            if not 0 <= j < len(words):
                continue
            n_start, n_end, other = words[j]
            low, high = min(start, n_start), max(end, n_end)
            # Only words written next to each other, with at most a comma.
            between = text[min(end, n_end) : max(start, n_start)]
            if not all(part in _PARTICLES for part in between.replace(",", " ").split()):
                continue
            if word in AMBIGUOUS:
                if not looks_like_surname(other):
                    continue
            elif len(other) < 3 or other in _STOP or other in _NOT_SURNAME:
                continue
            spans = [(s.start, s.end) for s in out]
            if _overlaps(low, high, taken) or _overlaps(low, high, spans):
                continue
            out.append(Span("name", low, high, text[low:high], mask=False))
            break
    return out


def _initials(
    text: str, words: list[tuple[int, int, str]], taken: list[tuple[int, int]]
) -> list[Span]:
    """An initial beside a surname or a given name: «петренко і.», «олена в. ...»."""

    def initial(k: int) -> bool:
        return len(words[k][2]) == 1 and text[words[k][1] :].startswith(".")

    out: list[Span] = []
    for i, (start, end, _) in enumerate(words):
        if not initial(i):
            continue
        for step in (1, -1):
            j = i + step
            while 0 <= j < len(words) and initial(j):
                j += step
            if not 0 <= j < len(words):
                continue
            n_start, n_end, other = words[j]
            low, high = min(start, n_start), max(end + 1, n_end)
            # Initials, dots, spaces and a comma only.
            between = text[min(end, n_end) : max(start, n_start)]
            if any(len(part) > 1 for part in re.split(r"[ \t.,]+", between)):
                continue
            if other not in GIVEN_NAMES and not looks_like_surname(other):
                continue
            spans = [(s.start, s.end) for s in out]
            if _overlaps(low, high, taken) or _overlaps(low, high, spans):
                continue
            out.append(Span("name", low, high, text[low:high], mask=False))
            break
    return out


def _name_token(raw: str, folded: str) -> bool:
    if folded in _STOP or folded in _PARTICLES:
        return False
    if len(raw) < 2:
        return False
    return _is_title(raw)


def _is_title(word: str) -> bool:
    parts = re.split(r"[-'’]", word)
    if not parts or any(not p for p in parts):
        return False
    letters = [c for c in word if c.isalpha()]
    if len(letters) >= 2 and all(c.isupper() for c in letters):
        return True
    for part in parts:
        chars = [c for c in part if c.isalpha()]
        if not chars or not chars[0].isupper():
            return False
        if any(c.isupper() for c in chars[1:]) and not all(c.isupper() for c in chars):
            return False
        if any(c.islower() for c in chars[1:]):
            continue
        # A single capital letter (an initial) is allowed in a hyphenated
        # or dotted name; a one-letter part already failed len on the whole
        # word only if the whole word is short — initials like "I." are not
        # in this tokenizer. A part with no lowercase (e.g. "D") is ok if
        # it is an initial of length 1, otherwise it must be all-caps, already
        # handled above.
        if len(chars) > 1:
            return False
    return True


def _emails(text: str, taken: list[tuple[int, int]]) -> list[Span]:
    out: list[Span] = []
    for match in _EMAIL_RE.finditer(text):
        if _overlaps(match.start(), match.end(), taken):
            continue
        out.append(Span("email", match.start(), match.end(), match.group(0), mask=True))
    return out


def _phones(text: str, taken: list[tuple[int, int]]) -> list[Span]:
    out: list[Span] = []
    for match in _PHONE_RE.finditer(text):
        start, end = match.span()
        raw = match.group(0)
        # Do not swallow a following account number (a group of 6+ digits).
        cut = re.search(r"[ \t]+\d{6,}", raw)
        if cut:
            end = start + cut.start()
            raw = text[start:end]
        if _overlaps(start, end, taken):
            continue
        digits = re.sub(r"\D", "", raw)
        if not 8 <= len(digits) <= 15:
            continue
        out.append(Span("phone", start, end, raw, mask=True))
    return out


def _long_numbers(text: str, taken: list[tuple[int, int]]) -> list[Span]:
    out: list[Span] = []
    for match in _LONG_NUMBER_RE.finditer(text):
        if _overlaps(match.start(), match.end(), taken):
            continue
        # A date like 2026-12-05 has only 4+2+2 digits in groups; the pattern
        # may still join them if written 20261205. Leave dotted versions alone
        # (they look like versions, not account numbers).
        raw = match.group(0)
        if "." in raw:
            continue
        out.append(Span("number", match.start(), match.end(), raw, mask=True))
    return out


def _gateway_spans(text: str, taken: list[tuple[int, int]]) -> list[Span]:
    detect = _gateway_detect()
    if detect is None:
        raise GatewayUnavailable
    out: list[Span] = []
    try:
        findings = detect(text)
    except Exception as exc:
        raise GatewayUnavailable from exc
    for item in findings:
        kind = _GATEWAY_KIND.get(getattr(item, "kind", None) and str(item.kind), "")
        if not kind:
            continue
        start = int(item.start)
        end = int(item.end)
        if start < 0 or end > len(text) or start >= end:
            continue
        if _overlaps(start, end, taken) or _overlaps(start, end, [(s.start, s.end) for s in out]):
            continue
        mask = kind in MASK_KINDS
        # Labelled names and addresses are shown, not replaced.
        if kind in KEEP_KINDS:
            mask = False
        out.append(Span(kind, start, end, text[start:end], mask=mask))
    return out


def _gateway_detect() -> Any:
    """Return ``privacy_gateway.detect`` when the package can be imported."""
    _offer_gateway_path()
    try:
        from privacy_gateway import detect
    except ImportError:
        return None
    return detect


def _offer_gateway_path() -> None:
    # A checkout: mcp/websearch/src/vilna_mcp_websearch/ under the repository root.
    # An installed package imports privacy_gateway from the system instead.
    parents = Path(__file__).resolve().parents
    if len(parents) <= 4:
        return
    root = parents[4]
    src = root / "privacy-gateway" / "src"
    if src.is_dir() and str(src) not in sys.path:
        sys.path.append(str(src))


def _merge(spans: list[Span]) -> list[Span]:
    # Earlier, then longer, then masked (so an email wins over a loose name).
    ordered = sorted(spans, key=lambda s: (s.start, -(s.end - s.start), not s.mask))
    kept: list[Span] = []
    for span in ordered:
        if _overlaps(span.start, span.end, [(s.start, s.end) for s in kept]):
            continue
        kept.append(span)
    kept.sort(key=lambda s: s.start)
    return kept


def _mask(text: str, findings: tuple[Span, ...] | list[Span]) -> str:
    counts: dict[str, int] = {}
    parts: list[str] = []
    pos = 0
    for span in findings:
        parts.append(text[pos : span.start])
        if span.mask:
            counts[span.kind] = counts.get(span.kind, 0) + 1
            parts.append(f"[{span.kind.upper()}_{counts[span.kind]}]")
        else:
            parts.append(text[span.start : span.end])
        pos = span.end
    parts.append(text[pos:])
    return "".join(parts)


def _kinds_of(findings: tuple[Span, ...] | list[Span]) -> tuple[str, ...]:
    seen: list[str] = []
    for span in findings:
        if span.kind not in seen:
            seen.append(span.kind)
    seen.sort(key=lambda k: _KIND_ORDER.get(k, 99))
    return tuple(seen)


def _join_kinds(kinds: tuple[str, ...]) -> str:
    labels = [_KIND_TEXT.get(kind, kind) for kind in kinds]
    if not labels:
        return ""
    if len(labels) == 1:
        return labels[0]
    if len(labels) == 2:
        return f"{labels[0]} and {labels[1]}"
    return ", ".join(labels[:-1]) + f", and {labels[-1]}"
