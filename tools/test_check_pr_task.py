#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Which pull request descriptions name a task (tools/check_pr_task.py)."""

import unittest
from unittest import mock

import check_pr_task

REPO = "StDenis1980/VilnaOS"


class CheckPrTaskTest(unittest.TestCase):
    def numbers(self, body):
        return check_pr_task.task_numbers(body, REPO)

    def test_task_lines(self):
        self.assertEqual(self.numbers("Задача: #806"), [806])
        self.assertEqual(self.numbers("x\r\n**Задачі:** #1, #2\r\n"), [1, 2])
        self.assertEqual(self.numbers("- Closes #5."), [5])
        self.assertEqual(self.numbers(f"Refs https://github.com/{REPO}/issues/7"), [7])

    def test_not_a_task(self):
        for body in (
            "",
            "Поруч із #793 і так далі",
            "Задача: #",
            "<!--\nЗадача: #1\n-->",
            "Refs other/repo#5",
            "Refs https://github.com/other/repo/issues/5",
        ):
            self.assertEqual(self.numbers(body), [], body)

    def test_a_pull_request_number_is_not_a_task(self):
        with (
            mock.patch.object(check_pr_task, "is_issue", lambda n, *_: n == 2),
            mock.patch("builtins.print"),
        ):
            for body, code in (("Задача: #1", 1), ("Задача: #1, #2", 0)):
                with mock.patch.dict("os.environ", {"PR_BODY": body}):
                    self.assertEqual(check_pr_task.main(), code, body)


if __name__ == "__main__":
    unittest.main()
