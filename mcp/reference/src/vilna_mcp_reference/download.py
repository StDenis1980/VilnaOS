# SPDX-License-Identifier: Apache-2.0
"""``vilna-reference``: download, list and remove offline references.

    vilna-reference get uk        what there is, how big; downloads after "yes"
    vilna-reference list          what is on this computer
    vilna-reference remove uk

Nothing is downloaded or updated by itself. The sizes, dates and checksums
come from Kiwix over https; a file is kept only when its SHA-256 matches.
Only the name of the file asked for is sent to Kiwix.
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import os
import shutil
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import IO

from vilna_mcp_reference import library

CATALOG = "https://opds.library.kiwix.org/catalog/v2/entries"
# The catalog links to the load balancer; adding ".meta4" gives size and checksum.
HOSTS = ("lb.download.kiwix.org", "download.kiwix.org")
MAX_XML = 2 * 1024 * 1024
_ATOM = "{http://www.w3.org/2005/Atom}"
_META = "{urn:ietf:params:xml:ns:metalink}"
ACQUISITION = "http://opds-spec.org/acquisition/open-access"
USER_AGENT = "vilna-reference"
TRIES = 4

Opener = Callable[..., IO[bytes]]


class DownloadError(Exception):
    pass


@dataclass(frozen=True)
class Remote:
    name: str  # file name, "wikipedia_uk_top_mini_2026-10.zim"
    url: str
    size: int
    sha256: str
    book: library.Book


class _HttpsOnly(urllib.request.HTTPRedirectHandler):
    """Kiwix redirects to mirrors; a mirror must speak https too."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urllib.parse.urlsplit(newurl).scheme != "https":
            raise DownloadError("the server redirected to an address without https")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url: str, start: int = 0) -> IO[bytes]:
    headers = {"User-Agent": USER_AGENT}
    if start:
        headers["Range"] = f"bytes={start}-"
    request = urllib.request.Request(url, headers=headers)
    return urllib.request.build_opener(_HttpsOnly).open(request, timeout=60)


def _xml(url: str, opener: Opener) -> ET.Element:
    with opener(url) as answer:
        raw = answer.read(MAX_XML + 1)
    if len(raw) > MAX_XML or b"<!DOCTYPE" in raw:
        raise DownloadError("Kiwix sent an answer that cannot be read")
    try:
        return ET.fromstring(raw)
    except ET.ParseError as e:
        raise DownloadError("Kiwix sent an answer that cannot be read") from e


def wanted(lang: str) -> list[tuple[str, str]]:
    """``(catalog name, flavour)`` of the light set for a language."""
    # The English Wiktionary alone is about 15 GB; the simple one is small.
    words = "wiktionary_en-simple_all" if lang == "en" else f"wiktionary_{lang}_all"
    return [(f"wikipedia_{lang}_top", "mini"), (words, "nopic")]


def find(name: str, flavour: str, opener: Opener = _open) -> Remote | None:
    """The newest file of one reference, with its size and checksum."""
    feed = _xml(f"{CATALOG}?{urllib.parse.urlencode({'name': name, 'count': 20})}", opener)
    newest: tuple[tuple[int, int], str, library.Book] | None = None
    for entry in feed.iter(f"{_ATOM}entry"):
        if entry.findtext(f"{_ATOM}flavour") not in (flavour, None):
            continue
        for link in entry.iter(f"{_ATOM}link"):
            href = link.get("href") or ""
            if link.get("rel") != ACQUISITION:
                continue
            parts = urllib.parse.urlsplit(href)
            if parts.scheme != "https" or parts.hostname not in HOSTS:
                continue
            book = library.parse(Path(parts.path))
            if book is None or book.flavour != flavour:
                continue
            when = (book.year, book.month)
            if newest is None or when > newest[0]:
                newest = (when, href.removesuffix(".meta4"), book)
    if newest is None:
        return None
    _, href, book = newest
    meta = _xml(f"{href}.meta4", opener)
    node = meta.find(f"{_META}file")
    size = node.findtext(f"{_META}size", "") if node is not None else ""
    sha = ""
    for item in node.iter(f"{_META}hash") if node is not None else ():
        if item.get("type") == "sha-256":
            sha = (item.text or "").strip().lower()
    if not size.isdigit() or len(sha) != 64:
        raise DownloadError(f"Kiwix gave no size or checksum for {book.path.name}")
    return Remote(book.path.name, href, int(size), sha, book)


def human(size: int) -> str:
    """Decimal units, as disks and Kiwix count them."""
    for unit, step in (("GB", 10**9), ("MB", 10**6)):
        if size >= step:
            return f"{size / step:.1f} {unit}" if unit == "GB" else f"{size // step} {unit}"
    return f"{size} B"


