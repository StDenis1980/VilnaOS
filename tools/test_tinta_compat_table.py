#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/tinta_compat_table.py (public table of Tinta format compatibility).

All results, features and notes here are invented.

Run: python3 tools/test_tinta_compat_table.py
"""

from __future__ import annotations

import ast
import contextlib
import datetime as dt
import gettext
import io
import json
import os
import random
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import tinta_compat_table as tc  # noqa: E402

TOOL = Path(__file__).resolve().parent / "tinta_compat_table.py"
TODAY = dt.date(2026, 12, 16)
ON = {tc.ENV_FLAG: "1"}


def rec(**kw: object) -> dict[str, object]:
    base: dict[str, object] = {
        "format": "docx",
        "feature": "tables",
        "tinta_version": "0.9.1",
        "result": "pass",
        "date": "2026-12-10",
    }
    base.update(kw)
    return base


class Tmp(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="d180-"))

    def tearDown(self) -> None:
        for root, dirs, files in os.walk(self.tmp):
            for name in dirs + files:
                with contextlib.suppress(OSError):
                    os.chmod(os.path.join(root, name), 0o700)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def folder(self, name: str = "results") -> Path:
        path = self.tmp / name
        path.mkdir(exist_ok=True)
        return path

    def put(self, folder: Path, data: object, name: str | None = None) -> Path:
        if name is None:
            name = f"r{len(list(folder.iterdir())):03d}.json"
        path = folder / name
        if isinstance(data, bytes):
            path.write_bytes(data)
        elif isinstance(data, str):
            path.write_text(data, encoding="utf-8")
        else:
            path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return path

    def table(self, path: Path, today: dt.date = TODAY) -> tc.Table:
        return tc.build_table(tc.load_path(path, today), today)

    def rows(self, table: tc.Table, fmt: str | None = None) -> list[tc.Row]:
        return [r for r in table.rows if fmt is None or r.format == fmt]

    def run_cli(self, *args: str, env: dict[str, str] | None = None) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = tc.main(list(args), ON if env is None else env)
        return code, out.getvalue(), err.getvalue()

    def run_proc(
        self, *args: str, env: dict[str, str] | None = None, timeout: float = 60
    ) -> subprocess.CompletedProcess[str]:
        full = dict(os.environ)
        full.pop(tc.ENV_FLAG, None)
        full.update(env or {})
        return subprocess.run(
            [sys.executable, str(TOOL), *args],
            capture_output=True,
            text=True,
            env=full,
            timeout=timeout,
            check=False,
        )


# --- the schema and the validator ---------------------------------------------------------


class Records(Tmp):
    def test_a_good_record_passes(self) -> None:
        record, errors, warnings = tc.validate_record(rec(note="fine"), TODAY)
        self.assertEqual((errors, warnings), ([], []))
        assert record is not None
        self.assertEqual((record.format, record.feature, record.result), ("docx", "tables", "pass"))

    def test_a_record_must_be_an_object(self) -> None:
        for bad in ([], "x", 3, None, True):
            with self.subTest(bad=bad):
                record, errors, _ = tc.validate_record(bad, TODAY)
                self.assertIsNone(record)
                self.assertIn("must be an object", errors[0])

    def test_every_required_field_is_required(self) -> None:
        for fname in tc.REQUIRED_FIELDS:
            with self.subTest(field=fname):
                data = rec()
                del data[fname]
                record, errors, _ = tc.validate_record(data, TODAY)
                self.assertIsNone(record)
                self.assertTrue(any(f"missing field '{fname}'" in e for e in errors))

    def test_note_and_result_may_be_left_out(self) -> None:
        data = rec()
        record, errors, warnings = tc.validate_record(data, TODAY)
        self.assertEqual(errors, [])
        assert record is not None
        self.assertEqual(record.note, "")
        data = rec()
        del data["result"]
        record, errors, warnings = tc.validate_record(data, TODAY)
        self.assertEqual(errors, [])
        assert record is not None
        self.assertEqual(record.result, tc.NOT_CHECKED)
        self.assertTrue(warnings)

    def test_unknown_field_is_refused(self) -> None:
        record, errors, _ = tc.validate_record(rec(extra=1), TODAY)
        self.assertIsNone(record)
        self.assertIn("unknown field extra", errors)

    def test_unknown_field_with_hostile_name_is_shown_escaped(self) -> None:
        _, errors, _ = tc.validate_record(rec(**{"a\nb|c": 1, "\u202e": 2}), TODAY)
        text = " ".join(errors)
        self.assertNotIn("\n", text)
        self.assertIn("\\u000a", text)
        self.assertIn("\\u202e", text)

    def test_types_are_checked(self) -> None:
        for fname in ("feature", "tinta_version", "note"):
            for bad in (1, None, [], {}, True):
                with self.subTest(field=fname, bad=bad):
                    record, errors, _ = tc.validate_record(rec(**{fname: bad}), TODAY)
                    self.assertIsNone(record)
                    self.assertTrue(any("must be a string" in e for e in errors))

    def test_formats(self) -> None:
        for fmt in tc.FORMATS:
            record, errors, _ = tc.validate_record(rec(format=fmt), TODAY)
            self.assertEqual(errors, [], fmt)
        for bad in ("DOCX", ".docx", "doc", "rtf", "pdf", "", " docx", 1, None, ["docx"]):
            with self.subTest(bad=bad):
                record, errors, _ = tc.validate_record(rec(format=bad), TODAY)
                self.assertIsNone(record)
                self.assertTrue(errors)

    def test_look_alike_format_is_refused_and_named(self) -> None:
        for bad in ("d\u043ecx", "\u0501ocx", "xl\u0455x", ".docx", "dоcx".replace("о", "\uff4f")):
            with self.subTest(bad=bad):
                record, errors, _ = tc.validate_record(rec(format=bad), TODAY)
                self.assertIsNone(record)

    def test_cyrillic_o_in_docx_is_a_look_alike(self) -> None:
        _, errors, _ = tc.validate_record(rec(format="d\u043ecx"), TODAY)
        self.assertIn("looks like docx", errors[0])

    def test_unknown_result_is_shown_as_not_checked(self) -> None:
        for bad in ("unknown", "PASS", "skip", "ok", "", 1, None, ["pass"], "p\u0430ss"):
            with self.subTest(bad=bad):
                record, errors, warnings = tc.validate_record(rec(result=bad), TODAY)
                self.assertEqual(errors, [])
                assert record is not None
                self.assertEqual(record.result, tc.NOT_CHECKED)
                self.assertTrue(any("not checked" in w for w in warnings))

    def test_dates(self) -> None:
        good = {"2026-12-10": dt.date(2026, 12, 10), "2024-02-29": dt.date(2024, 2, 29)}
        for text, want in good.items():
            self.assertEqual(tc.parse_date(text), want)
        for bad in (
            "2026-02-30",
            "2025-02-29",
            "2026-13-01",
            "2026-00-10",
            "2026-1-10",
            "10.12.2026",
            "2026/12/10",
            "2026-12-10T00:00",
            "",
            " 2026-12-10",
            "\u0662\u0660\u0662\u0666-12-10",
            "2026-12-1\u0660",
            20261210,
            None,
        ):
            with self.subTest(bad=bad):
                self.assertIsNone(tc.parse_date(bad))
                record, errors, _ = tc.validate_record(rec(date=bad), TODAY)
                self.assertIsNone(record)

    def test_future_date_is_a_warning_and_the_record_is_kept(self) -> None:
        record, errors, warnings = tc.validate_record(rec(date="2026-12-17"), TODAY)
        self.assertEqual(errors, [])
        assert record is not None
        self.assertTrue(record.future)
        self.assertIn("in the future", warnings[0])
        record, _, warnings = tc.validate_record(rec(date="2026-12-16"), TODAY)
        assert record is not None
        self.assertFalse(record.future)

    def test_lengths_are_limited(self) -> None:
        for fname, limit in (
            ("feature", tc.MAX_FEATURE),
            ("tinta_version", tc.MAX_VERSION),
            ("note", tc.MAX_NOTE),
        ):
            with self.subTest(field=fname):
                record, errors, _ = tc.validate_record(rec(**{fname: "a" * limit}), TODAY)
                self.assertEqual(errors, [])
                record, errors, _ = tc.validate_record(rec(**{fname: "a" * (limit + 1)}), TODAY)
                self.assertIsNone(record)
                self.assertTrue(any("longer than" in e for e in errors))

    def test_empty_and_blank_strings(self) -> None:
        for fname in ("feature", "tinta_version"):
            for bad in ("", "   "):
                record, errors, _ = tc.validate_record(rec(**{fname: bad}), TODAY)
                self.assertIsNone(record)
        record, errors, _ = tc.validate_record(rec(note=""), TODAY)
        self.assertEqual(errors, [])

    def test_spaces_at_the_edges_are_refused(self) -> None:
        for fname in ("feature", "tinta_version", "note"):
            record, errors, _ = tc.validate_record(rec(**{fname: " x"}), TODAY)
            self.assertIsNone(record, fname)

    def test_bad_characters_are_refused(self) -> None:
        for bad in (
            "a\nb",
            "a\tb",
            "a\x00b",
            "a\u202eb",
            "a\u200bb",
            "a\x85b",
            "a\u2028b",
            "a\u2066b",
            "a\x7fb",
        ):
            for fname in ("feature", "note", "tinta_version"):
                with self.subTest(bad=bad, field=fname):
                    record, errors, _ = tc.validate_record(rec(**{fname: bad}), TODAY)
                    self.assertIsNone(record)

    def test_schema_has_exactly_the_fields_of_the_task(self) -> None:
        props = tc.RESULT_SCHEMA["properties"]
        self.assertEqual(set(props), set(tc.KNOWN_FIELDS))
        self.assertEqual(props["format"]["enum"], list(tc.FORMATS))
        self.assertEqual(props["result"]["enum"], ["pass", "partial", "fail"])
        self.assertFalse(tc.RESULT_SCHEMA["additionalProperties"])

    def test_schema_is_json_and_printed_by_the_command(self) -> None:
        code, out, _ = self.run_cli("schema", env={})
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), tc.FILE_SCHEMA)


# --- words ------------------------------------------------------------------------------------


class Words(Tmp):
    def test_marketing_words(self) -> None:
        for text in (
            "the best support",
            "Perfect layout",
            "seamless import",
            "100% done",
            "fully compatible",
            "найкраща підтримка",
            "ідеально",
            "бездоганно",
            "perfectamente",
            "world-class",
        ):
            with self.subTest(text=text):
                self.assertIsNotNone(tc.marketing_word(text))

    def test_plain_words_are_not_marketing(self) -> None:
        for text in (
            "tables",
            "bestow",
            "perfectly?"[:0] + "footnotes",
            "headers",
            "100",
            "best friend".replace("best friend", "bestow"),
            "commentary",
            "pages",
        ):
            with self.subTest(text=text):
                self.assertIsNone(tc.marketing_word(text))

    def test_marketing_word_written_with_look_alikes(self) -> None:
        self.assertIsNotNone(tc.marketing_word("b\u0435st support"))
        self.assertIsNotNone(tc.marketing_word("p\u0435rf\u0435ct"))

    def test_product_names(self) -> None:
        for text in (
            "as in Microsoft files",
            "opens in Word",
            "Excel formulas",
            "PowerPoint",
            "LibreOffice export",
            "Google Docs import",
            "OnlyOffice",
        ):
            with self.subTest(text=text):
                self.assertIsNotNone(tc.product_name(text))
        for text in (
            "password fields",
            "words",
            "keyword",
            "numbers of rows"[:0] + "numbering",
            "paging",
            "excelled",
        ):
            with self.subTest(text=text):
                self.assertIsNone(tc.product_name(text))

    def test_feature_key_folds_case_space_and_look_alikes(self) -> None:
        self.assertEqual(tc.feature_key("Tables"), tc.feature_key("tables"))
        self.assertEqual(tc.feature_key("merged  cells"), tc.feature_key("merged cells"))
        self.assertEqual(tc.feature_key("t\u0430bles"), tc.feature_key("tables"))
        self.assertNotEqual(tc.feature_key("tables"), tc.feature_key("charts"))


# --- reading JSON ---------------------------------------------------------------------------


class JsonReading(Tmp):
    def test_repeated_keys_are_refused(self) -> None:
        with self.assertRaises(tc.InputProblem) as cm:
            tc.loads_strict(b'{"result": "fail", "result": "pass"}', "a.json")
        self.assertIn("repeated key result", str(cm.exception))

    def test_repeated_keys_deep_inside_are_refused(self) -> None:
        with self.assertRaises(tc.InputProblem):
            tc.loads_strict(b'{"results": [{"a": 1, "a": 2}]}', "a.json")

    def test_depth_limit(self) -> None:
        deep = b"[" * 9 + b"]" * 9
        with self.assertRaises(tc.InputProblem) as cm:
            tc.loads_strict(deep, "a.json")
        self.assertIn("nested deeper", str(cm.exception))
        self.assertIsInstance(tc.loads_strict(b"[" * 8 + b"]" * 8, "a.json"), list)
        with self.assertRaises(tc.InputProblem):
            tc.loads_strict(b"[" * 100000, "a.json")

    def test_brackets_inside_strings_do_not_count_as_depth(self) -> None:
        text = json.dumps({"note": "[[[[[[[[[[" * 5 + '\\"[['})
        self.assertEqual(tc.json_depth(text, 8), 1)
        tc.loads_strict(text.encode(), "a.json")

    def test_nul_nan_infinity_and_bad_utf8(self) -> None:
        for data in (
            b'{"a": "\x00"}',
            '{"a": 1}'.encode("utf-16"),
            b'{"a": NaN}',
            b'{"a": Infinity}',
            b'{"a": -Infinity}',
            b'{"a": "\xff"}',
            b"[" * 3,
        ):
            with self.subTest(data=data), self.assertRaises(tc.InputProblem):
                tc.loads_strict(data, "a.json")

    def test_huge_integer_is_refused(self) -> None:
        with self.assertRaises(tc.InputProblem):
            tc.loads_strict(b'{"a": ' + b"9" * 5000 + b"}", "a.json")

    def test_byte_order_mark_is_accepted(self) -> None:
        self.assertEqual(tc.loads_strict(b"\xef\xbb\xbf{}", "a.json"), {})

    def test_file_shapes(self) -> None:
        self.assertEqual(tc.records_of_file({"a": 1}, "f")[0], [{"a": 1}])
        self.assertEqual(tc.records_of_file([{"a": 1}], "f")[0], [{"a": 1}])
        self.assertEqual(tc.records_of_file({"results": [{"a": 1}]}, "f")[0], [{"a": 1}])
        for bad in ("x", 3, None, [], {"results": {}}, {"results": []}):
            with self.subTest(bad=bad):
                items, problems = tc.records_of_file(bad, "f")
                self.assertEqual(items, [])
                self.assertTrue(problems)
        # An object with "results" and other keys is one record with unknown fields.
        items, _ = tc.records_of_file({"results": [], "x": 1}, "f")
        self.assertEqual(len(items), 1)
        self.assertTrue(tc.validate_record(items[0], TODAY)[1])
        items, problems = tc.records_of_file([{}] * (tc.MAX_PER_FILE + 1), "f")
        self.assertEqual(items, [])
        self.assertIn("more than", problems[0])


# --- reading files and directories --------------------------------------------------------


class Files(Tmp):
    def messages(self, loaded: tc.Loaded) -> str:
        return "\n".join(p.message for p in loaded.problems)

    def test_one_record_per_file_list_and_results_object(self) -> None:
        for i, data in enumerate((rec(), [rec()], {"results": [rec()]})):
            folder = self.folder(f"f{i}")
            self.put(folder, data)
            loaded = tc.load_path(folder, TODAY)
            self.assertEqual(len(loaded.records), 1)
            self.assertEqual(loaded.problems, [])

    def test_a_single_file_path(self) -> None:
        path = self.put(self.folder(), [rec(), rec(feature="footnotes", result="fail")])
        loaded = tc.load_path(path, TODAY)
        self.assertEqual(len(loaded.records), 2)
        self.assertEqual(loaded.files, 1)

    def test_bad_files_do_not_stop_the_good_ones(self) -> None:
        folder = self.folder()
        self.put(folder, rec(), "good.json")
        self.put(folder, b"{", "bad.json")
        loaded = tc.load_path(folder, TODAY)
        self.assertEqual(len(loaded.records), 1)
        self.assertIn("bad.json: not valid JSON", self.messages(loaded))

    def test_missing_path_file_and_links(self) -> None:
        with self.assertRaises(tc.InputProblem):
            tc.load_path(self.tmp / "missing", TODAY)
        fifo = self.tmp / "pipe"
        os.mkfifo(fifo)
        with self.assertRaises(tc.InputProblem):
            tc.load_path(fifo, TODAY)
        folder = self.folder()
        link = self.tmp / "dirlink"
        link.symlink_to(folder)
        with self.assertRaises(tc.InputProblem):
            tc.load_path(link, TODAY)
        target = self.put(self.folder("other"), rec())
        flink = self.tmp / "filelink.json"
        flink.symlink_to(target)
        with self.assertRaises(tc.InputProblem):
            tc.load_path(flink, TODAY)

    def test_symbolic_links_in_a_directory_are_not_followed(self) -> None:
        folder = self.folder()
        target = self.put(self.folder("other"), rec())
        (folder / "link.json").symlink_to(target)
        (folder / "broken.json").symlink_to(self.tmp / "nowhere")
        (folder / "self.json").symlink_to(folder / "self.json")
        loaded = tc.load_path(folder, TODAY)
        self.assertEqual(loaded.records, [])
        self.assertEqual(self.messages(loaded).count("symbolic link"), 3)

    def test_fifo_and_folder_named_json_do_not_hang(self) -> None:
        folder = self.folder()
        os.mkfifo(folder / "pipe.json")
        (folder / "dir.json").mkdir()
        loaded = tc.load_path(folder, TODAY)
        self.assertEqual(loaded.records, [])
        self.assertEqual(self.messages(loaded).count("not a regular file"), 2)

    def test_hostile_file_names(self) -> None:
        folder = self.folder()
        for name in (
            ".hidden.json",
            "..json",
            "a..b.json",
            "a|b.json",
            "a\nb.json",
            "кирилиця.json",
            "-x.json",
        ):
            self.put(folder, rec(), name)
        loaded = tc.load_path(folder, TODAY)
        self.assertEqual(loaded.records, [])
        self.assertGreaterEqual(loaded.errors, 5)
        text = self.messages(loaded)
        self.assertNotIn("\n\n", text + "\n")
        self.assertNotIn("кирилиця", text)

    def test_names_that_are_plain_are_read(self) -> None:
        for name in ("a.json", "A-1_b.json", "x.y+z@q .json", "0.json"):
            self.assertTrue(tc.check_file_name(name), name)
        for name in ("a.JSON", "a.json.bak", "", "..", "a/b.json"):
            self.assertFalse(tc.check_file_name(name), name)

    def test_non_json_files_are_ignored(self) -> None:
        folder = self.folder()
        (folder / "README.txt").write_text("x")
        self.put(folder, rec())
        loaded = tc.load_path(folder, TODAY)
        self.assertEqual(len(loaded.records), 1)
        self.assertEqual(loaded.problems, [])

    def test_subfolders_are_not_entered(self) -> None:
        folder = self.folder()
        sub = folder / "sub"
        sub.mkdir()
        self.put(sub, rec())
        loaded = tc.load_path(folder, TODAY)
        self.assertEqual(loaded.records, [])
        self.assertIn("no result files", self.messages(loaded))
        self.assertEqual(loaded.errors, 0)

    def test_empty_directory_is_a_note_not_an_error(self) -> None:
        loaded = tc.load_path(self.folder(), TODAY)
        self.assertEqual(loaded.errors, 0)
        code, out, _ = self.run_cli("validate", str(self.folder()), "--today", "2026-12-16")
        self.assertEqual(code, 0)

    def test_size_limit_of_one_file(self) -> None:
        folder = self.folder()
        body = json.dumps([rec()]).encode()
        exact = body + b" " * (tc.MAX_FILE_BYTES - len(body))
        self.put(folder, exact, "exact.json")
        loaded = tc.load_path(folder, TODAY)
        self.assertEqual(len(loaded.records), 1)
        self.put(folder, exact + b" ", "big.json")
        loaded = tc.load_path(folder, TODAY)
        self.assertIn("big.json: larger than", self.messages(loaded))
        path = self.put(self.folder("single"), exact + b" ")
        loaded = tc.load_path(path, TODAY)
        self.assertEqual(loaded.records, [])
        self.assertIn("larger than", self.messages(loaded))

    def test_sparse_huge_file_is_refused_without_reading_it(self) -> None:
        folder = self.folder()
        with open(folder / "huge.json", "wb") as handle:
            handle.truncate(3 * 1024**3)
        loaded = tc.load_path(folder, TODAY)
        self.assertIn("larger than", self.messages(loaded))

    def test_unreadable_file(self) -> None:
        if os.geteuid() == 0:
            self.skipTest("root reads everything")
        folder = self.folder()
        path = self.put(folder, rec())
        path.chmod(0)
        loaded = tc.load_path(folder, TODAY)
        self.assertIn("cannot be read", self.messages(loaded))

    def test_number_of_names_is_limited(self) -> None:
        folder = self.folder()
        old = tc.MAX_ENTRIES
        tc.MAX_ENTRIES = 3
        try:
            for i in range(4):
                (folder / f"f{i}.txt").write_text("x")
            with self.assertRaises(tc.InputProblem):
                tc.load_path(folder, TODAY)
        finally:
            tc.MAX_ENTRIES = old

    def test_number_of_records_is_limited(self) -> None:
        folder = self.folder()
        old = tc.MAX_RECORDS
        tc.MAX_RECORDS = 3
        try:
            self.put(folder, [rec()] * 4)
            with self.assertRaises(tc.InputProblem):
                tc.load_path(folder, TODAY)
        finally:
            tc.MAX_RECORDS = old

    def test_total_size_is_limited(self) -> None:
        folder = self.folder()
        old = tc.MAX_TOTAL_BYTES
        tc.MAX_TOTAL_BYTES = 100
        try:
            self.put(folder, [rec()], "a.json")
            self.put(folder, [rec()], "b.json")
            with self.assertRaises(tc.InputProblem):
                tc.load_path(folder, TODAY)
        finally:
            tc.MAX_TOTAL_BYTES = old

    def test_many_problems_are_counted_not_listed(self) -> None:
        folder = self.folder()
        for i in range(tc.MAX_PROBLEMS + 25):
            self.put(folder, b"{", f"bad{i}.json")
        loaded = tc.load_path(folder, TODAY)
        self.assertEqual(len(loaded.problems), tc.MAX_PROBLEMS)
        self.assertEqual(loaded.more_problems, 25)
        table = tc.build_table(loaded, TODAY)
        self.assertIn("... and 25 more", tc.render_problems(table))
        self.assertTrue(table.bad)

    def test_long_line(self) -> None:
        folder = self.folder()
        self.put(folder, b'[{"note": "' + b"a" * 500_000 + b'"}]', "long.json")
        loaded = tc.load_path(folder, TODAY)
        self.assertEqual(loaded.records, [])
        self.assertTrue(loaded.errors)


# --- swaps between the check of a file and its opening (simulated races) ------------------------


class Races(Tmp):
    def test_a_file_swapped_for_a_fifo_after_the_check_does_not_block(self) -> None:
        folder = self.folder()
        path = self.put(folder, rec(), "a.json")
        real_stat = os.stat

        def fake_stat(name, *args, **kw):  # type: ignore[no-untyped-def]
            result = real_stat(name, *args, **kw)
            if name == "a.json" and path.exists():
                path.unlink()
                os.mkfifo(path)
            return result

        tc.os.stat = fake_stat  # type: ignore[assignment]
        try:
            loaded = tc.load_path(folder, TODAY)
        finally:
            tc.os.stat = real_stat  # type: ignore[assignment]
        self.assertEqual(loaded.records, [])
        self.assertTrue(any("not a regular file" in p.message for p in loaded.problems))

    def test_a_file_swapped_for_a_link_after_the_check_is_not_read(self) -> None:
        folder = self.folder()
        path = self.put(folder, rec(), "a.json")
        secret = self.put(self.folder("other"), rec(feature="secret feature"), "s.json")
        real_stat = os.stat

        def fake_stat(name, *args, **kw):  # type: ignore[no-untyped-def]
            result = real_stat(name, *args, **kw)
            if name == "a.json" and not path.is_symlink():
                path.unlink()
                path.symlink_to(secret)
            return result

        tc.os.stat = fake_stat  # type: ignore[assignment]
        try:
            loaded = tc.load_path(folder, TODAY)
        finally:
            tc.os.stat = real_stat  # type: ignore[assignment]
        self.assertEqual(loaded.records, [])

    def test_a_file_that_grows_after_fstat_is_still_limited(self) -> None:
        folder = self.folder()
        path = self.put(folder, rec(), "a.json")
        real_read = os.read
        grown = {"done": False}

        def fake_read(fd, n):  # type: ignore[no-untyped-def]
            if not grown["done"]:
                grown["done"] = True
                with open(path, "ab") as handle:
                    handle.write(b" " * (tc.MAX_FILE_BYTES + 10))
            return real_read(fd, n)

        tc.os.read = fake_read  # type: ignore[assignment]
        try:
            loaded = tc.load_path(folder, TODAY)
        finally:
            tc.os.read = real_read  # type: ignore[assignment]
        self.assertTrue(grown["done"])
        self.assertEqual(loaded.records, [])
        self.assertTrue(
            any("larger than" in p.message or "changed" in p.message for p in loaded.problems)
        )


# --- the table --------------------------------------------------------------------------------


class TableRules(Tmp):
    def one(self, records: list[object], today: dt.date = TODAY) -> tc.Table:
        folder = self.folder(f"t{len(list(self.tmp.iterdir()))}")
        self.put(folder, records)
        return self.table(folder, today)

    def find(self, table: tc.Table, fmt: str, feature: str) -> tc.Row:
        found = [
            r
            for r in table.rows
            if r.format == fmt and tc.feature_key(r.feature) == tc.feature_key(feature)
        ]
        self.assertEqual(len(found), 1, (fmt, feature, [(r.format, r.feature) for r in table.rows]))
        return found[0]

    def test_empty_set_lists_every_format_as_not_checked(self) -> None:
        table = self.table(self.folder())
        self.assertEqual([r.format for r in table.rows], list(tc.FORMATS))
        for row in table.rows:
            self.assertEqual(row.result, tc.NOT_CHECKED)
            self.assertEqual(row.date, TODAY)
            self.assertFalse(row.checked)
        self.assertFalse(table.bad)
        md = tc.render_markdown(table, "uk")
        self.assertEqual(md.count("не перевірено"), 6)
        self.assertIn("Результатів поки немає.", md)
        self.assertIn("No results yet.", tc.render_markdown(table, "en"))

    def test_empty_list_file_is_a_problem(self) -> None:
        folder = self.folder()
        self.put(folder, [])
        table = self.table(folder)
        self.assertTrue(table.bad)

    def test_every_row_has_a_date(self) -> None:
        table = self.one([rec(), rec(format="odt", feature="styles", date="2026-01-01")])
        for row in table.rows:
            self.assertIsInstance(row.date, dt.date)
        for lang in tc.TABLE_LANGUAGES:
            md = tc.render_markdown(table, lang)
            body = [line for line in md.splitlines() if line.startswith("| .")]
            self.assertEqual(len(body), len(table.rows))
            for line in body:
                self.assertRegex(line.split("|")[5].strip(), r"^\d{4}-\d{2}-\d{2}$")
        for lang in tc.TABLE_LANGUAGES:
            for row in tc.table_json(table, lang)["rows"]:
                self.assertRegex(row["date"], r"^\d{4}-\d{2}-\d{2}$")

    def test_partial_and_fail_are_never_hidden(self) -> None:
        records = [
            rec(feature="a", result="partial"),
            rec(feature="b", result="fail"),
            rec(feature="c", result="pass", date="2026-12-12"),
            rec(feature="c", result="fail", date="2026-12-01"),
            rec(format="xlsx", feature="d", result="fail", date="2026-05-01"),
            rec(format="pptx", feature="e", result="partial", date="2027-01-01"),
        ]
        table = self.one(records)
        self.assertEqual(self.find(table, "docx", "a").result, "partial")
        self.assertEqual(self.find(table, "docx", "b").result, "fail")
        self.assertEqual(self.find(table, "docx", "c").result, "pass")  # newer pass replaces
        self.assertEqual(self.find(table, "xlsx", "d").result, "fail")
        self.assertTrue(self.find(table, "xlsx", "d").stale)
        self.assertEqual(self.find(table, "pptx", "e").result, "partial")
        md = tc.render_markdown(table, "en")
        self.assertIn("| fail* |", md)
        self.assertIn("partial?", md)

    def test_newest_date_wins_over_older_repeats(self) -> None:
        table = self.one([rec(result="fail", date="2026-12-01"), rec(result="pass")])
        row = self.find(table, "docx", "tables")
        self.assertEqual((row.result, row.date), ("pass", dt.date(2026, 12, 10)))
        self.assertFalse(row.conflict)
        self.assertFalse(table.bad)
        table = self.one([rec(result="pass", date="2026-12-01"), rec(result="fail")])
        self.assertEqual(self.find(table, "docx", "tables").result, "fail")

    def test_contradictory_results_on_the_same_day_are_a_conflict_shown_as_the_worst(self) -> None:
        for first, second, worst in (
            ("pass", "fail", "fail"),
            ("pass", "partial", "partial"),
            ("partial", "fail", "fail"),
            ("fail", "pass", "fail"),
        ):
            with self.subTest(first=first, second=second):
                table = self.one([rec(result=first), rec(result=second)])
                row = self.find(table, "docx", "tables")
                self.assertEqual(row.result, worst)
                self.assertTrue(row.conflict)
                self.assertTrue(table.bad)
                self.assertIn("conflict: .docx / tables", table.conflicts[0])
                self.assertIn(worst + "!", tc.render_markdown(table, "en"))

    def test_conflict_does_not_depend_on_the_order_in_files(self) -> None:
        a = self.one([rec(result="pass"), rec(result="fail")])
        b = self.one([rec(result="fail"), rec(result="pass")])
        self.assertEqual(tc.render_markdown(a), tc.render_markdown(b))
        self.assertEqual(a.conflicts, b.conflicts)

    def test_identical_repeats_are_not_a_conflict(self) -> None:
        table = self.one([rec(), rec(), rec(note="same")])
        self.assertFalse(self.find(table, "docx", "tables").conflict)
        self.assertFalse(table.bad)

    def test_older_contradiction_is_history_not_a_conflict(self) -> None:
        table = self.one(
            [
                rec(result="pass", date="2026-12-01"),
                rec(result="fail", date="2026-12-01"),
                rec(result="partial"),
            ]
        )
        row = self.find(table, "docx", "tables")
        self.assertEqual(row.result, "partial")
        self.assertFalse(row.conflict)

    def test_same_feature_in_different_case_or_with_look_alikes_is_one_row(self) -> None:
        table = self.one(
            [rec(feature="Tables", result="pass"), rec(feature="t\u0430bles", result="fail")]
        )
        rows = [r for r in table.rows if r.format == "docx"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].result, "fail")
        self.assertTrue(rows[0].conflict)

    def test_unknown_result_is_not_checked_and_is_a_problem(self) -> None:
        table = self.one([rec(result="maybe")])
        row = self.find(table, "docx", "tables")
        self.assertEqual(row.result, tc.NOT_CHECKED)
        self.assertTrue(row.checked)
        self.assertTrue(table.bad)
        self.assertIn("не перевірено", tc.render_markdown(table, "uk"))

    def test_unknown_newer_result_does_not_replace_an_older_fail(self) -> None:
        table = self.one(
            [rec(result="fail", date="2026-12-01"), rec(result="unknown", date="2026-12-12")]
        )
        row = self.find(table, "docx", "tables")
        self.assertEqual(row.result, "fail")
        self.assertEqual(row.date, dt.date(2026, 12, 1))

    def test_future_pass_does_not_replace_an_older_fail(self) -> None:
        table = self.one(
            [rec(result="fail", date="2026-12-01"), rec(result="pass", date="2027-03-01")]
        )
        row = self.find(table, "docx", "tables")
        self.assertEqual(row.result, "fail")
        self.assertEqual(row.date, dt.date(2026, 12, 1))
        self.assertTrue(table.bad)

    def test_future_fail_is_not_hidden_by_an_older_pass(self) -> None:
        table = self.one(
            [rec(result="pass", date="2026-12-01"), rec(result="fail", date="2027-03-01")]
        )
        row = self.find(table, "docx", "tables")
        self.assertEqual(row.result, "fail")
        self.assertTrue(row.future)
        self.assertIn("fail?", tc.render_markdown(table, "en"))

    def test_future_partial_does_not_replace_an_older_fail(self) -> None:
        table = self.one(
            [rec(result="fail", date="2026-12-01"), rec(result="partial", date="2027-03-01")]
        )
        self.assertEqual(self.find(table, "docx", "tables").result, "fail")

    def test_only_future_results_are_shown_marked(self) -> None:
        table = self.one([rec(result="pass", date="2027-03-01")])
        row = self.find(table, "docx", "tables")
        self.assertTrue(row.future)
        self.assertEqual(row.date, dt.date(2027, 3, 1))
        self.assertTrue(table.bad)
        self.assertIn("pass?", tc.render_markdown(table, "en"))

    def test_future_date_makes_exit_1(self) -> None:
        folder = self.folder()
        self.put(folder, rec(date="2026-12-17"))
        code, _, err = self.run_cli("table", str(folder), "--today", "2026-12-16")
        self.assertEqual(code, 1)
        self.assertIn("in the future", err)

    def test_stale_after_90_days_exactly(self) -> None:
        day = dt.date(2026, 12, 16)
        table = self.one(
            [
                rec(date=(day - dt.timedelta(days=90)).isoformat(), feature="a"),
                rec(date=(day - dt.timedelta(days=91)).isoformat(), feature="b"),
            ]
        )
        self.assertFalse(self.find(table, "docx", "a").stale)
        self.assertTrue(self.find(table, "docx", "b").stale)
        md = tc.render_markdown(table, "en")
        self.assertIn("older than 90 days", md)

    def test_stale_is_not_a_problem(self) -> None:
        table = self.one([rec(date="2025-01-01")])
        self.assertTrue(self.find(table, "docx", "tables").stale)
        self.assertFalse(table.bad)

    def test_formats_without_results_get_a_not_checked_row(self) -> None:
        table = self.one([rec(format="docx"), rec(format="docx", feature="x")])
        placeholders = [r for r in table.rows if not r.checked]
        self.assertEqual([r.format for r in placeholders], ["xlsx", "pptx", "odt", "ods", "odp"])
        self.assertEqual(len([r for r in table.rows if r.format == "docx"]), 2)

    def test_different_versions_same_day_same_result_is_a_note(self) -> None:
        table = self.one([rec(tinta_version="0.9.0"), rec(tinta_version="0.9.1")])
        self.assertFalse(table.bad)
        self.assertTrue(any("different Tinta versions" in p.message for p in table.problems))

    def test_rows_are_ordered_by_format_then_feature(self) -> None:
        table = self.one(
            [
                rec(format="odp", feature="b"),
                rec(format="docx", feature="z"),
                rec(format="docx", feature="a"),
                rec(format="xlsx", feature="m"),
            ]
        )
        order = [(r.format, r.feature) for r in table.rows if r.checked]
        self.assertEqual(order, [("docx", "a"), ("docx", "z"), ("xlsx", "m"), ("odp", "b")])

    def test_too_many_rows_is_a_problem(self) -> None:
        old = tc.MAX_ROWS
        tc.MAX_ROWS = 2
        try:
            table = self.one([rec(feature=f"f{i}") for i in range(3)])
            self.assertTrue(table.bad)
            self.assertTrue(any("more than 2 rows" in p.message for p in table.problems))
        finally:
            tc.MAX_ROWS = old


# --- public text: languages, honesty of words, escaping ---------------------------------------


class PublicText(Tmp):
    def sample(self) -> tc.Table:
        folder = self.folder()
        self.put(
            folder,
            [
                rec(),
                rec(feature="footnotes", result="partial", note="endnotes lost"),
                rec(format="xlsx", feature="charts", result="fail"),
            ],
        )
        return self.table(folder)

    def test_ukrainian_and_english_tables(self) -> None:
        table = self.sample()
        uk = tc.render_markdown(table, "uk")
        en = tc.render_markdown(table, "en")
        self.assertIn("# Сумісність Tinta з форматами документів", uk)
        self.assertIn("| Формат | Функція | Результат |", uk)
        for word in ("проходить", "частково", "не проходить", "не перевірено"):
            self.assertIn(word, uk)
        self.assertIn("# Document format compatibility of Tinta", en)
        for word in ("| pass |", "| partial |", "| fail |", "not checked"):
            self.assertIn(word, en)

    def test_spanish_is_marked_as_a_draft(self) -> None:
        table = self.sample()
        es = tc.render_markdown(table, "es")
        self.assertIn("Borrador", es)
        self.assertTrue(tc.table_json(table, "es")["draft"])
        self.assertFalse(tc.table_json(table, "uk")["draft"])
        self.assertNotIn("Borrador", tc.render_markdown(table, "en"))

    def test_json_for_the_site(self) -> None:
        table = self.sample()
        data = tc.table_json(table, "uk")
        self.assertEqual(data["language"], "uk")
        self.assertEqual(data["formats"], list(tc.FORMATS))
        row = [r for r in data["rows"] if r["feature"] == "footnotes"][0]
        self.assertEqual(row["result"], "partial")
        self.assertEqual(row["result_label"], "частково")
        self.assertEqual(row["note"], "endnotes lost")
        json.dumps(data)
        text = tc.render_json(data)
        self.assertTrue(text.isascii())

    def test_headings_name_formats_by_extension_only(self) -> None:
        table = self.sample()
        for lang in tc.TABLE_LANGUAGES:
            md = tc.render_markdown(table, lang)
            head = [
                line
                for line in md.splitlines()
                if line.startswith("| ") and not line.startswith("| .")
            ][0]
            self.assertIsNone(tc.product_name(head))
            self.assertIsNone(tc.marketing_word(head))
            for line in md.splitlines():
                if line.startswith("#"):
                    self.assertIsNone(tc.product_name(line))
            for fmt in tc.FORMATS:
                self.assertIn(f"| .{fmt} |", md)

    def test_generated_text_has_no_marketing_words(self) -> None:
        for lang in tc.TABLE_LANGUAGES:
            for text in tc.TEXT[lang].values():
                self.assertIsNone(tc.marketing_word(text), (lang, text))
                self.assertIsNone(tc.product_name(text), (lang, text))

    def test_markdown_and_html_injection_in_cells_is_escaped(self) -> None:
        folder = self.folder()
        tick = chr(96)
        hostile = (
            "<script>alert(1)<\\/script> | [x](http://e.example) **b** "
            + tick
            + "c"
            + tick
            + " &amp; ~~s~~"
        )
        self.put(
            folder,
            [
                rec(feature="a|b <img src=x>", note=hostile, tinta_version="1|2"),
                rec(feature="ok", note="<b>bold</b>"),
            ],
        )
        md = tc.render_markdown(self.table(folder), "en")
        self.assertNotRegex(md, r"(?<!\\)<")
        self.assertNotRegex(md, r"(?<!\\)>")
        self.assertNotIn(tick + "c" + tick, md)
        self.assertIn("\\<script\\>", md)
        self.assertIn("a\\|b", md)
        self.assertIn("1\\|2", md)
        for line in md.splitlines():
            if line.startswith("| ."):
                bars = len(
                    [
                        i
                        for i, ch in enumerate(line)
                        if ch == "|" and (i == 0 or line[i - 1] != "\\")
                    ]
                )
                self.assertEqual(bars, 7, line)

    def test_markdown_links_and_images_are_escaped(self) -> None:
        folder = self.folder()
        self.put(folder, rec(note="![img](x) [link](y)"))
        md = tc.render_markdown(self.table(folder), "en")
        self.assertNotIn("[img]", md)
        self.assertNotIn("[link]", md)

    def test_marketing_note_is_left_out_and_is_a_problem(self) -> None:
        folder = self.folder()
        self.put(folder, rec(note="the best support for tables", result="partial"))
        table = self.table(folder)
        self.assertTrue(table.bad)
        row = [r for r in table.rows if r.feature == "tables"][0]
        self.assertEqual(row.result, "partial")
        self.assertTrue(row.note_left_out)
        md = tc.render_markdown(table, "en")
        self.assertNotIn("best", md)
        self.assertIn("note left out", md)
        self.assertIn("partial", md)

    def test_marketing_feature_is_replaced_but_the_result_stays(self) -> None:
        folder = self.folder()
        self.put(folder, rec(feature="perfect tables", result="fail"))
        table = self.table(folder)
        md = tc.render_markdown(table, "uk")
        self.assertNotIn("perfect", md)
        self.assertIn("функцію не показано", md)
        self.assertIn("не проходить", md)
        self.assertTrue(table.bad)

    def test_product_name_in_feature_is_replaced_in_the_public_table(self) -> None:
        folder = self.folder()
        self.put(folder, rec(feature="opening Word files", result="fail"))
        table = self.table(folder)
        for lang in tc.TABLE_LANGUAGES:
            self.assertNotIn("Word", tc.render_markdown(table, lang))
            self.assertNotIn("Word", json.dumps(tc.table_json(table, lang)))
        self.assertTrue(table.bad)

    def test_product_name_in_note_is_reported(self) -> None:
        folder = self.folder()
        self.put(folder, rec(note="differs from LibreOffice"))
        table = self.table(folder)
        self.assertTrue(table.bad)
        self.assertTrue(any("names another product" in p.message for p in table.problems))

    def test_private_looking_notes_are_left_out(self) -> None:
        home = "/ho" + "me/" + "invented-person" + "/file.docx"
        mail = "nobody" + "@" + "example" + ".invalid"
        token = "A1b2" * 9
        for note in (f"saved to {home}", f"sent by {mail}", f"id {token}"):
            with self.subTest(note=note):
                folder = self.folder(f"p{len(list(self.tmp.iterdir()))}")
                self.put(folder, rec(note=note))
                table = self.table(folder)
                self.assertTrue(table.bad)
                md = tc.render_markdown(table, "en")
                self.assertNotIn(note.split()[-1], md)
                self.assertIn("note left out", md)

    def test_plain_notes_stay(self) -> None:
        folder = self.folder()
        self.put(folder, rec(note="endnotes lost; see 1.2"))
        md = tc.render_markdown(self.table(folder), "en")
        self.assertIn("endnotes lost; see 1.2", md)


# --- the command line -----------------------------------------------------------------------


class Cli(Tmp):
    def good(self) -> Path:
        folder = self.folder()
        self.put(folder, [rec(), rec(feature="footnotes", result="partial")])
        return folder

    def test_switched_off_by_default(self) -> None:
        folder = self.good()
        for env in ({}, {tc.ENV_FLAG: ""}, {tc.ENV_FLAG: "0"}, {tc.ENV_FLAG: "off"}):
            for cmd in ("validate", "table"):
                code, out, err = self.run_cli(cmd, str(folder), env=env)
                self.assertEqual(code, 2)
                self.assertEqual(out, "")
                self.assertIn("switched off", err)
        out = self.folder("pub")
        code, _, _ = self.run_cli("publish", str(folder), "--out-dir", str(out), env={})
        self.assertEqual(code, 2)
        self.assertEqual(list(out.iterdir()), [])

    def test_switch_values_that_turn_it_on(self) -> None:
        for value in ("1", "true", "YES", "on", " 1 "):
            self.assertTrue(tc.enabled({tc.ENV_FLAG: value}), value)
        for value in ("", "0", "off", "no", "2", "enabled"):
            self.assertFalse(tc.enabled({tc.ENV_FLAG: value}), value)

    def test_the_real_script_respects_the_switch(self) -> None:
        folder = self.good()
        proc = self.run_proc("table", str(folder))
        self.assertEqual(proc.returncode, 2)
        proc = self.run_proc("table", str(folder), "--today", "2026-12-16", env={tc.ENV_FLAG: "1"})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("| .docx |", proc.stdout)
        proc = self.run_proc("--help")
        self.assertEqual(proc.returncode, 0)
        proc = self.run_proc("schema")
        self.assertEqual(proc.returncode, 0)

    def test_help_and_schema_work_while_switched_off(self) -> None:
        self.assertEqual(self.run_cli("--help", env={})[0], 0)
        self.assertEqual(self.run_cli("schema", env={})[0], 0)

    def test_wrong_calls_are_exit_2(self) -> None:
        folder = self.good()
        for args in (
            (),
            ("unknown",),
            ("table",),
            ("table", str(folder), "--format", "html"),
            ("table", str(folder), "--lang", "de"),
            ("table", str(folder), "--today", "2026-02-30"),
            ("table", str(folder), "--today", "yesterday"),
            ("validate", str(folder), "--lang-messages", "xx"),
            ("publish", str(folder)),
            ("table", str(folder), "--wat"),
        ):
            with self.subTest(args=args):
                code, _, _ = self.run_cli(*args)
                self.assertEqual(code, 2)

    def test_missing_input_is_exit_1(self) -> None:
        code, _, err = self.run_cli("table", str(self.tmp / "nope"))
        self.assertEqual(code, 1)
        self.assertIn("not a file or a directory", err)

    def test_hostile_argument_is_not_echoed_raw(self) -> None:
        code, _, err = self.run_cli("table", "--format", "x\x1b[31m\u202e")
        self.assertEqual(code, 2)
        self.assertNotIn("\x1b", err)
        self.assertNotIn("\u202e", err)

    def test_languages_of_the_table(self) -> None:
        folder = self.good()
        for lang, marker in (("uk", "Сумісність"), ("en", "Document format"), ("es", "Borrador")):
            code, out, _ = self.run_cli(
                "table", str(folder), "--lang", lang, "--today", "2026-12-16"
            )
            self.assertEqual(code, 0)
            self.assertIn(marker, out)
        code, out, _ = self.run_cli("table", str(folder), "--lang", "all", "--today", "2026-12-16")
        for marker in ("Сумісність", "Document format", "Borrador"):
            self.assertIn(marker, out)
        code, out, _ = self.run_cli(
            "table", str(folder), "--lang", "all", "--format", "json", "--today", "2026-12-16"
        )
        self.assertEqual(set(json.loads(out)), {"uk", "en", "es"})
        code, out, _ = self.run_cli(
            "table", str(folder), "--format", "json", "--lang", "uk", "--today", "2026-12-16"
        )
        self.assertEqual(json.loads(out)["language"], "uk")

    def test_problems_give_exit_1_but_the_table_is_still_printed(self) -> None:
        folder = self.good()
        self.put(folder, b"{", "bad.json")
        code, out, err = self.run_cli("table", str(folder), "--today", "2026-12-16")
        self.assertEqual(code, 1)
        self.assertIn("| .docx |", out)
        self.assertIn("bad.json", err)
        code, out, _ = self.run_cli("validate", str(folder), "--today", "2026-12-16")
        self.assertEqual(code, 1)
        self.assertIn("bad.json", out)

    def test_conflict_is_exit_1_in_validate(self) -> None:
        folder = self.good()
        self.put(folder, rec(result="fail"))
        code, out, _ = self.run_cli("validate", str(folder), "--today", "2026-12-16")
        self.assertEqual(code, 1)
        self.assertIn("conflict:", out)

    def test_output_file_is_new_and_never_a_link(self) -> None:
        folder = self.good()
        target = self.tmp / "out.md"
        code, out, _ = self.run_cli("table", str(folder), "--output", str(target))
        self.assertEqual(code, 0)
        self.assertEqual(out, "")
        self.assertIn("| .docx |", target.read_text())
        before = target.read_text()
        code, _, err = self.run_cli("table", str(folder), "--output", str(target))
        self.assertEqual(code, 2)
        self.assertEqual(target.read_text(), before)
        victim = self.tmp / "victim.txt"
        victim.write_text("keep")
        link = self.tmp / "link.md"
        link.symlink_to(victim)
        code, _, _ = self.run_cli("table", str(folder), "--output", str(link))
        self.assertEqual(code, 2)
        self.assertEqual(victim.read_text(), "keep")
        dangling = self.tmp / "dangling.md"
        dangling.symlink_to(self.tmp / "nowhere")
        code, _, _ = self.run_cli("table", str(folder), "--output", str(dangling))
        self.assertEqual(code, 2)
        self.assertFalse((self.tmp / "nowhere").exists())

    def test_publish_writes_six_files(self) -> None:
        folder = self.good()
        out = self.folder("pub")
        code, text, _ = self.run_cli(
            "publish", str(folder), "--out-dir", str(out), "--today", "2026-12-16"
        )
        self.assertEqual(code, 0, text)
        names = sorted(p.name for p in out.iterdir())
        self.assertEqual(
            names,
            [
                "table-en.json",
                "table-en.md",
                "table-es.json",
                "table-es.md",
                "table-uk.json",
                "table-uk.md",
            ],
        )
        self.assertIn("Сумісність", (out / "table-uk.md").read_text())
        self.assertEqual(json.loads((out / "table-en.json").read_text())["language"], "en")
        code, _, err = self.run_cli("publish", str(folder), "--out-dir", str(out))
        self.assertEqual(code, 2)
        self.assertIn("already exist", err)

    def test_publish_refuses_bad_output_directories(self) -> None:
        folder = self.good()
        code, _, _ = self.run_cli("publish", str(folder), "--out-dir", str(self.tmp / "none"))
        self.assertEqual(code, 2)
        f = self.tmp / "file"
        f.write_text("x")
        code, _, _ = self.run_cli("publish", str(folder), "--out-dir", str(f))
        self.assertEqual(code, 2)
        out = self.folder("pub")
        link = self.tmp / "outlink"
        link.symlink_to(out)
        code, _, _ = self.run_cli("publish", str(folder), "--out-dir", str(link))
        self.assertEqual(code, 2)
        self.assertEqual(list(out.iterdir()), [])

    def test_publish_with_problems_writes_but_exits_1(self) -> None:
        folder = self.good()
        self.put(folder, rec(result="fail"))
        out = self.folder("pub")
        code, _, err = self.run_cli(
            "publish", str(folder), "--out-dir", str(out), "--today", "2026-12-16"
        )
        self.assertEqual(code, 1)
        self.assertIn("conflict", err)
        self.assertEqual(len(list(out.iterdir())), 6)

    def test_publish_does_not_follow_a_link_named_like_a_table(self) -> None:
        folder = self.good()
        out = self.folder("pub")
        victim = self.tmp / "victim"
        victim.write_text("keep")
        (out / "table-es.json").symlink_to(victim)
        code, _, _ = self.run_cli("publish", str(folder), "--out-dir", str(out))
        self.assertEqual(code, 2)
        self.assertEqual(victim.read_text(), "keep")
        self.assertEqual(sorted(p.name for p in out.iterdir()), ["table-es.json"])

    def test_default_today_is_utc_today(self) -> None:
        folder = self.folder()
        self.put(folder, rec(date="2026-12-10"))
        code, out, _ = self.run_cli("table", str(folder), "--format", "json")
        self.assertEqual(code, 0)
        today = dt.datetime.now(dt.UTC).date().isoformat()
        self.assertEqual(json.loads(out)["table_date"], today)


# --- languages of the messages --------------------------------------------------------------


def write_mo(path: Path, catalog: dict[str, str]) -> None:
    """A .mo file (the format msgfmt writes), so the real gettext lookup is tested."""
    catalog = {"": "Content-Type: text/plain; charset=UTF-8\n", **catalog}
    keys = sorted(catalog)
    ids = strs = b""
    offsets = []
    for key in keys:
        kb, vb = key.encode(), catalog[key].encode()
        offsets.append((len(ids), len(kb), len(strs), len(vb)))
        ids += kb + b"\0"
        strs += vb + b"\0"
    keystart = 7 * 4 + 16 * len(keys)
    valuestart = keystart + len(ids)
    koffsets: list[int] = []
    voffsets: list[int] = []
    for o1, l1, o2, l2 in offsets:
        koffsets += [l1, o1 + keystart]
        voffsets += [l2, o2 + valuestart]
    data = struct.pack("Iiiiiii", 0x950412DE, 0, len(keys), 7 * 4, 7 * 4 + len(keys) * 8, 0, 0)
    data += struct.pack(f"{len(koffsets)}i", *koffsets) + struct.pack(
        f"{len(voffsets)}i", *voffsets
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data + ids + strs)


def msgids_of_source() -> list[str]:
    tree = ast.parse(TOOL.read_text(encoding="utf-8"))
    ids = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "N_"
            and node.args
            and isinstance(node.args[0], ast.Constant)
        ):
            ids.append(node.args[0].value)
    return ids


class Languages(Tmp):
    def test_every_message_is_a_marked_constant(self) -> None:
        ids = msgids_of_source()
        self.assertGreater(len(ids), 40)
        names = [n for n in dir(tc) if n.startswith("M_")]
        self.assertEqual(sorted(getattr(tc, n) for n in names), sorted(ids))
        self.assertEqual(len(ids), len(set(ids)))

    def test_fifteen_languages(self) -> None:
        self.assertEqual(len(tc.LANGUAGES), 15)
        self.assertEqual(tc.LANGUAGES[:3], ("uk", "en", "es"))
        folder = self.folder()
        self.put(folder, b"{", "bad.json")
        locale = self.tmp / "locale"
        for lang in tc.LANGUAGES:
            with self.subTest(lang=lang):
                write_mo(
                    locale / lang / "LC_MESSAGES" / f"{tc.DOMAIN}.mo",
                    {m: f"[{lang}] {m}" for m in msgids_of_source()},
                )
                code, out, _ = self.run_cli(
                    "validate",
                    str(folder),
                    "--lang-messages",
                    lang,
                    "--localedir",
                    str(locale),
                    "--today",
                    "2026-12-16",
                )
                self.assertEqual(code, 1)
                self.assertIn(f"[{lang}] ", out)

    def test_broken_translation_falls_back_to_english(self) -> None:
        folder = self.folder()
        self.put(folder, rec())
        locale = self.tmp / "locale"
        write_mo(
            locale / "uk" / "LC_MESSAGES" / f"{tc.DOMAIN}.mo", {tc.M_SUMMARY: "{records} {wrong} {"}
        )
        code, out, _ = self.run_cli(
            "validate",
            str(folder),
            "--lang-messages",
            "uk",
            "--localedir",
            str(locale),
            "--today",
            "2026-12-16",
        )
        self.assertEqual(code, 0)
        self.assertIn("1 results from 1 files", out)

    def test_without_catalogue_english_is_used(self) -> None:
        t = tc.Translator("uk", str(self.tmp / "none"))
        self.assertEqual(t(tc.M_MORE, count=3), "... and 3 more")
        self.assertIsInstance(gettext.NullTranslations(), gettext.NullTranslations)

    def test_public_table_language_does_not_depend_on_catalogues(self) -> None:
        folder = self.folder()
        self.put(folder, rec())
        locale = self.tmp / "locale"
        write_mo(
            locale / "uk" / "LC_MESSAGES" / f"{tc.DOMAIN}.mo",
            {m: "CHANGED" for m in msgids_of_source()},
        )
        code, out, _ = self.run_cli(
            "table",
            str(folder),
            "--lang",
            "uk",
            "--lang-messages",
            "uk",
            "--localedir",
            str(locale),
            "--today",
            "2026-12-16",
        )
        self.assertEqual(code, 0)
        self.assertNotIn("CHANGED", out)
        self.assertIn("Сумісність", out)


class Gaps(Tmp):
    def test_left_out_note_is_not_in_the_json_either(self) -> None:
        folder = self.folder()
        self.put(folder, [rec(note="the best support"), rec(feature="b", note="fine")])
        table = self.table(folder)
        for lang in tc.TABLE_LANGUAGES:
            text = tc.render_json(tc.table_json(table, lang))
            self.assertNotIn("best", text)
            self.assertIn("fine", text)

    def test_single_file_swapped_for_a_link_after_the_check_is_not_read(self) -> None:
        path = self.put(self.folder(), rec(), "a.json")
        secret = self.put(self.folder("other"), rec(feature="secret feature"), "s.json")
        real_lstat = os.lstat
        done = {"v": False}

        def fake_lstat(p, *args, **kw):  # type: ignore[no-untyped-def]
            result = real_lstat(p, *args, **kw)
            if not done["v"] and Path(p) == path:
                done["v"] = True
                path.unlink()
                path.symlink_to(secret)
            return result

        tc.os.lstat = fake_lstat  # type: ignore[assignment]
        try:
            loaded = tc.load_path(path, TODAY)
        finally:
            tc.os.lstat = real_lstat  # type: ignore[assignment]
        self.assertTrue(done["v"])
        self.assertEqual(loaded.records, [])

    def test_single_file_symlink_is_refused(self) -> None:
        target = self.put(self.folder(), rec(), "a.json")
        link = self.tmp / "l.json"
        link.symlink_to(target)
        with self.assertRaises(tc.InputProblem):
            tc.load_path(link, TODAY)


# --- hostile corpus and random damage -----------------------------------------------------------

CORPUS: list[tuple[str, bytes]] = [
    ("long line", b'{"note": "' + b"a" * 900_000 + b'"}'),
    ("long key", b'{"' + b"k" * 500_000 + b'": 1}'),
    ("long feature", json.dumps([rec(feature="x" * 100_000)]).encode()),
    ("nesting 10000", b"[" * 10_000 + b"]" * 10_000),
    ("nesting 5000 objects", b'{"results": ' * 5_000 + b"[]" + b"}" * 5_000),
    ("repeated keys", b'{"format": "docx", "format": "xlsx"}'),
    (
        "repeated result",
        b'[{"format":"docx","feature":"a","tinta_version":"1","result":"fail",'
        b'"result":"pass","date":"2026-12-01"}]',
    ),
    ("NUL", b'{"format": "docx"}\x00'),
    ("UTF-16", json.dumps([rec()]).encode("utf-16")),
    ("latin-1", b'[{"feature": "caf\xe9"}]'),
    ("NaN", b'[{"feature": NaN}]'),
    ("Infinity", b"[Infinity]"),
    ("huge number", b'[{"feature": ' + b"9" * 100_000 + b"}]"),
    ("bidi in feature", json.dumps([rec(feature="tab\u202eles")]).encode()),
    ("look-alike format", json.dumps([rec(format="d\u043ecx")]).encode()),
    ("look-alike result", json.dumps([rec(result="p\u0430ss")]).encode()),
    ("zero width", json.dumps([rec(feature="ta\u200bbles")]).encode()),
    ("lone surrogate", b'[{"feature": "\\ud800"}]'),
    ("not JSON", b"hello"),
    ("empty", b""),
    ("truncated", b'[{"format": "docx"'),
    ("array of junk", b"[1, 2, [3], null, true, {}]"),
    ("html in note", json.dumps([rec(note="<script>x<\\/script>")]).encode()),
    ("markdown in feature", json.dumps([rec(feature="| a | b | <b>c</b>")]).encode()),
    ("object", b"{}"),
    ("results not list", b'{"results": 5}'),
]


class Corpus(Tmp):
    def test_corpus_never_crashes_and_never_gives_a_traceback(self) -> None:
        for name, data in CORPUS:
            with self.subTest(case=name):
                folder = self.folder(f"c{len(list(self.tmp.iterdir()))}")
                self.put(folder, data, "c.json")
                self.put(folder, [rec(result="fail", feature="kept")], "good.json")
                for cmd in ("validate", "table"):
                    proc = self.run_proc(
                        cmd, str(folder), "--today", "2026-12-16", env={tc.ENV_FLAG: "1"}
                    )
                    self.assertIn(proc.returncode, (0, 1), (name, proc.stderr))
                    self.assertNotIn("Traceback", proc.stderr)
                    self.assertNotIn("Traceback", proc.stdout)
                proc = self.run_proc(
                    "table",
                    str(folder / "c.json"),
                    "--format",
                    "json",
                    "--lang",
                    "all",
                    "--today",
                    "2026-12-16",
                    env={tc.ENV_FLAG: "1"},
                )
                self.assertIn(proc.returncode, (0, 1), (name, proc.stderr))
                self.assertNotIn("Traceback", proc.stderr)
                json.loads(proc.stdout)

    def test_bad_record_never_hides_a_good_fail(self) -> None:
        for name, data in CORPUS:
            with self.subTest(case=name):
                folder = self.folder(f"c{len(list(self.tmp.iterdir()))}")
                self.put(folder, data, "c.json")
                self.put(folder, [rec(result="fail", feature="kept")], "good.json")
                table = self.table(folder)
                kept = [r for r in table.rows if r.feature == "kept"]
                self.assertEqual(len(kept), 1)
                self.assertEqual(kept[0].result, "fail")

    def test_random_damage_never_crashes(self) -> None:
        rng = random.Random(180)
        base = json.dumps(
            [rec(), rec(feature="b", result="fail", note="n"), rec(format="ods", result="partial")]
        ).encode()
        for _ in range(400):
            data = bytearray(base)
            for _ in range(rng.randint(1, 4)):
                if not data:
                    break
                pos = rng.randrange(len(data))
                op = rng.randrange(3)
                if op == 0:
                    data[pos] = rng.randrange(256)
                elif op == 1:
                    del data[pos : pos + rng.randint(1, 5)]
                else:
                    data[pos:pos] = bytes([rng.randrange(256)]) * rng.randint(1, 3)
            folder = self.folder("d")
            for old in folder.iterdir():
                old.unlink()
            self.put(folder, bytes(data), "d.json")
            try:
                table = self.table(folder)
                for lang in tc.TABLE_LANGUAGES:
                    tc.render_markdown(table, lang)
                    tc.render_json(tc.table_json(table, lang))
            except tc.InputProblem:
                pass

    def test_random_records_that_pass_are_sound(self) -> None:
        rng = random.Random(181)
        choices: dict[str, list[object]] = {
            "format": ["docx", "xlsx", "odp", "DOCX", "d\u043ecx", 1, None],
            "feature": ["tables", "Charts", "", " x", "a\nb", "perfect", 5],
            "tinta_version": ["0.9", "", "1 "],
            "result": ["pass", "partial", "fail", "unknown", "PASS", None],
            "note": ["", "ok", "<b>", "the best", 7],
            "date": ["2026-12-01", "2027-01-01", "2026-02-30", "x"],
        }
        for _ in range(600):
            data = {k: rng.choice(v) for k, v in choices.items() if rng.random() < 0.9}
            record, errors, _ = tc.validate_record(data, TODAY)
            if record is None:
                self.assertTrue(errors)
                continue
            self.assertEqual(errors, [])
            self.assertIn(record.format, tc.FORMATS)
            self.assertIn(record.result, (*tc.RESULTS, tc.NOT_CHECKED))
            self.assertIsInstance(record.date, dt.date)
            self.assertFalse(tc.has_bad_chars(record.feature + record.note))


# --- the source itself --------------------------------------------------------------------------


class Source(unittest.TestCase):
    def test_licence_and_shebang(self) -> None:
        for path in (TOOL, Path(__file__).resolve()):
            lines = path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(lines[0], "#!/usr/bin/env python3")
            self.assertEqual(lines[1], "# SPDX-License-Identifier: GPL-3.0-or-later")

    def test_only_stdlib_and_no_network_or_processes(self) -> None:
        tree = ast.parse(TOOL.read_text(encoding="utf-8"))
        mods = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                mods |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module:
                mods.add(node.module.split(".")[0])
        self.assertLessEqual(mods, set(sys.stdlib_module_names), mods)
        self.assertFalse(mods & {"subprocess", "socket", "urllib", "http", "ctypes"})

    def test_limits_exist(self) -> None:
        for name in (
            "MAX_FILE_BYTES",
            "MAX_TOTAL_BYTES",
            "MAX_DEPTH",
            "MAX_RECORDS",
            "MAX_PER_FILE",
            "MAX_ENTRIES",
            "MAX_PROBLEMS",
            "MAX_ROWS",
        ):
            self.assertGreater(getattr(tc, name), 0)
        self.assertEqual(tc.STALE_DAYS, 90)
        source = TOOL.read_text(encoding="utf-8")
        self.assertIn("O_NOFOLLOW", source)
        self.assertIn("O_NONBLOCK", source)
        self.assertIn("O_EXCL", source)


if __name__ == "__main__":
    unittest.main()
