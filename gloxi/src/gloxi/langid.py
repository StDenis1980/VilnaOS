# SPDX-License-Identifier: GPL-3.0-or-later
"""The language of a person's message, for the fifteen languages of Gloxi (D110).

One guesser instead of three (``gloxi.bench.guess_language``,
``gloxi.helpdocs.guess_language`` and ``gloxi.answer_check._language``). No
model and no downloaded data: the letters only some of the languages use, a
short list of each language's most frequent words (at most 40, written for
Gloxi), a few word endings and ``¿ ¡``.

    detect("Відкрий Firefox, будь ласка")             -> ("uk", 0.9...)
    detect("dzięki", previous="pl")                    -> ("pl", ...)
    detect("ok", previous="de")                        -> ("de", 0.4)
    detect("Obri el fitxer", ui_lang="ca@valencia")    -> ("ca@valencia", ...)

Rules (ADR 0009 and the D110 brief):

* Cyrillic is Ukrainian. Russian is not one of Gloxi's languages: a Russian
  message gets the interface language, Ukrainian when the interface is
  Ukrainian or unknown.
* Valencian is written as Catalan is, so the text never says ``ca@valencia``:
  Catalan becomes Valencian only when the interface (or the previous message,
  which got its language the same way) is Valencian.
* A short message (1-3 words: «ok», «gràcies», «dzięki») keeps the language of
  the previous message. Without a previous message its own letters or words
  decide when they point clearly at one language («dzięki», «děkuji»), else
  the interface language does. Cyrillic stays Ukrainian even then: a change
  of alphabet is the person switching language, not a stray word.
* What is not language is left out before counting: code in backticks, and
  every word with a digit, ``/ \\ @ # _ = < > { } [ ] | ~ + $ % ^ & *`` or a dot
  inside (URLs, e-mail addresses, paths, file names, numbers, variables);
  emoji, bidi and other format characters. A capitalised word in the middle
  of a sentence (a program or a person: «Firefox», «Wiśniak») and text in
  quotes count much less, so an English program name in a Ukrainian sentence
  does not make it English.

``detect`` never raises on odd input; it reads at most ``MAX_INPUT``
characters of a message and scores at most ``MAX_CHARS`` of what is left.
Nothing is read from disk or the network, except that ``enabled()`` may
read Gloxi's config file once for the flag.
"""

from __future__ import annotations

import os
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from functools import cache

