#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Prepare and verify the files of an image release (ADR 0028). Publishes nothing.

    release_image.py prepare Vilna-Live.x86_64-Build7.2.iso --out release/ \\
        --config obs/images/Vilna-Live/release.toml \\
        --webseed https://download.vilnaos.com/ --key <fingerprint of "Vilna Release">
    release_image.py verify release/ --public-key keys/vilna-release.asc

``release.toml`` names the build that was checked in a VM::

    version = "0.1.0-alpha1"
    build = "7.2"
    sha256 = "<64 hex digits of that ISO>"

``prepare`` refuses any other file, then writes into an empty folder the ISO
under its stable name, ``SHA256SUMS``, ``SHA256SUMS.asc`` (only with --key) and
a torrent with web seeds (BEP 19, no tracker). Upload order: ISO, torrent, and
the two SHA256SUMS files last.

A web seed ending in "/" is a folder that holds the file under its stable name;
any other one is the address of the file itself (the OBS build).

Needs ``gpg`` for --key and ``verify``; the standard library for the rest.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
from pathlib import Path

import tomllib

PIECE = 4 * 1024 * 1024
SUMS = "SHA256SUMS"
VERSION = re.compile(r"[0-9]+(\.[0-9]+)*(-[a-z]+[0-9]*)?")
HEX64 = re.compile(r"[0-9a-f]{64}")


class ReleaseError(Exception):
    pass


