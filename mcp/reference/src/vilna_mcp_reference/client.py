# SPDX-License-Identifier: Apache-2.0
"""``reference_search``: articles from the downloaded files, each with its source."""

from __future__ import annotations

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
FIRST_CHARS = 1200  # the best hit
NEXT_CHARS = 400


class ReferenceError_(Exception):
    pass


def _nothing(reason: str, message: str) -> dict:
    return {"available": False, "reason": reason, "message": message, "articles": []}


# The index wants every word of a query to be in the article, so the words of
# the question itself are taken off: "хто такий Іван Франко" asks for "Іван Франко".
_QUESTION = re.compile(
    r"^(?:(?:а|і|й|ну|and|so|y) )?"  # "а хто така …" goes on from the answer before
    r"(?:(?:що (?:таке|означає)|(?:хто|що) так(?:ий|а|е|і)|хто|значення)(?: слова| слово)?"
    r"|(?:what|who) (?:is|are|was|were)(?: an?| the)?|what does|define|meaning of"
    r"|(?:qu[eé]|qui[eé]n) (?:es|son|fue|significa)(?: una?| el| la)?)\s+",
    re.IGNORECASE,
)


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


def _title_paths(query: str) -> list[str]:
    """Paths an article named exactly like the query would have."""
    word = query.strip().rstrip("?!.").replace(" ", "_")
    if not word or "/" in word:
        return []
    forms = [word[0].upper() + word[1:], word, word.lower()]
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
        self, query: str, lang: str | None = None, limit: int = DEFAULT_LIMIT
    ) -> dict:
        query = _subject(" ".join(query.split()))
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
            found = self._find(reader, wanted, query, limit)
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
        self, reader: kiwix.Kiwix, books: Sequence[Book], query: str, limit: int
    ) -> list[dict]:
        # An article named like the query comes first: the index knows no word
        # forms for Ukrainian, and ranks a short entry low.
        hits: list[tuple[Book, str, str, str]] = []  # book, title, path, page
        for book in books:
            for path in _title_paths(query):
                page = reader.article(book, path)
                if page is not None:
                    hits.append((book, path.replace("_", " "), path, page))
                    break
        # A dictionary is for the word itself: its full-text hits are words whose
        # examples happen to quote the query.
        texts = [b for b in books if b.project != "wiktionary"] or books
        ranked = [(book, reader.search(book, query, limit)) for book in texts]
        for rank in range(limit):
            for book, found in ranked:
                if rank < len(found):
                    title, path = found[rank]
                    hits.append((book, title, path, ""))
        out: list[dict] = []
        seen: set[tuple[tuple[str, str], str]] = set()  # titles and beginnings
        for book, title, path, page in hits:
            if len(out) >= limit:
                break
            mark = (book.key, title.casefold())
            if mark in seen:
                continue
            seen.add(mark)
            page = page or reader.article(book, path) or ""
            body = text.plain(page, FIRST_CHARS if not out else NEXT_CHARS)
            # A redirect (another name of the same article) is not a second source.
            if not body or (book.key, body[:200]) in seen:
                continue
            seen.add((book.key, body[:200]))
            page_name = urllib.parse.quote(title.replace(" ", "_"))
            out.append(
                {
                    "title": title,
                    "source": book.title,
                    "lang": book.lang,
                    "licence": library.LICENCE,
                    "snapshot": book.snapshot,
                    "url": f"https://{book.host}/wiki/{page_name}",
                    "text": body,
                }
            )
        return out
