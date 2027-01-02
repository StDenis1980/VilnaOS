#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/check_design_tokens.py.

Each test changes one file in a copy of the checked files and expects the
checker to name it.

Run: python3 tools/test_check_design_tokens.py
"""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_design_tokens as checker  # noqa: E402

FILES = sorted({
    *(path for path, *_ in checker.RULES),
    f"{checker.SYSTEM}/tokens.json",
    f"{checker.SYSTEM}/README.md",
    f"{checker.STYLE}/vilna-dark.css",
    f"{checker.INSTALLER}/installer-light.css",
    f"{checker.INSTALLER}/installer-dark.css",
    f"{checker.EXTENSION}/lib/windowMotion.js",
    f"{checker.EXTENSION}/lib/widgetLook.js",
    "docs/design/brief.md",
    "docs/design/motion/tokens.json",
    "image/plymouth/make_theme.py",
})


class DesignTokens(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name in FILES:
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(checker.ROOT / name, target)

    def change(self, name, old, new):
        path = self.root / name
        text = path.read_text(encoding="utf-8")
        self.assertIn(old, text)
        path.write_text(text.replace(old, new, 1), encoding="utf-8")

    def assert_reports(self, *words):
        errors = checker.check(self.root)
        self.assertTrue(any(all(w in e for w in words) for e in errors), errors)

    def test_the_repository_agrees(self):
        self.assertEqual(checker.check(self.root), [])

    def test_a_changed_window_colour(self):
        self.change(f"{checker.STYLE}/vilna-dark.css", "#A9B6CC", "#A9B6CD")
        self.assert_reports("vilna-dark.css", "vilna_muted")

    def test_a_new_window_colour_without_a_token(self):
        self.change(f"{checker.STYLE}/vilna-dark.css", "@define-color vilna_muted",
                    "@define-color vilna_new #000000;\n@define-color vilna_muted")
        self.assert_reports("no token color.window.dark.vilna_new")

    def test_a_changed_installer_surface(self):
        self.change(f"{checker.INSTALLER}/installer-light.css", "#FFFDF8", "#FFFFFF")
        self.assert_reports("installer-light.css", "card_bg_color")

    def test_a_changed_rule_of_the_shell(self):
        self.change(checker.SHELL, "color: #13213a;", "color: #000000;")
        self.assert_reports("stylesheet.css", "color.shell.light.text")

    def test_a_removed_rule(self):
        self.change(checker.SITE, "--muted:", "--quiet:")
        self.assert_reports("site.css", "--muted", "missing")

    def test_changed_motion(self):
        self.change(f"{checker.EXTENSION}/lib/windowMotion.js", "PANEL = 280", "PANEL = 300")
        self.assert_reports("windowMotion.js", "motion.panel")

    def test_a_document_row_that_went_stale(self):
        self.change(f"{checker.SYSTEM}/README.md", "`#7DA3FF`", "`#5B8CFF`")
        self.assert_reports("README.md", "color.window.dark.vilna_link")


if __name__ == "__main__":
    unittest.main()
