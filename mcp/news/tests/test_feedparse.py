# SPDX-License-Identifier: Apache-2.0
"""Safe RSS/Atom parsing: ordinary feeds are read, hostile ones are refused."""

from __future__ import annotations

import ast
import random
import time
from datetime import UTC, datetime
from pathlib import Path

from vilna_mcp_news.feedparse import (
    MAX_DEPTH,
    MAX_DOCUMENT_BYTES,
    MAX_ELEMENT_BYTES,
    MAX_TITLE,
    ParsedFeed,
    ParseFailure,
    parse,
    parse_feed,
    reason_message,
)

# Invented publication and invented timestamps. Not a real newspaper.
RSS = """\
<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Neriva Daily</title>
    <item>
      <title>River festival opens in Neriva</title>
      <link>https://feeds.neriva.example/stories/1</link>
      <pubDate>Wed, 10 Mar 2027 09:30:00 +0100</pubDate>
      <description>Body text must not be returned.</description>
    </item>
    <item>
      <title>Market square is closed tomorrow</title>
      <link>https://feeds.neriva.example/stories/2</link>
    </item>
  </channel>
</rss>
"""

ATOM = """\
<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Mira Chronicle</title>
  <entry>
    <title>Bridge lights return at dusk</title>
    <link rel="alternate" href="https://news.mira.example/entries/7"/>
    <link rel="self" href="https://news.mira.example/entries/7/atom"/>
    <published>2027-03-10T09:30:00+01:00</published>
    <content type="text">Body text must not be returned.</content>
  </entry>
</feed>
"""

MODULE = Path(__file__).resolve().parents[1] / "src" / "vilna_mcp_news" / "feedparse.py"
FUZZ_SEED = 20261205
FUZZ_COUNT = 5000

# Tiny fragments used only as fuzz insertions (the parser must refuse or
# ignore them, and must not raise).
_FUZZ_BITS = (
    b"<!DOCTYPE",
    b"<!ENTITY",
    b"<!entity a 'x'>",
    b"<xi:include href='https://example.invalid/x'/>",
    b"http://www.w3.org/2001/XInclude",
    b"javascript:ignored",
    b"data:text/plain,hi",
    b"\x00",
    b"&amp;",
    b"&#x202E;",
    b"<" * 20,
    b"&" * 20,
    "\u202e".encode(),
    b"A" * 256,
)


def _fail(raw: bytes | str) -> ParseFailure:
    result = parse(raw)
    assert isinstance(result, ParseFailure), result
    return result


def _ok(raw: bytes | str) -> ParsedFeed:
    result = parse(raw)
    assert isinstance(result, ParsedFeed), result
    return result


def _rss_item(title: str, link: str | None, extra: str = "") -> str:
    link_el = f"<link>{link}</link>" if link is not None else ""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<rss version='2.0'><channel><title>Neriva Daily</title>"
        f"<item><title>{title}</title>{link_el}{extra}</item>"
        "</channel></rss>"
    )


def _nested_feed(depth: int) -> str:
    """An Atom document whose deepest element is at ``depth`` (root is 1)."""
    open_tags = ["<feed xmlns='http://www.w3.org/2005/Atom'>"]
    close_tags = ["</feed>"]
    for i in range(depth - 1):
        open_tags.append(f"<n{i}>")
        close_tags.append(f"</n{i}>")
    close_tags.reverse()
    return "".join(open_tags + close_tags)


# --- ordinary feeds ----------------------------------------------------------


def test_rss_two_items_invented_dates() -> None:
    feed = _ok(RSS)
    assert feed.kind == "rss"
    assert feed.title == "Neriva Daily"
    assert len(feed.entries) == 2
    first, second = feed.entries
    assert first.title == "River festival opens in Neriva"
    assert first.link == "https://feeds.neriva.example/stories/1"
    assert first.published == datetime(2027, 3, 10, 8, 30, tzinfo=UTC)
    assert second.title == "Market square is closed tomorrow"
    assert second.published is None
    assert "Body text" not in first.title


def test_atom_namespace_and_alternate_link() -> None:
    feed = _ok(ATOM)
    assert feed.kind == "atom"
    assert feed.title == "Mira Chronicle"
    assert len(feed.entries) == 1
    entry = feed.entries[0]
    assert entry.title == "Bridge lights return at dusk"
    assert entry.link == "https://news.mira.example/entries/7"
    assert entry.published == datetime(2027, 3, 10, 8, 30, tzinfo=UTC)


