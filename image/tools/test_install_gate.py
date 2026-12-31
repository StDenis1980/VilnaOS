#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests of the host half of the install check: the verdict and the QEMU command.

python3 image/tools/test_install_gate.py
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import install_gate
from update_gate import parse_events

GOOD = """VILNA-GATE installed PASS written
VILNA-GATE firstboot PASS started
VILNA-GATE rebooted PASS started
VILNA-GATE-END PASS done
"""


class Judge(unittest.TestCase):
    def verdict(self, log: str) -> install_gate.Verdict:
        return install_gate.judge(parse_events(log))

    def test_all_stages_and_the_end_pass(self):
        self.assertTrue(self.verdict(GOOD).ok)

    def test_an_installed_system_that_stays_silent_fails(self):
        # "Access Denied": the installer says done, the disk never starts.
        verdict = self.verdict("VILNA-GATE installed PASS written\n")
        self.assertFalse(verdict.ok)
        self.assertIn("never started", verdict.reason)

    def test_a_refusal_by_secure_boot_is_named(self):
        events = parse_events("VILNA-GATE installed PASS ok\n")
        v = install_gate.judge(events, "Access Denied -- " + install_gate.REFUSED)
        self.assertFalse(v.ok)
        self.assertIn("Secure Boot refused", v.reason)

    def test_any_fail_line_fails(self):
        verdict = self.verdict(GOOD.replace("firstboot PASS", "firstboot FAIL"))
        self.assertFalse(verdict.ok)

    def test_no_end_line_fails(self):
        self.assertFalse(self.verdict(GOOD.split("VILNA-GATE-END")[0]).ok)

    def test_a_stage_out_of_order_fails(self):
        self.assertFalse(self.verdict("VILNA-GATE firstboot PASS early\n" + GOOD).ok)


class Command(unittest.TestCase):
    def command(self, phase: str) -> str:
        p = Path("/x")
        return " ".join(
            install_gate.command(
                phase,
                iso="/x/live.iso",
                disk=p,
                seed=p,
                code="/x/code",
                variables=p,
                tpm_socket=p,
                serial=p,
                memory=8192,
                kvm=False,
            )
        )

    def test_secure_boot_is_enforced_in_both_boots(self):
        for phase in (install_gate.INSTALL, install_gate.BOOT):
            self.assertIn("smm=on", self.command(phase))
            self.assertIn("property=secure,value=on", self.command(phase))

    def test_the_installed_system_starts_without_the_iso(self):
        self.assertIn("live.iso", self.command(install_gate.INSTALL))
        self.assertNotIn("live.iso", self.command(install_gate.BOOT))


if __name__ == "__main__":
    unittest.main()
