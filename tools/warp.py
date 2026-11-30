#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Pins of Warp's terminal .deb for its extra-data Flatpak.

    python3 tools/warp.py check            # the pins are well formed (no network)
    python3 tools/warp.py latest           # compare the pins with Warp's apt index
    python3 tools/warp.py latest --write   # move the pins to the newest version

Warp publishes its terminal in a signed apt repository, amd64 only. So this
is tools/claude_desktop.py with Warp's repository, key and package: ``latest``
checks the InRelease signature with Warp's key (fingerprint pinned below),
checks the Packages index against InRelease and pins the newest
warp-terminal from it.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import claude_desktop as cd  # noqa: E402

cd.APP = cd.ROOT / "thirdparty" / "warp"
cd.APP_ID = "io.github.stdenis1980.Warp"
cd.MANIFEST = cd.APP / f"{cd.APP_ID}.yml"
cd.METAINFO = cd.APP / f"{cd.APP_ID}.metainfo.xml"
cd.REPO = "https://releases.warp.dev/linux/deb"
cd.KEY_URL = "https://releases.warp.dev/linux/keys/warp.asc"
cd.SUITE = "stable"
cd.COMPONENT = "main"
cd.PACKAGE = "warp-terminal"
# Warp's primary key, as Warp's own post on its new signing subkey gives it
# (warp.dev/blog/updated-gpg-signing-key-for-warp-linux-releases, 2026-11-04).
# InRelease is signed by a subkey; gpg reports the primary key too.
cd.KEY_FINGERPRINT = "0913165C78D5B7A41B42AC657FF7AB39D60F803F"
cd.NAME = "warp"
cd.VENDOR = "Warp"
cd.TOOL = "tools/warp.py"
cd.ARCHES = {"x86_64": "amd64"}

if __name__ == "__main__":
    sys.exit(cd.main())
