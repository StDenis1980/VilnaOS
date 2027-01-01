# SPDX-License-Identifier: Apache-2.0
"""``reference_search``: articles from the downloaded files, each with its source."""

from __future__ import annotations

import difflib
import re
import urllib.parse
from collections.abc import Callable, Sequence
from pathlib import Path

from vilna_mcp_reference import kiwix, library, text
from vilna_mcp_reference.library import Book

MAX_QUERY = 200
MAX_LANG = 20
# The model on a small computer has 4096 tokens for everything (measured on the
# KLX laptop, 28.12.2026): two short passages, not three long ones.
MIN_LIMIT, MAX_LIMIT, DEFAULT_LIMIT = 1, 4, 2
FIRST_CHARS = 800  # the best hit; reading it was 12-21 s of the wait (KLX 31.12.2026)
NEXT_CHARS = 400
OPENING = 200  # where an article says what it is about
MORE_CHARS = 800  # what follows, when the person asks for more


class ReferenceError_(Exception):
    pass


def _nothing(reason: str, message: str) -> dict:
    return {"available": False, "reason": reason, "message": message, "articles": []}


# The index wants every word of a query to be in the article, so the words of
# the question itself are taken off: "хто такий Іван Франко" asks for "Іван Франко".
_QUESTION = re.compile(
    r"^(?:(?:а|і|й|ну|and|so|y) )?"  # "а хто така …" goes on from the answer before
    r"(?:(?:що (?:таке|означає)|(?:хто|що) так(?:ий|а|е|і)|хто|значення)(?: слова| слово)?"
    r"|як працює|де (?:знаходиться|розташован(?:ий|а|е|і))"
    r"|(?:роз(?:кажи|повідай)(?: мені)?|докладніше|детальніше) про"
    r"|where is|tell me(?: more)? about|more about"
    r"|(?:what|who) (?:is|are|was|were)(?: an?| the)?|what does|define|meaning of"
    r"|(?:qu[eé]|qui[eé]n) (?:es|son|fue|significa)(?: una?| el| la)?)\s+",
    re.IGNORECASE,
)


# "what does X mean" is about the word: an article that only uses it says nothing.
_MEANING = re.compile(
    r"значення|що означа|what does|meaning of|\bdefine\b|significa", re.IGNORECASE
)
# "столиця Франції" is answered by the article about the country.
_CAPITAL = re.compile(r"^(?:(?:яка )?столиц[яюа]|(?:the )?capital of)\s+", re.IGNORECASE)
# A mistyped name ("Леса Українка") is taken for an article's title this close to it.
CLOSE = 0.85
_ENDINGS = (("ії", "ія"), ("у", "а"), ("ю", "я"))
# Latin letters a model slips into a Cyrillic word ("фотosинтез", KLX 31.12.2026).
_LOOKALIKE = str.maketrans(
    "abcdefghiklmnoprstuvxyzABCEHIKMOPTX", "абсдефгхіклмнопрстувхузАВСЕНІКМОРТХ"
)
# Nothing but "tell me more": the words name no subject to search for.
_NO_SUBJECT = re.compile(
    r"(?:(?:а|і|and) )?(?:докладніше|детальніше|більше|ще|more|tell me more)"
    r"(?: будь ласка| please)?",
    re.IGNORECASE,
)


def _one_script(word: str) -> str:
    # Part by part: "PDF-файл" and "Wi-Fi-роутер" keep their Latin parts.
    return "-".join(
        part.translate(_LOOKALIKE) if _CYRILLIC.search(part) else part for part in word.split("-")
    )


def _stems(query: str) -> list[str]:
    """The beginnings of the longer words: enough to see past a case ending."""
    words = re.findall(r"\w{4,}", query.casefold())
    return [w[: max(4, len(w) - 2)] for w in words]


def _about(stems: Sequence[str], title: str, body: str) -> bool:
    """Whether a full-text hit has to do with the query. The index also returns
    articles that mention the words far down: an answer then cites a stranger."""
    seen = f"{title}\n{body}".casefold().replace("\u0301", "")
    return not stems or any(stem in seen for stem in stems)


