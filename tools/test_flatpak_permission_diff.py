#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/flatpak_permission_diff.py (D232).

Covers:
* feature flag off-by-default (VILNA_FLATPAK_PERM_DIFF=1 and --enable) and --help;
* YAML, JSON, metadata/overrides, and plain finish-args parsing across revision directories
  and single-file comparisons;
* diff engine: added, escalated, changed, narrowed, removed permissions across all categories
  (share, socket, device, allow, filesystem, session-bus, system-bus, persist, env, unexplained,
  look-closer);
* risk levels and plain-language explanations in en, uk, and es;
* TOML exceptions file: approval, canonicalization, expiry (--today), partial coverage, and
  strict schema validation;
* Markdown and JSON report rendering, BiDi/control/Markdown sanitization;
* hostile inputs: symlinks, FIFOs, oversized files, deep nesting, duplicate app IDs, NUL/BOM,
  invalid UTF-8, corrupt manifests, and AST offline check.

All test data is fictional and created in temporary directories. No network, no flatpak binary,
and no root privileges are used.

Run: python3 tools/test_flatpak_permission_diff.py
"""

from __future__ import annotations

import ast
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent
sys.path.insert(0, str(TOOLS))

import flatpak_permission_diff as fpd  # noqa: E402

ON = {fpd.ENV_FLAG: "1"}


def _yaml_manifest(app_id: str, args: list[str]) -> str:
    body = "".join(f"  - {arg}\n" for arg in args)
    if not body:
        return f"id: {app_id}\nfinish-args: []\nmodules: []\n"
    return f"id: {app_id}\nfinish-args:\n{body}modules: []\n"


def _json_manifest(app_id: str, args: list[str]) -> str:
    return json.dumps({"app-id": app_id, "finish-args": args, "modules": []}, indent=2) + "\n"


def _metadata_file(app_id: str, *, shared: str = "", sockets: str = "", fs: str = "") -> str:
    lines = ["[Application]", f"name={app_id}", "", "[Context]"]
    if shared:
        lines.append(f"shared={shared};")
    if sockets:
        lines.append(f"sockets={sockets};")
    if fs:
        lines.append(f"filesystems={fs};")
    return "\n".join(lines) + "\n"


def _run_cli(argv: list[str], env: dict[str, str] | None = None) -> tuple[int, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = fpd.main(argv, env={} if env is None else env)
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 2
    return code, out.getvalue(), err.getvalue()


class TestCliAndFlag(unittest.TestCase):
    def test_switched_off_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            b = Path(tmp) / "before"
            a = Path(tmp) / "after"
            b.mkdir()
            a.mkdir()
            code, out, err = _run_cli([str(b), str(a)], env={})
            self.assertEqual(code, 2)
            self.assertEqual(out, "")
            self.assertIn(fpd.ENV_FLAG, err)

    def test_help_works_when_switched_off(self) -> None:
        code, out, err = _run_cli(["--help"], env={})
        self.assertEqual(code, 0)
        self.assertIn("flatpak_permission_diff.py", out)
        self.assertEqual(err, "")

    def test_env_flag_and_enable_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            b = Path(tmp) / "before"
            a = Path(tmp) / "after"
            b.mkdir()
            a.mkdir()
            for val in ("1", "true", "YES", "on"):
                code, out, _ = _run_cli([str(b), str(a)], env={fpd.ENV_FLAG: val})
                self.assertEqual(code, 0)
                self.assertIn("PASS", out)
            code, out, _ = _run_cli([str(b), str(a), "--enable"], env={})
            self.assertEqual(code, 0)
            self.assertIn("PASS", out)

    def test_invalid_today_returns_2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            b = Path(tmp) / "before"
            a = Path(tmp) / "after"
            b.mkdir()
            a.mkdir()
            for bad in ("2026-13-01", "not-a-date", "2026/12/23"):
                code, _, err = _run_cli([str(b), str(a), "--enable", "--today", bad])
                self.assertEqual(code, 2)
                self.assertIn("--today", err)

    def test_dir_vs_file_mismatch_returns_2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / "dir"
            f = Path(tmp) / "app.yml"
            d.mkdir()
            f.write_text(_yaml_manifest("org.example.One", []), encoding="utf-8")
            code, _, err = _run_cli([str(d), str(f)], env=ON)
            self.assertEqual(code, 2)
            self.assertIn("both be directories", err)


class TestDiffEngineAndRisk(unittest.TestCase):
    def test_identical_revisions_pass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            b = Path(tmp) / "before"
            a = Path(tmp) / "after"
            b.mkdir()
            a.mkdir()
            content = _yaml_manifest("org.example.NotePad", ["--socket=wayland", "--device=dri"])
            (b / "notepad.yml").write_text(content, encoding="utf-8")
            (a / "notepad.yml").write_text(content, encoding="utf-8")
            code, out, err = _run_cli([str(b), str(a)], env=ON)
            self.assertEqual(code, 0)
            self.assertEqual(err, "")
            self.assertIn("No permission changes detected.", out)

    def test_tightenings_and_removals_exit_0(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            b = Path(tmp) / "before"
            a = Path(tmp) / "after"
            b.mkdir()
            a.mkdir()
            (b / "app.yml").write_text(
                _yaml_manifest(
                    "org.example.Reader",
                    [
                        "--share=network",
                        "--filesystem=home",
                        "--own-name=org.example.Reader.Svc",
                        "--socket=x11",
                    ],
                ),
                encoding="utf-8",
            )
            (a / "app.yml").write_text(
                _yaml_manifest(
                    "org.example.Reader",
                    [
                        "--filesystem=home:ro",
                        "--talk-name=org.example.Reader.Svc",
                    ],
                ),
                encoding="utf-8",
            )
            code, out, _ = _run_cli([str(b), str(a), "--json"], env=ON)
            self.assertEqual(code, 0)
            data = json.loads(out)
            self.assertEqual(data["result"], "pass")
            self.assertEqual(data["summary"]["expansions_total"], 0)
            self.assertEqual(data["summary"]["tightenings"], 4)
            kinds = {c["permission"]: c["kind"] for c in data["apps"][0]["changes"]}
            self.assertEqual(kinds["--share=network"], "removed")
            self.assertEqual(kinds["--socket=x11"], "removed")
            self.assertEqual(kinds["--filesystem=home:ro"], "narrowed")
            self.assertEqual(kinds["--talk-name=org.example.Reader.Svc"], "narrowed")

    def test_high_risk_expansions_exit_1_with_plain_language(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            b = Path(tmp) / "before"
            a = Path(tmp) / "after"
            b.mkdir()
            a.mkdir()
            (b / "app.yml").write_text(
                _yaml_manifest("org.example.Sketch", ["--socket=wayland", "--device=dri"]),
                encoding="utf-8",
            )
            (a / "app.yml").write_text(
                _yaml_manifest(
                    "org.example.Sketch",
                    [
                        "--socket=wayland",
                        "--device=all",
                        "--filesystem=host",
                        "--talk-name=org.freedesktop.Flatpak",
                        "--socket=session-bus",
                        "--share=network",
                    ],
                ),
                encoding="utf-8",
            )
            code, out, _ = _run_cli([str(b), str(a), "--json"], env=ON)
            self.assertEqual(code, 1)
            data = json.loads(out)
            self.assertEqual(data["result"], "fail")
            by_perm = {c["permission"]: c for c in data["apps"][0]["changes"]}
            self.assertEqual(by_perm["--filesystem=host"]["risk_level"], 3)
            self.assertEqual(by_perm["--device=all"]["risk_level"], 3)
            self.assertEqual(by_perm["--talk-name=org.freedesktop.Flatpak"]["risk_level"], 3)
            self.assertEqual(by_perm["--socket=session-bus"]["risk_level"], 3)
            self.assertEqual(by_perm["--share=network"]["risk_level"], 1)
            self.assertTrue(all(c["plain_text"] for c in by_perm.values()))

    def test_filesystem_and_dbus_escalations(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            b = Path(tmp) / "before"
            a = Path(tmp) / "after"
            b.mkdir()
            a.mkdir()
            (b / "app.yml").write_text(
                _yaml_manifest(
                    "org.example.Sync",
                    [
                        "--filesystem=xdg-documents:ro",
                        "--talk-name=org.example.Helper",
                        "--system-talk-name=org.example.Daemon",
                    ],
                ),
                encoding="utf-8",
            )
            (a / "app.yml").write_text(
                _yaml_manifest(
                    "org.example.Sync",
                    [
                        "--filesystem=xdg-documents",
                        "--own-name=org.example.Helper",
                        "--system-own-name=org.example.Daemon",
                    ],
                ),
                encoding="utf-8",
            )
            code, out, _ = _run_cli([str(b), str(a), "--json"], env=ON)
            self.assertEqual(code, 1)
            data = json.loads(out)
            changes = {c["permission"]: c for c in data["apps"][0]["changes"]}
            self.assertEqual(changes["--filesystem=xdg-documents"]["kind"], "escalated")
            self.assertEqual(
                changes["--filesystem=xdg-documents"]["before"],
                "--filesystem=xdg-documents:ro",
            )
            self.assertEqual(changes["--own-name=org.example.Helper"]["kind"], "escalated")
            self.assertEqual(changes["--system-own-name=org.example.Daemon"]["kind"], "escalated")

    def test_sensitive_env_and_unexplained_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            b = Path(tmp) / "before"
            a = Path(tmp) / "after"
            b.mkdir()
            a.mkdir()
            (b / "app.yml").write_text(
                _yaml_manifest("org.example.Tool", ["--env=APP_MODE=safe"]),
                encoding="utf-8",
            )
            (a / "app.yml").write_text(
                _yaml_manifest(
                    "org.example.Tool",
                    [
                        "--env=APP_MODE=fast",
                        "--env=LD_PRELOAD=/tmp/lib.so",
                        "--persist=.tool",
                        "--allow=devel",
                        "--unknown-future-flag=yes",
                    ],
                ),
                encoding="utf-8",
            )
            code, out, _ = _run_cli([str(b), str(a), "--json"], env=ON)
            self.assertEqual(code, 1)
            data = json.loads(out)
            by_perm = {c["permission"]: c for c in data["apps"][0]["changes"]}
            self.assertEqual(by_perm["--env=APP_MODE"]["kind"], "changed")
            self.assertTrue(by_perm["--env=APP_MODE"]["is_expansion"])
            self.assertEqual(by_perm["--env=LD_PRELOAD"]["risk_level"], 3)
            self.assertIn("--persist=.tool", by_perm)
            self.assertIn("--allow=devel", by_perm)
            self.assertIn("unexplained:--unknown-future-flag=yes", by_perm)

    def test_mixed_formats_and_app_rename_matching(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            b = Path(tmp) / "before"
            a = Path(tmp) / "after"
            b.mkdir()
            a.mkdir()
            (b / "old_name.json").write_text(
                _json_manifest("org.example.Calc", ["--socket=wayland"]),
                encoding="utf-8",
            )
            (a / "new_name.yml").write_text(
                _yaml_manifest("org.example.Calc", ["--socket=wayland", "--share=network"]),
                encoding="utf-8",
            )
            (b / "meta_app").mkdir()
            (a / "meta_app").mkdir()
            (b / "meta_app" / "metadata").write_text(
                _metadata_file("org.example.Meta", sockets="wayland"),
                encoding="utf-8",
            )
            (a / "meta_app" / "metadata").write_text(
                _metadata_file("org.example.Meta", sockets="wayland", fs="xdg-music:ro"),
                encoding="utf-8",
            )
            code, out, _ = _run_cli([str(b), str(a), "--json"], env=ON)
            self.assertEqual(code, 1)
            data = json.loads(out)
            apps = {app["app_id"]: app for app in data["apps"]}
            self.assertEqual(apps["org.example.Calc"]["status"], "changed")
            self.assertEqual(apps["org.example.Meta"]["status"], "changed")
            self.assertEqual(
                apps["org.example.Calc"]["changes"][0]["permission"], "--share=network"
            )
            self.assertEqual(
                apps["org.example.Meta"]["changes"][0]["permission"], "--filesystem=xdg-music:ro"
            )

    def test_added_and_removed_apps(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            b = Path(tmp) / "before"
            a = Path(tmp) / "after"
            b.mkdir()
            a.mkdir()
            (b / "old.yml").write_text(
                _yaml_manifest("org.example.Old", ["--share=network"]), encoding="utf-8"
            )
            (a / "clean.yml").write_text(_yaml_manifest("org.example.Clean", []), encoding="utf-8")
            code, out, _ = _run_cli([str(b), str(a), "--json"], env=ON)
            self.assertEqual(code, 0)
            data = json.loads(out)
            apps = {app["app_id"]: app for app in data["apps"]}
            self.assertEqual(apps["org.example.Old"]["status"], "removed")
            self.assertEqual(apps["org.example.Clean"]["status"], "added")

            (a / "noisy.yml").write_text(
                _yaml_manifest("org.example.Noisy", ["--filesystem=home"]), encoding="utf-8"
            )
            code2, _, _ = _run_cli([str(b), str(a)], env=ON)
            self.assertEqual(code2, 1)

    def test_single_file_comparison_and_repo_gloxi_manifest(self) -> None:
        gloxi_manifest = ROOT / "gloxi" / "flatpak" / "io.github.stdenis1980.Gloxi.yml"
        self.assertTrue(gloxi_manifest.is_file())
        code, out, _ = _run_cli([str(gloxi_manifest), str(gloxi_manifest)], env=ON)
        self.assertEqual(code, 0)
        self.assertIn("No permission changes detected.", out)

        with tempfile.TemporaryDirectory() as tmp:
            modified = Path(tmp) / "Gloxi.yml"
            text = gloxi_manifest.read_text(encoding="utf-8").replace(
                "  - --share=network\n",
                "  - --share=network\n  - --filesystem=home\n",
                1,
            )
            modified.write_text(text, encoding="utf-8")
            code2, out2, _ = _run_cli([str(gloxi_manifest), str(modified), "--lang", "uk"], env=ON)
            self.assertEqual(code2, 1)
            self.assertIn("# Звіт порівняння прав Flatpak", out2)
            self.assertIn("--filesystem=home", out2)
            self.assertIn("Увага", out2)


class TestExceptionsFile(unittest.TestCase):
    def test_exceptions_approve_and_canonicalize(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            b = Path(tmp) / "before"
            a = Path(tmp) / "after"
            b.mkdir()
            a.mkdir()
            (b / "app.yml").write_text(_yaml_manifest("org.example.Docs", []), encoding="utf-8")
            (a / "app.yml").write_text(
                _yaml_manifest(
                    "org.example.Docs",
                    ["--filesystem=home", "--env=DOCS_LANG=uk", "--share=network"],
                ),
                encoding="utf-8",
            )
            exc = Path(tmp) / "exceptions.toml"
            exc.write_text(
                """version = 1