def _receive(remote: Remote, part: Path, opener: Opener) -> None:
    """Add to ``part`` what is still missing of the file."""
    have = part.stat().st_size if part.exists() else 0
    if have >= remote.size:
        return
    with opener(remote.url, have) if have else opener(remote.url) as answer:
        # A mirror that ignores the range sends the whole file again.
        append = have > 0 and getattr(answer, "status", None) == 206
        got = have if append else 0
        with part.open("ab" if append else "wb") as out:
            while chunk := answer.read(1024 * 1024):
                got += len(chunk)
                out.write(chunk)
                if got > remote.size:
                    break


def fetch(remote: Remote, folder: Path, opener: Opener = _open) -> Path:
    """Download one file; keep it only when it is whole and unchanged.

    A broken connection leaves the ``.part`` file, and the next try goes on
    from where it stopped.
    """
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / remote.name
    part = folder / (remote.name + ".part")
    have = part.stat().st_size if part.exists() else 0
    if shutil.disk_usage(folder).free < remote.size - have + 500 * 10**6:
        raise DownloadError("not enough free disk space")
    for attempt in range(TRIES):
        try:
            _receive(remote, part, opener)
        except (OSError, http.client.HTTPException):  # also a cut chunked answer
            if attempt == TRIES - 1:
                raise
        if part.exists() and part.stat().st_size >= remote.size:
            break
    size = part.stat().st_size if part.exists() else 0
    if size < remote.size:
        raise DownloadError(f"{remote.name} is not whole yet; run the command again to go on")
    with part.open("rb") as whole:
        digest = hashlib.file_digest(whole, "sha256").hexdigest()
    if size != remote.size or digest != remote.sha256:
        part.unlink()
        raise DownloadError(f"{remote.name} arrived damaged; it was not kept")
    os.replace(part, target)
    # Only now may an older snapshot of this same file go; a file of another
    # selection or flavour the person put here stays.
    for old in [*folder.glob("*.zim"), *folder.glob("*.zim.part")]:
        book = library.parse(folder / old.name.removesuffix(".part"))
        if old != target and book is not None and book.variant == remote.book.variant:
            old.unlink(missing_ok=True)
    return target


def get(
    lang: str,
    folder: Path,
    ask: Callable[[str], str],
    out: Callable[[str], None],
    opener: Opener = _open,
) -> int:
    have = {b.path.name for b in library.books(folder)}
    todo: list[Remote] = []
    for name, flavour in wanted(lang):
        remote = find(name, flavour, opener)
        if remote is None:
            out(f"Kiwix has no {name} ({flavour}).")
        elif remote.name in have:
            out(f"Already here: {remote.name}")
        else:
            todo.append(remote)
    if not todo:
        return 0 if have else 1
    out("From Kiwix (download.kiwix.org). Text licence: CC BY-SA 4.0.")
    for r in todo:
        out(f"  {r.book.title} ({r.book.lang}), snapshot {r.book.snapshot}: {human(r.size)}")
    total = human(sum(r.size for r in todo))
    out(f"Total {total}, into {folder}. On a metered connection this may cost money.")
    if ask("Download? [y/N] ").strip().lower() not in ("y", "yes", "т", "так"):
        out("Nothing was downloaded.")
        return 1
    for r in todo:
        out(f"Downloading {r.name} …")
        fetch(r, folder, opener)
    out("Done. Turn it on with [tools] reference = true in Gloxi's config.")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="vilna-reference")
    p.add_argument("command", choices=("get", "list", "remove"))
    p.add_argument("lang", nargs="?", help="language, for example uk")
    args = p.parse_args(argv)
    folder = library.directory()
    lang = (args.lang or "").lower()
    if args.command != "list" and not (2 <= len(lang) <= 3 and lang.isascii() and lang.isalpha()):
        p.error("give a language, for example: uk")
    if args.command == "list":
        for b in library.books(folder):
            size = human(b.path.stat().st_size)
            print(f"{b.title} ({b.lang}), snapshot {b.snapshot}, {size}: {b.path}")
        return 0
    if args.command == "remove":
        mine = [f for f in folder.glob("*.zim") if (b := library.parse(f)) is not None]
        for f in mine:
            if library.parse(f).lang.split("_")[0] == lang:
                f.unlink()
                print(f"Removed {f.name}")
        for f in folder.glob("*.part"):
            if (b := library.parse(f.with_suffix(""))) and b.lang.split("_")[0] == lang:
                f.unlink()
        return 0
    if not sys.stdin.isatty():
        print("vilna-reference: downloading needs a person at the terminal", file=sys.stderr)
        return 2
    try:
        return get(lang, folder, input, print)
    except (DownloadError, OSError, http.client.HTTPException) as e:
        print(f"vilna-reference: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nStopped. Run the command again to go on.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
