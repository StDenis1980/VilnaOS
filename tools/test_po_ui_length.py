#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit and hostile tests for tools/po_ui_length.py (D234)."""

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

sys.path.insert(0, str(Path(__file__).resolve().parent))
import po_ui_length as pul  # noqa: E402

HEADER = 'msgid ""\nmsgstr ""\n"Content-Type: text/plain; charset=UTF-8\\n"\n"Language: uk\\n"\n\n'

FORBIDDEN_IMPORTS = frozenset(
    {
        "socket",
        "urllib",
        "http",
        "httpx",
        "requests",
        "subprocess",
        "ssl",
        "ftplib",
        "smtplib",
        "asyncio",
    }
)


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _run_cli(
    argv: list[str],
    *,
    env: dict[str, str] | None = None,
) -> tuple[int, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = pul.main(argv, env={} if env is None else env)
    return code, out.getvalue(), err.getvalue()


class TestOfflineAndAst(unittest.TestCase):
    def test_no_network_or_subprocess_imports(self) -> None:
        source = (Path(__file__).resolve().parent / "po_ui_length.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        self.assertEqual(imported & FORBIDDEN_IMPORTS, set())
        self.assertTrue(imported.issubset(sys.stdlib_module_names))


class TestPoParser(unittest.TestCase):
    def test_multiline_context_escapes_plurals_and_obsolete(self) -> None:
        po = (
            HEADER
            + "#: src/ui/menu.py:12\n"
            + 'msgctxt "menu"\n'
            + 'msgid ""\n'
            + '"Line 1\\n"\n'
            + '"Line 2 \\t \\"q\\" \\\\ \\x41 \\102"\n'
            + 'msgstr ""\n'
            + '"Рядок 1\\n"\n'
            + '"Рядок 2 \\t \\"ц\\" \\\\ A B"\n\n'
            + 'msgid "{n} file"\n'
            + 'msgid_plural "{n} files"\n'
            + 'msgstr[0] "{n} файл"\n'
            + 'msgstr[1] "{n} файли"\n\n'
            + '#~ msgid "Old"\n'
            + '#~ msgstr "Старе"\n'
        )
        cat = pul.parse_po(po)
        self.assertEqual(cat.header_language, "uk")
        self.assertEqual(cat.obsolete_count, 1)
        self.assertEqual(len(cat.entries), 3)
        e1 = cat.entries[1]
        self.assertEqual(e1.msgctxt, "menu")
        self.assertEqual(e1.references, ("src/ui/menu.py:12",))
        self.assertEqual(e1.msgid, 'Line 1\nLine 2 \t "q" \\ A B')
        self.assertEqual(e1.msgstr[0], 'Рядок 1\nРядок 2 \t "ц" \\ A B')
        e2 = cat.entries[2]
        self.assertEqual(e2.msgid_plural, "{n} files")
        self.assertEqual(e2.msgstr[1], "{n} файли")

    def test_parser_rejects_malformed_directives(self) -> None:
        bad_cases = [
            'msgstr "orphan"\n',
            'msgid_plural "orphan"\n',
            'msgstr[0] "orphan"\n',
            '"orphan continuation"\n',
            'unknown_directive "x"\n',
            "msgid unquoted\n",
        ]
        for bad in bad_cases:
            with self.subTest(bad=bad), self.assertRaises(pul.InputError):
                pul.parse_po(bad)

    def test_parser_line_length_and_entry_limits(self) -> None:
        with mock.patch.object(pul, "MAX_LINE_LENGTH", 20), self.assertRaises(pul.InputError):
            pul.parse_po('msgid "' + "a" * 30 + '"\nmsgstr "b"\n')
        with mock.patch.object(pul, "MAX_ENTRIES", 1), self.assertRaises(pul.InputError):
            pul.parse_po('msgid "One"\nmsgstr "Один"\n\nmsgid "Two"\nmsgstr "Два"\n')


class TestLengthAndHardLimits(unittest.TestCase):
    def test_short_and_standard_ratios(self) -> None:
        po = (
            HEADER
            # Short string (4 chars): 8 chars = 2.0x (passes), 9 chars = 2.25x (fails)
            + 'msgid "Save"\nmsgstr "12345678"\n\n'
            + 'msgid "Open"\nmsgstr "123456789"\n\n'
            # Standard string (20 chars): 32 chars = 1.6x (passes), 33 chars = 1.65x (fails)
            + 'msgid "Choose backup folder"\nmsgstr "'
            + ("a" * 32)
            + '"\n\n'
            + 'msgid "Select target device"\nmsgstr "'
            + ("b" * 33)
            + '"\n\n'
            # Exact short_limit boundary (15 chars): 27 chars = 1.8x (uses short_max_ratio 2.0x)
            + 'msgid "Backup settings"\nmsgstr "'
            + ("s" * 27)
            + '"\n\n'
            # Very short string (< 4 chars): ignored by ratio rule
            + 'msgid "OK"\nmsgstr "Гаразд"\n'
        )
        cat = pul.parse_po(po)
        checked, findings = pul.check_catalog(
            cat, file="demo/uk.po", component="demo", language="uk", config=pul.CheckConfig()
        )
        self.assertEqual(checked, 6)
        rules = [(f.msgid, f.rule) for f in findings]
        self.assertEqual(
            rules,
            [
                ("Open", "length_ratio"),
                ("Select target device", "length_ratio"),
            ],
        )

    def test_hard_limit_for_short_single_line_ui_label(self) -> None:
        po = (
            HEADER
            + 'msgid "Backup settings"\nmsgstr "'
            + ("x" * 41)
            + '"\n\n'
            + 'msgid "Line 1\\nLine 2"\nmsgstr "'
            + ("y" * 45)
            + '"\n'
        )
        cat = pul.parse_po(po)
        cfg = pul.CheckConfig(short_max_ratio=5.0, max_ratio=5.0, max_short_chars=40)
        _, findings = pul.check_catalog(
            cat, file="demo/uk.po", component="demo", language="uk", config=cfg
        )
        self.assertEqual([(f.msgid, f.rule) for f in findings], [("Backup settings", "hard_limit")])

    def test_fuzzy_skipped_by_default_and_included_when_requested(self) -> None:
        po = HEADER + '#, fuzzy\nmsgid "Save"\nmsgstr "Дуже довгий переклад кнопки"\n'
        cat = pul.parse_po(po)
        checked_def, f_def = pul.check_catalog(
            cat, file="demo/uk.po", component="demo", language="uk", config=pul.CheckConfig()
        )
        self.assertEqual(checked_def, 0)
        self.assertEqual(f_def, [])
        self.assertEqual(
            pul.check_entry(
                cat.entries[1],
                file="demo/uk.po",
                component="demo",
                language="uk",
                config=pul.CheckConfig(),
            ),
            [],
        )

        checked_inc, f_inc = pul.check_catalog(
            cat,
            file="demo/uk.po",
            component="demo",
            language="uk",
            config=pul.CheckConfig(include_fuzzy=True),
        )
        self.assertEqual(checked_inc, 1)
        self.assertEqual(len(f_inc), 1)
        self.assertEqual(f_inc[0].rule, "length_ratio")

    def test_plural_uses_msgid_plural_for_nonzero_indices(self) -> None:
        po = (
            HEADER
            + 'msgid "{n} file"\n'
            + 'msgid_plural "{n} files selected"\n'
            + 'msgstr[0] "{n} файл"\n'
            + 'msgstr[1] "'
            + ("ф" * 40)
            + '"\n'
        )
        cat = pul.parse_po(po)
        _, findings = pul.check_catalog(
            cat, file="demo/uk.po", component="demo", language="uk", config=pul.CheckConfig()
        )
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].plural_index, 1)
        self.assertEqual(findings[0].msgid, "{n} files selected")

    def test_config_validation_rejects_invalid_values(self) -> None:
        bad_configs = [
            pul.CheckConfig(max_ratio=1.0),
            pul.CheckConfig(max_ratio=float("nan")),
            pul.CheckConfig(short_max_ratio=float("inf")),
            pul.CheckConfig(short_limit=0),
            pul.CheckConfig(min_source_len=-1),
            pul.CheckConfig(max_short_chars=0),
        ]
        for cfg in bad_configs:
            with self.subTest(cfg=cfg), self.assertRaises(pul.InputError):
                cfg.validate()


