#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit and hostile-input tests for tools/dualboot_report.py (D217, issue #510).

Offline, stdlib-only (unittest; pytest-compatible), no root, no network.
All fixtures are synthetic.
"""

from __future__ import annotations

import ast
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import dualboot_report as dbr

FIXTURES_DIR = TOOLS_DIR / "fixtures" / "dualboot"


def _run_cli(
    argv: list[str],
    *,
    env: dict[str, str] | None = None,
) -> tuple[int, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    base_env = {k: v for k, v in os.environ.items() if k != dbr.ENV_FLAG}
    if env:
        base_env.update(env)
    with (
        mock.patch.dict(os.environ, base_env, clear=True),
        redirect_stdout(out),
        redirect_stderr(err),
    ):
        code = dbr.main(argv)
    return code, out.getvalue(), err.getvalue()


class TestFixturesEndToEnd(unittest.TestCase):
    def test_healthy_fixtures_markdown_and_json(self) -> None:
        code, out, err = _run_cli(
            ["--dir", str(FIXTURES_DIR / "healthy"), "--json"],
            env={dbr.ENV_FLAG: "1"},
        )
        self.assertEqual(code, 0, msg=err)
        self.assertEqual(err, "")
        payload = json.loads(out)
        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(payload["overall_status"], "ok")
        self.assertEqual(payload["windows_menu"]["status"], "visible")
        self.assertEqual(payload["windows_menu"]["esp_count"], 1)
        self.assertEqual(payload["bitlocker"]["status"], "not_detected")
        self.assertEqual(len(payload["bitlocker"]["ntfs_partitions"]), 1)
        self.assertEqual(payload["rtc"]["status"], "utc")
        self.assertFalse(payload["rtc"]["rtc_in_local_tz"])
        self.assertTrue(payload["rtc"]["ntp_synchronized"])

        code_md, out_md, err_md = _run_cli(
            ["--enable", "--dir", str(FIXTURES_DIR / "healthy"), "--strict"]
        )
        self.assertEqual(code_md, 0, msg=err_md)
        self.assertIn("# Dual-Boot Diagnostic Report", out_md)
        self.assertIn("Windows Boot Manager", out_md)
        self.assertIn("RTC_UTC_WINDOWS_NOTE", out_md)

    def test_issues_fixtures_detects_all_problems(self) -> None:
        code, out, err = _run_cli(
            ["--enable", "--dir", str(FIXTURES_DIR / "issues"), "--format", "json"]
        )
        self.assertEqual(code, 1, msg=err)
        payload = json.loads(out)
        self.assertEqual(payload["overall_status"], "error")
        self.assertEqual(payload["windows_menu"]["status"], "hidden")
        self.assertEqual(payload["windows_menu"]["esp_count"], 2)
        self.assertEqual(payload["bitlocker"]["status"], "detected")
        self.assertEqual(payload["bitlocker"]["partitions"][0]["name"], "nvme0n1p2")
        self.assertEqual(payload["rtc"]["status"], "local_tz")
        codes = {f["code"] for f in payload["findings"]}
        self.assertIn("WINDOWS_NOT_IN_BOOT_ORDER", codes)
        self.assertIn("BITLOCKER_DETECTED", codes)
        self.assertIn("RTC_IN_LOCAL_TZ", codes)
        self.assertIn("NTP_NOT_SYNCHRONIZED", codes)


class TestWindowsMenuLogic(unittest.TestCase):
    def test_windows_hidden_in_bootctl_with_multiple_esps(self) -> None:
        efi = dbr.parse_efibootmgr(
            "BootCurrent: 0002\n"
            "BootOrder: 0002,0001\n"
            "Boot0001* Windows Boot Manager\tHD(1,GPT,1111)/File(\\EFI\\Microsoft\\Boot\\bootmgfw.efi)\n"
            "Boot0002* Vilna OS\tHD(2,GPT,2222)/File(\\EFI\\systemd\\systemd-bootx64.efi)\n"
        )
        bc = dbr.parse_bootctl(
            "Current Boot Loader:\n"
            "  Product: systemd-boot 257\n\n"
            "Boot Loader Entries:\n"
            "  type: Boot Loader Specification Type #1 (.conf)\n"
            "  title: Vilna OS\n"
            "  id: vilna.conf\n"
        )
        lsblk = dbr.parse_lsblk(
            json.dumps(
                {
                    "blockdevices": [
                        {
                            "name": "nvme0n1",
                            "children": [
                                {"name": "nvme0n1p1", "parttype": dbr.ESP_PARTTYPE_GUID},
                                {"name": "nvme0n1p2", "parttype": dbr.ESP_PARTTYPE_GUID},
                            ],
                        }
                    ]
                }
            )
        )
        rep = dbr.build_report(efibootmgr=efi, bootctl=bc, lsblk=lsblk)
        self.assertEqual(rep.windows_menu["status"], "hidden")
        codes = [f.code for f in rep.findings]
        self.assertIn("WINDOWS_HIDDEN_IN_BOOTCTL", codes)
        self.assertNotIn("MULTIPLE_ESPS", codes)  # folded into hidden recommendation
        hidden_f = next(f for f in rep.findings if f.code == "WINDOWS_HIDDEN_IN_BOOTCTL")
        self.assertIn("2 EFI System Partitions", hidden_f.recommendation)

    def test_windows_entry_inactive(self) -> None:
        efi = dbr.parse_efibootmgr(
            "BootCurrent: 0002\n"
            "BootOrder: 0002,0001\n"
            "Boot0001  Windows Boot Manager\tHD(1,GPT,1111)/File(\\EFI\\Microsoft\\Boot\\bootmgfw.efi)\n"
            "Boot0002* Vilna OS\n"
        )
        rep = dbr.build_report(efibootmgr=efi)
        self.assertEqual(rep.windows_menu["status"], "inactive")
        self.assertEqual(rep.overall_status, "error")
        self.assertIn("WINDOWS_ENTRY_INACTIVE", {f.code for f in rep.findings})

    def test_windows_missing_with_windows_disk_is_error_without_is_warning(self) -> None:
        efi = dbr.parse_efibootmgr("BootCurrent: 0001\nBootOrder: 0001\nBoot0001* Vilna OS\n")
        lsblk_win = dbr.parse_lsblk(
            json.dumps({"blockdevices": [{"name": "sda1", "fstype": "ntfs", "size": "100G"}]})
        )
        rep_err = dbr.build_report(efibootmgr=efi, lsblk=lsblk_win)
        self.assertEqual(rep_err.windows_menu["status"], "missing")
        self.assertEqual(rep_err.overall_status, "error")

        lsblk_linux_only = dbr.parse_lsblk(
            json.dumps({"blockdevices": [{"name": "sda1", "fstype": "btrfs", "size": "100G"}]})
        )
        rep_warn = dbr.build_report(efibootmgr=efi, lsblk=lsblk_linux_only)
        self.assertEqual(rep_warn.windows_menu["status"], "missing")
        self.assertEqual(rep_warn.overall_status, "warning")

    def test_windows_detected_by_efi_path_even_with_custom_label(self) -> None:
        efi = dbr.parse_efibootmgr(
            "BootOrder: 0001\n"
            "Boot0001* Custom Loader   HD(1,GPT,1111)/File(\\EFI\\Microsoft\\Boot\\bootmgfw.efi)\n"
        )
        self.assertEqual(len(efi.entries), 1)
        self.assertTrue(efi.entries[0].is_windows)
        rep = dbr.build_report(efibootmgr=efi)
        self.assertEqual(rep.windows_menu["status"], "visible")

    def test_bootctl_only_visible_and_non_efi_error(self) -> None:
        bc_ok = dbr.parse_bootctl(
            "Boot Loader Entries:\n  type: Automatic\n  title: Windows Boot Manager\n  id: auto-windows\n"
        )
        rep_ok = dbr.build_report(bootctl=bc_ok)
        self.assertEqual(rep_ok.windows_menu["status"], "visible")

        bc_legacy = dbr.parse_bootctl("Not booted with EFI, skipping.\n")
        rep_legacy = dbr.build_report(bootctl=bc_legacy)
        self.assertEqual(rep_legacy.overall_status, "error")
        self.assertIn("EFI_NOT_BOOTED", {f.code for f in rep_legacy.findings})


class TestBitLockerAndRtc(unittest.TestCase):
    def test_bitlocker_bitlk_and_suspected_label(self) -> None:
        lsblk_bitlk = dbr.parse_lsblk(
            json.dumps(
                {
                    "blockdevices": [
                        {
                            "name": "sda",
                            "children": [{"name": "sda2", "fstype": "fuse.bitlk", "size": "200G"}],
                        }
                    ]
                }
            )
        )
        rep = dbr.build_report(lsblk=lsblk_bitlk)
        self.assertEqual(rep.bitlocker["status"], "detected")
        self.assertEqual(rep.overall_status, "error")

        lsblk_sus = dbr.parse_lsblk(
            json.dumps(
                {
                    "blockdevices": [
                        {
                            "name": "sda2",
                            "fstype": "ntfs",
                            "partlabel": "Windows BitLocker Volume",
                            "size": "200G",
                        }
                    ]
                }
            )
        )
        rep_sus = dbr.build_report(lsblk=lsblk_sus)
        self.assertEqual(rep_sus.bitlocker["status"], "suspected")
        self.assertEqual(rep_sus.overall_status, "warning")
        self.assertIn("BITLOCKER_SUSPECTED", {f.code for f in rep_sus.findings})

    def test_rtc_local_tz_warning_strict_exit_code(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp) / "timedatectl.txt"
            td.write_text(
                "Time zone: Europe/Madrid (CET, +0100)\n"
                "System clock synchronized: yes\n"
                "RTC in local TZ: yes\n",
                encoding="utf-8",
            )
            code_normal, _, _ = _run_cli(["--enable", "--timedatectl", str(td)])
            self.assertEqual(code_normal, 0)
            code_strict, _, _ = _run_cli(["--enable", "--timedatectl", str(td), "--strict"])
            self.assertEqual(code_strict, 1)

    def test_rtc_unrecognized_value_adds_warning(self) -> None:
        td = dbr.parse_timedatectl("RTC in local TZ: maybe\n")
        self.assertIsNone(td.rtc_in_local_tz)
        self.assertTrue(td.parse_warnings)


class TestCliFlagsAndPartialInputs(unittest.TestCase):
    def test_disabled_by_default(self) -> None:
        code, out, err = _run_cli(["--dir", str(FIXTURES_DIR / "healthy")])
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn(dbr.ENV_FLAG, err)

    def test_no_inputs_exits_2(self) -> None:
        code, _, err = _run_cli(["--enable"])
        self.assertEqual(code, 2)
        self.assertIn("No input fixtures", err)

    def test_empty_dir_exits_2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code, _, _ = _run_cli(["--enable", "--dir", tmp])
            self.assertEqual(code, 2)

    def test_partial_dir_plus_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "timedatectl.txt").write_text("RTC in local TZ: no\n", encoding="utf-8")
            override = base / "alt_td.txt"
            override.write_text("RTC in local TZ: yes\n", encoding="utf-8")
            code, out, _ = _run_cli(
                ["--enable", "--dir", str(base), "--timedatectl", str(override), "--json"]
            )
            self.assertEqual(code, 0)
            payload = json.loads(out)
            self.assertEqual(payload["rtc"]["status"], "local_tz")
            self.assertEqual(payload["sources"]["timedatectl"], True)
            self.assertEqual(payload["sources"]["lsblk"], False)


class TestHostileInputs(unittest.TestCase):
    def test_rejects_symlink_file_and_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            real = base / "real.txt"
            real.write_text("RTC in local TZ: no\n", encoding="utf-8")
            link = base / "link.txt"
            link.symlink_to(real)
            code, _, err = _run_cli(["--enable", "--timedatectl", str(link)])
            self.assertEqual(code, 2)
            self.assertIn("symlink", err.lower())

            real_dir = base / "real_dir"
            real_dir.mkdir()
            (real_dir / "timedatectl.txt").write_text("RTC in local TZ: no\n", encoding="utf-8")
            link_dir = base / "link_dir"
            link_dir.symlink_to(real_dir)
            code_d, _, err_d = _run_cli(["--enable", "--dir", str(link_dir)])
            self.assertEqual(code_d, 2)
            self.assertIn("directory", err_d.lower())

    def test_rejects_directory_as_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code, _, err = _run_cli(["--enable", "--lsblk", tmp])
            self.assertEqual(code, 2)
            self.assertIn("regular file", err.lower())

    def test_rejects_oversized_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            big = Path(tmp) / "big.txt"
            big.write_bytes(b"a" * (dbr.MAX_FILE_BYTES + 10))
            code, _, err = _run_cli(["--enable", "--timedatectl", str(big)])
            self.assertEqual(code, 2)
            self.assertIn("limit", err.lower())

    def test_rejects_nul_bytes_and_bad_utf8(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            nul = Path(tmp) / "nul.txt"
            nul.write_bytes(b"RTC in local TZ: no\x00\n")
            code_n, _, err_n = _run_cli(["--enable", "--timedatectl", str(nul)])
            self.assertEqual(code_n, 2)
            self.assertIn("NUL", err_n)

            bad = Path(tmp) / "bad.txt"
            bad.write_bytes(b"\xff\xfe\xfd")
            code_b, _, err_b = _run_cli(["--enable", "--timedatectl", str(bad)])
            self.assertEqual(code_b, 2)
            self.assertIn("UTF-8", err_b)

    def test_rejects_corrupted_and_deeply_nested_json(self) -> None:
        with self.assertRaises(dbr.InputError):
            dbr.parse_lsblk("{not json")
        with self.assertRaises(dbr.InputError):
            dbr.parse_lsblk("[]")
        with self.assertRaises(dbr.InputError):
            dbr.parse_lsblk('{"blockdevices": "nope"}')

        deep: dict[str, object] = {"name": "leaf"}
        for _ in range(dbr.MAX_JSON_DEPTH + 5):
            deep = {"name": "d", "children": [deep]}
        with self.assertRaises(dbr.InputError):
            dbr.parse_lsblk(json.dumps({"blockdevices": [deep]}))

        # Excessive node count
        many = [{"name": f"p{i}"} for i in range(dbr.MAX_JSON_NODES + 5)]
        with self.assertRaises(dbr.InputError):
            dbr.parse_lsblk(json.dumps({"blockdevices": many}))

    def test_rejects_excessive_lines_and_truncates_overlong_line(self) -> None:
        with self.assertRaises(dbr.InputError):
            dbr.parse_timedatectl("\n" * (dbr.MAX_LINES + 5))

        long_line = "Boot0001* Windows Boot Manager\t" + ("A" * (dbr.MAX_LINE_CHARS + 50))
        efi = dbr.parse_efibootmgr("BootOrder: 0001\n" + long_line + "\n")
        self.assertTrue(efi.parse_warnings)
        self.assertEqual(len(efi.entries), 1)

    def test_sanitizes_bidi_control_and_markdown_injection(self) -> None:
        evil = "Windows\u202e\x07 | [click](https://example.invalid) <script>`code`"
        efi = dbr.parse_efibootmgr(f"BootOrder: 0001\nBoot0001* {evil}\n")
        rep = dbr.build_report(efibootmgr=efi)
        md = dbr.render_markdown(rep)
        self.assertNotIn("\u202e", md)
        self.assertNotIn("\x07", md)
        self.assertNotIn("<script>", md)
        self.assertIn("\\|", md)
        self.assertIn("\\[click\\]", md)


class TestStrictlyReadOnly(unittest.TestCase):
    def test_module_imports_no_subprocess_or_network(self) -> None:
        source = (TOOLS_DIR / "dualboot_report.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        forbidden = {"subprocess", "shutil", "socket", "urllib", "http", "ftplib", "requests"}
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        self.assertEqual(imported & forbidden, set())

    def test_cli_does_not_modify_fixture_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            for fname in ("efibootmgr.txt", "bootctl.txt", "lsblk.json", "timedatectl.txt"):
                src = FIXTURES_DIR / "healthy" / fname
                (base / fname).write_bytes(src.read_bytes())
            before = {p.name: p.read_bytes() for p in sorted(base.iterdir())}
            code, _, _ = _run_cli(["--enable", "--dir", str(base)])
            self.assertEqual(code, 0)
            after = {p.name: p.read_bytes() for p in sorted(base.iterdir())}
            self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
