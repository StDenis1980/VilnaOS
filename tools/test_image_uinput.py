#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The image must not open /dev/uinput to the person (ADR 0029).

Sandro counts a button press as real only when it comes from a real input
device. Anything that gives the person's programs write access to /dev/uinput
lets a program make such events itself. So the image does not pull in packages
whose udev rules do that. The VM check that completes this one is in
image/docs/composition.md, section "Перевірка у VM".
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PATTERNS = ROOT / "obs" / "packages" / "patterns-vilna" / "patterns-vilna.spec"

# Packages known to open /dev/uinput to the active person (uaccess).
OPENS_UINPUT = {"steam-devices"}


class ImageKeepsUinputClosed(unittest.TestCase):
    def test_no_package_that_opens_uinput_is_pulled_in(self) -> None:
        spec = PATTERNS.read_text(encoding="utf-8")
        base = spec.split("%package games")[0]  # vilna_base is the whole image
        wanted = set(re.findall(r"^(?:Requires|Recommends|Suggests):\s*(\S+)", base, re.MULTILINE))
        self.assertEqual(wanted & OPENS_UINPUT, set())

    def test_steam_devices_lives_only_in_the_games_pattern(self) -> None:
        spec = PATTERNS.read_text(encoding="utf-8")
        parts = re.split(r"^%package\s+", spec, flags=re.MULTILINE)
        owners = {
            part.split()[0]: set(re.findall(r"^Requires:\s*(\S+)", part, re.MULTILINE))
            for part in parts[1:]
        }
        self.assertIn("steam-devices", owners["games"])
        self.assertNotIn("steam-devices", owners["base"])

    def test_the_check_for_the_vm_is_written_down(self) -> None:
        text = (ROOT / "image" / "docs" / "composition.md").read_text(encoding="utf-8")
        self.assertIn("Перевірка у VM", text)
        self.assertIn("/dev/uinput", text)


if __name__ == "__main__":
    unittest.main()
