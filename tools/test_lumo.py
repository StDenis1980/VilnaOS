#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/lumo.py (no network).

Run: python3 tools/test_lumo.py
"""

from __future__ import annotations

import datetime
import hashlib
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import lumo  # noqa: E402


def deb(version: str) -> str:
    return f"https://lumo.protondownload.com/linux/{version}/Lumo_{version}_amd64.deb"


def release(version: str, url: str | None = None, sha512: str = "ab" * 64, category: str = "Stable") -> dict:
    return {
        "CategoryName": category,
        "Version": version,
        "ReleaseDate": "2026-12-01",
        "File": [
            {"Url": url or deb(version), "Sha512CheckSum": sha512, "Identifier": ".deb (Ubuntu/Debian)"},
            {
                "Url": f"https://lumo.protondownload.com/linux/{version}/Lumo-{version}-1.x86_64.rpm",
                "Sha512CheckSum": "cd" * 64,
                "Identifier": ".rpm (Fedora/RHEL)",
            },
        ],
    }


class Feed(unittest.TestCase):
    def test_takes_the_newest_stable_deb(self) -> None:
        feed = {"Releases": [release("0.5.9"), release("0.6.0", category="EarlyAccess"), release("0.5.11")]}
        self.assertEqual(lumo.feed_release(feed), (deb("0.5.11"), "ab" * 64))

    def test_refuses_a_file_on_another_host(self) -> None:
        bad = deb("0.5.11").replace("lumo.protondownload.com", "example.org")
        with self.assertRaises(lumo.PinError):
            lumo.feed_release({"Releases": [release("0.5.11", bad)]})

    def test_refuses_a_file_of_another_version(self) -> None:
        with self.assertRaises(lumo.PinError):
            lumo.feed_release({"Releases": [release("0.5.11", deb("0.5.10"))]})

    def test_refuses_a_release_without_proton_hash(self) -> None:
        with self.assertRaises(lumo.PinError):
            lumo.feed_release({"Releases": [release("0.5.11", sha512="")]})

    def test_refuses_a_broken_feed(self) -> None:
        for bad in ([], {}, {"Releases": "x"}, {"Releases": [release("1.0", category="Alpha")]}):
            with self.assertRaises(lumo.PinError):
                lumo.feed_release(bad)


class Download(unittest.TestCase):
    def test_a_file_that_is_not_protons_is_refused(self) -> None:
        data = b"not the published package"
        with self.assertRaises(lumo.PinError):
            lumo.verified(data, hashlib.sha512(b"the published package").hexdigest())

    def test_protons_file_gets_its_sha256_and_size(self) -> None:
        data = b"the published package"
        pin = lumo.verified(data, hashlib.sha512(data).hexdigest())
        self.assertEqual((pin.sha256, pin.size), (hashlib.sha256(data).hexdigest(), len(data)))


class Pins(unittest.TestCase):
    def test_written_pin_checks_and_names_the_release(self) -> None:
        manifest = lumo.MANIFEST.read_text(encoding="utf-8")
        metainfo = lumo.METAINFO.read_text(encoding="utf-8")
        new = {"x86_64": lumo.Pin("x86_64", deb("0.6.2"), "ab" * 32, 1000)}
        m, meta = lumo.write_pins(manifest, metainfo, new, datetime.date(2026, 12, 9))
        self.assertEqual(lumo.cd.read_pins(m), new)
        self.assertEqual(lumo.check_pins(new), [])
        self.assertEqual(lumo.cd.metainfo_version(meta), "0.6.2")

    def test_a_pin_off_protons_host_is_refused(self) -> None:
        bad = {"x86_64": lumo.Pin("x86_64", "https://example.org/Lumo_0.5.11_amd64.deb", "ab" * 32, 1)}
        self.assertTrue(lumo.check_pins(bad))


if __name__ == "__main__":
    unittest.main()
