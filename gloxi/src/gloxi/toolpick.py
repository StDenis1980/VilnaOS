# SPDX-License-Identifier: GPL-3.0-or-later
"""Pick the eight program functions the model sees for a message.

Gloxi offers the local model at most eight program functions at a time
(``FileTools.programs``). The built-in score counts stem hits. This module
keeps the same interface and the same sticky set (a function leaves only
when a new one is clearly better, so the local server can keep its cache),
but ranks operations with BM25 over:

- the word stems in ``program_words.toml`` (fifteen languages);
- the words of each operation's description;
- short everyday example phrases in ``data/program_examples.toml``.

The previous message of the conversation is counted with a lower weight, so
a follow-up such as "and now the opposite" or "quieter" still knows which
program the person was talking about, without drowning the new wording.

Greetings and thanks do not move the set: a function may enter only when
the message hits a stem or an example phrase, not on a faint match in a
description alone.
"""

from __future__ import annotations

import math
import re
import tomllib
from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

from gloxi import general_question, live_data
from gloxi.bm25_cache import (
    CompactIndex,
    build_compact,
    estimate_bytes,
    get_or_build,
    is_enabled,
    toolpick_key,
)
from gloxi.tools import (
    MAX_PROGRAM_FUNCTIONS,
    ProgramOperation,
    _fold,
    _folded_words,
    _has,
)

# How this picker is named in config ``[tools] picker`` and GLOXI_TOOLS_PICKER.
PICKER_STEMS = "stems"
PICKER_BM25 = "bm25"
PICKERS = (PICKER_STEMS, PICKER_BM25)

# BM25 parameters. Documents are short (stems, a description, a few phrases),
# so b is lower than the textbook 0.75: length normalisation would otherwise
# punish operations that have more example phrases.
BM25_K1 = 1.5
BM25_B = 0.45

# Term-frequency weights inside one operation's document.
OP_STEM_TF = 3.0
PROG_STEM_TF = 1.5
EXAMPLE_TF = 2.0
# Descriptions are English and often repeat the program name on every
# operation. They are a fallback for programs that have no stems yet, and
# only a whisper otherwise.
DESC_TF = 1.0
DESC_TF_WHEN_STEMS = 0.15

# The previous message of the conversation, relative to the current one.
PREVIOUS_WEIGHT = 0.35

# A new function enters the set only when it beats the weakest member by
# this ratio, or when that member scored nothing and the new score reaches
# MIN_ENTER. "Clearly better" keeps the offered set still (Build15.2).
STICKY_RATIO = 8.0
MIN_ENTER = 6.0

# A message longer than this is scored on its first slice only, so a pasted
# book cannot stall the picker.
MAX_QUERY_CHARS = 8000

_EXAMPLES_NAME = "program_examples.toml"
_WORD = re.compile(r"\w+", re.UNICODE)

# Languages of the example file, in the same order as program_words.toml.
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

