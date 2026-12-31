#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit and hostile tests for tools/i18n_coverage.py (D210)."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import i18n_coverage as cov  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent

HEADER = 'msgid ""\nmsgstr ""\n"Content-Type: text/plain; charset=UTF-8\\n"\n"Language: uk\\n"\n\n'


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class TestPoParsing(unittest.TestCase):
    def test_header_and_basic_counts(self) -> None:
        po = (
            HEADER
            + 'msgid "Save"\nmsgstr "Зберегти"\n\n'
            + 'msgid "Open"\nmsgstr ""\n\n'
            + '#, fuzzy\nmsgid "Close"\nmsgstr "Закрити"\n\n'
            + '#, fuzzy\nmsgid "Delete"\nmsgstr ""\n\n'
            + '#~ msgid "Old"\n#~ msgstr "Старе"\n'
        )
        fc = cov.analyze_catalog("demo", "uk", "demo/po/uk.po", po)
        self.assertEqual(fc.total, 4)
        self.assertEqual(fc.translated, 1)
        self.assertEqual(fc.untranslated, 2)
        self.assertEqual(fc.fuzzy, 2)
        self.assertEqual(fc.placeholder_mismatches, 0)
        self.assertEqual(fc.syntax_errors, 0)
        self.assertEqual(fc.obsolete, 1)
        self.assertEqual(fc.coverage_pct, 25.0)
        self.assertTrue(fc.has_problems)

    def test_empty_catalog_is_100_percent(self) -> None:
        fc = cov.analyze_catalog("demo", "uk", "demo/po/uk.po", HEADER)
        self.assertEqual(fc.total, 0)
        self.assertEqual(fc.coverage_pct, 100.0)
        self.assertFalse(fc.has_problems)

    def test_multiline_context_escapes_and_crlf(self) -> None:
        po = (
            'msgctxt "menu"\r\n'
            'msgid ""\r\n'
            '"Line 1\\n"\r\n'
            '"Line 2 \\t \\"quoted\\" \\\\ \\x41 \\102"\r\n'
            'msgstr ""\r\n'
            '"Рядок 1\\n"\r\n'
            '"Рядок 2 \\t \\"цитата\\" \\\\ A B"\r\n'
        )
        cat = cov.parse_po(po)
        self.assertEqual(cat.syntax_errors, [])
        self.assertEqual(len(cat.entries), 1)
        e = cat.entries[0]
        self.assertEqual(e.msgctxt, "menu")
        self.assertEqual(e.msgid, 'Line 1\nLine 2 \t "quoted" \\ A B')
        self.assertEqual(e.msgstr[0], 'Рядок 1\nРядок 2 \t "цитата" \\ A B')

    def test_plural_entries_translated_and_partial(self) -> None:
        po = (
            HEADER
            + 'msgid "{n} file"\n'
            + 'msgid_plural "{n} files"\n'
            + 'msgstr[0] "Один файл"\n'
            + 'msgstr[1] "{n} файли"\n'
            + 'msgstr[2] "{n} файлів"\n\n'
            + 'msgid "{n} item"\n'
            + 'msgid_plural "{n} items"\n'
            + 'msgstr[0] "{n} елемент"\n'
            + 'msgstr[1] ""\n'
        )
        fc = cov.analyze_catalog("demo", "uk", "demo/po/uk.po", po)
        self.assertEqual(fc.total, 2)
        self.assertEqual(fc.translated, 1)
        self.assertEqual(fc.untranslated, 1)
        self.assertEqual(fc.placeholder_mismatches, 0)

    def test_syntax_errors_recorded(self) -> None:
        po = (
            '"orphan string"\n'
            "not a valid line\n"
            'msgid "Bad escape \\q"\n'
            'msgstr "ok"\n\n'
            'msgid "No msgstr"\n\n'
            'msgid "Dup"\n'
            'msgstr "a"\n'
            'msgstr "b"\n\n'
            'msgid "Indexed on singular"\n'
            'msgstr[0] "x"\n'
        )
        cat = cov.parse_po(po)
        self.assertGreaterEqual(len(cat.syntax_errors), 5)

    def test_unquote_edge_cases(self) -> None:
        for bad in ('"unterminated', '"bad " quote"', '"trailing\\', '"\\x"', '"\\z"'):
            _, err = cov.unquote(bad)
            self.assertIsNotNone(err, msg=f"expected error for {bad!r}")