class TestMnemonicsAndEdgeChecks(unittest.TestCase):
    def test_extract_and_strip_mnemonics(self) -> None:
        self.assertEqual(pul.extract_mnemonics("_Save"), (("_", "S"),))
        self.assertEqual(pul.extract_mnemonics("Save _As…"), (("_", "A"),))
        self.assertEqual(pul.extract_mnemonics("&File"), (("&", "F"),))
        self.assertEqual(pul.strip_mnemonics("_Save _As"), "Save As")
        self.assertEqual(pul.strip_mnemonics("A__B &amp; {file_name}"), "A__B &amp; {file_name}")
        # Identifiers, placeholders, escaped markers, and XML entities are ignored
        for text in (
            "mask_cloud = false",
            "GLOXI_NETWORK_LIVE",
            "node_modules",
            "Open {file_name} and %(user_id)s",
            "Press __ to confirm and A && B",
            "Use &amp; and &lt;tag&gt; safely",
        ):
            with self.subTest(text=text):
                self.assertEqual(pul.extract_mnemonics(text), ())

    def test_mnemonic_missing_mismatch_and_extra(self) -> None:
        po = (
            HEADER
            + 'msgid "_Save"\nmsgstr "_Зберег"\n\n'
            + 'msgid "_Open"\nmsgstr "Відкрит"\n\n'
            + 'msgid "&File"\nmsgstr "_Файл"\n\n'
            + 'msgid "Cancel"\nmsgstr "_Скасув"\n'
        )
        cat = pul.parse_po(po)
        _, findings = pul.check_catalog(
            cat, file="demo/uk.po", component="demo", language="uk", config=pul.CheckConfig()
        )
        self.assertEqual(
            [(f.msgid, f.rule) for f in findings],
            [
                ("_Open", "mnemonic_missing"),
                ("&File", "mnemonic_missing"),
                ("Cancel", "mnemonic_extra"),
            ],
        )

    def test_edge_punctuation_and_whitespace(self) -> None:
        po = (
            HEADER
            + 'msgid "Saving…"\nmsgstr "Збереження"\n\n'
            + 'msgid "Loading…"\nmsgstr "Завантаження..."\n\n'
            + 'msgid "Done."\nmsgstr "Готово"\n\n'
            + 'msgid "Name:"\nmsgstr "Назва"\n\n'
            + 'msgid "."\nmsgstr ","\n\n'
            + 'msgid " Leading"\nmsgstr "Без пробілу"\n\n'
            + 'msgid "Trailing "\nmsgstr "Без хвоста"\n\n'
            + 'msgid "Clean\\n"\nmsgstr "Чисто"\n'
        )
        cat = pul.parse_po(po)
        cfg = pul.CheckConfig(max_ratio=4.0, short_max_ratio=4.0)
        _, findings = pul.check_catalog(
            cat, file="demo/uk.po", component="demo", language="uk", config=cfg
        )
        self.assertEqual(
            [(f.msgid, f.rule) for f in findings],
            [
                ("Saving…", "edge_punctuation"),
                ("Loading…", "edge_punctuation"),
                ("Done.", "edge_punctuation"),
                ("Name:", "edge_punctuation"),
                (" Leading", "edge_whitespace"),
                ("Trailing ", "edge_whitespace"),
                ("Clean\n", "edge_whitespace"),
            ],
        )


