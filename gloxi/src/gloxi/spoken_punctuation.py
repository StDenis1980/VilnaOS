# SPDX-License-Identifier: GPL-3.0-or-later
"""Spoken punctuation in continuous Ukrainian, English and Spanish dictation.

gloxi.voice.punctuation converts a command only when the speech model set it off
with pauses. This module also converts commands said in one breath, and leaves
the same words alone when their neighbours show that they are ordinary words.
The base vocabulary comes from the existing module.
Off unless GLOXI_SPOKEN_PUNCTUATION=1.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from gloxi.voice import punctuation

ENABLE_ENV = "GLOXI_SPOKEN_PUNCTUATION"
MAX_BYTES = 64 * 1024
LANGUAGES = ("uk", "en", "es")
LINE, PARAGRAPH = punctuation.LINE, punctuation.PARAGRAPH
BREAKS = (LINE, PARAGRAPH)


def _set(words: str) -> frozenset[str]:
    return frozenset(words.split())


# Optional vowel accents; ñ remains distinct from n.
_SPANISH_ACCENTS = str.maketrans("áéíóúü", "aeiouu")


def _key(text: str, lang: str = "") -> str:
    key = " ".join(unicodedata.normalize("NFC", text).casefold().split())
    return key.translate(_SPANISH_ACCENTS) if lang == "es" else key


# Bare "кому" also means "to whom", so it is a comma only after "постав".
_EXTRA: dict[str, dict[str, str]] = {
    "uk": {
        **{
            f"{verb} {noun}": mark
            for verb in ("постав", "поставте")
            for noun, mark in (
                ("кому", ","),
                ("кома", ","),
                ("крапку", "."),
                ("крапка", "."),
                ("знак питання", "?"),
            )
        },
        "крапку": ".",
    },
    "en": {},
    "es": {
        "punto y seguido": ".",
        "signo de pregunta": "?",
    },
}

# The previous word makes the command part of a noun phrase or a mention.
_BEFORE: dict[str, frozenset[str]] = {
    "uk": _set(
        """
        в у на до від із з зі про без для після перед між через біля
        ця цей ці цю цієї цього цим
        кожен кожна кожне кожну кожної кожного
        яка який яке яку якого які якась якийсь якесь якусь
        одна одне одну інша інший інше іншу таку така такий таке
        зайва зайвий зайву зайве потрібна потрібний червона чорна синя біла зелена
        слово слова словом словами словах вислів вираз термін
        бракує бракувало немає нема
        означає означають значить називається зветься
        мала маленька велика
        з'явилася з’явилася зявилася з'явився з’явився з'явилося з’явилося
        з'явиться з’явиться видно намальована намальований
        """
    ),
    "en": _set(
        """
        a an the this that these those my your his her our their its
        each every any some another other
        of in on at to from with without before after between about into during
        word words term expression called named spell spelling
        trial grace waiting probationary renewal long short whole extended same
        oxford decimal serial red
        means meaning meant said
        """
    ),
    "es": _set(
        """
        el la los las un una unos unas al del
        este esta estos estas ese esa esos esas aquel aquella
        mi mis tu tus su sus nuestro nuestra
        cada otro otra algún alguna cualquier ningún ninguna
        de en con sin por para desde hasta sobre entre
        palabra palabras expresión término llamado llamada
        falta faltan faltaba
        primer primera último última mismo misma
        significa
        """
    ),
}

# A dictated question may end with a preposition: "what are you looking at".
_PREPOSITIONS: dict[str, frozenset[str]] = {
    "uk": _set("в у на до від із з зі про без для після перед між через біля"),
    "en": _set("of in on at to from with without before after between about into during"),
    "es": _set("de en con sin por para desde hasta sobre entre"),
}

# Spanish subjunctive "que coma" ("that he eat").
_SUBJUNCTIVE = _set("que ella él usted ustedes niño niña bebé")
_EATING = _set(
    "más mas ahora mucho mucha poco poca algo nada bien mal fruta verduras carne "
    "pescado aquí aqui solo solamente todos todas todo"
)

# The following word talks about the punctuation mark itself.
_AFTER: dict[str, frozenset[str]] = {
    "uk": _set(
        "означає означають значить позначає позначають розділяє розділяють "
        "вживається використовується ставиться пишеться є було була розділовий"
    ),
    "en": _set("is was are were means meant indicates separates marks stands"),
    "es": _set("es era significa indican indica señala separa sirve se inicial final"),
}

# These words can begin the next clause after a comma.
_FOLLOWING_QUESTIONS: dict[str, frozenset[str]] = {
    "uk": _set("є було була"),
    "en": _set("is was are were"),
    "es": _set("es era se"),
}

_PHRASES: dict[tuple[str, str], frozenset[str]] = {
    ("uk", "крапка"): _set("перетину дотику зору відліку кипіння"),
    ("uk", "крапку"): _set("перетину дотику зору відліку кипіння"),
    ("uk", "новий рядок"): _set("таблиці тексту документа файлу списку коду починається містить"),
    ("uk", "з нового рядка"): _set("таблиці документа"),
    ("en", "period"): _set("of ends ended starts started begins began lasting"),
    ("en", "new line"): _set("of"),
    ("en", "newline"): _set("of"),
    ("en", "full stop"): _set("of"),
    ("es", "punto"): _set("de del muerto clave débil fuerte medio crítico exacto"),
    ("es", "nueva linea"): _set("de del contiene empieza comienza"),
}

_AFTER_PHRASES: dict[str, tuple[str, ...]] = {
    "uk": (
        "як розділовий знак",
        "як знак",
        "як символ",
        "як частина",
        "це розділовий знак",
        "це знак",
    ),
    "en": ("as punctuation", "as a punctuation mark", "separated values"),
    "es": ("como signo", "como símbolo", "como puntuación"),
}

# Two mentioned marks joined by a conjunction: "comma and period".
_JOINERS = {
    "uk": _set("і й та або чи"),
    "en": _set("and or"),
    "es": _set("y o"),
}

_ESCAPE = {
    "uk": _set("буквально дослівно"),
    "en": _set("literally literal"),
    "es": _set("literalmente literal"),
}

_LETTER = r"[\w\u0300-\u036f]"
_TOKEN = re.compile(_LETTER + r"+(?:['’ʼ-]" + _LETTER + r"+)*|" + r"\s+|.", re.DOTALL)
_WORD = re.compile(_LETTER)
_CLOSE = "»”)]"
_PAIRS = {
    "«": "»",
    "“": "”",
    "„": "“”",
    "‹": "›",
    "‘": "’",
    '"': '"',
    "`": "`",
    "'": "'",
}


def enabled(env: Mapping[str, str] | None = None) -> bool:
    env = os.environ if env is None else env
    return env.get(ENABLE_ENV, "").strip().lower() in {"1", "true", "yes", "on"}


def base_language(language: str) -> str:
    return re.split(r"[-_.@]", language.strip().lower(), maxsplit=1)[0]


@dataclass(frozen=True)
class _Found:
    start: int
    end: int  # exclusive token index
    phrase: str
    mark: str
    lang: str


def _is_word(token: str) -> bool:
    return bool(token) and _WORD.match(token[0]) is not None


def _quoted(tokens: list[str]) -> list[bool]:
    """Tokens inside quotation marks. An unclosed quote protects the rest of the text."""
    result = [False] * len(tokens)
    stack: list[str] = []
    for i, token in enumerate(tokens):
        inside = bool(stack)
        if stack and token in stack[-1]:
            stack.pop()
            result[i] = True
            continue
        if token in _PAIRS:
            previous = tokens[i - 1] if i else ""
            following = tokens[i + 1] if i + 1 < len(tokens) else ""
            opens = True
            # Apostrophes and inch marks do not open a quotation.
            if token in ("'", '"'):
                opens = (
                    not (previous and _is_word(previous))
                    and bool(following)
                    and not following.isspace()
                )
                if token == "'" and following and not _is_word(following):
                    opens = False
            elif token == "‘":
                opens = not (previous and _is_word(previous))
            if opens:
                stack.append(_PAIRS[token])
                result[i] = True
                continue
        result[i] = inside
    return result


def _size(text: str) -> int:
    return len(text.encode("utf-8", errors="surrogatepass"))


class _Text:
    def __init__(self, text: str, languages: tuple[str, ...]) -> None:
        self.tokens = _TOKEN.findall(text)
        self.quoted = _quoted(self.tokens)
        self.languages = tuple(dict.fromkeys(lang for lang in languages if lang in LANGUAGES))
        self.commands: dict[str, dict[str, str]] = {}
        for lang in self.languages:
            table: dict[str, str] = {}
            for mark, said in punctuation._SAID[lang].items():
                for phrase in said.split("|"):
                    table[_key(phrase, lang)] = mark
            for phrase, mark in _EXTRA[lang].items():
                table[_key(phrase, lang)] = mark
            self.commands[lang] = table
        self.longest = max(
            (len(phrase.split()) for table in self.commands.values() for phrase in table),
            default=0,
        )

    def space(self, i: int) -> bool:
        if not 0 <= i < len(self.tokens):
            return False
        token = self.tokens[i]
        return token.isspace() and "\n" not in token and "\r" not in token

    def word(self, i: int) -> bool:
        return 0 <= i < len(self.tokens) and _is_word(self.tokens[i]) and not self.quoted[i]

    def next_word(self, i: int) -> int | None:
        j = i + 1
        if self.space(j) and self.word(j + 1):
            return j + 1
        return None

    def previous_word(self, i: int) -> int | None:
        j = i - 1
        if self.space(j) and self.word(j - 1):
            return j - 1
        return None

    def following(self, end: int, count: int = 4) -> list[str]:
        words: list[str] = []
        i = end - 1
        for _ in range(count):
            j = self.next_word(i)
            if j is None:
                break
            words.append(_key(self.tokens[j]))
            i = j
        return words

    def match(self, i: int) -> _Found | None:
        if not self.word(i) or (i and _is_word(self.tokens[i - 1])):
            return None
        parts = [self.tokens[i]]
        best: _Found | None = None
        j = i
        for n in range(self.longest):
            if n:
                nxt = self.next_word(j)
                if nxt is None:
                    break
                parts.append(self.tokens[nxt])
                j = nxt
            plain = " ".join(parts)
            for lang in self.languages:
                key = _key(plain, lang)
                mark = self.commands[lang].get(key)
                if mark is not None:
                    best = _Found(i, j + 1, key, mark, lang)
                    break
        return best

    def ordinary(self, found: _Found) -> bool:
        """Whether the context shows that the words are not a dictation command."""
        lang = found.lang
        p = self.previous_word(found.start)
        previous = _key(self.tokens[p]) if p is not None else ""
        after = self.following(found.end)
        following = after[0] if after else ""

        if previous in _ESCAPE[lang]:
            return True
        if lang == "uk" and previous in _set("була був було були") and p is not None:
            parsed_previous = self.previous_word(p)
            if parsed_previous is not None and _key(self.tokens[parsed_previous]) in _set(
                "це ця цей що"
            ):
                return True
        if previous in _BEFORE[lang] and not (
            found.mark in ("?", "!") and previous in _PREPOSITIONS[lang]
        ):
            return True
        if (
            lang == "es"
            and found.phrase == "coma"
            and (previous in _SUBJUNCTIVE or following in _EATING)
        ):
            return True
        if following in _AFTER[lang] and not (
            found.mark == "," and following in _FOLLOWING_QUESTIONS[lang]
        ):
            return True
        if following in _PHRASES.get((lang, found.phrase), frozenset()):
            return True
        tail = " ".join(after)
        if any(tail == phrase or tail.startswith(phrase + " ") for phrase in _AFTER_PHRASES[lang]):
            return True

        if following in _JOINERS[lang]:
            j = self.next_word(found.end - 1)
            k = self.next_word(j) if j is not None else None
            if k is not None and self.match(k) is not None:
                return True
        if previous in _JOINERS[lang] and p is not None:
            for length in range(1, self.longest + 1):
                start = p - 2 * length
                if start < 0:
                    break
                other = self.match(start)
                if other is not None and other.end == p - 1:
                    return True
        return False

    def find(self) -> list[_Found]:
        result: list[_Found] = []
        i = 0
        while i < len(self.tokens):
            found = self.match(i)
            if found is None:
                i += 1
                continue
            if not self.ordinary(found):
                result.append(found)
            # Skip a whole compound even when it stays literal.
            i = found.end
        return result


def _capitalise(text: str) -> str:
    for i, ch in enumerate(text):
        if ch.isalpha():
            return text[:i] + ch.upper() + text[i + 1 :]
        if ch.isalnum() or ch in "\r\n":
            return text
    return text


def _convert(text: str, languages: tuple[str, ...]) -> str:
    parsed = _Text(text, languages)
    found = parsed.find()
    if not found:
        return text
    tokens = parsed.tokens
    last_content = max(
        (i for i, token in enumerate(tokens) if any(ch.isalnum() for ch in token)),
        default=-1,
    )
    out = ""
    cursor = 0
    changed = False
    capital = False
    generated = False  # whether the output ends with a mark written by this module
    lowercase = False  # the speech model ended a clause where a comma was dictated
    spanish = "es" in languages

    def emit(piece: str) -> None:
        nonlocal out, capital, generated, lowercase
        if not piece:
            return
        if capital and any(ch.isalnum() for ch in piece):
            piece = _capitalise(piece)
            capital = False
        if lowercase and any(ch.isalnum() for ch in piece):
            first = piece.lstrip().split()[0]
            if punctuation._lowers(first, languages):
                piece = punctuation._capital(piece, False)
            lowercase = False
        out += piece
        if piece.strip():
            generated = False

    for n, cmd in enumerate(found):
        emit("".join(tokens[cursor : cmd.start]))
        cursor = cmd.start
        end = cmd.end

        # Marks that the speech model wrote right after the command.
        j = end
        while j < len(tokens) and tokens[j] in ".,;:!?…" and not parsed.quoted[j]:
            j += 1
        if j > end and (j == len(tokens) or not tokens[j][0].isalnum()):
            end = j

        before = out.rstrip()
        removed = out[len(before) :]
        existing_break = "\r" in removed or "\n" in removed
        rest_has_content = end < last_content + 1
        mark = cmd.mark

        at_start = not before or existing_break or before.endswith(("\n", "\r"))
        if mark not in BREAKS and at_start and rest_has_content:
            # "Coma, por favor." starts with an ordinary word.
            continue

        if not existing_break:
            out = before

        # Punctuation that the speech model wrote just before the command.
        if not generated and not existing_break and out:
            start = len(out)
            while start and out[start - 1] in ".,;:!?…":
                start -= 1
            model = out[start:]
            if model:
                if mark in BREAKS:
                    if set(model) <= set(",;:"):
                        out = out[:start]
                elif mark == "." and model in ("?", "!"):
                    # The model heard a question; keep its mark.
                    mark = model
                    out = out[:start]
                else:
                    out = out[:start]

        replacement: str | None = mark
        if generated and mark in (".", "?", "!") and out.endswith((",", ";", ":")):
            # A stronger sentence ending replaces the comma dictated just before it.
            out = out[:-1]
        elif generated and mark not in BREAKS and out:
            last = out[-1]
            if (
                last == mark
                or (last in "?!" and mark in ",.")
                or (last in ".?!:" and mark in ",;:")
            ):
                replacement = None

        # "punto y aparte" ends the sentence and starts a new paragraph.
        if (
            cmd.lang == "es"
            and cmd.phrase == "punto y aparte"
            and before
            and not existing_break
            and out[-1:] not in (".", "?", "!", "…", LINE, "\r")
        ):
            out += "."

        if replacement is not None:
            out += replacement
            if replacement in ("?", "!") and spanish:
                out = punctuation._opened(out, replacement)

        changed = True
        generated = True
        model_after = "".join(tokens[cmd.end : end])
        lowercase = mark in (",", ";", ":") and bool(model_after) and model_after[0] in ".!?…"
        capital = mark in ("?", "!", ".", LINE, PARAGRAPH) or (replacement is None and capital)

        after = end
        if parsed.space(after):
            after += 1
        cursor = after

        if after >= len(tokens) or mark in BREAKS:
            continue
        nxt = tokens[after]
        if nxt[0] in "\r\n" or (nxt in _CLOSE and len(nxt) == 1):
            continue
        if n + 1 < len(found) and found[n + 1].start == after:
            continue
        out += " "

    remaining = "".join(tokens[cursor:])
    if generated and remaining and not remaining.strip(" ") and remaining.startswith(" "):
        remaining = ""
    emit(remaining)
    return out if changed else text


def apply(text: str, languages: Iterable[str] | str) -> str:
    """Return the text with spoken commands converted when the flag is on.

    Disabled, unsupported languages and oversized text return the original
    text unchanged.
    """
    if not isinstance(text, str):
        raise TypeError("text must be a string")
    if not enabled() or not text or _size(text) > MAX_BYTES:
        return text
    if isinstance(languages, str):
        languages = (languages,)
    langs = tuple(base_language(lang) for lang in languages)
    if not any(lang in LANGUAGES for lang in langs):
        return text
    return _convert(text, langs)


def process(text: str, languages: Iterable[str]) -> str:
    """The dictation call: the existing behaviour unless this feature is enabled.

    When enabled, the first (detected) language decides whether the new module
    takes over; the other dictation languages keep the existing module.
    """
    langs = tuple(languages)
    if enabled() and langs and base_language(langs[0]) in LANGUAGES and _size(text) <= MAX_BYTES:
        return _convert(text, tuple(base_language(lang) for lang in langs))
    return punctuation.apply(text, langs)


def main(argv: list[str] | None = None) -> int:
    """Filter a file or standard input. Exit: 0 done, 1 disabled, 2 invalid input."""
    parser = argparse.ArgumentParser(
        prog="python -m gloxi.spoken_punctuation",
        description="Convert spoken punctuation commands in recognised text.",
    )
    parser.add_argument("--lang", required=True, help="dictation language: uk, en or es")
    parser.add_argument("--enable", action="store_true", help=f"enable without {ENABLE_ENV}")
    parser.add_argument("file", nargs="?", help="UTF-8 input file; standard input if omitted")
    args = parser.parse_args(argv)
    lang = base_language(args.lang)
    if lang not in LANGUAGES:
        print("error: language must be uk, en or es", file=sys.stderr)
        return 2
    try:
        if args.file and args.file != "-":
            with open(args.file, "rb") as source:
                data = source.read(MAX_BYTES + 1)
        else:
            data = sys.stdin.buffer.read(MAX_BYTES + 1)
    except OSError:
        print("error: cannot read the input", file=sys.stderr)
        return 2
    if len(data) > MAX_BYTES:
        print(f"error: input is larger than {MAX_BYTES} bytes", file=sys.stderr)
        return 2
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        print("error: input is not valid UTF-8", file=sys.stderr)
        return 2
    on = args.enable or enabled()
    result = _convert(text, (lang,)) if on and text else text
    sys.stdout.buffer.write(result.encode("utf-8"))
    sys.stdout.buffer.flush()
    return 0 if on else 1


if __name__ == "__main__":
    raise SystemExit(main())
