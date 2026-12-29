#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests of release_image.py. The signing tests make a throwaway gpg key."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import release_image as release

DATA = b"not really an ISO " * 5000
SEEDS = ["https://download.vilnaos.com/", "https://obs.example/Vilna-Live-Build7.2.iso"]


def bdecode(data: bytes, at: int = 0):
    """Enough of bencode to read back what we write."""
    head = data[at:][:1]
    if head == b"i":
        end = data.index(b"e", at)
        return int(data[at + 1 : end]), end + 1
    if head in (b"l", b"d"):
        at += 1
        items = []
        while data[at:][:1] != b"e":
            item, at = bdecode(data, at)
            items.append(item)
        if head == b"l":
            return items, at + 1
        pairs = iter(items)
        return dict(zip(pairs, pairs)), at + 1
    colon = data.index(b":", at)
    end = colon + 1 + int(data[at:colon])
    return data[colon + 1 : end], end


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.iso = self.tmp / "Vilna-Live.x86_64-Build7.2.iso"
        self.iso.write_bytes(DATA)
        self.out = self.tmp / "release"
        self.config = self.write_config(hashlib.sha256(DATA).hexdigest())

    def write_config(self, sha: str, version: str = "0.1.0-alpha1") -> Path:
        path = self.tmp / "release.toml"
        path.write_text(f'version = "{version}"\nbuild = "7.2"\nsha256 = "{sha}"\n')
        return path

    def prepare(self, key=None, seeds=SEEDS):
        return release.prepare(self.iso, self.out, self.config, seeds, key, piece=1 << 14)


class Prepare(Base):
    def test_torrent_describes_the_file_that_was_written(self):
        name = self.prepare()
        torrent, _ = bdecode((self.out / f"{name}.torrent").read_bytes())
        info = torrent[b"info"]
        data = (self.out / name).read_bytes()
        size = info[b"piece length"]
        pieces = b"".join(
            hashlib.sha1(data[at : at + size]).digest() for at in range(0, len(data), size)
        )
        self.assertEqual(info[b"pieces"], pieces)
        self.assertEqual(info[b"length"], len(DATA))
        # A folder seed gets the stable name; a file address stays as it is.
        self.assertEqual(
            torrent[b"url-list"], [(SEEDS[0] + name).encode(), SEEDS[1].encode()]
        )

    def test_a_build_that_was_not_checked_is_refused(self):
        self.iso.write_bytes(DATA + b"x")
        with self.assertRaisesRegex(release.ReleaseError, "not the checked build"):
            self.prepare()
        self.assertEqual(list(self.out.iterdir()), [])

    def test_a_release_folder_is_not_overwritten(self):
        self.prepare()
        with self.assertRaisesRegex(release.ReleaseError, "not empty"):
            self.prepare()

    def test_web_seeds_must_be_https_and_there_must_be_one(self):
        for seeds in ([], ["http://download.vilnaos.com/"]):
            with self.subTest(seeds=seeds), self.assertRaises(release.ReleaseError):
                self.prepare(seeds=seeds)

    def test_a_version_cannot_leave_the_folder(self):
        self.write_config("0" * 64, version="../../x")
        with self.assertRaisesRegex(release.ReleaseError, "version"):
            self.prepare()


@unittest.skipUnless(shutil.which("gpg"), "gpg is not installed")
class Signature(Base):
    def make_key(self, user: str) -> Path:
        """A new key in a keyring of its own; returns the public key file."""
        home = tempfile.mkdtemp()
        os.chmod(home, 0o700)
        self.addCleanup(shutil.rmtree, home, ignore_errors=True)
        self.addCleanup(
            subprocess.run, ["gpgconf", "--homedir", home, "--kill", "all"], capture_output=True
        )
        run = ["gpg", "--homedir", home, "--batch", "--pinentry-mode", "loopback"]
        subprocess.run(
            run + ["--passphrase", "", "--quick-generate-key", user, "ed25519", "sign", "1d"],
            check=True,
            capture_output=True,
        )
        public = self.tmp / f"{user}.asc"
        public.write_bytes(
            subprocess.run(run + ["--armor", "--export"], check=True, capture_output=True).stdout
        )
        self.home = home
        return public

    def setUp(self):
        super().setUp()
        self.public = self.make_key("release-test")
        previous = os.environ.get("GNUPGHOME")
        os.environ["GNUPGHOME"] = self.home
        self.addCleanup(
            lambda: os.environ.pop("GNUPGHOME")
            if previous is None
            else os.environ.__setitem__("GNUPGHOME", previous)
        )
        self.name = self.prepare(key="release-test")

    def test_a_signed_release_verifies(self):
        self.assertEqual(release.verify(self.out, self.public), [self.name])

    def test_a_changed_image_fails(self):
        (self.out / self.name).write_bytes(DATA[:-1])
        with self.assertRaisesRegex(release.ReleaseError, "does not match"):
            release.verify(self.out, self.public)

    def test_new_sums_without_a_new_signature_fail(self):
        (self.out / self.name).write_bytes(b"other")
        digest = hashlib.sha256(b"other").hexdigest()
        (self.out / "SHA256SUMS").write_text(f"{digest}  {self.name}\n")
        with self.assertRaisesRegex(release.ReleaseError, "gpg failed"):
            release.verify(self.out, self.public)

    def test_another_key_does_not_count(self):
        # The signing key is in the user's keyring, but it is not the one asked for.
        other = self.make_key("someone-else")
        with self.assertRaisesRegex(release.ReleaseError, "gpg failed"):
            release.verify(self.out, other)


if __name__ == "__main__":
    unittest.main()