# Function words in the fifteen languages: they appear in almost every
# example phrase ("the volume", "30 per cent") and must not move the set
# on "thank you for the help" or "what can you do". Compared after folding.
STOPWORDS = frozenset(
    _fold(word)
    for word in (
        "the",
        "for",
        "and",
        "are",
        "was",
        "were",
        "been",
        "mine",
        "you",
        "your",
        "yours",
        "our",
        "they",
        "them",
        "their",
        "its",
        "this",
        "that",
        "these",
        "those",
        "what",
        "which",
        "who",
        "whom",
        "whose",
        "how",
        "when",
        "where",
        "why",
        "does",
        "did",
        "can",
        "could",
        "would",
        "should",
        "will",
        "shall",
        "with",
        "from",
        "into",
        "about",
        "than",
        "then",
        "not",
        "yes",
        "just",
        "now",
        "here",
        "there",
        "too",
        "very",
        "also",
        "please",
        "tell",
        "telling",
        "say",
        "said",
        "ask",
        "asked",
        "give",
        "donne",
        "donner",
        "gib",
        "mir",
        "mich",
        "dir",
        "dich",
        "ola",
        "los",
        "las",
        "una",
        "del",
        "que",
        "como",
        "por",
        "pour",
        "per",
        "pela",
        "pola",
        "para",
        "con",
        "com",
        "sin",
        "son",
        "esta",
        "estan",
        "esto",
        "ese",
        "eso",
        "hay",
        "cual",
        "quien",
        "der",
        "die",
        "das",
        "den",
        "dem",
        "des",
        "ein",
        "eine",
        "einer",
        "einem",
        "einen",
        "und",
        "oder",
        "ins",
        "auf",
        "aus",
        "von",
        "mit",
        "fur",
        "zur",
        "zum",
        "ist",
        "sind",
        "war",
        "als",
        "auch",
        "bei",
        "nach",
        "uber",
        "unter",
        "vor",
        "wie",
        "wer",
        "wann",
        "nicht",
        "les",
        "une",
        "aux",
        "dans",
        "sur",
        "par",
        "avec",
        "sans",
        "sont",
        "qui",
        "quoi",
        "dont",
        "cet",
        "cette",
        "ces",
        "elle",
        "nous",
        "vous",
        "ils",
        "elles",
        "mon",
        "mes",
        "ton",
        "tes",
        "ses",
        "pas",
        "plus",
        "comment",
        "quand",
        "gli",
        "uno",
        "della",
        "dei",
        "delle",
        "alla",
        "nel",
        "nella",
        "che",
        "chi",
        "cosa",
        "quando",
        "dove",
        "questo",
        "questa",
        "questi",
        "queste",
        "non",
        "cel",
        "cea",
        "cei",
        "cele",
        "niste",
        "din",
        "sau",
        "cine",
        "cum",
        "cand",
        "unde",
        "este",
        "sunt",
        "meu",
        "mea",
        "mele",
        "lui",
        "lor",
        "pentru",
        "pro",
        "jsou",
        "kdo",
        "kdy",
        "kde",
        "nebo",
        "muj",
        "ant",
        "apie",
        "kad",
        "tai",
        "tas",
        "yra",
        "nera",
        "arba",
        "bet",
        "tavo",
        "jos",
        "kas",
        "kaip",
        "kada",
        "kur",
        "els",
        "amb",
        "sense",
        "aixo",
        "aquest",
        "aquesta",
        "meua",
        "meva",
        "uma",
        "dos",
        "nos",
        "nas",
        "onde",
        "nao",
        "minha",
        "essa",
        "isso",
        "eta",
        "edo",
        "dira",
        "baina",
        "ala",
        "nire",
        "zure",
        "bere",
        "zer",
        "noiz",
        "nola",
        "bat",
        "batzuk",
        "hori",
        "hau",
        "для",
        "про",
        "цей",
        "той",
        "мене",
        "мені",
        "мій",
        "моя",
        "моє",
        "вони",
        "його",
        "так",
        "або",
        "але",
        "був",
        "була",
        "було",
        "були",
        "скажи",
        "скажіть",
        "розкажи",
        "jak",
        "czy",
        "sie",
        "jest",
        "lub",
        "ale",
        "nie",
        "dime",
        "dis",
        "dimmi",
        "spune",
        "rekni",
        "pasakyk",
        "digues",
        "esan",
        "diz",
        "powiedz",
        "sag",
    )
)


