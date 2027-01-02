#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests of the gate's verdict and of the promotion check (no VM, no OBS)."""

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import promote_channel as pc  # noqa: E402
import update_gate as ug  # noqa: E402


def log(*lines: str) -> str:
    return "\r\n".join(lines) + "\r\n"


GOOD = [
    "VILNA-GATE initial PASS snapshot 1, 900 packages",
    "VILNA-GATE update PASS dup made snapshot 2 from snapshot 1",
    "VILNA-GATE updated PASS snapshot 2 runs, 3 packages changed",
    "VILNA-GATE rolledback PASS snapshot 1, packages as before the update",
]


class Verdict(unittest.TestCase):
    def test_all_stages_pass(self):
        v = ug.judge(ug.parse_events(log(*GOOD, "VILNA-GATE-END PASS done")), False)
        self.assertTrue(v.ok, v.reason)

    def test_kernel_noise_between_lines_is_ignored(self):
        noisy = log("[  3.1] systemd[1]: Started x", *GOOD[:2], "Welcome to Vilna!", *GOOD[2:], "VILNA-GATE-END PASS")
        self.assertTrue(ug.judge(ug.parse_events(noisy), False).ok)

    def test_marker_in_the_middle_of_a_line_is_not_the_gate(self):
        # Text a package prints around a marker must not stand in for the gate.
        quoted = [f"pkg output: {line}" for line in GOOD[1:]]
        v = ug.judge(ug.parse_events(log(GOOD[0], *quoted, "pkg output: VILNA-GATE-END PASS")), False)
        self.assertFalse(v.ok)

    def test_failed_dup_is_a_failure_with_its_reason(self):
        # The 11.12 case: a broken %pre makes dup fail.
        v = ug.judge(ug.parse_events(log(GOOD[0], "VILNA-GATE update FAIL transactional-update dup failed: %pre of vilna-reportd", "VILNA-GATE-END FAIL dup failed")), False)
        self.assertFalse(v.ok)
        self.assertIn("vilna-reportd", v.reason)

    def test_silence_is_never_a_pass(self):
        self.assertFalse(ug.judge([], False).ok)
        v = ug.judge(ug.parse_events(log(*GOOD[:2])), False)
        self.assertFalse(v.ok)
        self.assertIn("updated", v.reason)

    def test_end_pass_without_every_stage_fails(self):
        self.assertFalse(ug.judge(ug.parse_events(log(GOOD[0], "VILNA-GATE-END PASS")), False).ok)

    def test_stage_out_of_order_fails(self):
        self.assertFalse(ug.judge(ug.parse_events(log(GOOD[0], GOOD[2], "VILNA-GATE-END PASS")), False).ok)

    def test_repeated_stage_line_from_a_repeated_boot_is_fine(self):
        v = ug.judge(ug.parse_events(log(GOOD[0], GOOD[0], *GOOD[1:], "VILNA-GATE-END PASS")), False)
        self.assertTrue(v.ok, v.reason)

    def test_auto_rollback_needs_its_own_stage(self):
        text = log(*GOOD, "VILNA-GATE-END PASS")
        self.assertTrue(ug.judge(ug.parse_events(text), False).ok)
        self.assertFalse(ug.judge(ug.parse_events(text), True).ok)
        full = log(*GOOD, "VILNA-GATE autorollback INFO broken snapshot 3 is running", "VILNA-GATE autorollback PASS back on 1", "VILNA-GATE-END PASS")
        self.assertTrue(ug.judge(ug.parse_events(full), True).ok)


NOW = datetime(2026, 12, 17, 3, 0, tzinfo=timezone.utc)


def result(**kw):
    base = {"verdict": "PASS", "finished": (NOW - timedelta(hours=2)).isoformat(), "sources": {"a": "1", "b": "2"}}
    base.update(kw)
    return base