def test_parse_feed_wrapper() -> None:
    assert parse_feed(RSS) is not None
    assert parse_feed("<<<") is None


def test_parse_feed_none_on_refusal() -> None:
    assert parse_feed("<!DOCTYPE feed><feed/>") is None


def test_channel_as_root() -> None:
    raw = (
        "<channel><title>Neriva Daily</title>"
        "<item><title>Only one</title>"
        "<link>https://feeds.neriva.example/stories/3</link></item>"
        "</channel>"
    )
    feed = _ok(raw)
    assert feed.kind == "rss"
    assert feed.entries[0].title == "Only one"


def test_cdata_title() -> None:
    raw = _rss_item(
        "<![CDATA[Town hall & market]]>",
        "https://feeds.neriva.example/stories/4",
    )
    assert _ok(raw).entries[0].title == "Town hall & market"


def test_predefined_entities_in_title() -> None:
    raw = _rss_item(
        "Taxes &amp; &lt;rates&gt;",
        "https://feeds.neriva.example/stories/5",
    )
    assert _ok(raw).entries[0].title == "Taxes & <rates>"


def test_ukrainian_title_kept() -> None:
    raw = _rss_item(
        "Річкове свято в Неріві",
        "https://feeds.neriva.example/stories/uk",
    )
    assert _ok(raw).entries[0].title == "Річкове свято в Неріві"


def test_latin1_declaration() -> None:
    # Invented word with a non-ASCII Latin letter; the body is not UTF-8.
    title = "Café in Neriva"
    body = _rss_item(title, "https://feeds.neriva.example/stories/6")
    body = body.replace("UTF-8", "ISO-8859-1")
    raw = body.encode("iso-8859-1")
    assert _ok(raw).entries[0].title == title


def test_utf16_with_bom() -> None:
    raw = ATOM.encode("utf-16")
    feed = _ok(raw)
    assert feed.title == "Mira Chronicle"
    assert feed.entries[0].title.startswith("Bridge lights")


def test_guid_permalink_used_when_link_missing() -> None:
    raw = (
        "<rss><channel><title>Neriva Daily</title><item>"
        "<title>From guid</title>"
        "<guid>https://feeds.neriva.example/stories/8</guid>"
        "</item></channel></rss>"
    )
    assert _ok(raw).entries[0].link == "https://feeds.neriva.example/stories/8"


def test_guid_not_permalink_is_not_a_link() -> None:
    raw = (
        "<rss><channel><title>Neriva Daily</title><item>"
        "<title>No link</title>"
        "<guid isPermaLink='false'>https://feeds.neriva.example/stories/9</guid>"
        "</item></channel></rss>"
    )
    assert _ok(raw).entries == ()


def test_item_without_title_skipped() -> None:
    raw = (
        "<rss><channel><title>Neriva Daily</title><item>"
        "<link>https://feeds.neriva.example/stories/10</link>"
        "</item></channel></rss>"
    )
    assert _ok(raw).entries == ()


def test_whitespace_only_title_skipped() -> None:
    raw = _rss_item("   \t  ", "https://feeds.neriva.example/stories/11")
    assert _ok(raw).entries == ()


def test_empty_feed_is_still_a_feed() -> None:
    feed = _ok("<rss><channel><title>Neriva Daily</title></channel></rss>")
    assert feed.entries == ()
    assert feed.title == "Neriva Daily"


def test_atom_falls_back_to_updated() -> None:
    raw = """\
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Mira Chronicle</title>
  <entry>
    <title>Later note</title>
    <link href="https://news.mira.example/entries/8"/>
    <updated>2027-03-11T12:00:00Z</updated>
  </entry>
</feed>
"""
    assert _ok(raw).entries[0].published == datetime(2027, 3, 11, 12, 0, tzinfo=UTC)


# --- refusals: DTD, entities, includes, depth, size --------------------------


def test_doctype_is_refused() -> None:
    raw = '<?xml version="1.0"?><!DOCTYPE feed><feed xmlns="http://www.w3.org/2005/Atom"/>'
    assert _fail(raw).reason == "dtd"