# Words that remain in greetings, thanks and joke requests after stopwords
# are removed. If a message has no other content, it must not move the set.
# "una hora más tarde" still has "hora", so it is not treated as a greeting.
_PHATIC_WORDS = (
    "hello",
    "hallo",
    "hola",
    "ola",
    "ciao",
    "salut",
    "ahoj",
    "labas",
    "kaixo",
    "czesc",
    "dziekuje",
    "dziekuje",
    "dziekuje",
    "привіт",
    "дякую",
    "щиро",
    "добрий",
    "день",
    "доброго",
    "thanks",
    "thank",
    "merci",
    "danke",
    "gracias",
    "grazie",
    "multumesc",
    "diky",
    "dekuji",
    "aciu",
    "gracies",
    "grazas",
    "eskerrik",
    "esker",
    "obrigado",
    "obrigada",
    "aide",
    "ayuda",
    "ajuda",
    "axuda",
    "hilfe",
    "aiuto",
    "ajutor",
    "help",
    "pomoc",
    "pagalba",
    "laguntzagatik",
    "afternoon",
    "morning",
    "evening",
    "tarde",
    "tardes",
    "matin",
    "soir",
    "tag",
    "giorno",
    "ziua",
    "diena",
    "den",
    "egun",
    "boa",
    "bona",
    "buen",
    "buenas",
    "good",
    "guten",
    "bon",
    "bun",
    "dobry",
    "dobra",
    "dobry",
    "dzien",
    "laba",
    "buna",
    "dobry",
    "joke",
    "witz",
    "blague",
    "chiste",
    "zart",
    "dowcip",
    "barzelletta",
    "gluma",
    "vtip",
    "anekdot",
    "acudit",
    "txiste",
    "piada",
    "pokst",
    "жарт",
    "анекдот",
    "scurta",
    "kurzen",
    "kurze",
    "petite",
    "corto",
    "corta",
    "short",
    "labur",
    "muchas",
    "tante",
    "beaucoup",
    "vielen",
    "moltes",
    "moitas",
    "muito",
    "bardzo",
    "labai",
    "frumos",
    "mila",
    "szczere",
    "щиро",
)
PHATIC = frozenset(_fold(word) for word in _PHATIC_WORDS)


# A question or a creative request that needs no function of this computer
# (D360): the BM25 ranking then lets no new function into the offered set.
# A guess by the shape of the message, in uk, en and es; it errs towards
# offering functions as before. Words about the person's own things, files,
# mail, copies, the calendar or this computer keep the usual ranking, except
# in a concept question ("what is a VPN?", "how does email work?").
SHAPES = [
    # definition / identity
    r"що так(?:е|ий|а|і)\b",
    r"хто так(?:ий|а|і)\b",
    (
        r"хто "
        r"(?:написав|написала|намалював|намалювала|побудував|"
        r"побудувала|винайшов|відкрив|відкрила|був|була|композ|створив)"
    ),
    r"what (?:is|are|was|were)\b",
    r"who (?:is|are|was|were|wrote|painted|built|invented|discovered|composed|created)\b",
    r"qu[eé] (?:es|son|fue|fueron|era)\b",
    r"qui[eé]n (?:es|fue|era|escribi[oó]|pint[oó]|construy[oó]|invent[oó]|descubri[oó]|compuso)",
    # cause
    r"чому\b",
    r"why\b",
    r"por qu[eé]\b",
    # history time
    (
        r"коли "
        r"(?:почалася|почався|почалося|збудували|винайшли|було|був|"
        r"була|з'явив|заснув|народився|помер)"
    ),
    r"when (?:did|was|were)\b",
    r"cu[aá]ndo (?:empez|comenz|se invent|fue|naci|muri)",
    # how it works / how it is done in general
    r"як (?:працює|працюють|працювала|працював|утворюється|утворюються)",
    r"how (?:do|does|did) .+ work",
    r"how (?:is|are|was|were) .+ (?:formed|made|invented)",
    r"c[oó]mo funciona(?:n|ba|ban)?\b",
    r"як (?:приготувати|спекти|зварити|зробити вдома)",
    r"how (?:do i|to|can i) (?:cook|bake|make)\b",
    r"c[oó]mo se (?:prepara|hace)\b",
    # purpose
    r"навіщо\b",
    r"для чого\b",
    r"why is .+ useful",
    r"what is .+ for\b",
    r"para qu[eé] sirve",
    # count / superlative / location of the world
    r"скільки \w+ (?:на землі|у світі|у сонячній|в українській|в англійській|має|існує)",
    r"how many .+ (?:are there|does|do)\b",
    r"cu[aá]nt[oa]s\b",
    r"як(?:а|ий|е|і) (?:столиця|найвища|найдовша|найбільша|найменша|найглибша)",
    r"(?:what|which) is the (?:capital|tallest|longest|largest|smallest|highest|deepest)",
    r"cu[aá]l es (?:la|el) (?:capital|montaña|r[ií]o|desierto|pa[ií]s|ciudad)",
    r"qu[eé] planeta",
    r"which planet",
    r"яка планета",
    r"де (?:знаходиться|розташован)",
    r"where (?:is|are)\b",
    r"d[oó]nde (?:est[aá]|queda|se encuentra)",
    r"через які країни",
    r"which countries",
    r"por qu[eé] pa[ií]ses",
    r"як (?:швидко|краще|зберегти|навчитися|почати|вивести|обрати|доглядати)",
    r"how (?:do|does|did|can|should)\b",
    r"c[oó]mo (?:puedo|conservo|se|puedes)\b",
    r"how did .+ (?:in ancient|ancient)",
    r"як \w+ в давнину",
    # meaning / origin of words
    r"що означає",
    r"звідки походить",
    r"what does .+ mean",
    r"where does the word",
    r"qu[eé] significa",
    r"c[oó]mo se dice",
    r"how do you say",
    r"як перекласти",
    r"як правильно писати",
    r"what was\b",
    r"що таке",
    # creative
    (
        r"^(?:напиши|розкажи|придумай|запропонуй|склади) "
        r"(?!.*(?:чернетк|лист(?!івк)|пошт|відповід|email|нотатк|нагадуван|запис))"
    ),
    (
        r"^(?:write|tell me|make up|suggest|think of|compose) "
        r"(?!.*(?:draft|e-?mail|reply|letter|note|remind))"
    ),
    (
        r"^(?:escribe|cu[eé]ntame|inventa|sugiere|piensa) "
        r"(?!.*(?:borrador|correo|respuesta|carta|mensaje|nota|recordatorio))"
    ),
]
_SHAPE = re.compile("|".join("(?:" + s + ")" for s in SHAPES))

