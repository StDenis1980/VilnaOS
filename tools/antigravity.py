#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Pins of Google's Antigravity .deb for its extra-data Flatpak.

    python3 tools/antigravity.py check            # the pins are well formed (no network)
    python3 tools/antigravity.py latest           # compare the pins with Google's apt index
    python3 tools/antigravity.py latest --write   # move the pins to the newest version

Google publishes Antigravity for Debian and Ubuntu in a signed apt
repository on Artifact Registry, amd64 only. So this is
tools/claude_desktop.py with Google's repository, key and package: ``latest``
checks the InRelease signature with the pinned key, checks the Packages index
against InRelease and pins the newest antigravity from it.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import claude_desktop as cd  # noqa: E402

cd.APP = cd.ROOT / "thirdparty" / "antigravity"
cd.APP_ID = "io.github.stdenis1980.Antigravity"
cd.MANIFEST = cd.APP / f"{cd.APP_ID}.yml"
cd.METAINFO = cd.APP / f"{cd.APP_ID}.metainfo.xml"
cd.REPO = "https://us-central1-apt.pkg.dev/projects/antigravity-auto-updater-dev"
cd.KEY_URL = "https://us-central1-apt.pkg.dev/doc/repo-signing-key.gpg"
cd.SUITE = "antigravity-debian"
cd.COMPONENT = "main"
cd.PACKAGE = "antigravity"
# Artifact Registry's apt signing key. The fingerprint is the one install
# guides for this repository give (2026-11-30); CI checks it against the
# served key and the InRelease signature, and a different key is an error.
cd.KEY_FINGERPRINT = "35BAA0B33E9EB396F59CA838C0BA5CE6DC6315A3"
cd.NAME = "antigravity"
cd.VENDOR = "Google"
cd.TOOL = "tools/antigravity.py"
# Artifact Registry may add a suffix after the architecture in the file name.
cd.DEB_NAME = r"/{package}_(?P<version>[^_/]+)_(?P<arch>amd64)[^/]*\.deb$"
cd.ARCHES = {"x86_64": "amd64"}

if __name__ == "__main__":
    sys.exit(cd.main())