def test_doctype_system_id_is_refused() -> None:
    raw = (
        '<?xml version="1.0"?>'
        '<!DOCTYPE feed SYSTEM "https://example.invalid/not-fetched.dtd">'
        '<feed xmlns="http://www.w3.org/2005/Atom"/>'
    )
    assert _fail(raw).reason == "dtd"


def test_entity_declaration_is_refused() -> None:
    raw = """\
<?xml version="1.0"?>
<!DOCTYPE feed [
  <!ENTITY filler "aaaa">
]>
<feed xmlns="http://www.w3.org/2005/Atom"><title>&filler;</title></feed>
"""
    assert _fail(raw).reason in {"dtd", "entity"}


def test_expanding_entities_are_refused() -> None:
    # A compact declaration of nested entities is enough: the document is
    # refused at the declaration, so the text is never expanded.
    raw = """\
<?xml version="1.0"?>
<!DOCTYPE feed [
  <!ENTITY a "aa">
  <!ENTITY b "&a;&a;">
  <!ENTITY c "&b;&b;">
]>
<feed xmlns="http://www.w3.org/2005/Atom"><title>&c;</title></feed>
"""
    started = time.monotonic()
    failure = _fail(raw)
    elapsed = time.monotonic() - started
    assert failure.reason in {"dtd", "entity"}
    assert elapsed < 1.0


def test_external_entity_declaration_is_refused() -> None:
    raw = """\
<?xml version="1.0"?>
<!DOCTYPE feed [
  <!ENTITY filler SYSTEM "https://example.invalid/not-fetched">
]>
<feed xmlns="http://www.w3.org/2005/Atom"><title>Neriva Daily</title></feed>
"""
    assert _fail(raw).reason in {"dtd", "entity"}


def test_xinclude_element_is_refused() -> None:
    raw = """\
<feed xmlns="http://www.w3.org/2005/Atom"
      xmlns:xi="http://www.w3.org/2001/XInclude">
  <title>Neriva Daily</title>
  <xi:include href="https://example.invalid/not-fetched"/>
</feed>
"""
    assert _fail(raw).reason == "xinclude"


def test_xinclude_default_namespace_is_refused() -> None:
    raw = """\
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Neriva Daily</title>
  <include xmlns="http://www.w3.org/2001/XInclude"
           href="https://example.invalid/not-fetched"/>
</feed>
"""
    assert _fail(raw).reason == "xinclude"


def test_depth_limits_match_the_brief() -> None:
    assert MAX_DEPTH == 50
    assert MAX_ELEMENT_BYTES == 1 * 1024 * 1024
    assert MAX_DOCUMENT_BYTES == 2 * 1024 * 1024


def test_depth_50_is_accepted() -> None:
    result = parse(_nested_feed(50))
    assert isinstance(result, ParsedFeed)
    assert result.kind == "atom"


def test_depth_51_is_refused() -> None:
    assert _fail(_nested_feed(51)).reason == "too_deep"


def test_element_of_exactly_one_mib_is_accepted() -> None:
    text = "a" * (1 * 1024 * 1024)
    raw = f"<feed xmlns='http://www.w3.org/2005/Atom'><blob>{text}</blob></feed>"
    result = parse(raw)
    assert isinstance(result, ParsedFeed)


def test_element_larger_than_one_mib_is_refused() -> None:
    text = "a" * (1 * 1024 * 1024 + 1)
    raw = f"<feed xmlns='http://www.w3.org/2005/Atom'><blob>{text}</blob></feed>"
    assert _fail(raw).reason == "too_large"


def test_attribute_larger_than_one_mib_is_refused() -> None:
    raw = f"<feed xmlns='http://www.w3.org/2005/Atom' note='{'n' * (1 * 1024 * 1024 + 1)}'/>"
    assert _fail(raw).reason == "too_large"


def test_document_larger_than_cap_is_refused() -> None:
    raw = b"<feed>" + b"a" * (2 * 1024 * 1024 + 1) + b"</feed>"
    assert _fail(raw).reason == "too_large"


def test_empty_input_is_refused() -> None:
    assert _fail(b"").reason == "empty"
    assert _fail("   ").reason == "empty"


def test_malformed_markup_is_refused() -> None:
    assert _fail("<rss><channel><item></rss>").reason == "malformed"
    assert _fail(b"\x00\x01\x02not-xml").reason in {"malformed", "empty"}