# Things of this computer or of the person: then a function may be needed.
_COMPUTER = re.compile(
    r"\b(?:комп'ютер|комп\b|ноутб|систем|налаштуван|гучн|звук|екран|тем[ауи]\b|vpn|wi-?fi|мереж|програм|застосун|вікн[оаіу]\b|"
    r"встановлен|оновлен|знімк|диск|пам'ят|батаре|акумулятор|заряд|"
    r"computer|laptop|system|setting|volume|sound|screen|theme|network|app|apps|application|"
    r"programs?\b|programming|window|installed|update|snapshot|disk|memory|battery|"
    r"ordenador|equipo|sistema|ajuste|volumen|sonido|pantalla|tema|la red\b|aplicaci|"
    r"programas?\b|ventana|instalad|actualiza|instant|disco|memoria|bater)"
)
_NOW = re.compile(
    r"\b(?:зараз|сьогодні|тепер|right now|now|today|current|currently|ahora|hoy|actual)\b"
)
_OWN = re.compile(r"\b(?:мене|мені|мною|мій|моя|моє|мої|my|mine|our|mis?|m[ií]o)\b")
# A concept question about a technology names it without asking to use it.
_CONCEPT = re.compile(
    r"^(?:що так(?:е|ий|а)|як працю(?:є|ють|вала|вав)|навіщо|для чого|як \w+ в давнину"
    r"|what (?:is|are|was|were)\b|how (?:do|does|did) .+ work|why is .+ useful|"
    r"how did .+ in ancient"
    r"|qu[eé] (?:es|son|fue)|c[oó]mo funciona|para qu[eé] sirve)"
)
_STATUS = re.compile(r"\b(?:стан|увімкн|останн|status|last|enabled|estado|última|encendid)\b")

_TOPIC = re.compile(
    r"\b(?:знімк|пошт|копі|календар|snapshot|backup|mail|calendar|copia|calendario|correo)\w*"
)
_POR_MI = re.compile(r"\bpor mi cuenta\b|\bon my own\b|\bсамостійно\b")

_NOTES = re.compile(r"\b(?:notebook|блокнот|libreta|нотатк|записк|note|notes|нотатка)\w*")

_DEVICE = re.compile(
    r"принтер|друку|printer|impresora|imprim|\b(?:цьому|цей|цього) комп|"
    r"this (?:computer|laptop|pc|system)\b|este (?:ordenador|equipo)\b"
)

