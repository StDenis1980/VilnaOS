# SPDX-License-Identifier: Apache-2.0
"""Conservative RSS 2.0 and Atom parsing (D132).

stdlib only. A document with a DTD or an entity declaration is refused; a
later task (D133) covers hostile XML in more depth. Headlines may still
contain instructions: those are untrusted data and are not executed here
(injections in titles are a later task, D136). Article bodies are ignored.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit
from xml.etree.ElementTree import ParseError

MAX_TITLE = 500
MAX_LINK = 2048

# Not a full hostile check (D133). Enough to keep the default parser away
# from DTDs and entity expansion.
_UNSAFE = re.compile(rb"<!DOCTYPE|<!ENTITY", re.IGNORECASE)
_XML_DECL = re.compile(
    rb"\A\s*<\?xml\s+[^>]*encoding\s*=\s*['\"]([A-Za-z0-9._-]+)['\"]",
    re.IGNORECASE,
)
_ENCODINGS = ("utf-8-sig", "utf-8", "cp1252", "iso-8859-1")


@dataclass(frozen=True)
class Entry:
    title: str
    link: str
    published: datetime | None


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if tag.startswith("{") else tag


def _child(node: ET.Element, name: str) -> ET.Element | None:
    for child in node:
        if _local(child.tag) == name:
            return child
    return None


def _text_of(node: ET.Element | None) -> str:
    if node is None:
        return ""
    parts = [node.text or ""]
    for child in node:
        parts.append(_text_of(child))
        parts.append(child.tail or "")
    return "".join(parts)


def _clean_text(value: str, *, max_len: int) -> str:
    # Drop NULs and other C0 controls so the JSON result stays a single line.
    # Direction marks and other injections are left for D136.
    cleaned = "".join(
        ch
        if ch == "\t" or (ord(ch) >= 32 and ch != "\x7f" and not 0x80 <= ord(ch) <= 0x9F)
        else " "
        for ch in value
    )
    return " ".join(cleaned.split())[:max_len]


def decode_feed(raw: bytes) -> str | None:
    """Decode a feed body. Broken declarations fall back to other encodings."""
    if not raw:
        return None
    # A UTF-16 BOM is decisive; one in the middle of a broken body is not.
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return raw.decode("utf-16")
        except UnicodeDecodeError:
            pass
    # Prefer UTF-8 when it is valid. A wrong ISO-8859-1 declaration on a
    # UTF-8 body is common, and a true Latin-1 body with non-ASCII is not
    # valid UTF-8, so that case still reaches the fallbacks below.
    for enc in ("utf-8-sig", "utf-8"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    declared = ""
    match = _XML_DECL.match(raw)
    if match:
        declared = match.group(1).decode("ascii", "replace").strip().lower()
    candidates: list[str] = []
    if declared and declared not in {"utf-8", "utf-8-sig"}:
        candidates.append(declared)
    for enc in ("cp1252", "iso-8859-1"):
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


def _parse_xml(text: str) -> ET.Element | None:
    try:
        # Python 3.11's ElementTree does not resolve external entities.
        return ET.fromstring(text)
    except (ParseError, RecursionError, MemoryError, ValueError):
        return None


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


def _http_link(value: str) -> str | None:
    link = _clean_text(value, max_len=MAX_LINK)
    if not link or len(link) > MAX_LINK:
        return None
    parts = urlsplit(link, allow_fragments=True)
    if parts.scheme not in {"http", "https"}:
        return None
    if parts.username is not None or parts.password is not None:
        return None
    if not (parts.hostname or "").casefold():
        return None
    return link


def _rss_link(item: ET.Element) -> str | None:
    node = _child(item, "link")
    if node is not None:
        href = (node.get("href") or "").strip() or _text_of(node).strip()
        found = _http_link(href)
        if found:
            return found
    guid = _child(item, "guid")
    if guid is not None and (guid.get("isPermaLink") or "true").lower() != "false":
        return _http_link(_text_of(guid))
    return None


def _atom_link(entry: ET.Element) -> str | None:
    alternate = None
    first = None
    for child in entry:
        if _local(child.tag) != "link":
            continue
        href = _http_link((child.get("href") or "").strip())
        if not href:
            continue
        rel = (child.get("rel") or "alternate").strip() or "alternate"
        if rel == "alternate":
            return href
        if first is None:
            first = href
        if rel == "self" and alternate is None:
            alternate = href
    return first


def _rss_time(item: ET.Element) -> datetime | None:
    for name in ("pubDate", "date"):
        node = _child(item, name)
        if node is not None:
            found = parse_datetime(_text_of(node))
            if found is not None:
                return found
    return None


def _atom_time(entry: ET.Element) -> datetime | None:
    for name in ("published", "updated"):
        node = _child(entry, name)
        if node is not None:
            found = parse_datetime(_text_of(node))
            if found is not None:
                return found
    return None


def _entry(title: str, link: str | None, published: datetime | None) -> Entry | None:
    title = _clean_text(title, max_len=MAX_TITLE)
    if not title or not link:
        return None
    return Entry(title=title, link=link, published=published)


def _from_rss(channel: ET.Element) -> list[Entry]:
    out: list[Entry] = []
    for item in channel:
        if _local(item.tag) != "item":
            continue
        title = _text_of(_child(item, "title"))
        found = _entry(title, _rss_link(item), _rss_time(item))
        if found is not None:
            out.append(found)
    return out


def _from_atom(feed: ET.Element) -> list[Entry]:
    out: list[Entry] = []
    for entry in feed:
        if _local(entry.tag) != "entry":
            continue
        title = _text_of(_child(entry, "title"))
        found = _entry(title, _atom_link(entry), _atom_time(entry))
        if found is not None:
            out.append(found)
    return out


def parse_feed(raw: bytes) -> list[Entry] | None:
    """Items from an RSS 2.0 or Atom document, or ``None`` if it is unusable.

    A document with a DTD or entity declaration is rejected. Missing dates
    are allowed (``published`` is ``None``). Description and content
    elements are not returned.
    """
    if not raw or _UNSAFE.search(raw):
        return None
    text = decode_feed(raw)
    if text is None:
        return None
    # The decoded form may contain a declaration the byte scan missed
    # after a broken encoding (still refuse DTDs).
    if re.search(r"<!DOCTYPE|<!ENTITY", text, re.IGNORECASE):
        return None
    root = _parse_xml(text)
    if root is None:
        return None
    kind = _local(root.tag)
    if kind == "rss":
        channel = _child(root, "channel")
        return _from_rss(channel) if channel is not None else None
    if kind == "feed":
        return _from_atom(root)
    if kind == "channel":
        return _from_rss(root)
    return None
