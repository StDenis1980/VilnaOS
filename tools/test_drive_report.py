#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests of tools/drive_report.py (D306): what is on a drive and whether it is safe to write
an OS image to it, from recorded lsblk -J and blkid output.

Every input is made up here, in a temporary folder: invented disks, models and labels.
Nothing runs lsblk, blkid, mount, dd or wipefs, nothing opens a block device, and nothing
uses the network or root.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
TOOL = HERE / "drive_report.py"
sys.path.insert(0, str(HERE))

import drive_report as dr  # noqa: E402

ESP = "c12a7328-f81f-11d2-ba4b-00a0c93ec93b"
MSR = "e3c9e316-0b5c-4db8-817d-f92df00215ae"
WIN_REC = "de94bba4-06d1-4d40-a16a-bfd50179d6ac"
APFS = "7c3457ef-0000-11aa-aa11-00306543ecac"
LUKS_PT = "ca7d7ccb-63ed-4c53-861c-1742536059cc"
GIB = 1024**3


def dev(name, **kw):
    base = {"name": name, "type": "disk", "mountpoints": [None]}
    base.update(kw)
    return base


def part(name, **kw):
    base = {"name": name, "type": "part", "mountpoints": [None]}
    base.update(kw)
    return base


def dump(tmp_path: Path, *devices, name="lsblk.json") -> str:
    p = tmp_path / name
    p.write_text(json.dumps({"blockdevices": list(devices)}), encoding="utf-8")
    return str(p)


def run(tmp_path, *devices, args=(), env_on=True, blkid=None):
    path = dump(tmp_path, *devices)
    argv = ["--lsblk", path, "--json", *args]
    if blkid is not None:
        b = tmp_path / "blkid.txt"
        b.write_text(blkid, encoding="utf-8")
        argv += ["--blkid", str(b)]
    if env_on:
        argv.insert(0, "--enable")
    proc = subprocess.run(
        [sys.executable, str(TOOL), *argv],
        capture_output=True,
        text=True,
        env={"PATH": os.environ.get("PATH", ""), "PYTHONDONTWRITEBYTECODE": "1"},
        timeout=60,
        check=False,
    )
    data = None
    if proc.stdout.strip():
        data = json.loads(proc.stdout)
    return proc.returncode, data, proc.stderr


def one(tmp_path, *devices, **kw):
    code, data, err = run(tmp_path, *devices, **kw)
    assert data is not None, err
    return code, data["drives"][0], data


def codes(drive):
    return [r["code"] for r in drive["reasons"]]


# --- invented drives ---------------------------------------------------------------------

SYSTEM_NVME = dev(
    "nvme0n1",
    size=str(512 * GIB),
    tran="nvme",
    rm=False,
    ro=False,
    model="Example NVMe",
    children=[
        part("nvme0n1p1", size="512M", fstype="vfat", parttype=ESP, mountpoints=["/boot/efi"]),
        part("nvme0n1p2", size="16M", parttype=MSR, partlabel="Microsoft reserved partition"),
        part("nvme0n1p3", size="240G", fstype="ntfs", label="Windows"),
        part("nvme0n1p4", size="271G", fstype="btrfs", label="DEMO_ROOT", mountpoints=["/"]),
    ],
)
EMPTY_USB = dev("sdb", size=str(32 * GIB), tran="usb", rm=True, ro=False, model="Demo Stick")
LIVE_USB = dev(
    "sdc",
    size="8G",
    tran="usb",
    rm=True,
    ro=False,
    fstype="iso9660",
    label="VILNA_LIVE",
    pttype="dos",
    children=[
        part("sdc1", size="3G", fstype="iso9660", label="VILNA_LIVE"),
        part("sdc2", size="20M", fstype="vfat", parttype="0xef", label="ESP"),
    ],
)
PHOTOS_USB = dev(
    "sdd",
    size="64G",
    tran="usb",
    rm=True,
    ro=False,
    pttype="dos",
    children=[part("sdd1", size="64G", fstype="exfat", label="PHOTOS")],
)


def test_empty_usb_is_safe(tmp_path):
    code, d, data = one(tmp_path, SYSTEM_NVME, EMPTY_USB, args=["--device", "/dev/sdb"])
    assert code == 0
    assert d["verdict"] == "safe"
    assert d["empty"] is True
    passed = [c["code"] for c in d["checks_passed"]]
    for c in ("empty", "removable_ok", "writable_ok", "unmounted_ok", "large_enough"):
        assert c in passed
    assert data["mounted_anything"] is False and data["read_only"] is True


