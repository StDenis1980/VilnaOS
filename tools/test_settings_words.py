#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests of the everyday words for the search of GNOME Settings.

Run: python3 tools/test_settings_words.py
"""

from __future__ import annotations

import configparser
import importlib.machinery
import importlib.util
import tempfile
import tomllib
import unittest
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent.parent / "obs" / "packages" / "vilna-branding"
loader = importlib.machinery.SourceFileLoader("settings_words", str(PACKAGE / "vilna-settings-words"))
module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(module)
WORDS = tomllib.loads((PACKAGE / "vilna-settings-words.toml").read_text(encoding="utf-8"))

# Shaped like the panel files of Tumbleweed.
PANEL = """[Desktop Entry]
Name=Mouse & Touchpad
Keywords[uk]=Миша;Вказівник;
Keywords[ca@valencia]=Ratolí;
Keywords=Trackpad;Pointer;
X-Other=1

[Desktop Action other]
Keywords=left;
"""


def keywords(text: str) -> dict[str, list[str]]:
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str
    parser.read_string(text)
    return {
        key: value.rstrip(";").split(";")
        for key, value in parser["Desktop Entry"].items()
        if key.startswith("Keywords")
    }


class SettingsWords(unittest.TestCase):
    def test_words_reach_every_language(self) -> None:
        text = module.add_words(PANEL, WORDS["mouse"])
        got = keywords(text)
        self.assertIn("мишка", got["Keywords[uk]"])
        self.assertIn("Миша", got["Keywords[uk]"])
        # Settings matches the start of a keyword, so every word stands alone.
        self.assertLess({"Ratolí", "tàctil"}, set(got["Keywords[ca@valencia]"]))
        self.assertIn("touchpad", got["Keywords"])
        # A language the file had no keywords in keeps the English ones.
        self.assertLess({"Trackpad", "gładzik"}, set(got["Keywords[pl]"]))
        # "ca" is served by ca@valencia alone here: no second line.
        self.assertNotIn("Keywords[ca]", got)
        self.assertIn("[Desktop Action other]\nKeywords=left;\n", text)

    def test_words_behind_an_elided_article(self) -> None:
        self.assertIn("escriptori", module.split(["canviar la imatge de l'escriptori"]))

    def test_second_run_changes_nothing(self) -> None:
        once = module.add_words(PANEL, WORDS["mouse"])
        self.assertEqual(module.add_words(once, WORDS["mouse"]), once)

    def test_one_broken_panel_does_not_stop_the_others(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "gnome-wifi-panel.desktop").write_bytes(b"\xff\xfe")
            (root / "gnome-mouse-panel.desktop").write_text(PANEL, encoding="utf-8")
            (root / "gnome-mouse-panel.desktop").chmod(0o644)
            code = module.main(["--words", str(PACKAGE / "vilna-settings-words.toml"), "--applications", folder])
            self.assertEqual(code, 1)
            panel = root / "gnome-mouse-panel.desktop"
            self.assertIn("мишка", panel.read_text(encoding="utf-8"))
            self.assertEqual(panel.stat().st_mode & 0o777, 0o644)
            self.assertEqual(len(list(root.iterdir())), 2)

    def test_the_list(self) -> None:
        for panel, languages in WORDS.items():
            with self.subTest(panel=panel):
                self.assertEqual(set(languages), {"uk", "es", "ca", "pl", "de", "fr", "en"})
                for word in (w for words in languages.values() for w in words):
                    self.assertEqual(word, word.strip())
                    self.assertFalse(set(word) & set(";\\\n"), word)


if __name__ == "__main__":
    unittest.main()
