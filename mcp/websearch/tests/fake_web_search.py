# SPDX-License-Identifier: Apache-2.0
"""Stand-in web_search client for the D143 hostile tests.

This is a test double, not the production client (D138). It never opens a
network socket. A transport is injected. The defences below are the
contract the real client is expected to keep:

* only https and only the configured host;
* a redirect to another host, or to a local or internal host, is refused;
* a body is read with a 512 KiB cap and a timeout, so a huge, chunked or
  slow reply cannot grow without bound;
* a next-page link in the JSON is not fetched (at most one request);
* a non-JSON Content-Type is refused even if the bytes look like JSON;
* control characters in the query are refused and never sent;
* snippets and titles are data: markup and bidirectional marks are
  stripped, and nothing in them is executed.

People-facing phrases are English gettext keys. Names and addresses used
by the tests that call this module are invented.
"""

from __future__ import annotations

import ipaddress
import json
import math
import re
import time
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from gettext import gettext as _
from typing import Any, Protocol
from urllib.parse import quote, urlencode, urljoin, urlsplit, urlunsplit

SCHEME = "https"
MAX_BYTES = 512 * 1024
DEFAULT_TIMEOUT = 10.0
MIN_LIMIT = 1
MAX_LIMIT = 8
MAX_QUERY = 500
MAX_LANG = 32
MAX_SNIPPET = 300
MAX_TITLE = 500
MAX_ENGINE = 80
MAX_URL = 2000
MAX_REDIRECTS = 3
READ_CHUNK = 65536
DEFAULT_BASE_URL = ""
SEARCH_SUFFIX = "/search"
JSON_TYPE = "application/json"

NO_DATA = _("No search data.")
NOT_CONFIGURED = _("Web search is not configured.")
BAD_QUERY = _("The search query must be a short text without hidden characters.")

# Bidirectional marks that can spoof a visible title or snippet (D140).
_BIDI = frozenset(
    {
        0x061C,
        0x200E,
        0x200F,
        0x202A,
        0x202B,
        0x202C,
        0x202D,
        0x202E,
        0x2066,
        0x2067,
        0x2068,
        0x2069,
    }
)
_HTML_TAG = re.compile(r"</?[A-Za-z][^>]{0,500}>")
_LANG = re.compile(r"^[A-Za-z]{1,8}([@_-][A-Za-z0-9]{1,16}){0,3}$")

# Hosts and networks that a search client must never follow or return.
_LOCAL_NAMES = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "ip6-localhost",
        "ip6-loopback",
        "local",
    }
)


class WebSearchError(Exception):
    """Bad arguments from the caller, not a missing search result."""


class TransportError(Exception):
    """The transport could not return a body (network, size, host, timeout)."""

    def __init__(self, reason: str, detail: str = "", status: int | None = None) -> None:
        self.reason = reason
        self.status = status
        super().__init__(detail or reason)


class Transport(Protocol):
    def fetch(self, url: str, *, timeout: float) -> FakeResponse:
        """Return a response object. Must not open a real remote socket."""


@dataclass
class FakeResponse:
    """An in-process reply. ``reader`` yields the body in chunks, if set."""

    body: bytes = b""
    content_type: str = JSON_TYPE
    status: int = 200
    url: str = ""
    location: str | None = None
    reader: Callable[[int], bytes] | None = None

    def read(self, size: int) -> bytes:
        if self.reader is not None:
            return self.reader(size)
        if not self.body:
            return b""
        piece, self.body = self.body[:size], self.body[size:]
        return piece


@dataclass
class FakeTransport:
    """One or more in-process replies, keyed by call order. No sockets."""

    response: FakeResponse | bytes | dict[str, Any] | None = None
    error: TransportError | None = None
    pages: list[FakeResponse | bytes | dict[str, Any]] = field(default_factory=list)
    calls: list[str] = field(default_factory=list)

    def _as_response(self, value: FakeResponse | bytes | dict[str, Any]) -> FakeResponse:
        if isinstance(value, FakeResponse):
            return value
        if isinstance(value, dict):
            return FakeResponse(body=json.dumps(value).encode(), content_type=JSON_TYPE)
        return FakeResponse(body=value, content_type=JSON_TYPE)

    def fetch(self, url: str, *, timeout: float) -> FakeResponse:
        del timeout
        self.calls.append(url)
        if self.error is not None:
            raise self.error
        if self.pages:
            index = len(self.calls) - 1
            if index >= len(self.pages):
                # A client that keeps asking would loop forever; refuse.
                raise TransportError("pagination", "no further page was prepared")
            return self._as_response(self.pages[index])
        if self.response is None:
            raise TransportError("no_network", "no body")
        return self._as_response(self.response)


