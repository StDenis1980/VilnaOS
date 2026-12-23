#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for obs/packages/vilna-branding/vilna-gdm-fingerprint-overlay.

The program removes one early return from GNOME Shell's login-screen
script. Whatever the shell looks like after an update, the patch must
either be exactly that one removal or leave the file alone. The sources
below are short stand-ins in the shape of the real file, written for the
test; the real file is checked in the VM after each gnome-shell update
(``gdm-fingerprint-overlay --check``).

Run: python3 tools/test_gdm_fingerprint_overlay.py
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
PROGRAM = ROOT / "obs" / "packages" / "vilna-branding" / "vilna-gdm-fingerprint-overlay"

_loader = importlib.machinery.SourceFileLoader("vilna_gdm_overlay", str(PROGRAM))
_spec = importlib.util.spec_from_loader(_loader.name, _loader)
assert _spec is not None
ov = importlib.util.module_from_spec(_spec)
sys.modules[_loader.name] = ov
_loader.exec_module(ov)

SHELL_51 = """\
export class ShellUserVerifier {
    async _connectFingerprintManager() {
        if (!this._reauthOnly)
            return;

        this._fingerprintManager = new FprintManager();
        await this._fingerprintManager.init();
    }

    _onFingerprintChanged() {
        if (!this._enabledRoles.includes(Role.FINGERPRINT))
            return;

        this._updateEnabledMechanisms();
        this.emit('reset', {softReset: true, reuseEntryText: true});
    }

    _other() {
        if (!this._reauthOnly)
            return;
    }
}
"""

SHELL_50 = """\
export class ShellUserVerifier {
    async _connectFingerprintManager() {
        this._fingerprintManager = new FprintManager();
        await this._fingerprintManager.init();
    }
}
"""


class OverlayTest(unittest.TestCase):
    def test_removes_the_early_return_of_that_method_only(self) -> None:
        result = ov.patch(SHELL_51)
        method = result.split("_onFingerprintChanged")[0]
        self.assertNotIn("_reauthOnly", method)
        self.assertIn("this._fingerprintManager = new FprintManager();", method)
        # The same guard elsewhere is not ours to touch.
        self.assertIn("if (!this._reauthOnly)", result.split("_other")[1])

    def test_only_the_return_is_removed(self) -> None:
        result = ov.patch(SHELL_51)
        self.assertLess(len(result), len(SHELL_51))
        self.assertLessEqual(len(SHELL_51) - len(result), ov.MAX_REMOVED)
        self.assertEqual(result.count("{"), SHELL_51.count("{"))

    def test_the_login_screen_does_not_get_a_soft_reset(self) -> None:
        # A soft reset there shows the name prompt instead of the list of people.
        result = ov.patch(SHELL_51)
        self.assertIn("{softReset: !!this._reauthOnly, reuseEntryText: true}", result)
        self.assertNotIn("softReset: true", result)

    def test_without_the_soft_reset_the_file_is_left_alone(self) -> None:
        # The first change alone breaks the login screen: do neither.
        other = SHELL_51.replace("softReset: true, ", "")
        self.assertEqual(ov.patch(other), other)

    def test_two_soft_resets_are_not_guessed_at(self) -> None:
        twice = SHELL_51.replace(
            "    _other() {",
            "    _onFingerprintChanged() {\n        this.emit('reset', {softReset: true, reuseEntryText: true});\n    }\n\n    _other() {",
        )
        self.assertEqual(ov.patch(twice), twice)

    def test_a_shell_without_the_early_return_is_left_alone(self) -> None:
        self.assertEqual(ov.patch(SHELL_50), SHELL_50)

    def test_patching_twice_changes_nothing_more(self) -> None:
        once = ov.patch(SHELL_51)
        self.assertEqual(ov.patch(once), once)

    def test_two_early_returns_in_the_method_are_not_guessed_at(self) -> None:
        twice = SHELL_51.replace(
            "        this._fingerprintManager = new",
            "        if (!this._reauthOnly)\n            return;\n        this._fingerprintManager = new",
        )
        self.assertEqual(ov.patch(twice), twice)

    def test_a_guard_that_grew_a_body_is_not_removed(self) -> None:
        changed = SHELL_51.replace(
            "if (!this._reauthOnly)\n            return;\n\n        this._fingerprint",
            "if (!this._reauthOnly)\n            return;\n\n        this._fingerprint",
        ).replace(
            "if (!this._reauthOnly)\n            return;\n\n        this._fingerprintManager = new FprintManager();",
            "if (!this._reauthOnly) {\n            this._log('x'.repeat(200));\n            return;\n        }\n        this._fingerprintManager = new FprintManager();",
        )
        self.assertEqual(ov.patch(changed), changed)


if __name__ == "__main__":
    unittest.main()
