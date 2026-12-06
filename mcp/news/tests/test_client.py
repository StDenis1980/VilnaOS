# SPDX-License-Identifier: Apache-2.0
"""Client tests: RSS, Atom, dates, duplicates, encoding, limits. No real network."""

from __future__ import annotations

from datetime import datetime
from io import BytesIO

import pytest

from vilna_mcp_news.catalog import Source, builtin_sources
from vilna_mcp_news.client import (
    MAX_BYTES,
    MAX_LIMIT,
    Client,
    NewsError,
    TransportError,
    UrllibTransport,
    check_url,
    read_limited,
    unavailable,
)
from vilna_mcp_news.feeds import _UNSAFE, parse_feed

RIVER = "riverbank-gazette"
NERIVA = "neriva-visnyk"
RIVER_URL = "https://feeds.example.invalid/riverbank.xml"
NERIVA_URL = "https://feeds.example.invalid/neriva.xml"
LINK_A = "https://riverbank.example.invalid/2027/03/10/hall"
LINK_B = "https://riverbank.example.invalid/2027/03/10/bridge"
LINK_C = "https://neriva.example.invalid/2027/03/10/river"
TITLE_A = "Neriva market opens a new hall"
TITLE_B = "The old bridge at Lumoska is closed"
TITLE_C = "Річка в Неріві зміліла"
ZONE = "Europe/Madrid"


def rss_feed(*items: str, channel_title: str = "Riverbank Gazette") -> bytes:
    body = "\n".join(items)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<rss version="2.0"><channel>\n'
        f"<title>{channel_title}</title>\n"
        f"{body}\n"
        "</channel></rss>\n"
    ).encode()


def rss_item(title: str, link: str, pub: str | None = "Wed, 10 Mar 2027 14:00:00 +0100") -> str:
    date = f"<pubDate>{pub}</pubDate>" if pub else ""
    # A description is present on purpose: the result must not include it.
    return (
        f"<item><title>{title}</title><link>{link}</link>{date}"
        "<description>The long body of the article, which must not be returned."
        "</description></item>"
    )


def atom_feed(*entries: str, title: str = "Вісник Неріви") -> bytes:
    body = "\n".join(entries)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<feed xmlns="http://www.w3.org/2005/Atom">\n'
        f"<title>{title}</title>\n"
        f"{body}\n"
        "</feed>\n"
    ).encode()


def atom_entry(
    title: str,
    href: str,
    published: str | None = "2027-03-10T13:00:00Z",
    *,
    content: bool = True,
) -> str:
    when = f"<published>{published}</published>" if published else ""
    extra = "<content>The long body of the article, which must not be returned.</content>"
    if not content:
        extra = ""
    return (
        f'<entry><title>{title}</title><link rel="alternate" href="{href}"/>{when}{extra}</entry>'
    )


class FakeTransport:
    def __init__(
        self,
        bodies: dict[str, bytes] | None = None,
        errors: dict[str, TransportError] | None = None,
        default: bytes | TransportError | None = None,
    ) -> None:
        self.bodies = bodies or {}
        self.errors = errors or {}
        self.default = default
        self.calls: list[tuple[str, float, int]] = []

    def get(self, url: str, *, timeout: float, max_bytes: int) -> bytes:
        self.calls.append((url, timeout, max_bytes))
        if url in self.errors:
            raise self.errors[url]
        if url in self.bodies:
            return self.bodies[url]
        if isinstance(self.default, TransportError):
            raise self.default
        if isinstance(self.default, bytes):
            return self.default
        raise TransportError("no_network", f"no fake body for {url}")


def client(transport: FakeTransport, **kwargs) -> Client:
    return Client(transport, sources=builtin_sources(), **kwargs)


def test_rss_20_headlines_in_the_persons_timezone():
    transport = FakeTransport(
        {
            RIVER_URL: rss_feed(
                rss_item(TITLE_A, LINK_A),
                rss_item(TITLE_B, LINK_B, "Wed, 10 Mar 2027 12:00:00 +0000"),
            )
        }
    )
    out = client(transport).news_headlines([RIVER], timezone=ZONE)
    assert out["available"] is True
    assert out["timezone"] == ZONE
    assert [h["title"] for h in out["headlines"]] == [TITLE_A, TITLE_B]
    assert out["headlines"][0]["time"] == "2027-03-10T14:00:00+01:00"
    assert out["headlines"][1]["time"] == "2027-03-10T13:00:00+01:00"
    assert out["headlines"][0]["source"] == "Riverbank Gazette"
    assert out["headlines"][0]["source_id"] == RIVER
    assert out["headlines"][0]["link"] == LINK_A
    assert all("body" not in h and "description" not in h for h in out["headlines"])
    assert "The long body" not in str(out)
    assert transport.calls[0][0] == RIVER_URL
    assert transport.calls[0][2] == MAX_BYTES


