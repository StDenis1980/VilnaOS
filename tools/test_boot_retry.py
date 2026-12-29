#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The one extra chance for an update that was never checked (issue #950)."""

import os
import pathlib
import subprocess
import tempfile
import unittest

SCRIPT = (pathlib.Path(__file__).resolve().parent.parent
          / "obs/packages/vilna-branding/vilna-boot-retry")


class BootRetry(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = pathlib.Path(tmp.name)
        self.entries = self.dir / "entries"
        self.entries.mkdir()
        for name, body in {
            "findmnt": 'echo "rw,subvol=/@/.snapshots/$FAKE_CURRENT/snapshot"',
            "btrfs": 'echo "ID 9 gen 1 top level 5 path @/.snapshots/$FAKE_DEFAULT/snapshot"',
            "logger": "exit 0",
            "systemctl": f'echo "$@" >>"{self.dir}/systemctl.log"',
        }.items():
            (self.dir / name).write_text(f"#!/bin/sh\n{body}\n")
            (self.dir / name).chmod(0o755)

    def entry(self, snapshot, tries="", kernel="6.1"):
        path = self.entries / f"vilna-{kernel}-{snapshot}{tries}.conf"
        path.write_text(f"options rootflags=subvol=@/.snapshots/{snapshot}/snapshot\n")
        return path

    def run_script(self, what, current=3, default=5):
        env = dict(os.environ, PATH=f"{self.dir}:{os.environ['PATH']}",
                   VILNA_ENTRIES=str(self.entries), VILNA_STATE=str(self.dir),
                   FAKE_CURRENT=str(current), FAKE_DEFAULT=str(default))
        subprocess.run(["bash", str(SCRIPT), what], env=env, check=True, timeout=30)

    def names(self):
        return sorted(p.name for p in self.entries.iterdir())

    def test_a_skipped_update_gets_its_tries_back_once(self):
        self.entry(3)
        spent = self.entry(5, "+0-3")
        self.run_script("retry")
        self.assertEqual(self.names(), ["vilna-6.1-3.conf", "vilna-6.1-5+3.conf"])
        self.assertIn("retried=5", (self.dir / "vilna-boot-retry").read_text())
        self.assertIn("update-predictions", (self.dir / "systemctl.log").read_text())
        # It was cut off three times again: that was the one chance.
        (self.entries / "vilna-6.1-5+3.conf").rename(spent)
        self.run_script("retry")
        self.assertIn(spent.name, self.names())

    def test_an_update_that_was_checked_is_left_alone(self):
        self.run_script("checking", current=5)
        self.entry(5, "+0-3")
        self.run_script("retry")
        self.assertEqual(self.names(), ["vilna-6.1-5+0-3.conf"])

    def test_nothing_else_is_touched(self):
        cases = {
            "tries left": dict(entries=[(5, "+1-2")]),
            "another kernel of it still boots": dict(entries=[(5, "+0-3"), (5, "", "6.2")]),
            "rolled back by hand to an older default": dict(entries=[(2, "+0-3")], default=2),
        }
        for name, case in cases.items():
            with self.subTest(name):
                made = [self.entry(*e) for e in case["entries"]]
                before = self.names()
                self.run_script("retry", default=case.get("default", 5))
                self.assertEqual(self.names(), before)
                for path in made:
                    path.unlink()


if __name__ == "__main__":
    unittest.main()