class TestPlaceholders(unittest.TestCase):
    def test_printf_valid_and_reordered_numbered(self) -> None:
        po = (
            HEADER
            + 'msgid "User %s has %d files (100%%)"\n'
            + 'msgstr "Користувач %s має %d файлів (100%%)"\n\n'
            + 'msgid "Copy %1$s to %2$s"\n'
            + 'msgstr "У %2$s скопіювати %1$s"\n\n'
            + 'msgid "Hello %(name)s: %(count)d"\n'
            + 'msgstr "%(count)d для %(name)s"\n'
        )
        fc = cov.analyze_catalog("demo", "uk", "demo/po/uk.po", po)
        self.assertEqual(fc.placeholder_mismatches, 0)

    def test_printf_missing_extra_and_swapped_positional(self) -> None:
        po = (
            HEADER
            + 'msgid "Missing %s"\nmsgstr "Немає"\n\n'
            + 'msgid "Extra"\nmsgstr "Зайве %d"\n\n'
            + 'msgid "%s has %d files"\nmsgstr "%d файлів у %s"\n'
        )
        fc = cov.analyze_catalog("demo", "uk", "demo/po/uk.po", po)
        self.assertEqual(fc.placeholder_mismatches, 3)
        details = [i.detail for i in fc.issues]
        self.assertTrue(any("missing %s" in d for d in details))
        self.assertTrue(any("extra %d" in d for d in details))
        self.assertTrue(any("positional printf order differs" in d for d in details))

    def test_literal_percent_in_prose_not_flagged(self) -> None:
        po = HEADER + 'msgid "{percent} % done"\nmsgstr "{percent} % готово"\n'
        fc = cov.analyze_catalog("backup", "uk", "backup/uk.po", po)
        self.assertEqual(fc.placeholder_mismatches, 0)

    def test_python_brace_valid_escaped_and_mismatched(self) -> None:
        po = (
            HEADER
            + 'msgid "Hello {name}, {{literal}} {count:.1f}"\n'
            + 'msgstr "{{literal}} {count:.1f} привіт {name}"\n\n'
            + 'msgid "File {path} failed"\n'
            + 'msgstr "Файл {file} не вдався"\n\n'
            + 'msgid "{} took {:.1f}s"\n'
            + 'msgstr "{:.1f}s для {}"\n'
        )
        fc = cov.analyze_catalog("demo", "uk", "demo/po/uk.po", po)
        self.assertEqual(fc.placeholder_mismatches, 2)
        details = [i.detail for i in fc.issues]
        self.assertTrue(any("missing {path}" in d and "extra {file}" in d for d in details))
        self.assertTrue(any("positional brace order differs" in d for d in details))

    def test_no_format_flags_skip_placeholder_checks(self) -> None:
        po = (
            HEADER
            + '#, no-c-format\nmsgid "100%s literal"\nmsgstr "100 literal"\n\n'
            + '#, no-python-brace-format\nmsgid "Use {name}"\nmsgstr "Без дужок"\n'
        )
        fc = cov.analyze_catalog("demo", "uk", "demo/po/uk.po", po)
        self.assertEqual(fc.placeholder_mismatches, 0)

    def test_plural_singular_non_numeric_placeholder_still_required(self) -> None:
        po = (
            HEADER
            + 'msgid "{n} file in {folder}"\n'
            + 'msgid_plural "{n} files in {folder}"\n'
            + 'msgstr[0] "Один файл"\n'
            + 'msgstr[1] "{n} файли у {folder}"\n'
        )
        fc = cov.analyze_catalog("demo", "uk", "demo/po/uk.po", po)
        self.assertEqual(fc.placeholder_mismatches, 1)
        self.assertIn("missing {folder}", fc.issues[0].detail)
        self.assertEqual(fc.issues[0].plural_index, 0)


class TestHostileInputs(unittest.TestCase):
    def test_symlink_po_file_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = _write(root / "real.txt", HEADER + 'msgid "Hi"\nmsgstr "Привіт"\n')
            po_dir = root / "app" / "po"
            po_dir.mkdir(parents=True)
            os.symlink(target, po_dir / "uk.po")
            with self.assertRaises(cov.InputError):
                cov.scan_repo(root)

    def test_symlink_root_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            real = base / "real"
            real.mkdir()
            link = base / "link"
            os.symlink(real, link)
            with self.assertRaises(cov.InputError):
                cov.scan_repo(link)

    def test_symlink_directory_skipped_without_escape(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            outside = base / "outside"
            _write(outside / "es.po", HEADER + 'msgid "Secret"\nmsgstr ""\n')
            root = base / "repo"
            _write(root / "app" / "po" / "uk.po", HEADER + 'msgid "Ok"\nmsgstr "Гаразд"\n')
            os.symlink(outside, root / "escape")
            report = cov.scan_repo(root)
            self.assertEqual(len(report.rows), 1)
            self.assertEqual(report.rows[0].language, "uk")

    def test_oversized_file_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root / "app" / "po" / "uk.po", "a" * 2048)
            with self.assertRaises(cov.InputError):
                cov.scan_repo(root, max_bytes=1024)

    def test_overlong_line_refused(self) -> None:
        huge = 'msgid "' + ("x" * (cov.MAX_LINE_LENGTH + 10)) + '"\nmsgstr "ok"\n'
        with self.assertRaises(cov.InputError):
            cov.parse_po(huge)

    def test_too_many_entries_refused(self) -> None:
        po = "\n\n".join(f'msgid "k{i}"\nmsgstr "v{i}"' for i in range(15))
        with self.assertRaises(cov.InputError):
            cov.parse_po(po, max_entries=10)

    def test_too_many_files_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for i in range(5):
                _write(root / "app" / "po" / f"l{i}.po", HEADER)
            with self.assertRaises(cov.InputError):
                cov.scan_repo(root, max_files=3)

    def test_deep_directory_tree_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            deep = root
            for i in range(6):
                deep = deep / f"d{i}"
            _write(deep / "uk.po", HEADER)
            with self.assertRaises(cov.InputError):
                cov.scan_repo(root, max_depth=3)

    def test_nul_byte_and_invalid_utf8_refused(self) -> None:
        with self.assertRaises(cov.InputError):
            cov.parse_po('msgid "a\x00b"\nmsgstr "c"\n')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p = root / "app" / "po" / "uk.po"
            p.parent.mkdir(parents=True)
            p.write_bytes(b"\xff\xfe\xfd")
            with self.assertRaises(cov.InputError):
                cov.scan_repo(root)

    def test_shown_sanitizes_bidi_control_and_markdown(self) -> None:
        evil = "evil|\u202e`name\x07\nnext"
        safe = cov.shown(evil)
        self.assertNotIn("\u202e", safe)
        self.assertNotIn("\x07", safe)
        self.assertNotIn("\n", safe)
        self.assertIn("\\|", safe)
        self.assertIn("\\`", safe)


