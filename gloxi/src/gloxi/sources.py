# SPDX-License-Identifier: GPL-3.0-or-later
"""Addresses of sources come from the program, never from the model (issue #774).

A news or web-search result is numbered. The model sees the number, the
title, the source and the date, not the address, and cites ``[1]``. Gloxi
removes any address the model writes anyway and lists the sources itself,
with the title and address the program received. When a search gave nothing,
or there was no network, Gloxi says so in fixed words. Nothing here talks to
the network.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlsplit

from gloxi.i18n import N_
from gloxi.live_data import translate

FUNCTIONS = ("news_headlines", "reference_search", "web_search")
# Sources listed when the model cites no number.
MAX_UNCITED = 4
# Later messages that may still ask about the last search ("give me the link").
FOLLOW_UPS = 2
MAX_TITLE = 200

HEADING = N_("Sources:")
DATE_UNKNOWN = N_("date unknown")
NO_NETWORK = N_("There is no network connection, so I could not search.")
NOT_ALLOWED = N_("I am not allowed to use the internet for this, so I did not search.")
NOT_FOUND = N_("I searched and found nothing about this.")
SEARCH_FAILED = N_("I could not search: the source did not answer.")
NO_REFERENCE = N_(
    "No offline reference is on this computer yet. To download one, run in a terminal: "
    "vilna-reference get {lang}"
)

CITE_NOTE = (
    "Cite a source only by its number in square brackets, like [1]. "
    "Never write a web address: the program adds the addresses itself."
)


@dataclass(frozen=True)
class Source:
    """One hit as the program received it."""

    title: str
    name: str
    url: str
    date: str  # dd.mm.yyyy, or empty when the source gave none
    offline: bool = False  # an article of the offline reference


def show_date(value: object) -> str:
    """``dd.mm.yyyy`` from an ISO date or date-time, else empty (unknown)."""
    if not isinstance(value, str):
        return ""
    try:
        return datetime.fromisoformat(value.strip().replace("Z", "+00:00")).strftime("%d.%m.%Y")
    except ValueError:
        return ""


def _line(value: object) -> str:
    from gloxi.news_frame import as_text

    text = " ".join(as_text(value).split()) if isinstance(value, str) else ""
    return text if len(text) <= MAX_TITLE else text[:MAX_TITLE].rstrip() + "…"


def _title(value: object) -> str:
    """A title is the source's text: one line, and no address inside it."""
    return " ".join(clean(_line(value), ()).split())


def _has_mixed_scripts(host: str) -> bool:
    """True when any host label mixes Latin with Cyrillic or Greek (IDN homoglyph)."""
    for label in host.rstrip(".").split("."):
        if label.lower().startswith("xn--"):
            try:
                label = label.encode("ascii").decode("idna")
            except UnicodeError:
                return True
        scripts: set[str] = set()
        for ch in label:
            if not ch.isalpha():
                continue
            name = unicodedata.name(ch, "")
            for script in ("LATIN", "CYRILLIC", "GREEK"):
                if script in name:
                    scripts.add(script)
                    break
        if len(scripts) > 1:
            return True
    return False


def _address(value: object) -> str:
    """An http(s) address in one piece, with a valid non-spoofed host, or nothing."""
    text = value.strip() if isinstance(value, str) else ""
    if not text or len(text) > 2000 or not text.isprintable():
        return ""
    if any(ch.isspace() or ch == "\u2800" for ch in text):
        return ""
    try:
        parsed = urlsplit(text)
    except ValueError:
        return ""
    if parsed.scheme.lower() not in ("http", "https"):
        return ""
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        return ""
    host = parsed.hostname
    if not host or _has_mixed_scripts(host):
        return ""
    return text


