# SPDX-License-Identifier: GPL-3.0-or-later
"""Test packages and a pretend container: no dpkg, distrobox or network."""

from __future__ import annotations

import gzip
import io
import lzma
import tarfile
from pathlib import Path

from vilna_deb.container import Result

CONTROL = """Package: {name}
Version: {version}
Architecture: {arch}
Maintainer: Example Maker <maker@example.org>
Installed-Size: 2048
Section: {section}
Depends: {depends}
Homepage: https://example.org/{name}
Description: An example program
 It does example things.
 .
 Second paragraph.
"""


def tar_bytes(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def ar(members: list[tuple[str, bytes]]) -> bytes:
    out = bytearray(b"!<arch>\n")
    for name, data in members:
        header = f"{name:<16}{0:<12}{0:<6}{0:<6}{100644:<8}{len(data):<10}".encode() + b"`\n"
        assert len(header) == 60
        out += header + data
        if len(data) % 2:
            out += b"\n"
    return bytes(out)


def make_deb(
    path: Path,
    name: str = "example",
    version: str = "1.2-3",
    arch: str = "amd64",
    section: str = "utils",
    depends: str = "libc6 (>= 2.34)",
    packing: str = "xz",
    scripts: tuple[str, ...] = ("postinst",),
    control: str | None = None,
) -> Path:
    text = (
        control
        if control is not None
        else CONTROL.format(name=name, version=version, arch=arch, section=section, depends=depends)
    )
    files = {"./control": text.encode()}
    for s in scripts:
        files[f"./{s}"] = b"#!/bin/sh\nexit 0\n"
    raw = tar_bytes(files)
    if packing == "gz":
        member, data = "control.tar.gz", gzip.compress(raw)
    elif packing == "xz":
        member, data = "control.tar.xz", lzma.compress(raw)
    elif packing == "none":
        member, data = "control.tar", raw
    else:
        raise ValueError(packing)
    path.write_bytes(
        ar(
            [
                ("debian-binary", b"2.0\n"),
                (member, data),
                ("data.tar.xz", lzma.compress(tar_bytes({}))),
            ]
        )
    )
    return path


class FakeRunner:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def run(self, argv, on_line=None):
        self.calls.append(list(argv))
        return Result(0, "")

    def stop(self) -> None:
        pass


class FakeContainer:
    """What dpkg and apt would do, in memory."""

    name = "vilna-debian"

    def __init__(self, files_in_container: dict[str, bytes] | None = None) -> None:
        self.runner = FakeRunner()
        self.made = False
        self.created = 0
        self.installed: dict[str, str] = {}
        self.package_files: dict[str, list[str]] = {}
        self.fs: dict[str, bytes] = dict(files_in_container or {})
        self.apt_sources = {"deb http://deb.debian.org/debian trixie main"}
        self.on_install = None  # (deb path) -> (name, version, files, new sources)
        self.fail_install = False
        self.upgrades: dict[str, str] = {}

    def exists(self):
        return self.made

    def create(self, on_line=None):
        self.made = True
        self.created += 1
        if on_line:
            on_line("Setting up distrobox...")
        return Result(0)

    def delete(self, on_line=None):
        self.made = False
        return Result(0)

    def install(self, deb, on_line=None):
        if self.fail_install:
            return Result(100, "E: Unmet dependencies")
        name, version, files, sources = self.on_install(deb)
        self.installed[name] = version
        self.package_files[name] = files
        self.apt_sources |= set(sources)
        if on_line:
            on_line(f"Setting up {name} ({version}) ...")
        return Result(0)

    def upgrade(self, on_line=None):
        self.installed.update({k: v for k, v in self.upgrades.items() if k in self.installed})
        return Result(0)

    def purge(self, package, on_line=None):
        self.installed.pop(package, None)
        return Result(0)

    def version(self, package):
        return self.installed.get(package)

    def files(self, package):
        return list(self.package_files.get(package, []))

    def sources(self):
        return set(self.apt_sources)

    def tar(self, paths, limit):
        return tar_bytes({p.lstrip("/"): self.fs[p] for p in paths if p in self.fs})
