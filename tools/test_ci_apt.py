#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests of tools/ci_apt.py. Nothing is installed."""

from __future__ import annotations

import subprocess
import unittest

import ci_apt


class CiAptTest(unittest.TestCase):
    def fake(self, codes: list[int]):
        calls: list[list[str]] = []

        def run(command: list[str]) -> subprocess.CompletedProcess:
            calls.append(command)
            return subprocess.CompletedProcess(command, codes.pop(0) if codes else 0)

        return calls, run

    def test_a_hung_update_is_tried_again(self) -> None:
        calls, run = self.fake([124])  # timeout's exit code
        self.assertEqual(ci_apt.install(["pkg"], run, lambda _: None), 0)
        self.assertIn("dpkg", calls[1])
        self.assertIn("pkg", calls[-1])

    def test_it_gives_up(self) -> None:
        calls, run = self.fake([1] * 20)
        self.assertEqual(ci_apt.install(["pkg"], run, lambda _: None), 1)
        self.assertEqual(sum("update" in c for c in calls), ci_apt.TRIES)

    def test_every_call_has_a_limit(self) -> None:
        calls, run = self.fake([1] * 20)
        ci_apt.install(["pkg"], run, lambda _: None)
        self.assertTrue(all("timeout" in c for c in calls))


if __name__ == "__main__":
    unittest.main()
