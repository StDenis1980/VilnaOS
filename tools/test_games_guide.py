#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the games guide: docs/games.md, docs/games.uk.md, docs/games.es.md.

The three files must say the same thing (headings, commands, sources), every
section must link to where its statements can be checked, nothing may promise
speed or name a price, and what the guide says about the Vilna image must stay
true of the image files (Vulkan drivers in and steam-devices only in the games set, GameMode, 32-bit
libraries and the closed NVIDIA driver out). Nothing here uses the network.

Run: python3 tools/test_games_guide.py
"""

from __future__ import annotations

import re
import sys
import tomllib
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
sys.path.insert(0, str(ROOT / "tools"))

import check_thirdparty_repos  # after sys.path.insert above

FILES = {"en": DOCS / "games.md", "uk": DOCS / "games.uk.md", "es": DOCS / "games.es.md"}
NOT_TESTED = {
    "en": "not tested on Vilna",
    "uk": "не перевірено на Вільній",
    "es": "no probado en Vilna",
}
PATTERNS = ROOT / "obs" / "packages" / "patterns-vilna" / "patterns-vilna.spec"
PICKS = ROOT / "obs" / "packages" / "vilna-software-picks" / "picks.toml"
SHOWCASE = ROOT / "obs" / "packages" / "vilna-store-content" / "showcase.toml"

HEADING = re.compile(r"^(#{1,6}) (.+)$", re.MULTILINE)
FENCE = re.compile(r"^~~~(\w*)\n(.*?)^~~~$".replace("~", "\u0060"), re.MULTILINE | re.DOTALL)
LINK = re.compile(r"\]\(([^)\s]+)\)")
# Words that promise speed or a gain, in the three languages.
PROMISES = re.compile(
    r"\b(faster|fastest|boost\w*|better performance|more fps|\d+\s*fps|"
    r"швидш\w*|приріст\w*|прискор\w*|продуктивніш\w*|"
    r"más rápid\w*|mejor rendimiento|acelera\w*)\b",
    re.IGNORECASE,
)
PRICES = re.compile(
    r"[€$£₴]\s*\d|\d\s*[€$£₴]|\b\d+([.,]\d+)?\s*(eur|euro|usd|uah|грн|гривень|dólares)\b"
    r"|\b(price|ціна|ціни|precio|безкоштовн\w*|free of charge|gratis)\b",
    re.IGNORECASE,
)


def text(lang: str) -> str:
    return FILES[lang].read_text(encoding="utf-8")


def sections(body: str) -> list[str]:
    """The body of every second-level section."""
    parts = re.split(r"^## .+$", body, flags=re.MULTILINE)
    return parts[1:]


def without_code(body: str) -> str:
    return FENCE.sub("", body)


class SameInThreeLanguages(unittest.TestCase):
    def test_headings(self) -> None:
        shapes = {
            lang: [
                (len(h), n) for n, (h, _t) in enumerate(HEADING.findall(without_code(text(lang))))
            ]
            for lang in FILES
        }
        self.assertEqual(shapes["en"], shapes["uk"])
        self.assertEqual(shapes["en"], shapes["es"])
        numbers = {
            lang: [t.split(".")[0] for _h, t in HEADING.findall(text(lang)) if _h == "##"]
            for lang in FILES
        }
        self.assertEqual(numbers["en"], [str(n) for n in range(1, 9)])
        self.assertEqual(numbers["en"], numbers["uk"])
        self.assertEqual(numbers["en"], numbers["es"])

    def test_code_blocks_are_the_same(self) -> None:
        blocks = {lang: FENCE.findall(text(lang)) for lang in FILES}
        self.assertTrue(blocks["en"])
        self.assertEqual(blocks["en"], blocks["uk"])
        self.assertEqual(blocks["en"], blocks["es"])

    def test_same_sources(self) -> None:
        names = {p.name for p in FILES.values()}
        links = {
            lang: sorted(set(LINK.findall(text(lang))) - names)  # the language links differ
            for lang in FILES
        }
        self.assertEqual(links["en"], links["uk"])
        self.assertEqual(links["en"], links["es"])

    def test_language_links(self) -> None:
        for lang in FILES:
            with self.subTest(lang=lang):
                line = text(lang).splitlines()[3]
                others = {p.name for other, p in FILES.items() if other != lang}
                self.assertEqual(set(LINK.findall(line)), others)

    def test_not_tested_as_often_in_each_language(self) -> None:
        counts = {lang: text(lang).count(NOT_TESTED[lang]) for lang in FILES}
        self.assertGreater(counts["en"], 0)
        self.assertEqual(len(set(counts.values())), 1, counts)


class Sources(unittest.TestCase):
    def test_every_section_links_a_source(self) -> None:
        # a public page, or a file of this repository (an ADR, the image pattern)
        for lang in FILES:
            for n, body in enumerate(sections(text(lang)), 1):
                with self.subTest(lang=lang, section=n):
                    self.assertTrue(LINK.search(body), "no source")

    def test_links_are_https_or_files_of_the_repo(self) -> None:
        for lang in FILES:
            for target in LINK.findall(text(lang)):
                with self.subTest(lang=lang, target=target):
                    if "://" in target:
                        self.assertTrue(target.startswith("https://"))
                    else:
                        self.assertTrue((DOCS / target.split("#")[0]).resolve().is_file())


class NoPromises(unittest.TestCase):
    def test_no_speed_promises_and_no_prices(self) -> None:
        for lang in FILES:
            prose = without_code(text(lang))
            with self.subTest(lang=lang):
                self.assertIsNone(PROMISES.search(prose))
                self.assertIsNone(PRICES.search(prose))

    def test_the_patterns_catch_what_they_should(self) -> None:
        for bad in (
            "runs faster",
            "5 FPS more",
            "працює швидше",
            "más rápido",
            "mejor rendimiento",
        ):
            self.assertIsNotNone(PROMISES.search(bad), bad)
        # words only: no amount of money appears even in the tests
        for bad in ("price", "ціна", "precio", "gratis"):
            self.assertIsNotNone(PRICES.search(bad), bad)


class TrueOfTheImage(unittest.TestCase):
    """What the guide says about the image stays true of the image files."""

    @classmethod
    def setUpClass(cls) -> None:
        spec = PATTERNS.read_text(encoding="utf-8").split("%package games")[0]  # the image
        cls.requires = set(re.findall(r"^(?:Requires|Recommends):\s*(\S+)", spec, re.MULTILINE))

    def test_vulkan_drivers_are_in_and_steam_devices_is_not(self) -> None:
        for name in ("libvulkan_intel", "libvulkan_radeon", "libvulkan_nouveau"):
            self.assertIn(name, self.requires)
        self.assertNotIn("steam-devices", self.requires)

    def test_gamemode_32_bit_and_closed_nvidia_are_out(self) -> None:
        self.assertFalse({n for n in self.requires if "gamemode" in n.lower()})
        self.assertFalse({n for n in self.requires if n.endswith(("-32bit", ".i586", ".i686"))})
        self.assertFalse({n for n in self.requires if check_thirdparty_repos.is_closed_driver(n)})
        self.assertTrue(check_thirdparty_repos.is_closed_driver("nvidia-video-G06"))

    def test_store_facts(self) -> None:
        picks = {a["id"]: a for a in tomllib.loads(PICKS.read_text(encoding="utf-8"))["app"]}
        slots = tomllib.loads(SHOWCASE.read_text(encoding="utf-8"))["slot"]
        for app_id in ("com.heroicgameslauncher.hgl", "net.lutris.Lutris"):
            with self.subTest(app=app_id):
                self.assertEqual(picks[app_id]["category"], "games")
                for lang in FILES:
                    row = next(
                        line for line in text(lang).splitlines() if app_id in line and "|" in line
                    )
                    self.assertIn(picks[app_id]["license"], row)
        steam = "com.valvesoftware.Steam"
        self.assertNotIn(steam, picks)
        self.assertTrue(any(s["app"] == steam and s["kind"] == "editorial" for s in slots))

    def test_commands_are_only_flatpak_and_ls(self) -> None:
        for lang_tag, body in FENCE.findall(text("en")):
            if lang_tag != "sh":
                continue
            for line in body.splitlines():
                self.assertRegex(line, r"^(flatpak (install flathub|list|override --user) |ls )")


if __name__ == "__main__":
    unittest.main()
