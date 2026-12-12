#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/indexnow.py. Run: python3 tools/test_indexnow.py"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import indexnow  # noqa: E402

KEY = "0123456789abcdef0123456789abcdef"


class KeyFile(unittest.TestCase):
    def test_the_site_has_exactly_one_valid_key(self) -> None:
        self.assertRegex(indexnow.find_key(indexnow.PUBLIC), r"^[0-9a-f]{32}$")

    def test_key_text_must_match_the_name(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / f"{KEY}.txt").write_text("something else", encoding="utf-8")
            with self.assertRaises(indexnow.IndexNowError):
                indexnow.find_key(Path(tmp))


class Payload(unittest.TestCase):
    def test_sitemap_pages_are_sent_with_the_key_location(self) -> None:
        urls = indexnow.sitemap_urls(indexnow.PUBLIC / "sitemap.xml")
        body = indexnow.payload(KEY, urls)
        self.assertIn("https://vilnaos.com/", body["urlList"])
        self.assertEqual(body["keyLocation"], f"https://vilnaos.com/{KEY}.txt")

    def test_other_hosts_are_refused(self) -> None:
        with self.assertRaises(indexnow.IndexNowError):
            indexnow.payload(KEY, ["https://example.org/"])


if __name__ == "__main__":
    unittest.main()