class Promotion(unittest.TestCase):
    def test_green_and_unchanged_promotes_everything(self):
        self.assertEqual(pc.check_result(result(), {"a": "1", "b": "2"}, NOW), ["a", "b"])

    def test_failed_gate_blocks(self):
        with self.assertRaises(pc.Refused):
            pc.check_result(result(verdict="FAIL", reason="dup failed"), {"a": "1", "b": "2"}, NOW)

    def test_a_package_changed_after_the_gate_blocks_all(self):
        with self.assertRaisesRegex(pc.Refused, "b"):
            pc.check_result(result(), {"a": "1", "b": "9"}, NOW)

    def test_a_new_untested_package_blocks(self):
        with self.assertRaisesRegex(pc.Refused, "c"):
            pc.check_result(result(), {"a": "1", "b": "2", "c": "3"}, NOW)

    def test_stale_result_blocks(self):
        old = result(finished=(NOW - timedelta(hours=40)).isoformat())
        with self.assertRaisesRegex(pc.Refused, "older"):
            pc.check_result(old, {"a": "1", "b": "2"}, NOW)

    def test_result_without_sources_blocks(self):
        with self.assertRaises(pc.Refused):
            pc.check_result(result(sources=None), {}, NOW)


def results(state="published", code="succeeded", dirty=""):
    return (
        f'<resultlist><result repository="openSUSE_Tumbleweed" state="{state}" {dirty}>'
        f'<status package="a" code="{code}"/><status package="img" code="disabled"/></result>'
        '<result repository="images" state="building"/></resultlist>'
    )


class Channels(unittest.TestCase):
    def test_only_a_built_and_published_test_channel_counts(self):
        pc.check_ready(results())
        for bad in (results(state="building"), results(code="failed"), results(code="scheduled"),
                    results(dirty='dirty="true"'), "<resultlist/>"):
            with self.assertRaises(pc.Refused):
                pc.check_ready(bad)

    def test_a_check_of_the_iso_also_waits_for_the_images(self):
        with self.assertRaisesRegex(pc.Refused, "images"):
            pc.check_ready(results(), pc.IMAGES)

    def test_one_failed_check_of_two_blocks_the_promotion(self):
        entry = {"a": {"rev": "1", "srcmd5": "1", "verifymd5": "1"}}
        now = datetime.now(timezone.utc).isoformat()
        green = result(finished=now, sources={"a": "1"})
        with tempfile.TemporaryDirectory() as tmp:
            gate, install = Path(tmp) / "gate-result.json", Path(tmp) / "install-result.json"
            gate.write_text(json.dumps(green))
            install.write_text(json.dumps(green | {"verdict": "FAIL"}))
            argv = ["promote", "--result", str(gate), "--result", str(install), "--test", "t", "--stable", "s"]
            with mock.patch.object(pc, "ready_sources", lambda *a: entry), \
                    mock.patch.object(pc, "project_sources", lambda project: entry):
                self.assertEqual(pc.main(argv), 1)
                install.write_text(json.dumps(green))
                self.assertEqual(pc.main(argv), 0)

    def test_copies_only_what_differs_by_content_not_by_history(self):
        test = {p: {"rev": "1", "srcmd5": "t" + p, "verifymd5": v} for p, v in (("same", "1"), ("new", "2"), ("changed", "3"))}
        stable = {"same": {"verifymd5": "1", "srcmd5": "other"}, "changed": {"verifymd5": "old"}, "gone": {"verifymd5": "9"}}
        self.assertEqual(pc.outdated(test, stable), ["changed", "new"])

    def test_waiting_for_a_build_ends_in_the_same_refusal(self):
        answers = [results(state="building"), results()]
        with mock.patch.object(pc, "fetch", lambda path: answers.pop(0)), \
                mock.patch.object(pc, "project_sources", lambda project: {"a": {}}), \
                mock.patch.object(pc.time, "sleep", lambda s: None), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(pc.ready_sources("t", 60), {"a": {}})
        with mock.patch.object(pc, "fetch", lambda path: results(code="failed")):
            with self.assertRaises(pc.Refused):
                pc.ready_sources("t", 0)

    def test_publishing_stays_off_until_every_package_is_copied(self):
        test = {p: {"rev": "1"} for p in ("a", "b")}

        def run(fail_on=None):
            calls = []

            def osc(*args):
                calls.append(args[-1])
                if args[-1] == fail_on:
                    raise subprocess.CalledProcessError(1, "osc")

            with mock.patch.object(pc, "osc", osc), contextlib.redirect_stdout(io.StringIO()):
                try:
                    pc.copy_held("t", "s", test, ["a", "b"])
                except subprocess.CalledProcessError:
                    pass
            return calls

        off, on = run()[0], run()[-1]
        self.assertTrue(off.endswith("status=disable") and on.endswith("status=enable"))
        broken = run(fail_on="b")
        self.assertEqual(broken[0], off)
        self.assertNotIn(on, broken)


if __name__ == "__main__":
    unittest.main()
