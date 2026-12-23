#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit and hostile-input tests for tools/disk_space_report.py (D235).

Offline, stdlib-only (unittest; pytest-compatible), no root, no network.
All fixtures and usernames are synthetic.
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

import disk_space_report as dsr  # noqa: E402

FIXTURES_DIR = TOOLS_DIR / "fixtures" / "disk_space"


def _run_cli(
    argv: list[str],
    *,
    env: dict[str, str] | None = None,
) -> tuple[int, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    base_env = {k: v for k, v in os.environ.items() if k != dsr.ENV_FLAG}
    if env:
        base_env.update(env)
    with (
        mock.patch.dict(os.environ, base_env, clear=True),
        redirect_stdout(out),
        redirect_stderr(err),
    ):
        code = dsr.main(argv)
    return code, out.getvalue(), err.getvalue()


class TestOfflineAndReadOnlyAudit(unittest.TestCase):
    def test_no_network_subprocess_or_destructive_calls(self) -> None:
        src = (TOOLS_DIR / "disk_space_report.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        forbidden_imports = {
            "subprocess",
            "shutil",
            "socket",
            "urllib",
            "http",
            "requests",
            "httpx",
            "ftplib",
            "smtplib",
            "tempfile",
        }
        forbidden_attrs = {
            "remove",
            "unlink",
            "rmdir",
            "rmtree",
            "rename",
            "replace",
            "system",
            "popen",
            "write_text",
            "write_bytes",
            "mkdir",
        }
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    self.assertNotIn(root, forbidden_imports)
            elif isinstance(node, ast.ImportFrom) and node.module:
                root = node.module.split(".")[0]
                self.assertNotIn(root, forbidden_imports)
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                # Allow str.replace, disallow os/Path destructive calls
                if node.func.attr in forbidden_attrs - {"replace"}:
                    self.fail(f"Forbidden call to .{node.func.attr}()")
                if (
                    node.func.attr == "replace"
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id in {"os", "Path"}
                ):
                    self.fail("Forbidden call to os/Path.replace()")

    def test_cli_never_modifies_input_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            for name in ("df.txt", "du.txt", "flatpak.txt", "btrfs.txt"):
                src = FIXTURES_DIR / "low_space" / name
                (tdir / name).write_text(src.read_text(encoding="utf-8"), encoding="utf-8")

            before = {
                p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in sorted(tdir.iterdir())
            }
            code, out, err = _run_cli(["--enable", "--dir", str(tdir)])
            self.assertEqual(code, 1, msg=err)
            self.assertIn("Read-only analysis", out)
            after = {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in sorted(tdir.iterdir())}
            self.assertEqual(before, after)


class TestFeatureFlagAndCli(unittest.TestCase):
    def test_disabled_by_default(self) -> None:
        code, out, err = _run_cli(["--dir", str(FIXTURES_DIR / "healthy")])
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn(dsr.ENV_FLAG, err)

    def test_help_works_without_flag(self) -> None:
        code, out, err = _run_cli(["--help"])
        self.assertEqual(code, 0, msg=err)
        self.assertIn("disk_space_report.py", out)
        self.assertIn("--enable", out)

    def test_no_inputs_exits_2(self) -> None:
        code, out, err = _run_cli(["--enable"])
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("No input fixtures provided", err)

    def test_empty_dir_exits_2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code, _, err = _run_cli(["--enable", "--dir", tmp])
            self.assertEqual(code, 2)
            self.assertIn("No input fixtures provided", err)

    def test_invalid_thresholds_and_top_exit_2(self) -> None:
        hdir = str(FIXTURES_DIR / "healthy")
        bad_argvs = [
            ["--enable", "--dir", hdir, "--warn-pct", "90", "--crit-pct", "90"],
            ["--enable", "--dir", hdir, "--warn-pct", "95", "--crit-pct", "90"],
            ["--enable", "--dir", hdir, "--warn-pct", "0"],
            ["--enable", "--dir", hdir, "--warn-pct", "nan"],
            ["--enable", "--dir", hdir, "--crit-pct", "inf"],
            ["--enable", "--dir", hdir, "--min-free-gib", "-1"],
            ["--enable", "--dir", hdir, "--min-free-gib", "nan"],
            ["--enable", "--dir", hdir, "--top", "0"],
            ["--enable", "--dir", hdir, "--top", "101"],
        ]
        for argv in bad_argvs:
            with self.subTest(argv=argv):
                code, _, err = _run_cli(argv)
                self.assertEqual(code, 2, msg=f"argv={argv} err={err}")


class TestFixturesEndToEnd(unittest.TestCase):
    def test_healthy_fixtures_json_and_markdown(self) -> None:
        code, out, err = _run_cli(
            ["--dir", str(FIXTURES_DIR / "healthy"), "--json"],
            env={dsr.ENV_FLAG: "1"},
        )
        self.assertEqual(code, 0, msg=err)
        self.assertEqual(err, "")
        payload = json.loads(out)
        self.assertEqual(payload["schema_version"], 1)
        self.assertTrue(payload["read_only"])
        self.assertEqual(payload["overall_status"], "ok")
        self.assertEqual(len(payload["filesystems"]), 3)
        self.assertEqual(payload["btrfs"]["snapshot_count"], 2)
        self.assertEqual(payload["flatpak"]["app_count"], 2)
        self.assertEqual(payload["flatpak"]["runtime_count"], 2)

        code_md, out_md, err_md = _run_cli(
            ["--enable", "--dir", str(FIXTURES_DIR / "healthy"), "--strict"]
        )
        self.assertEqual(code_md, 0, msg=err_md)
        self.assertIn("# Disk Space Report", out_md)
        self.assertIn("## What Is Safe to Clean Up", out_md)
        self.assertIn("DO NOT TOUCH", out_md)

    def test_low_space_fixtures_critical_and_advice(self) -> None:
        code, out, err = _run_cli(["--enable", "--dir", str(FIXTURES_DIR / "low_space"), "--json"])
        self.assertEqual(code, 1, msg=err)
        payload = json.loads(out)
        self.assertEqual(payload["overall_status"], "critical")
        codes = {f["code"] for f in payload["findings"]}
        self.assertIn("FS_SPACE_CRITICAL", codes)
        self.assertIn("FS_SPACE_LOW", codes)
        self.assertIn("BTRFS_METADATA_PRESSURE", codes)
        self.assertIn("BTRFS_SNAPSHOTS_LARGE", codes)

        # Verify ancestor deduplication for caches (9.8G + 4.6G = 14.4G, not 16.3G)
        cats = {c["category"]: c["size_bytes"] for c in payload["categories"]}
        expected_caches = round((9.8 + 4.6) * dsr.GIB)
        self.assertAlmostEqual(cats["caches"], expected_caches, delta=dsr.MIB)

        # Verify advice categories and safety levels
        safety_by_cat = {a["category"]: a["safety"] for a in payload["advice"]}
        self.assertEqual(safety_by_cat["caches"], "safe")
        self.assertEqual(safety_by_cat["flatpak"], "safe")
        self.assertEqual(safety_by_cat["logs"], "safe")
        self.assertEqual(safety_by_cat["snapshots"], "caution")
        self.assertEqual(safety_by_cat["models"], "caution")
        self.assertEqual(safety_by_cat["system"], "do_not_touch")

    def test_strict_mode_exits_1_on_warning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            df_path = Path(tmp) / "df.txt"
            df_path.write_text(
                "Filesystem Type 1B-blocks Used Available Use% Mounted on\n"
                "/dev/sda2 btrfs 100000000000 84000000000 16000000000 84% /\n",
                encoding="utf-8",
            )
            code_normal, out_normal, _ = _run_cli(["--enable", "--df", str(df_path), "--json"])
            self.assertEqual(code_normal, 0)
            self.assertEqual(json.loads(out_normal)["overall_status"], "warn")

            code_strict, _, _ = _run_cli(["--enable", "--df", str(df_path), "--strict"])
            self.assertEqual(code_strict, 1)

    def test_partial_inputs_individual_flags(self) -> None:
        code, out, err = _run_cli(
            ["--enable", "--flatpak", str(FIXTURES_DIR / "healthy" / "flatpak.txt"), "--json"]
        )
        self.assertEqual(code, 0, msg=err)
        payload = json.loads(out)
        self.assertEqual(
            payload["sources"], {"df": False, "du": False, "flatpak": True, "btrfs": False}
        )
        self.assertTrue(any(f["code"] == "NO_DF_INPUT" for f in payload["findings"]))
        self.assertTrue(any(c["category"] == "flatpak" for c in payload["categories"]))


class TestParsersAndEdgeCases(unittest.TestCase):
    def test_parse_size_bytes_units_and_invalid(self) -> None:
        self.assertEqual(dsr.parse_size_bytes("1024"), 1024)
        self.assertEqual(dsr.parse_size_bytes("2K"), 2048)
        self.assertEqual(dsr.parse_size_bytes("1.5 GiB"), int(round(1.5 * dsr.GIB)))
        self.assertEqual(dsr.parse_size_bytes("500 MB"), 500_000_000)
        self.assertEqual(dsr.parse_size_bytes("0.00B"), 0)
        for bad in ("", "-", "?", "-5G", "NaN", "inf", "10XB", "1e999"):
            self.assertIsNone(dsr.parse_size_bytes(bad), msg=f"bad={bad}")

    def test_df_wrapped_lines_zero_total_and_min_free_gib(self) -> None:
        sample = (
            "Filesystem 1K-blocks Used Available Use% Mounted on\n"
            "/dev/mapper/vilna-very-long-device-name\n"
            "  50000000 42000000 4000000 78% /\n"
            "/dev/sdb1 0 0 0 - /mnt/empty\n"
            "tmpfs 1024 100 924 10% /run\n"
            "/dev/bad badnum 10 20 50% /mnt/bad\n"
            "/dev/trailing\n"
        )
        entries, warnings = dsr.parse_df(sample, warn_pct=80.0, crit_pct=90.0, min_free_gib=10.0)
        self.assertEqual(len(entries), 2)
        # / has 78% used (<80%) but only ~3.8 GiB free (< 5 GiB = min_free_gib/2) -> critical
        self.assertEqual(entries[0].mountpoint, "/")
        self.assertEqual(entries[0].status, "critical")
        self.assertEqual(entries[1].mountpoint, "/mnt/empty")
        self.assertEqual(entries[1].used_pct, 0.0)
        self.assertGreaterEqual(len(warnings), 2)
        # 92% used with 80 GiB free -> still critical via crit_pct alone
        big_disk = (
            "Filesystem 1B-blocks Used Available Use% Mounted on\n"
            "/dev/nvme0n1p2 1000000000000 920000000000 80000000000 92% /data\n"
        )
        big_entries, big_warns = dsr.parse_df(big_disk, warn_pct=80.0, crit_pct=90.0)
        self.assertEqual(big_warns, [])
        self.assertEqual(big_entries[0].status, "critical")

    def test_du_categories_dedup_top_and_bad_lines(self) -> None:
        sample = (
            "5.0G\t/home/user/.local/share/gloxi/models\n"
            "3.0G\t/home/user/.local/share/gloxi/models/qwen.gguf\n"
            "2.0G\t/var/lib/flatpak\n"
            "1.5G\t/.snapshots\n"
            "800M\t/home/user/.cache\n"
            "600M\t/var/log/journal\n"
            "4.0G\t/home/user/Downloads\n"
            "6.0G\t/usr\n"
            "100M\t/srv/custom\n"
            "20.0G\ttotal\n"
            "-5G\t/home/user/neg\n"
            "NaN\t/home/user/nan\n"
            "onlyonecol\n"
        )
        entries, warnings = dsr.parse_du(sample)
        self.assertEqual(len(warnings), 3)
        by_path = {e.path: e.category for e in entries}
        self.assertEqual(by_path["/home/user/.local/share/gloxi/models"], "models")
        self.assertEqual(by_path["/var/lib/flatpak"], "flatpak")
        self.assertEqual(by_path["/.snapshots"], "snapshots")
        self.assertEqual(by_path["/home/user/.cache"], "caches")
        self.assertEqual(by_path["/var/log/journal"], "logs")
        self.assertEqual(by_path["/home/user/Downloads"], "user_files")
        self.assertEqual(by_path["/usr"], "system")
        self.assertEqual(by_path["/srv/custom"], "other")

        dedup = dsr.deduplicate_du_for_totals(entries)
        self.assertNotIn("/home/user/.local/share/gloxi/models/qwen.gguf", [e.path for e in dedup])

        report = dsr.build_report(du_text=sample, top_n=3)
        self.assertEqual(len(report.top_consumers), 3)
        self.assertEqual(report.top_consumers[0].path, "/usr")

    def test_flatpak_aligned_spaces_and_unknown_sizes(self) -> None:
        sample = (
            "Firefox  org.mozilla.firefox  250 MB  system\n"
            "GNOME Platform  org.gnome.Platform  700 MB  system\n"
            "Mesa  org.freedesktop.Platform.GL.default  420 MB  system\n"
            "BrokenSize  org.example.Broken  notanumber  user\n"
            "UnknownSize  org.example.Unknown  ?  user\n"
            "singlecol\n"
        )
        entries, warnings = dsr.parse_flatpak(sample)
        self.assertEqual(len(entries), 5)
        self.assertEqual(len(warnings), 1)  # singlecol
        by_id = {e.app_id: e for e in entries}
        self.assertTrue(by_id["org.gnome.Platform"].is_runtime)
        self.assertTrue(by_id["org.freedesktop.Platform.GL.default"].is_runtime)
        self.assertFalse(by_id["org.mozilla.firefox"].is_runtime)
        self.assertIsNone(by_id["org.example.Unknown"].size_bytes)

    def test_btrfs_snapper_and_metadata_thresholds(self) -> None:
        # High metadata % WITH plenty of unallocated space -> no metadata pressure alert
        ok_btrfs = (
            "Device unallocated: 50.00GiB\n"
            "Metadata, DUP: total=2.00GiB, used=1.80GiB\n"
            "0  | single | | | root | | current |\n"
            "15 | pre    | | | root | | zypp    |\n"
            "16 | post   | | | root | | zypp    |\n"
        )
        rep = dsr.build_report(btrfs_text=ok_btrfs)
        self.assertEqual(rep.btrfs["snapshot_count"], 2)
        self.assertFalse(any(f.code == "BTRFS_METADATA_PRESSURE" for f in rep.findings))


class TestHostileInputs(unittest.TestCase):
    def test_symlink_file_and_symlink_dir_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            real = tdir / "real.txt"
            real.write_text("1G\t/home/alex\n", encoding="utf-8")
            link = tdir / "du.txt"
            link.symlink_to(real)

            code, _, err = _run_cli(["--enable", "--du", str(link)])
            self.assertEqual(code, 2)
            self.assertIn("symlink", err.lower())

            real_dir = tdir / "real_dir"
            real_dir.mkdir()
            (real_dir / "du.txt").write_text("1G\t/home/alex\n", encoding="utf-8")
            link_dir = tdir / "link_dir"
            link_dir.symlink_to(real_dir)

            code_d, _, err_d = _run_cli(["--enable", "--dir", str(link_dir)])
            self.assertEqual(code_d, 2)
            self.assertIn("symlink", err_d.lower())

    def test_fifo_rejected_without_hanging(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fifo = Path(tmp) / "df.txt"
            os.mkfifo(fifo)
            code, _, err = _run_cli(["--enable", "--df", str(fifo)])
            self.assertEqual(code, 2)
            self.assertIn("not a regular file", err.lower())

    def test_oversized_file_and_overlong_line_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            big = Path(tmp) / "du.txt"
            big.write_bytes(b"a" * (dsr.MAX_FILE_BYTES + 1))
            code, _, err = _run_cli(["--enable", "--du", str(big)])
            self.assertEqual(code, 2)
            self.assertIn("limit", err.lower())

            long_line = Path(tmp) / "long.txt"
            long_line.write_text("1G\t/" + "a" * (dsr.MAX_LINE_CHARS + 5) + "\n", encoding="utf-8")
            code_l, _, err_l = _run_cli(["--enable", "--du", str(long_line)])
            self.assertEqual(code_l, 2)
            self.assertIn("character limit", err_l.lower())

    def test_total_input_budget_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            chunk = "1G\t/home/alex\n" * 1000
            for name in ("df.txt", "du.txt"):
                (tdir / name).write_text(chunk, encoding="utf-8")
            with mock.patch.object(dsr, "MAX_TOTAL_BYTES", len(chunk.encode("utf-8")) + 10):
                code, _, err = _run_cli(["--enable", "--dir", str(tdir)])
            self.assertEqual(code, 2)
            self.assertIn("total input size", err.lower())

    def test_excessive_lines_nul_and_invalid_utf8_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            many = Path(tmp) / "many.txt"
            many.write_text("\n" * (dsr.MAX_LINES + 1), encoding="utf-8")
            code, _, err = _run_cli(["--enable", "--du", str(many)])
            self.assertEqual(code, 2)
            self.assertIn("line limit", err.lower())

            nul = Path(tmp) / "nul.txt"
            nul.write_bytes(b"1G\t/home/alex\x00bad\n")
            code_n, _, err_n = _run_cli(["--enable", "--du", str(nul)])
            self.assertEqual(code_n, 2)
            self.assertIn("nul", err_n.lower())

            bad_utf8 = Path(tmp) / "bad.txt"
            bad_utf8.write_bytes(b"1G\t/home/\xff\xfe\n")
            code_u, _, err_u = _run_cli(["--enable", "--du", str(bad_utf8)])
            self.assertEqual(code_u, 2)
            self.assertIn("utf-8", err_u.lower())

    def test_bidi_control_and_markdown_injection_sanitized(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            du_path = Path(tmp) / "du.txt"
            du_path.write_text(
                "2G\t/home/user/\u202eevil|`[click](https://bad.example)<script>\x1b[31m\n",
                encoding="utf-8",
            )
            code, out, err = _run_cli(["--enable", "--du", str(du_path)])
            self.assertEqual(code, 0, msg=err)
            self.assertNotIn("\u202e", out)
            self.assertNotIn("\x1b", out)
            self.assertNotIn("<script>", out)
            self.assertIn("&lt;script&gt;", out)
            self.assertIn("\\|", out)
            self.assertIn("\\[click\\]", out)


if __name__ == "__main__":
    unittest.main()
