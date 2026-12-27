# SPDX-License-Identifier: Apache-2.0
"""The downloaded reference files: where they are and what each one is.

Kiwix names a file ``<project>_<language>_<selection>_<flavour>_<YYYY-MM>.zim``,
for example ``wikipedia_uk_top_mini_2026-10.zim``. The month in the name is
the date of the snapshot. Files with other names are ignored: without a
project, a language and a month Gloxi could not say what it is quoting.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

DIR_ENV = "VILNA_REFERENCE_DIR"
# The text of both projects (the pictures have licences of their own; the
# flavours Gloxi downloads carry none).
LICENCE = "CC BY-SA 4.0"
PROJECTS = {"wikipedia": "Wikipedia", "wiktionary": "Wiktionary"}

_NAME = re.compile(
    r"^(?P<project>wikipedia|wiktionary)_(?P<lang>[a-z]{2,3}(?:[-_]simple)?)_"
    r"(?P<selection>all|top)(?:_(?P<flavour>mini|nopic|maxi))?_"
    r"(?P<year>20\d\d)-(?P<month>0[1-9]|1[0-2])[a-z]?\.zim$"
)


@dataclass(frozen=True)
class Book:
    path: Path
    project: str  # "wikipedia" or "wiktionary"
    lang: str  # "uk", "en", "en_simple"
    selection: str
    flavour: str
    year: int
    month: int

    @property
    def name(self) -> str:
        """The name kiwix-serve gives the file in its addresses."""
        return self.path.stem

    @property
    def title(self) -> str:
        return PROJECTS[self.project]

    @property
    def snapshot(self) -> str:
        return f"{self.month:02d}.{self.year}"

    @property
    def host(self) -> str:
        sub = "simple" if self.lang.endswith("simple") else self.lang
        return f"{sub}.{self.project}.org"

    @property
    def key(self) -> tuple[str, str]:
        """Two files with one key are two snapshots or flavours of one reference."""
        return (self.project, self.lang)

    @property
    def variant(self) -> tuple[str, str, str, str]:
        """Two files with one variant are two snapshots of one file."""
        return (self.project, self.lang, self.selection, self.flavour)


def parse(path: Path) -> Book | None:
    m = _NAME.match(path.name)
    if m is None:
        return None
    return Book(
        path,
        m["project"],
        m["lang"].replace("-", "_"),
        m["selection"],
        m["flavour"] or "",
        int(m["year"]),
        int(m["month"]),
    )


def directory(env: Mapping[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    if env.get(DIR_ENV):
        return Path(env[DIR_ENV])
    data = env.get("XDG_DATA_HOME") or ""
    base = Path(data) if os.path.isabs(data) else Path.home() / ".local" / "share"
    return base / "vilna" / "reference"


def books(folder: Path) -> list[Book]:
    """The newest file of each project and language."""
    try:
        paths = sorted(folder.iterdir())
    except OSError:
        return []
    found: dict[tuple[str, str], Book] = {}
    for path in paths:
        book = parse(path)
        if book is None or not path.is_file():
            continue
        old = found.get(book.key)
        if old is None or (book.year, book.month) > (old.year, old.month):
            found[book.key] = book
    return sorted(found.values(), key=lambda b: (b.lang, b.project))
