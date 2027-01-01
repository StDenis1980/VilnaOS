#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/windows_alongside.py (D374, issue #510).

Offline, stdlib and pytest only, no root, no network. All fixtures are invented.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True

HERE = Path(__file__).resolve().parent
TOOL = HERE / "windows_alongside.py"
FIX = HERE / "fixtures" / "windows_alongside"
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import windows_alongside as wa  # noqa: E402

# case -> (expected status, expected exit code)
MAIN_CASES = {
    "windows-gpt": ("yes", 1),
    "bitlocker": ("yes", 1),
    "linux-only": ("no", 0),
    "ntfs-data-disk": ("no", 0),
    "usb-ntfs": ("no", 0),
    "recovery-only": ("recovery_only", 0),
    "legacy-mbr": ("yes", 1),
    "two-disks": ("yes", 1),
}
HELD_OUT_CASES = {
    "heldout-win-blkid-only-types": ("yes", 1),
    "heldout-linux-esp-and-ntfs-data": ("no", 0),
    "heldout-usb-disk-windows-clone": ("no", 0),
    "heldout-mbr-two-large-ntfs": ("no", 0),
    "heldout-win-efi-ntfs-no-msr": ("no", 0),
    "heldout-bitlocker-usb": ("no", 0),
    "heldout-legacy-hidden-recovery": ("yes", 1),
    "heldout-exfat-data": ("no", 0),
}
MUST_NOT_TRIGGER = (
    "ntfs-data-disk",
    "usb-ntfs",
    "linux-only",
    "recovery-only",
    "heldout-linux-esp-and-ntfs-data",
    "heldout-usb-disk-windows-clone",
    "heldout-mbr-two-large-ntfs",
    "heldout-bitlocker-usb",
    "heldout-exfat-data",
)


def run(case: str, *extra: str, env_on: bool = True, enable: bool = True):
    d = FIX / case
    args = [sys.executable, str(TOOL)]
    if enable:
        args.append("--enable")
    args += ["--lsblk", str(d / "lsblk.json"), "--json", *extra]
    if (d / "blkid.txt").exists():
        args += ["--blkid", str(d / "blkid.txt")]
    env = dict(os.environ)
    env.pop(wa.ENABLE_ENV, None)
    if env_on and not enable:
        env[wa.ENABLE_ENV] = "1"
    return subprocess.run(args, capture_output=True, text=True, env=env, timeout=60, check=False)


def report(case: str, *extra: str) -> tuple[dict, int]:
    p = run(case, *extra)
    return json.loads(p.stdout), p.returncode


def test_module_comes_from_this_tree():
    assert Path(wa.__file__).resolve().parent == HERE


@pytest.mark.parametrize("case", sorted(MAIN_CASES))
def test_main_fixtures(case):
    data, code = report(case)
    status, want = MAIN_CASES[case]
    assert data["status"] == status
    assert code == want == data["exit"]


@pytest.mark.parametrize("case", sorted(HELD_OUT_CASES))
def test_held_out_fixtures(case):
    data, code = report(case)
    status, want = HELD_OUT_CASES[case]
    assert data["status"] == status
    assert code == want


@pytest.mark.parametrize("case", MUST_NOT_TRIGGER)
@pytest.mark.parametrize("lang", wa.LANGUAGES)
def test_must_not_trigger_gives_no_windows_advice(case, lang):
    p = run(case, "--lang", lang)
    assert p.returncode == 0
    data = json.loads(p.stdout)
    assert data["status"] in ("no", "recovery_only")
    assert data["windows_disks"] == []
    assert "timedatectl" not in p.stdout
    assert "RealTimeIsUniversal" not in p.stdout


@pytest.mark.parametrize("lang", wa.LANGUAGES)
def test_windows_gets_clock_and_boot_advice(lang):
    p = run("windows-gpt", "--lang", lang)
    assert p.returncode == 1
    assert "timedatectl set-local-rtc 1" in p.stdout
    assert "RealTimeIsUniversal" in p.stdout
    data = json.loads(p.stdout)
    assert data["language"] == lang
    assert data["advice"]["boot"] == wa.T["boot_win"][lang]
    assert data["advice"]["clock"] == wa.T["clock_win"][lang]


def test_two_disks_warns_about_separate_efi():
    data, _ = report("two-disks")
    assert data["windows_disks"] == [2]
    assert data["windows_on_separate_efi"] is True
    assert wa.T["boot_separate"]["en"] in data["text"]


def test_legacy_mbr_mentions_bios_layout():
    data, _ = report("legacy-mbr")
    assert data["legacy_mbr"] is True
    assert wa.T["boot_legacy"]["en"] in data["text"]


