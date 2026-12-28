# SPDX-License-Identifier: Apache-2.0
"""Plain text of an article page: no markup, scripts, footnote marks or menus.

What stands in tables (the infobox of Wikipedia, the declension table of
Wiktionary) goes after the running text: the text is cut to a limit, and the
lead or the meanings of a word must not be what falls off.
"""

from __future__ import annotations

from html.parser import HTMLParser

_SKIP = {"script", "style", "noscript", "sup", "nav", "header", "footer", "figure", "title"}
_BLOCK = {"p", "div", "li", "tr", "br", "h1", "h2", "h3", "h4", "h5", "h6", "dt", "dd", "caption"}


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.tables: list[str] = []
        self.depth = 0  # tables inside tables
        self.skipped: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in _SKIP:
            self.skipped.append(tag)
        elif tag == "table":
            self.depth += 1
        elif tag in _BLOCK:
            self._add("\n")
        elif tag in ("td", "th"):
            self._add(" ")

    def _add(self, data):
        (self.tables if self.depth else self.parts).append(data)

    def handle_endtag(self, tag):
        if tag in self.skipped:
            del self.skipped[len(self.skipped) - 1 - self.skipped[::-1].index(tag) :]
        elif tag == "table" and self.depth:
            self.depth -= 1
        elif tag in _BLOCK:
            self._add("\n")

    def handle_data(self, data):
        if not self.skipped:
            self._add(data)


def plain(html: str, limit: int) -> str:
    """At most ``limit`` characters, one line per paragraph, cut at a word."""
    parser = _Text()
    try:
        parser.feed(html)
        parser.close()
    except (AssertionError, ValueError):  # a broken page: keep what was read
        pass
    lines = (
        " ".join(line.split())
        for line in "".join([*parser.parts, "\n", *parser.tables]).split("\n")
    )
    text = "\n".join(line for line in lines if line)
    if len(text) <= limit:
        return text
    cut = text[:limit]
    return cut[: cut.rfind(" ")].rstrip() + "…" if " " in cut else cut + "…"