def test_html_document_is_not_a_feed() -> None:
    raw = "<html><head><title>Neriva Daily</title></head><body>Hi</body></html>"
    assert _fail(raw).reason == "not_a_feed"


def test_parse_accepts_str_and_bytes() -> None:
    assert _ok(RSS).title == _ok(RSS.encode()).title


# --- links -------------------------------------------------------------------


def test_https_and_http_links_are_kept() -> None:
    raw = (
        "<rss><channel><title>Neriva Daily</title>"
        "<item><title>Secure</title>"
        "<link>https://feeds.neriva.example/stories/12</link></item>"
        "<item><title>Plain</title>"
        "<link>http://feeds.neriva.example/stories/13</link></item>"
        "<item><title>Upper</title>"
        "<link>HTTP://feeds.neriva.example/stories/14</link></item>"
        "</channel></rss>"
    )
    links = [entry.link for entry in _ok(raw).entries]
    assert links == [
        "https://feeds.neriva.example/stories/12",
        "http://feeds.neriva.example/stories/13",
        "HTTP://feeds.neriva.example/stories/14",
    ]


def test_unusual_link_schemes_are_dropped() -> None:
    schemes = (
        "javascript:ignored",
        "data:text/plain,hello",
        "file://invented.invalid/feed",
        "ftp://feeds.neriva.example/rss",
        "mailto:desk-at-neriva.example",
        "about:blank",
        "//feeds.neriva.example/stories/15",
        "/stories/15",
    )
    items = []
    for i, href in enumerate(schemes):
        items.append(f"<item><title>Odd {i}</title><link>{href}</link></item>")
    raw = "<rss><channel><title>Neriva Daily</title>" + "".join(items) + "</channel></rss>"
    assert _ok(raw).entries == ()


def test_link_without_host_is_dropped() -> None:
    raw = _rss_item("No host", "https:///stories/23")
    assert _ok(raw).entries == ()
    raw = _rss_item("Empty host", "http://")
    assert _ok(raw).entries == ()


def test_credentials_in_link_are_dropped() -> None:
    raw = _rss_item(
        "Hidden user",
        "https://name:word@feeds.neriva.example/stories/16",
    )
    assert _ok(raw).entries == ()


def test_feed_with_only_bad_links_has_no_entries() -> None:
    raw = _rss_item("Odd", "javascript:ignored")
    feed = _ok(raw)
    assert feed.title == "Neriva Daily"
    assert feed.entries == ()


# --- titles: controls, bidi, length ------------------------------------------


def test_bidi_marks_stripped_from_title() -> None:
    # Letters stay in storage order; only the marks are removed.
    raw = _rss_item(
        "Neriva \u202edaily\u202c news",
        "https://feeds.neriva.example/stories/17",
    )
    assert _ok(raw).entries[0].title == "Neriva daily news"


def test_bidi_isolates_and_marks_stripped() -> None:
    marks = "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
    raw = _rss_item(
        f"Left{marks}Right",
        "https://feeds.neriva.example/stories/18",
    )
    assert _ok(raw).entries[0].title == "LeftRight"


def test_numeric_bidi_reference_stripped() -> None:
    raw = _rss_item(
        "Neriva &#x202E;daily",
        "https://feeds.neriva.example/stories/19",
    )
    assert _ok(raw).entries[0].title == "Neriva daily"


def test_control_characters_stripped_from_title() -> None:
    raw = _rss_item(
        "Neriva\x01\x07\x1b\x7f\x9bDaily",
        "https://feeds.neriva.example/stories/20",
    )
    assert _ok(raw).entries[0].title == "NerivaDaily"


def test_tab_and_newline_become_spaces() -> None:
    raw = _rss_item(
        "Neriva\tDaily\nNews",
        "https://feeds.neriva.example/stories/21",
    )
    assert _ok(raw).entries[0].title == "Neriva Daily News"


def test_feed_title_is_also_cleaned() -> None:
    raw = "<rss><channel><title>Neriva\u202e Daily\x01</title></channel></rss>"
    assert _ok(raw).title == "Neriva Daily"


def test_very_long_title_is_truncated() -> None:
    title = "Neriva " + ("A" * 2000)
    raw = _rss_item(title, "https://feeds.neriva.example/stories/22")
    got = _ok(raw).entries[0].title
    assert len(got) == MAX_TITLE
    assert got.startswith("Neriva A")


