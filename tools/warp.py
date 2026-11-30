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

import os
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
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

signed_inrelease = cd.verified_inrelease


def verified_release() -> str:
    """InRelease if Warp's repository has one, else Release with Release.gpg.

    Warp's repository has no InRelease (HTTP 404 in CI, 2026-11-30), so the
    older pair is checked the same way: Warp's key, the pinned fingerprint,
    and only the signed text goes on.
    """
    try:
        return signed_inrelease()
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
    key = cd.fetch(cd.KEY_URL)
    release = cd.fetch(f"{cd.REPO}/dists/{cd.SUITE}/Release")
    signature = cd.fetch(f"{cd.REPO}/dists/{cd.SUITE}/Release.gpg")
    with tempfile.TemporaryDirectory() as home:
        env = dict(os.environ, GNUPGHOME=home)
        h = Path(home)
        (h / "Release").write_bytes(release)
        (h / "Release.gpg").write_bytes(signature)
        subprocess.run(["gpg", "--batch", "--quiet", "--import"], input=key, env=env, check=True)
        out = subprocess.run(
            ["gpg", "--batch", "--status-file", str(h / "status"), "--verify", str(h / "Release.gpg"), str(h / "Release")],
            env=env, capture_output=True,
        )
        status = (h / "status").read_text(encoding="utf-8", errors="replace") if (h / "status").exists() else ""
    if out.returncode != 0:
        raise cd.PinError("Release.gpg does not verify Release:\n" + out.stderr.decode("utf-8", "replace"))
    sigs = []
    for line in status.splitlines():
        parts = line.split()
        if parts[:2] == ["[GNUPG:]", "VALIDSIG"]:
            sigs += [parts[-1], parts[2]] if len(parts) > 3 else parts[2:]
    if cd.KEY_FINGERPRINT not in sigs:
        raise cd.PinError(f"Release is signed by {sigs}, not Warp's key {cd.KEY_FINGERPRINT}")
    return release.decode("utf-8")


cd.verified_inrelease = verified_release

# Warp's index points outside the repository folder: Filename is
# ../../stable/v<version>/warp-terminal_<version>_amd64.deb, that is
# https://releases.warp.dev/stable/... (CI, 2026-11-30).
FILES = "https://releases.warp.dev/stable/"

shared_newest = cd.newest
shared_check_pins = cd.check_pins


def newest(packages: str, deb_arch: str) -> dict[str, str]:
    """The shared checks of the index entry, for Warp's Filename outside pool/."""
    stanzas = cd.parse_stanzas(packages)
    real = {}
    for s in stanzas:
        name = s.get("Filename", "")
        if s.get("Package") == cd.PACKAGE and name:
            url = urllib.parse.urljoin(cd.REPO + "/", name)
            if url.startswith(FILES) and ".." not in url:
                s["Filename"] = "pool/" + url[len(FILES):]
                real[s["Filename"]] = url
    text = "\n\n".join("\n".join(f"{k}: {v}" for k, v in s.items()) for s in stanzas)
    try:
        best = shared_newest(text, deb_arch)
    except cd.PinError:
        # Say what the index has, so that the next fix is not a guess.
        for s in stanzas:
            if s.get("Package") == cd.PACKAGE:
                print(f"warp: index has Filename={s.get('Filename')!r} SHA256={s.get('SHA256')!r}", file=sys.stderr)
        raise
    return dict(best, URL=real.get(best["Filename"], ""))


def latest_pins() -> dict[str, cd.Pin]:
    hashes = cd.release_hashes(cd.verified_inrelease())
    pins = {}
    for arch, deb_arch in cd.ARCHES.items():
        p = newest(cd.packages_index(hashes, deb_arch), deb_arch)
        if not p["URL"]:
            raise cd.PinError(f"{p['Filename']} is not under {FILES}")
        pins[arch] = cd.Pin(arch, p["URL"], p["SHA256"], int(p["Size"]))
    return pins


def check_pins(pins: dict[str, cd.Pin]) -> list[str]:
    """The shared checks, with Warp's file folder in place of the pool."""
    problems = [p for p in shared_check_pins(pins) if f"is not in {cd.VENDOR}'s apt repository" not in p]
    for arch, pin in sorted(pins.items()):
        if not pin.url.startswith(FILES) or ".." in pin.url:
            problems.append(f"{arch}: {pin.url} is not under {FILES}")
    return problems


cd.newest = newest
cd.latest_pins = latest_pins
cd.check_pins = check_pins

if __name__ == "__main__":
    sys.exit(cd.main())
