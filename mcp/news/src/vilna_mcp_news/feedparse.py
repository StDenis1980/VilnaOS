# SPDX-License-Identifier: Apache-2.0
"""Safe RSS 2.0 and Atom parsing (D133).

stdlib only: no defusedxml, and no network. A document is refused when it
carries a DTD, an entity declaration, an XInclude, markup nested more than
50 elements, or an element larger than 1 MiB. Links that are not http(s)
are dropped. Bidirectional and control characters are stripped from titles.
"""

from __future__ import annotations

import re
import xml.parsers.expat as expat
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

# Nesting deeper than this is refused.
MAX_DEPTH = 50
# An element's own text and attributes may not exceed this many UTF-8 bytes.
MAX_ELEMENT_BYTES = 1 * 1024 * 1024
# Whole document cap (input bytes, and UTF-8 after decode). Larger than one
# element so a 1 MiB field still fits with a little markup around it.
MAX_DOCUMENT_BYTES = 2 * 1024 * 1024
MAX_TITLE = 500
MAX_LINK = 2048

XINCLUDE_NS = "http://www.w3.org/2001/XInclude"
# Bidirectional controls (ALM, LRM/RLM, embeddings, isolates).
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

_UNSAFE_MARKUP = re.compile(r"<!DOCTYPE|<!ENTITY", re.IGNORECASE)
_XINCLUDE_MARK = re.compile(re.escape(XINCLUDE_NS), re.IGNORECASE)
_XML_DECL = re.compile(
    r"\A\s*<\?xml\s+[^>]*encoding\s*=\s*['\"]([A-Za-z0-9._-]+)['\"]",
    re.IGNORECASE,
)
_XML_DECL_BYTES = re.compile(
    rb"\A\s*<\?xml\s+[^>]*encoding\s*=\s*['\"]([A-Za-z0-9._-]+)['\"]",
    re.IGNORECASE,
)
_XML_DECL_STRIP = re.compile(r"\A\s*<\?xml\b[^?]*\?>", re.IGNORECASE)

# English gettext keys for a refusal shown to a person.
_REASON_TEXT = {
    "dtd": "This feed was refused because it contains a document type declaration.",
    "entity": "This feed was refused because it contains an entity declaration.",
    "xinclude": "This feed was refused because it contains an external include.",
    "too_deep": "This feed was refused because its markup is nested too deeply.",
    "too_large": "This feed was refused because an element is too large.",
    "malformed": "This feed could not be read.",
    "not_a_feed": "This document is not a news feed.",
    "empty": "This feed has no content.",
}


