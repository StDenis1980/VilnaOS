# SPDX-License-Identifier: Apache-2.0
"""Client tests: parse, empty, 429/5xx, garbage, redirect, size, host. No real network."""

from __future__ import annotations

import json
from io import BytesIO
from urllib.error import HTTPError, URLError

import pytest

from vilna_mcp_websearch.client import (
    DEFAULT_BASE_URL,
    ENV_URL,
    MAX_BYTES,
    MAX_LIMIT,
    MAX_SNIPPET,
    Client,
    TransportError,
    UrllibTransport,
    WebSearchError,
    check_url,
    configured_endpoint,
    load_base_url,
    parse_body,
    read_limited,
    search_url,
    unavailable,
)

# Invented instance, query and hits: not a real search service, not a real page.
INSTANCE = "https://search.neriva.invalid"
INSTANCE_SEARCH = "https://search.neriva.invalid/search"
HOST = "search.neriva.invalid"
QUERY = "Valtoma stone circle"
TITLE = "A walk around the Valtoma circle"
HIT_URL = "https://pridava.example.invalid/valtoma-circle"
SNIPPET = "The stone circle near Valtoma is an invented landmark for tests."
ENGINE = "neriva-web"
LANGS = (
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


def hit(**over):
    row = {
        "url": HIT_URL,
        "title": TITLE,
        "content": SNIPPET,
        "engine": ENGINE,
        "score": 9.1,
        "engines": ["neriva-web", "pridava-index"],
        "pretty_url": "pridava.example.invalid/valtoma-circle",
        "parsed_url": ["https", "pridava.example.invalid", "/valtoma-circle", "", "", ""],
        "category": "general",
        "publishedDate": "2027-03-10T14:00:00+01:00",
    }
    row.update(over)
    return row


def payload(results=None, **over):
    body = {
        "query": QUERY,
        "number_of_results": 42,
        "results": list(results) if results is not None else [hit()],
        "answers": ["invented answer that must be dropped"],
        "corrections": ["valtoma"],
        "infoboxes": [{"id": "none", "content": "drop me"}],
        "suggestions": ["Valtoma river"],
        "unresponsive_engines": [["ghost-engine", "timeout"]],
    }
    body.update(over)
    return body


class FakeTransport:
    def __init__(
        self,
        body: bytes | dict | list | None = b"",
        error: TransportError | None = None,
    ):
        if isinstance(body, dict | list):
            body = json.dumps(body).encode()
        self.body = body
        self.error = error
        self.calls: list[tuple[str, float, int]] = []

    def get(self, url: str, *, timeout: float, max_bytes: int) -> bytes:
        self.calls.append((url, timeout, max_bytes))
        if self.error is not None:
            raise self.error
        if self.body is None:
            raise TransportError("no_network", "no body")
        if len(self.body) > max_bytes:
            raise TransportError("oversize", "response is larger than the limit")
        return self.body


def client_with(body=None, **kwargs):
    if body is None:
        body = payload()
    transport = FakeTransport(body)
    kwargs.setdefault("base_url", INSTANCE)
    return Client(transport, **kwargs), transport


# --- configuration ------------------------------------------------------------


def test_default_url_is_empty():
    assert DEFAULT_BASE_URL == ""
    assert load_base_url(explicit=None, env={}) == ""
    assert configured_endpoint("") is None
    assert configured_endpoint("   ") is None


def test_empty_config_is_not_configured_and_does_not_touch_the_network():
    transport = FakeTransport(payload())
    client = Client(transport, base_url="")
    out = client.web_search(QUERY)
    assert out == unavailable("not_configured")
    assert out["message"] == "Web search is not configured."
    assert "results" not in out
    assert transport.calls == []


def test_whitespace_config_is_not_configured():
    transport = FakeTransport(payload())
    client = Client(transport, base_url="  \n")
    assert client.web_search(QUERY)["reason"] == "not_configured"
    assert transport.calls == []


def test_environment_url_is_used_when_no_explicit_url(monkeypatch):
    monkeypatch.setenv(ENV_URL, INSTANCE)
    client, transport = client_with(base_url=None)
    out = client.web_search(QUERY)
    assert out["available"] is True
    assert transport.calls[0][0].startswith(INSTANCE_SEARCH)


def test_explicit_empty_wins_over_environment(monkeypatch):
    monkeypatch.setenv(ENV_URL, INSTANCE)
    transport = FakeTransport(payload())
    client = Client(transport, base_url="")
    assert client.web_search(QUERY)["reason"] == "not_configured"
    assert transport.calls == []


def test_configured_url_appends_search_path():
    base, host = configured_endpoint(INSTANCE)
    assert base == INSTANCE_SEARCH
    assert host == HOST
    base, host = configured_endpoint(INSTANCE + "/")
    assert base == INSTANCE_SEARCH
    nested, host = configured_endpoint("https://search.neriva.invalid/searxng")
    assert nested == "https://search.neriva.invalid/searxng/search"
    already, _ = configured_endpoint(INSTANCE_SEARCH)
    assert already == INSTANCE_SEARCH


@pytest.mark.parametrize(
    "url",
    [
        "http://search.neriva.invalid/search",
        "https://name:token@search.neriva.invalid/search",
        "https://search.neriva.invalid:8443/search",
        "ftp://search.neriva.invalid/search",
        "search.neriva.invalid/search",
        "//search.neriva.invalid/search",
    ],
)
def test_invalid_configured_url_is_an_error_at_init(url):
    with pytest.raises(WebSearchError):
        Client(FakeTransport(payload()), base_url=url)


# --- typical parse ------------------------------------------------------------


def test_normal_response_keeps_only_the_named_fields():
    client, transport = client_with()
    out = client.web_search(QUERY)
    assert out["available"] is True
    assert out["results"] == [
        {
            "title": TITLE,
            "url": HIT_URL,
            "snippet": SNIPPET,
            "engine": ENGINE,
            "published": "2027-03-10T14:00:00+01:00",
        }
    ]
    row = out["results"][0]
    assert set(row) == {"title", "url", "snippet", "engine", "published"}
    assert "score" not in row
    assert "content" not in row
    assert "answers" not in out
    assert "number_of_results" not in out
    url = transport.calls[0][0]
    assert "format=json" in url
    assert "q=Valtoma" in url or "q=Valtoma+stone" in url or "Valtoma" in url
    assert url.startswith(INSTANCE_SEARCH)


def test_snippet_is_taken_from_content_and_capped_at_300():
    long = "x" * (MAX_SNIPPET + 50)
    client, _ = client_with(payload([hit(content=long)]))
    out = client.web_search(QUERY)
    assert out["results"][0]["snippet"] == "x" * MAX_SNIPPET
    assert len(out["results"][0]["snippet"]) == MAX_SNIPPET


def test_snippet_falls_back_to_the_snippet_field():
    row = hit()
    del row["content"]
    row["snippet"] = "A short invented caption."
    client, _ = client_with(payload([row]))
    assert client.web_search(QUERY)["results"][0]["snippet"] == "A short invented caption."


def test_limit_is_applied_and_cannot_exceed_eight():
    rows = [hit(title=f"Hit {i}", url=f"{HIT_URL}/{i}") for i in range(12)]
    client, _ = client_with(payload(rows))
    out = client.web_search(QUERY)
    assert len(out["results"]) == MAX_LIMIT
    out = Client(FakeTransport(payload(rows)), base_url=INSTANCE).web_search(QUERY, limit=3)
    assert len(out["results"]) == 3
    with pytest.raises(WebSearchError):
        client.web_search(QUERY, limit=9)
    with pytest.raises(WebSearchError):
        client.web_search(QUERY, limit=0)


def test_results_without_title_or_url_are_dropped_not_invented():
    rows = [
        hit(title="", url=HIT_URL),
        {"title": TITLE},
        {"url": HIT_URL},
        "not a row",
        hit(url="javascript:alert(1)"),
        hit(url="ftp://pridava.example.invalid/file"),
        hit(),
    ]
    client, _ = client_with(payload(rows))
    out = client.web_search(QUERY)
    assert out["available"] is True
    assert len(out["results"]) == 1
    assert out["results"][0]["title"] == TITLE


# --- empty --------------------------------------------------------------------


def test_empty_results_are_available_with_no_hits():
    client, _ = client_with(payload([]))
    out = client.web_search(QUERY)
    assert out == {"available": True, "results": []}


# --- 429 / 5xx ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "reason"),
    [
        (429, "rate_limited"),
        (500, "http_error"),
        (502, "http_error"),
        (503, "http_error"),
    ],
)
def test_http_429_and_5xx_are_honest_no_data(status, reason):
    client = Client(
        FakeTransport(error=TransportError(reason, f"HTTP {status}", status=status)),
        base_url=INSTANCE,
    )
    out = client.web_search(QUERY)
    assert out["available"] is False
    assert out["reason"] == reason
    assert out["status"] == status
    assert out["message"] == "No search data."
    assert "results" not in out


