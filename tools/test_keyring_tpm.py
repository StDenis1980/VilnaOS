#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for obs/packages/vilna-keyring-tpm/vilna-keyring-tpm.

The keyring service and systemd-creds are replaced by fakes: the fake
keyring keeps one secret and refuses a wrong one, as gnome-keyring does,
and the fake creds "seal" by wrapping the key (the real sealing is checked
on the laptop). The recovery copy uses the real scrypt.

Run: python3 tools/test_keyring_tpm.py
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import io
import json
import os
import stat
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
PROGRAM = ROOT / "obs" / "packages" / "vilna-keyring-tpm" / "vilna-keyring-tpm"

_loader = importlib.machinery.SourceFileLoader("vilna_keyring_tpm", str(PROGRAM))
_spec = importlib.util.spec_from_loader(_loader.name, _loader)
assert _spec is not None
kt = importlib.util.module_from_spec(_spec)
_loader.exec_module(kt)

PASSWORD = "correct horse"


class FakeKeyring:
    def __init__(self, secret: str = PASSWORD, exists: bool = True, locked: bool = True) -> None:
        self.secret = secret
        self._exists = exists
        self._locked = locked
        self.unlocks = 0

    def exists(self) -> bool:
        return self._exists

    def locked(self) -> bool:
        return self._locked

    def change(self, old: str, new: str) -> None:
        if old != self.secret:
            raise kt.Failure("wrong-password")
        self.secret = new

    def unlock(self, secret: str) -> None:
        if secret != self.secret:
            raise kt.Failure("wrong-password")
        self._locked = False
        self.unlocks += 1


class FakeCreds:
    PREFIX = b"SEALED:"

    def __init__(self, broken: bool = False) -> None:
        self.broken = broken

    def seal(self, key: str) -> bytes:
        if self.broken:
            raise kt.Failure("tpm", "no TPM")
        return self.PREFIX + key.encode()

    def open(self, sealed: bytes) -> str:
        if self.broken or not sealed.startswith(self.PREFIX):
            raise kt.Failure("tpm", "cannot open")
        return sealed[len(self.PREFIX) :].decode()


class KeyringTpmTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.dict(os.environ, {"XDG_DATA_HOME": self.tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_main(self, argv, keyring, creds, stdin: str = ""):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "stdin", io.StringIO(stdin)), redirect_stdout(out), redirect_stderr(err):
            code = kt.main(argv, keyring_factory=lambda: keyring, creds=creds)
        return code, json.loads(out.getvalue().strip().splitlines()[-1]), err.getvalue()

    # --- the whole path ------------------------------------------------------

    def test_on_unlock_off(self) -> None:
        keyring, creds = FakeKeyring(), FakeCreds()
        code, out, _ = self.run_main(["on", "--password-stdin"], keyring, creds, PASSWORD + "\n")
        self.assertEqual((code, out), (0, {"ok": True, "on": True, "recovery": True}))
        self.assertNotEqual(keyring.secret, PASSWORD)
        self.assertEqual(len(kt.key_bytes(keyring.secret)), kt.KEY_BYTES)
        # The password is stored nowhere.
        for path in kt.folder().iterdir():
            self.assertNotIn(PASSWORD.encode(), path.read_bytes())

        code, out, _ = self.run_main(["unlock"], keyring, creds)
        self.assertEqual((code, out), (0, {"ok": True, "unlocked": True}))
        self.assertFalse(keyring.locked())

        # Already unlocked (the password was typed): nothing to do.
        code, out, _ = self.run_main(["unlock"], keyring, creds)
        self.assertEqual(out, {"ok": True, "unlocked": False})
        self.assertEqual(keyring.unlocks, 1)

        code, out, _ = self.run_main(["off", "--password-stdin"], keyring, creds, PASSWORD + "\n")
        self.assertEqual((code, out), (0, {"ok": True, "on": False, "recovery": False}))
        self.assertEqual(keyring.secret, PASSWORD)
        self.assertEqual(list(kt.folder().iterdir()), [])

    def test_files_are_private(self) -> None:
        kt.turn_on(PASSWORD, FakeKeyring(), FakeCreds())
        self.assertEqual(stat.S_IMODE(kt.folder().stat().st_mode), 0o700)
        for path in (kt.cred_path(), kt.recovery_path()):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600, path)
        self.assertEqual([p.name for p in kt.folder().iterdir() if p.name.startswith(".tmp")], [])

    def test_unlock_without_the_feature_does_nothing(self) -> None:
        started = []
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = kt.main(["unlock"], keyring_factory=lambda: started.append(1), creds=FakeCreds())
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out.getvalue()), {"ok": True, "unlocked": False})
        self.assertEqual(started, [], "the keyring service must not be started")

    # --- failures leave the keyring as it was --------------------------------

    def test_wrong_password_changes_nothing(self) -> None:
        keyring = FakeKeyring()
        code, out, err = self.run_main(["on", "--password-stdin"], keyring, FakeCreds(), "wrong\n")
        self.assertEqual((code, out), (1, {"ok": False, "error": "wrong-password"}))
        self.assertIn("did not accept", err)
        self.assertEqual(keyring.secret, PASSWORD)
        self.assertEqual(kt.status(), {"on": False, "recovery": False})

    def test_no_tpm_changes_nothing(self) -> None:
        keyring = FakeKeyring()
        code, out, _ = self.run_main(["on", "--password-stdin"], keyring, FakeCreds(broken=True), PASSWORD + "\n")
        self.assertEqual(out, {"ok": False, "error": "tpm"})
        self.assertEqual(keyring.secret, PASSWORD)
        self.assertFalse(kt.folder().exists() and any(kt.folder().iterdir()))

    def test_no_keyring(self) -> None:
        code, out, _ = self.run_main(["on", "--password-stdin"], FakeKeyring(exists=False), FakeCreds(), PASSWORD + "\n")
        self.assertEqual(out, {"ok": False, "error": "no-keyring"})

    def test_twice_on(self) -> None:
        keyring, creds = FakeKeyring(), FakeCreds()
        kt.turn_on(PASSWORD, keyring, creds)
        code, out, _ = self.run_main(["on", "--password-stdin"], keyring, creds, PASSWORD + "\n")
        self.assertEqual(out, {"ok": False, "error": "already-on"})

    def test_off_when_not_on(self) -> None:
        code, out, _ = self.run_main(["off", "--password-stdin"], FakeKeyring(), FakeCreds(), PASSWORD + "\n")
        self.assertEqual(out, {"ok": False, "error": "not-on"})

    def test_unlock_with_a_damaged_key_file(self) -> None:
        keyring, creds = FakeKeyring(), FakeCreds()
        kt.turn_on(PASSWORD, keyring, creds)
        kt.cred_path().write_bytes(b"SEALED:short")
        code, out, _ = self.run_main(["unlock"], keyring, creds)
        self.assertEqual((code, out), (1, {"ok": False, "error": "wrong-password"}))
        kt.cred_path().write_bytes(b"x" * (kt.READ_LIMIT + 1))
        code, out, _ = self.run_main(["unlock"], keyring, creds)
        self.assertEqual(out, {"ok": False, "error": "files"})

    # --- recovery ------------------------------------------------------------

    def test_recover_after_the_tpm_is_cleared(self) -> None:
        keyring = FakeKeyring()
        kt.turn_on(PASSWORD, keyring, FakeCreds())
        cleared = FakeCreds(broken=True)
        code, out, _ = self.run_main(["unlock"], keyring, cleared)
        self.assertEqual(out, {"ok": False, "error": "tpm"})
        code, out, _ = self.run_main(["recover", "--password-stdin"], keyring, cleared, f"{PASSWORD}\nnew password\n")
        self.assertEqual((code, out), (0, {"ok": True, "on": False, "recovery": False}))
        self.assertEqual(keyring.secret, "new password")

    def test_recover_with_a_wrong_password(self) -> None:
        keyring = FakeKeyring()
        kt.turn_on(PASSWORD, keyring, FakeCreds())
        key = keyring.secret
        code, out, _ = self.run_main(["recover", "--password-stdin"], keyring, FakeCreds(), "nope\nnew\n")
        self.assertEqual(out, {"ok": False, "error": "no-recovery"})
        self.assertEqual(keyring.secret, key)
        self.assertTrue(kt.recovery_path().is_file())

    def test_recovery_round_trip(self) -> None:
        key = kt.new_key()
        sealed = kt.seal_recovery(key, "пароль")
        self.assertEqual(kt.open_recovery(sealed, "пароль"), key)
        with self.assertRaises(kt.Failure):
            kt.open_recovery(sealed, "Пароль")

    def test_hostile_recovery_files(self) -> None:
        good = json.loads(kt.seal_recovery(kt.new_key(), PASSWORD))
        hostile = [
            b"",
            b"\xff\xfe",
            b"[]",
            b'"text"',
            json.dumps({**good, "v": 2}).encode(),
            # A file must not choose a memory-hungry scrypt.
            json.dumps({**good, "n": 2**30}).encode(),
            json.dumps({**good, "r": "8"}).encode(),
            json.dumps({**good, "salt": "not base64!"}).encode(),
            json.dumps({**good, "key": "AAAA"}).encode(),
            json.dumps({**good, "mac": None}).encode(),
            json.dumps({k: v for k, v in good.items() if k != "mac"}).encode(),
        ]
        for data in hostile:
            with self.subTest(data=data[:40]):
                with self.assertRaises(kt.Failure) as caught:
                    kt.open_recovery(data, PASSWORD)
                self.assertEqual(caught.exception.code, "no-recovery")

    # --- arguments -----------------------------------------------------------

    def test_usage(self) -> None:
        for argv in ([], ["delete"], ["on", "off"], ["status", "--force"]):
            with self.subTest(argv=argv):
                code, out, _ = self.run_main(argv, FakeKeyring(), FakeCreds())
                self.assertEqual((code, out), (2, {"ok": False, "error": "usage"}))

    def test_too_few_password_lines(self) -> None:
        code, out, _ = self.run_main(["recover", "--password-stdin"], FakeKeyring(), FakeCreds(), "")
        # One empty line is not two passwords.
        self.assertEqual(out, {"ok": False, "error": "usage"})

    def test_status(self) -> None:
        code, out, _ = self.run_main(["status"], FakeKeyring(), FakeCreds())
        self.assertEqual(out, {"ok": True, "on": False, "recovery": False})

    def test_key_text(self) -> None:
        key = kt.new_key()
        self.assertNotIn("\n", key)
        self.assertNotIn("=", key)
        self.assertEqual(kt.key_text(kt.key_bytes(key)), key)
        with self.assertRaises(kt.Failure):
            kt.key_bytes("abc")


if __name__ == "__main__":
    unittest.main()