_SOLAR = re.compile(r"сонячн\w* систем\w*|solar system|sistema solar")

_ACTION = re.compile(
    r"^(?:увімкни|вимкни|покажи|знайди|відкрий|запусти|зроби|постав|додай|видали|прочитай|"
    r"show|find|open|launch|make(?! "
    r"up)|set|enable|disable|list|"
    r"read|add|delete|remove|install|activa|muestra|busca|abre|haz|pon|añade|lee)\b"
)


def needs_no_tool(text: str) -> bool:
    low = " ".join(
        (text or "").lower().replace("’", "'").replace("¿", " ").replace("¡", " ").split()
    )
    if not low or len(low) > 200:
        return False
    if not _SHAPE.search(low):
        return False
    low_computer = _SOLAR.sub(" ", low)
    topic_ok = bool(_CONCEPT.search(low)) and not _STATUS.search(low)
    probe = _POR_MI.sub(" ", low.replace("листівк", ""))
    if topic_ok:
        probe = _TOPIC.sub(" ", probe)
    ours = general_question._OURS.search(probe)
    if ours or _OWN.search(_POR_MI.sub(" ", low)):
        return False
    if _NOW.search(low) or _ACTION.search(low):
        return False
    if _COMPUTER.search(low_computer) and not topic_ok:
        return False
    if _NOTES.search(low) or _DEVICE.search(low):
        return False
    return not live_data.kind(low)


@dataclass
class PickState:
    """The sticky set of one conversation, the same fields FileTools keeps."""

    chosen: list[str] = field(default_factory=list)
    asked: dict[str, int] = field(default_factory=dict)
    queries: int = 0
    previous: str = ""


class _TermBag:
    """Term frequencies of one operation, over interned term ids."""

    __slots__ = ("_compact", "_doc")

    def __init__(self, compact: CompactIndex, doc_id: int) -> None:
        self._compact = compact
        self._doc = doc_id

    def get(self, term: str, default: float = 0.0) -> float:
        freq = self._compact.frequency(self._doc, term)
        return default if freq == 0.0 else freq

    def __getitem__(self, term: str) -> float:
        if not isinstance(term, str) or not self._compact.contains(self._doc, term):
            raise KeyError(term)
        return self._compact.frequency(self._doc, term)

    def __contains__(self, term: object) -> bool:
        return isinstance(term, str) and self._compact.contains(self._doc, term)

    def __iter__(self):
        compact = self._compact
        for tid in compact.tf[self._doc]:
            yield compact.terms[tid]

    def keys(self):
        return iter(self)

    def items(self):
        compact = self._compact
        for tid, freq in compact.tf[self._doc].items():
            yield compact.terms[tid], freq

    def values(self):
        return self._compact.tf[self._doc].values()

    def __len__(self) -> int:
        return len(self._compact.tf[self._doc])


class _DfMap:
    """Document frequency of interned terms, looked up by the term string."""

    __slots__ = ("_compact",)

    def __init__(self, compact: CompactIndex) -> None:
        self._compact = compact

    def get(self, term: str, default: int = 0) -> int:
        compact = self._compact
        tid = compact.id_of(term)
        if tid is None or tid >= len(compact.df):
            return default
        return int(compact.df[tid])


@dataclass(frozen=True)
class _Index:
    """BM25 statistics for one snapshot of the offered operations."""

    names: tuple[str, ...]
    # function -> term -> tf (a view; term strings are interned once)
    tf: dict[str, _TermBag]
    df: _DfMap
    avgdl: float
    n: int
    length: dict[str, float]
    # For expanding a query word into stem terms.
    op_stems: tuple[str, ...]
    prog_stems: tuple[str, ...]
    # Folded example words (no prefix); a hit here counts as support.
    example_words: frozenset[str]
    # Operation / program stem strings, for support checks.
    all_stems: tuple[str, ...]
    compact: CompactIndex | None = None
    nbytes: int = 0