def test_atom_headlines():
    transport = FakeTransport({NERIVA_URL: atom_feed(atom_entry(TITLE_C, LINK_C))})
    out = client(transport).news_headlines([NERIVA], timezone=ZONE)
    assert out["available"] is True
    assert out["headlines"][0]["title"] == TITLE_C
    assert out["headlines"][0]["time"] == "2027-03-10T14:00:00+01:00"
    assert out["headlines"][0]["link"] == LINK_C
    assert "The long body" not in str(out)


def test_missing_dates_are_kept_but_not_invented():
    transport = FakeTransport({RIVER_URL: rss_feed(rss_item(TITLE_A, LINK_A, pub=None))})
    out = client(transport).news_headlines([RIVER], timezone=ZONE)
    assert out["available"] is True
    assert out["headlines"][0]["title"] == TITLE_A
    assert out["headlines"][0]["time"] is None
    assert "2027" not in str(out["headlines"][0]["title"])


def test_since_skips_older_and_undated_items():
    transport = FakeTransport(
        {
            RIVER_URL: rss_feed(
                rss_item(TITLE_A, LINK_A, "Wed, 10 Mar 2027 14:00:00 +0100"),
                rss_item(TITLE_B, LINK_B, "Tue, 09 Mar 2027 14:00:00 +0100"),
                rss_item(
                    "No date on this one", "https://riverbank.example.invalid/undated", pub=None
                ),
            )
        }
    )
    out = client(transport).news_headlines(
        [RIVER], since="2027-03-10T00:00:00+01:00", timezone=ZONE
    )
    assert [h["title"] for h in out["headlines"]] == [TITLE_A]


def test_duplicates_by_link_and_by_title_are_dropped():
    transport = FakeTransport(
        {
            RIVER_URL: rss_feed(
                rss_item(TITLE_A, LINK_A),
                rss_item("Another wording", LINK_A + "#section"),
                rss_item(TITLE_A, "https://riverbank.example.invalid/copy"),
            )
        }
    )
    # Same link with a fragment, and the same title on another link.
    out = client(transport).news_headlines([RIVER])
    titles = [h["title"] for h in out["headlines"]]
    links = [h["link"] for h in out["headlines"]]
    assert titles.count(TITLE_A) == 1
    assert LINK_A in links
    # Same link (with a fragment) and the same title on another link are both dropped.
    assert len(out["headlines"]) == 1


def test_utf8_declared_as_latin1_is_still_read():
    # Bytes are UTF-8 (Cyrillic title) but the declaration says ISO-8859-1.
    inner = (
        '<rss version="2.0"><channel><title>x</title>'
        f"<item><title>{TITLE_C}</title><link>{LINK_C}</link>"
        "<pubDate>Wed, 10 Mar 2027 14:00:00 +0100</pubDate></item>"
        "</channel></rss>"
    ).encode()
    raw = b'<?xml version="1.0" encoding="ISO-8859-1"?>\n' + inner
    assert parse_feed(raw) is not None
    transport = FakeTransport({NERIVA_URL: raw})
    out = client(transport).news_headlines([NERIVA])
    assert out["headlines"][0]["title"] == TITLE_C


def test_cp1252_feed_without_a_usable_declaration():
    title = "Valtoma: caf\u00e9 closed"
    item = (
        f"<item><title>{title}</title>"
        f"<link>https://valtoma.example.invalid/cafe</link>"
        "<pubDate>Wed, 10 Mar 2027 14:00:00 +0100</pubDate></item>"
    )
    raw = (
        '<?xml version="1.0" encoding="windows-1252"?>'
        f"<rss version='2.0'><channel><title>x</title>{item}</channel></rss>"
    ).encode("cp1252")
    transport = FakeTransport({RIVER_URL: raw})
    out = client(transport).news_headlines([RIVER])
    assert out["headlines"][0]["title"] == title


