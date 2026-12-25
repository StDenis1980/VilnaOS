#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests of check_upstream.py, without the network."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_upstream  # noqa: E402

COMMIT = "a" * 40


class CheckUpstreamTest(unittest.TestCase):
    def test_a_branch_address_on_hugging_face_is_refused(self) -> None:
        with mock.patch.object(check_upstream, "exists") as exists:
            with self.assertRaises(ValueError):
                check_upstream.check("https://huggingface.co/o/r/resolve/main/f", "f", "", Path())
        exists.assert_not_called()

    def test_a_pinned_model_is_not_downloaded(self) -> None:
        url = f"https://huggingface.co/o/r/resolve/{COMMIT}/f"
        with mock.patch.object(check_upstream, "exists") as exists:
            with mock.patch.object(check_upstream.fetch_sources, "fetch") as fetch:
                check_upstream.check(url, "f", "", Path())
        exists.assert_called_once_with(url)
        fetch.assert_not_called()

    def test_a_changed_file_fails_the_run(self) -> None:
        def changed(*_args: object) -> None:
            raise SystemExit("SHA-256 differs")

        with mock.patch.object(check_upstream.fetch_sources, "fetch", changed):
            with mock.patch.object(check_upstream, "exists"):
                self.assertEqual(check_upstream.main(), 1)


if __name__ == "__main__":
    unittest.main()