class _Refused(Exception):
    """Internal: stop parsing and report a stable reason code."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


@dataclass(frozen=True)
class Entry:
    """One headline. The title is cleaned; the link is http or https."""

    title: str
    link: str
    published: datetime | None = None


@dataclass(frozen=True)
class ParsedFeed:
    """A usable RSS or Atom document (``kind`` is ``rss`` or ``atom``)."""

    kind: str
    title: str
    entries: tuple[Entry, ...]


@dataclass(frozen=True)
class ParseFailure:
    """The document was refused or could not be read. ``reason`` is a code."""

    reason: str

    @property
    def message(self) -> str:
        return reason_message(self.reason)


@dataclass
class _Node:
    local: str
    ns: str
    attrs: dict[str, str]
    parts: list[str]
    children: list[_Node]

    def text(self) -> str:
        chunks = [*self.parts]
        for child in self.children:
            chunks.append(child.text())
        return "".join(chunks)

    def direct_text(self) -> str:
        return "".join(self.parts)


def reason_message(reason: str) -> str:
    """English gettext key for a refusal (or a generic message)."""
    return _REASON_TEXT.get(reason, _REASON_TEXT["malformed"])


def _split_name(name: str) -> tuple[str, str]:
    if " " in name:
        uri, local = name.split(" ", 1)
        return uri, local
    return "", name


def _attr(attrs: dict[str, str], name: str) -> str:
    if name in attrs:
        return attrs[name]
    suffix = " " + name
    for key, value in attrs.items():
        if key.endswith(suffix):
            return value
    return ""


# Invisible format characters (D300): zero-width space/joiners, word joiner
# and invisible operators, BOM, soft hyphen, Mongolian vowel separator,
# combining grapheme joiner, interlinear annotation, variation selectors,
# deprecated format controls and Unicode tag characters.
_INVISIBLE_RANGES: tuple[tuple[int, int], ...] = (
    (0x00AD, 0x00AD),
    (0x034F, 0x034F),
    (0x115F, 0x1160),
    (0x17B4, 0x17B5),
    (0x180B, 0x180F),
    (0x200B, 0x200D),
    (0x2060, 0x2064),
    (0x206A, 0x206F),
    (0x3164, 0x3164),
    (0xFE00, 0xFE0F),
    (0xFEFF, 0xFEFF),
    (0xFFA0, 0xFFA0),
    (0xFFF9, 0xFFFB),
    (0xE0000, 0xE007F),
    (0xE0100, 0xE01EF),
)


def _is_invisible(code: int) -> bool:
    return any(low <= code <= high for low, high in _INVISIBLE_RANGES)


def clean_text(value: str, *, max_len: int) -> str:
    """Strip control, C1, bidirectional and invisible characters; collapse whitespace.

    Line breaks, tabs, U+0085, U+2028 and U+2029 become spaces. Letters of any
    script, combining marks and ordinary spaces are kept.
    """
    out: list[str] = []
    for ch in value:
        code = ord(ch)
        if ch in "\t\n\r\x85\u2028\u2029":
            out.append(" ")
            continue
        if code < 32 or code == 0x7F or 0x80 <= code <= 0x9F or code in _BIDI:
            continue
        if 0xD800 <= code <= 0xDFFF or code in {0xFFFE, 0xFFFF} or _is_invisible(code):
            continue
        out.append(ch)
    return " ".join("".join(out).split())[:max_len]


def _clean_text(value: str, *, max_len: int) -> str:
    """Strip bidirectional and control characters; collapse whitespace."""
    return clean_text(value, max_len=max_len)


def _drop_illegal_xml_chars(text: str) -> str:
    """Remove characters that XML 1.0 would reject, so a title can be cleaned."""
    out: list[str] = []
    for ch in text:
        code = ord(ch)
        if ch in "\t\n\r" or (
            code >= 32 and not (0xD800 <= code <= 0xDFFF) and code not in {0xFFFE, 0xFFFF}
        ):
            out.append(ch)
    return "".join(out)


def _http_link(value: str) -> str | None:
    link = _clean_text(value, max_len=MAX_LINK)
    if not link or len(link) > MAX_LINK:
        return None
    parts = urlsplit(link, allow_fragments=True)
    if parts.scheme.lower() not in {"http", "https"}:
        return None
    if parts.username is not None or parts.password is not None:
        return None
    if not (parts.hostname or "").casefold():
        return None
    return link


def parse_datetime(value: str) -> datetime | None:
    """RFC 822 (RSS) or ISO 8601 (Atom). Naive values are treated as UTC."""
    text = value.strip()
    if not text or len(text) > 80:
        return None
    iso = text.replace("Z", "+00:00") if text.endswith("Z") else text
    try:
        dt = datetime.fromisoformat(iso)
    except ValueError:
        try:
            dt = parsedate_to_datetime(text)
        except (TypeError, ValueError, OverflowError):
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    try:
        dt.astimezone(UTC)
    except (OverflowError, ValueError, OSError):
        return None
    return dt


def decode_feed(raw: bytes) -> str | None:
    """Decode a feed body. A wrong declaration falls back to other encodings."""
    if not raw:
        return None
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return raw.decode("utf-16")
        except UnicodeDecodeError:
            pass
    if raw.startswith((b"\x00\x00\xfe\xff", b"\xff\xfe\x00\x00")):
        try:
            return raw.decode("utf-32")
        except UnicodeDecodeError:
            pass
    for enc in ("utf-8-sig", "utf-8"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    declared = ""
    match = _XML_DECL_BYTES.match(raw)
    if match:
        declared = match.group(1).decode("ascii", "replace").strip().lower()
    candidates: list[str] = []
    if declared and declared not in {"utf-8", "utf-8-sig"}:
        candidates.append(declared)
    for enc in ("utf-16", "cp1252", "iso-8859-1"):
        if enc not in candidates:
            candidates.append(enc)
    best: str | None = None
    best_replacements = 10**9
    for enc in candidates:
        try:
            text = raw.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
        replacements = text.count("\ufffd")
        if replacements == 0:
            return text
        if replacements < best_replacements:
            best, best_replacements = text, replacements
    return best


def _looks_unsafe(text: str) -> str | None:
    """Refuse a DTD, an entity declaration, or an XInclude namespace in the text."""
    if _UNSAFE_MARKUP.search(text):
        lowered = text.lower()
        # Prefer the more specific code when both words appear.
        entity_at = lowered.find("<!entity")
        doctype_at = lowered.find("<!doctype")
        if entity_at != -1 and (doctype_at == -1 or entity_at < doctype_at):
            return "entity"
        return "dtd"
    if _XINCLUDE_MARK.search(text):
        return "xinclude"
    return None


class _Tree:
    """Expat handlers that build a small tree or refuse the document."""

    def __init__(self) -> None:
        self.depth = 0
        self.stack: list[_Node] = []
        self.root: _Node | None = None
        self._sizes: list[int] = []

    def start_doctype(
        self, _name: str, _sysid: str | None, _pubid: str | None, _internal: bool
    ) -> None:
        raise _Refused("dtd")

    def entity_decl(
        self,
        _name: str,
        _is_param: int,
        _value: str | None,
        _base: str | None,
        _sysid: str | None,
        _pubid: str | None,
        _notation: str | None,
    ) -> None:
        raise _Refused("entity")

    def unparsed_entity(
        self,
        _name: str,
        _base: str | None,
        _sysid: str | None,
        _pubid: str | None,
        _notation: str | None,
    ) -> None:
        raise _Refused("entity")

    def external_entity(
        self,
        _context: str | None,
        _base: str | None,
        _sysid: str | None,
        _pubid: str | None,
    ) -> bool:
        raise _Refused("entity")

    def start_namespace(self, _prefix: str | None, uri: str) -> None:
        if uri.rstrip("/") == XINCLUDE_NS:
            raise _Refused("xinclude")

    def start(self, name: str, attrs: dict[str, str]) -> None:
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise _Refused("too_deep")
        ns, local = _split_name(name)
        if ns.rstrip("/") == XINCLUDE_NS:
            raise _Refused("xinclude")
        attr_map = {str(k): str(v) for k, v in attrs.items()}
        size = sum(
            len(key.encode("utf-8")) + len(value.encode("utf-8")) for key, value in attr_map.items()
        )
        if size > MAX_ELEMENT_BYTES:
            raise _Refused("too_large")
        node = _Node(local=local, ns=ns, attrs=attr_map, parts=[], children=[])
        if self.stack:
            self.stack[-1].children.append(node)
        else:
            self.root = node
        self.stack.append(node)
        self._sizes.append(size)

    def data(self, text: str) -> None:
        if not self.stack:
            return
        added = len(text.encode("utf-8"))
        self._sizes[-1] += added
        if self._sizes[-1] > MAX_ELEMENT_BYTES:
            raise _Refused("too_large")
        self.stack[-1].parts.append(text)

    def end(self, _name: str) -> None:
        if self.stack:
            self.stack.pop()
        if self._sizes:
            self._sizes.pop()
        if self.depth:
            self.depth -= 1


def _bind(parser: expat.XMLParserType, tree: _Tree) -> None:
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    parser.StartDoctypeDeclHandler = tree.start_doctype
    parser.EntityDeclHandler = tree.entity_decl
    parser.UnparsedEntityDeclHandler = tree.unparsed_entity
    parser.ExternalEntityRefHandler = tree.external_entity
    parser.StartNamespaceDeclHandler = tree.start_namespace
    parser.StartElementHandler = tree.start
    parser.EndElementHandler = tree.end
    parser.CharacterDataHandler = tree.data


def _parse_tree(text: str) -> _Node:
    payload = _XML_DECL_STRIP.sub("", text, count=1).encode("utf-8")
    if len(payload) > MAX_DOCUMENT_BYTES:
        raise _Refused("too_large")
    tree = _Tree()
    parser = expat.ParserCreate(encoding="UTF-8", namespace_separator=" ")
    # Fresh documents only: a previously used parser must not be reused.
    parser.buffer_text = True
    _bind(parser, tree)
    try:
        parser.Parse(payload, True)
    except _Refused:
        raise
    except expat.ExpatError as exc:
        # A DTD or entity that slipped past the text scan is still refused.
        message = str(exc).lower()
        if "doctype" in message or "dtd" in message:
            raise _Refused("dtd") from exc
        if "entity" in message:
            raise _Refused("entity") from exc
        raise _Refused("malformed") from exc
    if tree.root is None:
        raise _Refused("malformed")
    return tree.root


def _child(node: _Node, name: str) -> _Node | None:
    for child in node.children:
        if child.local == name:
            return child
    return None


def _rss_link(item: _Node) -> str | None:
    node = _child(item, "link")
    if node is not None:
        href = _attr(node.attrs, "href").strip() or node.text().strip()
        found = _http_link(href)
        if found:
            return found
    guid = _child(item, "guid")
    if guid is not None and (_attr(guid.attrs, "isPermaLink") or "true").lower() != "false":
        return _http_link(guid.text())
    return None


def _atom_link(entry: _Node) -> str | None:
    first: str | None = None
    for child in entry.children:
        if child.local != "link":
            continue
        href = _http_link(_attr(child.attrs, "href").strip())
        if not href:
            continue
        rel = (_attr(child.attrs, "rel") or "alternate").strip() or "alternate"
        if rel == "alternate":
            return href
        if first is None:
            first = href
    return first


def _rss_time(item: _Node) -> datetime | None:
    for name in ("pubDate", "date"):
        node = _child(item, name)
        if node is not None:
            found = parse_datetime(node.text())
            if found is not None:
                return found
    return None


def _atom_time(entry: _Node) -> datetime | None:
    for name in ("published", "updated"):
        node = _child(entry, name)
        if node is not None:
            found = parse_datetime(node.text())
            if found is not None:
                return found
    return None


def _entry(title: str, link: str | None, published: datetime | None) -> Entry | None:
    cleaned = _clean_text(title, max_len=MAX_TITLE)
    if not cleaned or not link:
        return None
    return Entry(title=cleaned, link=link, published=published)


def _from_rss(channel: _Node) -> tuple[str, tuple[Entry, ...]]:
    title = _clean_text(
        _child(channel, "title").text() if _child(channel, "title") else "", max_len=MAX_TITLE
    )
    out: list[Entry] = []
    for item in channel.children:
        if item.local != "item":
            continue
        found = _entry(
            _child(item, "title").text() if _child(item, "title") else "",
            _rss_link(item),
            _rss_time(item),
        )
        if found is not None:
            out.append(found)
    return title, tuple(out)


def _from_atom(feed: _Node) -> tuple[str, tuple[Entry, ...]]:
    title = _clean_text(
        _child(feed, "title").text() if _child(feed, "title") else "", max_len=MAX_TITLE
    )
    out: list[Entry] = []
    for entry in feed.children:
        if entry.local != "entry":
            continue
        found = _entry(
            _child(entry, "title").text() if _child(entry, "title") else "",
            _atom_link(entry),
            _atom_time(entry),
        )
        if found is not None:
            out.append(found)
    return title, tuple(out)


def _extract(root: _Node) -> ParsedFeed:
    kind = root.local
    if kind == "rss":
        channel = _child(root, "channel")
        if channel is None:
            raise _Refused("not_a_feed")
        title, entries = _from_rss(channel)
        return ParsedFeed(kind="rss", title=title, entries=entries)
    if kind == "channel":
        title, entries = _from_rss(root)
        return ParsedFeed(kind="rss", title=title, entries=entries)
    if kind == "feed":
        title, entries = _from_atom(root)
        return ParsedFeed(kind="atom", title=title, entries=entries)
    raise _Refused("not_a_feed")


def _parse_text(text: str) -> ParsedFeed:
    unsafe = _looks_unsafe(text)
    if unsafe:
        raise _Refused(unsafe)
    root = _parse_tree(text)
    return _extract(root)


def parse(raw: bytes | str) -> ParsedFeed | ParseFailure:
    """Parse ``raw``. A refused or unusable document is a ``ParseFailure``.

    This function does not raise on malformed or hostile input.
    """
    try:
        if isinstance(raw, str):
            text = raw
            if len(text.encode("utf-8")) > MAX_DOCUMENT_BYTES:
                return ParseFailure("too_large")
        else:
            if not raw:
                return ParseFailure("empty")
            if len(raw) > MAX_DOCUMENT_BYTES:
                return ParseFailure("too_large")
            text = decode_feed(raw)
            if text is None:
                return ParseFailure("malformed")
        if not text.strip():
            return ParseFailure("empty")
        text = _drop_illegal_xml_chars(text)
        if not text.strip():
            return ParseFailure("empty")
        return _parse_text(text)
    except _Refused as exc:
        return ParseFailure(exc.reason)
    except MemoryError:
        return ParseFailure("too_large")
    except RecursionError:
        return ParseFailure("too_deep")
    except (OverflowError, ValueError, UnicodeError, OSError):
        return ParseFailure("malformed")
    except Exception:
        return ParseFailure("malformed")


def parse_feed(raw: bytes | str) -> ParsedFeed | None:
    """Items from an RSS 2.0 or Atom document, or ``None`` if it is unusable."""
    result = parse(raw)
    return result if isinstance(result, ParsedFeed) else None
