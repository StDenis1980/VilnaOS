# SPDX-License-Identifier: Apache-2.0
"""Catalog of news sources (D132).

The built-in list is invented: names, countries and HTTPS addresses use the
``example.invalid`` name (RFC 2606) so they are not real feeds. A later task
(D134) will add a researched ``sources.toml``; if that file is present next
to this module, it is used instead of the built-in list. Nothing here claims
that a real RSS address has been checked.
"""

from __future__ import annotations

import ipaddress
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

# D300: local and private addresses are never feed hosts.
_LOCAL_NAMES = frozenset({"localhost"})
_LOCAL_SUFFIXES = (".localhost", ".local", ".internal", ".localdomain", ".home.arpa")
# Documentation ranges (RFC 5737, RFC 3849) are not local; tests may use them.
_DOCUMENTATION = tuple(
    ipaddress.ip_network(n)
    for n in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24", "2001:db8::/32")
)


def _parse_ipv4_part(part: str) -> int | None:
    """One part of an IPv4 literal in decimal, octal (0...) or hex (0x...)."""
    if not part or not part.isascii():
        return None
    try:
        if part.lower().startswith("0x"):
            digits = part[2:]
            if not digits or any(c not in "0123456789abcdefABCDEF" for c in digits):
                return None
            return int(digits, 16)
        if len(part) > 1 and part.startswith("0"):
            if any(c not in "01234567" for c in part):
                return None
            return int(part, 8)
        if not part.isdigit():
            return None
        return int(part, 10)
    except ValueError:
        return None


def parse_ipv4_literal(host: str) -> ipaddress.IPv4Address | None:
    """IPv4 as the C library reads it: 1 to 4 parts, decimal, octal or hex.

    ``2130706433``, ``0x7f000001``, ``0177.0.0.1`` and ``127.1`` are all
    ``127.0.0.1``. ``None`` when ``host`` is not an IPv4 literal.
    """
    parts = host.split(".")
    if not 1 <= len(parts) <= 4:
        return None
    values: list[int] = []
    for part in parts:
        value = _parse_ipv4_part(part)
        if value is None:
            return None
        values.append(value)
    last_bits = 8 * (4 - len(values) + 1)
    if any(v > 255 for v in values[:-1]) or values[-1] >= 1 << last_bits:
        return None
    number = values[-1]
    for index, value in enumerate(values[:-1]):
        number |= value << (8 * (3 - index))
    return ipaddress.IPv4Address(number)


def is_blocked_address(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """True for loopback, private, link-local, unspecified, multicast, reserved."""
    if isinstance(address, ipaddress.IPv6Address):
        mapped = address.ipv4_mapped
        if mapped is None and address.sixtofour is not None:
            mapped = address.sixtofour
        if mapped is None and address in ipaddress.IPv6Network("64:ff9b::/96"):
            mapped = ipaddress.IPv4Address(int(address) & 0xFFFFFFFF)
        if mapped is None and int(address) >> 32 == 0 and int(address) > 1:
            # Deprecated IPv4-compatible form ::a.b.c.d
            mapped = ipaddress.IPv4Address(int(address))
        if mapped is not None:
            return is_blocked_address(mapped)
    if any(address in network for network in _DOCUMENTATION if network.version == address.version):
        return False
    return (
        address.is_loopback
        or address.is_private
        or address.is_link_local
        or address.is_unspecified
        or address.is_multicast
        or address.is_reserved
        or not address.is_global
    )


def host_is_local_or_private(host: str) -> bool:
    """True when ``host`` is a local name or a literal local/private address.

    Names that only DNS can turn into an address are checked later, when the
    real transport resolves them (see ``client``).
    """
    name = host.strip().casefold()
    try:
        name = name.encode("idna").decode("ascii") if not name.isascii() else name
    except UnicodeError:
        return True
    name = name.rstrip(".")
    if not name:
        return True
    if "%" in name or any(ord(c) < 33 or ord(c) == 127 for c in name):
        return True
    if name in _LOCAL_NAMES or name.endswith(_LOCAL_SUFFIXES):
        return True
    if name.startswith("[") and name.endswith("]"):
        name = name[1:-1]
    if ":" in name:
        try:
            return is_blocked_address(ipaddress.IPv6Address(name.split("%", 1)[0]))
        except ValueError:
            return True
    literal = parse_ipv4_literal(name)
    if literal is not None:
        return is_blocked_address(literal)
    # A name whose last label is all digits is not a DNS name; treat odd
    # numeric forms that did not parse as suspicious.
    last = name.rsplit(".", 1)[-1]
    return last.isdigit() or last.startswith("0x")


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
    from vilna_mcp_news.feedparse import clean_text

    return {
        "id": clean_text(source.id, max_len=MAX_ID),
        "name": clean_text(source.name, max_len=MAX_NAME),
        "language": clean_text(source.language, max_len=MAX_LANG),
        "country": clean_text(source.country, max_len=MAX_COUNTRY),
    }
