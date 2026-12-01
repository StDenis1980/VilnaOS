#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Pins of the Kiro .deb packages for their extra-data Flatpak.

    python3 tools/kiro.py check            # the pins are well formed (no network)
    python3 tools/kiro.py latest           # compare the pins with Kiro's download feeds
    python3 tools/kiro.py latest --write   # move the pins to the newest release

Kiro has no apt repository. Its desktop updater reads one JSON feed per
platform on prod.download.desktop.kiro.dev (``currentRelease`` and
``releases[].updateTo.url``), and the download page links the same signed
.deb files. The feeds carry no hashes, so ``latest`` downloads each .deb over
HTTPS and hashes it, like tools/cursor_apps.py does for Anysphere's apps.
Stdlib only.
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
APP_DIR = ROOT / "thirdparty" / "kiro"
APP_ID = "io.github.stdenis1980.Kiro"
MANIFEST = APP_DIR / f"{APP_ID}.yml"
METAINFO = APP_DIR / f"{APP_ID}.metainfo.xml"
HOST = "https://prod.download.desktop.kiro.dev/"
FEED = HOST + "stable/metadata-linux-{platform}-deb-stable.json"
# Flatpak architecture -> Kiro's platform name.
ARCHES = {"x86_64": "x64", "aarch64": "arm64"}
DEB = re.compile(
    re.escape(HOST)
    + r"releases/stable/linux-(?P<platform>x64|arm64)/signed/(?P<version>[0-9][0-9A-Za-z.+~-]*)"
    r"/deb/kiro-ide-(?P=version)-stable-linux-(?P=platform)\.deb"
)

PinError = cd.PinError
Pin = cd.Pin


def version_of(url: str) -> str:
    m = DEB.fullmatch(url)
    return m["version"] if m else ""


def platform_of(url: str) -> str:
    m = DEB.fullmatch(url)
    return m["platform"] if m else ""


def feed_release(feed: object, platform: str) -> str:
    """The .deb address of the current release named in a feed, checked."""
    if not isinstance(feed, dict):
        raise PinError(f"{platform}: the feed is not a JSON object")
    current = feed.get("currentRelease")
    releases = feed.get("releases")
    if not isinstance(current, str) or not current or not isinstance(releases, list):
        raise PinError(f"{platform}: the feed has no currentRelease and releases")
    for release in releases:
        if not isinstance(release, dict) or release.get("version") != current:
            continue
        update = release.get("updateTo")
        url = update.get("url") if isinstance(update, dict) else None
        if not isinstance(url, str) or not url.endswith(".deb"):
            continue
        m = DEB.fullmatch(url)
        if not m or m["platform"] != platform or m["version"] != current:
            raise PinError(f"{platform}: {url!r} is not Kiro's {platform} .deb of {current}")
        return url
    raise PinError(f"{platform}: the feed has no .deb for its current release {current!r}")


def check_pins(pins: dict[str, Pin]) -> list[str]:
    problems = []
    if set(pins) != set(ARCHES):
        problems.append(f"extra-data for {sorted(pins)}, expected {sorted(ARCHES)}")
    for arch, pin in sorted(pins.items()):
        if platform_of(pin.url) != ARCHES.get(arch):
            problems.append(f"{arch}: {pin.url} is not Kiro's {ARCHES.get(arch, '?')} .deb on {HOST}")
        if not cd.HEX64.fullmatch(pin.sha256) or pin.sha256 == "0" * 64:
            problems.append(f"{arch}: no SHA-256 pinned")
        if pin.size <= 0:
            problems.append(f"{arch}: no size pinned")
        if version_of(pin.url) in ("", "0.0.0"):
            problems.append(f"{arch}: no version pinned")
    versions = {version_of(p.url) for p in pins.values()}
    if len(versions) > 1:
        problems.append(f"the architectures pin different versions: {sorted(versions)}")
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
        metainfo = re.sub(r'\n\s*<release version="0\.0\.0" date="[^"]*"/>', "", metainfo)
    return manifest, metainfo


def fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "vilna-flatpak-pins"})
    with urllib.request.urlopen(req, timeout=300) as r:
        return r.read()


def latest_pins() -> dict[str, Pin]:
    pins = {}
    for arch, platform in ARCHES.items():
        url = feed_release(json.loads(fetch(FEED.format(platform=platform))), platform)
        data = fetch(url)
        pins[arch] = Pin(arch, url, hashlib.sha256(data).hexdigest(), len(data))
    versions = {version_of(p.url) for p in pins.values()}
    if len(versions) != 1:
        raise PinError(f"the newest versions differ between architectures: {sorted(versions)}")
    return pins


def cmd_check() -> int:
    pins = cd.read_pins(MANIFEST.read_text(encoding="utf-8"))
    problems = check_pins(pins)
    meta = cd.metainfo_version(METAINFO.read_text(encoding="utf-8"))
    versions = {version_of(p.url) for p in pins.values()}
    if versions and meta not in versions:
        problems.append(f"metainfo's newest release is {meta!r}, the pins are {sorted(versions)}")
    for p in problems:
        print(f"kiro: {p}", file=sys.stderr)
    if not problems:
        print(f"kiro {meta}: pins ok")
    return 1 if problems else 0


def cmd_latest(write: bool) -> int:
    manifest = MANIFEST.read_text(encoding="utf-8")
    current = cd.read_pins(manifest)
    new = latest_pins()
    for arch, pin in sorted(new.items()):
        print(f"kiro {arch}: {version_of(pin.url)} {pin.size} {pin.sha256} {pin.url}")
    if new == current:
        print("kiro: the pins are the newest version")
        return 0
    if write:
        m, meta = write_pins(manifest, METAINFO.read_text(encoding="utf-8"), new, datetime.date.today())
        MANIFEST.write_text(m, encoding="utf-8")
        METAINFO.write_text(meta, encoding="utf-8")
        print("kiro: pins moved; review the diff, then commit")
        return 0
    print("kiro: the pins are not the newest version (run with --write)", file=sys.stderr)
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
        print(f"kiro: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
