#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for thirdparty/web-window (no GTK, no network).

Run: python3 tools/test_web_window.py
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "thirdparty" / "web-window"))

import webwindow  # noqa: E402

BIBLE = ["bible.com", "youversion.com"]


class LinksTest(unittest.TestCase):
    def test_site_and_sign_in_stay_in_the_window(self):
        for uri in (
            "https://www.bible.com/bible/1/JHN.3",
            "https://accounts.google.com/o/oauth2/auth",
            "https://appleid.apple.com/auth/authorize",
            "about:blank",
        ):
            self.assertFalse(webwindow.opens_outside(uri, BIBLE), uri)

    def test_other_sites_open_in_the_browser(self):
        for uri in (
            "https://example.org/",
            "https://notbible.com/",
            "https://bible.com.example.org/",
            "https://bible.com@example.org/",
            "https://www.google.com/search?q=x",
            "mailto:help@example.org",
        ):
            self.assertTrue(webwindow.opens_outside(uri, BIBLE), uri)

    def test_app_links_are_not_loaded_as_pages(self):
        self.assertTrue(webwindow.loadable("https://www.bible.com/"))
        for uri in ("intent://open#Intent;end", "youversion://bible", "mailto:help@example.org"):
            self.assertFalse(webwindow.loadable(uri), uri)

    def test_the_start_address_must_be_https_on_the_site(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "site.json"
            for url in ("http://www.bible.com/", "https://example.org/"):
                path.write_text(json.dumps({"url": url, "hosts": BIBLE}))
                with self.assertRaises(ValueError):
                    webwindow.load_site(path)


class ProgramsTest(unittest.TestCase):
    def test_both_programs_start_on_their_own_site_under_their_own_id(self):
        for folder in ("sabbath-school", "youversion"):
            site = webwindow.load_site(ROOT / "thirdparty" / folder / "site.json")
            self.assertTrue((ROOT / "thirdparty" / folder / f"{site['id']}.yml").is_file())


class TranslationTest(unittest.TestCase):
    strings = json.loads((ROOT / "thirdparty" / "web-window" / "strings.json").read_text(encoding="utf-8"))

    def test_every_language_has_every_string(self):
        self.assertEqual(len(self.strings), 14)
        for language, found in self.strings.items():
            self.assertEqual(found.keys(), self.strings["uk"].keys(), language)

    def test_the_persons_language_wins(self):
        def back(*languages):
            return webwindow.translate(self.strings, list(languages), "Back")

        self.assertEqual(back("uk_UA.UTF-8", "uk", "C"), self.strings["uk"]["Back"])
        self.assertEqual(back("ca_ES.UTF-8@valencia", "ca"), self.strings["ca@valencia"]["Back"])
        self.assertEqual(back("en_US.UTF-8", "uk"), "Back")
        self.assertEqual(back("C"), "Back")


if __name__ == "__main__":
    unittest.main()
