#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for obs/packages/fprintd/vilna-fingerprint-settings and its C twin (tries only;
no time limit since 2026-12-02).

The program writes /etc/vilna/fingerprint.conf; Vilna's pam_fprintd reads
it with vilna-fingerprint-conf.c. Both must read a file the same way, so the
cases here also run through the C reader when a C compiler is there.

Run: python3 tools/test_fingerprint_settings.py
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "obs" / "packages" / "fprintd"
PROGRAM = PACKAGE / "vilna-fingerprint-settings"

_loader = importlib.machinery.SourceFileLoader("vilna_fingerprint_settings", str(PROGRAM))
_spec = importlib.util.spec_from_loader(_loader.name, _loader)
assert _spec is not None
fs = importlib.util.module_from_spec(_spec)
_loader.exec_module(fs)

CASES = [
    ("written by the program", "MAX_TRIES=7\nTIMEOUT=45\n", 7),
    ("spaces and CRLF", "  MAX_TRIES = 2 \r\n\tTIMEOUT\t=\t120\r\n", 2),
    ("empty", "", 5),
    ("out of range", "MAX_TRIES=0\nTIMEOUT=9\n", 5),
    ("too big", "MAX_TRIES=11\nTIMEOUT=121\n", 5),
    ("not numbers", "MAX_TRIES=-3\nTIMEOUT=30s\n", 5),
    ("overflowing", "MAX_TRIES=99999999999999999999\nTIMEOUT=0x20\n", 5),
    ("quoted and unknown keys", "MAX_TRIES=\"4\"\nFOO=1\nTIMEOUT\n=3\n", 5),
    ("last one wins", "MAX_TRIES=3\nMAX_TRIES=8\n", 8),
    ("commented out", "#MAX_TRIES=9\n", 5),
    ("unicode digits", "MAX_TRIES=٥\nTIMEOUT=３０\n", 5),
]


class Read(unittest.TestCase):
    def test_cases(self) -> None:
        for what, text, tries in CASES:
            with self.subTest(what):
                self.assertEqual(fs.parse(text), {"max_tries": tries})

    def test_missing_file_gives_the_defaults(self) -> None:
        self.assertEqual(fs.read("/nonexistent/vilna/fingerprint.conf"), {"max_tries": 5})

    def test_only_the_first_4_kib_count(self) -> None:
        self.assertEqual(fs.parse("# padding\n" * 420 + "MAX_TRIES=9\n")["max_tries"], 5)


class Write(unittest.TestCase):
    def test_written_file_reads_back(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "vilna", "fingerprint.conf")
            fs.write(6, path)
            self.assertEqual(fs.read(path), {"max_tries": 6})
            self.assertNotIn("TIMEOUT", Path(path).read_text())
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o644)
            self.assertEqual(os.listdir(os.path.dirname(path)), ["fingerprint.conf"])

    def test_render_is_what_the_c_reader_reads(self) -> None:
        self.assertEqual(fs.parse(fs.render(10)), {"max_tries": 10})


class Command(unittest.TestCase):
    def run_program(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, "-I", str(PROGRAM), *args], capture_output=True, text=True)

    def test_get_prints_json(self) -> None:
        result = self.run_program("get")
        self.assertEqual(result.returncode, 0)
        self.assertIn('"max_tries"', result.stdout)

    def test_bad_values_are_refused_before_anything_else(self) -> None:
        for args in (("set", "0"), ("set", "11"), ("set", "x"), ("set", "0", "30"), ("set", "5", "x"),
                     ("set", "5", "-1"), ("set",), ("set", "5", "30", "1"), ("frobnicate",), ()):
            with self.subTest(args):
                self.assertEqual(self.run_program(*args).returncode, 2)

    @unittest.skipIf(os.geteuid() == 0, "as root the program would write /etc/vilna")
    def test_set_without_root_is_refused(self) -> None:
        # "set 5" now, and "set 5 30" from an older settings page.
        for args in (("set", "5"), ("set", "5", "30")):
            with self.subTest(args):
                result = self.run_program(*args)
                self.assertEqual(result.returncode, 1)
                self.assertIn("root", result.stderr)


@unittest.skipUnless(shutil.which("gcc"), "no C compiler")
class SameAsC(unittest.TestCase):
    """The C reader of pam_fprintd gives the same values for the same files."""

    def test_c_reader_agrees(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            probe = Path(d) / "probe.c"
            probe.write_text(
                '#include "vilna-fingerprint-conf.h"\n#include <stdio.h>\n'
                "int main (int c, char **v) { unsigned t; (void) c;\n"
                '  vilna_fingerprint_conf_read (v[1], &t); printf ("%u\\n", t); return 0; }\n'
            )
            binary = Path(d) / "probe"
            subprocess.run(
                ["gcc", "-Wall", "-Werror", f"-I{PACKAGE}", "-o", str(binary), str(probe),
                 str(PACKAGE / "vilna-fingerprint-conf.c")],
                check=True,
            )
            for what, text, _ in CASES:
                with self.subTest(what):
                    conf = Path(d) / "fingerprint.conf"
                    conf.write_bytes(text.encode("utf-8"))
                    out = subprocess.run([str(binary), str(conf)], capture_output=True, text=True, check=True)
                    self.assertEqual(fs.parse(text), {"max_tries": int(out.stdout)})


if __name__ == "__main__":
    unittest.main()
