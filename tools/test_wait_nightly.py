#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Uploads to the test channel wait for a nightly run that may promote it."""

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "obs" / "tools"))
import wait_nightly


def run(status="in_progress", event="schedule", branch="main", hours_ago=1, rid=1):
    created = datetime.now(timezone.utc) - timedelta(hours=hours_ago)
    return {
        "id": rid,
        "status": status,
        "event": event,
        "head_branch": branch,
        "created_at": created.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


class Clock:
    """Time that only sleeping moves."""

    seconds = 0.0

    def now(self):
        return self.seconds

    def sleep(self, seconds):
        self.seconds += seconds


class WaitNightly(unittest.TestCase):
    def test_only_a_run_that_may_promote_holds_the_upload(self):
        runs = [
            run(rid=1),
            run(rid=2, status="queued", event="workflow_dispatch"),
            run(rid=3, status="completed"),
            run(rid=4, event="pull_request"),
            run(rid=5, branch="feature"),
            run(rid=6, hours_ago=20),
        ]
        self.assertEqual(wait_nightly.running(runs, datetime.now(timezone.utc)), [1, 2])

    def test_it_goes_on_once_the_run_has_finished(self):
        answers = [[run()], [run(status="completed")]]
        self.assertTrue(
            wait_nightly.wait(10, fetch=lambda: answers.pop(0), sleep=lambda _: None)
        )
        self.assertEqual(answers, [])

    def test_a_stuck_run_or_a_silent_github_does_not_block_for_ever(self):
        def broken():
            raise OSError("no answer")

        for fetch in (lambda: [run()], broken):
            clock = Clock()
            self.assertFalse(
                wait_nightly.wait(10, fetch=fetch, clock=clock.now, sleep=clock.sleep)
            )
            self.assertGreaterEqual(clock.seconds, 600)


if __name__ == "__main__":
    unittest.main()
