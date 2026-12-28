# SPDX-License-Identifier: Apache-2.0
"""News client (D132): catalog of sources and RSS/Atom headlines.

Only HTTPS feed URLs from the catalog are fetched. Tests inject a fake
transport so nothing goes on the network. Missing or unreadable data becomes
an honest ``available: false`` result; headlines are never invented.
Network bodies are untrusted: only title, source, time and link are kept,
never article text.
"""

from __future__ import annotations

import math
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from datetime import datetime
from gettext import gettext as _
from typing import Any, Protocol
from urllib.parse import urlsplit, urlunsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from vilna_mcp_news.catalog import (
    MAX_COUNTRY,
    MAX_ID,
    MAX_LANG,
    CatalogError,
    Source,
    filter_sources,
    load_catalog,
    public_row,
)
from vilna_mcp_news.feedparse import ParsedFeed
from vilna_mcp_news.feedparse import parse as parse_document
from vilna_mcp_news.feeds import Entry, parse_datetime

SCHEME = "https"
MAX_BYTES = 512 * 1024
DEFAULT_TIMEOUT = 10.0
MIN_LIMIT = 1
MAX_LIMIT = 20
MAX_SOURCE_IDS = 20
DEFAULT_TIMEZONE = "UTC"

NO_DATA = _("No news data.")


class NewsError(Exception):
    """Bad arguments from the caller, not a missing feed."""


class TransportError(Exception):
    """The transport could not return a body (network, size, host, timeout)."""

    def __init__(self, reason: str, detail: str = "") -> None:
        self.reason = reason
        super().__init__(detail or reason)


class Transport(Protocol):
    def get(self, url: str, *, timeout: float, max_bytes: int) -> bytes:
        """Return the response body, or raise ``TransportError``."""


def unavailable(reason: str, message: str | None = None, **extra: Any) -> dict[str, Any]:
    """Honest 'no data': never a made-up headline."""
    out: dict[str, Any] = {"available": False, "reason": reason, "message": message or NO_DATA}
    out.update(extra)
    return out


def read_limited(read: Callable[[int], bytes], max_bytes: int) -> bytes:
    """Read at most ``max_bytes``; more is ``oversize``."""
    if max_bytes <= 0:
        raise TransportError("oversize", "the size limit is not positive")
    chunks: list[bytes] = []
    total = 0
    while True:
        piece = read(min(65536, max_bytes + 1 - total))
        if not piece:
            break
        total += len(piece)
        if total > max_bytes:
            raise TransportError("oversize", f"response is larger than {max_bytes} bytes")
        chunks.append(piece)
    return b"".join(chunks)


def check_url(url: str, *, allowed_hosts: set[str] | None = None) -> str:
    """Accept only ``https://host/…`` with no userinfo and no odd port."""
    if not isinstance(url, str) or not url or len(url) > 2048:
        raise TransportError("forbidden_host", "not a URL")
    parts = urlsplit(url, allow_fragments=False)
    if parts.scheme != SCHEME:
        raise TransportError("forbidden_host", "only https is allowed")
    if parts.username is not None or parts.password is not None:
        raise TransportError("forbidden_host", "userinfo is not allowed")
    host = (parts.hostname or "").casefold()
    if not host:
        raise TransportError("forbidden_host", "not a URL")
    if allowed_hosts is not None and host not in {h.casefold() for h in allowed_hosts}:
        raise TransportError("forbidden_host", f"host {host!r} is not allowed")
    if parts.port not in (None, 443):
        raise TransportError("forbidden_host", "only the default https port is allowed")
    return url


