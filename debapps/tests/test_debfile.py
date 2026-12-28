# SPDX-License-Identifier: GPL-3.0-or-later
import gzip
import lzma
import shutil

import pytest
from helpers import CONTROL, ar, make_deb, tar_bytes

from vilna_deb import debfile
from vilna_deb.debfile import DebError


@pytest.mark.parametrize("packing", ["gz", "xz", "none"])
def test_reads_the_control_fields_whatever_the_packing(tmp_path, packing):
    pkg = debfile.read(make_deb(tmp_path / "a.deb", packing=packing))
    assert (pkg.name, pkg.version, pkg.architecture) == ("example", "1.2-3", "amd64")
    assert pkg.summary == "An example program"
    assert "Second paragraph." in pkg.description
    assert "\n\n" in pkg.description  # the " ." line is an empty line
    assert pkg.scripts == ("postinst",)


@pytest.mark.skipif(shutil.which("zstd") is None, reason="needs the zstd program")
def test_reads_ubuntu_packages_packed_with_zstd(tmp_path):
    import subprocess

    raw = tar_bytes(
        {
            "./control": CONTROL.format(
                name="zz", version="1", arch="all", section="x", depends=""
            ).encode()
        }
    )
    packed = subprocess.run(["zstd", "-q", "-c"], input=raw, capture_output=True).stdout
    data = subprocess.run(["zstd", "-q", "-c"], input=tar_bytes({}), capture_output=True).stdout
    deb = tmp_path / "z.deb"
    deb.write_bytes(
        ar([("debian-binary", b"2.0\n"), ("control.tar.zst", packed), ("data.tar.zst", data)])
    )
    assert debfile.read(deb).name == "zz"


def _deb(tmp_path, members):
    p = tmp_path / "bad.deb"
    p.write_bytes(ar(members))
    return p


def test_a_file_that_is_not_a_package_is_refused(tmp_path):
    p = tmp_path / "x.deb"
    p.write_bytes(b"PK\x03\x04 a zip file")
    with pytest.raises(DebError):
        debfile.read(p)


def test_a_member_longer_than_the_file_is_refused(tmp_path):
    good = make_deb(tmp_path / "a.deb").read_bytes()
    cut = tmp_path / "cut.deb"
    cut.write_bytes(good[: len(good) // 2])
    with pytest.raises(DebError):
        debfile.read(cut)


@pytest.mark.parametrize(
    "members",
    [
        [("control.tar", tar_bytes({"control": b"Package: a\n"})), ("data.tar", b"")],
        [("debian-binary", b"9.0\n"), ("control.tar", b""), ("data.tar", b"")],
        [("debian-binary", b"2.0\n"), ("data.tar", b"")],
        [("debian-binary", b"2.0\n"), ("control.tar.gz", b"not gzip"), ("data.tar", b"")],
        [("debian-binary", b"2.0\n"), ("control.tar.bz2", b"x"), ("data.tar", b"")],
        [("debian-binary", b"2.0\n"), ("control.tar", tar_bytes({})), ("data.tar", b"")],
    ],
)
def test_broken_packages_are_refused_with_a_reason(tmp_path, members):
    with pytest.raises(DebError) as e:
        debfile.read(_deb(tmp_path, members))
    assert e.value.msgid


@pytest.mark.parametrize(
    "control",
    [
        "Package: Bad Name\nVersion: 1\nArchitecture: all\n",
        "Package: ok\nArchitecture: all\n",
        "Package: ok\nPackage: again\nVersion: 1\nArchitecture: all\n",
        " starts with a continuation\n",
        "no colon here\n",
    ],
)
def test_a_damaged_description_is_refused(tmp_path, control):
    with pytest.raises(DebError):
        debfile.read(make_deb(tmp_path / "a.deb", control=control))


def test_a_huge_control_archive_is_not_unpacked(tmp_path):
    bomb = lzma.compress(b"\0" * (debfile.MAX_CONTROL_ARCHIVE * 4 + 10))
    deb = _deb(tmp_path, [("debian-binary", b"2.0\n"), ("control.tar.xz", bomb), ("data.tar", b"")])
    with pytest.raises(DebError):
        debfile.read(deb)
    gz = gzip.compress(b"\0" * (debfile.MAX_CONTROL_ARCHIVE * 4 + 10))
    deb = _deb(tmp_path, [("debian-binary", b"2.0\n"), ("control.tar.gz", gz), ("data.tar", b"")])
    with pytest.raises(DebError):
        debfile.read(deb)


def test_files_in_folders_of_the_control_archive_are_not_the_control_file(tmp_path):
    raw = tar_bytes(
        {
            "../control": b"Package: evil\n",
            "sub/control": b"Package: evil\n",
            "./control": CONTROL.format(
                name="good", version="1", arch="all", section="x", depends=""
            ).encode(),
        }
    )
    deb = _deb(
        tmp_path,
        [("debian-binary", b"2.0\n"), ("control.tar", raw), ("data.tar", tar_bytes({}))],
    )
    assert debfile.read(deb).name == "good"


def test_architecture_fits_the_machine():
    pkg = debfile.Package("a", "1", "amd64", "", "", "", "", "", None, "", "", False, ())
    assert debfile.fits_machine(pkg, "x86_64")
    assert not debfile.fits_machine(pkg, "aarch64")
    anyarch = debfile.Package("a", "1", "all", "", "", "", "", "", None, "", "", False, ())
    assert debfile.fits_machine(anyarch, "aarch64")
