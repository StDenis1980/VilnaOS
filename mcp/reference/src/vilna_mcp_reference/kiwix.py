# SPDX-License-Identifier: Apache-2.0
"""Kiwix's own server, ``kiwix-serve``, as a separate program on the loopback.

libzim and kiwix-tools are GPL; this package only talks to the program over
HTTP and links none of it. Sandro's unit gives the tool a private network, so
the port is reachable by the tool alone and nothing leaves the computer.
"""

from __future__ import annotations

import html
import json
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Sequence

from vilna_mcp_reference.library import Book

PROGRAM = "kiwix-serve"
START_SECONDS = 15.0
TIMEOUT = 10.0
MAX_BYTES = 4 * 1024 * 1024  # a long article in HTML


class ReaderError(Exception):
    pass


def installed() -> bool:
    return shutil.which(PROGRAM) is not None


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Kiwix:
    def __init__(self, books: Sequence[Book]) -> None:
        self.paths = tuple(b.path for b in books)
        port = _free_port()
        self.base = f"http://127.0.0.1:{port}"
        # No proxy from the environment: the address is this computer.
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            self.process = subprocess.Popen(
                [PROGRAM, "--address=127.0.0.1", f"--port={port}", *map(str, self.paths)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,  # stdout of this tool is the MCP channel
                stderr=subprocess.DEVNULL,
            )
        except OSError as e:
            raise ReaderError(f"cannot start {PROGRAM}: {e}") from e
        self._wait()

    def _wait(self) -> None:
        end = time.monotonic() + START_SECONDS
        while time.monotonic() < end:
            if self.process.poll() is not None:
                raise ReaderError(f"{PROGRAM} stopped; a reference file may be damaged")
            try:
                if self.get("/catalog/v2/root.xml") is not None:
                    return
            except ReaderError:
                pass  # not listening yet
            time.sleep(0.05)
        self.close()
        raise ReaderError(f"{PROGRAM} did not start in time")

    def close(self) -> None:
        self.process.terminate()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()

    def get(self, path: str) -> str | None:
        """The page at ``path``; None when there is no such page."""
        try:
            with self.opener.open(self.base + path, timeout=TIMEOUT) as answer:
                return answer.read(MAX_BYTES).decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            raise ReaderError(f"{PROGRAM} answered {e.code}") from e
        except OSError as e:
            raise ReaderError(f"{PROGRAM} did not answer: {e}") from e

    def search(self, book: Book, query: str, limit: int) -> list[tuple[str, str]]:
        """``(title, path inside the file)`` of the full-text hits."""
        params = urllib.parse.urlencode(
            {"pattern": query, "books.name": book.name, "format": "xml", "pageLength": limit}
        )
        page = self.get(f"/search?{params}")
        if page is None or "<!DOCTYPE" in page:  # no full-text index; never a DTD
            return []
        try:
            root = ET.fromstring(page)
        except ET.ParseError:
            return []
        prefix = f"/content/{book.name}/"
        hits = []
        for item in root.iter("item"):
            title = (item.findtext("title") or "").strip()
            link = urllib.parse.unquote(item.findtext("link") or "")
            if title and link.startswith(prefix):
                hits.append((title, link[len(prefix) :]))
        return hits[:limit]

    def suggest(self, book: Book, term: str) -> list[tuple[str, str]]:
        """``(title, path)`` of articles with ``term`` in their title."""
        params = urllib.parse.urlencode({"content": book.name, "term": term, "count": 20})
        try:
            rows = json.loads(self.get(f"/suggest?{params}") or "[]")
        except ValueError:
            return []
        if not isinstance(rows, list):
            return []
        return [
            (html.unescape(str(r.get("value", ""))), html.unescape(str(r["path"])))
            for r in rows
            if isinstance(r, dict) and r.get("kind") == "path" and r.get("path")
        ]

    def article(self, book: Book, path: str) -> str | None:
        return self.get(f"/raw/{urllib.parse.quote(book.name)}/content/{urllib.parse.quote(path)}")
