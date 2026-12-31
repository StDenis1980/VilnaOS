#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The words after a background update (obs/packages/vilna-branding/vilna-update-notice)."""

import importlib.machinery
import importlib.util
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "obs/packages/vilna-branding/vilna-update-notice"
LOADER = importlib.machinery.SourceFileLoader("vilna_update_notice", str(SCRIPT))
notice = importlib.util.module_from_spec(importlib.util.spec_from_loader(LOADER.name, LOADER))
LOADER.exec_module(notice)

LANGUAGES = "uk en es pl de fr it ro cs lt ca ca@valencia gl eu pt".split()


class UpdateNoticeTest(unittest.TestCase):
    def test_all_15_languages_without_jargon(self):
        self.assertEqual(sorted(notice.TEXT), sorted(LANGUAGES))
        jargon = ("btrfs", "snapshot", "snapper", "transactional", "rollback", "знімок", "знімк")
        for code, texts in notice.TEXT.items():
            self.assertEqual(len(texts), 6, code)
            for text in texts + notice.DEFERRED[code] + notice.SIZE[code]:
                self.assertTrue(text.strip(), code)
                self.assertFalse([w for w in jargon if w in text.lower()], f"{code}: {text}")

    def test_the_language_of_the_messages_wins(self):
        for environment, code in (
            ({"LANG": "uk_UA.UTF-8"}, "uk"),
            ({"LANG": "en_US.UTF-8", "LC_MESSAGES": "de_DE.UTF-8"}, "de"),
            ({"LANG": "uk_UA.UTF-8", "LANGUAGE": "ja:es"}, "es"),
            ({"LANG": "ca_ES.UTF-8@valencia"}, "ca@valencia"),
            ({"LANG": "C.UTF-8", "LANGUAGE": "uk"}, "en"),
            ({"LANG": "ja_JP.UTF-8"}, "en"),
            ({}, "en"),
        ):
            self.assertEqual(notice.language(environment), code, environment)

    def test_only_a_ready_update_offers_a_restart(self):
        self.assertIn("restart", notice.notification("success", "uk")[2])
        self.assertEqual(notice.notification("failure", "uk")[2], [])
        self.assertNotEqual(
            notice.notification("failure", "uk")[0], notice.notification("success", "uk")[0]
        )

    def test_a_long_wait_is_said_once_a_week(self):
        now = 100 * notice.DAY
        old = now - notice.DEFERRED_AFTER
        self.assertTrue(notice.deferred_due(old, 0, now))
        self.assertFalse(notice.deferred_due(now - notice.DAY, 0, now))
        self.assertFalse(notice.deferred_due(old, now - notice.DAY, now))
        self.assertTrue(notice.deferred_due(old, now - notice.DEFERRED_REPEAT, now))

    def test_the_long_wait_has_words_in_all_languages(self):
        self.assertEqual(sorted(notice.DEFERRED), sorted(LANGUAGES))
        for code, texts in notice.DEFERRED.items():
            self.assertEqual(len(texts), 5, code)
            self.assertTrue(all(text.strip() for text in texts), code)

    def test_the_size_has_words_in_all_languages(self):
        self.assertEqual(sorted(notice.SIZE), sorted(LANGUAGES))
        for code, texts in notice.SIZE.items():
            self.assertEqual(len(texts), 8, code)
            self.assertTrue(all(text.strip() for text in texts), code)
            self.assertIn("{size}", texts[3], code)

    def test_the_size_is_told_and_the_update_offered(self):
        title, _, offer = notice.size_answer("1234000000 512\n", "uk")
        self.assertIn("1,2 ГБ", title)
        self.assertTrue(offer)
        self.assertIn("35 MB", notice.size_answer("34100000 3", "de")[0])

    def test_nothing_to_update_offers_nothing(self):
        self.assertFalse(notice.size_answer("0 0", "en")[2])

    def test_a_failed_check_still_offers_the_update(self):
        for text in ("error", "", "12"):
            title, _, offer = notice.size_answer(text, "en")
            self.assertEqual(title, notice.SIZE["en"][6], text)
            self.assertTrue(offer, text)


if __name__ == "__main__":
    unittest.main()