def test_live_iso_usb_is_safe(tmp_path):
    code, d, _ = one(tmp_path, LIVE_USB)
    assert code == 0
    assert d["verdict"] == "safe"
    assert d["live_medium"] is True
    assert "iso" in d["contents"]
    assert "live_media" in [c["code"] for c in d["checks_passed"]]


def test_ventoy_usb_is_safe(tmp_path):
    ventoy = dev(
        "sde",
        size="32G",
        tran="usb",
        rm=True,
        ro=False,
        children=[
            part("sde1", size="31G", fstype="exfat", label="Ventoy"),
            part("sde2", size="32M", fstype="vfat", label="VTOYEFI"),
        ],
    )
    code, d, _ = one(tmp_path, ventoy)
    assert (code, d["verdict"]) == (0, "safe")


@pytest.mark.parametrize(
    "fs,label",
    [("exfat", "PHOTOS"), ("ntfs", "Documents"), ("vfat", "BACKUP"), ("ext4", "data")],
)
def test_usb_with_personal_files_is_caution(tmp_path, fs, label):
    usb = dev(
        "sdd",
        size="64G",
        tran="usb",
        rm=True,
        ro=False,
        children=[part("sdd1", size="64G", fstype=fs, label=label)],
    )
    code, d, _ = one(tmp_path, usb)
    assert code == 1
    assert d["verdict"] == "caution"
    assert "has_data" in codes(d)
    assert "erase all existing data" in d["reasons"][0]["text"]


def test_partitioned_usb_without_filesystem_is_caution(tmp_path):
    usb = dev("sdd", size="64G", tran="usb", rm=True, ro=False, pttype="gpt",
              children=[part("sdd1", size="64G")])  # fmt: skip
    code, d, _ = one(tmp_path, usb)
    assert (code, d["verdict"]) == (1, "caution")


def test_windows_dual_boot_internal_nvme_is_unsafe(tmp_path):
    code, d, _ = one(tmp_path, SYSTEM_NVME)
    assert code == 1
    assert d["verdict"] == "unsafe"
    assert "system_disk" in codes(d)
    assert "msr" in d["contents"] and "ntfs" in d["contents"] and "esp" in d["contents"]


def test_internal_unmounted_windows_disk_is_unsafe(tmp_path):
    disk = dev(
        "sda",
        size="1T",
        tran="sata",
        rm=False,
        ro=False,
        children=[
            part("sda1", size="100M", fstype="vfat", parttype=ESP),
            part("sda2", size="16M", parttype=MSR),
            part("sda3", size="900G", fstype="ntfs", label="Windows"),
            part("sda4", size="20G", fstype="ntfs", parttype=WIN_REC),
        ],
    )
    code, d, _ = one(tmp_path, disk)
    assert (code, d["verdict"]) == (1, "unsafe")
    assert "internal" in codes(d) and "os_content" in codes(d)
    assert "windows" in d["contents"] or "win_recovery" in d["contents"]


def test_bitlocker_usb_is_unsafe(tmp_path):
    usb = dev(
        "sdf",
        size="128G",
        tran="usb",
        rm=True,
        ro=False,
        children=[part("sdf1", size="128G", fstype="BitLocker")],
    )
    code, d, _ = one(tmp_path, usb)
    assert (code, d["verdict"]) == (1, "unsafe")
    assert "bitlocker" in d["contents"]


def test_macos_usb_is_unsafe(tmp_path):
    usb = dev(
        "sdg",
        size="256G",
        tran="usb",
        rm=False,
        hotplug=True,
        ro=False,
        children=[part("sdg1", size="256G", fstype="apfs", parttype=APFS)],
    )
    code, d, _ = one(tmp_path, usb)
    assert (code, d["verdict"]) == (1, "unsafe")
    assert "macos" in d["contents"]