def test_invalid_bytes_do_not_crash_and_do_not_invent_a_title():
    raw = b"<?xml version='1.0'?><rss><channel>" + b"\xff\xfe" + b"</channel></rss>"
    parsed = parse_feed(raw)
    # Either unreadable or without a usable item — never a made-up title.
    if parsed:
        assert all(e.title for e in parsed)
    transport = FakeTransport({RIVER_URL: raw})
    out = client(transport).news_headlines([RIVER])
    assert out["available"] is False or out["headlines"] == []
    if out["available"] is False:
        assert out["reason"] in {"bad_response", "no_network"}
        assert "message" in out


def test_limit_caps_at_twenty_and_rejects_more():
    items = [
        rss_item(
            f"Story {i}",
            f"https://riverbank.example.invalid/s/{i}",
            "Wed, 10 Mar 2027 14:00:00 +0100",
        )
        for i in range(25)
    ]
    transport = FakeTransport({RIVER_URL: rss_feed(*items)})
    out = client(transport).news_headlines([RIVER], limit=20)
    assert len(out["headlines"]) == 20
    with pytest.raises(NewsError, match="1 to 20"):
        client(transport).news_headlines([RIVER], limit=21)
    with pytest.raises(NewsError, match="1 to 20"):
        client(transport).news_headlines([RIVER], limit=0)


def test_unknown_source_id_is_rejected_and_its_url_is_not_fetched():
    transport = FakeTransport(default=b"")
    with pytest.raises(NewsError, match="unknown source"):
        client(transport).news_headlines(["not-in-the-catalog"])
    assert transport.calls == []


def test_a_foreign_host_is_rejected_even_if_the_transport_would_answer():
    with pytest.raises(TransportError, match="not allowed") as caught:
        check_url(
            "https://evil.example.invalid/feed.xml",
            allowed_hosts={"feeds.example.invalid"},
        )
    assert caught.value.reason == "forbidden_host"
    with pytest.raises(TransportError):
        check_url("http://feeds.example.invalid/riverbank.xml")
    with pytest.raises(TransportError):
        check_url("https://feeds.example.invalid:8443/riverbank.xml")


def test_only_catalog_urls_are_requested():
    transport = FakeTransport(
        {
            RIVER_URL: rss_feed(rss_item(TITLE_A, LINK_A)),
            NERIVA_URL: atom_feed(atom_entry(TITLE_C, LINK_C)),
        }
    )
    client(transport).news_headlines([RIVER, NERIVA])
    assert {url for url, _t, _m in transport.calls} == {RIVER_URL, NERIVA_URL}


def test_no_network_is_honest_and_invents_nothing():
    transport = FakeTransport(errors={RIVER_URL: TransportError("no_network", "down")})
    out = client(transport).news_headlines([RIVER])
    assert out == unavailable(
        "no_network", unavailable_sources=[{"source_id": RIVER, "reason": "no_network"}]
    )
    assert "title" not in out
    assert "headlines" not in out or out.get("headlines") in (None, [])


def test_no_permission_does_not_call_the_transport():
    transport = FakeTransport({RIVER_URL: rss_feed(rss_item(TITLE_A, LINK_A))})
    out = client(transport, network_allowed=False).news_headlines([RIVER])
    assert out["available"] is False
    assert out["reason"] == "no_permission"
    assert transport.calls == []


def test_oversized_feed_is_rejected():
    assert MAX_BYTES == 512 * 1024
    with pytest.raises(TransportError) as caught:
        read_limited(BytesIO(b"y" * (512 * 1024 + 1)).read, 512 * 1024)
    assert caught.value.reason == "oversize"
    # The client caps a larger requested limit at 512 KiB.
    c = client(FakeTransport())
    assert c.max_bytes == 512 * 1024
    big = Client(FakeTransport(), sources=c.sources, max_bytes=10 * 1024 * 1024)
    assert big.max_bytes == 512 * 1024
    transport = FakeTransport(errors={RIVER_URL: TransportError("oversize", "too big")})
    out = client(transport).news_headlines([RIVER])
    assert out["available"] is False
    assert out["reason"] == "oversize"


def test_doctype_and_entity_feeds_are_refused():
    doctype = (
        b'<?xml version="1.0"?><!DOCTYPE rss [<!ENTITY x "yy">]><rss><channel></channel></rss>'
    )
    assert _UNSAFE.search(b"<!DOCTYPE rss>")
    assert _UNSAFE.search(b'<!ENTITY x "yy">')
    assert parse_feed(doctype) is None
    transport = FakeTransport({RIVER_URL: doctype})
    out = client(transport).news_headlines([RIVER])
    assert out["available"] is False
    assert out["reason"] == "bad_response"


