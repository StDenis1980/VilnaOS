# SPDX-License-Identifier: Apache-2.0
"""D300: hardening tests for the news MCP server (mcp/news).

Two properties are checked:

* The server never opens a local or private address, neither a feed URL from
  the catalog (literal addresses, ``localhost`` names, decimal, octal and hex
  IPv4 forms, IPv4-mapped IPv6) nor a name whose DNS answer is such an
  address. Redirects are never followed at all, so a redirect cannot reach
  such an address either.
* Every text field of a response (headline title, source name, source id,
  link, and the rows of ``news_sources``) is free of control, C1,
  bidirectional and invisible characters, while Ukrainian, other European
  and CJK text and ordinary spaces stay unchanged.

Everything runs in memory: a fake transport, an in-memory HTTPS opener and
monkeypatched ``socket.getaddrinfo``/``socket.socket``. No real network, no
root, only invented names and addresses (RFC 2606 ``example.invalid``,
RFC 5737 documentation addresses for public answers).

"""

from __future__ import annotations

import email.message
import io
import json
import socket
import urllib.request
import urllib.response
from typing import Any

import pytest

from vilna_mcp_news import catalog
from vilna_mcp_news import sources as sources_loader
from vilna_mcp_news.catalog import CatalogError, Source, source_from_row
from vilna_mcp_news.client import (
    MAX_BYTES,
    Client,
    TransportError,
    UrllibTransport,
    _RefuseRedirects,
    check_url,
)
from vilna_mcp_news.server import Server

# True once the proposed D300 change is applied.

FEED_URL = "https://feeds.example.invalid/d300.xml"
SOURCE_ID = "d300-gazette"
LINK = "https://d300.example.invalid/story/1"
PUBLIC_A = "192.0.2.10"  # RFC 5737 documentation addresses, treated as public
PUBLIC_B = "198.51.100.7"


# ------------------------------------------------------------------ guards


class RealNetworkUsed(BaseException):
    """Not an ``OSError``, so the code under test cannot swallow it as a network failure."""


_REAL_SOCKET = socket.socket