[[exception]]
app = "org.example.Docs"
permission = "--filesystem=home:rw"
reason = "Approved for legacy migration"
ticket = "issue #901"

[[exception]]
app = "org.example.Docs"
permission = "--env=DOCS_LANG=en"
reason = "Locale default"

[[exception]]
app = "org.example.Docs"
permission = "--share=network"
reason = "Cloud sync"
expires = "2027-01-15"
""",
                encoding="utf-8",
            )
            code, out, _ = _run_cli(
                [str(b), str(a), "--exceptions", str(exc), "--today", "2026-12-23"],
                env=ON,
            )
            self.assertEqual(code, 0)
            self.assertIn("PASS", out)
            self.assertIn("excepted: Approved for legacy migration (issue #901)", out)

            code_exp, out_exp, _ = _run_cli(
                [str(b), str(a), "--exceptions", str(exc), "--today", "2027-02-01"],
                env=ON,
            )
            self.assertEqual(code_exp, 1)
            self.assertIn("exception expired 2027-01-15", out_exp)

    def test_partial_exceptions_still_exit_1(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            b = Path(tmp) / "before"
            a = Path(tmp) / "after"
            b.mkdir()
            a.mkdir()
            (b / "app.yml").write_text(_yaml_manifest("org.example.Mail", []), encoding="utf-8")
            (a / "app.yml").write_text(
                _yaml_manifest("org.example.Mail", ["--share=network", "--device=all"]),
                encoding="utf-8",
            )
            exc = Path(tmp) / "exceptions.toml"
            exc.write_text(
                """version = 1

