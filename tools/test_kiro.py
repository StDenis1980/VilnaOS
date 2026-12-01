#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/kiro.py (no network).

Run: python3 tools/test_kiro.py
"""

from __future__ import annotations

import datetime
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import kiro  # noqa: E402

BASE = "https://prod.download.desktop.kiro.dev/releases/stable"


def deb(platform: str, version: str) -> str:
    return f"{BASE}/linux-{platform}/signed/{version}/deb/kiro-ide-{version}-stable-linux-{platform}.deb"


def feed(platform: str, version: str, url: str | None = None) -> dict:
    tar = deb(platform, version).replace("/deb/", "/tar/").replace(".deb", ".tar.gz")
    return {
        "currentRelease": version,
        "releases": [
            {"version": "1.0.0", "updateTo": {"url": deb(platform, "1.0.0")}},
            {"version": version, "updateTo": {"url": tar}},
            {"version": version, "updateTo": {"url": url or deb(platform, version)}},
        ],
    }


class Feed(unittest.TestCase):
    def test_takes_the_deb_of_the_current_release(self) -> None:
        self.assertEqual(kiro.feed_release(feed("arm64", "1.4.154"), "arm64"), deb("arm64", "1.4.154"))

    def test_refuses_a_file_on_another_host(self) -> None:
        bad = deb("x64", "1.4.154").replace("prod.download.desktop.kiro.dev", "example.org")
        with self.assertRaises(kiro.PinError):
            kiro.feed_release(feed("x64", "1.4.154", bad), "x64")

    def test_refuses_the_other_architecture(self) -> None:
        with self.assertRaises(kiro.PinError):
            kiro.feed_release(feed("x64", "1.4.154", deb("arm64", "1.4.154")), "x64")

    def test_refuses_another_version(self) -> None:
        with self.assertRaises(kiro.PinError):
            kiro.feed_release(feed("x64", "1.4.154", deb("x64", "1.4.153")), "x64")

    def test_refuses_a_broken_feed(self) -> None:
        for bad in ([], {}, {"currentRelease": "1.0", "releases": "x"}, {"currentRelease": "9", "releases": []}):
            with self.assertRaises(kiro.PinError):
                kiro.feed_release(bad, "x64")


class Pins(unittest.TestCase):
    def test_written_pins_check_and_name_the_release(self) -> None:
        manifest = kiro.MANIFEST.read_text(encoding="utf-8")
        metainfo = kiro.METAINFO.read_text(encoding="utf-8")
        new = {
            arch: kiro.Pin(arch, deb(platform, "1.4.154"), "ab" * 32, 1000)
            for arch, platform in kiro.ARCHES.items()
        }
        m, meta = kiro.write_pins(manifest, metainfo, new, datetime.date(2026, 11, 30))
        self.assertEqual(kiro.cd.read_pins(m), new)
        self.assertEqual(kiro.check_pins(new), [])
        self.assertEqual(kiro.cd.metainfo_version(meta), "1.4.154")
        self.assertNotIn('version="0.0.0"', meta)
        self.assertNotIn("<releases>\n\n", meta)

    def test_pins_swapped_between_architectures_are_refused(self) -> None:
        swapped = {
            "x86_64": kiro.Pin("x86_64", deb("arm64", "1.4.154"), "ab" * 32, 1),
            "aarch64": kiro.Pin("aarch64", deb("x64", "1.4.154"), "ab" * 32, 1),
        }
        self.assertTrue(kiro.check_pins(swapped))


if __name__ == "__main__":
    unittest.main()
