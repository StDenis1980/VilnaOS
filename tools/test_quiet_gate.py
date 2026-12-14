#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/quiet_gate.py: nothing goes out in the quiet time, one summary after it.

Run: python3 tools/test_quiet_gate.py
"""

from __future__ import annotations

import datetime as dt
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import quiet_gate as qg  # after sys.path.insert above
import watch

UTC = dt.timezone.utc
SATURDAY_NOON = dt.datetime(2026, 12, 12, 11, 0, tzinfo=UTC)
TUESDAY_NOON = dt.datetime(2026, 12, 8, 11, 0, tzinfo=UTC)
CONF = {"NTFY_TOKEN": "x"}


def alert(name="Chat", status=qg.DOWN, msg="timeout", when=SATURDAY_NOON):
    return qg.read_alert({"monitor": {"name": name}, "heartbeat": {"status": status, "msg": msg}}, when)


class Gate(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.queue = Path(self.dir.name) / "queue.jsonl"
        self.sent: list[dict] = []

    def tearDown(self):
        self.dir.cleanup()

    def send(self, conf, message):
        self.sent.append(message)

    def test_the_test_really_is_in_the_quiet_time(self):
        self.assertTrue(watch.in_quiet_time(SATURDAY_NOON))
        self.assertFalse(watch.in_quiet_time(TUESDAY_NOON))

    def test_in_the_quiet_time_nothing_is_sent_and_the_alert_is_kept(self):
        self.assertEqual(qg.handle(alert(), SATURDAY_NOON, CONF, self.queue, self.send), "kept")
        self.assertEqual(self.sent, [])
        self.assertEqual(len(qg.load_queue(self.queue)), 1)

    def test_on_a_weekday_it_is_sent_at_once(self):
        self.assertEqual(qg.handle(alert(), TUESDAY_NOON, CONF, self.queue, self.send), "sent")
        self.assertEqual(len(self.sent), 1)
        self.assertFalse(self.queue.exists())

    def test_a_failed_send_is_kept_not_lost(self):
        def broken(conf, message):
            raise OSError("ntfy is down")

        self.assertEqual(qg.handle(alert(), TUESDAY_NOON, CONF, self.queue, broken), "kept")
        self.assertEqual(len(qg.load_queue(self.queue)), 1)

    def test_after_the_quiet_time_one_summary_goes_and_the_queue_is_emptied(self):
        for a in (alert("Chat", qg.DOWN), alert("Chat", qg.UP, "ok"), alert("Matrix", qg.DOWN)):
            qg.handle(a, SATURDAY_NOON, CONF, self.queue, self.send)
        self.assertFalse(qg.flush(SATURDAY_NOON, CONF, self.queue, self.send))  # still quiet
        self.assertTrue(qg.flush(TUESDAY_NOON, CONF, self.queue, self.send))
        self.assertEqual(len(self.sent), 1)
        self.assertIn("Matrix", self.sent[0]["message"])  # still down
        self.assertFalse(self.queue.exists())
        self.assertFalse(qg.flush(TUESDAY_NOON, CONF, self.queue, self.send))  # nothing left to say

    def test_a_summary_that_could_not_be_sent_is_tried_again(self):
        qg.handle(alert(), SATURDAY_NOON, CONF, self.queue, self.send)

        def broken(conf, message):
            raise OSError("ntfy is down")

        self.assertFalse(qg.flush(TUESDAY_NOON, CONF, self.queue, broken))
        self.assertTrue(self.queue.exists())

    def test_the_test_button_of_kuma_has_no_heartbeat_and_still_reads(self):
        read = qg.read_alert({"msg": "Testing"}, SATURDAY_NOON)
        self.assertIsNone(read["status"])
        self.assertEqual(read["msg"], "Testing")

    def test_the_weekly_digest_counts_the_week_and_names_what_is_still_down(self):
        log = Path(self.dir.name) / "log.jsonl"
        old = alert("Speed", qg.DOWN, when=TUESDAY_NOON - dt.timedelta(days=20))
        for a in (old, alert("Chat", qg.DOWN, when=TUESDAY_NOON), alert("Chat", qg.UP, "ok", TUESDAY_NOON), alert("Chat", qg.DOWN, when=TUESDAY_NOON)):
            qg.handle(a, TUESDAY_NOON, CONF, self.queue, self.send, log)
        self.sent.clear()
        now = TUESDAY_NOON + dt.timedelta(days=2)
        self.assertTrue(qg.digest(now, CONF, log, self.send))
        text = self.sent[0]["message"]
        self.assertIn("Chat: 2×", text)
        self.assertNotIn("Speed", text)  # older than a week
        self.assertIn("Зараз не працює: Chat", text)
        self.assertFalse(qg.digest(SATURDAY_NOON, CONF, log, self.send))  # never in the quiet time

    def test_a_generic_webhook_with_title_and_message_reads_too(self):
        read = qg.read_alert({"title": "Disk over 80% on IONOS", "message": "81%"}, SATURDAY_NOON)
        self.assertEqual(read["name"], "Disk over 80% on IONOS")
        self.assertEqual(read["msg"], "81%")


if __name__ == "__main__":
    unittest.main()
