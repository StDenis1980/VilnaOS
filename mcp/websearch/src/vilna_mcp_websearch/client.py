# SPDX-License-Identifier: Apache-2.0
"""Web search client: Brave Search API (default) or a SearXNG instance (D138).

With a SearXNG URL in the configuration ``web_search`` talks only to that
instance; without one it uses Brave with the person's own key (``brave``).
Without a key or a URL the tool answers that it is not configured and does
not touch the network. HTTPS only. A transport can be injected
so tests never go on the network. Missing or unreadable data becomes an
honest ``available: false`` result; hits are never invented.

Network bodies are untrusted: only title, url, a short snippet and the
engine name are kept. Other fields are dropped.
"""

from __future__ import annotations

import base64
import json
import math
import os
import re
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from gettext import gettext as _
from typing import Any, Protocol
from urllib.parse import quote, quote_plus, urlencode, urljoin, urlsplit, urlunsplit

from vilna_mcp_websearch import brave, query_guard, searxng_login
from vilna_mcp_websearch.sanitize import sanitize_results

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
MAX_URL = 2048
DEFAULT_BASE_URL = ""
ENV_URL = "VILNA_SEARXNG_URL"
ENV_PROVIDER = "VILNA_SEARCH_PROVIDER"
PROVIDERS = ("brave", "searxng")
SEARCH_SUFFIX = "/search"
RESULT_KEYS = ("title", "url", "snippet", "engine")

NO_DATA = _("No search data.")
NOT_CONFIGURED = _("Web search is not configured.")

# A language and at most a region, script or Valencian: the tag goes into the URL
# unchecked by the query guard, so it must not be able to carry other text.
_LANG = re.compile(r"^[a-z]{2,3}(?:[_-](?:[A-Z]{2}|[A-Z][a-z]{3}|valencia)|@valencia)?$")


class WebSearchError(Exception):
    """Bad arguments from the caller, not a missing search result."""


class TransportError(Exception):
    """The transport could not return a body (network, size, host, timeout)."""

    def __init__(self, reason: str, detail: str = "", status: int | None = None) -> None:
        self.reason = reason
        self.status = status
        super().__init__(detail or reason)


class Transport(Protocol):
    def get(
        self, url: str, *, timeout: float, max_bytes: int, headers: Mapping[str, str] | None = None
    ) -> bytes:
        """Return the response body, or raise ``TransportError``."""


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


def _hostname(url: str) -> str:
    return (urlsplit(url, allow_fragments=False).hostname or "").casefold()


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
    if allowed_host is not None and host != allowed_host.casefold():
        raise TransportError("forbidden_host", f"host {host!r} is not allowed")
    if parts.port not in (None, 443):
        raise TransportError("forbidden_host", "only the default https port is allowed")
    return url


def load_base_url(*, explicit: str | None = None, env: Mapping[str, str] | None = None) -> str:
    """The configured instance URL, or an empty string when none is set."""
    if explicit is not None:
        return explicit.strip()
    env = os.environ if env is None else env
    return str(env.get(ENV_URL, DEFAULT_BASE_URL) or DEFAULT_BASE_URL).strip()


def configured_endpoint(url: str) -> tuple[str, str] | None:
    """``(search_base, host)`` for a configured instance, or ``None`` if empty.

    A non-empty value that is not an allowed HTTPS URL raises ``WebSearchError``.
    The default empty string is not an error: the tool is simply not configured.
    A path that does not already end in ``/search`` gets that suffix. Query and
    fragment from the configuration are dropped; the request query is built later.
    """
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
    """Build the SearXNG JSON search URL. ``limit`` is applied after the parse."""
    params: list[tuple[str, str]] = [("q", query), ("format", "json")]
    if lang:
        params.append(("language", lang))
    # SearXNG has no official hard cap parameter that matches our 8-hit
    # ceiling; the client still trims the list. ``limit`` is unused in the
    # URL on purpose so a future change cannot send a larger page size.
    _ = limit
    url = f"{base}?{urlencode(params, quote_via=quote)}"
    return check_url(url, allowed_host=host)