def read_config(path: Path) -> tuple[str, str]:
    """(version, sha256) of release.toml."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ReleaseError(f"{path}: {error}") from error
    version, build, sha = (data.get(key) for key in ("version", "build", "sha256"))
    if not isinstance(version, str) or not VERSION.fullmatch(version):
        raise ReleaseError(f"{path}: version must look like 0.1.0 or 0.1.0-alpha1")
    if not isinstance(build, str) or not build:
        raise ReleaseError(f"{path}: build (the OBS build number) is missing")
    if not isinstance(sha, str) or not HEX64.fullmatch(sha):
        raise ReleaseError(f"{path}: sha256 must be 64 lowercase hex digits")
    return version, sha


def bencode(value: object) -> bytes:
    if isinstance(value, int):
        return b"i%de" % value
    if isinstance(value, str):
        value = value.encode()
    if isinstance(value, bytes):
        return b"%d:%s" % (len(value), value)
    if isinstance(value, list):
        return b"l" + b"".join(map(bencode, value)) + b"e"
    if isinstance(value, dict):
        items = sorted((key.encode(), item) for key, item in value.items())
        return b"d" + b"".join(bencode(k) + bencode(v) for k, v in items) + b"e"
    raise TypeError(type(value).__name__)


def hash_file(path: Path, piece: int) -> tuple[str, bytes, int]:
    """One read of the file: SHA-256, the SHA-1 of each piece (torrent v1), size."""
    sha256 = hashlib.sha256()
    pieces = bytearray()
    size = 0
    with path.open("rb") as handle:
        while block := handle.read(piece):
            sha256.update(block)
            pieces += hashlib.sha1(block).digest()  # BitTorrent v1 asks for SHA-1
            size += len(block)
    return sha256.hexdigest(), bytes(pieces), size


def seed_url(seed: str, name: str) -> str:
    parts = urllib.parse.urlsplit(seed)
    if parts.scheme != "https" or not parts.netloc:
        raise ReleaseError(f"web seed must be an https address: {seed}")
    return seed + name if seed.endswith("/") else seed


def gpg(args: list[str], home: str | None = None) -> str:
    command = ["gpg", "--batch", "--status-fd", "1"]
    if home:
        command += ["--homedir", home]
    try:
        done = subprocess.run(command + args, capture_output=True, text=True, check=False)
    except FileNotFoundError as error:
        raise ReleaseError("gpg is not installed") from error
    if done.returncode != 0:
        raise ReleaseError(f"gpg failed: {done.stderr.strip()}")
    return done.stdout


def prepare(
    iso: Path, out: Path, config: Path, webseeds: list[str], key: str | None, piece: int = PIECE
) -> str:
    """Write the release folder and return the stable name of the ISO."""
    version, expected = read_config(config)
    name = f"Vilna-Live-{version}-x86_64.iso"
    urls = [seed_url(seed, name) for seed in webseeds]
    if not urls:
        raise ReleaseError("at least one --webseed: without one nobody seeds the torrent")
    if out.exists() and any(out.iterdir()):
        raise ReleaseError(f"{out} is not empty: a release is written once")
    out.mkdir(parents=True, exist_ok=True)
    # Hash the copy, not the source: what is signed is what gets uploaded.
    target = out / name
    shutil.copyfile(iso, target)
    sha256, pieces, size = hash_file(target, piece)
    if sha256 != expected:
        target.unlink()
        raise ReleaseError(f"{iso} is not the checked build: SHA-256 {sha256}, not {expected}")
    (out / SUMS).write_text(f"{sha256}  {name}\n", encoding="ascii")
    torrent = {
        "info": {"name": name, "length": size, "piece length": piece, "pieces": pieces},
        "url-list": urls,
    }
    (out / f"{name}.torrent").write_bytes(bencode(torrent))
    if key:
        gpg(
            ["--local-user", key, "--armor", "--detach-sign",
             "--output", str(out / f"{SUMS}.asc"), str(out / SUMS)]
        )
    return name


def verify(folder: Path, public_key: Path) -> list[str]:
    """Check the signature against this key only, then every listed file."""
    sums, signature = folder / SUMS, folder / f"{SUMS}.asc"
    for path in (sums, signature, public_key):
        if not path.is_file():
            raise ReleaseError(f"{path} is missing")
    # A keyring of our own: a key the user happens to have must not count.
    with tempfile.TemporaryDirectory() as home:
        try:
            gpg(["--import", str(public_key)], home)
            status = gpg(["--verify", str(signature), str(sums)], home)
        finally:
            subprocess.run(
                ["gpgconf", "--homedir", home, "--kill", "all"], capture_output=True, check=False
            )
    # gpg exits 0 for an expired or revoked key; GOODSIG is only for a usable one.
    if "[GNUPG:] GOODSIG " not in status:
        raise ReleaseError(f"{signature}: the key or signature is expired or revoked")
    checked = []
    for line in sums.read_text(encoding="utf-8").splitlines():
        digest, separator, name = line.partition("  ")
        if not separator or not HEX64.fullmatch(digest) or name != Path(name).name:
            raise ReleaseError(f"{sums}: bad line: {line!r}")
        if not (folder / name).is_file():
            raise ReleaseError(f"{folder / name} is missing")
        if hash_file(folder / name, PIECE)[0] != digest:
            raise ReleaseError(f"{name}: SHA-256 does not match")
        checked.append(name)
    if not checked:
        raise ReleaseError(f"{sums} lists no file")
    return checked


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    make = commands.add_parser("prepare")
    make.add_argument("iso", type=Path)
    make.add_argument("--out", type=Path, required=True)
    make.add_argument("--config", type=Path, required=True)
    make.add_argument("--webseed", action="append", default=[])
    make.add_argument("--key", help="gpg key that signs SHA256SUMS")
    check = commands.add_parser("verify")
    check.add_argument("folder", type=Path)
    check.add_argument("--public-key", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "prepare":
            name = prepare(args.iso, args.out, args.config, args.webseed, args.key)
            signed = "signed" if args.key else "NOT signed (no --key): do not publish"
            print(f"{args.out}: {name}, {SUMS} {signed}")
        else:
            for name in verify(args.folder, args.public_key):
                print(f"{name}: signature and SHA-256 are good")
    except (ReleaseError, OSError) as error:
        print(f"release_image: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