[[exception]]
app = "org.example.Mail"
permission = "--share=network"
reason = "Mail needs network"
""",
                encoding="utf-8",
            )
            code, out, _ = _run_cli([str(b), str(a), "--allowlist", str(exc)], env=ON)
            self.assertEqual(code, 1)
            self.assertIn("unapproved: 1, excepted: 1", out)

    def test_invalid_exceptions_rejected_with_code_2(self) -> None:
        bad_files = [
            ("wrong version", "version = 2\n"),
            ("bool version", "version = true\n"),
            ("unknown top key", "version = 1\nextra = 1\n"),
            (
                "unknown entry key",
                'version = 1\n[[exception]]\napp = "org.example.A"\n'
                'permission = "--share=network"\nreason = "ok"\ntypo = "x"\n',
            ),
            (
                "empty reason",
                'version = 1\n[[exception]]\napp = "org.example.A"\n'
                'permission = "--share=network"\nreason = "   "\n',
            ),
            (
                "wildcard app",
                'version = 1\n[[exception]]\napp = "org.example.*"\n'
                'permission = "--share=network"\nreason = "nope"\n',
            ),
            (
                "duplicate entry",
                'version = 1\n[[exception]]\napp = "org.example.A"\n'
                'permission = "--filesystem=home"\nreason = "r1"\n'
                '[[exception]]\napp = "org.example.A"\n'
                'permission = "--filesystem=home:rw"\nreason = "r2"\n',
            ),
            (
                "bad permission syntax",
                'version = 1\n[[exception]]\napp = "org.example.A"\n'
                'permission = "network"\nreason = "r"\n',
            ),
            (
                "bad expires",
                'version = 1\n[[exception]]\napp = "org.example.A"\n'
                'permission = "--share=network"\nreason = "r"\nexpires = "tomorrow"\n',
            ),
            ("corrupt toml", "version = [unclosed\n"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            b = Path(tmp) / "before"
            a = Path(tmp) / "after"
            b.mkdir()
            a.mkdir()
            for label, content in bad_files:
                with self.subTest(case=label):
                    exc = Path(tmp) / "bad.toml"
                    exc.write_text(content, encoding="utf-8")
                    code, _, err = _run_cli([str(b), str(a), "--exceptions", str(exc)], env=ON)
                    self.assertEqual(code, 2, msg=f"{label}: {err}")


class TestMultilingualAndSanitization(unittest.TestCase):
    def test_languages_en_uk_es(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            b = Path(tmp) / "before"
            a = Path(tmp) / "after"
            b.mkdir()
            a.mkdir()
            (b / "app.yml").write_text(_yaml_manifest("org.example.Chat", []), encoding="utf-8")
            (a / "app.yml").write_text(
                _yaml_manifest("org.example.Chat", ["--share=network", "--env=LD_PRELOAD=/x"]),
                encoding="utf-8",
            )
            for lang, expected_title in (
                ("en", "# Flatpak Permission Diff Report"),
                ("uk", "# Звіт порівняння прав Flatpak"),
                ("es", "# Informe de cambios de permisos de Flatpak"),
            ):
                code, out, _ = _run_cli([str(b), str(a), "--lang", lang], env=ON)
                self.assertEqual(code, 1)
                self.assertIn(expected_title, out)

    def test_bidi_and_markdown_injection_sanitized(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            b = Path(tmp) / "before"
            a = Path(tmp) / "after"
            b.mkdir()
            a.mkdir()
            evil_id = "org.example.Evil\u202e|injected|\x60code\x60"
            (b / "app.yml").write_text(_yaml_manifest(evil_id, []), encoding="utf-8")
            (a / "app.yml").write_text(
                _yaml_manifest(evil_id, ["--share=network"]), encoding="utf-8"
            )
            exc = Path(tmp) / "exceptions.toml"
            exc.write_text(
                'version = 1\n[[exception]]\napp = "org.example.Evil|injected|\x60code\x60"\n'
                'permission = "--share=network"\n'
                'reason = "ok \u2066| pipe | \x60tick\x60"\n',
                encoding="utf-8",
            )
            code, out, _ = _run_cli([str(b), str(a), "--exceptions", str(exc)], env=ON)
            self.assertEqual(code, 0)
            self.assertNotIn("\u202e", out)
            self.assertNotIn("\u2066", out)
            self.assertIn("\\|", out)


class TestHostileInputsAndOffline(unittest.TestCase):
    def test_symlink_root_and_symlink_child_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            real_b = Path(tmp) / "real_b"
            real_a = Path(tmp) / "real_a"
            real_b.mkdir()
            real_a.mkdir()
            link_b = Path(tmp) / "link_b"
            os.symlink(real_b, link_b)
            code, _, err = _run_cli([str(link_b), str(real_a)], env=ON)
            self.assertEqual(code, 2)
            self.assertIn("symbolic link", err)

            target = Path(tmp) / "outside.yml"
            target.write_text(_yaml_manifest("org.example.Out", []), encoding="utf-8")
            os.symlink(target, real_a / "evil.yml")
            code2, _, err2 = _run_cli([str(real_b), str(real_a)], env=ON)
            self.assertEqual(code2, 2)
            self.assertIn("symbolic link", err2)

    def test_symlink_exceptions_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            b = Path(tmp) / "before"
            a = Path(tmp) / "after"
            b.mkdir()
            a.mkdir()
            real_exc = Path(tmp) / "real.toml"
            real_exc.write_text("version = 1\n", encoding="utf-8")
            link_exc = Path(tmp) / "link.toml"
            os.symlink(real_exc, link_exc)
            code, _, _ = _run_cli([str(b), str(a), "--exceptions", str(link_exc)], env=ON)
            self.assertEqual(code, 2)

    def test_fifo_rejected_without_hanging(self) -> None:
        if not hasattr(os, "mkfifo"):
            self.skipTest("mkfifo unavailable")
        with tempfile.TemporaryDirectory() as tmp:
            b = Path(tmp) / "before"
            a = Path(tmp) / "after"
            b.mkdir()
            a.mkdir()
            os.mkfifo(a / "pipe.yml")
            code, _, err = _run_cli([str(b), str(a)], env=ON)
            self.assertEqual(code, 2)
            self.assertIn("not a regular file", err)

    def test_oversized_file_and_deep_nesting_and_file_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            b = Path(tmp) / "before"
            a = Path(tmp) / "after"
            b.mkdir()
            a.mkdir()
            big = a / "big.yml"
            big.write_bytes(
                b"id: org.example.Big\nfinish-args: []\n" + b"#" * (fpd.MAX_FILE_BYTES + 10)
            )
            code, _, err = _run_cli([str(b), str(a)], env=ON)
            self.assertEqual(code, 2)
            self.assertIn("exceeds", err)
            big.unlink()

            deep = a
            for i in range(fpd.MAX_DEPTH + 2):
                deep = deep / f"d{i}"
                deep.mkdir()
            code2, _, err2 = _run_cli([str(b), str(a)], env=ON)
            self.assertEqual(code2, 2)
            self.assertIn("depth", err2)

        with tempfile.TemporaryDirectory() as tmp:
            b = Path(tmp) / "before"
            a = Path(tmp) / "after"
            b.mkdir()
            a.mkdir()
            for i in range(3):
                (a / f"app{i}.yml").write_text(
                    _yaml_manifest(f"org.example.App{i}", []), encoding="utf-8"
                )
            with mock.patch.object(fpd, "MAX_FILES", 2):
                code3, _, err3 = _run_cli([str(b), str(a)], env=ON)
            self.assertEqual(code3, 2)
            self.assertIn("more than 2", err3)

    def test_duplicate_app_id_and_corrupt_inputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            b = Path(tmp) / "before"
            a = Path(tmp) / "after"
            b.mkdir()
            a.mkdir()
            (a / "one.yml").write_text(_yaml_manifest("org.example.Dup", []), encoding="utf-8")
            (a / "two.yml").write_text(_yaml_manifest("org.example.Dup", []), encoding="utf-8")
            code, _, err = _run_cli([str(b), str(a)], env=ON)
            self.assertEqual(code, 2)
            self.assertIn("duplicate app ID", err)

        for name, payload in (
            ("nul.yml", b"id: org.example.X\nfinish-args:\n  - --share=net\x00work\n"),
            ("bom.yml", b"\xef\xbb\xbfid: org.example.X\nfinish-args: []\n"),
            ("badutf8.yml", b"id: org.example.X\nfinish-args:\n  - --share=\xff\n"),
            ("corrupt.json", b'{"id": "org.example.X", "finish-args": ['),
        ):
            with self.subTest(case=name), tempfile.TemporaryDirectory() as tmp:
                b = Path(tmp) / "before"
                a = Path(tmp) / "after"
                b.mkdir()
                a.mkdir()
                (a / name).write_bytes(payload)
                code, _, _ = _run_cli([str(b), str(a)], env=ON)
                self.assertEqual(code, 2)

    def test_ast_strictly_offline_no_network_or_subprocess(self) -> None:
        forbidden = {
            "urllib",
            "http",
            "socket",
            "subprocess",
            "httpx",
            "requests",
            "ssl",
            "ftplib",
            "shutil",
        }
        tree = ast.parse((TOOLS / "flatpak_permission_diff.py").read_text(encoding="utf-8"))
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        self.assertEqual(imported & forbidden, set())


if __name__ == "__main__":
    unittest.main()
