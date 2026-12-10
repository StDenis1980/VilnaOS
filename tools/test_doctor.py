#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for obs/packages/vilna-doctor/vilna-doctor.

Run: python3 tools/test_doctor.py
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
PROGRAM = ROOT / "obs" / "packages" / "vilna-doctor" / "vilna-doctor"
_loader = importlib.machinery.SourceFileLoader("vilna_doctor", str(PROGRAM))
_spec = importlib.util.spec_from_loader(_loader.name, _loader)
assert _spec is not None
doctor = importlib.util.module_from_spec(_spec)
sys.modules[_loader.name] = doctor
_loader.exec_module(doctor)

SECRET_MESSAGE = "cannot open /home/eve/taxes-2026.pdf"


def journal(*units: str) -> str:
    return "\n".join(
        json.dumps({"_SYSTEMD_UNIT": u, "MESSAGE": SECRET_MESSAGE}) for u in units
    )


def runner(failed="", errors="", hw="Model: Test", kernel="7.0.1"):
    def run(command):
        if command[0] == "systemctl":
            return failed
        if command[0] == "journalctl":
            return errors
        if command[0] == "uname":
            return kernel
        if command[0] == "vilna-hw-report":
            return hw
        return None

    return run


def fake_root() -> Path:
    root = Path(tempfile.mkdtemp())
    (root / "etc").mkdir()
    (root / "proc").mkdir()
    (root / "etc" / "os-release").write_text('PRETTY_NAME="Vilna Blavet"\n')
    (root / "proc" / "meminfo").write_text(
        "MemTotal: 8000000 kB\nMemAvailable: 400000 kB\nSwapTotal: 2000000 kB\nSwapFree: 500000 kB\n"
    )
    (root / "proc" / "uptime").write_text("7200.5 100.0\n")
    return root


class DoctorTests(unittest.TestCase):
    def test_failed_services_and_low_memory_are_flagged_and_messages_never_shown(self):
        failed = "foo.service loaded failed failed Foo\n"
        report = doctor.collect(
            runner(failed=failed, errors=journal("foo.service", "foo.service", "bar.service")),
            fake_root(),
        )
        text = doctor.render(report)
        self.assertIn("service failed: foo.service", text)
        self.assertIn("little free memory", text)
        self.assertIn("swap is more than half full", text)
        self.assertIn("foo.service: 2", text)
        self.assertNotIn("taxes", text)
        self.assertNotIn("taxes", json.dumps(report))

    def test_a_missing_program_is_said_not_guessed(self):
        def nothing(command):
            return None

        text = doctor.render(doctor.collect(nothing, fake_root()))
        self.assertIn("could not be read", text)
        self.assertIn("vilna-hw-report is not installed", text)

    def test_the_computer_name_and_user_name_never_leave(self):
        with (
            mock.patch.object(socket, "gethostname", return_value="eves-laptop"),
            mock.patch.object(doctor, "_user", return_value="evelyn"),
        ):
            report = doctor.collect(runner(hw="Host eves-laptop user evelyn"), fake_root())
            text = doctor.render(report)
        self.assertNotIn("eves-laptop", text)
        self.assertNotIn("evelyn", text)


if __name__ == "__main__":
    unittest.main()