class TestDiscoveryAndCli(unittest.TestCase):
    def test_component_of_paths(self) -> None:
        self.assertEqual(cov.component_of(Path("gloxi/po/uk.po")), "gloxi")
        self.assertEqual(cov.component_of(Path("backup/src/vilna_backup/locale/es.po")), "backup")
        self.assertEqual(
            cov.component_of(Path("reports/feedback/src/vilna_feedback/locale/uk.po")),
            "reports/feedback",
        )
        self.assertEqual(cov.component_of(Path("uk.po")), ".")

    def test_cli_disabled_by_default_and_help_works(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(cov.main([]), 2)
            self.assertEqual(cov.main(["--help"]), 0)

    def test_cli_markdown_json_filters_and_exit_codes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root / "alpha" / "po" / "uk.po", HEADER + 'msgid "Hi"\nmsgstr "Привіт"\n')
            _write(root / "alpha" / "po" / "es.po", HEADER + 'msgid "Hi"\nmsgstr "Hola"\n')
            _write(root / "beta" / "po" / "uk.po", HEADER + 'msgid "Hi %s"\nmsgstr "Привіт"\n')

            with mock.patch.dict(os.environ, {cov.ENV_FLAG: "1"}, clear=False):
                # Clean component filter -> exit 0
                rc = cov.main(["--root", str(root), "--component", "alpha"])
                self.assertEqual(rc, 0)
                # Broken component -> exit 1
                rc = cov.main(["--root", str(root), "--component", "beta", "--details"])
                self.assertEqual(rc, 1)
                # Missing language with --fail-on-missing -> exit 1
                rc = cov.main(
                    [
                        "--root",
                        str(root),
                        "--component",
                        "alpha",
                        "--expected-langs",
                        "uk,es,fr",
                        "--fail-on-missing",
                    ]
                )
                self.assertEqual(rc, 1)
                # Empty expected-langs -> exit 2
                rc = cov.main(["--root", str(root), "--expected-langs", " , "])
                self.assertEqual(rc, 2)
                # Non-existent root -> exit 2
                rc = cov.main(["--root", str(root / "missing")])
                self.assertEqual(rc, 2)

            # JSON output via --enable without env var
            with mock.patch.dict(os.environ, {}, clear=True):
                report = cov.scan_repo(root)
                data = json.loads(cov.render_json(report))
                self.assertEqual(data["summary"]["catalogues"], 3)
                self.assertEqual(data["summary"]["placeholder_mismatches"], 1)
                self.assertEqual(data["missing_by_component"], {"beta": ["es"]})
                md = cov.render_markdown(report, show_details=True)
                self.assertIn("### Missing language catalogues", md)
                self.assertIn("### Placeholder mismatch details", md)
                self.assertEqual(cov.main(["--enable", "--root", str(root), "--format", "json"]), 1)


class TestLiveRepo(unittest.TestCase):
    def test_live_repository_coverage(self) -> None:
        report = cov.scan_repo(REPO_ROOT)
        components = sorted({r.component for r in report.rows})
        self.assertEqual(
            components,
            [
                "backup",
                "cloudfolders",
                "debapps",
                "erase",
                "gloxi",
                "installer",
                "pdfsearch",
                "reports/feedback",
                "sandro",
                "welcome",
                "windisk",
            ],
        )
        self.assertEqual(len(report.rows), 141)
        self.assertEqual(report.total_syntax_errors, 0)
        self.assertEqual(report.total_placeholder_mismatches, 0)
        self.assertEqual(report.total_untranslated, 0)
        self.assertEqual(report.total_fuzzy, 0)
        self.assertIn("cloudfolders", report.missing_by_component)
        self.assertEqual(len(report.missing_by_component["cloudfolders"]), 13)


if __name__ == "__main__":
    unittest.main()