LANGUAGES = (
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
# The languages a text can show by itself (Valencian only through ui_lang).
TEXT_LANGUAGES = tuple(lang for lang in LANGUAGES if lang != "ca@valencia")

# A message of at most this many words is short: it keeps the earlier language.
SHORT_WORDS = 3
# Only this much of a message is looked at (after cleaning), so a pasted log
# cannot make the guess slow; before cleaning, four times as much.
MAX_CHARS = 4000
MAX_INPUT = 4 * MAX_CHARS
# Confidence when the language comes from somewhere other than the text.
PREVIOUS_CONFIDENCE = 0.4
UI_CONFIDENCE = 0.3

# The flag (config ``[language] langid`` / environment GLOXI_LANGID) that lets
# bench, helpdocs and answer_check use this module instead of their own guess.
FLAG_ENV = "GLOXI_LANGID"

# --- features -----------------------------------------------------------------------

# Frequent words, at most 40 per language. A word several languages share
# counts 1/n for each of the n languages.
WORDS: dict[str, str] = {
    "uk": "і й та що це як ні так дякую будь ласка добре мені ти ви ми він вона воно "
    "чи щоб бо або який яка яке коли де чому його її вже ще теж тут там привіт зроби",
    "en": "convert the and is are you your to of it that with this what how why please thanks "
    "thank yes can could would will my me i a an am hi no for from about have do should "
    "not all",
    "es": "cuántos el los las y que qué es en un una con del al se mi tu de a no muy pero cómo "
    "cuándo cuánto dónde sí si la gracias vale también hasta por me mis ya está favor "
    "porque",
    "pl": "i a o w nie się jest to na z że do jak czy tak proszę dzięki dziękuję mi mnie co "
    "ale bo ten ta dla od po już jeszcze kiedy gdzie dlaczego wszystkie który która "
    "być dobrze też przez",
    "de": "der die das und ist nicht ich du sie es ein eine einen mit auf für im am in zu "
    "zum den dem des von vom bitte danke ja nein auch aber wie was warum wenn mir mich "
    "noch schon",
    "fr": "combien le la les et est que qu' ne pas un une de des du au aux en à dans avec pour "
    "sur je j' tu il vous ce cette c' merci oui non très mais quand d' l' s'",
    "it": "quanto in il lo la le i e è che non no un una di da a o se del della nel nella per "
    "con sono mi ma anche grazie sì molto questo questa perché quando più come l' c'",
    "ro": "și este în in nu de la cu un o a se sunt pentru că care să sau toate dar cum ce mi "
    "îmi te rog mulțumesc da bine acest această pe din mai după până când foarte "
    "asta",
    "cs": "a je se na v že to není jsem pro jak s z do nebo ale co tak ano ne děkuji díky "
    "prosím mi mě který která když proč kde už ještě také jsi od po dobře všechny "
    "tento být",
    "lt": "ir yra kad ne su į tai kaip jūs aš man bet iš arba visi taip ačiū prašau gerai "
    "kas kodėl kur kai nes dar jau tik šis šį po iki ar jis ji mano savo labai būti "
    "kuris kurį",
    "ca": "el els la les i és que què no un una de teu en et se del dels al amb per molt també "
    "gràcies si sí aquest aquesta més quan l' d' s' ahir això ja com pot sense meva",
    "gl": "o os a as e é que de se non unha un do da dos no na co ao á teu polo pola moi tamén "
    "grazas xa con iso isto máis cando en está favor vai por ola ben venres",
    "eu": "eta da ez bai bat zure nire dut duzu du naiz zara baina hau hori edo ere dira "
    "dago zer nola zergatik non noiz mesedez eskerrik asko ondo ezin nahi behar egin "
    "ari gabe hemen oso arte den duen",
    "pt": "o os a as e é que de se não uma um do da dos no na com por ao à às quanto muito "
    "também obrigado já sim você isso mais até quando para em mas bem está favor vai",
}

# Letters (and ¿ ¡) that only some of the Latin languages use. Shared ones
# count 1/n as words do.
LETTERS: dict[str, str] = {
    "es": "ñ¿¡áéíóúü",
    "gl": "ñáéíóú",
    "pt": "ãõâêôçáéíóúà",
    "ca": "·çàèéíòóúï",
    "fr": "çàèéêëîïôûùœÿâ",
    "it": "àèéìòù",
    "ro": "ăâîșțşţ",
    "pl": "ąćęłńóśźż",
    "cs": "áčďéěíňóřšťúůýž",
    "lt": "ąčęėįšųūž",
    "de": "äöüß",
    "eu": "ñ",
}

# Pieces of words ("#" marks the end of a word), counted only on words that are
# not in WORDS. Shared ones count 1/n.
PIECES: dict[str, tuple[str, ...]] = {
    "en": ("th", "wh", "ing#", "ght", "ee", "ould", "ow#"),
    "es": ("ción", "ue", "ie", "ll", "ado#"),
    "gl": ("ción", "xa", "xe", "xi", "xo", "xu", "nh", "ns#", "ei", "ado#"),
    "pt": ("ção", "ções", "lh", "nh", "ão", "ei", "ado#", "ar#"),
    "ca": ("ny", "ció#", "cions#", "tg", "tj", "ix", "l·l", "es#", "ar#", "ts#"),
    "fr": ("eau", "eux", "oi", "ou", "aux#", "ais#", "ait#", "ée", "ment#", "er#"),
    "it": ("zion", "gli", "cch", "zz", "gg", "tt", "are#", "ere#"),
    "ro": ("ului", "ul#", "ție", "ții", "rea#", "ii#", "ește"),
    "de": ("sch", "ung#", "cht", "ich", "ei", "en#", "nn"),
    "pl": ("sz", "cz", "rz", "dz", "ów", "ść", "wie", "prz"),
    "cs": ("ní#", "ého", "ých", "ou#", "ně", "ov"),
    "lt": ("ių", "uo", "as#", "is#", "us#", "ai#"),
    "eu": ("tx", "tz", "ak#", "ko#", "ean#", "etan", "rr", "aren", "tze", "ek#", "ra#"),
}

WORD_WEIGHT = 1.0
LETTER_WEIGHT = 0.5
PIECE_WEIGHT = 0.25
# A name in the middle of a sentence, or text in quotes, counts this much.
NAME_WEIGHT = 0.25
QUOTE_WEIGHT = 0.3
# Without any frequent word or letter, pieces must add up to this much.
PIECES_ALONE = 1.0
# Context: the previous message and the interface tip a close call.
PREVIOUS_BONUS = 0.3
UI_BONUS = 0.15
# A short message decides by itself only with this much evidence and lead.
SHORT_MIN_SCORE = 1.0
SHORT_MIN_RATIO = 2.0

# Ukrainian against Russian (Russian is only recognised, never answered in).
UK_LETTERS = "іїєґ"
RU_LETTERS = "ыэъё"
_RU_WORDS = (
    "что это как нет да спасибо пожалуйста хорошо мне ты вы мы он она и с или какой "
    "когда чтобы потому его её уже ещё тоже здесь привет сделай найди открой можно "
    "нужно сколько почему"
)
RU_WORDS = frozenset(_RU_WORDS.split())

_VOCAB = {lang: frozenset(words.split()) for lang, words in WORDS.items()}
_WORD_SHARE = Counter(w for vocab in _VOCAB.values() for w in vocab)
_LETTER_OWNERS: dict[str, tuple[str, ...]] = {}
for _lang, _letters in LETTERS.items():
    for _ch in _letters:
        _LETTER_OWNERS[_ch] = (*_LETTER_OWNERS.get(_ch, ()), _lang)
_PIECE_OWNERS: dict[str, tuple[str, ...]] = {}
for _lang, _pieces in PIECES.items():
    for _piece in _pieces:
        _PIECE_OWNERS[_piece] = (*_PIECE_OWNERS.get(_piece, ()), _lang)
del _lang, _letters, _ch, _pieces, _piece

# --- cleaning -----------------------------------------------------------------------

_FENCE = re.compile(r"```.*?(?:```|\Z)", re.S)
_INLINE_CODE = re.compile(r"`[^`\n]*`")
_APOSTROPHES = str.maketrans({"’": "'", "ʼ": "'", "‘": "'", "´": "'"})
_CODE_CHARS = set("_/\\@#$%^&*=<>{}[]|~+")  # and any digit
# The Catalan middle dot of "l·l" stays inside its word, so the word keeps
# the Catalan letter "·" and the piece "l·l".
_TOKEN = re.compile(r"[^\W\d_]+(?:[·'][^\W\d_]+)*'?|'[^\W\d_]+", re.UNICODE)
_SENTENCE_BREAK = re.compile(r"[.!?¿¡«»\"“”„:;\n]")
_QUOTES = re.compile(r"«[^«»]*»|“[^“”]*”|„[^„“”]*[“”]")


def _strip_format(text: str) -> str:
    """NFC, without bidi marks, zero-width and other format characters."""
    text = unicodedata.normalize("NFC", text)
    return "".join(ch for ch in text if unicodedata.category(ch) not in ("Cf", "Co", "Cs"))


def _clean(text: str) -> str:
    text = _strip_format(text[:MAX_INPUT])
    text = _FENCE.sub(" ", text)
    text = _INLINE_CODE.sub(" ", text)
    text = text.translate(_APOSTROPHES)
    kept = []
    for chunk in re.split(r"(\s+)", text):
        core = chunk.strip(".,;:!?¿¡()«»\"“”„'-–—…")
        if core and any(ch in _CODE_CHARS or ch.isdigit() for ch in core):
            # A URL, an e-mail address, a path, a number, a variable: not language.
            kept.append(" ")
        elif core and "." in core:
            kept.append(" ")  # report.pdf, example.org without a scheme
        else:
            kept.append(chunk)
    return "".join(kept)[:MAX_CHARS]


def _split_apostrophe(token: str) -> list[str]:
    """``l'estiu`` → ``l'`` ``estiu``; ``Recorda'm`` → ``Recorda`` ``'m``."""
    if "'" not in token.strip("'") or _is_cyrillic_word(token):
        return [token.strip("'")] if token.strip("'") else []
    parts = [p for p in token.split("'")]
    out: list[str] = []
    for i, part in enumerate(parts):
        if not part:
            continue
        last = i == len(parts) - 1
        if not last and len(part) <= 4:
            out.append(part + "'")
        elif last and i > 0 and len(part) <= 2 and len(parts[i - 1]) > 4:
            out.append("'" + part)
        else:
            out.append(part)
    return out


def _is_cyrillic(ch: str) -> bool:
    return "\u0400" <= ch <= "\u04ff" or "\u0500" <= ch <= "\u052f"


def _is_cyrillic_word(word: str) -> bool:
    letters = [c for c in word if c.isalpha()]
    return bool(letters) and sum(_is_cyrillic(c) for c in letters) * 2 > len(letters)


@dataclass(frozen=True)
class _Token:
    text: str  # lower case
    weight: float  # 1, or less for a name or a quote
    name: bool


def _tokens(text: str) -> list[_Token]:
    letters_all = [c for c in text if c.isalpha()]
    shouted = bool(letters_all) and sum(c.isupper() for c in letters_all) > 0.6 * len(letters_all)
    quoted = [m.span() for m in _QUOTES.finditer(text)]  # in order, not nested
    next_quote = 0
    tokens: list[_Token] = []
    last_end = 0
    for match in _TOKEN.finditer(text):
        raw = match.group(0)
        gap = text[last_end : match.start()]
        start_of_sentence = not tokens or bool(_SENTENCE_BREAK.search(gap))
        last_end = match.end()
        letters = raw.strip("'")
        capital = letters[:1].isupper() and len(letters) > 1
        # "Firefox", "Wiśniak"; "OS", "PDF" too, unless the whole text is shouted.
        name = not start_of_sentence and capital and (not letters.isupper() or not shouted)
        weight = NAME_WEIGHT if name else 1.0
        while next_quote < len(quoted) and quoted[next_quote][1] <= match.start():
            next_quote += 1
        if next_quote < len(quoted) and quoted[next_quote][0] <= match.start():
            weight = min(weight, QUOTE_WEIGHT)
        for part in _split_apostrophe(raw):
            tokens.append(_Token(part.lower(), weight, name))
    return tokens


# --- scoring ------------------------------------------------------------------------


@dataclass
class Detection:
    """What ``details`` found: the answer, and why."""

    lang: str
    confidence: float
    source: str  # "text", "cyrillic", "russian", "previous", "ui", "none"
    words: int = 0
    scores: dict[str, float] = field(default_factory=dict)

    def as_tuple(self) -> tuple[str, float]:
        return self.lang, self.confidence


def canonical(lang: object) -> str | None:
    """One of LANGUAGES from a code or a locale (``uk_UA.UTF-8``, ``ca_ES@valencia``)."""
    if not isinstance(lang, str):
        return None
    value = lang.strip().lower().replace("-", "_")
    if not value:
        return None
    value = value.split(":")[0]
    base, _, modifier = value.partition("@")
    code = base.split(".")[0].split("_")[0]
    if code == "ca" and (modifier.startswith("valencia") or "valencia" in base):
        return "ca@valencia"
    return code if code in LANGUAGES else None


def ui_language(env: dict[str, str] | None = None) -> str | None:
    """The interface language as Python's gettext picks it, or None (English).

    The first of LANGUAGE, LC_ALL, LC_MESSAGES and LANG that is set decides;
    its entries are tried in order and ``C`` / ``POSIX`` ends the list, as in
    ``gettext.find``.
    """
    env = os.environ if env is None else env
    value = next(
        (env.get(var) for var in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG") if env.get(var)), ""
    )
    for part in value.split(":"):
        if part.split(".")[0].upper() in ("C", "POSIX"):
            return None
        found = canonical(part)
        if found:
            return found
    return None


# Basque and German share almost no frequent words with the Iberian languages,
# but some of their word pieces ("ra#", "ich") occur in Iberian words. When such
# pieces alone put eu or de ahead of languages that have frequent words or
# letters of their own, and the lead is small, the piece-only guess gives way.
PIECE_ONLY_YIELDS = frozenset({"eu", "de"})
PIECE_ONLY_MARGIN = 0.1


def _score(tokens: list[_Token]) -> tuple[dict[str, float], bool]:
    """Scores per language, and whether any word or letter (not only pieces) counted."""
    scores, solid, _strong = _score_parts(tokens)
    return scores, solid


def _score_parts(
    tokens: list[_Token],
) -> tuple[dict[str, float], bool, dict[str, float]]:
    """`_score`, plus the part of each score that comes from frequent words and letters."""
    scores = dict.fromkeys(TEXT_LANGUAGES, 0.0)
    strong = dict.fromkeys(TEXT_LANGUAGES, 0.0)
    solid = False
    for token in tokens:
        word = token.text
        if _is_cyrillic_word(word):
            continue
        owners = [lang for lang, vocab in _VOCAB.items() if word in vocab and lang != "uk"]
        if owners:
            solid = True
            share = WORD_WEIGHT * token.weight / _WORD_SHARE[word]
            for lang in owners:
                scores[lang] += share
                strong[lang] += share
        for ch in word:
            letter_owners = _LETTER_OWNERS.get(ch)
            if letter_owners:
                solid = True
                share = LETTER_WEIGHT * token.weight / len(letter_owners)
                for lang in letter_owners:
                    scores[lang] += share
                    strong[lang] += share
        if owners:
            continue
        marked = word.strip("'") + "#"
        for piece, piece_owners in _PIECE_OWNERS.items():
            count = marked.count(piece)
            if count:
                share = PIECE_WEIGHT * token.weight * count / len(piece_owners)
                for lang in piece_owners:
                    scores[lang] += share
    return (
        {lang: round(score, 6) for lang, score in scores.items()},
        solid,
        {lang: round(score, 6) for lang, score in strong.items()},
    )


def _yield_piece_only(scores: dict[str, float], strong: dict[str, float]) -> dict[str, float]:
    """Lower a eu or de score that comes from word pieces alone below close word evidence."""
    best = max(scores, key=lambda lang: scores[lang])
    if (
        best in PIECE_ONLY_YIELDS
        and strong[best] == 0
        and scores[best] > 0
        and sum(1 for value in scores.values() if value == scores[best]) == 1
    ):
        worded = [lang for lang in scores if strong[lang] > 0]
        if worded:
            top = max(worded, key=lambda lang: scores[lang])
            if scores[best] - scores[top] <= PIECE_ONLY_MARGIN:
                scores = dict(scores)
                scores[best] = round(max(0.0, scores[top] - 0.001), 6)
    return scores


def _cyrillic_side(tokens: list[_Token], raw: str) -> str | None:
    """For a message written in Cyrillic, Ukrainian ("uk") or Russian ("ru"); else None."""
    cyr = latin = 0.0
    for token in tokens:
        for ch in token.text:
            if not ch.isalpha():
                continue
            if _is_cyrillic(ch):
                cyr += token.weight
            else:
                latin += token.weight
    if cyr <= 0 or cyr < latin:
        return None
    low = raw.lower()
    uk = sum(low.count(ch) for ch in UK_LETTERS)
    ru = sum(low.count(ch) for ch in RU_LETTERS)
    words = [t.text for t in tokens if _is_cyrillic_word(t.text)]
    uk += sum(1 for w in words if w in _VOCAB["uk"]) + sum(1 for w in words if "'" in w)
    ru += sum(1 for w in words if w in RU_WORDS)
    return "ru" if ru > uk else "uk"


def _context(previous: str | None, ui: str | None) -> tuple[str, float, str] | None:
    if previous:
        return previous, PREVIOUS_CONFIDENCE, "previous"
    if ui:
        return ui, UI_CONFIDENCE, "ui"
    return None


def _valencian(lang: str, previous: str | None, ui: str | None) -> str:
    if lang == "ca" and "ca@valencia" in (ui, previous):
        return "ca@valencia"
    return lang


def details(text: object, *, previous: object = None, ui_lang: object = None) -> Detection:
    """``detect`` with the reasons: where the answer came from and the scores."""
    prev = canonical(previous)
    ui = canonical(ui_lang)
    raw = _clean(text if isinstance(text, str) else "")
    tokens = _tokens(raw)
    words = len(tokens)

    side = _cyrillic_side(tokens, raw)
    if side == "uk":
        cyr_letters = sum(1 for t in tokens for c in t.text if _is_cyrillic(c))
        confidence = 0.6 + 0.4 * min(1.0, cyr_letters / 12)
        return Detection("uk", round(confidence, 3), "cyrillic", words)
    if side == "ru":
        lang = ui if ui and ui != "uk" else "uk"
        return Detection(lang, 0.5, "russian", words)

    scores, solid, strong = _score_parts(tokens)
    # ¿ and ¡ are not part of any word; only Spanish writes them.
    if "¿" in raw or "¡" in raw:
        scores["es"] += LETTER_WEIGHT
        strong["es"] += LETTER_WEIGHT
        solid = True
    scores = _yield_piece_only(scores, strong)
    if not solid and max(scores.values()) < PIECES_ALONE:
        # A few word pieces alone ("Gloxi" has the Galician "xi") are no evidence.
        scores = dict.fromkeys(scores, 0.0)
    tipped = dict(scores)
    for lang, bonus in ((prev, PREVIOUS_BONUS), (ui, UI_BONUS)):
        base = "ca" if lang == "ca@valencia" else lang
        if base in tipped and tipped[base] > 0:
            tipped[base] += bonus
    ranked = sorted(tipped.items(), key=lambda kv: (-kv[1], TEXT_LANGUAGES.index(kv[0])))
    best_lang, best = ranked[0]
    second = ranked[1][1]
    fallback = _context(prev, ui)

    if best <= 0:
        if fallback:
            return Detection(*fallback, words, scores)
        return Detection("en", 0.0, "none", words, scores)

    if words <= SHORT_WORDS:
        # A short reply carries on the conversation: the previous language
        # wins. Without one, the text decides when it is clear, else the
        # interface does.
        if prev:
            agrees = ("ca" if prev == "ca@valencia" else prev) == best_lang
            confidence = 0.6 if agrees else PREVIOUS_CONFIDENCE
            return Detection(prev, confidence, "previous", words, scores)
        raw_ranked = sorted(scores.values(), reverse=True)
        own, runner = raw_ranked[0], raw_ranked[1]
        clear = own >= SHORT_MIN_SCORE and own >= SHORT_MIN_RATIO * runner
        if not clear and fallback:
            return Detection(*fallback, words, scores)
        if not clear and best == second:
            return Detection("en", 0.0, "none", words, scores)

    lead = (best - second) / best
    amount = min(1.0, best / 3.0)
    confidence = round(min(0.99, 0.15 + 0.85 * lead * amount), 3)
    return Detection(_valencian(best_lang, prev, ui), confidence, "text", words, scores)


def detect(text: object, *, previous: object = None, ui_lang: object = None) -> tuple[str, float]:
    """``(lang, confidence)``: one of LANGUAGES and a number from 0 to 1.

    ``previous`` is the language of the person's previous message, ``ui_lang``
    the interface language (a code or a locale). Confidence 0 means the text
    had nothing to go by and there was no context either ("en" is returned).
    """
    return details(text, previous=previous, ui_lang=ui_lang).as_tuple()


def guess(text: object) -> str | None:
    """The old ``guess_language`` contract: a language, or None with nothing to go by.

    No context is used, so a tie of the best languages is None too. Cyrillic is
    "uk" even when it is Russian (the callers check Russian letters themselves).
    """
    found = details(text)
    if found.source in ("cyrillic", "russian"):
        return "uk"
    ranked = sorted(found.scores.values(), reverse=True)
    if ranked[0] == ranked[1]:  # nothing at all (0 = 0), or a tie
        return None
    return found.lang


# D369 (F4): Ukrainian words that carry no Ukrainian-only letter and are not in
# WORDS["uk"]. A Cyrillic message with one of them is not taken for Russian.
_UK_PLAIN_WORDS = frozenset(
    (
        "треба",
        "зробити",
        "зробить",
        "робить",
        "робиш",
        "файл",
        "файли",
        "пошта",
        "пошту",
        "лист",
        "листа",
        "допоможи",
        "допомогти",
        "друже",
        "друзі",
        "зараз",
        "потім",
        "гаразд",
        "вибачте",
        "шо",
        "мене",
        "тобі",
        "нас",
        "вас",
        "їх",
        "моя",
        "моє",
        "мої",
        "твій",
        "наш",
        "ваш",
        "цей",
        "ця",
        "ці",
        "той",
        "буде",
        "буду",
        "нема",
        "немає",
        "якщо",
        "добрий",
        "добра",
        "добраніч",
        "новий",
        "нова",
        "файно",
        "гарно",
        "гарний",
        "ж",
        "бо",
        "кажу",
        "каже",
        "пішли",
        "піти",
        "йти",
        "йду",
        "знати",
        "знаю",
        "хочу",
        "хочеш",
        "може",
    )
)


def guess_for_hint(text: object, ui_lang: object = None) -> str | None:
    """``guess`` for ``lang_hint.choose``: Russian gives the interface language.

    ``guess`` keeps its old contract and answers "uk" for Russian. A caller
    that knows the interface language can use this instead: when the message
    is Russian (``details`` source "russian") and no word of it is Ukrainian,
    the interface language is returned, unless that is Ukrainian or unknown.
    Ukrainian, surzhyk with a Ukrainian word and every other text get exactly
    what ``guess`` returns.
    """
    found = details(text)
    if found.source == "russian":
        raw = _clean(text if isinstance(text, str) else "")
        words = [t.text for t in _tokens(raw) if _is_cyrillic_word(t.text)]
        ukrainian = any(
            any(ch in UK_LETTERS for ch in word)
            or "'" in word
            or word in _VOCAB["uk"]
            or word in _UK_PLAIN_WORDS
            for word in words
        )
        ui = canonical(ui_lang)
        if not ukrainian and ui and ui != "uk":
            return ui
        return "uk"
    return guess(text)


# --- the flag -----------------------------------------------------------------------


def _truthy(value: object) -> bool:
    if isinstance(value, bool):
        return value
    return isinstance(value, str) and value.strip().lower() in ("1", "true", "yes", "on")


@cache
def _config_flag() -> bool:
    try:
        from gloxi.config import load_settings

        return bool(getattr(load_settings(), "langid", False))
    except Exception:  # a broken or unreadable config leaves the old behaviour
        return False


def enabled(env: dict[str, str] | None = None) -> bool:
    """Whether bench, helpdocs and answer_check use this module (off by default).

    GLOXI_LANGID in the environment wins; otherwise ``[language] langid`` of
    Gloxi's config file, read once per process.
    """
    env = os.environ if env is None else env
    value = env.get(FLAG_ENV)
    if value is not None and value.strip():
        return _truthy(value)
    return _config_flag()


__all__ = [
    "FLAG_ENV",
    "LANGUAGES",
    "LETTERS",
    "MAX_CHARS",
    "MAX_INPUT",
    "PIECES",
    "SHORT_WORDS",
    "TEXT_LANGUAGES",
    "WORDS",
    "Detection",
    "canonical",
    "detect",
    "details",
    "enabled",
    "guess",
    "ui_language",
]
