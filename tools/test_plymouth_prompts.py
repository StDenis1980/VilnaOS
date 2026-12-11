# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Vilna contributors
"""The disk prompt texts: every language of the theme script has all four."""

import importlib.util
import re
import unittest
from pathlib import Path

PLYMOUTH = Path(__file__).resolve().parents[1] / "image" / "plymouth"


def load_make_theme():
    spec = importlib.util.spec_from_file_location("make_theme", PLYMOUTH / "make_theme.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class PromptTexts(unittest.TestCase):
    def test_every_language_of_the_script_has_all_texts(self):
        script = (PLYMOUTH / "vilna.script").read_text(encoding="utf-8")
        codes = set(re.findall(r'LANGS\[\d+\] = "([a-z]+)"', script))
        prompts = load_make_theme().PROMPTS
        self.assertTrue(codes)
        self.assertEqual(codes, set(prompts))
        for code, texts in prompts.items():
            self.assertEqual(len(texts), 4, code)
            self.assertTrue(all(t.strip() for t in texts), code)

    def test_the_script_asks_for_the_pictures_the_build_draws(self):
        script = (PLYMOUTH / "vilna.script").read_text(encoding="utf-8")
        kinds = set(re.findall(r'return "(pass|key|recovery)"', script)) | {"wrong"}
        self.assertEqual(kinds, set(load_make_theme().PROMPT_KINDS))


if __name__ == "__main__":
    unittest.main()