def from_result(function: str, result: object) -> list[Source]:
    """The sources of a result, in the order the model was given their numbers."""
    if not isinstance(result, Mapping) or result.get("available") is False:
        return []
    if function == "web_search":
        from gloxi.web_answer import parse_items

        return [
            Source(_title(i.title), _title(i.domain), _address(i.url), show_date(i.date))
            for i in parse_items(result)
        ]
    if function == "reference_search":
        rows = result.get("articles")
        if not isinstance(rows, list):
            return []
        # The snapshot is a month, and the licence goes with the name.
        return [
            Source(
                _title(r.get("title")),
                f"{_title(r.get('source'))}, {_title(r.get('licence'))}",
                _address(r.get("url")),
                _title(r.get("snapshot")),
                offline=True,
            )
            for r in rows
            if isinstance(r, Mapping)
        ]
    if function == "news_headlines":
        from gloxi.news_frame import MAX_ITEMS

        rows = result.get("headlines")
        if not isinstance(rows, list):
            return []
        out: list[Source] = []
        for r in rows[:MAX_ITEMS]:
            if not isinstance(r, Mapping):
                continue
            item = Source(
                _title(r.get("title")),
                _title(r.get("source")),
                _address(r.get("link")),
                show_date(r.get("time")),
            )
            if any((item.title, item.name, item.url, item.date)):
                out.append(item)
        return out
    return []


def why_nothing(status: str, result: object, lang: str | None) -> str:
    """Fixed words for a search that gave no source."""
    reason = result.get("reason") if isinstance(result, Mapping) else None
    if reason == "nothing_downloaded":
        code = (lang or "en").split("_")[0].split("-")[0].split("@")[0]
        return translate(NO_REFERENCE, lang).replace("{lang}", code)
    if reason in ("no_network", "timeout"):
        text = NO_NETWORK
    elif reason == "no_permission":
        text = NOT_ALLOWED
    elif status == "done" and isinstance(result, Mapping) and result.get("available") is not False:
        text = NOT_FOUND
    else:
        text = SEARCH_FAILED
    return translate(text, lang)


# -- the model's words ---------------------------------------------------------------------

_BODY = r"[^\s<>()\[\]\"'«»]"
_ZW = re.compile(r"[\u200b\u200c\u200d\ufeff]")
_URL = (
    rf"(?:(?:https?|ftp)://|//)(?:\[[0-9a-fA-F:]+\]|{_BODY})+"
    rf"|(?:javascript|data|file|vbscript):{_BODY}+"
    rf"|www\.{_BODY}+"
    rf"|(?<![\w@./-])(?:[\w-]+\.)+(?:xn--[a-z0-9]{{2,59}}|[^\W\d_]{{2,24}})(?::\d{{1,5}})?/{_BODY}*"
)
_MD_TARGET = rf"(?:{_URL}|(?:[\w-]+\.)+(?:xn--[a-z0-9]{{2,59}}|[a-z]{{2,24}}))"
_MD_LINK = re.compile(rf"!?\[([^\[\]\n]*)\]\(\s*<?({_MD_TARGET})[^)\n]*\)", re.IGNORECASE)
_WRAPPED = re.compile(rf"[ \t]*[(<]\s*({_URL})\s*[)>]", re.IGNORECASE)
_BARE = re.compile(_URL, re.IGNORECASE)
_MARKS = re.compile(r"\[\s*(\d+(?:\s*,\s*\d+)*)\s*\]")
_WHOLE_BRACKET = re.compile(r"\[[^\[\]\n]*\](?:\([^)\n]*\)|[^(\]])")
_MAX_HOLD = 400


def addresses(text: str) -> set[str]:
    """The addresses written in ``text``, in the form :func:`clean` compares."""
    return {_bare_form(m.group(0)) for m in _BARE.finditer(text)}


def _bare_form(url: str) -> str:
    return url.rstrip(".,;:!?").rstrip("/")