def test_bitlocker_warning():
    data, _ = report("bitlocker")
    assert data["bitlocker"] is True
    assert wa.T["bitlocker"]["en"] in data["text"]
    other, _ = report("windows-gpt")
    assert other["bitlocker"] is False


def test_blkid_fills_missing_partition_types():
    d = FIX / "heldout-win-blkid-only-types"
    p = subprocess.run(
        [sys.executable, str(TOOL), "--enable", "--lsblk", str(d / "lsblk.json"), "--json"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    without = json.loads(p.stdout)
    with_blkid, _ = report("heldout-win-blkid-only-types")
    assert with_blkid["status"] == "yes"
    assert without["status"] == "no"


def test_confidence_is_reported_with_limits():
    data, _ = report("windows-gpt")
    assert data["confidence"] == "high"
    assert wa.T["limits"]["en"] in data["text"]


PRIVATE = (
    "DEMO-SER-",
    "A1B2-C3D4",
    "1A2B3C4D5E6F7081",
    "11111111-2222",
    "Olena",
    "Taras",
    "System Reserved",
    "Basic data partition",
    "/dev/",
    "nvme0n1",
    "sda",
    "sdb",
    "sdc",
    "Demo Disk",
    "Demo Stick",
    "windows_alongside/",
)


@pytest.mark.parametrize("case", sorted(MAIN_CASES) + sorted(HELD_OUT_CASES))
@pytest.mark.parametrize("lang", wa.LANGUAGES)
def test_output_has_no_private_details(case, lang):
    p = run(case, "--lang", lang)
    for secret in PRIVATE:
        assert secret not in p.stdout, secret
        assert secret not in p.stderr, secret


def test_text_output_matches_json_text():
    p = subprocess.run(
        [
            sys.executable,
            str(TOOL),
            "--enable",
            "--lsblk",
            str(FIX / "two-disks" / "lsblk.json"),
            "--lang",
            "uk",
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    data, _ = report("two-disks", "--lang", "uk")
    assert p.stdout == data["text"]


def test_off_by_default():
    p = run("windows-gpt", enable=False, env_on=False)
    assert p.returncode == 2
    assert p.stdout == ""
    assert "switched off" in p.stderr


def test_environment_flag_turns_it_on():
    p = run("windows-gpt", enable=False, env_on=True)
    assert p.returncode == 1


def test_missing_lsblk_argument_is_usage_error():
    p = subprocess.run(
        [sys.executable, str(TOOL), "--enable"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert p.returncode == 2


def test_unknown_option_is_usage_error():
    p = subprocess.run(
        [sys.executable, str(TOOL), "--enable", "--bogus"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert p.returncode == 2


@pytest.mark.parametrize("kind", ["missing", "bad_json", "symlink", "directory"])
def test_bad_input_exits_2_without_path(tmp_path, kind):
    target = tmp_path / "input.json"
    if kind == "bad_json":
        target.write_text("{not json")
    elif kind == "symlink":
        (tmp_path / "real.json").write_text('{"blockdevices": []}')
        target.symlink_to(tmp_path / "real.json")
    elif kind == "directory":
        target.mkdir()
    p = subprocess.run(
        [sys.executable, str(TOOL), "--enable", "--lsblk", str(target)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert p.returncode == 2
    assert "Traceback" not in p.stderr
    assert str(tmp_path) not in p.stderr


def test_oversized_input_exits_2(tmp_path):
    target = tmp_path / "big.json"
    target.write_text(" " * (3 * 1024 * 1024))
    p = subprocess.run(
        [sys.executable, str(TOOL), "--enable", "--lsblk", str(target)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert p.returncode == 2


def test_bad_blkid_exits_2(tmp_path):
    bad = tmp_path / "blkid.txt"
    bad.write_text("this is not blkid output at all\n")
    p = subprocess.run(
        [
            sys.executable,
            str(TOOL),
            "--enable",
            "--lsblk",
            str(FIX / "linux-only" / "lsblk.json"),
            "--blkid",
            str(bad),
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert p.returncode == 2


def test_inputs_are_not_modified():
    files = sorted(FIX.glob("*/*"))
    before = {f: f.read_bytes() for f in files}
    for case in MAIN_CASES:
        run(case)
    assert {f: f.read_bytes() for f in files} == before


def test_every_text_has_three_languages():
    for key, table in list(wa.T.items()) + list(wa.ERRORS.items()):
        assert set(table) == set(wa.LANGUAGES), key
        assert all(v.strip() for v in table.values()), key