def test_linux_luks_lvm_root_is_unsafe(tmp_path):
    disk = dev(
        "nvme1n1",
        size="1T",
        tran="nvme",
        rm=False,
        ro=False,
        children=[
            part("nvme1n1p1", size="1G", fstype="vfat", parttype=ESP, mountpoints=["/boot"]),
            part(
                "nvme1n1p2",
                size="900G",
                fstype="crypto_LUKS",
                parttype=LUKS_PT,
                children=[
                    {
                        "name": "luks-demo",
                        "type": "crypt",
                        "size": "900G",
                        "fstype": "LVM2_member",
                        "mountpoints": [None],
                        "children": [
                            {"name": "vg-root", "type": "lvm", "size": "800G",
                             "fstype": "btrfs", "mountpoints": ["/"]},
                            {"name": "vg-swap", "type": "lvm", "size": "8G",
                             "fstype": "swap", "mountpoints": ["[SWAP]"]},
                        ],
                    }
                ],
            ),
        ],
    )  # fmt: skip
    code, d, _ = one(tmp_path, disk)
    assert (code, d["verdict"]) == (1, "unsafe")
    assert "system_disk" in codes(d)
    for r in ("luks", "lvm", "swap"):
        assert r in d["contents"]
    names = json.dumps(d["partitions"])
    assert "vg-root" in names and "vg-swap" in names


def test_unmounted_luks_usb_is_unsafe(tmp_path):
    usb = dev("sdh", size="64G", tran="usb", rm=True, ro=False,
              children=[part("sdh1", size="64G", fstype="crypto_LUKS")])  # fmt: skip
    code, d, _ = one(tmp_path, usb)
    assert (code, d["verdict"]) == (1, "unsafe")
    assert "os_content" in codes(d)


@pytest.mark.parametrize("mp", ["/home", "/boot/efi", "/nix", "/var"])
def test_usb_mounted_as_system_path_is_unsafe(tmp_path, mp):
    usb = dev("sdi", size="64G", tran="usb", rm=True, ro=False,
              children=[part("sdi1", size="64G", fstype="ext4", mountpoints=[mp])])  # fmt: skip
    code, d, _ = one(tmp_path, usb)
    assert (code, d["verdict"]) == (1, "unsafe")
    assert "system_disk" in codes(d)


def test_usb_with_mounted_user_data_is_unsafe(tmp_path):
    usb = dev(
        "sdj",
        size="64G",
        tran="usb",
        rm=True,
        ro=False,
        children=[part("sdj1", size="64G", fstype="vfat", mountpoint="/run/media/demo/USB")],
    )
    code, d, _ = one(tmp_path, usb)
    assert (code, d["verdict"]) == (1, "unsafe")
    assert "mounted" in codes(d)
    assert "/run/media/demo/USB" in d["reasons"][0]["text"]


def test_old_mountpoint_field_is_read(tmp_path):
    usb = dev(
        "sdj", size="64G", tran="usb", rm=True, ro=False, mountpoints=None, mountpoint="/mnt/x"
    )
    code, d, _ = one(tmp_path, usb)
    assert (code, d["verdict"]) == (1, "unsafe")
    assert "mounted" in codes(d)


def test_read_only_sd_card_is_unsafe(tmp_path):
    sd = dev("mmcblk0", size="32G", tran="mmc", rm=True, ro=True)
    code, d, _ = one(tmp_path, sd)
    assert (code, d["verdict"]) == (1, "unsafe")
    assert "read_only" in codes(d)


def test_empty_sd_card_is_safe(tmp_path):
    sd = dev("mmcblk0", size="32G", rm="0", ro="0")
    code, d, _ = one(tmp_path, sd)
    assert (code, d["verdict"]) == (0, "safe")


def test_tiny_usb_is_unsafe(tmp_path):
    usb = dev("sdk", size="2G", tran="usb", rm=True, ro=False)
    code, d, _ = one(tmp_path, usb)
    assert (code, d["verdict"]) == (1, "unsafe")
    assert "too_small" in codes(d)


def test_min_bytes_option(tmp_path):
    usb = dev("sdk", size="2G", tran="usb", rm=True, ro=False)
    code, d, _ = one(tmp_path, usb, args=["--min-bytes", "1G"])
    assert (code, d["verdict"]) == (0, "safe")
    code, _, err = run(tmp_path, usb, args=["--min-bytes", "lots"])
    assert code == 2 and "--min-bytes" in err


def test_unknown_size_is_unsafe(tmp_path):
    usb = dev("sdk", size=None, tran="usb", rm=True, ro=False)
    code, d, _ = one(tmp_path, usb)
    assert (code, d["verdict"]) == (1, "unsafe")
    assert "size_unknown" in codes(d)


def test_numeric_size_in_bytes(tmp_path):
    usb = dev("sdk", size=3 * GIB, tran="usb", rm=True, ro=False)
    code, d, _ = one(tmp_path, usb)
    assert d["size_bytes"] == 3 * GIB
    assert "too_small" in codes(d)