class GuardedSocket(_REAL_SOCKET):  # type: ignore[misc,valid-type]
    """A real socket that refuses to connect anywhere."""

    def connect(self, *args, **kwargs):
        raise RealNetworkUsed("D300 tests must not use the network")

    def connect_ex(self, *args, **kwargs):
        raise RealNetworkUsed("D300 tests must not use the network")


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Any real socket connection fails the test."""
    monkeypatch.setattr(socket, "socket", GuardedSocket)


# ----------------------------------------------------------------- helpers


def source(url: str = FEED_URL, name: str = "D300 Gazette", ident: str = SOURCE_ID) -> Source:
    return Source(id=ident, name=name, language="en", country="ES", url=url)


def rss(*items: str) -> str:
    return (
        '<rss version="2.0"><channel><title>D300 Gazette</title>'
        + "".join(items)
        + "</channel></rss>"
    )


def item(title: str = "Plain headline", link: str = LINK) -> str:
    return f"<item><title>{title}</title><link>{link}</link></item>"


FEED_BODY = rss(item()).encode()


class FakeTransport:
    """Returns one prepared body and records every requested URL."""

    def __init__(self, body: Any = FEED_BODY) -> None:
        self.body = body
        self.calls: list[str] = []

    def get(self, url: str, *, timeout: float, max_bytes: int) -> Any:
        self.calls.append(url)
        return self.body


def headlines_for(src: Source, body: Any = FEED_BODY) -> tuple[dict[str, Any], FakeTransport]:
    transport = FakeTransport(body)
    out = Client(transport, sources=[src]).news_headlines([src.id])
    return out, transport


def rpc(server: Server, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    request = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    }
    out = io.StringIO()
    server.serve(io.StringIO(json.dumps(request) + "\n"), out)
    return json.loads(out.getvalue())


class FakeHTTPS(urllib.request.HTTPSHandler):
    """In-memory HTTPS: answers from a table and records every URL opened."""

    def __init__(self, responses: dict[str, tuple[int, dict[str, str], bytes]]) -> None:
        super().__init__()
        self.responses = responses
        self.seen: list[str] = []

    def https_open(self, req):
        self.seen.append(req.full_url)
        status, headers, body = self.responses.get(req.full_url, (404, {}, b""))
        message = email.message.Message()
        for key, value in headers.items():
            message[key] = value
        resp = urllib.response.addinfourl(io.BytesIO(body), message, req.full_url, status)
        resp.msg = "reply"
        return resp


def memory_transport(responses):
    handler = FakeHTTPS(responses)
    opener = urllib.request.build_opener(handler, _RefuseRedirects())
    return UrllibTransport(opener), handler


# ------------------------------------------- local and private catalog URLs

LOCAL_URLS = [
    "https://127.0.0.1/feed",
    "https://127.255.255.254/feed",
    "https://localhost/feed",
    "https://LOCALHOST/feed",
    "https://localhost./feed",
    "https://news.localhost/feed",
    "https://[::1]/feed",
    "https://[0:0:0:0:0:0:0:1]/feed",
    "https://0.0.0.0/feed",
    "https://[::]/feed",
    "https://169.254.169.254/latest/meta-data/",
    "https://169.254.0.1/feed",
    "https://[fe80::1]/feed",
    "https://10.0.0.1/feed",
    "https://172.16.0.1/feed",
    "https://172.31.255.255/feed",
    "https://192.168.1.1/feed",
    "https://[fc00::1]/feed",
    "https://[fd12:3456::1]/feed",
    "https://[fd00:ec2::254]/feed",
    "https://[::ffff:127.0.0.1]/feed",
    "https://[::ffff:7f00:1]/feed",
    "https://[::ffff:169.254.169.254]/feed",
    "https://[::ffff:10.0.0.1]/feed",
    "https://[" + "::" + ".".join(["127", "0", "0", "1"]) + "]/feed",
    "https://[" + ":".join(["64", "ff9b", "", "7f00", "1"]) + "]/feed",
    "https://[" + ":".join(["2002", "7f00", "1", "", ""]) + "]/feed",
    "https://2130706433/feed",
    "https://0x7f000001/feed",
    "https://0x7f.0x0.0x0.0x1/feed",
    "https://0177.0.0.1/feed",
    "https://017700000001/feed",
    "https://127.1/feed",
    "https://127.0.1/feed",
    "https://0/feed",
    "https://2852039166/feed",
    "https://0xa9.0xfe.0xa9.0xfe/feed",
    "https://0300.0250.1.1/feed",
    "https://3232235777/feed",
    "https://224.0.0.1/feed",
    "https://255.255.255.255/feed",
    "https://" + ".".join(["100", "64", "0", "1"]) + "/feed",
]

PUBLIC_URLS = [
    "https://feeds.example.invalid/feed",
    "https://news.example.invalid/rss.xml",
    "https://192.0.2.10/feed",
    "https://198.51.100.7/feed",
    "https://[2001:db8::10]/feed",
    "https://example.invalid./feed",
]


def catalog_row(url: str) -> dict[str, Any]:
    return {"id": SOURCE_ID, "name": "D300 Gazette", "language": "en", "country": "ES", "url": url}


@pytest.mark.parametrize("url", LOCAL_URLS)
def test_local_or_private_catalog_url_is_refused_by_the_catalog(url):
    with pytest.raises(CatalogError):
        source_from_row(catalog_row(url))


@pytest.mark.parametrize("url", LOCAL_URLS)
def test_local_or_private_catalog_url_is_refused_by_the_sources_loader(url):
    row = {**catalog_row(url), "type": "private", "verified": False, "note": "invented"}
    with pytest.raises(sources_loader.CatalogError):
        sources_loader.source_from_row(row)


@pytest.mark.parametrize("url", LOCAL_URLS)
def test_local_or_private_catalog_url_is_never_requested(url):
    # Even a Source built directly, bypassing the catalog loader, is not fetched.
    out, transport = headlines_for(source(url))
    assert transport.calls == []
    assert out["available"] is False
    assert out["reason"] == "forbidden_host"
    assert "headlines" not in out


@pytest.mark.parametrize("url", LOCAL_URLS)
def test_real_transport_refuses_local_or_private_url_before_opening(url):
    transport, handler = memory_transport({url: (200, {}, FEED_BODY)})
    with pytest.raises(TransportError) as caught:
        transport.get(url, timeout=1, max_bytes=MAX_BYTES)
    assert caught.value.reason == "forbidden_host"
    assert handler.seen == []
    with pytest.raises(TransportError):
        check_url(url)


def test_catalog_file_with_a_private_url_is_refused(tmp_path):
    path = tmp_path / "sources.toml"
    path.write_text(
        "[[sources]]\n"
        'id = "d300-gazette"\n'
        'name = "D300 Gazette"\n'
        'language = "en"\n'
        'country = "ES"\n'
        'url = "https://127.0.0.1/feed"\n',
        encoding="utf-8",
    )
    with pytest.raises(CatalogError):
        catalog.load_catalog_file(path)


@pytest.mark.parametrize("url", PUBLIC_URLS)
def test_public_catalog_urls_still_work(url):
    assert source_from_row(catalog_row(url)).url == url
    check_url(url)
    out, transport = headlines_for(source(url))
    assert transport.calls == [url]
    assert out["available"] is True
    assert out["headlines"][0]["title"] == "Plain headline"


def test_shipped_catalog_loads_and_has_only_public_hosts():
    loaded = catalog.load_catalog()
    assert loaded
    for src in loaded:
        check_url(src.url)


BAD_SCHEME_URLS = [
    "http://feeds.example.invalid/feed",
    "file:///etc/hostname",
    "ftp://feeds.example.invalid/feed",
    "gopher://feeds.example.invalid/feed",
    "data:text/xml,<rss/>",
    "https://user:pw@feeds.example.invalid/feed",
    "https://feeds.example.invalid:8443/feed",
]


@pytest.mark.parametrize("url", BAD_SCHEME_URLS)
def test_non_https_schemes_stay_refused(url):
    with pytest.raises(TransportError):
        check_url(url)
    with pytest.raises(CatalogError):
        source_from_row(catalog_row(url))


# ------------------------------------------------------ DNS answers (SSRF)


class RecordingSocket:
    """Stands in for ``socket.socket``: records connect targets, never connects."""

    connected: list[Any] = []

    def __init__(self, *args, **kwargs) -> None:
        pass

    def settimeout(self, timeout) -> None:
        pass

    def bind(self, address) -> None:
        pass

    def connect(self, address) -> None:
        RecordingSocket.connected.append(address)
        raise ConnectionRefusedError("D300 test socket refuses every connection")

    def close(self) -> None:
        pass

    def setsockopt(self, *args) -> None:
        pass


@pytest.fixture
def dns(monkeypatch):
    """Fake DNS table: host -> list of addresses; records lookups and connects."""
    table: dict[str, list[str]] = {}
    lookups: list[str] = []
    RecordingSocket.connected = []

    def fake_getaddrinfo(host, port, *args, **kwargs):
        lookups.append(host)
        if host not in table:
            raise socket.gaierror("D300 test: unknown host")
        return [
            (
                socket.AF_INET6 if ":" in ip else socket.AF_INET,
                socket.SOCK_STREAM,
                6,
                "",
                (ip, port),
            )
            for ip in table[host]
        ]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr(socket, "socket", RecordingSocket)
    return table, lookups


PRIVATE_ANSWERS = [
    ["127.0.0.1"],
    ["127.0.0.53"],
    ["::1"],
    ["0.0.0.0"],
    ["::"],
    ["169.254.169.254"],
    ["169.254.1.1"],
    ["fe80::1"],
    ["10.1.2.3"],
    ["172.16.5.5"],
    ["192.168.0.10"],
    ["fc00::1"],
    ["fd00:ec2::254"],
    ["::ffff:127.0.0.1"],
    ["::ffff:192.168.1.1"],
    ["224.0.0.251"],
    ["ff02::1"],
    [PUBLIC_A, "127.0.0.1"],
    ["127.0.0.1", PUBLIC_A],
]


@pytest.mark.parametrize("answers", PRIVATE_ANSWERS)
def test_default_transport_never_connects_to_a_private_dns_answer(dns, answers):
    table, _lookups = dns
    table["feeds.example.invalid"] = answers
    with pytest.raises(TransportError) as caught:
        UrllibTransport().get(FEED_URL, timeout=1, max_bytes=MAX_BYTES)
    assert caught.value.reason == "forbidden_host"
    assert RecordingSocket.connected == []


def test_client_reports_private_dns_answer_as_forbidden_host(dns):
    table, _lookups = dns
    table["feeds.example.invalid"] = ["127.0.0.1"]
    out = Client(UrllibTransport(), sources=[source()]).news_headlines([SOURCE_ID])
    assert out["available"] is False
    assert out["reason"] == "forbidden_host"
    assert RecordingSocket.connected == []


def test_default_transport_connects_to_the_checked_public_address(dns):
    table, lookups = dns
    table["feeds.example.invalid"] = [PUBLIC_A, PUBLIC_B]
    with pytest.raises(TransportError) as caught:
        UrllibTransport().get(FEED_URL, timeout=1, max_bytes=MAX_BYTES)
    # The fake socket refuses, so the result is an honest network failure ...
    assert caught.value.reason == "no_network"
    # ... but the connection went to an address from the checked answer,
    # without a second lookup that could return something else.
    assert RecordingSocket.connected[0] == (PUBLIC_A, 443)
    assert set(RecordingSocket.connected) <= {(PUBLIC_A, 443), (PUBLIC_B, 443)}
    assert lookups == ["feeds.example.invalid"]


def test_default_transport_unresolvable_name_is_no_network(dns):
    with pytest.raises(TransportError) as caught:
        UrllibTransport().get(FEED_URL, timeout=1, max_bytes=MAX_BYTES)
    assert caught.value.reason in {"no_network", "forbidden_host"}
    assert RecordingSocket.connected == []


def test_injected_resolver_can_refuse_before_an_injected_opener_is_called():
    def refuse(host: str, port: int) -> None:
        raise TransportError("forbidden_host", "private answer")

    memory, handler = memory_transport({FEED_URL: (200, {}, FEED_BODY)})
    transport = UrllibTransport(memory._opener, resolver=refuse)
    with pytest.raises(TransportError) as caught:
        transport.get(FEED_URL, timeout=1, max_bytes=MAX_BYTES)
    assert caught.value.reason == "forbidden_host"
    assert handler.seen == []


# ------------------------------------------------------------- redirects


REDIRECT_TARGETS = [
    "http://127.0.0.1/feed",
    "https://127.0.0.1/feed",
    "https://localhost/feed",
    "https://[::1]/feed",
    "https://169.254.169.254/latest/meta-data/",
    "https://10.0.0.1/feed",
    "https://192.168.1.1/feed",
    "https://172.16.0.1/feed",
    "https://0.0.0.0/feed",
    "https://[::ffff:127.0.0.1]/feed",
    "https://2130706433/feed",
    "https://0x7f000001/feed",
    "https://0177.0.0.1/feed",
    "file:///etc/hostname",
    "ftp://127.0.0.1/feed",
    "gopher://127.0.0.1/feed",
    "/relative/feed",
    "https://feeds.example.invalid/other.xml",
]


@pytest.mark.parametrize("code", [301, 302, 303, 307, 308])
@pytest.mark.parametrize("target", REDIRECT_TARGETS)
def test_redirects_to_local_or_private_addresses_are_not_followed(code, target):
    responses = {FEED_URL: (code, {"Location": target}, b""), target: (200, {}, FEED_BODY)}
    transport, handler = memory_transport(responses)
    with pytest.raises(TransportError) as caught:
        transport.get(FEED_URL, timeout=1, max_bytes=MAX_BYTES)
    assert caught.value.reason in {"forbidden_host", "http_error"}
    assert handler.seen == [FEED_URL]


@pytest.mark.parametrize("code", [301, 302, 303, 307, 308])
def test_redirect_from_catalog_url_makes_the_source_unavailable(code):
    target = "https://127.0.0.1/feed"
    responses = {FEED_URL: (code, {"Location": target}, b""), target: (200, {}, FEED_BODY)}
    transport, handler = memory_transport(responses)
    out = Client(transport, sources=[source()]).news_headlines([SOURCE_ID])
    assert out["available"] is False
    assert "headlines" not in out
    assert handler.seen == [FEED_URL]


def test_redirect_chain_is_not_followed_even_one_hop():
    hop = "https://news.example.invalid/hop"
    responses = {
        FEED_URL: (302, {"Location": hop}, b""),
        hop: (302, {"Location": "https://127.0.0.1/feed"}, b""),
        "https://127.0.0.1/feed": (200, {}, FEED_BODY),
    }
    transport, handler = memory_transport(responses)
    with pytest.raises(TransportError):
        transport.get(FEED_URL, timeout=1, max_bytes=MAX_BYTES)
    assert handler.seen == [FEED_URL]


# ------------------------------------- invisible, control and BiDi characters

CONTROL = ["\x00", "\x01", "\x07", "\x08", "\x0b", "\x0c", "\x1b", "\x7f"]
C1 = ["\x80", "\x84", "\x85", "\x8d", "\x90", "\x9b", "\x9d", "\x9f"]
BIDI = [
    "\u061c",
    "\u200e",
    "\u200f",
    "\u202a",
    "\u202b",
    "\u202c",
    "\u202d",
    "\u202e",
    "\u2066",
    "\u2067",
    "\u2068",
    "\u2069",
]
INVISIBLE = [
    "\u200b",
    "\u200c",
    "\u200d",
    "\u2060",
    "\u2061",
    "\u2062",
    "\u2063",
    "\u2064",
    "\ufeff",
    "\u00ad",
    "\ufe00",
    "\ufe0f",
    "\U000e0000",
    "\U000e0001",
    "\U000e0041",
    "\U000e007f",
]
SEPARATORS = ["\u2028", "\u2029"]
ALL_BAD = CONTROL + C1 + BIDI + INVISIBLE + SEPARATORS
# Characters that XML 1.0 cannot carry at all make the document unreadable;
# they are tested through catalog fields instead.
XML_SAFE_BAD = [ch for ch in ALL_BAD if ch not in CONTROL]

LEGITIMATE = [
    "Київ: ухвалено бюджет на 2027 рік",
    "П'ять областей отримали допомогу",
    "Зʼїзд громад у Львові",
    "Ґанок, єдність та їжак",
    "España: año nuevo en A Coruña",
    "Catalunya: l'any vinent, «col·legi»",
    "Łódź i Gdańsk: żółć",
    "Straße größer: ÄÖÜ",
    "Crème brûlée à Noël",
    "東京で新しい美術館が開館",
    "서울 소식: 새로운 도서관",
    "Price 3.50 EUR, 20 % off (today)",
]


def xml_refs(text: str) -> str:
    """Escape text for XML and write control or non-ASCII characters as references."""
    out = []
    for ch in text:
        if ch == "&":
            out.append("&amp;")
        elif ch == "<":
            out.append("&lt;")
        elif ch == ">":
            out.append("&gt;")
        elif ch == '"':
            out.append("&quot;")
        elif ord(ch) > 126 or ord(ch) < 32:
            out.append(f"&#{ord(ch)};")
        else:
            out.append(ch)
    return "".join(out)


def is_bad(ch: str) -> bool:
    code = ord(ch)
    if ch in "\t\n\r":
        return True
    if code < 32 or code == 0x7F or 0x80 <= code <= 0x9F:
        return True
    return ch in BIDI or ch in INVISIBLE or ch in SEPARATORS


def assert_clean(value: Any) -> None:
    assert isinstance(value, str)
    bad = [f"U+{ord(ch):04X}" for ch in value if is_bad(ch)]
    assert bad == [], f"unclean characters {bad} in {value!r}"


def walk_strings(value: Any):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, inner in value.items():
            yield key
            yield from walk_strings(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from walk_strings(inner)


@pytest.mark.parametrize("char", INVISIBLE)
def test_invisible_characters_are_removed_from_titles(char):
    out, _ = headlines_for(source(), rss(item(xml_refs(f"Head{char}line"))).encode())
    assert out["available"] is True
    assert [h["title"] for h in out["headlines"]] == ["Headline"]


@pytest.mark.parametrize("char", BIDI + C1)
def test_bidi_and_c1_characters_are_removed_from_titles(char):
    out, _ = headlines_for(source(), rss(item(xml_refs(f"Head{char}line"))).encode())
    for headline in out.get("headlines", []):
        assert char not in headline["title"]
        assert headline["title"].replace(" ", "") == "Headline"


@pytest.mark.parametrize("char", INVISIBLE)
def test_invisible_characters_are_removed_from_links(char):
    link = f"https://d300.example.invalid/story/{xml_refs(char)}1"
    out, _ = headlines_for(source(), rss(item("Plain headline", link)).encode())
    assert [h["link"] for h in out["headlines"]] == [LINK]


@pytest.mark.parametrize("char", BIDI + C1)
def test_bidi_and_c1_characters_do_not_reach_links(char):
    link = f"https://d300.example.invalid/story/{xml_refs(char)}1"
    out, _ = headlines_for(source(), rss(item("Plain headline", link)).encode())
    for headline in out.get("headlines", []):
        assert_clean(headline["link"])
        assert headline["link"].startswith("https://")


@pytest.mark.parametrize("char", ALL_BAD)
def test_catalog_source_name_is_cleaned_in_headlines(char):
    out, _ = headlines_for(source(name=f"D300{char} Gazette"))
    assert out["available"] is True
    name = out["headlines"][0]["source"]
    assert_clean(name)
    assert name.replace(" ", "") == "D300Gazette"


@pytest.mark.parametrize("char", ALL_BAD)
def test_catalog_fields_are_cleaned_in_news_sources(char):
    src = Source(
        id=f"d300{char}-gazette",
        name=f"D300{char} Gazette",
        language="en",
        country="ES",
        url=FEED_URL,
    )
    out = Client(FakeTransport(), sources=[src]).news_sources()
    row = out["sources"][0]
    for value in row.values():
        assert_clean(value)
    assert row["name"].replace(" ", "") == "D300Gazette"
    assert row["id"].replace(" ", "") == "d300-gazette"


@pytest.mark.parametrize("char", ALL_BAD)
def test_json_rpc_responses_carry_no_bad_characters(char):
    src = source(name=f"D300{char} Gazette")
    body = rss(item(xml_refs(f"Head{char}line"), f"{LINK}/{xml_refs(char)}x")).encode()
    server = Server(Client(FakeTransport(body), sources=[src]))
    for name, arguments in (
        ("news_headlines", {"source_ids": [SOURCE_ID]}),
        ("news_sources", {}),
    ):
        reply = rpc(server, name, arguments)
        result = reply["result"]
        for text in walk_strings(result["structuredContent"]):
            assert_clean(text)
        line = result["content"][0]["text"]
        for text in walk_strings(json.loads(line)):
            assert_clean(text)
        # The JSON line itself must not carry the character, raw or escaped.
        assert char not in line
        escaped = json.dumps(char)[1:-1]
        if escaped != char:
            assert escaped.lower() not in line.lower()


def test_title_made_only_of_invisible_characters_is_dropped():
    hidden = "".join(xml_refs(ch) for ch in INVISIBLE)
    out, _ = headlines_for(source(), rss(item(hidden), item("Visible headline")).encode())
    assert [h["title"] for h in out["headlines"]] == ["Visible headline"]


def test_link_scheme_hidden_by_invisible_characters_is_still_dropped():
    body = rss(item("Plain headline", "java&#x200b;script:alert(1)")).encode()
    out, _ = headlines_for(source(), body)
    assert out.get("headlines", []) == []


@pytest.mark.parametrize("text", LEGITIMATE)
def test_legitimate_text_is_unchanged(text):
    out, _ = headlines_for(source(name=text), rss(item(xml_refs(text))).encode())
    headline = out["headlines"][0]
    assert headline["title"] == text
    assert headline["source"] == text
    rows = Client(FakeTransport(), sources=[source(name=text)]).news_sources()
    assert rows["sources"][0]["name"] == text


def test_combining_marks_are_kept():
    text = "Cafe\u0301 and a combining accent"
    out, _ = headlines_for(source(), rss(item(xml_refs(text))).encode())
    assert out["headlines"][0]["title"] == text


def test_plain_feed_still_returns_all_fields():
    out, _ = headlines_for(source())
    assert out["available"] is True
    row = out["headlines"][0]
    assert set(row) == {"title", "source", "source_id", "link", "time"}
    assert row["title"] == "Plain headline"
    assert row["source"] == "D300 Gazette"
    assert row["source_id"] == SOURCE_ID
    assert row["link"] == LINK


# Referenced so the list is part of the documented coverage.
assert XML_SAFE_BAD
