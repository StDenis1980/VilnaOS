# SPDX-License-Identifier: Apache-2.0
"""A full text index of the app catalogues (SQLite FTS5), in memory.

It puts the apps a search has found in the order of how well their own words fit
the request (BM25, the name weighing most), and, when nothing fits, names the
apps that share only some words with it. Nothing is written to disk. Where SQLite
has no FTS5 the index is empty and the search works without it.
"""

from __future__ import annotations

from collections.abc import Iterable

try:
    import sqlite3
except ImportError:  # pragma: no cover - a Python built without SQLite
    sqlite3 = None

from vilna_mcp_apps.appstream import Component

# Weights of the columns: name, keywords, summary, id and categories.
WEIGHTS = (10.0, 5.0, 3.0, 1.0)
Key = tuple[str, str]  # (remote, app id)


class TextIndex:
    def __init__(self, apps: Iterable[tuple[str, Component]]):
        self._keys: list[Key] = []
        self._db = None
        if sqlite3 is None:
            return
        rows = []
        for remote, c in apps:
            self._keys.append((remote, c.id))
            rows.append(
                (
                    len(self._keys) - 1,
                    " ".join(c.names.values()),
                    " ".join(c.keywords),
                    " ".join(c.summaries.values()),
                    " ".join([c.id, *c.categories]),
                )
            )
        try:
            db = sqlite3.connect(":memory:")
            db.execute(
                "CREATE VIRTUAL TABLE apps USING fts5(name, keywords, summary, other, "
                "tokenize = 'unicode61 remove_diacritics 2')"
            )
            db.executemany(
                "INSERT INTO apps (rowid, name, keywords, summary, other) VALUES (?, ?, ?, ?, ?)",
                rows,
            )
        except sqlite3.Error:
            return
        self._db = db

    def rank(self, words: Iterable[str]) -> dict[Key, float]:
        """The apps with a word that starts like any of ``words``: lower is better."""
        # Quoted, so nothing a person typed is read as the query syntax of FTS5.
        terms = [f'"{w.replace(chr(34), "")}"*' for w in words if any(x.isalnum() for x in w)]
        if self._db is None or not terms:
            return {}
        try:
            found = self._db.execute(
                "SELECT rowid, bm25(apps, ?, ?, ?, ?) FROM apps WHERE apps MATCH ?",
                (*WEIGHTS, " OR ".join(terms)),
            )
            return {self._keys[row]: score for row, score in found}
        except sqlite3.Error:
            return {}
