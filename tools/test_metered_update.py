#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""No automatic update over a metered connection (obs/packages/vilna-branding/vilna-not-metered)."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "obs/packages/vilna-branding/vilna-not-metered"


def run(busctl: str, mark: str = os.devnull + "/none") -> int:
    """The exit code of the script; busctl is the body of a fake busctl."""
    with tempfile.TemporaryDirectory() as directory:
        for name, body in (("nm-online", "exit 1"), ("busctl", busctl)):
            fake = Path(directory) / name
            fake.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
            fake.chmod(0o755)
        environment = dict(os.environ, PATH=f"{directory}{os.pathsep}{os.environ['PATH']}")
        environment["VILNA_METERED_MARK"] = mark
        return subprocess.run(
            ["/bin/sh", SCRIPT], env=environment, capture_output=True, timeout=60, check=False
        ).returncode


@unittest.skipUnless(os.name == "posix", "needs /bin/sh")
class MeteredUpdateTest(unittest.TestCase):
    def test_only_a_metered_connection_skips_the_update(self):
        # NMMetered 1 and 3 are "yes" and "guessed yes".
        for state in range(5):
            with self.subTest(state=state):
                self.assertEqual(run(f"echo 'u {state}'"), 1 if state in (1, 3) else 0)

    def test_without_an_answer_the_update_runs(self):
        self.assertEqual(run("exit 1"), 0)

    def test_the_wait_is_counted_from_the_first_skip_until_an_unmetered_run(self):
        with tempfile.TemporaryDirectory() as directory:
            mark = Path(directory) / "deferred"
            run("echo 'u 1'", str(mark))
            mark.write_text("1\n", encoding="ascii")
            run("echo 'u 3'", str(mark))
            run("echo 'u 0'", str(mark))  # offline or unknown keeps the count
            self.assertEqual(mark.read_text(encoding="ascii"), "1\n")
            run("echo 'u 4'", str(mark))
            self.assertFalse(mark.exists())


if __name__ == "__main__":
    unittest.main()
