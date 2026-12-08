#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/check_news_sources.py (offline, no live network).

Every test writes a small catalog into a temporary folder, or uses the shipped
file. The ``--online`` path is exercised with a fake fetch function, never with
a real HTTP request.

Run: python3 tools/test_check_news_sources.py
"""

from __future__ import annotations

import io
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import check_news_sources as cn  # noqa: E402  (after sys.path.insert above)

HEADER = """# SPDX-License-Identifier: Apache-2.0
"""


def _row(
    *,
    ident: str,
    language: str,
    country: str = "ES",
    url: str | None = None,
    kind: str = "private",
    verified: str = "false",
    note: str = "Invented outlet for tests. Not a real feed.",
    name: str | None = None,
) -> str:
    feed = url or f"https://feeds.example.invalid/{ident}.xml"
    title = name or ident.replace("-", " ").title()

    def q(value: str) -> str:
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'

    return (
        "[[sources]]\n"
        f"id = {q(ident)}\n"
        f"name = {q(title)}\n"
        f"language = {q(language)}\n"
        f"country = {q(country)}\n"
        f"url = {q(feed)}\n"
        f"type = {q(kind)}\n"
        f"verified = {verified}\n"
        f"note = {q(note)}\n"
    )


def valid_catalog() -> str:
    """Two invented sources for each of the fifteen languages."""
    chunks = [HEADER]
    for lang in cn.catalog.LANGUAGES:
        slug = lang.replace("@", "-")
        chunks.append(_row(ident=f"{slug}-one", language=lang, country="ES"))
        chunks.append(_row(ident=f"{slug}-two", language=lang, country="PT"))
    return "\n".join(chunks) + "\n"


def write_catalog(text: str, folder: Path | None = None) -> Path:
    if folder is None:
        raise AssertionError("folder is required")
    path = folder / "sources.toml"
    path.write_text(text, encoding="utf-8")
    return path


def messages(path: Path) -> list[str]:
    return [p.message for p in cn.check_path(path)]


class TestShippedCatalog(unittest.TestCase):
    def test_shipped_catalog_passes_offline(self) -> None:
        problems = cn.check_path(cn.shipped_path())
        self.assertEqual(problems, [])

    def test_main_without_args_is_offline_and_succeeds(self) -> None:
        code = cn.main([])
        self.assertEqual(code, 0)

    def test_main_does_not_fetch_without_online_flag(self) -> None:
        called = []

        def boom(url: str):  # pragma: no cover - must not run
            called.append(url)
            raise AssertionError("offline check must not fetch")

        original = cn.default_fetch
        cn.default_fetch = boom  # type: ignore[assignment]
        try:
            self.assertEqual(cn.main([]), 0)
            self.assertEqual(called, [])
        finally:
            cn.default_fetch = original


class TestFormat(unittest.TestCase):
    def test_good_invented_catalog_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = write_catalog(valid_catalog(), Path(tmp))
            self.assertEqual(messages(path), [])

    def test_missing_file_is_an_error(self) -> None:
        path = Path("/tmp/does-not-exist-d134-news.toml")
        problems = cn.check_path(path)
        self.assertTrue(any("cannot read" in p.message for p in problems))

    def test_byte_order_mark_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sources.toml"
            path.write_bytes(b"\xef\xbb\xbf" + valid_catalog().encode("utf-8"))
            self.assertTrue(any("byte order mark" in m for m in messages(path)))

    def test_non_utf8_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sources.toml"
            path.write_bytes(b"# SPDX-License-Identifier: Apache-2.0\n\xff\xfe")
            self.assertTrue(any("UTF-8" in m for m in messages(path)))

    def test_missing_final_newline_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            text = valid_catalog().rstrip("\n")
            path = Path(tmp) / "sources.toml"
            path.write_text(text, encoding="utf-8")
            self.assertTrue(any("newline" in m for m in messages(path)))

    def test_missing_spdx_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            text = valid_catalog().replace(
                "SPDX-License-Identifier: Apache-2.0",
                "SPDX-License-Identifier: MIT",
            )
            path = write_catalog(text, Path(tmp))
            self.assertTrue(any("Apache-2.0" in m for m in messages(path)))

    def test_broken_toml_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = write_catalog(HEADER + "[[[nope\n", Path(tmp))
            self.assertTrue(any("cannot read" in m for m in messages(path)))


class TestPolicy(unittest.TestCase):
    def test_one_source_for_a_language_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            chunks = [HEADER]
            for lang in cn.catalog.LANGUAGES:
                slug = lang.replace("@", "-")
                chunks.append(_row(ident=f"{slug}-one", language=lang))
                if lang != "en":
                    chunks.append(_row(ident=f"{slug}-two", language=lang, country="PT"))
            path = write_catalog("".join(chunks) + "\n", Path(tmp))
            found = messages(path)
            self.assertTrue(any("language en must have" in m and "has 1" in m for m in found))
            self.assertFalse(any("language uk must have" in m for m in found))

    def test_five_sources_for_a_language_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            text = valid_catalog()
            extra = "".join(
                _row(ident=f"en-extra-{i}", language="en", country="IE") for i in (3, 4, 5)
            )
            path = write_catalog(text + extra, Path(tmp))
            found = messages(path)
            self.assertTrue(any("language en must have" in m and "has 5" in m for m in found))

    def test_unknown_language_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            text = valid_catalog() + _row(ident="xx-one", language="xx")
            path = write_catalog(text, Path(tmp))
            self.assertTrue(
                any("language xx is not in the catalog list" in m for m in messages(path))
            )

    def test_bad_id_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            text = valid_catalog().replace('id = "en-one"', 'id = "EN ONE"')
            path = write_catalog(text, Path(tmp))
            self.assertTrue(any("hyphenated token" in m for m in messages(path)))

    def test_bad_type_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            text = valid_catalog().replace(
                'id = "en-one"\nname = "En One"\nlanguage = "en"\ncountry = "ES"\n'
                'url = "https://feeds.example.invalid/en-one.xml"\ntype = "private"',
                'id = "en-one"\nname = "En One"\nlanguage = "en"\ncountry = "ES"\n'
                'url = "https://feeds.example.invalid/en-one.xml"\ntype = "state"',
            )
            path = write_catalog(text, Path(tmp))
            self.assertTrue(any("type must be public" in m for m in messages(path)))

    def test_russian_and_belarusian_hosts_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            text = valid_catalog().replace(
                "https://feeds.example.invalid/en-one.xml",
                "https://www.rt.com/rss",
            )
            path = write_catalog(text, Path(tmp))
            self.assertTrue(any("host www.rt.com is not allowed" in m for m in messages(path)))
            text = valid_catalog().replace(
                "https://feeds.example.invalid/en-two.xml",
                "https://news.example.by/rss",
            )
            path = write_catalog(text, Path(tmp))
            self.assertTrue(any("host news.example.by is not allowed" in m for m in messages(path)))
            text = valid_catalog().replace(
                "https://feeds.example.invalid/en-one.xml",
                "https://tass.com/rss",
            )
            path = write_catalog(text, Path(tmp))
            self.assertTrue(any("host tass.com is not allowed" in m for m in messages(path)))

    def test_blocked_country_and_language_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            text = valid_catalog().replace(
                'id = "en-one"\nname = "En One"\nlanguage = "en"\ncountry = "ES"',
                'id = "en-one"\nname = "En One"\nlanguage = "en"\ncountry = "RU"',
            )
            path = write_catalog(text, Path(tmp))
            self.assertTrue(any("country 'RU' is not allowed" in m for m in messages(path)))

    def test_missing_note_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            text = valid_catalog().replace(
                'note = "Invented outlet for tests. Not a real feed."',
                'note = ""',
                1,
            )
            path = write_catalog(text, Path(tmp))
            self.assertTrue(any("note about control is missing" in m for m in messages(path)))

    def test_duplicate_url_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            text = valid_catalog().replace(
                "https://feeds.example.invalid/en-two.xml",
                "https://feeds.example.invalid/en-one.xml",
            )
            path = write_catalog(text, Path(tmp))
            self.assertTrue(any("duplicate source URL" in m for m in messages(path)))

    def test_http_url_is_rejected_by_the_loader(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            text = valid_catalog().replace(
                "https://feeds.example.invalid/en-one.xml",
                "http://feeds.example.invalid/en-one.xml",
            )
            path = write_catalog(text, Path(tmp))
            self.assertTrue(any("https" in m for m in messages(path)))


class TestOnline(unittest.TestCase):
    def test_looks_like_feed_accepts_rss_and_atom_but_not_html(self) -> None:
        self.assertTrue(cn.looks_like_feed(b'<?xml version="1.0"?><rss version="2.0"></rss>'))
        self.assertTrue(cn.looks_like_feed(b'<feed xmlns="http://www.w3.org/2005/Atom"></feed>'))
        self.assertFalse(cn.looks_like_feed(b"<!DOCTYPE html><html><body>rss</body></html>"))
        self.assertFalse(cn.looks_like_feed(b""))
        self.assertFalse(cn.looks_like_feed(b"<html><rss>no</rss></html>"))
        self.assertFalse(cn.looks_like_feed(b"just a heading, not a feed"))
        self.assertFalse(cn.looks_like_feed(b'{"title": "not xml"}'))

    def test_online_check_uses_the_supplied_fetch_and_not_the_network(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = write_catalog(valid_catalog(), Path(tmp))
            items = cn.catalog.load_catalog_file(path)
            seen: list[str] = []

            def fake(url: str) -> tuple[int, str, str | None, bytes]:
                seen.append(url)
                return 200, url, "application/rss+xml", b"<rss version='2.0'></rss>"

            problems = cn.check_online(path, items, fetch=fake)
            self.assertEqual(problems, [])
            self.assertEqual(len(seen), len(items))
            self.assertTrue(all(u.startswith("https://") for u in seen))

    def test_online_check_reports_http_errors_and_html(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = write_catalog(valid_catalog(), Path(tmp))
            items = cn.catalog.load_catalog_file(path)

            def fake(url: str) -> tuple[int, str, str | None, bytes]:
                if "en-one" in url:
                    return 404, url, "text/html", b"<html>missing</html>"
                if "en-two" in url:
                    return 200, url, "text/html", b"<!DOCTYPE html><html>not a feed</html>"
                return 200, url, "application/rss+xml", b"<rss version='2.0'></rss>"

            found = [p.message for p in cn.check_online(path, items, fetch=fake)]
            self.assertTrue(any("en-one: HTTP 404" in m for m in found))
            self.assertTrue(
                any("en-two: response is not an RSS or Atom document" in m for m in found)
            )
            self.assertEqual(len(found), 2)

    def test_online_check_reports_fetch_failures(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = write_catalog(valid_catalog(), Path(tmp))
            items = cn.catalog.load_catalog_file(path)[:1]

            def fake(url: str) -> tuple[int, str, str | None, bytes]:
                raise TimeoutError("invented timeout")

            found = [p.message for p in cn.check_online(path, items, fetch=fake)]
            self.assertTrue(any("could not fetch" in m and "invented timeout" in m for m in found))

    def test_main_online_uses_fake_fetch_when_patched(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = write_catalog(valid_catalog(), Path(tmp))
            seen: list[str] = []

            def fake(url: str) -> tuple[int, str, str | None, bytes]:
                seen.append(url)
                return 200, url, "application/xml", b"  <?xml version='1.0'?><feed></feed>"

            original = cn.default_fetch
            cn.default_fetch = fake  # type: ignore[assignment]
            try:
                code = cn.main([str(path), "--online"])
            finally:
                cn.default_fetch = original
            self.assertEqual(code, 0)
            self.assertTrue(seen)

    def test_main_returns_one_when_the_catalog_is_bad(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = write_catalog(HEADER + "sources = []\n", Path(tmp))
            stderr = io.StringIO()
            old = sys.stderr
            sys.stderr = stderr
            try:
                code = cn.main([str(path)])
            finally:
                sys.stderr = old
            self.assertEqual(code, 1)
            self.assertIn("no sources", stderr.getvalue())

    def test_default_fetch_rejects_http_without_opening_the_network(self) -> None:
        with self.assertRaises(cn.catalog.CatalogError):
            cn.default_fetch("http://feeds.example.invalid/x.xml")

    def test_blocked_host_helper(self) -> None:
        self.assertTrue(cn.is_blocked_host("rt.com"))
        self.assertTrue(cn.is_blocked_host("www.rt.com"))
        self.assertTrue(cn.is_blocked_host("news.example.ru"))
        self.assertTrue(cn.is_blocked_host("www.belta.by"))
        self.assertFalse(cn.is_blocked_host("example.invalid"))
        self.assertFalse(cn.is_blocked_host("pravda.com.ua"))
        self.assertFalse(cn.is_blocked_host("fruit.com"))


class TestHelpers(unittest.TestCase):
    def test_host_of_reads_the_hostname(self) -> None:
        self.assertEqual(cn.host_of("https://WWW.Example.INVALID/rss"), "www.example.invalid")
        self.assertEqual(cn.host_of("https://example.invalid:443/a"), "example.invalid")


if __name__ == "__main__":
    unittest.main()
