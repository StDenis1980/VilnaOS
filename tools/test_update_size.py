#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The size of the waiting update (obs/packages/vilna-branding/vilna-update-size)."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "obs/packages/vilna-branding/vilna-update-size"
SUMMARY = (
    '<install-summary download-size="6020027" space-usage-diff="0" '
    'packages-to-change="3" need-restart="0">'
)


def run(zypper: str) -> tuple[int, str]:
    """Exit code and result of the script; zypper is the body of a fake zypper."""
    with tempfile.TemporaryDirectory() as directory:
        fake = Path(directory) / "zypper"
        fake.write_text(f"#!/bin/sh\n{zypper}\n", encoding="utf-8")
        fake.chmod(0o755)
        out = Path(directory) / "size"
        environment = dict(os.environ, PATH=f"{directory}{os.pathsep}{os.environ['PATH']}")
        environment["VILNA_SIZE_FILE"] = str(out)
        code = subprocess.run(
            ["/bin/sh", SCRIPT], env=environment, capture_output=True, timeout=60, check=False
        ).returncode
        return code, out.read_text(encoding="ascii")


@unittest.skipUnless(os.name == "posix", "needs /bin/sh")
class UpdateSizeTest(unittest.TestCase):
    def test_the_summary_of_the_dry_run_is_the_result(self):
        self.assertEqual(run(f"echo '{SUMMARY}'"), (0, "6020027 3\n"))

    def test_only_a_dry_run_of_the_update(self):
        # Without --dry-run the fake answers nothing: a dup that installs fails.
        code, result = run(
            f"case \"$*\" in *refresh) ;; *--dry-run*) echo '{SUMMARY}' ;; *dup*) exit 9 ;; esac"
        )
        self.assertEqual((code, result), (0, "6020027 3\n"))

    def test_a_failed_refresh_is_not_answered_from_old_lists(self):
        fake = f"case \"$*\" in *--dry-run*) echo '{SUMMARY}' ;; *) exit 4 ;; esac"
        self.assertEqual(run(fake), (1, "error\n"))

    def test_no_summary_is_an_error(self):
        self.assertEqual(run("exit 0"), (1, "error\n"))


if __name__ == "__main__":
    unittest.main()