@pytest.mark.parametrize("status", [429, 500, 503])
def test_urllib_transport_maps_http_errors(status):
    class Boom:
        def open(self, request, timeout=None):
            raise HTTPError(
                request.full_url,
                status,
                "nope",
                hdrs=None,
                fp=BytesIO(b""),  # type: ignore[arg-type]
            )

    transport = UrllibTransport(opener=Boom(), allowed_host=HOST)
    with pytest.raises(TransportError) as exc:
        transport.get(f"{INSTANCE_SEARCH}?q=x&format=json", timeout=1, max_bytes=100)
    assert exc.value.status == status
    assert exc.value.reason == ("rate_limited" if status == 429 else "http_error")


# --- garbage ------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"not json",
        b"[]",
        b"null",
        b'"a string"',
        b"{",
        b"\xff\xfe not utf-8",
        {**payload(), "results": "nope"},
        {"query": QUERY},
    ],
)
def test_garbage_instead_of_json_is_no_data(body):
    client, _ = client_with(body)
    out = client.web_search(QUERY)
    assert out["available"] is False
    assert out["reason"] == "bad_response"
    assert "results" not in out
    assert out["message"] == "No search data."


# --- redirect to the wrong host -----------------------------------------------


def test_redirect_to_another_host_is_forbidden():
    from vilna_mcp_websearch.client import _SafeRedirects

    class Req:
        full_url = f"{INSTANCE_SEARCH}?q=x&format=json"

        def get_full_url(self):
            return self.full_url

    with pytest.raises(TransportError) as exc:
        _SafeRedirects().redirect_request(
            Req(), None, 302, "Found", {}, "https://evil.test/search?q=x"
        )
    assert exc.value.reason == "forbidden_host"