def test_garbage_is_not_a_headline():
    transport = FakeTransport({RIVER_URL: b"not xml at all {{{"})
    out = client(transport).news_headlines([RIVER])
    assert out["available"] is False
    assert out["reason"] == "bad_response"


def test_javascript_and_ftp_links_are_dropped():
    raw = rss_feed(
        "<item><title>Click</title><link>javascript:alert(1)</link>"
        "<pubDate>Wed, 10 Mar 2027 14:00:00 +0100</pubDate></item>",
        "<item><title>File</title><link>ftp://feeds.example.invalid/item</link>"
        "<pubDate>Wed, 10 Mar 2027 14:00:00 +0100</pubDate></item>",
    )
    assert parse_feed(raw) == []
    transport = FakeTransport({RIVER_URL: raw})
    out = client(transport).news_headlines([RIVER])
    assert out["available"] is True
    assert out["headlines"] == []


def test_news_sources_filters_and_omits_urls():
    out = Client(FakeTransport(), sources=builtin_sources()).news_sources(language="uk")
    assert out["available"] is True
    assert len(out["sources"]) == 1
    assert out["sources"][0]["id"] == NERIVA
    assert "url" not in out["sources"][0]
    empty = Client(FakeTransport(), sources=builtin_sources()).news_sources(
        language="uk", country="ES"
    )
    assert empty == {"available": True, "sources": []}


def test_bad_timezone_and_since_are_argument_errors():
    transport = FakeTransport({RIVER_URL: rss_feed(rss_item(TITLE_A, LINK_A))})
    with pytest.raises(NewsError, match="time zone"):
        client(transport).news_headlines([RIVER], timezone="Not/AZone")
    with pytest.raises(NewsError, match="ISO"):
        client(transport).news_headlines([RIVER], since="next Tuesday")
    assert transport.calls == []


def test_one_failed_source_does_not_drop_the_other():
    transport = FakeTransport(
        bodies={RIVER_URL: rss_feed(rss_item(TITLE_A, LINK_A))},
        errors={NERIVA_URL: TransportError("timeout", "slow")},
    )
    out = client(transport).news_headlines([RIVER, NERIVA], timezone=ZONE)
    assert out["available"] is True
    assert [h["title"] for h in out["headlines"]] == [TITLE_A]
    assert out["unavailable"] == [{"source_id": NERIVA, "reason": "timeout"}]


def test_urllib_transport_checks_the_url_before_opening():
    # Never opens: the host is not allowed, so this is not a network call.
    with pytest.raises(TransportError) as caught:
        UrllibTransport().get("http://example.com/feed.xml", timeout=1, max_bytes=100)
    assert caught.value.reason == "forbidden_host"


def test_empty_catalog_source_list_is_an_error():
    with pytest.raises(NewsError, match="source_ids"):
        client(FakeTransport()).news_headlines([])


def test_default_limit_is_twenty():
    assert MAX_LIMIT == 20


def test_unavailable_helper_has_no_headlines():
    row = unavailable("no_network")
    assert row["available"] is False
    assert row["message"] == "No news data."
    assert "headlines" not in row


def test_builtin_client_uses_invented_catalog():
    c = Client(FakeTransport(), sources=builtin_sources())
    ids = set(c.by_id())
    assert RIVER in ids and NERIVA in ids
    for source in c.sources:
        assert isinstance(source, Source)
        assert source.verified is False


def test_times_across_the_date_line():
    # 2027-03-10 23:00 UTC is already the 11th in Alofi (UTC-11).
    transport = FakeTransport(
        {RIVER_URL: rss_feed(rss_item(TITLE_A, LINK_A, "Wed, 10 Mar 2027 23:00:00 +0000"))}
    )
    out = client(transport).news_headlines([RIVER], timezone="Pacific/Niue")
    assert out["headlines"][0]["time"] == "2027-03-10T12:00:00-11:00"
    kyiv = client(transport).news_headlines([RIVER], timezone="Europe/Kyiv")
    assert datetime.fromisoformat(kyiv["headlines"][0]["time"]).tzinfo is not None
    assert kyiv["headlines"][0]["time"].startswith("2027-03-11T")