class ToolPick:
    """The eight program functions to offer now: same role as FileTools.programs."""

    def __init__(
        self,
        ops: Mapping[str, ProgramOperation],
        *,
        max_functions: int = MAX_PROGRAM_FUNCTIONS,
        previous_weight: float = PREVIOUS_WEIGHT,
        examples: Mapping[tuple[str, str], Sequence[str]] | None = None,
    ) -> None:
        self._ops = dict(ops)
        self._max = max(1, int(max_functions))
        self._previous_weight = previous_weight
        self._examples = examples
        self.state = PickState()
        self._index = build_index(self._ops, examples=examples)

    def programs(self, query: str | None = None) -> list[ProgramOperation]:
        """Other programs' operations to offer now, at most ``max_functions``."""
        chosen, asked, queries, previous = apply(
            self._ops,
            query,
            chosen=self.state.chosen,
            asked=self.state.asked,
            queries=self.state.queries,
            previous=self.state.previous,
            max_functions=self._max,
            previous_weight=self._previous_weight,
            examples=self._examples,
            index=self._index,
        )
        self.state = PickState(chosen=chosen, asked=asked, queries=queries, previous=previous)
        return [self._ops[name] for name in chosen]

    def reset(self) -> None:
        """A new conversation starts from the first functions again."""
        self.state = PickState()


def apply(
    ops: Mapping[str, ProgramOperation],
    query: str | None,
    *,
    chosen: Sequence[str],
    asked: Mapping[str, int],
    queries: int,
    previous: str = "",
    max_functions: int = MAX_PROGRAM_FUNCTIONS,
    previous_weight: float = PREVIOUS_WEIGHT,
    examples: Mapping[tuple[str, str], Sequence[str]] | None = None,
    index: _Index | None = None,
    keep: Collection[str] = (),
) -> tuple[list[str], dict[str, int], int, str]:
    """One ``programs()`` step. Returns chosen, asked, queries, previous.

    ``keep`` are functions the model called for the previous message: no
    newcomer takes their place in this step. A confirmation ("yes, do it") says
    nothing about what to do, and with few places a stray word in it moved the
    function just used out of the set.
    """
    order = list(ops)
    limit = max(1, int(max_functions))
    if len(order) <= limit:
        return list(order), dict(asked), queries, previous
    picked = [name for name in chosen if name in ops]
    picked += [name for name in order if name not in picked][: limit - len(picked)]
    next_previous = previous
    next_asked = dict(asked)
    next_queries = queries
    if query and needs_no_tool(query):
        # Nothing new enters; the set stays as it was, and so does the
        # previous message, which a short follow-up may still refer to.
        return picked, next_asked, next_queries, next_previous
    if query:
        next_queries = queries + 1
        ranked = scores(
            ops,
            query,
            previous=previous,
            previous_weight=previous_weight,
            examples=examples,
            index=index,
        )
        support = support_hits(ops, query, examples=examples, index=index)
        for name, score in ranked.items():
            if name in picked and score and support.get(name):
                next_asked[name] = next_queries
        wanted = sorted(
            (name for name, score in ranked.items() if support.get(name) and name not in picked),
            key=lambda name: (-ranked[name], order.index(name)),
        )
        entered: list[int] = []
        for name in wanted:
            free = [k for k in range(len(picked)) if picked[k] not in keep]
            if not free:
                break
            slot = min(
                free,
                key=lambda k: (ranked[picked[k]], next_asked.get(picked[k], 0), -k),
            )
            if not clearly_better(ranked[name], ranked[picked[slot]]):
                break
            picked[slot] = name
            next_asked[name] = next_queries
            entered.append(slot)
        # The slots that changed in this step keep their places (the rest of
        # the list, and the server's cache of it, stays as it was), but the
        # best of the newcomers takes the first of them: small models tend to
        # call the first fitting function they see.
        slots = sorted(set(entered))
        newcomers = sorted((picked[k] for k in slots), key=lambda name: -ranked[name])
        for k, name in zip(slots, newcomers, strict=True):
            picked[k] = name
        next_previous = query
    return picked, next_asked, next_queries, next_previous


def clearly_better(
    new: float, old: float, *, ratio: float | None = None, floor: float | None = None
) -> bool:
    """Whether ``new`` is clearly ahead of the member it would replace."""
    ratio = STICKY_RATIO if ratio is None else ratio
    floor = MIN_ENTER if floor is None else floor
    if new <= 0:
        return False
    if old <= 0:
        return new >= floor
    return new >= old * ratio or new >= old + floor