def test_usb_hdd_with_rm0_is_removable_by_transport(tmp_path):
    usb = dev("sdl", size="1T", tran="usb", rm=False, hotplug=False, ro=False)
    code, d, _ = one(tmp_path, usb)
    assert (code, d["verdict"]) == (0, "safe")


def test_unknown_transport_fixed_disk_is_unsafe(tmp_path):
    disk = dev("sda", size="500G", rm=False, ro=False)
    code, d, _ = one(tmp_path, disk)
    assert (code, d["verdict"]) == (1, "unsafe")
    assert "internal" in codes(d)


def test_loop_device_is_not_a_drive(tmp_path):
    loop = dev("loop0", type="loop", size="8G", rm=False, ro=False)
    code, d, _ = one(tmp_path, loop)
    assert (code, d["verdict"]) == (1, "unsafe")
    assert "not_a_drive" in codes(d)


def test_installed_linux_on_usb_is_unsafe(tmp_path):
    usb = dev(
        "sdm",
        size="128G",
        tran="usb",
        rm=True,
        ro=False,
        children=[
            part("sdm1", size="512M", fstype="vfat", parttype=ESP),
            part("sdm2", size="120G", fstype="btrfs", label="DEMO_ROOT"),
        ],
    )
    code, d, _ = one(tmp_path, usb)
    assert (code, d["verdict"]) == (1, "unsafe")
    assert "linux_installed" in d["reasons"][0]["text"] or "os_content" in codes(d)


# --- blkid enrichment --------------------------------------------------------------------

LSBLK_NO_FS = dev(
    "sdn",
    size="64G",
    tran="usb",
    rm=True,
    ro=False,
    children=[part("sdn1", size="64G")],
)


def test_blkid_default_format_enriches(tmp_path):
    text = (
        '/dev/sdn: PTTYPE="gpt"\n'
        '/dev/sdn1: LABEL="Holiday photos" UUID="AAAA-BBBB" TYPE="exfat" PARTLABEL="data"\n'
    )
    code, d, _ = one(tmp_path, LSBLK_NO_FS, blkid=text)
    assert (code, d["verdict"]) == (1, "caution")
    p = d["partitions"][0]
    assert p["fstype"] == "exfat" and p["label"] == "Holiday photos"
    assert p["partlabel"] == "data" and p["uuid"] == "AAAA-BBBB"
    assert d["partition_table"] == "gpt"
    assert "TYPE" in p["from_blkid"]


def test_blkid_export_format_enriches(tmp_path):
    text = (
        "DEVNAME=/dev/sdn\nPTTYPE=dos\n\n"
        "DEVNAME=/dev/sdn1\nUUID=1234-5678\nTYPE=vfat\nLABEL=MUSIC\nSEC_TYPE=msdos\n\n"
    )
    code, d, _ = one(tmp_path, LSBLK_NO_FS, blkid=text)
    assert (code, d["verdict"]) == (1, "caution")
    p = d["partitions"][0]
    assert p["fstype"] == "vfat" and p["label"] == "MUSIC" and p["uuid"] == "1234-5678"


def test_blkid_reveals_bitlocker(tmp_path):
    text = "DEVNAME=/dev/sdn1\nTYPE=BitLocker\n"
    code, d, _ = one(tmp_path, LSBLK_NO_FS, blkid=text)
    assert (code, d["verdict"]) == (1, "unsafe")


def test_blkid_does_not_override_lsblk(tmp_path):
    usb = dev("sdn", size="64G", tran="usb", rm=True, ro=False,
              children=[part("sdn1", size="64G", fstype="ext4", label="keep")])  # fmt: skip
    _, d, _ = one(tmp_path, usb, blkid='/dev/sdn1: TYPE="vfat" LABEL="other"\n')
    assert d["partitions"][0]["fstype"] == "ext4"
    assert d["partitions"][0]["label"] == "keep"


def test_malformed_blkid_exits_2(tmp_path):
    code, _, err = run(tmp_path, EMPTY_USB, blkid="this is not blkid output\n")
    assert code == 2 and "blkid" in err


# --- selection, languages, flags ---------------------------------------------------------


def test_device_filter_partition_selects_parent(tmp_path):
    code, data, _ = run(tmp_path, SYSTEM_NVME, PHOTOS_USB, args=["--device", "sdd1"])
    assert code == 1
    assert len(data["drives"]) == 1
    assert data["drives"][0]["name"] == "sdd"
    assert data["drives"][0]["selected_by"] == "sdd1"


def test_device_not_found_exits_2(tmp_path):
    code, data, err = run(tmp_path, EMPTY_USB, args=["--device", "/dev/sdz"])
    assert code == 2 and data is None and "sdz" in err