def test_redirect_that_stays_on_the_configured_host_is_allowed():
    from vilna_mcp_websearch.client import _SafeRedirects

    class Req:
        full_url = f"{INSTANCE_SEARCH}?q=x&format=json"
        host = HOST

        def get_header(self, name, default=None):
            return default

        def get_method(self):
            return "GET"

        @property
        def data(self):
            return None

        @property
        def headers(self):
            return {}

        @property
        def origin_req_host(self):
            return HOST

        @property
        def unverifiable(self):
            return False

    new = _SafeRedirects().redirect_request(
        Req(),
        None,
        302,
        "Found",
        {},
        "https://search.neriva.invalid/search?q=x&format=json",
    )
    assert new is not None
    assert "search.neriva.invalid" in new.full_url


def test_urllib_transport_rejects_a_final_url_on_another_host():
    class Foreign:
        def open(self, request, timeout=None):
            class Resp(BytesIO):
                url = "https://evil.test/search"

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return None

            return Resp(b'{"results":[]}')

    transport = UrllibTransport(opener=Foreign(), allowed_host=HOST)
    with pytest.raises(TransportError) as exc:
        transport.get(f"{INSTANCE_SEARCH}?q=x&format=json", timeout=1, max_bytes=100)
    assert exc.value.reason == "forbidden_host"


def test_client_reports_a_forbidden_redirect_as_no_data():
    client = Client(
        FakeTransport(error=TransportError("forbidden_host")),
        base_url=INSTANCE,
    )
    out = client.web_search(QUERY)
    assert out["available"] is False
    assert out["reason"] == "forbidden_host"
    assert "results" not in out


# --- host and scheme ----------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "http://search.neriva.invalid/search?q=x&format=json",
        "https://evil.test/search?q=x&format=json",
        "https://search.neriva.invalid.evil.test/search?q=x&format=json",
        "https://search.neriva.invalid:8443/search?q=x&format=json",
        "https://127.0.0.1/search?q=x&format=json",
        "https://[::1]/search?q=x&format=json",
        "ftp://search.neriva.invalid/search",
        "//search.neriva.invalid/search",
        "search.neriva.invalid/search",
    ],
)
def test_foreign_or_odd_url_is_rejected(url):
    with pytest.raises(TransportError) as exc:
        check_url(url, allowed_host=HOST)
    assert exc.value.reason == "forbidden_host"


def test_url_with_userinfo_is_rejected():
    url = f"https://name:token@{HOST}/search?q=x&format=json"
    with pytest.raises(TransportError) as exc:
        check_url(url, allowed_host=HOST)
    assert exc.value.reason == "forbidden_host"


def test_allowed_search_url_passes():
    url = search_url(INSTANCE_SEARCH, HOST, QUERY, "en", 8)
    assert check_url(url, allowed_host=HOST) == url
    assert HOST in url
    assert "format=json" in url


def test_urllib_transport_rejects_a_foreign_host_without_opening_it():
    opened = []

    class Boom:
        def open(self, *args, **kwargs):
            opened.append(True)
            raise AssertionError("must not open a foreign host")

    transport = UrllibTransport(opener=Boom(), allowed_host=HOST)
    with pytest.raises(TransportError) as exc:
        transport.get("https://evil.test/search", timeout=1, max_bytes=100)
    assert exc.value.reason == "forbidden_host"
    assert opened == []