def scores(
    ops: Mapping[str, ProgramOperation],
    query: str,
    *,
    previous: str = "",
    previous_weight: float = PREVIOUS_WEIGHT,
    examples: Mapping[tuple[str, str], Sequence[str]] | None = None,
    index: _Index | None = None,
) -> dict[str, float]:
    """BM25 score of each operation for ``query``, plus a weaker previous message."""
    packed = index or build_index(ops, examples=examples)
    current = _bm25(packed, query)
    if not previous or previous_weight <= 0:
        return current
    earlier = _bm25(packed, previous)
    return {name: current[name] + previous_weight * earlier[name] for name in packed.names}


def is_phatic(query: str) -> bool:
    """True when the message is only a greeting, thanks, or a joke request."""
    words = [w for w in _query_words(query) if len(w) >= 3 and w not in STOPWORDS]
    return bool(words) and all(word in PHATIC for word in words)


def support_hits(
    ops: Mapping[str, ProgramOperation],
    query: str,
    *,
    examples: Mapping[tuple[str, str], Sequence[str]] | None = None,
    index: _Index | None = None,
) -> dict[str, bool]:
    """Whether the message hits a stem or an example word of each operation.

    Description-only matches are not support: they would move the set on
    "hello" or "thanks" whenever a description shared a short common word.
    """
    packed = index or build_index(ops, examples=examples)
    folded = _query_words(query)
    out: dict[str, bool] = {name: False for name in packed.names}
    if not folded or is_phatic(query):
        return out
    for name in packed.names:
        op = ops[name]
        if any(_has(folded, stem) for stem in (*op.stems, *op.program_stems)):
            out[name] = True
            continue
        terms = packed.tf[name]
        if any(f"e:{word}" in terms for word in folded):
            out[name] = True
    return out


def build_index(
    ops: Mapping[str, ProgramOperation],
    *,
    examples: Mapping[tuple[str, str], Sequence[str]] | None = None,
    use_cache: bool = True,
) -> _Index:
    """Document statistics for the operations, including example phrases.

    The compact index is built once per document set (a hash of the
    descriptions and example phrases) and reused for later selections.
    Pass ``use_cache=False`` to force a fresh index (tests, comparison).
    """
    phrases = examples if examples is not None else load_examples()
    if use_cache and is_enabled():
        key = toolpick_key(ops, phrases)
        return get_or_build(key, lambda: _build_index(ops, phrases), n_docs=len(ops))
    return _build_index(ops, phrases)


def _build_index(
    ops: Mapping[str, ProgramOperation],
    phrases: Mapping[tuple[str, str], Sequence[str]],
) -> _Index:
    """Build a compact BM25 index for ``ops``; not stored in the cache itself."""
    bags: list[dict[str, float]] = []
    example_words: set[str] = set()
    op_stems: set[str] = set()
    prog_stems: set[str] = set()
    names = tuple(ops)
    for op in ops.values():
        bag: Counter[str] = Counter()
        has_stems = bool(op.stems or op.program_stems)
        for stem in op.stems:
            bag[f"~{stem}"] += OP_STEM_TF
            op_stems.add(stem)
        for stem in op.program_stems:
            bag[f"#{stem}"] += PROG_STEM_TF
            prog_stems.add(stem)
        desc_weight = DESC_TF_WHEN_STEMS if has_stems else DESC_TF
        if desc_weight:
            for word in _content_words(f"{op.function} {op.description} {op.about}"):
                bag[f"w:{word}"] += desc_weight
        for phrase in phrases.get((op.tool, op.name), ()):
            for word in _content_words(phrase):
                bag[f"e:{word}"] += EXAMPLE_TF
                example_words.add(word)
        bags.append({term: weight for term, weight in bag.items() if weight > 0})
    compact = build_compact(bags)
    tf = {name: _TermBag(compact, i) for i, name in enumerate(names)}
    length = {name: compact.length[i] for i, name in enumerate(names)}
    packed = _Index(
        names=names,
        tf=tf,
        df=_DfMap(compact),
        avgdl=compact.avgdl or 1.0,
        n=compact.n,
        length=length,
        op_stems=tuple(sorted(op_stems)),
        prog_stems=tuple(sorted(prog_stems)),
        example_words=frozenset(example_words),
        all_stems=tuple(sorted(op_stems | prog_stems)),
        compact=compact,
        nbytes=estimate_bytes(compact) + sum(len(name) for name in names),
    )
    return packed


