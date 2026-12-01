# SPDX-License-Identifier: GPL-3.0-or-later
"""A .deb is refused before the container when its fields or files are unsafe."""

from __future__ import annotations

import io
import lzma
import tarfile
from pathlib import Path

import pytest
from helpers import ar, make_deb, tar_bytes

from vilna_deb import checks, debfile

CONTROL = (
    "Package: example\nVersion: {version}\nArchitecture: amd64\n"
    "Maintainer: Example Maker <maker@example.org>\nDescription: An example\n{extra}"
)


def deb_with_data(path: Path, members: list[tarfile.TarInfo]) -> Path:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for info in members:
            tar.addfile(info, io.BytesIO(b"x" * info.size) if info.isfile() else None)
    control = tar_bytes({"./control": CONTROL.format(version="1.0", extra="").encode()})
    path.write_bytes(
        ar(
            [
                ("debian-binary", b"2.0\n"),
                ("control.tar.xz", lzma.compress(control)),
                ("data.tar.xz", lzma.compress(buf.getvalue())),
            ]
        )
    )
    return path


def entry(name: str, kind: bytes = tarfile.REGTYPE, link: str = "", mode: int = 0o644):
    info = tarfile.TarInfo(name)
    info.type, info.linkname, info.mode = kind, link, mode
    info.size = 1 if kind == tarfile.REGTYPE else 0
    return info


@pytest.mark.parametrize("version", ["1.0; id", "1.0$(id)", "1.0`id`", "1.0|id", "v1", " "])
def test_a_version_outside_debian_policy_is_refused(tmp_path, version):
    deb = make_deb(tmp_path / "a.deb", control=CONTROL.format(version=version, extra=""))
    with pytest.raises(debfile.DebError):
        debfile.read(deb)


@pytest.mark.parametrize("version", ["1.2-3", "2:1.0~rc1+dfsg-0ubuntu1", "0.2026.11.18.stable.06"])
def test_real_versions_are_read(tmp_path, version):
    deb = make_deb(tmp_path / "a.deb", control=CONTROL.format(version=version, extra=""))
    assert debfile.read(deb).version == version


@pytest.mark.parametrize(
    "extra",
    ["Provides: libc6\n", "Replaces: dpkg (<< 2)\n", "Conflicts: bash\n", "Breaks: apt:any\n"],
)
def test_taking_the_place_of_a_part_of_debian_is_blocked(tmp_path, extra):
    deb = make_deb(tmp_path / "a.deb", control=CONTROL.format(version="1.0", extra=extra))
    assert checks.blocked(checks.review(debfile.read(deb), machine="x86_64"))


def test_an_ordinary_provides_is_not_blocked(tmp_path):
    extra = "Provides: x-terminal-emulator\nReplaces: example-old\n"
    deb = make_deb(tmp_path / "a.deb", control=CONTROL.format(version="1.0", extra=extra))
    assert not checks.blocked(checks.review(debfile.read(deb), machine="x86_64"))


@pytest.mark.parametrize(
    "member",
    [
        entry("../outside"),
        entry("./usr/../../outside"),
        entry("/etc/evil"),
        entry("./home/user/.bashrc"),
        entry("./usr/bin/helper", tarfile.SYMTYPE, "/home/user/.ssh/id_rsa"),
        entry("./link", tarfile.SYMTYPE, "../../host/secret"),
        entry("./usr/lib/x", tarfile.LNKTYPE, "../../etc/shadow"),
        entry("./dev/thing", tarfile.CHRTYPE),
    ],
    ids=lambda m: m.name + "->" + m.linkname,
)
def test_files_that_leave_the_package_are_refused(tmp_path, member):
    deb = deb_with_data(tmp_path / "a.deb", [member])
    with pytest.raises(debfile.DebError):
        debfile.read(deb)


def test_ordinary_files_and_links_are_read_and_setuid_is_a_warning(tmp_path):
    members = [
        entry("./opt/app/", tarfile.DIRTYPE, mode=0o755),
        entry("./opt/app/app", mode=0o755),
        entry("./opt/app/sandbox", mode=0o4755),
        entry("./usr/bin/app", tarfile.SYMTYPE, "/opt/app/app"),
        entry("./usr/share/doc/app/copyright"),
    ]
    pkg = debfile.read(deb_with_data(tmp_path / "a.deb", members))
    assert pkg.setuid == ("/opt/app/sandbox",)
    findings = checks.review(pkg, machine="x86_64")
    assert not checks.blocked(findings)
    assert any(f.kind == "warn" and "/opt/app/sandbox" in f.args.get("files", "") for f in findings)