def _same_words(title: str, query: str) -> float:
    """How alike two names are, whatever the order of their words."""
    a, b = (" ".join(sorted(re.findall(r"\w+", s.casefold()))) for s in (title, query))
    return difflib.SequenceMatcher(None, a, b).ratio()


def _misspelt(reader: kiwix.Kiwix, books: Sequence[Book], query: str) -> list[tuple]:
    """The article whose title is the query but for a letter or two."""
    words = query.strip(" ?!.").split()
    if not 2 <= len(words) <= 4:  # one wrong word is then found by the others
        return []
    best: tuple[float, Book, str, str] | None = None
    for book in books:
        for word in words:
            for title, path in reader.suggest(book, word):
                score = _same_words(title, query)
                if score >= CLOSE and (best is None or score > best[0]):
                    best = (score, book, title, path)
    if best is None:
        return []
    _, book, title, path = best
    page = reader.article(book, path)
    return [(book, title, path, page)] if page else []


def _subject(query: str) -> str:
    bare = _QUESTION.sub("", query.strip(" ?!.¿¡"))
    bare = re.sub(r"\s+mean$", "", bare).strip(" «»\"'“”„")
    return bare or query


_CYRILLIC_LANGS = {"uk", "be", "bg", "mk", "ru", "sr"}
_CYRILLIC = re.compile("[\u0400-\u04ff]")


def _other_language(query: str, lang: str | None, books: Sequence[Book]) -> bool:
    """A question in a Latin script for a language that is not here, when every
    file is Cyrillic: its articles only look like an answer (KLX, 28.12.2026)."""
    have = {b.lang.split("_")[0] for b in books}
    return bool(
        lang and _lang(lang) not in have and have <= _CYRILLIC_LANGS and not _CYRILLIC.search(query)
    )


def _nominative(word: str) -> str:
    """A guess at the form an article is named in: "Франції", "Лесю Українку"."""
    for ending, plain in _ENDINGS:
        if word.endswith(ending) and _CYRILLIC.search(word):
            return word[: -len(ending)] + plain
    return word


def _title_paths(query: str) -> list[str]:
    """Paths an article named exactly like the query would have."""
    query = _CAPITAL.sub("", query.strip().rstrip("?!."))
    forms: list[str] = []
    for words in (query.split(), [_nominative(w) for w in query.split()]):
        word = "_".join(words)
        if word and "/" not in word:
            forms += [word[0].upper() + word[1:], word, word.lower()]
    return list(dict.fromkeys(forms))


def _lang(value: str) -> str:
    """``uk_UA.UTF-8``, ``ca@valencia`` and ``en-GB`` to the language of a file."""
    return value.replace("-", "_").split(".")[0].split("@")[0].split("_")[0].lower()


