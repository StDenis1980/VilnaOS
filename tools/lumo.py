#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Pin of Proton's Lumo .deb for its extra-data Flatpak (thirdparty/lumo).

    python3 tools/lumo.py check            # the pin is well formed (no network)
    python3 tools/lumo.py latest           # compare the pin with Proton's feed
    python3 tools/lumo.py latest --write   # move the pin to the newest release

Proton's download page and the app's own updater read one JSON feed per
platform: ``Releases[]`` with ``CategoryName``, ``Version`` and ``File[]``
(``Url``, ``Sha512CheckSum``, ``Identifier``). Flatpak's extra-data takes a
SHA-256, so ``latest`` downloads the .deb over HTTPS, checks it against
Proton's SHA-512 and hashes it. Only a file on lumo.protondownload.com of
the same version is accepted. Stdlib only.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import re
import sys
import urllib.request
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import claude_desktop as cd  # noqa: E402  (manifest and metainfo helpers)

ROOT = Path(__file__).resolve().parent.parent
APP_DIR = ROOT / "thirdparty" / "lumo"
APP_ID = "io.github.stdenis1980.Lumo"
MANIFEST = APP_DIR / f"{APP_ID}.yml"
METAINFO = APP_DIR / f"{APP_ID}.metainfo.xml"
FEED = "https://proton.me/download/lumo/desktop/linux/v1/version.json"
HOST = "https://lumo.protondownload.com/"
# Proton builds Lumo for x86_64 only.
ARCHES = {"x86_64": "amd64"}
VERSION = r"[0-9]+(?:\.[0-9]+){1,3}"
DEB = re.compile(re.escape(HOST) + rf"linux/(?P<version>{VERSION})/Lumo_(?P=version)_amd64\.deb")
HEX128 = re.compile(r"[0-9a-f]{128}")

PinError = cd.PinError
Pin = cd.Pin


def version_of(url: str) -> str:
    m = DEB.fullmatch(url)
    return m["version"] if m else ""


def _key(version: str) -> tuple[int, ...]:
    return tuple(int(p) for p in version.split("."))


def feed_release(feed: object) -> tuple[str, str]:
    """(.deb address, SHA-512) of the newest stable release in the feed, checked."""
    if not isinstance(feed, dict) or not isinstance(feed.get("Releases"), list):
        raise PinError("the feed has no Releases list")
    best: tuple[tuple[int, ...], str, str] | None = None
    for release in feed["Releases"]:
        if not isinstance(release, dict) or release.get("CategoryName") != "Stable":
            continue
        version = release.get("Version")
        files = release.get("File")
        if not isinstance(version, str) or not re.fullmatch(VERSION, version) or not isinstance(files, list):
            continue
        debs = [f for f in files if isinstance(f, dict) and str(f.get("Url", "")).endswith(".deb")]
        if not debs:
            continue
        if len(debs) > 1:
            raise PinError(f"{version}: the feed lists more than one .deb")
        url, sha512 = debs[0].get("Url"), debs[0].get("Sha512CheckSum")
        if not isinstance(url, str) or version_of(url) != version:
            raise PinError(f"{version}: {url!r} is not Proton's amd64 .deb of {version} on {HOST}")
        if not isinstance(sha512, str) or not HEX128.fullmatch(sha512.lower()):
            raise PinError(f"{version}: the feed gives no SHA-512 for the .deb")
        if best is None or _key(version) > best[0]:
            best = (_key(version), url, sha512.lower())
    if best is None:
        raise PinError("the feed has no stable release with a .deb")
    return best[1], best[2]


def check_pins(pins: dict[str, Pin]) -> list[str]:
    problems = []
    if set(pins) != set(ARCHES):
        problems.append(f"extra-data for {sorted(pins)}, expected {sorted(ARCHES)}")
    for arch, pin in sorted(pins.items()):
        if not version_of(pin.url):
            problems.append(f"{arch}: {pin.url} is not Proton's amd64 .deb on {HOST}")
        if not cd.HEX64.fullmatch(pin.sha256) or pin.sha256 == "0" * 64:
            problems.append(f"{arch}: no SHA-256 pinned")
        if pin.size <= 0:
            problems.append(f"{arch}: no size pinned")
    return problems


def write_pins(manifest: str, metainfo: str, new: dict[str, Pin], today: datetime.date) -> tuple[str, str]:
    version = version_of(next(iter(new.values())).url)
    manifest, _ = cd.write_pins(manifest, "", new, today)
    if cd.metainfo_version(metainfo) != version:
        metainfo = re.sub(
            r"(\n([ \t]*)<releases>\n)",
            lambda m: f'{m[1]}{m[2]}  <release version="{version}" date="{today.isoformat()}"/>\n',
            metainfo,
            count=1,
        )
    return manifest, metainfo


def verified(data: bytes, sha512: str) -> Pin:
    """The pin of a downloaded .deb whose SHA-512 is Proton's."""
    if hashlib.sha512(data).hexdigest() != sha512:
        raise PinError("the downloaded .deb does not match Proton's SHA-512")
    return Pin("x86_64", "", hashlib.sha256(data).hexdigest(), len(data))


def fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "vilna-flatpak-pins"})
    with urllib.request.urlopen(req, timeout=300) as r:
        return r.read()


def latest_pins() -> dict[str, Pin]:
    url, sha512 = feed_release(json.loads(fetch(FEED)))
    pin = verified(fetch(url), sha512)
    return {"x86_64": Pin("x86_64", url, pin.sha256, pin.size)}


def cmd_check() -> int:
    pins = cd.read_pins(MANIFEST.read_text(encoding="utf-8"))
    problems = check_pins(pins)
    meta = cd.metainfo_version(METAINFO.read_text(encoding="utf-8"))
    versions = {version_of(p.url) for p in pins.values()}
    if versions and meta not in versions:
        problems.append(f"metainfo's newest release is {meta!r}, the pin is {sorted(versions)}")
    for p in problems:
        print(f"lumo: {p}", file=sys.stderr)
    if not problems:
        print(f"lumo {meta}: pin ok")
    return 1 if problems else 0


def cmd_latest(write: bool) -> int:
    manifest = MANIFEST.read_text(encoding="utf-8")
    current = cd.read_pins(manifest)
    new = latest_pins()
    for arch, pin in sorted(new.items()):
        print(f"lumo {arch}: {version_of(pin.url)} {pin.size} {pin.sha256} {pin.url}")
    if new == current:
        print("lumo: the pin is the newest version")
        return 0
    if write:
        m, meta = write_pins(manifest, METAINFO.read_text(encoding="utf-8"), new, datetime.date.today())
        MANIFEST.write_text(m, encoding="utf-8")
        METAINFO.write_text(meta, encoding="utf-8")
        print("lumo: pin moved; review the diff, then commit")
        return 0
    print("lumo: the pin is not the newest version (run with --write)", file=sys.stderr)
    return 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    latest = sub.add_parser("latest")
    latest.add_argument("--write", action="store_true")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "check":
            return cmd_check()
        return cmd_latest(args.write)
    except (PinError, OSError, ValueError) as e:
        print(f"lumo: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
