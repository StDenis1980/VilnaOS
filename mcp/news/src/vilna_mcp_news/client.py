# SPDX-License-Identifier: Apache-2.0
"""News client (D132): catalog of sources and RSS/Atom headlines.

Only HTTPS feed URLs from the catalog are fetched. Tests inject a fake
transport so nothing goes on the network. Missing or unreadable data becomes
an honest ``available: false`` result; headlines are never invented.
Network bodies are untrusted: only title, source, time and link are kept,
never article text.
"""

from __future__ import annotations

import contextlib
import http.client
import ipaddress
import math
import socket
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
    MAX_NAME,
    CatalogError,
    Source,
    filter_sources,
    host_is_local_or_private,
    is_blocked_address,
    load_catalog,
    public_row,
)
from vilna_mcp_news.feedparse import ParsedFeed
from vilna_mcp_news.feedparse import clean_text as clean_response_text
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
    try:
        host = (parts.hostname or "").casefold()
    except ValueError as exc:
        raise TransportError("forbidden_host", "not a URL") from exc
    if not host:
        raise TransportError("forbidden_host", "not a URL")
    if host_is_local_or_private(host):
        raise TransportError("forbidden_host", "local and private addresses are not allowed")
    if allowed_hosts is not None and host not in {h.casefold() for h in allowed_hosts}:
        raise TransportError("forbidden_host", f"host {host!r} is not allowed")
    if parts.port not in (None, 443):
        raise TransportError("forbidden_host", "only the default https port is allowed")
    return url


class _RefuseRedirects(urllib.request.HTTPRedirectHandler):
    """A redirect would leave the catalog URL; it is not followed."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        raise TransportError("forbidden_host", "redirects are not followed")


class _BlockedAddress(OSError):
    """The host resolved to a local or private address; nothing was connected."""


def resolved_addresses(host: str, port: int) -> list[tuple[Any, ...]]:
    """All stream addresses of ``host``; refuse if any one is local or private.

    Raises ``_BlockedAddress`` for a blocked answer and ``socket.gaierror``
    when the name cannot be resolved.
    """
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not infos:
        raise socket.gaierror("no address")
    for info in infos:
        raw = str(info[4][0]).split("%", 1)[0]
        try:
            address = ipaddress.ip_address(raw)
        except ValueError as exc:
            raise _BlockedAddress("unreadable address") from exc
        if is_blocked_address(address):
            raise _BlockedAddress("local or private address")
    return list(infos)


class _CheckedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPS that connects only to a checked public address.

    The name is resolved once, every answer is checked, and the socket is
    connected to one of those checked addresses, so a second lookup cannot
    swap in a private address (DNS rebinding). TLS still verifies the
    certificate against the host name.
    """

    def connect(self) -> None:
        infos = resolved_addresses(self.host, self.port)
        last_error: OSError | None = None
        for family, socktype, proto, _canon, sockaddr in infos:
            sock = None
            try:
                sock = socket.socket(family, socktype, proto)
                if self.timeout is not socket._GLOBAL_DEFAULT_TIMEOUT:
                    sock.settimeout(self.timeout)
                if self.source_address:
                    sock.bind(self.source_address)
                sock.connect(sockaddr)
            except OSError as exc:
                last_error = exc
                if sock is not None:
                    sock.close()
                continue
            self.sock = sock
            break
        else:
            raise last_error or OSError("no address")
        with contextlib.suppress(OSError):
            self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.sock = self._context.wrap_socket(self.sock, server_hostname=self.host)


class _CheckedHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):  # noqa: ANN001, ANN201
        return self.do_open(_CheckedHTTPSConnection, req, context=self._context)


def public_resolver(host: str, port: int) -> None:
    """Resolve ``host`` and raise ``TransportError`` for local or private answers."""
    try:
        resolved_addresses(host, port)
    except _BlockedAddress as exc:
        raise TransportError(
            "forbidden_host", "the host resolves to a local or private address"
        ) from exc
    except (socket.gaierror, UnicodeError) as exc:
        raise TransportError("no_network", "the host could not be resolved") from exc


class UrllibTransport:
    """The real HTTPS client. Tests inject a fake transport instead of this."""

    def __init__(
        self,
        opener: urllib.request.OpenerDirector | None = None,
        *,
        resolver: Callable[[str, int], None] | None = None,
    ) -> None:
        # Without an injected opener the connection itself checks DNS answers
        # and pins the checked address. An injected opener (tests) answers in
        # memory; a ``resolver`` can be injected to check DNS answers first.
        self._opener = opener or urllib.request.build_opener(
            urllib.request.ProxyHandler({}), _RefuseRedirects(), _CheckedHTTPSHandler()
        )
        if resolver is not None:
            self._resolver: Callable[[str, int], None] | None = resolver
        else:
            # An injected opener (tests) answers in memory and does not resolve
            # names; the default opener checks and pins DNS answers itself.

            self._resolver = None

    def get(self, url: str, *, timeout: float, max_bytes: int) -> bytes:
        check_url(url)
        if self._resolver is not None:
            parts = urlsplit(url)
            self._resolver((parts.hostname or "").casefold().rstrip("."), parts.port or 443)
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
        except urllib.error.HTTPError as exc:
            raise TransportError("http_error", f"HTTP {exc.code}") from exc
        except _BlockedAddress as exc:
            raise TransportError(
                "forbidden_host", "the host resolves to a local or private address"
            ) from exc
        except TimeoutError as exc:
            raise TransportError("timeout", "the request timed out") from exc
        except (urllib.error.URLError, OSError, ValueError) as exc:
            if isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, _BlockedAddress):
                raise TransportError(
                    "forbidden_host", "the host resolves to a local or private address"
                ) from exc
            if isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, TimeoutError):
                raise TransportError("timeout", "the request timed out") from exc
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


MAX_TITLE = 500
MAX_LINK = 2048


def _safe_link(link: str) -> bool:
    """After cleaning, a link must still be plain http(s) without userinfo."""
    if not link:
        return False
    try:
        parts = urlsplit(link)
        host = parts.hostname
    except ValueError:
        return False
    if parts.scheme.casefold() not in {"http", "https"}:
        return False
    if parts.username is not None or parts.password is not None:
        return False
    return bool(host)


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
    link = clean_response_text(entry.link, max_len=MAX_LINK)
    row: dict[str, Any] = {
        "title": clean_response_text(entry.title, max_len=MAX_TITLE),
        "source": clean_response_text(source.name, max_len=MAX_NAME),
        "source_id": clean_response_text(source.id, max_len=MAX_ID),
        "link": link if _safe_link(link) else "",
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
        headlines = [
            row
            for row in (_headline(source, entry, zone) for source, entry in ranked)
            if row["title"] and row["link"]
        ]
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