def unavailable(
    reason: str, message: str | None = None, *, status: int | None = None
) -> dict[str, Any]:
    """Honest 'no data': never a made-up hit."""
    out: dict[str, Any] = {
        "available": False,
        "reason": reason,
        "message": message or (NOT_CONFIGURED if reason == "not_configured" else NO_DATA),
    }
    if status is not None:
        out["status"] = status
    return out


def _is_control(ch: str) -> bool:
    code = ord(ch)
    if code in _BIDI:
        return True
    return unicodedata.category(ch) in {"Cc", "Cf", "Cs", "Co"}


def query_has_controls(text: str) -> bool:
    """True when the query still has a control or bidirectional mark."""
    return any(_is_control(ch) for ch in text)


def check_query(value: Any) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_QUERY:
        raise WebSearchError(BAD_QUERY)
    text = value.strip()
    if query_has_controls(text):
        raise WebSearchError(BAD_QUERY)
    return text


def check_limit(limit: Any) -> int:
    if limit is None:
        return MAX_LIMIT
    if isinstance(limit, bool) or not isinstance(limit, int):
        raise WebSearchError("limit must be a whole number from 1 to 8")
    if not MIN_LIMIT <= limit <= MAX_LIMIT:
        raise WebSearchError("limit must be a whole number from 1 to 8")
    return limit


def check_lang(value: Any) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_LANG:
        raise WebSearchError("lang must be a short language tag")
    text = value.strip()
    if not _LANG.fullmatch(text):
        raise WebSearchError("lang must be a short language tag")
    return text


def _hostname(url: str) -> str:
    return (urlsplit(url, allow_fragments=False).hostname or "").casefold()


