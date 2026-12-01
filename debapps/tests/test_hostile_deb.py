#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Hostile tests for vilna-deb: a downloaded .deb is refused before the
container whenever the archive or the control fields are not a package Vilna
can install.

The tests build .deb files only in a temporary directory. Nothing real runs:
no dpkg, no distrobox, no network. The container is a fake, so a package that
must be refused never reaches it.

Run: PYTHONPATH=src pytest tests/test_hostile_deb.py
"""

from __future__ import annotations

import gzip
import lzma
import os
import subprocess
import sys
from pathlib import Path

import pytest
from helpers import FakeContainer, ar, make_deb, tar_bytes

from vilna_deb import checks, debfile
from vilna_deb.service import DebApps, OpError

ONE_MIB = 1024 * 1024
# Address space for the 1 MiB field subprocess: enough for the interpreter,
# tight enough that a runaway unpack would not take the machine with it.
MEMORY_LIMIT = 512 * 1024 * 1024
TIME_LIMIT = 30

CONTROL_FIELDS = (
    ("Package", "example"),
    ("Version", "1.2-3"),
    ("Architecture", "amd64"),
    ("Maintainer", "Example Maker <maker@example.org>"),
    ("Description", "An example program"),
)


def control_text(**fields: str) -> str:
    values = dict(CONTROL_FIELDS)
    values.update(fields)
    return "".join(f"{key}: {value}\n" for key, value in values.items())


def write_deb(
    path: Path,
    *,
    control: str | None = None,
    packing: str = "xz",
    scripts: tuple[str, ...] = (),
    control_payload: tuple[str, bytes] | None = None,
    data_payload: tuple[str, bytes] | None = None,
    binary: bytes = b"2.0\n",
    extra: list[tuple[str, bytes]] | None = None,
) -> Path:
    """A complete .deb at ``path``. ``control_payload`` replaces the control
    member when the test needs a damaged archive rather than a damaged field."""
    if control_payload is None:
        files = {"./control": (control if control is not None else control_text()).encode()}
        for name in scripts:
            files[f"./{name}"] = b"#!/bin/sh\nexit 0\n"
        raw = tar_bytes(files)
        if packing == "gz":
            control_payload = ("control.tar.gz", gzip.compress(raw))
        elif packing == "xz":
            control_payload = ("control.tar.xz", lzma.compress(raw))
        elif packing == "zst":
            control_payload = ("control.tar.zst", raw)  # not a zstd stream
        elif packing == "none":
            control_payload = ("control.tar", raw)
        else:
            raise ValueError(packing)
    if data_payload is None:
        data_payload = ("data.tar.xz", lzma.compress(tar_bytes({})))
    members = [("debian-binary", binary), control_payload, data_payload]
    if extra:
        members.extend(extra)
    path.write_bytes(ar(members))
    return path


def ar_with_header(size_field: str, end: bytes = b"`\n", body: bytes = b"") -> bytes:
    header = f"{'debian-binary':<16}{0:<12}{0:<6}{0:<6}{100644:<8}{size_field:<10}".encode() + end
    return b"!<arch>\n" + header + body


def apps(tmp_path: Path) -> tuple[DebApps, FakeContainer]:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    box = FakeContainer()
    box.on_install = lambda _deb: ("example", "1.2-3", [], [])
    return (
        DebApps(
            runner=box.runner,
            container=box,
            env={"HOME": str(home), "PATH": "/nonexistent"},
            machine="x86_64",
            flatpak_roots=[tmp_path / "no-flatpak"],
        ),
        box,
    )


def assert_read_refused(path: Path) -> None:
    with pytest.raises(debfile.DebError):
        debfile.read(path)


def assert_prepare_refused(tmp_path: Path, path: Path) -> None:
    service, box = apps(tmp_path)
    with pytest.raises(OpError):
        service.prepare(str(path))
    assert not box.made and box.created == 0


def assert_blocked_before_container(tmp_path: Path, path: Path) -> None:
    service, box = apps(tmp_path)
    prepared = service.prepare(str(path))
    assert checks.blocked(prepared.findings)
    with pytest.raises(OpError):
        service.install(prepared)
    assert not box.made and box.created == 0 and not service.installed()


# ------------------------------------------------------------------ broken ar


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"!",
        b"PK\x03\x04 a zip file",
        b"!<arch>\n",
        b"!<arch>\n" + b"x" * 60,
        ar_with_header("abc"),
        ar_with_header("99999", body=b"2.0\n"),
        ar_with_header("-1"),
    ],
    ids=[
        "empty",
        "tiny",
        "not-an-ar",
        "magic-only",
        "header-without-marker",
        "size-not-a-number",
        "size-past-the-end",
        "negative-size",
    ],
)
def test_a_broken_ar_archive_is_refused(tmp_path: Path, data: bytes) -> None:
    path = tmp_path / "broken.deb"
    path.write_bytes(data)
    assert_read_refused(path)
    assert_prepare_refused(tmp_path, path)


def test_a_truncated_package_is_refused(tmp_path: Path) -> None:
    good = make_deb(tmp_path / "good.deb", scripts=()).read_bytes()
    path = tmp_path / "cut.deb"
    path.write_bytes(good[: len(good) // 2])
    assert_read_refused(path)
    assert_prepare_refused(tmp_path, path)


def test_too_many_archive_members_are_refused(tmp_path: Path) -> None:
    extras = [(f"extra{i}", b"x") for i in range(debfile.MAX_MEMBERS)]
    path = write_deb(tmp_path / "many.deb", extra=extras)
    assert_read_refused(path)
    assert_prepare_refused(tmp_path, path)


# ------------------------------------------------------------------ damaged control archive


@pytest.mark.parametrize(
    "member, payload",
    [
        ("control.tar.gz", b"not gzip at all"),
        ("control.tar.gz", b"\x1f\x8b\x08truncated"),
        ("control.tar.gz", gzip.compress(b"not a tar")),
        ("control.tar.xz", b"not xz at all"),
        ("control.tar.xz", b"\xfd7zXZ\x00truncated"),
        ("control.tar.xz", lzma.compress(b"not a tar")),
        ("control.tar.zst", b"not zstd at all"),
        ("control.tar.zst", b"\x28\xb5\x2f\xfd" + b"\x00" * 20),
    ],
    ids=[
        "gz-garbage",
        "gz-truncated",
        "gz-not-tar",
        "xz-garbage",
        "xz-truncated",
        "xz-not-tar",
        "zst-garbage",
        "zst-truncated",
    ],
)
def test_a_damaged_control_archive_is_refused(tmp_path: Path, member: str, payload: bytes) -> None:
    path = write_deb(
        tmp_path / "bad.deb",
        control_payload=(member, payload),
        data_payload=("data.tar", b""),
    )
    assert_read_refused(path)
    assert_prepare_refused(tmp_path, path)


# ---------------------------------------------------------- Package / Version / Architecture fields


@pytest.mark.parametrize(
    "name",
    ["foo/bar", "/evil", "..", "../evil", "foo bar", "Foo", "Example", ""],
    ids=["slash", "absolute", "dotdot", "dotdot-path", "spaces", "upper", "title", "empty"],
)
def test_a_package_name_that_is_not_a_debian_name_is_refused(tmp_path: Path, name: str) -> None:
    path = write_deb(tmp_path / "name.deb", control=control_text(Package=name))
    assert_read_refused(path)
    assert_prepare_refused(tmp_path, path)


def test_an_empty_version_is_refused(tmp_path: Path) -> None:
    path = write_deb(tmp_path / "ver.deb", control=control_text(Version=""))
    assert_read_refused(path)
    assert_prepare_refused(tmp_path, path)


def test_an_empty_architecture_is_refused(tmp_path: Path) -> None:
    path = write_deb(tmp_path / "arch.deb", control=control_text(Architecture=""))
    assert_read_refused(path)
    assert_prepare_refused(tmp_path, path)


def test_a_package_for_another_machine_is_blocked_before_the_container(
    tmp_path: Path,
) -> None:
    path = write_deb(tmp_path / "arm.deb", control=control_text(Architecture="arm64"))
    assert_blocked_before_container(tmp_path, path)


def test_a_package_for_every_machine_is_not_blocked(tmp_path: Path) -> None:
    path = write_deb(tmp_path / "all.deb", control=control_text(Architecture="all"))
    service, box = apps(tmp_path)
    prepared = service.prepare(str(path))
    assert prepared.package.architecture == "all"
    assert not checks.blocked(prepared.findings)
    assert not box.made


# ------------------------------------------------------------------ Essential and Debian itself


@pytest.mark.parametrize("value", ["yes", "Yes", "YES"])
def test_an_essential_package_is_blocked_before_the_container(tmp_path: Path, value: str) -> None:
    path = write_deb(tmp_path / "ess.deb", control=control_text(Essential=value))
    pkg = debfile.read(path)
    assert pkg.essential
    assert_blocked_before_container(tmp_path, path)


@pytest.mark.parametrize(
    "name",
    ["apt", "bash", "dpkg", "libc6", "sudo", "systemd"],
)
def test_a_package_that_is_part_of_debian_is_blocked_before_the_container(
    tmp_path: Path, name: str
) -> None:
    path = write_deb(tmp_path / f"{name}.deb", control=control_text(Package=name))
    assert_blocked_before_container(tmp_path, path)


def test_pre_depends_on_a_library_is_not_a_block(tmp_path: Path) -> None:
    """A normal program Pre-Depends on libc6; that is not a reason to refuse it."""
    path = write_deb(
        tmp_path / "pre.deb",
        control=control_text(**{"Pre-Depends": "libc6 (>= 2.34)"}),
    )
    service, _box = apps(tmp_path)
    prepared = service.prepare(str(path))
    assert prepared.package.pre_depends.startswith("libc6")
    assert not checks.blocked(prepared.findings)


# ------------------------------------------------------------------ maintainer scripts


def test_a_postinst_script_is_noted_and_does_not_crash(tmp_path: Path) -> None:
    path = write_deb(tmp_path / "scripts.deb", scripts=("postinst",))
    service, box = apps(tmp_path)
    prepared = service.prepare(str(path))
    assert prepared.package.scripts == ("postinst",)
    assert any(finding.kind == "note" for finding in prepared.findings)
    assert not checks.blocked(prepared.findings)
    assert not box.made


def test_every_maintainer_script_is_listed(tmp_path: Path) -> None:
    names = ("preinst", "postinst", "prerm", "postrm", "config")
    path = write_deb(tmp_path / "all-scripts.deb", scripts=names)
    pkg = debfile.read(path)
    assert pkg.scripts == tuple(sorted(names))


# ---------------------------------------------------------- 1 MiB field, memory and time bound


def test_a_one_megabyte_field_is_refused_within_bounds(tmp_path: Path) -> None:
    """A control field of 1 MiB makes the control file larger than the limit."""
    path = write_deb(
        tmp_path / "big-field.deb",
        control=control_text(**{"X-Big": "X" * ONE_MIB}),
    )
    script = (
        "import resource, sys\n"
        "from vilna_deb import debfile\n"
        f"resource.setrlimit(resource.RLIMIT_AS, ({MEMORY_LIMIT}, {MEMORY_LIMIT}))\n"
        "try:\n"
        "    debfile.read(sys.argv[1])\n"
        "except debfile.DebError:\n"
        "    sys.exit(0)\n"
        "sys.exit(1)\n"
    )
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parent.parent / "src")}
    done = subprocess.run(
        [sys.executable, "-c", script, str(path)],
        capture_output=True,
        text=True,
        timeout=TIME_LIMIT,
        env=env,
    )
    assert done.returncode == 0, done.stderr
    assert_prepare_refused(tmp_path, path)


def test_a_control_file_at_the_size_limit_finishes_within_bounds(tmp_path: Path) -> None:
    """A control file of exactly MAX_CONTROL_FILE is read, not crashed on."""
    prefix = control_text().removesuffix("An example program\n") + " "
    # Description continues on the same field; pad to exactly the limit.
    pad = debfile.MAX_CONTROL_FILE - len(prefix.encode()) - 1  # trailing newline
    assert pad > 0
    text = prefix + ("Y" * pad) + "\n"
    assert len(text.encode()) == debfile.MAX_CONTROL_FILE
    path = write_deb(tmp_path / "at-limit.deb", control=text)
    script = (
        "import resource, sys\n"
        "from vilna_deb import debfile\n"
        f"resource.setrlimit(resource.RLIMIT_AS, ({MEMORY_LIMIT}, {MEMORY_LIMIT}))\n"
        "try:\n"
        "    debfile.read(sys.argv[1])\n"
        "except debfile.DebError:\n"
        "    pass\n"
        "print('done')\n"
    )
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parent.parent / "src")}
    done = subprocess.run(
        [sys.executable, "-c", script, str(path)],
        capture_output=True,
        text=True,
        timeout=TIME_LIMIT,
        env=env,
    )
    assert done.returncode == 0, done.stderr
    assert "done" in done.stdout
    # And in-process: the file at the limit is accepted.
    pkg = debfile.read(path)
    assert pkg.name == "example"


# ---------------------------------------------------------- packing that a real package still uses


@pytest.mark.parametrize("packing", ["gz", "xz", "none"])
def test_a_well_formed_package_still_reads(tmp_path: Path, packing: str) -> None:
    path = write_deb(tmp_path / "ok.deb", packing=packing)
    pkg = debfile.read(path)
    assert (pkg.name, pkg.version, pkg.architecture) == ("example", "1.2-3", "amd64")