def clean(
    text: str,
    sources: Sequence[Source],
    keep: frozenset[str] | set[str] = frozenset(),
    dropped: list[str] | None = None,
) -> str:
    """``text`` without addresses; a known one becomes its number, a wrong number goes.

    An address in ``keep`` stays as written. Each one taken out is added to ``dropped``.
    """
    numbers = {s.url.rstrip("/"): n for n, s in enumerate(sources, start=1) if s.url}

    def mark(url: str) -> str:
        if dropped is not None:
            dropped.append(url)
        n = numbers.get(_bare_form(url))
        return f"[{n}]" if n else ""

    def link(match: re.Match[str]) -> str:
        if _bare_form(match.group(2)) in keep:
            return match.group(0)
        return " ".join(part for part in (match.group(1), mark(match.group(2))) if part)

    def wrapped(match: re.Match[str]) -> str:
        if _bare_form(match.group(1)) in keep:
            return match.group(0)
        found = mark(match.group(1))
        return f" {found}" if found else ""

    def bare(match: re.Match[str]) -> str:
        url = match.group(0)
        if _bare_form(url) in keep:
            return url
        return mark(url) + url[len(url.rstrip(".,;:!?")) :]

    def marks(match: re.Match[str]) -> str:
        kept = [n for n in re.findall(r"\d+", match.group(1)) if 1 <= int(n) <= len(sources)]
        return "".join(f"[{n}]" for n in kept)

    text = _ZW.sub("", text)
    text = _MD_LINK.sub(link, text)
    text = _WRAPPED.sub(wrapped, text)
    text = _BARE.sub(bare, text)
    return _MARKS.sub(marks, text)


class Cleaner:
    """:func:`clean` over a stream: a word or a link is held until it is whole."""

    def __init__(
        self, sources: Sequence[Source], keep: frozenset[str] | set[str] = frozenset()
    ) -> None:
        self.sources = sources
        self.keep = keep
        self.dropped: list[str] = []  # addresses taken out so far
        self.held = ""

    def feed(self, piece: str) -> str:
        self.held += piece
        cut = max(self.held.rfind(" "), self.held.rfind("\n")) + 1
        opened = self.held.rfind("[", 0, cut)
        unfinished = opened >= 0 and cut - opened < _MAX_HOLD
        if unfinished and not _WHOLE_BRACKET.match(self.held, opened, cut):
            cut = opened
        ready, self.held = self.held[:cut], self.held[cut:]
        return clean(ready, self.sources, self.keep, self.dropped)

    def flush(self) -> str:
        ready, self.held = self.held, ""
        return clean(ready, self.sources, self.keep, self.dropped)


# -- the program's list --------------------------------------------------------------------


def numbers_in(answer: str, count: int) -> list[int]:
    """The source numbers ``answer`` cites, of ``count`` sources."""
    found = {int(n) for m in _MARKS.finditer(answer) for n in re.findall(r"\d+", m.group(1))}
    return sorted(n for n in found if 1 <= n <= count)


def cited(answer: str, count: int) -> list[int]:
    """The numbers the answer cites; the first few when it cites none."""
    kept = numbers_in(answer, count)
    return kept or list(range(1, min(count, MAX_UNCITED) + 1))


def about(source: Source, lang: str | None) -> str:
    """The source's name and date, or "date unknown"."""
    date = source.date or translate(DATE_UNKNOWN, lang)
    return f"{source.name} · {date}" if source.name else date


def block(
    answer: str, sources: Sequence[Source], lang: str | None, *, history: bool = False
) -> str:
    """The numbered list under an answer.

    ``history=True`` leaves out titles (untrusted text must not come back as
    Gloxi's own words) and addresses (a later answer could garble one).
    """
    rows = []
    numbers = cited(answer, len(sources))
    if not numbers_in(answer, len(sources)):
        # An offline search also returns neighbouring articles: with no number
        # cited, only the best one stands under the answer (KLX 31.12.2026).
        offline = [n for n in numbers if sources[n - 1].offline]
        numbers = [n for n in numbers if n not in offline[1:]]
    for n in numbers:
        source = sources[n - 1]
        title = f"{source.title} — " if source.title and not history else ""
        meta = source.date or translate(DATE_UNKNOWN, lang) if history else about(source, lang)
        rows.append(f"[{n}] {title}{meta}")
        if source.url and not history:
            rows.append(source.url)
    if not rows:
        return ""
    return "\n".join([translate(HEADING, lang), *rows])
