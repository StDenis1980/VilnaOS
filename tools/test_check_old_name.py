#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/check_old_name.py.

Run: python3 tools/test_check_old_name.py
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_old_name as con  # noqa: E402  (after sys.path.insert above)


class ProblemsTests(unittest.TestCase):
    def test_the_old_name_in_any_case_is_an_error(self) -> None:
        for text in ("Herkos asks", "systemctl status herkosd", "HERKOS_SOCKET=1"):
            with self.subTest(text=text):
                self.assertEqual(len(con.problems({"x/a.py": text})), 1)

    def test_allowed_files_and_change_logs_are_left_alone(self) -> None:
        files = {
            "obs/packages/sandro/sandro.spec": "Obsoletes: herkos < 0.2",
            "obs/packages/gloxi/gloxi.changes": "- through herkosd",
        }
        self.assertEqual(con.problems(files), [])

    def test_the_new_name_is_fine(self) -> None:
        self.assertEqual(con.problems({"a.md": "Sandro asks; sandrod"}), [])

    def test_the_repository_has_no_old_name_left(self) -> None:
        self.assertEqual(con.problems(con.tracked_texts()), [])


if __name__ == "__main__":
    unittest.main()
