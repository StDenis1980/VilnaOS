# SPDX-License-Identifier: Apache-2.0
"""Catalog of news sources (D132).

The built-in list is invented: names, countries and HTTPS addresses use the
``example.invalid`` name (RFC 2606) so they are not real feeds. A later task
(D134) will add a researched ``sources.toml``; if that file is present next
to this module, it is used instead of the built-in list. Nothing here claims
that a real RSS address has been checked.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

# D134 is expected to drop this file here. D132 does not ship it.
SOURCES_TOML = Path(__file__).with_name("sources.toml")

MAX_ID = 80
MAX_NAME = 200
MAX_URL = 2048
MAX_LANG = 32
MAX_COUNTRY = 8


class CatalogError(Exception):
    """The catalog file exists but cannot be used."""


@dataclass(frozen=True)
class Source:
    id: str
    name: str
    language: str
    country: str
    url: str
    kind: str = "private"
    verified: bool = False
    note: str = ""


# Invented outlets and feed addresses. None of these is a real publication.
_BUILTIN_ROWS: tuple[dict[str, Any], ...] = (
    {
        "id": "neriva-visnyk",
        "name": "Вісник Неріви",
        "language": "uk",
        "country": "UA",
        "url": "https://feeds.example.invalid/neriva.xml",
    },
    {
        "id": "riverbank-gazette",
        "name": "Riverbank Gazette",
        "language": "en",
        "country": "ES",
        "url": "https://feeds.example.invalid/riverbank.xml",
    },
    {
        "id": "pridava-boletin",
        "name": "Boletín de Pridava",
        "language": "es",
        "country": "ES",
        "url": "https://feeds.example.invalid/pridava.xml",
    },
    {
        "id": "lumoska-przeglad",
        "name": "Przegląd Lumoski",
        "language": "pl",
        "country": "PL",
        "url": "https://feeds.example.invalid/lumoska-pl.xml",
    },
    {
        "id": "valtoma-rundblick",
        "name": "Valtoma Rundblick",
        "language": "de",
        "country": "DE",
        "url": "https://feeds.example.invalid/valtoma-de.xml",
    },
    {
        "id": "osthaven-bulletin",
        "name": "Bulletin d'Osthaven",
        "language": "fr",
        "country": "FR",
        "url": "https://feeds.example.invalid/osthaven-fr.xml",
    },
    {
        "id": "caldera-foglio",
        "name": "Foglio di Caldera",
        "language": "it",
        "country": "IT",
        "url": "https://feeds.example.invalid/caldera.xml",
    },
    {
        "id": "brinova-curier",
        "name": "Curierul Brinova",
        "language": "ro",
        "country": "RO",
        "url": "https://feeds.example.invalid/brinova.xml",
    },
    {
        "id": "sedlec-listy",
        "name": "Sedlecké listy",
        "language": "cs",
        "country": "CZ",
        "url": "https://feeds.example.invalid/sedlec.xml",
    },
    {
        "id": "girenia-zinios",
        "name": "Girenios žinios",
        "language": "lt",
        "country": "LT",
        "url": "https://feeds.example.invalid/girenia.xml",
    },
    {
        "id": "valtoma-full",
        "name": "Full de Valtoma",
        "language": "ca",
        "country": "ES",
        "url": "https://feeds.example.invalid/valtoma-ca.xml",
    },
    {
        "id": "valtoma-full-val",
        "name": "Full de Valtoma (València)",
        "language": "ca@valencia",
        "country": "ES",
        "url": "https://feeds.example.invalid/valtoma-val.xml",
    },
    {
        "id": "lumoska-novas",
        "name": "Novas de Lumoska",
        "language": "gl",
        "country": "ES",
        "url": "https://feeds.example.invalid/lumoska-gl.xml",
    },
    {
        "id": "pridava-berriak",
        "name": "Pridavako Berriak",
        "language": "eu",
        "country": "ES",
        "url": "https://feeds.example.invalid/pridava-eu.xml",
    },
    {
        "id": "osthaven-gazeta",
        "name": "Gazeta de Osthaven",
        "language": "pt",
        "country": "PT",
        "url": "https://feeds.example.invalid/osthaven-pt.xml",
    },
)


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
    return url


def source_from_row(row: Any) -> Source:
    if not isinstance(row, dict):
        raise CatalogError("each source must be a table")
    language = _text(row.get("language"), max_len=MAX_LANG, field="language")
    country = _text(row.get("country"), max_len=MAX_COUNTRY, field="country").upper()
    kind = row.get("type") or row.get("kind") or "private"
    if not isinstance(kind, str) or not kind.strip() or len(kind) > 40:
        kind = "private"
    note = row.get("note") or ""
    if not isinstance(note, str) or len(note) > 500:
        note = ""
    verified = row.get("verified") is True
    return Source(
        id=_text(row.get("id"), max_len=MAX_ID, field="id"),
        name=_text(row.get("name"), max_len=MAX_NAME, field="name"),
        language=language,
        country=country,
        url=_feed_url(row.get("url")),
        kind=kind.strip(),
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


def builtin_sources() -> list[Source]:
    """The invented D132 catalog. Every ``verified`` flag is false."""
    return sources_from_rows([dict(row) for row in _BUILTIN_ROWS])


def load_catalog_file(path: Path) -> list[Source]:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise CatalogError(f"cannot read {path}: {exc}") from exc
    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError, RecursionError) as exc:
        raise CatalogError(f"cannot read {path}: {exc}") from exc
    rows = data.get("sources")
    return sources_from_rows(rows)


def load_catalog(path: Path | None = None) -> list[Source]:
    """A catalog from ``path``, or ``sources.toml`` beside this module, or the built-in list."""
    if path is not None:
        return load_catalog_file(path)
    if SOURCES_TOML.is_file():
        return load_catalog_file(SOURCES_TOML)
    return builtin_sources()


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
        out = [s for s in out if same_language(s.language, language)]
    if country:
        out = [s for s in out if same_country(s.country, country)]
    return out


def public_row(source: Source) -> dict[str, Any]:
    """What ``news_sources`` returns: no feed URL, so the model cannot invent one."""
    return {
        "id": source.id,
        "name": source.name,
        "language": source.language,
        "country": source.country,
    }