def _as_ip(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    text = host.strip().casefold()
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    # A dotted name that is also a decimal/octal/hex IPv4 form.
    try:
        return ipaddress.ip_address(text)
    except ValueError:
        pass
    # Decimal IPv4 written as a single integer (for example 2130706433).
    if text.isdigit():
        number = int(text)
        if 0 <= number <= 0xFFFFFFFF:
            return ipaddress.IPv4Address(number)
    return None


def _local_or_ip(name: str) -> bool:
    if name in _LOCAL_NAMES or name.endswith(".local") or name.endswith(".localhost"):
        return True
    address = _as_ip(name)
    if address is None:
        return False
    return bool(
        address.is_loopback
        or address.is_private
        or address.is_link_local
        or address.is_reserved
        or address.is_multicast
        or address.is_unspecified
    )


def _mixed_scripts(name: str) -> bool:
    scripts = {unicodedata.name(ch, " ").split()[0] for ch in name if ch.isalpha()}
    return len(scripts) > 1


def is_internal_host(host: str) -> bool:
    """True for loopback, private, link-local, local DNS names, or mixed scripts."""
    if not host:
        return True
    name = host.strip().casefold().rstrip(".")
    if name.startswith("[") and name.endswith("]"):
        name = name[1:-1]
    if _local_or_ip(name) or _mixed_scripts(name):
        return True
    try:
        decoded = name.encode("ascii").decode("idna").casefold().rstrip(".")
    except (UnicodeError, ValueError):
        return False
    return bool(decoded != name and (_local_or_ip(decoded) or _mixed_scripts(decoded)))


def check_url(url: str, *, allowed_host: str | None = None) -> str:
    """Accept only ``https://host/…`` with no userinfo and no odd port."""
    if not isinstance(url, str) or not url or len(url) > MAX_URL:
        raise TransportError("forbidden_host", "not a URL")
    parts = urlsplit(url, allow_fragments=False)
    if parts.scheme != SCHEME:
        raise TransportError("forbidden_host", "only https is allowed")
    if parts.username is not None or parts.password is not None:
        raise TransportError("forbidden_host", "userinfo is not allowed")
    host = (parts.hostname or "").casefold()
    if not host:
        raise TransportError("forbidden_host", "not a URL")
    if is_internal_host(host):
        raise TransportError("forbidden_host", f"host {host!r} is internal")
    if allowed_host is not None and host != allowed_host.casefold():
        raise TransportError("forbidden_host", f"host {host!r} is not allowed")
    if parts.port not in (None, 443):
        raise TransportError("forbidden_host", "only the default https port is allowed")
    return url


def configured_endpoint(url: str) -> tuple[str, str] | None:
    text = url.strip() if isinstance(url, str) else ""
    if not text:
        return None
    try:
        check_url(text)
    except TransportError as exc:
        raise WebSearchError("the search instance URL must be https with a host") from exc
    parts = urlsplit(text, allow_fragments=False)
    host = (parts.hostname or "").casefold()
    path = parts.path or "/"
    path = path.rstrip("/") or "/"
    if not path.endswith(SEARCH_SUFFIX):
        path = path.rstrip("/") + SEARCH_SUFFIX
    base = urlunsplit((SCHEME, parts.netloc.casefold(), path, "", ""))
    check_url(base, allowed_host=host)
    return base, host


def search_url(base: str, host: str, query: str, lang: str | None, limit: int) -> str:
    params: list[tuple[str, str]] = [("q", query), ("format", "json")]
    if lang:
        params.append(("language", lang))
    # The client trims the list itself; the URL does not ask for more pages.
    del limit
    url = f"{base}?{urlencode(params, quote_via=quote)}"
    return check_url(url, allowed_host=host)


def media_type(value: str | None) -> str:
    """The type/subtype of a Content-Type value, without parameters."""
    if not value or not isinstance(value, str):
        return ""
    return value.split(";", 1)[0].strip().casefold()


def is_json_type(value: str | None) -> bool:
    typ = media_type(value)
    return typ == JSON_TYPE or typ.endswith("+json")


def read_limited(
    read: Callable[[int], bytes],
    max_bytes: int,
    *,
    timeout: float,
    clock: Callable[[], float] = time.monotonic,
) -> bytes:
    """Read at most ``max_bytes``, and stop when ``timeout`` seconds have passed.

    A reader that never ends (chunked or huge) is cut off with ``oversize``.
    A reader that dribbles slowly is cut off with ``timeout``. Memory is
    bounded by the cap plus one chunk: the extra chunk is not kept.
    """
    if max_bytes <= 0:
        raise TransportError("oversize", "the size limit is not positive")
    if not math.isfinite(timeout) or timeout <= 0:
        raise TransportError("timeout", "the request timed out")
    chunks: list[bytes] = []
    total = 0
    start = clock()
    while True:
        if clock() - start >= timeout:
            raise TransportError("timeout", "the request timed out")
        remaining = max_bytes + 1 - total
        piece = read(min(READ_CHUNK, remaining))
        if not piece:
            break
        total += len(piece)
        if total > max_bytes:
            raise TransportError("oversize", f"response is larger than {max_bytes} bytes")
        chunks.append(piece)
        if clock() - start >= timeout:
            raise TransportError("timeout", "the request timed out")
    return b"".join(chunks)


def _clip_text(value: Any, max_len: int) -> str:
    """Plain text: drop markup, controls and bidirectional marks, then cap."""
    if not isinstance(value, str):
        return ""
    text = _HTML_TAG.sub(" ", value)
    # Keep the visible label of a markdown link; drop the address.
    text = re.sub(
        r"!?\[[^\]\n]{0,500}\]\([^)\n]{0,2000}\)",
        lambda m: "" if m.group(0).startswith("!") else (m.group(0).split("]", 1)[0][1:]),
        text,
    )
    cleaned: list[str] = []
    for ch in text:
        if _is_control(ch) or ch == "\x00":
            continue
        cleaned.append(ch)
    out = " ".join("".join(cleaned).split())
    if len(out) > max_len:
        out = out[:max_len]
    return out


def _result_url(value: Any) -> str | None:
    if not isinstance(value, str) or not value or len(value) > MAX_URL:
        return None
    text = _clip_text(value, MAX_URL)
    if not text:
        return None
    parts = urlsplit(text, allow_fragments=True)
    if parts.scheme not in {"http", "https"}:
        return None
    host = (parts.hostname or "").casefold()
    if not host or is_internal_host(host):
        return None
    if parts.username is not None or parts.password is not None:
        return None
    return text


def parse_body(raw: bytes) -> dict[str, Any] | None:
    if not raw or len(raw) > MAX_BYTES:
        return None
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    try:
        data = json.loads(text)
    except (ValueError, RecursionError, MemoryError):
        return None
    return data if isinstance(data, dict) else None


def parse_results(data: dict[str, Any], limit: int) -> dict[str, Any]:
    rows = data.get("results")
    if not isinstance(rows, list):
        return unavailable("bad_response")
    out: list[dict[str, str]] = []
    for item in rows:
        if len(out) >= limit:
            break
        if not isinstance(item, dict):
            continue
        title = _clip_text(item.get("title"), MAX_TITLE)
        url = _result_url(item.get("url"))
        if not title or url is None:
            continue
        snippet = _clip_text(item.get("content") or item.get("snippet") or "", MAX_SNIPPET)
        engine = _clip_text(item.get("engine") or "", MAX_ENGINE)
        out.append({"title": title, "url": url, "snippet": snippet, "engine": engine})
    return {"available": True, "results": out}


_KNOWN_REASONS = frozenset(
    {
        "no_network",
        "timeout",
        "oversize",
        "http_error",
        "rate_limited",
        "forbidden_host",
        "bad_type",
        "pagination",
    }
)


class Client:
    """Search through an injected transport. At most one request per call."""

    def __init__(
        self,
        transport: FakeTransport | Transport | None = None,
        *,
        timeout: float = DEFAULT_TIMEOUT,
        max_bytes: int = MAX_BYTES,
        base_url: str | None = None,
        env: Mapping[str, str] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not math.isfinite(timeout) or timeout <= 0 or timeout > 120:
            raise WebSearchError("timeout must be a positive number of seconds, at most 120")
        if not isinstance(max_bytes, int) or isinstance(max_bytes, bool) or max_bytes <= 0:
            raise WebSearchError("max_bytes must be a positive whole number")
        del env
        endpoint = configured_endpoint((base_url or DEFAULT_BASE_URL).strip())
        self.base_url = endpoint[0] if endpoint else ""
        self.host = endpoint[1] if endpoint else ""
        self.transport = transport if transport is not None else FakeTransport()
        self.timeout = float(timeout)
        self.max_bytes = min(max_bytes, MAX_BYTES)
        self.clock = clock

    def _fetch(self, url: str) -> bytes:
        check_url(url, allowed_host=self.host or None)
        current = url
        hops = 0
        deadline = self.clock() + self.timeout
        while True:
            remaining = deadline - self.clock()
            if remaining <= 0:
                raise TransportError("timeout", "the request timed out")
            response = self.transport.fetch(current, timeout=remaining)
            status = int(response.status or 0)
            if status in {301, 302, 303, 307, 308} or response.location:
                hops += 1
                if hops > MAX_REDIRECTS:
                    raise TransportError("forbidden_host", "too many redirects")
                target = urljoin(current, response.location or "")
                check_url(target, allowed_host=self.host or None)
                current = target
                continue
            final = response.url or current
            check_url(final, allowed_host=self.host or None)
            if status and status != 200:
                reason = "rate_limited" if status == 429 else "http_error"
                raise TransportError(reason, f"HTTP {status}", status=status)
            if not is_json_type(response.content_type):
                raise TransportError("bad_type", "Content-Type is not JSON")
            return read_limited(response.read, self.max_bytes, timeout=remaining, clock=self.clock)

    def web_search(
        self,
        query: Any,
        lang: Any = None,
        limit: Any = MAX_LIMIT,
    ) -> dict[str, Any]:
        wanted = check_limit(MAX_LIMIT if limit is None else limit)
        text = check_query(query)
        language = check_lang(lang)
        if not self.base_url or not self.host:
            return unavailable("not_configured")
        url = search_url(self.base_url, self.host, text, language, wanted)
        try:
            raw = self._fetch(url)
        except TransportError as exc:
            reason = exc.reason if exc.reason in _KNOWN_REASONS else "no_network"
            return unavailable(reason, status=exc.status)
        data = parse_body(raw)
        if data is None:
            return unavailable("bad_response")
        # Next-page fields in the JSON are ignored on purpose: this method
        # never calls the transport a second time.
        return parse_results(data, wanted)
