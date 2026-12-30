# SPDX-License-Identifier: GPL-3.0-or-later
"""The name of the recovery key in the kernel keyring (#879, D339).

`encryption.steps` hands the recovery key to sdbootutil through the user
keyring as `%user:sdbootutil`. Since sdbootutil 1+git20260827.786f9a8
(commit 72f5cf8, "Refactor enrollment interface and deprecate the old one")
the recovery key has its own entry, `%user:sdbootutil-key`, and
`%user:sdbootutil` is read last, as a deprecated fallback. If a later
sdbootutil drops that fallback, it finds no key and enrolls a random one,
and the key the person wrote down does not open the disk.

The fix proposed for #879 puts the key under both names, so that older
sdbootutil (which reads only `sdbootutil`) and newer ones (which prefer
`sdbootutil-key`) both enroll the key the person saw.

Nothing real runs here: no sdbootutil, no keyctl, no disk, no root and no
network. A fake system keeps a keyring of its own in memory, and a fake
sdbootutil picks the recovery key from it the way one of three versions
does, following the upstream source:

- "old": before 1+git20260827.786f9a8, `%user:sdbootutil` only;
- "current": since then (also 1.0.0, 1.0.1 and Tumbleweed
  1+git20261222.ba7c1eb), `--ask-key`, then KEY, then
  `%user:sdbootutil-key`, then the recovery PIN, then the deprecated
  `%user:sdbootutil`, else a generated key;
- "future": as "current", but without the deprecated fallback.

The installer gives no --ask-key, KEY or recovery PIN at this step, so the
fakes leave those out. The recovery key is made at run time by
`encryption.recovery_key()`, so no key-like string is written here.

With the fix of #879 applied, no test here is marked xfail.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from vilna_installer import encryption

VERSIONS = ("old", "current", "future")
METHODS = encryption.ENCRYPTED
NEW_NAME = "sdbootutil-key"
OLD_NAME = "sdbootutil"
# A key nobody chose: what sdbootutil enrolls when it finds none.
GENERATED = "generated-by-the-fake-sdbootutil"

CRYPT_UUID = "0b0e8c5a-1111-4222-8333-944455556666"
ROOT_UUID = "7c7c7c7c-1111-4222-8333-944455556666"


class FakeSystem:
    """A keyring in memory, a fake sdbootutil of one version, and a record of calls."""

    def __init__(self, version: str):
        assert version in VERSIONS
        self.version = version
        self.keyring: dict[str, bytes] = {}
        self.calls: list[tuple[list[str], bytes | None]] = []
        # What each "sdbootutil --method=recovery-key enroll" enrolled, and from where.
        self.enrolled: list[tuple[str, str]] = []
        self.purged: list[str] = []

    def __call__(self, argv, input=None, **_kw):
        argv = list(argv)
        self.calls.append((argv, input))
        if argv[0] == "keyctl":
            self._keyctl(argv, input)
        elif "sdbootutil" in argv and "enroll" in argv and "--method=recovery-key" in argv:
            self.enrolled.append(self._recovery_key())
        return subprocess.CompletedProcess(argv, 0, b"", b"")

    def _keyctl(self, argv: list[str], data: bytes | None) -> None:
        if argv[1:3] == ["padd", "user"] and argv[4:] == ["@u"]:
            assert data is not None, "keyctl padd reads the key from standard input"
            self.keyring[argv[3]] = data
        elif argv[1:3] == ["purge", "user"]:
            self.keyring.pop(argv[3], None)
            self.purged.append(argv[3])
        else:
            raise AssertionError(f"unexpected keyctl call {argv}")

    def _read(self, name: str) -> str | None:
        data = self.keyring.get(name)
        return None if data is None else data.decode("utf-8")

    def _recovery_key(self) -> tuple[str, str]:
        new = self._read(NEW_NAME)
        old = self._read(OLD_NAME)
        if self.version == "old":
            return (old, OLD_NAME) if old is not None else (GENERATED, "generated")
        if new is not None:
            return new, NEW_NAME
        if self.version == "current" and old is not None:
            return old, f"{OLD_NAME} (deprecated)"
        return GENERATED, "generated"


def install(tmp_path: Path, method: str, version: str, key: str) -> FakeSystem:
    """The encryption steps of one installation, then the keyring cleanup."""
    (tmp_path / "k").write_bytes(
        bytes(range(256)) * 4
    )  # the installer key file of slot 0, invented
    (tmp_path / "etc/kernel").mkdir(parents=True, exist_ok=True)
    cmdline = tmp_path / "etc/kernel/cmdline"
    if not cmdline.exists():
        cmdline.write_text("quiet splash\n", encoding="utf-8")
    todo = encryption.steps(
        method,
        crypt_part="/dev/nvme0n1p2",
        crypt_uuid=CRYPT_UUID,
        root_uuid=ROOT_UUID,
        root=str(tmp_path),
        key_file=tmp_path / "k",
    )
    fake = FakeSystem(version)
    secrets = {"recovery_key": key, "passphrase": "correct horse battery", "pin": "1234"}
    encryption.run_steps(todo, secrets.get, root=tmp_path, key_file=tmp_path / "k", run=fake)
    encryption.run_steps(
        encryption.forget_keys(), secrets.get, root=tmp_path, key_file=None, run=fake
    )
    return fake


# --- what sdbootutil enrolls ---------------------------------------------------------


@pytest.mark.parametrize(
    "version",
    [
        "old",
        "current",
        "future",
    ],
)
@pytest.mark.parametrize("method", METHODS)
def test_every_sdbootutil_enrolls_the_key_the_person_saw(tmp_path, method, version):
    key = encryption.recovery_key()
    fake = install(tmp_path, method, version, key)
    assert len(fake.enrolled) == 1
    enrolled, _source = fake.enrolled[0]
    assert enrolled == key, f"{version} sdbootutil enrolled a key the person never saw"


def test_the_fake_future_sdbootutil_generates_a_key_when_only_the_old_name_is_there():
    """The risk of #879, in the fake itself: only the old name, so a future sdbootutil
    finds no key and enrolls one of its own."""
    fake = FakeSystem("future")
    fake.keyring = {OLD_NAME: b"only-the-old-entry"}
    assert fake._recovery_key() == (GENERATED, "generated")
    current = FakeSystem("current")
    current.keyring = {OLD_NAME: b"only-the-old-entry"}
    assert current._recovery_key() == ("only-the-old-entry", f"{OLD_NAME} (deprecated)")


# --- where the key goes --------------------------------------------------------------


@pytest.mark.parametrize("method", METHODS)
def test_the_key_is_written_under_the_current_name(tmp_path, method):
    key = encryption.recovery_key()
    fake = install(tmp_path, method, "current", key)
    given = {a[3]: data for a, data in fake.calls if a[0] == "keyctl" and a[1] == "padd"}
    assert given[NEW_NAME] == key.encode()
    assert all(
        a[4:] == ["@u"]
        for a, _ in fake.calls
        if a[0] == "keyctl" and a[1] == "padd" and a[3] == NEW_NAME
    )


@pytest.mark.parametrize("method", METHODS)
def test_the_key_is_still_written_under_the_old_name_for_older_sdbootutil(tmp_path, method):
    key = encryption.recovery_key()
    fake = install(tmp_path, method, "old", key)
    given = {a[3]: data for a, data in fake.calls if a[0] == "keyctl" and a[1] == "padd"}
    assert given.get(OLD_NAME) == key.encode()
    assert fake.enrolled == [(key, OLD_NAME)]


@pytest.mark.parametrize("method", METHODS)
def test_the_key_is_in_the_keyring_before_sdbootutil_enrolls_it(tmp_path, method):
    key = encryption.recovery_key()
    fake = install(tmp_path, method, "current", key)
    enroll = next(
        i
        for i, (a, _) in enumerate(fake.calls)
        if "sdbootutil" in a and "--method=recovery-key" in a
    )
    padds = [i for i, (a, _) in enumerate(fake.calls) if a[0] == "keyctl" and a[1] == "padd"]
    assert padds and max(padds) < enroll


@pytest.mark.parametrize("method", METHODS)
def test_the_key_never_goes_on_a_command_line(tmp_path, method):
    key = encryption.recovery_key()
    fake = install(tmp_path, method, "current", key)
    for argv, _ in fake.calls:
        assert key not in " ".join(argv)
        assert key.replace("-", "") not in " ".join(argv)


# --- cleanup -------------------------------------------------------------------------


@pytest.mark.parametrize("method", METHODS)
def test_both_names_are_purged_afterwards(tmp_path, method):
    key = encryption.recovery_key()
    fake = install(tmp_path, method, "current", key)
    assert OLD_NAME in fake.purged
    assert NEW_NAME in fake.purged, "sdbootutil-key is not purged from the keyring"
    assert NEW_NAME not in fake.keyring and OLD_NAME not in fake.keyring


def test_forget_keys_names_both_entries():
    names = {step.argv[3] for step in encryption.forget_keys()}
    assert OLD_NAME in names
    assert "cryptenroll" in names and "sdbootutil-recovery-pin" in names
    assert NEW_NAME in names, "KEYRING_ENTRIES does not list sdbootutil-key"


def test_without_encryption_no_recovery_key_goes_to_the_keyring(tmp_path):
    (tmp_path / "etc/kernel").mkdir(parents=True)
    (tmp_path / "etc/kernel/cmdline").write_text("quiet splash\n", encoding="utf-8")
    todo = encryption.steps("none", root_uuid=ROOT_UUID, root=str(tmp_path))
    assert not any(s.argv[:2] == ("keyctl", "padd") for s in todo)


def test_the_fake_models_agree_with_each_other_on_the_new_name():
    """The fakes themselves: with sdbootutil-key present, every version that knows it uses it."""
    for version in ("current", "future"):
        fake = FakeSystem(version)
        fake.keyring = {NEW_NAME: b"new-entry", OLD_NAME: b"old-entry"}
        assert fake._recovery_key() == ("new-entry", NEW_NAME)
    old = FakeSystem("old")
    old.keyring = {NEW_NAME: b"new-entry", OLD_NAME: b"old-entry"}
    assert old._recovery_key() == ("old-entry", OLD_NAME)