class _SafeRedirects(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only when it stays on the request's HTTPS host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        origin = getattr(req, "full_url", None) or getattr(req, "get_full_url", lambda: "")()
        allowed = _hostname(origin)
        joined = urljoin(origin, newurl) if newurl else ""
        try:
            check_url(joined, allowed_host=allowed or None)
        except TransportError:
            raise TransportError("forbidden_host", "redirect leaves the configured host") from None
        return urllib.request.HTTPRedirectHandler.redirect_request(
            self, req, fp, code, msg, headers, newurl
        )


class UrllibTransport:
    """The real HTTPS client. Tests inject a fake transport instead of this."""

    def __init__(
        self,
        opener: urllib.request.OpenerDirector | None = None,
        *,
        allowed_host: str | None = None,
    ) -> None:
        self._opener = opener or urllib.request.build_opener(_SafeRedirects())
        self.allowed_host = allowed_host

    def get(
        self, url: str, *, timeout: float, max_bytes: int, headers: Mapping[str, str] | None = None
    ) -> bytes:
        check_url(url, allowed_host=self.allowed_host)
        request = urllib.request.Request(
            url,
            method="GET",
            headers={
                "User-Agent": "VilnaOS-vilna-mcp-websearch/0.1",
                "Accept": "application/json",
                **(headers or {}),
            },
        )
        try:
            with self._opener.open(request, timeout=timeout) as response:
                final = getattr(response, "url", url) or url
                allowed = self.allowed_host or _hostname(url)
                check_url(final, allowed_host=allowed)
                headers = getattr(response, "headers", None)
                if headers is not None and headers.get_content_type() != "application/json":
                    raise TransportError("bad_response", "the response is not JSON")
                return read_limited(response.read, max_bytes)
        except TransportError:
            raise
        except TimeoutError as exc:
            raise TransportError("timeout", "the request timed out") from exc
        except urllib.error.HTTPError as exc:
            code = int(getattr(exc, "code", 0) or 0)
            if code == 429:
                reason = "rate_limited"
            elif code in (401, 403):
                reason = "auth_failed"
            else:
                reason = "http_error"
            raise TransportError(reason, f"HTTP {code}", status=code) from exc
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise TransportError("no_network", str(exc) or "the request failed") from exc


def check_query(value: Any) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_QUERY:
        raise WebSearchError("query must be a short text")
    return value.strip()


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


def parse_body(raw: bytes) -> dict[str, Any] | None:
    """A JSON object, or ``None`` when the body is not usable."""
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


def _clip(value: Any, max_len: int) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.replace("\x00", "").strip()
    if not text:
        return None
    if len(text) > max_len:
        text = text[:max_len]
    return text


def _result_url(value: Any) -> str | None:
    text = _clip(value, MAX_URL)
    if text is None:
        return None
    parts = urlsplit(text, allow_fragments=True)
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        return None
    return text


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
        title = _clip(item.get("title"), MAX_TITLE)
        url = _result_url(item.get("url"))
        if title is None or url is None:
            continue
        snippet = _clip(item.get("content"), MAX_SNIPPET)
        if snippet is None:
            snippet = _clip(item.get("snippet"), MAX_SNIPPET) or ""
        engine = _clip(item.get("engine"), MAX_ENGINE) or ""
        hit = {"title": title, "url": url, "snippet": snippet, "engine": engine}
        published = _clip(item.get("publishedDate"), MAX_ENGINE)
        if published is not None:
            hit["published"] = published
        out.append(hit)
    # D140: drop internal addresses and tracking, clean the text of what is left.
    hits = sanitize_results(out)
    return {"available": True, "results": [hit.as_dict() for hit in hits]}


def _secret_forms(secrets: tuple[str, ...]) -> list[str]:
    """Each secret as it is and as an answer could encode it."""
    forms: list[str] = []
    for secret in secrets:
        raw = secret.encode("utf-8")
        forms += [
            secret,
            quote(secret, safe=""),
            quote_plus(secret),
            base64.b64encode(raw).decode("ascii").rstrip("="),
            base64.urlsafe_b64encode(raw).decode("ascii").rstrip("="),
            raw.hex(),
        ]
    return [form for form in forms if len(form) >= 8]


def drop_echoes(data: dict[str, Any], secrets: tuple[str, ...]) -> dict[str, Any]:
    """Leave out every result that repeats the key or the password sent to the server."""
    rows = data.get("results")
    forms = _secret_forms(secrets)
    if not forms or not isinstance(rows, list):
        return data
    kept = []
    for row in rows:
        text = json.dumps(row, ensure_ascii=False)
        if not any(form in text for form in forms):
            kept.append(row)
    return {**data, "results": kept}


_KNOWN_REASONS = frozenset(
    {
        "no_network",
        "timeout",
        "oversize",
        "http_error",
        "auth_failed",
        "rate_limited",
        "forbidden_host",
        "bad_response",
    }
)


class Client:
    """Search through a transport (real HTTPS, or a fake one in tests)."""

    def __init__(
        self,
        transport: Transport | None = None,
        *,
        timeout: float = DEFAULT_TIMEOUT,
        max_bytes: int = MAX_BYTES,
        base_url: str | None = None,
        env: Mapping[str, str] | None = None,
        provider: str | None = None,
    ) -> None:
        if not math.isfinite(timeout) or timeout <= 0 or timeout > 120:
            raise WebSearchError("timeout must be a positive number of seconds, at most 120")
        if not isinstance(max_bytes, int) or isinstance(max_bytes, bool) or max_bytes <= 0:
            raise WebSearchError("max_bytes must be a positive whole number")
        self.env = os.environ if env is None else env
        endpoint = configured_endpoint(load_base_url(explicit=base_url, env=self.env))
        wanted = provider or str(self.env.get(ENV_PROVIDER) or "").strip()
        if wanted and wanted not in PROVIDERS:
            raise WebSearchError("the search provider must be brave or searxng")
        self.provider = wanted or ("searxng" if endpoint else "brave")
        if self.provider == "brave":
            endpoint = None
        self.base_url = endpoint[0] if endpoint else ""
        self.host = endpoint[1] if endpoint else ""
        # Neither a URL nor a provider given: the keyring says, on every search.
        self._from_keyring = not endpoint and not wanted
        self._given_transport = transport
        self.transport = transport or self._https()
        self.timeout = float(timeout)
        self.max_bytes = min(max_bytes, MAX_BYTES)

    def _https(self) -> Transport:
        allowed = brave.HOST if self.provider == "brave" else self.host or None
        return UrllibTransport(allowed_host=allowed)

    def _read_target(self) -> None:
        """The instance saved in Gloxi's window, if any; else Brave."""
        try:
            endpoint = configured_endpoint(searxng_login.read_url())
        except (WebSearchError, ValueError):
            # ValueError: an address that urllib cannot even parse.
            endpoint = None
        provider = "searxng" if endpoint else "brave"
        base_url, host = endpoint or ("", "")
        if (provider, base_url, host) != (self.provider, self.base_url, self.host):
            self.provider, self.base_url, self.host = provider, base_url, host
            self.transport = self._given_transport or self._https()

    def web_search(
        self,
        query: Any,
        lang: Any = None,
        limit: Any = MAX_LIMIT,
        confirmed: bool = False,
    ) -> dict[str, Any]:
        """Search. Personal data in ``query`` never goes out unasked (D141).

        ``confirmed`` means the person saw the outgoing text and said yes.
        Gloxi sets it, never the model. Identifiers stay masked even then.
        """
        wanted = check_limit(MAX_LIMIT if limit is None else limit)
        text = check_query(query)
        language = check_lang(lang)
        if self._from_keyring:
            self._read_target()
        key = ""
        secrets: tuple[str, ...] = ()
        if self.provider == "brave":
            # Read on every search: a key added or removed takes effect at once.
            key = brave.load_key(self.env)
            if not key:
                return unavailable("not_configured")
        elif not self.base_url or not self.host:
            return unavailable("no_instance", NOT_CONFIGURED)
        decision = query_guard.inspect(text, confirmed=confirmed is True)
        if decision.status == query_guard.NEEDS_CONFIRM:
            out = unavailable("needs_confirm", decision.prompt)
            out["query"] = decision.outgoing
            return out
        if not decision.may_send:
            raise WebSearchError(decision.prompt)
        options: dict[str, Any] = {"timeout": self.timeout, "max_bytes": self.max_bytes}
        if key:
            url = brave.search_url(decision.outgoing, language, wanted)
            url = check_url(url, allowed_host=brave.HOST)
            options["headers"] = {brave.KEY_HEADER: key}
            secrets = (key,)
        else:
            url = search_url(self.base_url, self.host, decision.outgoing, language, wanted)
            login = searxng_login.headers(self.env)
            if login:
                options["headers"] = login
                pair = base64.b64decode(login["Authorization"].partition(" ")[2]).decode("ascii")
                secrets = (pair, pair.partition(":")[2])
        try:
            raw = self.transport.get(url, **options)
        except TransportError as exc:
            reason = exc.reason if exc.reason in _KNOWN_REASONS else "no_network"
            return unavailable(reason, status=exc.status)
        data = parse_body(raw)
        if data is None:
            return unavailable("bad_response")
        rows = brave.as_rows(data) if key else data
        return parse_results(drop_echoes(rows, secrets), wanted)