def test_urllib_transport_rejects_http_to_the_configured_host():
    opened = []

    class Boom:
        def open(self, *args, **kwargs):
            opened.append(True)
            raise AssertionError("must not open http")

    transport = UrllibTransport(opener=Boom(), allowed_host=HOST)
    with pytest.raises(TransportError) as exc:
        transport.get("http://search.neriva.invalid/search?q=x", timeout=1, max_bytes=100)
    assert exc.value.reason == "forbidden_host"
    assert opened == []


# --- arguments, language, failures --------------------------------------------


def test_empty_or_long_query_is_an_error_and_does_not_call_the_network():
    client, transport = client_with()
    with pytest.raises(WebSearchError):
        client.web_search("  ")
    with pytest.raises(WebSearchError):
        client.web_search("n" * 501)
    assert transport.calls == []


def test_invalid_limit_is_an_error():
    client, transport = client_with()
    for limit in (0, 9, -1, 10, True, False, 1.5, "3"):
        with pytest.raises(WebSearchError):
            client.web_search(QUERY, limit=limit)
    assert transport.calls == []


@pytest.mark.parametrize("lang", LANGS)
def test_language_is_forwarded_for_every_test_language(lang):
    client, transport = client_with()
    out = client.web_search(QUERY, lang=lang)
    assert out["available"] is True
    url = transport.calls[0][0]
    assert f"language={lang}" in url or f"language={lang.replace('@', '%40')}" in url


def test_invalid_lang_is_an_error():
    client, transport = client_with()
    for lang in (" ", "x" * 33, "en\nuk", "../../etc", "en script"):
        with pytest.raises(WebSearchError):
            client.web_search(QUERY, lang=lang)
    assert transport.calls == []


@pytest.mark.parametrize("reason", ["no_network", "timeout", "oversize"])
def test_transport_error_is_honest_no_data(reason):
    client = Client(FakeTransport(error=TransportError(reason)), base_url=INSTANCE)
    out = client.web_search(QUERY)
    assert out == unavailable(reason)


def test_unknown_transport_error_is_reported_as_no_network():
    client = Client(FakeTransport(error=TransportError("flaky")), base_url=INSTANCE)
    out = client.web_search(QUERY)
    assert out["available"] is False
    assert out["reason"] == "no_network"
    assert "results" not in out


def test_urllib_transport_maps_a_network_failure():
    class Boom:
        def open(self, *args, **kwargs):
            raise URLError("name or service not known")

    transport = UrllibTransport(opener=Boom(), allowed_host=HOST)
    with pytest.raises(TransportError) as exc:
        transport.get(f"{INSTANCE_SEARCH}?q=x&format=json", timeout=1, max_bytes=100)
    assert exc.value.reason == "no_network"


# --- size limit ---------------------------------------------------------------


def test_oversize_payload_is_no_data():
    raw = b'{"results":[],"pad":"' + b"a" * (MAX_BYTES + 1) + b'"}'
    assert len(raw) > MAX_BYTES
    client, _ = client_with(raw)
    out = client.web_search(QUERY)
    assert out["available"] is False
    assert out["reason"] == "oversize"
    assert parse_body(raw) is None


def test_read_limited_stops_past_the_cap():
    data = b"a" * (100)
    assert read_limited(BytesIO(data).read, 100) == data
    with pytest.raises(TransportError) as exc:
        read_limited(BytesIO(b"a" * 101).read, 100)
    assert exc.value.reason == "oversize"


def test_client_caps_max_bytes_at_512_kib():
    client = Client(FakeTransport(payload()), base_url=INSTANCE, max_bytes=MAX_BYTES * 4)
    assert client.max_bytes == MAX_BYTES


def test_default_client_has_no_instance_url():
    # No environment and no explicit URL: not configured. The real transport
    # is never asked to fetch anything.
    client = Client(FakeTransport(payload()), base_url="", env={})
    assert client.base_url == ""
    assert client.host == ""


def test_the_byte_cap_is_512_kib():
    # A literal so a raised MAX_BYTES constant cannot hide itself.
    assert MAX_BYTES == 512 * 1024
    raw = b'{"results":[],"pad":"' + b"a" * (512 * 1024) + b'"}'
    assert len(raw) > 512 * 1024
    assert parse_body(raw) is None


def test_the_snippet_cap_is_300_characters():
    long = "x" * 350
    client, _ = client_with(payload([hit(content=long)]))
    snippet = client.web_search(QUERY)["results"][0]["snippet"]
    assert len(snippet) == 300
    assert snippet == "x" * 300
