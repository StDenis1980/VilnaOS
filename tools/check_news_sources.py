#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check the news-source catalog: format and languages, offline by default.

The official file is ``mcp/news/src/vilna_mcp_news/sources.toml``. This program never opens the
network unless ``--online`` is passed. ``--online`` is for a person to run, not
for the automated test suite.

Offline it checks: TOML shape, the fifteen languages, two to four sources for
each language, unique ids and URLs, https-only addresses, allowed types,
ISO-like country codes, and it rejects Russian and Belarusian hosts and a
short list of propaganda brands.

Run: python3 tools/check_news_sources.py [FILE.toml] [--online]
Without a file, the shipped catalog is checked.
Exit code: 0 all good, 1 problems found, 2 wrong call.
"""

from __future__ import annotations

import argparse
import re
import ssl
import sys
import urllib.error
import urllib.request
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
NEWS_SRC = ROOT / "mcp" / "news" / "src"


def _catalog():
    """Import the shipped catalog module on first use (not at import time)."""
    if str(NEWS_SRC) not in sys.path:
        sys.path.insert(0, str(NEWS_SRC))
    from vilna_mcp_news import sources

    return sources


def __getattr__(name: str) -> object:
    # Keeps `check_news_sources.catalog` working for the tests, without importing early.
    if name == "catalog":
        return _catalog()
    raise AttributeError(name)


BOM = "\ufeff"
ID_RE = re.compile(r"^[a-z][a-z0-9-]{0,79}$")
COUNTRY_RE = re.compile(r"^[A-Z]{2}$")
MIN_PER_LANGUAGE = 2
MAX_PER_LANGUAGE = 4
ONLINE_MAX_BYTES = 512 * 1024
ONLINE_TIMEOUT = 20

# Hosts (or suffixes) that must never appear in the catalog.
BLOCKED_SUFFIXES: tuple[str, ...] = (
    ".ru",
    ".by",
    ".su",
)
BLOCKED_HOSTS: frozenset[str] = frozenset(
    {
        "rt.com",
        "www.rt.com",
        "sputniknews.com",
        "www.sputniknews.com",
        "sputniknews.ru",
        "tass.com",
        "tass.ru",
        "ria.ru",
        "www.ria.ru",
        "tvzvezda.ru",
        "belta.by",
        "www.belta.by",
        "sb.by",
        "www.sb.by",
        "ont.by",
        "www.ont.by",
    }
)
BLOCKED_COUNTRIES = frozenset({"RU", "BY"})
# Exact codes only: no "ru" as a catalog language (Russian is recognised
# elsewhere in Gloxi, but this catalog does not carry Russian sources).
BLOCKED_LANGUAGES = frozenset({"ru", "be"})

FetchFn = Callable[[str], tuple[int, str, str | None, bytes]]


@dataclass(frozen=True)
class Problem:
    path: str
    message: str

    def __str__(self) -> str:
        return f"{self.path}: {self.message}"


def shipped_path() -> Path:
    return _catalog().default_path()


def looks_like_feed(body: bytes) -> bool:
    """True when the start of ``body`` looks like RSS or Atom, not HTML."""
    head = body.lstrip()[:4000].lower()
    if not head:
        return False
    if head.startswith(b"<html") or head.startswith(b"<!doctype html"):
        return False
    return bool(re.search(rb"<(?:\?xml|rss|feed|atom)\b", head))


def host_of(url: str) -> str:
    return (urlsplit(url, allow_fragments=False).hostname or "").casefold()


def is_blocked_host(host: str) -> bool:
    name = host.casefold().rstrip(".")
    if name in BLOCKED_HOSTS:
        return True
    return any(name.endswith(suffix) for suffix in BLOCKED_SUFFIXES)


def check_file_bytes(path: Path, raw: bytes) -> list[Problem]:
    """Format checks that do not need a parsed catalog."""
    loc = str(path)
    problems: list[Problem] = []
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        problems.append(Problem(loc, "file must be UTF-8"))
        return problems
    if text.startswith(BOM):
        problems.append(Problem(loc, "file must be UTF-8 without a byte order mark"))
        return problems
    if not text.endswith("\n"):
        problems.append(Problem(loc, "file must end with a newline"))
    head = "\n".join(text.splitlines()[:8])
    if "SPDX-License-Identifier: Apache-2.0" not in head:
        problems.append(Problem(loc, "file must carry SPDX-License-Identifier: Apache-2.0"))
    return problems


def check_policy(path: Path, items: list[catalog.Source]) -> list[Problem]:
    loc = str(path)
    problems: list[Problem] = []
    counts = Counter(item.language for item in items)
    for language in _catalog().LANGUAGES:
        n = counts.get(language, 0)
        if n < MIN_PER_LANGUAGE or n > MAX_PER_LANGUAGE:
            problems.append(
                Problem(
                    loc,
                    f"language {language} must have {MIN_PER_LANGUAGE}–"
                    f"{MAX_PER_LANGUAGE} sources, has {n}",
                )
            )
    unexpected = sorted(lang for lang in counts if lang not in _catalog().LANGUAGES)
    for language in unexpected:
        problems.append(Problem(loc, f"language {language} is not in the catalog list"))
    seen_urls: set[str] = set()
    for item in items:
        if not ID_RE.fullmatch(item.id):
            problems.append(Problem(loc, f"id {item.id!r} must be a lowercase hyphenated token"))
        if item.kind not in _catalog().TYPES:
            problems.append(Problem(loc, f"{item.id}: type must be public, agency or private"))
        if not COUNTRY_RE.fullmatch(item.country) or item.country in BLOCKED_COUNTRIES:
            problems.append(Problem(loc, f"{item.id}: country {item.country!r} is not allowed"))
        if item.language in BLOCKED_LANGUAGES:
            problems.append(Problem(loc, f"{item.id}: language {item.language!r} is not allowed"))
        host = host_of(item.url)
        if is_blocked_host(host):
            problems.append(Problem(loc, f"{item.id}: host {host} is not allowed"))
        if not item.note:
            problems.append(Problem(loc, f"{item.id}: note about control is missing"))
        key = item.url.casefold()
        if key in seen_urls:
            problems.append(Problem(loc, f"duplicate source URL {item.url}"))
        seen_urls.add(key)
    return problems


def check_path(path: Path) -> list[Problem]:
    """Offline checks for one catalog file."""
    loc = str(path)
    try:
        raw = path.read_bytes()
    except (OSError, ValueError) as exc:
        return [Problem(loc, f"cannot read file: {exc}")]
    problems = check_file_bytes(path, raw)
    if any("UTF-8" in p.message for p in problems):
        return problems
    try:
        items = _catalog().load_catalog_file(path)
    except _catalog().CatalogError as exc:
        problems.append(Problem(loc, str(exc)))
        return problems
    problems.extend(check_policy(path, items))
    return problems


def default_fetch(url: str) -> tuple[int, str, str | None, bytes]:
    """Fetch one HTTPS URL. Used only by ``--online``."""
    parts = urlsplit(url, allow_fragments=False)
    if parts.scheme != "https":
        raise _catalog().CatalogError("online check only follows https")
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "VilnaOS-check-news-sources/1.0",
            "Accept": (
                "application/rss+xml, application/atom+xml, application/xml, text/xml, */*;q=0.5"
            ),
        },
        method="GET",
    )
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, timeout=ONLINE_TIMEOUT, context=ctx) as resp:
        final = resp.geturl()
        final_parts = urlsplit(final, allow_fragments=False)
        if final_parts.scheme != "https":
            raise _catalog().CatalogError("redirect is not https")
        if (final_parts.hostname or "").casefold() != (parts.hostname or "").casefold():
            raise _catalog().CatalogError("redirect goes to another host")
        body = resp.read(ONLINE_MAX_BYTES + 1)
        if len(body) > ONLINE_MAX_BYTES:
            body = body[:ONLINE_MAX_BYTES]
        status = getattr(resp, "status", None) or resp.getcode() or 0
        return int(status), final, resp.headers.get("Content-Type"), body


def check_online(
    path: Path,
    items: list[catalog.Source],
    *,
    fetch: FetchFn | None = None,
) -> list[Problem]:
    """Try each catalog URL. Not used by the default (offline) check."""
    if fetch is None:
        fetch = default_fetch
    loc = str(path)
    problems: list[Problem] = []
    for item in items:
        try:
            status, _final, _ctype, body = fetch(item.url)
        except Exception as exc:  # noqa: BLE001  — report any fetch failure
            problems.append(Problem(loc, f"{item.id}: could not fetch: {exc}"))
            continue
        if status != 200:
            problems.append(Problem(loc, f"{item.id}: HTTP {status}"))
            continue
        if not looks_like_feed(body):
            problems.append(Problem(loc, f"{item.id}: response is not an RSS or Atom document"))
    return problems


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Check the news-source catalog (offline by default)."
    )
    parser.add_argument(
        "file",
        nargs="?",
        help="Catalog TOML to check (default: mcp/news/src/vilna_mcp_news/sources.toml)",
    )
    parser.add_argument(
        "--online",
        action="store_true",
        help="Also fetch each HTTPS feed (for a person to run, not for tests)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    path = Path(args.file) if args.file else shipped_path()
    if args.file is None and not path.is_file():
        print(f"{path}: cannot read file: shipped catalog is missing", file=sys.stderr)
        return 1
    problems = check_path(path)
    if args.online and not any(
        "cannot read" in p.message or "UTF-8" in p.message for p in problems
    ):
        try:
            items = _catalog().load_catalog_file(path)
        except _catalog().CatalogError as exc:
            problems.append(Problem(str(path), str(exc)))
        else:
            problems.extend(check_online(path, items))
    for problem in problems:
        print(problem, file=sys.stderr)
    if problems:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