def load_examples(path: Path | None = None) -> dict[tuple[str, str], tuple[str, ...]]:
    """``(tool, operation) -> phrases`` from ``program_examples.toml``."""
    return _examples_from((path or _examples_path()).as_posix())


def examples_path() -> Path:
    return _examples_path()


def _examples_path() -> Path:
    return Path(__file__).resolve().parent / "data" / _EXAMPLES_NAME


@cache
def _examples_from(path: str) -> dict[tuple[str, str], tuple[str, ...]]:
    try:
        raw = Path(path).read_text(encoding="utf-8")
        data = tomllib.loads(raw)
    except (OSError, tomllib.TOMLDecodeError):
        return {}
    out: dict[tuple[str, str], tuple[str, ...]] = {}
    if not isinstance(data, dict):
        return {}
    for tool, entry in data.items():
        if not isinstance(tool, str) or not isinstance(entry, dict):
            continue
        operations = entry.get("operations")
        if not isinstance(operations, dict):
            continue
        for name, block in operations.items():
            if not isinstance(name, str) or not isinstance(block, dict):
                continue
            phrases: list[str] = []
            # Language keys first, in the file's usual order, then any others.
            keys = [lang for lang in LANGUAGES if lang in block] + [
                key for key in block if key not in LANGUAGES
            ]
            for key in keys:
                value = block[key]
                if isinstance(value, str) and value.strip():
                    phrases.append(value.strip())
                elif isinstance(value, list):
                    phrases.extend(
                        item.strip() for item in value if isinstance(item, str) and item.strip()
                    )
            if phrases:
                out[(tool, name)] = tuple(dict.fromkeys(phrases))
    return out


def _bm25(index: _Index, query: str) -> dict[str, float]:
    terms = _query_terms(index, query)
    out = {name: 0.0 for name in index.names}
    if not terms:
        return out
    k1, b = BM25_K1, BM25_B
    avgdl = index.avgdl or 1.0
    n = index.n
    for term in terms:
        df = index.df.get(term, 0)
        if df <= 0:
            continue
        idf = math.log(1.0 + (n - df + 0.5) / (df + 0.5))
        if idf <= 0:
            continue
        for name in index.names:
            freq = index.tf[name].get(term, 0.0)
            if freq <= 0:
                continue
            denom = freq + k1 * (1.0 - b + b * (index.length[name] / avgdl))
            out[name] += idf * (freq * (k1 + 1.0)) / denom
    return out


def _query_terms(index: _Index, query: str) -> tuple[str, ...]:
    """Unique query terms: the words themselves, plus every stem they hit."""
    folded = _query_words(query)
    if not folded:
        return ()
    terms: list[str] = []
    seen: set[str] = set()

    def add(term: str) -> None:
        if term not in seen:
            seen.add(term)
            terms.append(term)

    for word in folded:
        add(f"e:{word}")
        add(f"w:{word}")
        for stem in index.op_stems:
            if _has({word}, stem):
                add(f"~{stem}")
        for stem in index.prog_stems:
            if _has({word}, stem):
                add(f"#{stem}")
    return tuple(terms)


def _query_words(query: str) -> set[str]:
    text = query if len(query) <= MAX_QUERY_CHARS else query[:MAX_QUERY_CHARS]
    return _folded_words(text)


def _content_words(text: str) -> list[str]:
    """Folded words of at least three letters, in order, with repeats kept."""
    return [word for word in _WORD.findall(_fold(text)) if len(word) >= 3 and word not in STOPWORDS]


def clear_example_cache() -> None:
    """Tests reload the example file after writing a temporary one."""
    _examples_from.cache_clear()
