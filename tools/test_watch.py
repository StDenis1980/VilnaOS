#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/watch.py: the quiet time and when the issue is written.

Run: python3 tools/test_watch.py
"""

from __future__ import annotations

import datetime as dt
import os
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import watch  # after sys.path.insert above

UTC = dt.timezone.utc


def at(text: str) -> dt.datetime:
    return dt.datetime.fromisoformat(text).astimezone(UTC)


class QuietTime(unittest.TestCase):
    def test_saturday_midday_is_quiet_and_weekdays_are_not(self):
        self.assertTrue(watch.in_quiet_time(at("2026-12-12T12:00:00+01:00")))
        self.assertFalse(watch.in_quiet_time(at("2026-12-09T12:00:00+01:00")))
        self.assertFalse(watch.in_quiet_time(at("2026-12-13T09:00:00+01:00")))

    def test_it_starts_before_friday_sunset_and_ends_after_saturday_sunset(self):
        friday = watch.sunset_utc(dt.date(2026, 12, 11))
        saturday = watch.sunset_utc(dt.date(2026, 12, 12))
        self.assertFalse(watch.in_quiet_time(friday - dt.timedelta(hours=1)))
        self.assertTrue(watch.in_quiet_time(friday))
        self.assertTrue(watch.in_quiet_time(saturday))
        self.assertFalse(watch.in_quiet_time(saturday + dt.timedelta(hours=1)))

    def test_sunset_is_later_in_summer(self):
        winter = watch.sunset_utc(dt.date(2026, 12, 11)).time()
        summer = watch.sunset_utc(dt.date(2026, 6, 26)).time()
        self.assertGreater(summer, winter)


class Report(unittest.TestCase):
    def setUp(self):
        os.environ["GITHUB_REPOSITORY"] = "x/y"
        self.calls: list[tuple] = []
        self.issues: list[dict] = []
        self._gh = watch.gh

        def fake(*args, data=None):
            self.calls.append((args, data))
            if args[0].endswith("state=open&per_page=10"):
                return self.issues
            return None

        watch.gh = fake

    def tearDown(self):
        watch.gh = self._gh

    RED = [{"id": "site", "level": "crit", "ok": False, "detail": "down"}]
    GREEN = [{"id": "site", "level": "crit", "ok": True, "detail": "up"}]
    WEEKDAY = at("2026-12-09T12:00:00+01:00")
    SATURDAY = at("2026-12-12T12:00:00+01:00")

    def test_nothing_is_written_in_the_quiet_time_even_for_critical(self):
        watch.report(self.RED, self.SATURDAY)
        self.assertEqual(self.calls, [])

    def test_a_red_check_opens_one_issue_and_green_closes_it(self):
        watch.report(self.RED, self.WEEKDAY)
        self.assertTrue(any(a[0].endswith("/issues") and d for a, d in self.calls))
        self.issues = [{"number": 7, "body": watch.body_for(self.RED)}]
        self.calls.clear()
        watch.report(self.RED, self.WEEKDAY)  # nothing new: no noise
        self.assertEqual([c for c in self.calls if c[1]], [])
        watch.report(self.GREEN, self.WEEKDAY)
        self.assertTrue(any(d and d.get("state") == "closed" for _, d in self.calls))

    def test_info_checks_never_alert(self):
        info = [{"id": "huggingface", "level": "info", "ok": False, "detail": "slow"}]
        watch.report(info, self.WEEKDAY)
        self.assertEqual([c for c in self.calls if c[1]], [])


if __name__ == "__main__":
    unittest.main()
