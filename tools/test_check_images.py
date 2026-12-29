#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The image check reads the branding packages out of zypper's solution."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "obs" / "tools"))

import check_images

SOLUTION = """\
Resolving package dependencies...

The following 3 NEW packages are going to be installed:
  gio-branding-Vilna gio-branding-openSUSE
  distribution-logos-openSUSE-Aeon

The following package is recommended, but will not be installed:
  gtk3-branding-openSUSE

3 new packages to install.
"""


class ForeignBrandingTest(unittest.TestCase):
    def test_only_what_would_be_installed_counts(self) -> None:
        self.assertEqual(
            check_images.foreign_branding(SOLUTION),
            ["distribution-logos-openSUSE-Aeon", "gio-branding-openSUSE"],
        )


if __name__ == "__main__":
    unittest.main()
