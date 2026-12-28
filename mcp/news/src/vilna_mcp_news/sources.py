# SPDX-License-Identifier: Apache-2.0
"""Load the news-source catalog (D134).

The official file is ``sources.toml`` beside this module. The loader uses only
the standard library and does not touch the network. Policy checks (two to
four sources per language, blocked hosts, and so on) live in
``tools/check_news_sources.py``.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from vilna_mcp_news.catalog import host_is_local_or_private

MAX_ID = 80
MAX_NAME = 200
MAX_URL = 2048
MAX_LANG = 32
MAX_COUNTRY = 8
MAX_NOTE = 500
MAX_TYPE = 40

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

TYPES: frozenset[str] = frozenset({"public", "agency", "private"})

SOURCES_TOML = Path(__file__).with_name("sources.toml")


class CatalogError(Exception):
    """The catalog file cannot be used."""


@dataclass(frozen=True)
class Source:
    id: str
    name: str
    language: str
    country: str
    url: str
    kind: str
    verified: bool
    note: str


def default_path() -> Path:
    """Path of the shipped catalog, beside this module."""
    return SOURCES_TOML


def _text(value: Any, *, max_len: int, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > max_len:
        raise CatalogError(f"{field} must be a short text")
    return value.strip()


def _feed_url(value: Any) -> str:
    url = _text(value, max_len=MAX_URL, field="url")
    parts = urlsplit(url, allow_fragments=False)
    if parts.scheme != "https":
        raise CatalogError("source URLs must be https")
    if parts.username is not None or parts.password is not None:
        raise CatalogError("source URLs must not contain userinfo")
    if not (parts.hostname or "").casefold():
        raise CatalogError("source URLs must have a host")
    if parts.port not in (None, 443):
        raise CatalogError("source URLs may use only the default https port")
    try:
        host = parts.hostname or ""
    except ValueError as exc:
        raise CatalogError("source URLs must have a valid host") from exc
    if host_is_local_or_private(host):
        raise CatalogError("source URLs must not point to local or private addresses")
    return url


def source_from_row(row: Any) -> Source:
    if not isinstance(row, dict):
        raise CatalogError("each source must be a table")
    language = _text(row.get("language"), max_len=MAX_LANG, field="language")
    country = _text(row.get("country"), max_len=MAX_COUNTRY, field="country").upper()
    kind = row.get("type") or row.get("kind")
    kind_text = _text(kind, max_len=MAX_TYPE, field="type")
    note = row.get("note")
    if not isinstance(note, str) or len(note) > MAX_NOTE:
        raise CatalogError("note must be a short text")
    verified = row.get("verified")
    if not isinstance(verified, bool):
        raise CatalogError("verified must be a boolean")
    return Source(
        id=_text(row.get("id"), max_len=MAX_ID, field="id"),
        name=_text(row.get("name"), max_len=MAX_NAME, field="name"),
        language=language,
        country=country,
        url=_feed_url(row.get("url")),
        kind=kind_text,
        verified=verified,
        note=note.strip(),
    )


def sources_from_rows(rows: Any) -> list[Source]:
    if not isinstance(rows, list) or not rows:
        raise CatalogError("the catalog has no sources")
    out: list[Source] = []
    seen: set[str] = set()
    for row in rows:
        source = source_from_row(row)
        if source.id in seen:
            raise CatalogError(f"duplicate source id {source.id}")
        seen.add(source.id)
        out.append(source)
    return out


def load_catalog_file(path: Path) -> list[Source]:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise CatalogError(f"cannot read {path}: {exc}") from exc
    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError, RecursionError) as exc:
        raise CatalogError(f"cannot read {path}: {exc}") from exc
    return sources_from_rows(data.get("sources"))


def load_catalog(path: Path | None = None) -> list[Source]:
    """A catalog from ``path``, or the shipped ``sources.toml``."""
    return load_catalog_file(default_path() if path is None else path)


def same_language(value: str, wanted: str) -> bool:
    return value.casefold() == wanted.casefold()


def same_country(value: str, wanted: str) -> bool:
    return value.casefold() == wanted.casefold()


def filter_sources(
    sources: list[Source],
    *,
    language: str | None = None,
    country: str | None = None,
) -> list[Source]:
    out = list(sources)
    if language:
        out = [item for item in out if same_language(item.language, language)]
    if country:
        out = [item for item in out if same_country(item.country, country)]
    return out
