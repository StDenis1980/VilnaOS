#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/check_bidi_sources.py (Trojan Source, invisible chars, homoglyphs).

All BiDi, invisible, and homoglyph payloads are constructed dynamically via
codepoint escapes or ``chr()`` so this test file contains zero raw deceptive
Unicode characters.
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

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import check_bidi_sources as cbs  # noqa: E402

FORBIDDEN_NETWORK_MODULES = frozenset(
    {
        "socket",
        "ssl",
        "http",
        "urllib",
        "ftplib",
        "smtplib",
        "poplib",
        "imaplib",
        "telnetlib",
        "xmlrpc",
        "requests",
        "httpx",
        "aiohttp",
    }
)


def _run_cli(
    argv: list[str],
    env: dict[str, str] | None = None,
) -> tuple[int, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = cbs.main(argv, env={} if env is None else env)
    return rc, out.getvalue(), err.getvalue()


class TestFeatureFlagAndExitCodes(unittest.TestCase):
    def test_disabled_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dirty = Path(tmp) / "evil.py"
            dirty.write_text("x = '" + chr(0x202E) + "'\n", encoding="utf-8")
            rc, out, err = _run_cli([str(tmp)], env={})
            self.assertEqual(rc, cbs.EXIT_OK)
            self.assertIn("disabled by default", out)
            self.assertEqual(err, "")

    def test_env_flag_truthy_and_falsy(self) -> None:
        for val in ("1", "true", "TRUE", "yes", "on"):
            self.assertTrue(cbs.is_enabled(env={cbs.ENV_FLAG: val}))
        for val in ("", "0", "false", "no", "off"):
            self.assertFalse(cbs.is_enabled(env={cbs.ENV_FLAG: val}))
        self.assertTrue(cbs.is_enabled(env={}, cli_enable=True))

    def test_cli_exit_codes_0_1_2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            clean = Path(tmp) / "clean.py"
            clean.write_text("x = 1\n", encoding="utf-8")

            rc0, _, _ = _run_cli(["--enable", str(clean)])
            self.assertEqual(rc0, cbs.EXIT_OK)

            dirty = Path(tmp) / "dirty.py"
            dirty.write_text("x = '" + chr(0x202E) + "'\n", encoding="utf-8")
            rc1, _, _ = _run_cli(["--enable", str(dirty)])
            self.assertEqual(rc1, cbs.EXIT_FINDINGS)

            rc_missing, _, err_missing = _run_cli(["--enable", str(Path(tmp) / "nope.py")])
            self.assertEqual(rc_missing, cbs.EXIT_USAGE)
            self.assertIn("does not exist", err_missing)

            rc_bad_arg, _, _ = _run_cli(["--enable", "--max-file-bytes", "0", str(clean)])
            self.assertEqual(rc_bad_arg, cbs.EXIT_USAGE)

            rc_help, out_help, _ = _run_cli(["--help"])
            self.assertEqual(rc_help, cbs.EXIT_OK)
            self.assertIn("check_bidi_sources.py", out_help)


class TestBidiAndInvisibleDetection(unittest.TestCase):
    def test_all_bidi_overrides_detected(self) -> None:
        for cp in sorted(cbs.BIDI_OVERRIDE_CODEPOINTS):
            with self.subTest(cp=f"U+{cp:04X}"):
                findings, allowlisted, _ = cbs.scan_text(
                    f"a = 'x{chr(cp)}y'\n", "src/app.py", rules=()
                )
                self.assertEqual(len(allowlisted), 0)
                self.assertEqual(len(findings), 1)
                self.assertEqual(findings[0].category, cbs.CATEGORY_BIDI_OVERRIDE)
                self.assertEqual(findings[0].codepoint, f"U+{cp:04X}")
                self.assertEqual(findings[0].line, 1)
                self.assertEqual(findings[0].column, 7)

    def test_all_bidi_isolates_detected(self) -> None:
        for cp in sorted(cbs.BIDI_ISOLATE_CODEPOINTS):
            with self.subTest(cp=f"U+{cp:04X}"):
                findings, _, _ = cbs.scan_text(f"val = '{chr(cp)}'\n", "src/app.py", rules=())
                self.assertEqual(len(findings), 1)
                self.assertEqual(findings[0].category, cbs.CATEGORY_BIDI_ISOLATE)
                self.assertEqual(findings[0].codepoint, f"U+{cp:04X}")

    def test_all_bidi_marks_detected(self) -> None:
        for cp in sorted(cbs.BIDI_MARK_CODEPOINTS):
            with self.subTest(cp=f"U+{cp:04X}"):
                findings, _, _ = cbs.scan_text(f"val = '{chr(cp)}'\n", "src/app.py", rules=())
                self.assertEqual(len(findings), 1)
                self.assertEqual(findings[0].category, cbs.CATEGORY_BIDI_MARK)
                self.assertEqual(findings[0].codepoint, f"U+{cp:04X}")

    def test_invisible_chars_and_unicode_tags(self) -> None:
        samples = [
            0x200B,
            0x200C,
            0x200D,
            0x2060,
            0x00AD,
            0x034F,
            0x180E,
            0x2061,
            0x2064,
            0x115F,
            0x3164,
            0xFFA0,
            0x2028,
            0x2029,
            0xE0001,
            0xE0041,
        ]
        for cp in samples:
            with self.subTest(cp=f"U+{cp:04X}"):
                findings, _, _ = cbs.scan_text(f"x = 'a{chr(cp)}b'\n", "src/mod.py", rules=())
                self.assertEqual(len(findings), 1)
                self.assertEqual(findings[0].category, cbs.CATEGORY_INVISIBLE)
                self.assertEqual(findings[0].codepoint, f"U+{cp:04X}")

    def test_leading_bom_allowed_but_midfile_bom_flagged(self) -> None:
        leading_only = chr(0xFEFF) + "x = 1\n"
        f_lead, _, _ = cbs.scan_text(leading_only, "src/ok.py", rules=())
        self.assertEqual(f_lead, [])

        midfile = "x = 1\ny = '" + chr(0xFEFF) + "'\n"
        f_mid, _, _ = cbs.scan_text(midfile, "src/bad.py", rules=())
        self.assertEqual(len(f_mid), 1)
        self.assertEqual(f_mid[0].category, cbs.CATEGORY_INVISIBLE)
        self.assertEqual(f_mid[0].codepoint, "U+FEFF")
        self.assertEqual(f_mid[0].line, 2)


class TestIdentifierHomoglyphs(unittest.TestCase):
    def test_python_mixed_script_and_pure_confusable_detected(self) -> None:
        mixed_ident = "p" + chr(0x0430) + "ssword"  # Latin + Cyrillic "a"
        pure_cyrillic_a = chr(0x0430) + chr(0x0441)  # Cyrillic "ac" spoofing ASCII "ac"
        greek_mixed = chr(0x03B1) + "dmin"  # Greek alpha + Latin "dmin"
        src = (
            "# Ukrainian comment: \u043f\u0440\u0438\u0432\u0456\u0442\n"
            f"label = 'p{chr(0x0430)}ssword'\n"
            f"{mixed_ident} = 1\n"
            f"{pure_cyrillic_a} = 2\n"
            f"{greek_mixed} = 3\n"
        )
        findings, _, _ = cbs.scan_text(src, "src/auth.py", rules=())
        homoglyphs = [f for f in findings if f.category == cbs.CATEGORY_HOMOGLYPH]
        self.assertEqual(len(homoglyphs), 3)
        self.assertEqual([f.line for f in homoglyphs], [3, 4, 5])
        self.assertIn("mixed-script", homoglyphs[0].detail)
        self.assertIn("spoofing ASCII 'ac'", homoglyphs[1].detail)
        self.assertIn("GREEK+LATIN", homoglyphs[2].detail)

    def test_clike_and_shell_comments_and_strings_ignored(self) -> None:
        mixed = "is_" + chr(0x0430) + "dmin"
        rust_src = (
            f"// comment with {mixed}\n"
            f"/* block comment\n   {mixed} */\n"
            f'let msg = "{mixed}";\n'
            f"let {mixed} = true;\n"
        )
        f_rs, _, _ = cbs.scan_text(rust_src, "src/lib.rs", rules=())
        self.assertEqual(len(f_rs), 1)
        self.assertEqual(f_rs[0].line, 5)
        self.assertEqual(f_rs[0].category, cbs.CATEGORY_HOMOGLYPH)

        sh_src = f"# comment {mixed}\necho '{mixed}'\n{mixed}=1\n"
        f_sh, _, _ = cbs.scan_text(sh_src, "scripts/run.sh", rules=())
        self.assertEqual(len(f_sh), 1)
        self.assertEqual(f_sh[0].line, 3)

    def test_non_code_markdown_does_not_flag_identifiers(self) -> None:
        md = "Text with p" + chr(0x0430) + "ssword example.\n"
        findings, _, _ = cbs.scan_text(md, "docs/guide.md", rules=())
        self.assertEqual(findings, [])


class TestAllowlist(unittest.TestCase):
    def test_translations_allow_marks_but_not_overrides(self) -> None:
        po_ok = f'msgstr "Hello {chr(0x200F)} world {chr(0x200D)}"\n'
        f_ok, allow_ok, _ = cbs.scan_text(po_ok, "gloxi/po/ar.po")
        self.assertEqual(f_ok, [])
        self.assertEqual(len(allow_ok), 2)
        self.assertEqual(allow_ok[0].allowlist_rule, "translations-bidi-marks")

        po_bad = f'msgstr "Evil {chr(0x202E)} override"\n'
        f_bad, allow_bad, _ = cbs.scan_text(po_bad, "gloxi/po/ar.po")
        self.assertEqual(len(f_bad), 1)
        self.assertEqual(f_bad[0].category, cbs.CATEGORY_BIDI_OVERRIDE)
        self.assertEqual(allow_bad, [])

    def test_hostile_corpora_allowlisted_by_default_and_flagged_without_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "pkg" / "tests" / "test_hostile_input.py"
            p.parent.mkdir(parents=True)
            p.write_text("payload = '" + chr(0x202E) + "'\n", encoding="utf-8")

            rc_default, out_default, _ = _run_cli(["--enable", "--show-allowlisted", str(tmp)])
            self.assertEqual(rc_default, cbs.EXIT_OK)
            self.assertIn("allowlisted(hostile-corpora)", out_default)

            rc_strict, out_strict, _ = _run_cli(["--enable", "--no-default-allowlist", str(tmp)])
            self.assertEqual(rc_strict, cbs.EXIT_FINDINGS)
            self.assertIn("U+202E", out_strict)

    def test_custom_allowlist_toml_valid_and_invalid(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "custom.py"
            target.write_text("x = '" + chr(0x200B) + "'\n", encoding="utf-8")
            allow = Path(tmp) / "allow.toml"
            allow.write_text(
                "[[rules]]\n"
                'name = "allow-custom-zwsp"\n'
                'patterns = ["custom.py"]\n'
                'categories = ["invisible_char"]\n'
                'codepoints = ["U+200B"]\n'
                'reason = "intentional fixture"\n',
                encoding="utf-8",
            )
            rc, _, _ = _run_cli(["--enable", "--allowlist", str(allow), str(tmp)])
            self.assertEqual(rc, cbs.EXIT_OK)

            bad_allow = Path(tmp) / "bad.toml"
            bad_allow.write_text(
                '[[rules]]\nname = "bad"\npatterns = ["*.py"]\ncategories = ["bogus"]\n',
                encoding="utf-8",
            )
            rc_bad, _, err_bad = _run_cli(["--enable", "--allowlist", str(bad_allow), str(tmp)])
            self.assertEqual(rc_bad, cbs.EXIT_USAGE)
            self.assertIn("invalid 'categories'", err_bad)


class TestOutputSanitizationAndFormats(unittest.TestCase):
    def test_no_raw_bidi_invisible_or_ansi_in_any_format(self) -> None:
        raw_rlo = chr(0x202E)
        raw_zwsp = chr(0x200B)
        raw_tag = chr(0xE0041)
        raw_esc = chr(0x1B)
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "bad.py"
            p.write_text(
                f"s = '{raw_rlo}|{raw_zwsp}|{raw_tag}|{raw_esc}[31m'\n",
                encoding="utf-8",
            )
            for fmt in ("text", "markdown", "json"):
                with self.subTest(fmt=fmt):
                    rc, out, _ = _run_cli(["--enable", "--format", fmt, str(tmp)])
                    self.assertEqual(rc, cbs.EXIT_FINDINGS)
                    for forbidden in (raw_rlo, raw_zwsp, raw_tag, raw_esc):
                        self.assertNotIn(forbidden, out)
                    self.assertIn("u202e", out.lower())
                    if fmt == "json":
                        parsed = json.loads(out)
                        self.assertEqual(parsed["findings_count"], 3)
                    elif fmt == "markdown":
                        self.assertIn("# BiDi, Invisible Character & Homoglyph Audit", out)
                        self.assertIn("\\|", out)


class TestHostileFilesystemAndLimits(unittest.TestCase):
    def test_binary_and_non_utf8_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "bin.dat").write_bytes(b"ELF\x00\x01\x02" + b"A" * 32)
            (Path(tmp) / "latin1.txt").write_bytes(b"\xff\xfe\xfd\x80")
            (Path(tmp) / "ok.txt").write_text("clean\n", encoding="utf-8")

            report = cbs.scan_paths([Path(tmp)], rules=())
            self.assertEqual(report.files_scanned, 1)
            reasons = {s.path: s.reason for s in report.skipped}
            self.assertEqual(reasons["bin.dat"], "binary")
            self.assertEqual(reasons["latin1.txt"], "non_utf8")

    def test_symlink_fifo_oversized_depth_and_limits(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            real = root / "real.txt"
            real.write_text("hello\n", encoding="utf-8")
            (root / "link.txt").symlink_to(real)

            fifo = root / "pipe.fifo"
            os.mkfifo(fifo)

            big = root / "big.txt"
            big.write_text("A" * 500, encoding="utf-8")

            deep = root / "d1" / "d2" / "d3"
            deep.mkdir(parents=True)
            (deep / "leaf.txt").write_text("x = '" + chr(0x202E) + "'\n", encoding="utf-8")

            limits = cbs.ScanLimits(max_file_bytes=200, max_depth=2, max_files=100)
            report = cbs.scan_paths([root], rules=(), limits=limits)
            reasons = {s.path: s.reason for s in report.skipped}
            self.assertEqual(reasons.get("link.txt"), "symlink")
            self.assertEqual(reasons.get("pipe.fifo"), "not_regular_file")
            self.assertTrue(reasons.get("big.txt", "").startswith("oversized:"))
            self.assertTrue(any(r.startswith("max_depth_exceeded:") for r in reasons.values()))
            self.assertEqual(report.findings, [])

    def test_max_findings_truncates(self) -> None:
        text = (chr(0x202E) + "\n") * 10
        findings, _, truncated = cbs.scan_text(text, "many.py", rules=(), max_findings=3)
        self.assertEqual(len(findings), 3)
        self.assertTrue(truncated)


class TestOfflineAndSelfHygiene(unittest.TestCase):
    def test_ast_offline_stdlib_only(self) -> None:
        src_path = TOOLS_DIR / "check_bidi_sources.py"
        tree = ast.parse(src_path.read_text(encoding="utf-8"))
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])

        self.assertEqual(imported & FORBIDDEN_NETWORK_MODULES, set())
        self.assertTrue(imported.issubset(sys.stdlib_module_names))

    def test_self_hygiene_zero_findings(self) -> None:
        targets = [
            TOOLS_DIR / "check_bidi_sources.py",
            Path(__file__).resolve(),
        ]
        report = cbs.scan_paths(targets, root=TOOLS_DIR, rules=())
        self.assertEqual(report.files_scanned, 2)
        self.assertEqual(report.findings, [])


if __name__ == "__main__":
    unittest.main()