class _RefuseRedirects(urllib.request.HTTPRedirectHandler):
    """A redirect would leave the catalog URL; it is not followed."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        raise TransportError("forbidden_host", "redirects are not followed")


class UrllibTransport:
    """The real HTTPS client. Tests inject a fake transport instead of this."""

    def __init__(self, opener: urllib.request.OpenerDirector | None = None) -> None:
        self._opener = opener or urllib.request.build_opener(_RefuseRedirects())

    def get(self, url: str, *, timeout: float, max_bytes: int) -> bytes:
        check_url(url)
        request = urllib.request.Request(
            url,
            method="GET",
            headers={
                "User-Agent": "VilnaOS-vilna-mcp-news/0.1",
                "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml",
            },
        )
        try:
            with self._opener.open(request, timeout=timeout) as response:
                final = getattr(response, "url", url) or url
                check_url(final)
                return read_limited(response.read, max_bytes)
        except TransportError:
            raise
        except TimeoutError as exc:
            raise TransportError("timeout", "the request timed out") from exc
        except urllib.error.HTTPError as exc:
            raise TransportError("http_error", f"HTTP {exc.code}") from exc
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise TransportError("no_network", str(exc) or "the request failed") from exc


def check_limit(limit: Any) -> int:
    if limit is None:
        return MAX_LIMIT
    if isinstance(limit, bool) or not isinstance(limit, int):
        raise NewsError("limit must be a whole number from 1 to 20")
    if not MIN_LIMIT <= limit <= MAX_LIMIT:
        raise NewsError("limit must be a whole number from 1 to 20")
    return limit


def check_timezone(name: Any) -> ZoneInfo:
    if name is None or name == "":
        name = DEFAULT_TIMEZONE
    if not isinstance(name, str) or len(name) > 64:
        raise NewsError("timezone must be an IANA time zone name")
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise NewsError("timezone must be an IANA time zone name") from exc


def check_since(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise NewsError("since must be a date and time in ISO 8601")
    found = parse_datetime(value)
    if found is None:
        raise NewsError("since must be a date and time in ISO 8601")
    return found


def check_source_ids(value: Any) -> list[str]:
    if not isinstance(value, list) or not value:
        raise NewsError("source_ids must be a non-empty list of catalog ids")
    if len(value) > MAX_SOURCE_IDS:
        raise NewsError(f"source_ids must list at most {MAX_SOURCE_IDS} sources")
    out: list[str] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str) or not item.strip() or len(item) > MAX_ID:
            raise NewsError("each source id must be a short text")
        ident = item.strip()
        if ident not in seen:
            out.append(ident)
            seen.add(ident)
    return out


def _optional_text(value: Any, *, max_len: int, field: str) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not value.strip() or len(value) > max_len:
        raise NewsError(f"{field} must be a short text")
    return value.strip()


def format_time(value: datetime, zone: ZoneInfo) -> str:
    try:
        local = value.astimezone(zone)
    except (OverflowError, ValueError, OSError) as exc:
        raise NewsError("the time cannot be shown in that time zone") from exc
    return local.isoformat(timespec="seconds")


def _canonical_link(link: str) -> str:
    parts = urlsplit(link)
    host = (parts.hostname or "").casefold()
    path = parts.path or "/"
    query = parts.query
    return urlunsplit((parts.scheme.casefold(), host, path, query, ""))


def _dedupe(entries: Sequence[tuple[Source, Entry]]) -> list[tuple[Source, Entry]]:
    seen_links: set[str] = set()
    seen_titles: set[tuple[str, str]] = set()
    out: list[tuple[Source, Entry]] = []
    for source, entry in entries:
        link_key = _canonical_link(entry.link)
        title_key = (source.id, entry.title.casefold())
        if link_key in seen_links or title_key in seen_titles:
            continue
        seen_links.add(link_key)
        seen_titles.add(title_key)
        out.append((source, entry))
    return out


def _sort_key(pair: tuple[Source, Entry]) -> tuple[int, float]:
    _source, entry = pair
    if entry.published is None:
        return (1, 0.0)
    return (0, -entry.published.timestamp())


def _headline(source: Source, entry: Entry, zone: ZoneInfo) -> dict[str, Any]:
    row: dict[str, Any] = {
        "title": entry.title,
        "source": source.name,
        "source_id": source.id,
        "link": entry.link,
    }
    if entry.published is not None:
        row["time"] = format_time(entry.published, zone)
    else:
        row["time"] = None
    return row


class Client:
    """Headlines through a transport (real HTTPS, or a fake one in tests)."""

    def __init__(
        self,
        transport: Transport | None = None,
        *,
        timeout: float = DEFAULT_TIMEOUT,
        max_bytes: int = MAX_BYTES,
        sources: Sequence[Source] | None = None,
        catalog_path: Any = None,
        network_allowed: bool = True,
    ) -> None:
        if not math.isfinite(timeout) or timeout <= 0 or timeout > 120:
            raise NewsError("timeout must be a positive number of seconds, at most 120")
        if not isinstance(max_bytes, int) or isinstance(max_bytes, bool) or max_bytes <= 0:
            raise NewsError("max_bytes must be a positive whole number")
        self.transport = transport or UrllibTransport()
        self.timeout = float(timeout)
        self.max_bytes = min(max_bytes, MAX_BYTES)
        self.network_allowed = bool(network_allowed)
        if sources is not None:
            self.sources = list(sources)
        else:
            try:
                self.sources = load_catalog(catalog_path)
            except CatalogError as exc:
                raise NewsError(str(exc)) from exc

    def by_id(self) -> dict[str, Source]:
        return {source.id: source for source in self.sources}

    def news_sources(self, language: Any = None, country: Any = None) -> dict[str, Any]:
        lang = _optional_text(language, max_len=MAX_LANG, field="language")
        land = _optional_text(country, max_len=MAX_COUNTRY, field="country")
        found = filter_sources(self.sources, language=lang, country=land)
        return {
            "available": True,
            "sources": [public_row(source) for source in found],
        }

    def news_headlines(
        self,
        source_ids: Any,
        limit: Any = MAX_LIMIT,
        since: Any = None,
        timezone: Any = None,
    ) -> dict[str, Any]:
        ids = check_source_ids(source_ids)
        wanted = check_limit(limit)
        after = check_since(since)
        zone = check_timezone(timezone)
        known = self.by_id()
        missing = [ident for ident in ids if ident not in known]
        if missing:
            raise NewsError(f"unknown source ids: {missing}")
        if not self.network_allowed:
            return unavailable("no_permission")
        picked = [known[ident] for ident in ids]
        collected: list[tuple[Source, Entry]] = []
        failed: list[dict[str, str]] = []
        for source in picked:
            entries, reason = self._fetch(source)
            if reason is not None:
                failed.append({"source_id": source.id, "reason": reason})
                continue
            assert entries is not None
            for entry in entries:
                if after is not None and (entry.published is None or entry.published < after):
                    continue
                collected.append((source, entry))
        ranked = _dedupe(sorted(collected, key=_sort_key))[:wanted]
        headlines = [_headline(source, entry, zone) for source, entry in ranked]
        if headlines:
            result: dict[str, Any] = {
                "available": True,
                "timezone": getattr(zone, "key", str(zone)),
                "headlines": headlines,
            }
            if failed:
                result["unavailable"] = failed
            return result
        if failed and not collected:
            return unavailable(failed[0]["reason"], unavailable_sources=failed)
        # Fetches worked but there was nothing recent enough, or only empties.
        return {
            "available": True,
            "timezone": getattr(zone, "key", str(zone)),
            "headlines": [],
            **({"unavailable": failed} if failed else {}),
        }

    def _fetch(self, source: Source) -> tuple[list[Entry] | None, str | None]:
        try:
            url = check_url(source.url, allowed_hosts={_host(source.url)})
        except TransportError as exc:
            return None, exc.reason if exc.reason in _TRANSPORT_REASONS else "forbidden_host"
        try:
            raw = self.transport.get(url, timeout=self.timeout, max_bytes=self.max_bytes)
        except TransportError as exc:
            reason = exc.reason if exc.reason in _TRANSPORT_REASONS else "no_network"
            return None, reason
        if len(raw) > self.max_bytes:
            return None, "oversize"
        try:
            parsed = parse_document(raw)
        except RecursionError:
            return None, "bad_response"
        if not isinstance(parsed, ParsedFeed):
            return None, "bad_response"
        return list(parsed.entries), None


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").casefold()


_TRANSPORT_REASONS = frozenset(
    {"no_network", "timeout", "oversize", "http_error", "forbidden_host", "no_permission"}
)