def test_all_drives_overall_exit(tmp_path):
    code, data, _ = run(tmp_path, SYSTEM_NVME, EMPTY_USB)
    assert code == 1 and data["overall"] == "unsafe" and len(data["drives"]) == 2
    code, data, _ = run(tmp_path, EMPTY_USB, LIVE_USB)
    assert code == 0 and data["overall"] == "safe"
    code, data, _ = run(tmp_path, EMPTY_USB, PHOTOS_USB)
    assert code == 1 and data["overall"] == "caution"


@pytest.mark.parametrize(
    "lang,safe,unsafe,caution",
    [
        ("uk", "БЕЗПЕЧНО", "НЕБЕЗПЕЧНО", "ОБЕРЕЖНО"),
        ("en", "SAFE", "UNSAFE", "CAUTION"),
        ("es", "SEGURO", "NO SEGURO", "PRECAUCIÓN"),
    ],
)
def test_languages_text(tmp_path, lang, safe, unsafe, caution):
    for disk, verdict_word, want in (
        (EMPTY_USB, safe, 0),
        (SYSTEM_NVME, unsafe, 1),
        (PHOTOS_USB, caution, 1),
    ):
        path = dump(tmp_path, disk)
        proc = subprocess.run(
            [sys.executable, str(TOOL), "--enable", "--lsblk", path, "--lang", lang],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        assert proc.returncode == want, proc.stderr
        assert verdict_word in proc.stdout
    path = dump(tmp_path, EMPTY_USB)
    proc = subprocess.run(
        [sys.executable, str(TOOL), "--enable", "--lsblk", path, "--lang", lang, "--json"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    data = json.loads(proc.stdout)
    assert data["language"] == lang and safe in data["drives"][0]["verdict_text"]


def test_unknown_language_is_usage_error(tmp_path):
    code, _, _ = run(tmp_path, EMPTY_USB, args=["--lang", "de"])
    assert code == 2


def test_flag_off_exits_2(tmp_path):
    code, data, err = run(tmp_path, EMPTY_USB, env_on=False)
    assert code == 2 and data is None and "VILNA_DRIVE_REPORT" in err


@pytest.mark.parametrize("value", ["1", "true", "yes", "on"])
def test_env_flag_on(tmp_path, value):
    path = dump(tmp_path, EMPTY_USB)
    proc = subprocess.run(
        [sys.executable, str(TOOL), "--lsblk", path],
        capture_output=True,
        text=True,
        env={"PATH": os.environ.get("PATH", ""), "VILNA_DRIVE_REPORT": value},
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


def test_env_flag_zero_is_off(tmp_path):
    path = dump(tmp_path, EMPTY_USB)
    proc = subprocess.run(
        [sys.executable, str(TOOL), "--lsblk", path],
        capture_output=True,
        text=True,
        env={"PATH": os.environ.get("PATH", ""), "VILNA_DRIVE_REPORT": "0"},
        timeout=60,
        check=False,
    )
    assert proc.returncode == 2


def test_enable_env_declared():
    assert dr.ENABLE_ENV == "VILNA_DRIVE_REPORT"


def test_no_input_exits_2():
    proc = subprocess.run(
        [sys.executable, str(TOOL), "--enable"], capture_output=True, text=True, timeout=60,
        check=False,
    )  # fmt: skip
    assert proc.returncode == 2


def test_tool_never_runs_commands_or_mounts():
    src = TOOL.read_text(encoding="utf-8")
    for bad in ("import subprocess", "os.system", "import socket", "urllib", "os.mount"):
        assert bad not in src


# --- hostile input -----------------------------------------------------------------------


def cli(path, *args):
    proc = subprocess.run(
        [sys.executable, str(TOOL), "--enable", "--lsblk", str(path), *args],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    return proc.returncode, proc.stdout, proc.stderr


def test_missing_file(tmp_path):
    code, _, err = cli(tmp_path / "nope.json")
    assert code == 2 and err


def test_symlink_refused(tmp_path):
    real = dump(tmp_path, EMPTY_USB)
    link = tmp_path / "link.json"
    link.symlink_to(real)
    code, _, err = cli(link)
    assert code == 2 and err


def test_fifo_refused(tmp_path):
    fifo = tmp_path / "fifo.json"
    os.mkfifo(fifo)
    code, _, err = cli(fifo)
    assert code == 2 and err


def test_directory_refused(tmp_path):
    code, _, _ = cli(tmp_path)
    assert code == 2


def test_oversized_refused(tmp_path):
    p = tmp_path / "big.json"
    p.write_bytes(b" " * (dr.MAX_FILE_BYTES + 1))
    code, _, err = cli(p)
    assert code == 2 and err


@pytest.mark.parametrize(
    "text",
    [
        "{not json",
        "[]",
        "{}",
        '{"blockdevices": {}}',
        '{"blockdevices": []}',
        '{"blockdevices": [1]}',
        '{"blockdevices": [{"type": "disk"}]}',
        '{"blockdevices": [{"name": "sdb", "children": {}}]}',
        '{"blockdevices": [{"name": "sdb", "children": [3]}]}',
    ],
)
def test_malformed_json(tmp_path, text):
    p = tmp_path / "bad.json"
    p.write_text(text, encoding="utf-8")
    code, out, err = cli(p)
    assert code == 2 and out == "" and err.startswith("drive_report:")


def test_deeply_nested_json(tmp_path):
    p = tmp_path / "deep.json"
    p.write_text('{"blockdevices": [], "x": ' + "[" * 200 + "]" * 200 + "}", encoding="utf-8")
    code, _, err = cli(p)
    assert code == 2 and err


def test_deep_children(tmp_path):
    node = {"name": "p20", "type": "part"}
    for i in range(20):
        node = {"name": f"p{i}", "type": "part", "children": [node]}
    p = tmp_path / "tree.json"
    p.write_text(json.dumps({"blockdevices": [node]}), encoding="utf-8")
    code, _, err = cli(p)
    assert code == 2 and "deep" in err or code == 2


def test_nul_and_non_utf8(tmp_path):
    p = tmp_path / "nul.json"
    p.write_bytes(b'{"blockdevices": []}\x00')
    assert cli(p)[0] == 2
    q = tmp_path / "latin.json"
    q.write_bytes(b'{"blockdevices": [{"name": "\xff"}]}')
    assert cli(q)[0] == 2


def test_hostile_labels_are_escaped(tmp_path):
    usb = dev(
        "sdo",
        size="64G",
        tran="usb",
        rm=True,
        ro=False,
        children=[part("sdo1", size="64G", fstype="vfat", label="a\u202eb\u200bc\x1b[31m")],
    )
    path = dump(tmp_path, usb)
    code, out, _ = cli(path)
    assert code == 1
    assert "\u202e" not in out and "\u200b" not in out and "\x1b" not in out
    code, out, _ = cli(path, "--json")
    assert "\u202e" not in out and "\\u{202e}" in out


def test_error_messages_translated(tmp_path):
    code, _, err = cli(tmp_path / "nope.json", "--lang", "uk")
    assert code == 2 and "не знайдено" in err
    code, _, err = cli(tmp_path / "nope.json", "--lang", "es")
    assert code == 2 and "no encontrado" in err


def test_installed_vilna_on_usb_is_not_live_media(tmp_path):
    usb = dev(
        "sdp",
        size="128G",
        tran="usb",
        rm=True,
        ro=False,
        children=[
            part("sdp1", size="512M", fstype="vfat", parttype=ESP, label="VILNA_ESP"),
            part("sdp2", size="120G", fstype="btrfs", label="VILNA_ROOT"),
        ],
    )
    code, d, _ = one(tmp_path, usb)
    assert code == 1 and d["verdict"] != "safe"
    assert d["live_medium"] is False


def test_olive_label_is_not_live_media(tmp_path):
    usb = dev("sdq", size="64G", tran="usb", rm=True, ro=False,
              children=[part("sdq1", size="64G", fstype="vfat", label="OLIVE")])  # fmt: skip
    code, d, _ = one(tmp_path, usb)
    assert (code, d["verdict"]) == (1, "caution")


def test_unknown_read_only_is_not_safe(tmp_path):
    usb = dev("sdr", size="32G", tran="usb", rm=True)
    code, d, _ = one(tmp_path, usb)
    assert (code, d["verdict"]) == (1, "unsafe")
    assert "ro_unknown" in codes(d)
    assert "writable_ok" not in [c["code"] for c in d["checks_passed"]]


def test_repo_dualboot_fixtures(tmp_path):
    for name in ("healthy", "issues"):
        fx = HERE / "fixtures" / "dualboot" / name / "lsblk.json"
        code, out, err = cli(fx, "--json")
        assert code == 1, err
        assert json.loads(out)["drives"][0]["verdict"] == "unsafe"
