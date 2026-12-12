#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/check_gnome_shell.py, on small made-up Shell files.

Run: python3 tools/test_check_gnome_shell.py
"""

from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import check_gnome_shell as cg  # noqa: E402  (after sys.path.insert above)

FINGER = cg.CONTRACTS[0]
BROKEN_51 = """const S = 'gdm-fingerprint';
    _connectFingerprintManager() {
        if (!this._reauthOnly)
            return;
    }
"""
WORKING = """const S = 'gdm-fingerprint';
    _connectFingerprintManager() {
        this._fingerprintManager = x;
    }
"""
HOOKED = cg.Contract("c", "a feature", "ui/a.js", require=(r"\bneeded\(",), hooks=("needed",))


def tree(folder: str, files: dict[str, str]) -> Path:
    for name, text in files.items():
        path = Path(folder) / cg.PREFIX / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return Path(folder)


class Contracts(unittest.TestCase):
    def run_check(self, files, contract, plain=()):
        with tempfile.TemporaryDirectory() as temp:
            return cg.check_contracts(tree(temp, files), (contract,), plain)

    def test_holds(self):
        self.assertEqual(self.run_check({"ui/a.js": "needed()"}, HOOKED), ([], []))

    def test_method_gone_or_file_gone(self):
        for files in ({"ui/a.js": "other()"}, {"ui/b.js": ""}):
            errors, _ = self.run_check(files, HOOKED)
            self.assertEqual(len(errors), 1)
            self.assertIn("a feature", errors[0])

    def test_plain_import_gone(self):
        errors, _ = self.run_check({"ui/a.js": "needed()"}, HOOKED, ("ui/main.js",))
        self.assertIn("ui/main.js", errors[0])

    def test_gnome_51_login_fingerprint_is_seen(self):
        unknown = cg.Contract(FINGER.name, FINGER.feature, FINGER.file,
                              require=FINGER.require, forbid=FINGER.forbid)
        errors, _ = self.run_check({FINGER.file: BROKEN_51}, unknown)
        self.assertIn("now has", errors[0])
        self.assertEqual(self.run_check({FINGER.file: WORKING}, unknown), ([], []))

    def test_known_is_a_warning_both_ways(self):
        for text, word in ((BROKEN_51, "still broken"), (WORKING, "holds now")):
            errors, warnings = self.run_check({FINGER.file: text}, FINGER)
            self.assertEqual(errors, [])
            self.assertIn(word, warnings[0])


class Extension(unittest.TestCase):
    def check(self, source):
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp) / "x.js").write_text(source, encoding="utf-8")
            return cg.check_extension(Path(temp), (HOOKED,), ())

    def test_named_dependencies_pass(self):
        self.assertEqual(self.check(
            "import 'resource:///org/gnome/shell/ui/a.js';\n"
            "i.overrideMethod(Object.getPrototypeOf(Main.wm), 'needed', f);\n"), [])

    def test_new_import_and_hook_are_errors(self):
        problems = self.check("import 'resource:///org/gnome/shell/ui/new.js';\n"
                              "i.overrideMethod(A.prototype, 'other', f);\n")
        self.assertEqual(len(problems), 2)

    def test_the_real_extension(self):
        self.assertEqual(cg.check_extension(cg.EXTENSION), [])


class Baseline(unittest.TestCase):
    def main(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = cg.main(list(argv))
        return code, out.getvalue()

    def test_compare(self):
        self.assertEqual(cg.compare({"a": "1", "b": "1"}, {"a": "2", "c": "1"}),
                         ["changed: a", "added: c", "removed: b"])

    def test_update_then_a_change_in_gdm(self):
        with tempfile.TemporaryDirectory() as temp:
            shell = tree(temp, {"gdm/new.js": "one"})
            baseline = str(Path(temp) / "b.json")
            args = ("--shell", temp, "--baseline-file", baseline)
            self.main(*args, "--update", "--version", "51.1")
            self.assertNotIn("differs", self.main(*args, "--baseline")[1])
            tree(temp, {"gdm/new.js": "two"})
            code, text = self.main(*args, "--baseline", "--version", "51.2")
            self.assertEqual(code, 1)
            self.assertIn("changed: gdm/new.js", text)
            self.assertTrue(shell.is_dir())

    def test_empty_folder_is_not_a_pass(self):
        with tempfile.TemporaryDirectory() as temp:
            self.assertEqual(self.main("--shell", temp)[0], 2)

    def test_the_committed_baseline_covers_the_watched_files(self):
        import json
        files = json.loads(cg.BASELINE.read_text(encoding="utf-8"))["files"]
        watched = {c.file for c in cg.CONTRACTS} | set(cg.PLAIN_IMPORTS)
        self.assertEqual(watched - files.keys(), set())


if __name__ == "__main__":
    unittest.main()