class Client:
    def __init__(
        self,
        folder: Path | None = None,
        start: Callable[[Sequence[Book]], kiwix.Kiwix] = kiwix.Kiwix,
    ) -> None:
        self.folder = folder or library.directory()
        self._start = start
        self._reader: kiwix.Kiwix | None = None

    def close(self) -> None:
        if self._reader is not None:
            self._reader.close()
            self._reader = None

    def _open(self, books: Sequence[Book]) -> kiwix.Kiwix:
        paths = tuple(b.path for b in books)
        reader = self._reader
        if reader is not None and (reader.paths != paths or reader.process.poll() is not None):
            self.close()  # a file was added or removed since
        if self._reader is None:
            self._reader = self._start(books)
        return self._reader

    def reference_search(
        self, query: str, lang: str | None = None, limit: int = DEFAULT_LIMIT, more: bool = False
    ) -> dict:
        query = " ".join(map(_one_script, query.split()))
        if _NO_SUBJECT.fullmatch(query.strip(" ?!.")):
            return _nothing("no_subject", "Name the subject of the question in 'query'.")
        meaning = bool(_MEANING.search(query))
        query = _subject(query)
        if not query:
            raise ReferenceError_("'query' must not be empty")
        books = library.books(self.folder)
        if not books:
            return _nothing("nothing_downloaded", "No offline reference has been downloaded.")
        if not kiwix.installed() and self._start is kiwix.Kiwix:
            return _nothing("no_reader", "The program kiwix-serve is not installed.")
        if _other_language(query, lang, books):
            return _nothing("no_language", f"Nothing is downloaded in '{_lang(lang)}'.")
        wanted = [b for b in books if lang and b.lang.split("_")[0] == _lang(lang)] or books
        try:
            reader = self._open(books)
            found = self._find(reader, wanted, query, 1 if more else limit, meaning, more)
        except kiwix.ReaderError as e:
            self.close()
            return _nothing("reader_failed", str(e))
        out = {
            "available": True,
            "offline": True,
            "searched": [f"{b.title} ({b.lang}, {b.snapshot})" for b in wanted],
            "articles": found,
        }
        if lang and all(b.lang.split("_")[0] != _lang(lang) for b in books):
            out["note"] = (
                f"Nothing is downloaded in '{_lang(lang)}'; other languages were searched."
            )
        return out

    def _find(
        self,
        reader: kiwix.Kiwix,
        books: Sequence[Book],
        query: str,
        limit: int,
        meaning: bool,
        more: bool,
    ) -> list[dict]:
        # An article named like the query comes first: the index knows no word
        # forms for Ukrainian, and ranks a short entry low.
        stems = _stems(query)
        hits: list[tuple[Book, str, str, str]] = []  # book, title, path, page
        for book in books:
            for path in _title_paths(query):
                page = reader.article(book, path)
                if page is not None:
                    hits.append((book, path.replace("_", " "), path, page))
                    break
        # A single word that is no title: only an article that opens with it is
        # about it ("Дніпро — річка"); one that mentions it further on is a stranger.
        single = len(query.split()) == 1 and not hits
        # A dictionary is for the word itself: its full-text hits are words whose
        # examples happen to quote the query.
        texts = [b for b in books if b.project != "wiktionary"] or books
        if meaning and hits:
            texts = []
        ranked = [(book, reader.search(book, query, limit)) for book in texts]
        for rank in range(limit):
            for book, found in ranked:
                if rank < len(found):
                    title, path = found[rank]
                    hits.append((book, title, path, ""))
        if not any(page or _about(stems, title, "") for _, title, _, page in hits):
            hits = _misspelt(reader, texts, query) + hits
        out: list[dict] = []
        seen: set[tuple[tuple[str, str], str]] = set()  # titles and beginnings
        spare: dict | None = None  # the first stranger, if nothing else is left
        for book, title, path, page in hits:
            named = bool(page)  # its title is the query itself
            if len(out) >= limit:
                break
            mark = (book.key, title.casefold())
            if mark in seen:
                continue
            seen.add(mark)
            page = page or reader.article(book, path) or ""
            body = text.plain(page, FIRST_CHARS if not out else NEXT_CHARS)
            if more:  # the passage after the one already given
                given = body.removesuffix("…")
                rest = text.plain(page, FIRST_CHARS + MORE_CHARS)[len(given) :].strip()
                body = rest or body  # nothing follows: the passage again, not "nothing"
            # A redirect (another name of the same article) is not a second source.
            if not body or (book.key, body[:200]) in seen:
                continue
            seen.add((book.key, body[:200]))
            page_name = urllib.parse.quote(title.replace(" ", "_"))
            article = {
                "title": title,
                "source": book.title,
                "lang": book.lang,
                "licence": library.LICENCE,
                "snapshot": book.snapshot,
                "url": f"https://{book.host}/wiki/{page_name}",
                "text": body,
            }
            if not named and not _about(
                stems, title, "" if meaning else body[: OPENING if single else None]
            ):
                spare = spare or article
                continue
            out.append(article)
        # Rather a neighbouring article than "nothing found" (KLX 1.01.2027).
        if not out and spare:
            out.append(spare)
        return out