# --- messages, flags, no network ---------------------------------------------


def test_reason_messages_are_english_keys() -> None:
    reasons = (
        "dtd",
        "entity",
        "xinclude",
        "too_deep",
        "too_large",
        "malformed",
        "not_a_feed",
        "empty",
    )
    for reason in reasons:
        text = reason_message(reason)
        assert text[0].isupper()
        assert text.endswith(".")
        assert text.isascii()
    assert reason_message("no-such").endswith(".")
    failure = ParseFailure("dtd")
    assert failure.message == reason_message("dtd")
    assert "document type" in failure.message


def test_unknown_reason_uses_generic_message() -> None:
    assert reason_message("mystery") == reason_message("malformed")


def test_module_has_no_network_or_extra_parser_imports() -> None:
    tree = ast.parse(MODULE.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module.split(".")[0])
            names.add(node.module)
    forbidden = {
        "defusedxml",
        "lxml",
        "requests",
        "http",
        "http.client",
        "urllib.request",
        "urllib.error",
        "socket",
        "ssl",
        "aiohttp",
    }
    assert names.isdisjoint(forbidden)
    # urllib.parse is used only to inspect a link, not to fetch it.
    assert "urllib.parse" in names or "urllib" in names


def test_parse_does_not_raise_on_odd_values() -> None:
    for raw in (None, 0, 1.5, object(), b"\xff\xfe", "<", "&", "\x00"):
        result = parse(raw)  # type: ignore[arg-type]
        assert isinstance(result, (ParsedFeed, ParseFailure))


# --- fuzz --------------------------------------------------------------------


def _mutate(data: bytes, rng: random.Random) -> bytes:
    if not data:
        data = b"<feed/>"
    kind = rng.randrange(8)
    if kind == 0:
        idx = rng.randrange(len(data))
        return data[:idx] + bytes([rng.randrange(256)]) + data[idx + 1 :]
    if kind == 1:
        start = rng.randrange(len(data))
        end = start + rng.randrange(1, 8)
        return data[:start] + data[end:]
    if kind == 2:
        idx = rng.randrange(len(data) + 1)
        blob = bytes(rng.randrange(256) for _ in range(rng.randrange(1, 24)))
        return data[:idx] + blob + data[idx:]
    if kind == 3:
        idx = rng.randrange(len(data) + 1)
        return data[:idx] + rng.choice(_FUZZ_BITS) + data[idx:]
    if kind == 4:
        cut = rng.randrange(len(data) + 1)
        return data[:cut]
    if kind == 5:
        start = rng.randrange(len(data))
        end = start + rng.randrange(0, 16)
        return data + data[start:end]
    if kind == 6:
        # A slightly longer, still bounded, random run of letters.
        idx = rng.randrange(len(data) + 1)
        return data[:idx] + b"Z" * rng.randrange(32, 400) + data[idx:]
    idx = rng.randrange(len(data) + 1)
    return data[:idx] + rng.choice((b"\x00", b"\xff", b"\x1b", b"&#0;")) + data[idx:]


def test_fuzz_5000_mutations_do_not_raise() -> None:
    bases = [
        RSS.encode(),
        ATOM.encode(),
        b"<rss><channel/></rss>",
        b"<feed xmlns='http://www.w3.org/2005/Atom'/>",
        b"<",
        b"",
        b"not xml at all",
        ATOM.encode("utf-16"),
        b"<!DOCTYPE feed><feed/>",
        "Neriva \u202e".encode() + b"<rss/>",
    ]
    rng = random.Random(FUZZ_SEED)
    for i in range(FUZZ_COUNT):
        raw = _mutate(rng.choice(bases), rng)
        try:
            result = parse(raw)
        except Exception as exc:  # pragma: no cover - the point of the test
            raise AssertionError(f"mutation {i} raised {exc!r}") from exc
        assert isinstance(result, (ParsedFeed, ParseFailure))


# --- comment false-positive (conservative) -----------------------------------


def test_doctype_word_in_a_comment_is_refused() -> None:
    # Defence in depth: the text scan does not try to skip comments.
    raw = (
        "<feed xmlns='http://www.w3.org/2005/Atom'>"
        "<!-- <!DOCTYPE feed> -->"
        "<title>Neriva Daily</title></feed>"
    )
    assert _fail(raw).reason == "dtd"