class TestBaselineAndCli(unittest.TestCase):
    def test_disabled_by_default_and_help_always_works(self) -> None:
        code, _out, err = _run_cli(["."], env={})
        self.assertEqual(code, 2)
        self.assertIn(pul.ENV_FLAG, err)

        code_h, out_h, _err_h = _run_cli(["--help"], env={})
        self.assertEqual(code_h, 0)
        self.assertIn("--baseline", out_h)

    def test_baseline_workflow_pass_new_worsen_and_resolve(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            po_path = _write(
                root / "demo" / "uk.po",
                HEADER
                + 'msgid "Save"\nmsgstr "123456789"\n\n'
                + 'msgid "Close"\nmsgstr "Закрити"\n',
            )
            bl_path = root / "baseline.json"

            # 1. Write baseline -> exit 0
            code, _out, err = _run_cli(["--enable", "--write-baseline", str(bl_path), str(po_path)])
            self.assertEqual(code, 0)
            self.assertIn("Wrote baseline with 1 entries", err)

            # 2. Same input against baseline -> exit 0
            code, out_json, _ = _run_cli(
                ["--format", "json", "--baseline", str(bl_path), str(po_path)],
                env={pul.ENV_FLAG: "1"},
            )
            self.assertEqual(code, 0)
            data = json.loads(out_json)
            self.assertEqual(data["baseline"]["new"], [])
            self.assertEqual(data["baseline"]["worsened"], [])
            self.assertEqual(data["baseline"]["unchanged_count"], 1)

            # 3. Worsen existing ratio (9 -> 12 chars: 2.25x -> 3.0x) -> exit 1
            _write(
                po_path,
                HEADER
                + 'msgid "Save"\nmsgstr "123456789012"\n\n'
                + 'msgid "Close"\nmsgstr "Закрити"\n',
            )
            code, out_json, _ = _run_cli(
                ["--enable", "--format", "json", "--baseline", str(bl_path), str(po_path)]
            )
            self.assertEqual(code, 1)
            data = json.loads(out_json)
            self.assertEqual(len(data["baseline"]["worsened"]), 1)

            # 4. Add a brand new overflow -> exit 1
            _write(
                po_path,
                HEADER
                + 'msgid "Save"\nmsgstr "123456789"\n\n'
                + 'msgid "Close"\nmsgstr "123456789012345"\n',
            )
            code, out_md, _ = _run_cli(["--enable", "--baseline", str(bl_path), str(po_path)])
            self.assertEqual(code, 1)
            self.assertIn("`NEW`", out_md)

            # 5. Fix original finding -> exit 0 with resolved key
            _write(
                po_path,
                HEADER + 'msgid "Save"\nmsgstr "Зберег"\n\nmsgid "Close"\nmsgstr "Закрити"\n',
            )
            code, out_json, _ = _run_cli(
                ["--enable", "--format", "json", "--baseline", str(bl_path), str(po_path)]
            )
            self.assertEqual(code, 0)
            data = json.loads(out_json)
            self.assertEqual(len(data["baseline"]["resolved_keys"]), 1)

    def test_baseline_flag_conflict_and_corrupt_baseline(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bl = _write(root / "bad.json", '{"schema_version": 99, "entries": {}}')
            po = _write(root / "uk.po", HEADER)
            code, _, err = _run_cli(
                ["--enable", "--baseline", str(bl), "--write-baseline", str(bl), str(po)]
            )
            self.assertEqual(code, 2)
            self.assertIn("cannot combine", err)

            code, _, err = _run_cli(["--enable", "--baseline", str(bl), str(po)])
            self.assertEqual(code, 2)
            self.assertIn("schema_version", err)

            _write(bl, '{"schema_version": 1, "entries": {"k": {"metric": "bad"}}}')
            code, _, _ = _run_cli(["--enable", "--baseline", str(bl), str(po)])
            self.assertEqual(code, 2)

    def test_bidi_and_markdown_sanitization(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            po = _write(
                Path(td) / "uk.po",
                HEADER + 'msgid "Save"\nmsgstr "\u202ePipe|and`tick`\x07extra_long_text"\n',
            )
            code, out_md, _ = _run_cli(["--enable", str(po)])
            self.assertEqual(code, 1)
            self.assertNotIn("\u202e", out_md)
            self.assertNotIn("\x07", out_md)
            self.assertIn("\\|", out_md)
            self.assertIn("\\`", out_md)


class TestHostileInputs(unittest.TestCase):
    def test_symlink_target_and_symlink_inside_dir(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            real_po = _write(root / "real.po", HEADER + 'msgid "Save"\nmsgstr "Зберег"\n')
            link_po = root / "link.po"
            os.symlink(real_po, link_po)

            code, _, err = _run_cli(["--enable", str(link_po)])
            self.assertEqual(code, 2)
            self.assertIn("symlink", err.lower())

            # Scanning directory skips symlink safely and scans real.po
            code_dir, _, _ = _run_cli(["--enable", str(root)])
            self.assertEqual(code_dir, 0)

            # Refuses overwriting symlink baseline
            bl_link = root / "bl_link.json"
            os.symlink(root / "target.json", bl_link)
            code_bl, _, _ = _run_cli(["--enable", "--write-baseline", str(bl_link), str(real_po)])
            self.assertEqual(code_bl, 2)

    def test_fifo_rejected_without_hanging(self) -> None:
        if not hasattr(os, "mkfifo"):
            self.skipTest("mkfifo not supported")
        with tempfile.TemporaryDirectory() as td:
            fifo = Path(td) / "hang.po"
            os.mkfifo(fifo)
            with self.assertRaises(pul.InputError):
                pul.read_safe_text(fifo)

    def test_oversized_bom_nul_and_invalid_utf8(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            big = _write(root / "big.po", "a" * 512)
            with self.assertRaises(pul.InputError):
                pul.read_safe_text(big, max_bytes=100)
            with mock.patch.object(pul, "MAX_FILE_BYTES", 100), self.assertRaises(pul.InputError):
                pul.scan_paths([big], config=pul.CheckConfig())

            bom = root / "bom.po"
            bom.write_bytes(b"\xef\xbb\xbf" + HEADER.encode("utf-8"))
            with self.assertRaises(pul.InputError):
                pul.read_safe_text(bom)

            nul = root / "nul.po"
            nul.write_bytes(b'msgid "a"\x00\nmsgstr "b"\n')
            with self.assertRaises(pul.InputError):
                pul.read_safe_text(nul)

            bad_utf8 = root / "bad.po"
            bad_utf8.write_bytes(b"\xff\xfe\xfd")
            with self.assertRaises(pul.InputError):
                pul.read_safe_text(bad_utf8)

    def test_dir_depth_and_file_count_limits(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            deep = root / "a" / "b" / "c" / "d"
            deep.mkdir(parents=True)
            _write(deep / "uk.po", HEADER)
            with mock.patch.object(pul, "MAX_DIR_DEPTH", 2), self.assertRaises(pul.InputError):
                pul.discover_po_files([root])

            _write(root / "1.po", HEADER)
            _write(root / "2.po", HEADER)
            with mock.patch.object(pul, "MAX_FILES", 1), self.assertRaises(pul.InputError):
                pul.discover_po_files([root])


if __name__ == "__main__":
    unittest.main()
