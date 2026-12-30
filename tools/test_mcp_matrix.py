#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/mcp_matrix.py (MCP client compatibility matrix).

Run: python3 tools/test_mcp_matrix.py
"""

from __future__ import annotations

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
import time
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import mcp_matrix as mm  # noqa: E402

TOOL = HERE / "mcp_matrix.py"
TODAY = dt.date(2026, 12, 16)
ON = {"VILNA_MCP_MATRIX": "1"}


def rec(**kw: object) -> dict[str, object]:
    base: dict[str, object] = {
        "client": "Cursor",
        "client_version": "1.7.0",
        "server_version": "0.3.0",
        "scenario": "tools/list",
        "result": "pass",
        "reason": "made-up result",
        "date": "2026-12-15",
    }
    base.update(kw)
    return base


class Tmp(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="d183-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.n = 0

    def folder(self, name: str = "results") -> Path:
        path = self.tmp / name
        path.mkdir(exist_ok=True)
        return path

    def put(self, folder: Path, doc: object, name: str | None = None) -> Path:
        self.n += 1
        path = folder / (name or f"r{self.n}.json")
        path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        return path

    def raw(self, folder: Path, data: bytes, name: str) -> Path:
        path = folder / name
        path.write_bytes(data)
        return path

    def load(self, folder: Path) -> mm.Loaded:
        return mm.load_directory(folder, TODAY)

    def matrix(self, folder: Path) -> mm.Matrix:
        return mm.build_matrix(self.load(folder), TODAY)

    def run_cli(self, *args: str, env: dict[str, str] | None = ON) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = mm.main(list(args), env=env)
        return code, out.getvalue(), err.getvalue()


# --- the schema and the validator ---------------------------------------------------------


class Schema(unittest.TestCase):
    def test_schema_has_exactly_the_fields_of_the_task(self) -> None:
        props = set(mm.RESULT_SCHEMA["properties"])
        self.assertEqual(
            props,
            {"client", "client_version", "server", "server_version", "scenario", "result",
             "reason", "date"},
        )
        self.assertEqual(
            set(mm.RESULT_SCHEMA["required"]),
            {"client", "client_version", "server_version", "scenario", "result", "date"},
        )
        self.assertIs(mm.RESULT_SCHEMA["additionalProperties"], False)
        self.assertEqual(mm.RESULT_SCHEMA["properties"]["result"]["enum"],
                         ["pass", "partial", "fail", "skip"])

    def test_schema_is_json_and_printed_by_the_command(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = mm.main(["schema"], env={})
        self.assertEqual(code, 0)
        doc = json.loads(out.getvalue())
        self.assertEqual(doc["$defs"]["record"]["properties"]["date"]["format"], "date")

    def test_a_good_record_passes(self) -> None:
        record, errors, warnings = mm.validate_record(rec(), TODAY)
        self.assertEqual((errors, warnings), ([], []))
        assert record is not None
        self.assertEqual(record.client, "cursor")
        self.assertEqual(record.server, "bridge")

    def test_every_required_field_is_required(self) -> None:
        for name in mm.RESULT_SCHEMA["required"]:
            with self.subTest(name=name):
                obj = rec()
                del obj[name]
                record, errors, _ = mm.validate_record(obj, TODAY)
                self.assertIsNone(record)
                self.assertTrue(any(name in e for e in errors))

    def test_optional_fields_may_be_left_out(self) -> None:
        obj = rec()
        del obj["reason"]
        record, errors, _ = mm.validate_record(obj, TODAY)
        self.assertEqual(errors, [])
        assert record is not None
        self.assertEqual(record.reason, "")

    def test_unknown_field_is_refused(self) -> None:
        record, errors, _ = mm.validate_record(rec(hostname="made-up"), TODAY)
        self.assertIsNone(record)
        self.assertIn("unknown field hostname", errors)

    def test_unknown_field_with_hostile_name_is_shown_escaped(self) -> None:
        _, errors, _ = mm.validate_record({**rec(), "a\u202eb": 1}, TODAY)
        self.assertTrue(any("\\u202e" in e for e in errors))
        self.assertFalse(any("\u202e" in e for e in errors))

    def test_result_must_be_one_of_four(self) -> None:
        for bad in ("PASS", "ok", "", "passed", 1, None, True, ["pass"]):
            with self.subTest(bad=bad):
                record, _, _ = mm.validate_record(rec(result=bad), TODAY)
                self.assertIsNone(record)
        for good in ("pass", "partial", "fail", "skip"):
            record, errors, _ = mm.validate_record(rec(result=good), TODAY)
            self.assertEqual(errors, [])

    def test_dates(self) -> None:
        for bad in ("2026-02-30", "2026-13-01", "16.12.2026", "2026-12-16T10:00:00Z",
                    "20261216", "2026-1-6", "", "\u0662\u0660\u0662\u0666-12-16", 20261216):
            with self.subTest(bad=bad):
                record, _, _ = mm.validate_record(rec(date=bad), TODAY)
                self.assertIsNone(record)
        record, errors, _ = mm.validate_record(rec(date="2024-02-29"), TODAY)
        self.assertEqual(errors, [])

    def test_future_date_is_a_warning_and_the_record_is_kept(self) -> None:
        record, errors, warnings = mm.validate_record(rec(date="2026-12-17"), TODAY)
        self.assertEqual(errors, [])
        self.assertEqual(len(warnings), 1)
        self.assertIsNotNone(record)

    def test_types_are_checked(self) -> None:
        for name in ("client", "client_version", "server_version", "scenario", "reason", "server"):
            for bad in (1, None, True, ["x"], {"x": 1}):
                with self.subTest(name=name, bad=bad):
                    record, _, _ = mm.validate_record(rec(**{name: bad}), TODAY)
                    self.assertIsNone(record)

    def test_lengths_are_limited(self) -> None:
        limits = {"client": 64, "client_version": 64, "server": 64, "server_version": 64,
                  "scenario": 80, "reason": 300}
        for name, limit in limits.items():
            with self.subTest(name=name):
                ok, errors, _ = mm.validate_record(rec(**{name: "x" * limit}), TODAY)
                self.assertEqual(errors, [])
                bad, errors, _ = mm.validate_record(rec(**{name: "x" * (limit + 1)}), TODAY)
                self.assertIsNone(bad)
        record, _, _ = mm.validate_record(rec(reason="x" * 100_000), TODAY)
        self.assertIsNone(record)

    def test_empty_and_blank_strings(self) -> None:
        for name in ("client", "client_version", "server_version", "scenario"):
            for bad in ("", "   "):
                with self.subTest(name=name, bad=bad):
                    record, _, _ = mm.validate_record(rec(**{name: bad}), TODAY)
                    self.assertIsNone(record)
        record, _, _ = mm.validate_record(rec(reason=""), TODAY)
        self.assertIsNotNone(record)

    def test_spaces_at_the_edges_are_refused(self) -> None:
        record, errors, _ = mm.validate_record(rec(scenario=" tools/list"), TODAY)
        self.assertIsNone(record)

    def test_a_record_must_be_an_object(self) -> None:
        for bad in ([], "x", 1, None, True):
            record, errors, _ = mm.validate_record(bad, TODAY)
            self.assertIsNone(record)
            self.assertEqual(errors, ["a result must be an object"])


class Clients(unittest.TestCase):
    def test_known_clients_are_recognised_by_their_spellings(self) -> None:
        cases = {
            "Claude Desktop": "claude-desktop", "claude-desktop": "claude-desktop",
            "CLAUDE_DESKTOP": "claude-desktop", "Cursor": "cursor", "goose": "goose",
            "Newelle": "newelle", "Lumo Desktop": "lumo-desktop", "lumo-desktop": "lumo-desktop",
            "stdio": "stdio", "generic stdio client": "stdio",
        }
        for name, cid in cases.items():
            with self.subTest(name=name):
                record, errors, _ = mm.validate_record(rec(client=name), TODAY)
                self.assertEqual(errors, [])
                assert record is not None
                self.assertEqual(record.client, cid)

    def test_an_unknown_client_is_kept_as_written(self) -> None:
        record, errors, _ = mm.validate_record(rec(client="Made-up Client"), TODAY)
        self.assertEqual(errors, [])
        assert record is not None
        self.assertEqual(record.client, "Made-up Client")

    def test_look_alike_client_names_are_refused_and_never_merged(self) -> None:
        lookalikes = [
            "\u0421ursor",  # Cyrillic Es
            "Curs\u043er",  # Cyrillic o
            "Goose\u200b",  # zero width space, a format character
            "\u039dewelle",  # Greek Nu
            "\uff23ursor",  # full-width C
            "Cl\u0430ude Desktop",  # Cyrillic a
            "G\u00f3ose",  # accent
            "Lum\u043e Desktop",
        ]
        for name in lookalikes:
            with self.subTest(name=name):
                record, errors, _ = mm.validate_record(rec(client=name), TODAY)
                self.assertIsNone(record)
                self.assertTrue(errors)

    def test_a_different_real_name_is_not_a_look_alike(self) -> None:
        for name in ("Cursors", "My Goose", "\u041a\u043b\u0456\u0454\u043d\u0442"):
            record, errors, _ = mm.validate_record(rec(client=name), TODAY)
            self.assertEqual(errors, [], name)


# --- reading JSON ---------------------------------------------------------------------------


class JsonReading(unittest.TestCase):
    def test_repeated_keys_are_refused(self) -> None:
        data = b'{"client": "Cursor", "client": "Goose"}'
        with self.assertRaises(mm.InputProblem) as cm:
            mm.loads_strict(data, "a.json")
        self.assertIn("repeated key client", str(cm.exception))

    def test_repeated_keys_deep_inside_are_refused(self) -> None:
        data = b'[{"a": {"x": 1, "x": 2}}]'
        with self.assertRaises(mm.InputProblem):
            mm.loads_strict(data, "a.json")

    def test_depth_limit(self) -> None:
        ok = b"[" * mm.MAX_DEPTH + b"]" * mm.MAX_DEPTH
        self.assertIsInstance(mm.loads_strict(ok, "a.json"), list)
        for depth in (mm.MAX_DEPTH + 1, 100, 5000, 100_000):
            with self.subTest(depth=depth):
                data = b"[" * depth + b"]" * depth
                with self.assertRaises(mm.InputProblem) as cm:
                    mm.loads_strict(data, "a.json")
                self.assertIn("nested deeper", str(cm.exception))

    def test_brackets_inside_strings_do_not_count_as_depth(self) -> None:
        data = json.dumps({"reason": "[" * 1000 + '\\"' + "{" * 1000}).encode()
        self.assertEqual(mm.json_depth(data.decode(), 8), 1)
        mm.loads_strict(data, "a.json")

    def test_nul_nan_infinity_and_bad_utf8(self) -> None:
        for data, word in ((b'{"a": "\x00"}', "NUL"), (b'{"a": NaN}', "NaN"),
                           (b"[Infinity]", "Infinity"), (b'{"a": -Infinity}', "-Infinity"),
                           (b'{"a": "\xff"}', "UTF-8"), (b"{", "not valid JSON"),
                           ("{}".encode("utf-16"), "NUL")):
            with self.subTest(data=data):
                with self.assertRaises(mm.InputProblem) as cm:
                    mm.loads_strict(data, "a.json")
                self.assertIn(word, str(cm.exception))

    def test_byte_order_mark_is_accepted(self) -> None:
        self.assertEqual(mm.loads_strict(b"\xef\xbb\xbf{}", "a.json"), {})

    def test_file_shapes(self) -> None:
        one = rec()
        self.assertEqual(mm.records_of_file(one, "a")[0], [one])
        self.assertEqual(mm.records_of_file([one, one], "a")[0], [one, one])
        self.assertEqual(mm.records_of_file({"results": [one]}, "a")[0], [one])
        for bad in ([], "x", 3, None, {"results": 3}):
            with self.subTest(bad=bad):
                items, problems = mm.records_of_file(bad, "a")
                self.assertEqual(items, [])
                self.assertTrue(problems)
        items, problems = mm.records_of_file([one] * (mm.MAX_PER_FILE + 1), "a")
        self.assertTrue(problems)



# --- the directory --------------------------------------------------------------------------


class Directory(Tmp):
    def test_one_record_per_file_list_and_results_object(self) -> None:
        folder = self.folder()
        self.put(folder, rec())
        self.put(folder, [rec(scenario="a"), rec(scenario="b")])
        self.put(folder, {"results": [rec(scenario="c")]})
        loaded = self.load(folder)
        self.assertEqual(loaded.problems, [])
        self.assertEqual(len(loaded.records), 4)
        self.assertEqual(loaded.files, 3)

    def test_missing_directory_file_and_link_to_directory(self) -> None:
        code, _, err = self.run_cli("matrix", str(self.tmp / "nope"))
        self.assertEqual(code, 1)
        f = self.tmp / "file"
        f.write_text("x")
        self.assertEqual(self.run_cli("matrix", str(f))[0], 1)
        real = self.folder("real")
        link = self.tmp / "linked"
        link.symlink_to(real)
        code, _, err = self.run_cli("matrix", str(link))
        self.assertEqual(code, 1)
        self.assertIn("symbolic link", err)

    def test_empty_directory_is_a_note_not_an_error(self) -> None:
        folder = self.folder()
        (folder / "readme.txt").write_text("x")
        code, out, _ = self.run_cli("validate", str(folder))
        self.assertEqual(code, 0)
        self.assertIn("no result files", out)

    def test_hostile_file_names(self) -> None:
        folder = self.folder()
        self.put(folder, rec())
        names = ("..json", "a..b.json", ".hidden.json", "-rf.json", "a|b.json", "a" + chr(96)
                 + "b.json", "a\nb.json", "a\tb.json", "Curs\u043er.json", "sp ace?x.json",
                 "x" * 260 + ".json", "a\\b.json", "a<b>.json")
        for name in names:
            with self.subTest(name=name):
                try:
                    self.put(folder, rec(result="fail"), name)
                except OSError:
                    continue
                loaded = self.load(folder)
                self.assertTrue(any("not a plain name" in p.message for p in loaded.problems), name)
                self.assertEqual(len(loaded.records), 1)
                (folder / name).unlink()

    def test_names_that_are_plain_are_read(self) -> None:
        folder = self.folder()
        for name in ("a.json", "Cursor 1.7.json", "run_2026-12-15.json", "x+y.json", "A.b.json"):
            self.put(folder, rec(), name)
        loaded = self.load(folder)
        self.assertEqual((loaded.files, loaded.problems), (5, []))

    def test_check_file_name_refuses_traversal_and_nul(self) -> None:
        for name in ("../a.json", "..", "a/../../b.json", "/etc/passwd.json", "a\x00.json",
                     "..\\a.json", "", ".json"):
            with self.subTest(name=name):
                self.assertFalse(mm.check_file_name(name))
        self.assertTrue(mm.check_file_name("ok.json"))

    def test_hostile_names_are_shown_escaped_in_the_output(self) -> None:
        folder = self.folder()
        self.put(folder, rec(), "a\nb.json")
        self.put(folder, rec(), "x\u202ey.json")
        code, out, _ = self.run_cli("matrix", str(folder))
        self.assertEqual(code, 1)
        self.assertIn("a\\\\u000ab.json", out)
        self.assertIn("x" + chr(92) * 2 + "u202ey.json", out)
        self.assertNotIn("\u202e", out)
        self.assertNotIn("a\nb.json", out)

    def test_symbolic_links_are_not_followed(self) -> None:
        folder = self.folder()
        outside = self.tmp / "outside.json"
        outside.write_text(json.dumps(rec(result="fail")))
        (folder / "link.json").symlink_to(outside)
        (folder / "dangling.json").symlink_to(self.tmp / "nowhere")
        (folder / "self.json").symlink_to(folder / "self.json")
        loaded = self.load(folder)
        self.assertEqual(loaded.records, [])
        self.assertEqual(sum("symbolic link" in p.message for p in loaded.problems), 3)

    def test_fifo_and_folder_named_json_do_not_hang(self) -> None:
        folder = self.folder()
        os.mkfifo(folder / "pipe.json")
        (folder / "dir.json").mkdir()
        start = time.monotonic()
        loaded = self.load(folder)
        self.assertLess(time.monotonic() - start, 5)
        self.assertEqual(sum("not a regular file" in p.message for p in loaded.problems), 2)

    def test_unreadable_file(self) -> None:
        if os.geteuid() == 0:
            self.skipTest("root reads everything")
        folder = self.folder()
        path = self.put(folder, rec())
        path.chmod(0)
        self.addCleanup(path.chmod, 0o644)
        loaded = self.load(folder)
        self.assertTrue(any("cannot be read" in p.message for p in loaded.problems))

    def test_size_limit_of_one_file(self) -> None:
        folder = self.folder()
        doc = json.dumps([rec(scenario=f"s{i}") for i in range(3)]).encode()
        self.raw(folder, doc + b" " * (mm.MAX_FILE_BYTES - len(doc)), "exact.json")
        self.assertEqual(self.load(folder).problems, [])
        self.raw(folder, doc + b" " * (mm.MAX_FILE_BYTES - len(doc) + 1), "big.json")
        loaded = self.load(folder)
        self.assertTrue(any("larger than" in p.message for p in loaded.problems))
        self.assertEqual(len(loaded.records), 3)

    def test_sparse_huge_file_is_refused_without_reading_it(self) -> None:
        folder = self.folder()
        with open(folder / "huge.json", "wb") as handle:
            handle.truncate(3 * 1024**3)
        start = time.monotonic()
        loaded = self.load(folder)
        self.assertLess(time.monotonic() - start, 5)
        self.assertTrue(any("larger than" in p.message for p in loaded.problems))

    def test_long_line(self) -> None:
        folder = self.folder()
        self.raw(folder, json.dumps(rec(reason="a" * 250_000)).encode(), "long.json")
        loaded = self.load(folder)
        self.assertEqual(loaded.records, [])
        self.assertIn("longer than 300", loaded.problems[0].message)

    def test_bad_files_do_not_stop_the_good_ones(self) -> None:
        folder = self.folder()
        self.put(folder, rec())
        self.raw(folder, b"{broken", "broken.json")
        self.raw(folder, b"\xff\xfe", "latin.json")
        self.raw(folder, b"", "empty.json")
        loaded = self.load(folder)
        self.assertEqual(len(loaded.records), 1)
        self.assertEqual(len(loaded.problems), 3)

    def test_subfolders_are_not_entered(self) -> None:
        folder = self.folder()
        sub = folder / "sub"
        sub.mkdir()
        self.put(sub, rec())
        loaded = self.load(folder)
        self.assertEqual(loaded.records, [])

    def test_number_of_names_is_limited(self) -> None:
        folder = self.folder()
        for i in range(12):
            (folder / f"f{i}.txt").write_text("x")
        old = mm.MAX_ENTRIES
        mm.MAX_ENTRIES = 10
        try:
            with self.assertRaises(mm.InputProblem):
                self.load(folder)
        finally:
            mm.MAX_ENTRIES = old

    def test_number_of_records_is_limited(self) -> None:
        folder = self.folder()
        self.put(folder, [rec(scenario=f"s{i}") for i in range(5)])
        old = mm.MAX_RECORDS
        mm.MAX_RECORDS = 4
        try:
            with self.assertRaises(mm.InputProblem):
                self.load(folder)
        finally:
            mm.MAX_RECORDS = old

    def test_total_size_is_limited(self) -> None:
        folder = self.folder()
        for i in range(3):
            self.put(folder, rec())
        old = mm.MAX_TOTAL_BYTES
        mm.MAX_TOTAL_BYTES = 10
        try:
            with self.assertRaises(mm.InputProblem):
                self.load(folder)
        finally:
            mm.MAX_TOTAL_BYTES = old

    def test_large_directory(self) -> None:
        folder = self.folder()
        clients = ["Claude Desktop", "Cursor", "Goose", "Newelle", "Lumo Desktop", "stdio"]
        for i in range(3000):
            self.put(folder, rec(client=clients[i % 6], client_version=f"1.{(i // 6) % 5}",
                                 scenario=f"scenario {(i // 30) % 25}",
                                 result=("pass", "partial", "fail", "skip")[i % 4]))
        start = time.monotonic()
        matrix = self.matrix(folder)
        self.assertLess(time.monotonic() - start, 60)
        self.assertEqual(matrix.records, 3000)
        self.assertEqual(len(matrix.cells), 6 * 5 * 25)
        text = mm.render_markdown(matrix)
        self.assertIn("| Client |", text)

    def test_many_problems_are_counted_not_listed(self) -> None:
        folder = self.folder()
        for i in range(mm.MAX_PROBLEMS + 25):
            self.raw(folder, b"{", f"bad{i}.json")
        loaded = self.load(folder)
        self.assertEqual(len(loaded.problems), mm.MAX_PROBLEMS)
        self.assertEqual(loaded.more_problems, 25)
        self.assertEqual(loaded.errors, mm.MAX_PROBLEMS + 25)
        text = mm.render_markdown(mm.build_matrix(loaded, TODAY))
        self.assertIn("and 25 more", text)


# --- the matrix -----------------------------------------------------------------------------


class MatrixRules(Tmp):
    def cells(self, docs: list[object]) -> mm.Matrix:
        folder = self.folder(f"m{self.n}")
        for doc in docs:
            self.put(folder, doc)
        return self.matrix(folder)

    def test_newest_date_wins_over_older_repeats(self) -> None:
        m = self.cells([rec(result="fail", date="2026-12-10"), rec(result="pass", date="2026-12-14")])
        self.assertEqual(len(m.cells), 1)
        self.assertEqual(m.cells[0].result, "pass")
        self.assertFalse(m.cells[0].conflict)
        self.assertEqual(m.cells[0].count, 2)

    def test_contradictory_repeats_on_the_same_day_are_a_conflict_shown_as_the_worst(self) -> None:
        m = self.cells([rec(result="pass"), rec(result="fail")])
        self.assertTrue(m.cells[0].conflict)
        self.assertEqual(m.cells[0].result, "fail")
        self.assertEqual(m.cells[0].conflict_results, ("fail", "pass"))
        self.assertEqual(len(m.conflicts), 1)

    def test_conflict_order_in_files_does_not_matter(self) -> None:
        a = self.cells([rec(result="partial"), rec(result="pass")])
        b = self.cells([rec(result="pass"), rec(result="partial")])
        self.assertEqual(a.cells[0].result, "partial")
        self.assertEqual(b.cells[0].result, "partial")

    def test_identical_repeats_are_not_a_conflict(self) -> None:
        m = self.cells([rec(), rec(), [rec()]])
        self.assertFalse(m.cells[0].conflict)
        self.assertEqual(m.cells[0].count, 3)

    def test_skip_against_pass_on_the_same_day_is_a_conflict(self) -> None:
        m = self.cells([rec(result="skip"), rec(result="pass")])
        self.assertTrue(m.cells[0].conflict)
        self.assertEqual(m.cells[0].result, "pass")

    def test_older_contradiction_is_history_not_a_conflict(self) -> None:
        m = self.cells([rec(result="pass", date="2026-12-01"), rec(result="fail", date="2026-12-01"),
                        rec(result="pass", date="2026-12-15")])
        self.assertFalse(m.cells[0].conflict)
        self.assertEqual(m.cells[0].result, "pass")

    def test_conflict_makes_exit_1(self) -> None:
        folder = self.folder()
        self.put(folder, rec(result="pass"))
        self.put(folder, rec(result="fail"))
        code, out, _ = self.run_cli("matrix", str(folder), "--today", "2026-12-16")
        self.assertEqual(code, 1)
        self.assertIn("fail!", out)
        self.assertIn("conflict:", out)

    def test_client_spellings_land_in_one_row(self) -> None:
        m = self.cells([rec(client="Claude Desktop", scenario="a"),
                        rec(client="claude-desktop", scenario="b")])
        self.assertEqual({c.client for c in m.cells}, {"claude-desktop"})

    def test_versions_make_separate_rows_and_servers_separate_columns(self) -> None:
        m = self.cells([rec(client_version="1.0"), rec(client_version="2.0"),
                        rec(server="files", scenario="tools/list")])
        text = mm.render_markdown(m)
        self.assertIn("| Cursor 1.0 |", text)
        self.assertIn("| Cursor 2.0 |", text)
        self.assertIn("files: tools/list", text)

    def test_stale_after_14_days_exactly(self) -> None:
        for day, stale in (("2026-12-16", False), ("2026-12-03", False), ("2026-12-02", False),
                           ("2026-12-01", True), ("2026-01-01", True)):
            with self.subTest(day=day):
                m = self.cells([rec(date=day)])
                self.assertEqual(m.cells[0].stale, stale)

    def test_stale_is_marked_in_markdown(self) -> None:
        m = self.cells([rec(date="2026-11-01")])
        self.assertIn("pass*", mm.render_markdown(m))

    def test_unknown_version_is_marked(self) -> None:
        for version in ("unknown", "Unknown", "?", "n/a"):
            with self.subTest(version=version):
                m = self.cells([rec(client_version=version)])
                self.assertTrue(m.cells[0].unknown_version)
                self.assertIn("| Cursor unknown | pass? |", mm.render_markdown(m))
        m = self.cells([rec(server_version="unknown")])
        self.assertTrue(m.cells[0].unknown_version)
        m = self.cells([rec()])
        self.assertFalse(m.cells[0].unknown_version)

    def test_future_date_is_reported_and_fails_the_check(self) -> None:
        folder = self.folder()
        self.put(folder, rec(date="2027-01-01"))
        code, out, _ = self.run_cli("validate", str(folder), "--today", "2026-12-16")
        self.assertEqual(code, 1)
        self.assertIn("in the future", out)

    def test_markdown_escapes_untrusted_text(self) -> None:
        folder = self.folder()
        self.put(folder, rec(client="Evil | <b>x</b> [link](http://x)", scenario="a|b"))
        self.put(folder, rec(client="Other", scenario="c\u202ed"))
        text = mm.render_markdown(self.matrix(folder))
        self.assertIn("Evil \\| \\<b\\>x\\</b\\> \\[link\\](http://x)", text)
        self.assertIn("a\\|b", text)
        self.assertNotIn("\u202e", text)
        rows = [line for line in text.splitlines() if line.startswith("| ")]
        widths = {line.count(" | ") for line in rows}
        self.assertEqual(len(widths), 1)

    def test_newline_in_scenario_is_refused(self) -> None:
        record, _, _ = mm.validate_record(rec(scenario="a\nb"), TODAY)
        self.assertIsNone(record)

    def test_json_output_has_the_cells(self) -> None:
        folder = self.folder()
        self.put(folder, rec())
        code, out, _ = self.run_cli("matrix", str(folder), "--format", "json", "--today",
                                    "2026-12-16")
        self.assertEqual(code, 0)
        doc = json.loads(out)
        self.assertEqual(doc["cells"][0]["client"], "cursor")
        self.assertEqual(doc["stale_after_days"], 14)

    def test_json_output_escapes_non_ascii_and_control(self) -> None:
        folder = self.folder()
        self.put(folder, rec(client="Клієнт", reason="a\u0085b"))
        code, out, _ = self.run_cli("matrix", str(folder), "--format", "json")
        self.assertEqual(code, 1)  # U+0085 is a control character: refused
        self.put(folder, rec(client="Клієнт"), "ok.json")
        code, out, _ = self.run_cli("matrix", str(folder), "--format", "json")
        out.encode("ascii")

    def test_many_columns_are_cut(self) -> None:
        folder = self.folder()
        self.put(folder, [rec(scenario=f"s{i:03}") for i in range(250)])
        text = mm.render_markdown(self.matrix(folder))
        header = next(line for line in text.splitlines() if line.startswith("| Client"))
        self.assertEqual(header.count("|"), mm.MAX_COLUMNS + 2)
        self.assertIn("and 50 more", text)



# --- the nightly check ------------------------------------------------------------------------


class Compare(Tmp):
    def build(self, name: str, docs: list[object]) -> mm.Matrix:
        folder = self.folder(name)
        for doc in docs:
            self.put(folder, doc)
        return self.matrix(folder)

    def changes(self, before: list[object], after: list[object]) -> list[mm.Change]:
        self.k = getattr(self, "k", 0) + 1
        return mm.compare_matrices(self.build(f"p{self.k}", before), self.build(f"n{self.k}", after))

    def test_regression_pass_to_fail(self) -> None:
        ch = self.changes([rec(result="pass", date="2026-12-10")],
                          [rec(result="fail", date="2026-12-15")])
        self.assertEqual([c.kind for c in ch], ["regression"])
        self.assertTrue(ch[0].bad)
        self.assertIn("pass -> fail", ch[0].message)

    def test_regression_pass_to_partial_and_partial_to_fail(self) -> None:
        for before, after in (("pass", "partial"), ("partial", "fail")):
            with self.subTest(before=before):
                ch = self.changes([rec(result=before, date="2026-12-10")],
                                  [rec(result=after, date="2026-12-15")])
                self.assertEqual([c.kind for c in ch], ["regression"])

    def test_improvement_is_not_a_regression(self) -> None:
        ch = self.changes([rec(result="fail", date="2026-12-10")],
                          [rec(result="pass", date="2026-12-15")])
        self.assertEqual([c.kind for c in ch], ["improved"])
        self.assertFalse(ch[0].bad)

    def test_same_result_no_change(self) -> None:
        ch = self.changes([rec(date="2026-12-10")], [rec(date="2026-12-15")])
        self.assertEqual(ch, [])

    def test_missing_result_is_a_regression_unless_it_was_skipped(self) -> None:
        ch = self.changes([rec(result="pass"), rec(scenario="other", result="skip")],
                          [rec(scenario="third")])
        kinds = sorted((c.kind, c.bad) for c in ch)
        self.assertEqual(kinds, [("added", False), ("gone", False), ("gone", True)])

    def test_pass_then_skip_is_a_regression(self) -> None:
        ch = self.changes([rec(result="pass", date="2026-12-10")],
                          [rec(result="skip", date="2026-12-15")])
        self.assertEqual([(c.kind, c.bad) for c in ch], [("gone", True)])

    def test_new_client_version_is_compared_with_the_old_one(self) -> None:
        ch = self.changes([rec(client_version="1.0", result="pass", date="2026-12-10")],
                          [rec(client_version="2.0", result="fail", date="2026-12-15")])
        self.assertEqual(sorted(c.kind for c in ch), ["regression", "version"])
        self.assertTrue(any(c.bad for c in ch))

    def test_stale_results_are_marked_but_are_not_a_regression_by_themselves(self) -> None:
        ch = self.changes([rec(date="2026-11-01")], [rec(date="2026-11-01")])
        self.assertEqual(ch, [])
        self.assertTrue(self.build("s", [rec(date="2026-11-01")]).cells[0].stale)

    def test_older_result_in_the_new_directory_is_reported(self) -> None:
        ch = self.changes([rec(result="fail", date="2026-12-14")],
                          [rec(result="pass", date="2026-12-10")])
        self.assertEqual([(c.kind, c.bad) for c in ch], [("older", True)])

    def test_new_conflict_is_a_regression(self) -> None:
        ch = self.changes([rec(result="pass", date="2026-12-10")],
                          [rec(result="pass", date="2026-12-15"),
                           rec(result="skip", date="2026-12-15")])
        self.assertTrue(any(c.bad for c in ch))

    def test_compare_cli_exit_codes_and_formats(self) -> None:
        p, n = self.folder("prev"), self.folder("new")
        self.put(p, rec(result="pass", date="2026-12-10"))
        self.put(n, rec(result="pass", date="2026-12-15"))
        code, out, _ = self.run_cli("compare", str(p), str(n), "--today", "2026-12-16")
        self.assertEqual(code, 0)
        self.assertIn("No changes.", out)
        self.put(n, rec(result="fail", date="2026-12-15", scenario="other"))
        self.put(p, rec(result="pass", date="2026-12-10", scenario="other"))
        code, out, _ = self.run_cli("compare", str(p), str(n), "--today", "2026-12-16")
        self.assertEqual(code, 1)
        self.assertIn("**regression:", out)
        code, out, _ = self.run_cli("compare", str(p), str(n), "--format", "json", "--today",
                                    "2026-12-16")
        doc = json.loads(out)
        self.assertEqual(code, 1)
        self.assertEqual([c["kind"] for c in doc["changes"]], ["regression"])
        self.assertTrue(doc["changes"][0]["regression"])

    def test_compare_with_invalid_input_fails(self) -> None:
        p, n = self.folder("prev"), self.folder("new")
        self.put(p, rec())
        self.raw(n, b"{", "bad.json")
        self.put(n, rec())
        code, out, _ = self.run_cli("compare", str(p), str(n))
        self.assertEqual(code, 1)
        self.assertIn("new: bad.json", out)


# --- the command line -----------------------------------------------------------------------


class CommandLine(Tmp):
    def test_switched_off_by_default(self) -> None:
        folder = self.folder()
        self.put(folder, rec())
        for env in ({}, {"VILNA_MCP_MATRIX": ""}, {"VILNA_MCP_MATRIX": "0"},
                    {"VILNA_MCP_MATRIX": "off"}):
            for cmd in (("validate", str(folder)), ("matrix", str(folder)),
                        ("compare", str(folder), str(folder))):
                with self.subTest(env=env, cmd=cmd[0]):
                    code, out, err = self.run_cli(*cmd, env=env)
                    self.assertEqual(code, 2)
                    self.assertEqual(out, "")
                    self.assertIn("switched off", err)

    def test_switch_values_that_turn_it_on(self) -> None:
        for value in ("1", "true", "YES", "on", " 1 "):
            self.assertTrue(mm.enabled({"VILNA_MCP_MATRIX": value}), value)
        for value in ("", "0", "false", "no", "2", "on!"):
            self.assertFalse(mm.enabled({"VILNA_MCP_MATRIX": value}), value)

    def test_help_and_schema_work_while_switched_off(self) -> None:
        self.assertEqual(self.run_cli("--help", env={})[0], 0)
        self.assertEqual(self.run_cli("schema", env={})[0], 0)

    def test_the_real_script_respects_the_switch(self) -> None:
        folder = self.folder()
        self.put(folder, rec())
        env = {k: v for k, v in os.environ.items() if k != "VILNA_MCP_MATRIX"}
        off = subprocess.run([sys.executable, str(TOOL), "matrix", str(folder)], env=env,
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(off.returncode, 2)
        # A fixed day: the fixture would turn stale 14 days after its date.
        on = subprocess.run([sys.executable, str(TOOL), "matrix", str(folder),
                             "--today", "2026-12-16"], env={**env, **ON}, capture_output=True, text=True, timeout=60)
        self.assertEqual(on.returncode, 0, on.stderr)
        self.assertIn("| Cursor 1.7.0 | pass |", on.stdout)

    def test_wrong_calls_are_exit_2(self) -> None:
        folder = self.folder()
        for args in ((), ("matrix",), ("frobnicate",), ("matrix", str(folder), "--format", "html"),
                     ("matrix", str(folder), "--today", "2026-02-30"),
                     ("matrix", str(folder), "--today", "yesterday"),
                     ("matrix", str(folder), "--lang", "xx"),
                     ("matrix", str(folder), "--lang", "../../etc"),
                     ("compare", str(folder))):
            with self.subTest(args=args):
                code, _, err = self.run_cli(*args)
                self.assertEqual(code, 2)
                self.assertNotIn("Traceback", err)

    def test_hostile_argument_is_not_echoed_raw(self) -> None:
        code, _, err = self.run_cli("matrix", "--frob=\u202ex")
        self.assertEqual(code, 2)
        self.assertNotIn("\u202e", err)

    def test_output_file_is_new_and_never_a_link(self) -> None:
        folder = self.folder()
        self.put(folder, rec())
        out = self.tmp / "matrix.md"
        code, stdout, _ = self.run_cli("matrix", str(folder), "--output", str(out))
        self.assertEqual((code, stdout), (0, ""))
        self.assertIn("| Client |", out.read_text())
        code, _, err = self.run_cli("matrix", str(folder), "--output", str(out))
        self.assertEqual(code, 2)
        victim = self.tmp / "victim.txt"
        victim.write_text("keep")
        link = self.tmp / "link.md"
        link.symlink_to(victim)
        code, _, _ = self.run_cli("matrix", str(folder), "--output", str(link))
        self.assertEqual(code, 2)
        self.assertEqual(victim.read_text(), "keep")
        dangling = self.tmp / "dangling.md"
        dangling.symlink_to(self.tmp / "missing.txt")
        self.assertEqual(self.run_cli("matrix", str(folder), "--output", str(dangling))[0], 2)
        self.assertFalse((self.tmp / "missing.txt").exists())

    def test_problems_give_exit_1_but_the_matrix_is_still_printed(self) -> None:
        folder = self.folder()
        self.put(folder, rec())
        self.raw(folder, b"{", "bad.json")
        code, out, _ = self.run_cli("matrix", str(folder), "--today", "2026-12-16")
        self.assertEqual(code, 1)
        self.assertIn("| Cursor 1.7.0 | pass |", out)
        self.assertIn("bad.json: not valid JSON", out)

    def test_default_today_is_utc_today(self) -> None:
        folder = self.folder()
        self.put(folder, rec(date="2020-01-01"))
        code, out, _ = self.run_cli("matrix", str(folder), "--format", "json")
        doc = json.loads(out)
        self.assertEqual(doc["today"], dt.datetime.now(dt.timezone.utc).date().isoformat())
        self.assertTrue(doc["cells"][0]["stale"])


# --- languages --------------------------------------------------------------------------------

# One real sentence in each language, for the placeholders of a catalogue.
LEGEND = {
    "uk": "Позначки: * застаріло (понад {days} днів), ? невідома версія, ! суперечність, - не перевірено.",
    "en": "Legend: * stale (older than {days} days), ? unknown version, ! conflict, - not checked.",
    "es": "Leyenda: * obsoleto (más de {days} días), ? versión desconocida, ! conflicto, - sin comprobar.",
    "pl": "Legenda: * nieaktualne (ponad {days} dni), ? nieznana wersja, ! sprzeczność, - nie sprawdzono.",
    "de": "Legende: * veraltet (älter als {days} Tage), ? unbekannte Version, ! Widerspruch, - nicht geprüft.",
    "fr": "Légende : * obsolète (plus de {days} jours), ? version inconnue, ! conflit, - non vérifié.",
    "it": "Legenda: * obsoleto (più di {days} giorni), ? versione sconosciuta, ! conflitto, - non verificato.",
    "ro": "Legendă: * învechit (peste {days} zile), ? versiune necunoscută, ! conflict, - neverificat.",
    "cs": "Legenda: * zastaralé (více než {days} dní), ? neznámá verze, ! rozpor, - nezkontrolováno.",
    "lt": "Paaiškinimai: * pasenę (daugiau nei {days} d.), ? nežinoma versija, ! prieštaravimas, - netikrinta.",
    "ca": "Llegenda: * obsolet (més de {days} dies), ? versió desconeguda, ! conflicte, - sense comprovar.",
    "ca@valencia": "Llegenda: * obsolet (més de {days} dies), ? versió desconeguda, ! conflicte, - sense comprovar.",
    "gl": "Lenda: * obsoleto (máis de {days} días), ? versión descoñecida, ! conflito, - sen comprobar.",
    "eu": "Legenda: * zaharkitua ({days} egun baino gehiago), ? bertsio ezezaguna, ! gatazka, - egiaztatu gabe.",
    "pt": "Legenda: * desatualizado (mais de {days} dias), ? versão desconhecida, ! conflito, - não verificado.",
}


def msgids_of_source() -> list[str]:
    import ast

    tree = ast.parse(TOOL.read_text(encoding="utf-8"))
    ids = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "N_"
                and node.args and isinstance(node.args[0], ast.Constant)):
            ids.append(node.args[0].value)
    return ids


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
    data += struct.pack(f"{len(koffsets)}i", *koffsets) + struct.pack(f"{len(voffsets)}i", *voffsets)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data + ids + strs)


class Languages(Tmp):
    def catalog_for(self, lang: str) -> dict[str, str]:
        catalog = {m: f"[{lang}] {m}" for m in msgids_of_source()}
        catalog[mm.M_LEGEND] = LEGEND[lang]
        return catalog

    def test_every_message_is_a_marked_constant(self) -> None:
        ids = msgids_of_source()
        self.assertGreater(len(ids), 40)
        names = [n for n in dir(mm) if n.startswith("M_")]
        self.assertEqual(sorted(getattr(mm, n) for n in names), sorted(ids))

    def test_fifteen_languages(self) -> None:
        self.assertEqual(len(mm.LANGUAGES), 15)
        self.assertEqual(set(LEGEND), set(mm.LANGUAGES))
        folder = self.folder()
        self.put(folder, rec(date="2026-11-01"))
        locale = self.tmp / "locale"
        for lang in mm.LANGUAGES:
            with self.subTest(lang=lang):
                write_mo(locale / lang / "LC_MESSAGES" / f"{mm.DOMAIN}.mo", self.catalog_for(lang))
                code, out, _ = self.run_cli("matrix", str(folder), "--lang", lang, "--localedir",
                                            str(locale), "--today", "2026-12-16")
                self.assertEqual(code, 0)
                self.assertIn(LEGEND[lang].format(days=14), out)
                self.assertIn(f"[{lang}] Client", out)
                self.assertIn(f"[{lang}] MCP client compatibility matrix", out)

    def test_broken_translation_falls_back_to_english(self) -> None:
        folder = self.folder()
        self.put(folder, rec())
        locale = self.tmp / "locale"
        write_mo(locale / "uk" / "LC_MESSAGES" / f"{mm.DOMAIN}.mo",
                 {mm.M_LEGEND: "Позначки: {days} {wrong} {"})
        code, out, _ = self.run_cli("matrix", str(folder), "--lang", "uk", "--localedir",
                                    str(locale))
        self.assertEqual(code, 0)
        self.assertIn("Legend: * stale (older than 14 days)", out)

    def test_without_catalogue_english_is_used(self) -> None:
        t = mm.Translator("uk", str(self.tmp / "none"))
        self.assertEqual(t(mm.M_NOTHING), "No changes.")
        self.assertIsInstance(gettext.NullTranslations(), gettext.NullTranslations)


# --- hostile corpus and random damage -----------------------------------------------------------

CORPUS: list[tuple[str, bytes]] = [
    ("long line", b'{"reason": "' + b"a" * 200_000 + b'"}'),
    ("long key", b'{"' + b"k" * 100_000 + b'": 1}'),
    ("deep array", b"[" * 10_000 + b"]" * 10_000),
    ("deep object", b'{"a":' * 5000 + b"1" + b"}" * 5000),
    ("repeated keys", b'{"client":"Cursor","client":"Goose"}'),
    ("nul", b'{"client":"Cur\x00sor"}'),
    ("utf-16", '{"client":"Cursor"}'.encode("utf-16")),
    ("latin-1", b'{"reason":"\xe9"}'),
    ("nan", b'{"client": NaN}'),
    ("huge number", b'{"client": ' + b"9" * 10_000 + b"}"),
    ("bidi in value", '{"client":"Cur\u202esor"}'.encode()),
    ("rtl override name", '{"client":"\u202eGoose"}'.encode()),
    ("confusable", '{"client":"\u0421ursor"}'.encode()),
    ("zero width", '{"scenario":"tools\u200b/list"}'.encode()),
    ("lone surrogate", b'{"client":"\\ud800"}'),
    ("not json", b"<html>not json</html>"),
    ("empty", b""),
    ("truncated", b'{"client": "Cursor"'),
    ("array of junk", b"[1, 2, 3]"),
    ("results not list", b'{"results": {"client": "Cursor"}}'),
]


class HostileCorpus(Tmp):
    def test_corpus_never_crashes_and_never_gives_a_traceback(self) -> None:
        for i, (label, data) in enumerate(CORPUS):
            with self.subTest(label=label):
                folder = self.folder(f"c{i}")
                self.raw(folder, data, "x.json")
                self.put(folder, rec(), "good.json")
                for cmd in ("validate", "matrix"):
                    code, out, err = self.run_cli(cmd, str(folder), "--today", "2026-12-16")
                    self.assertIn(code, (0, 1), label)
                    self.assertNotIn("Traceback", out + err)
                    self.assertNotIn("\x00", out + err)
                    self.assertNotIn("\u202e", out + err)
                env = {**os.environ, **ON}
                proc = subprocess.run([sys.executable, str(TOOL), "matrix", str(folder)], env=env,
                                      capture_output=True, timeout=60)
                self.assertIn(proc.returncode, (0, 1), label)
                self.assertNotIn(b"Traceback", proc.stderr)

    def test_random_damage_never_crashes(self) -> None:
        rng = random.Random(183)
        good = json.dumps(rec()).encode()
        alphabet = [b"{", b"}", b"[", b"]", b'"', b",", b":", b"\\", b"\x00", b"\xff", b"a", b"1",
                    "\u202e".encode(), b"e", b"-"]
        for i in range(400):
            data = bytearray(good)
            for _ in range(rng.randint(1, 6)):
                if not data:
                    break
                pos = rng.randrange(len(data))
                op = rng.randrange(3)
                if op == 0:
                    data[pos:pos + 1] = rng.choice(alphabet)
                elif op == 1:
                    del data[pos:pos + rng.randint(1, 5)]
                else:
                    data[pos:pos] = rng.choice(alphabet) * rng.randint(1, 20)
            folder = self.folder(f"d{i}")
            self.raw(folder, bytes(data), "x.json")
            code, out, err = self.run_cli("matrix", str(folder), "--today", "2026-12-16")
            self.assertIn(code, (0, 1))
            self.assertNotIn("Traceback", out + err)

    def test_random_records_that_pass_are_sound(self) -> None:
        rng = random.Random(7)
        values: list[object] = ["Cursor", "Goose", "", "x" * 100, 1, None, True, [], {},
                                "2026-12-15", "pass", "fail", "\u202e", " ", "unknown"]
        for _ in range(500):
            obj = {k: rng.choice(values) for k in rec() if rng.random() < 0.9}
            if rng.random() < 0.2:
                obj["extra"] = 1
            record, errors, _ = mm.validate_record(obj, TODAY)
            if record is not None:
                self.assertEqual(errors, [])
                self.assertIn(record.result, mm.RESULTS)
                self.assertFalse(mm.has_bad_chars(record.client + record.scenario))


# --- the source itself --------------------------------------------------------------------------


class Source(unittest.TestCase):
    def test_licence_and_shebang(self) -> None:
        for path in (TOOL, Path(__file__).resolve()):
            lines = path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(lines[0], "#!/usr/bin/env python3")
            self.assertEqual(lines[1], "# SPDX-License-Identifier: GPL-3.0-or-later")

    def test_only_stdlib_and_no_network_or_processes(self) -> None:
        import ast

        tree = ast.parse(TOOL.read_text(encoding="utf-8"))
        mods = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                mods |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module:
                mods.add(node.module.split(".")[0])
        allowed = {"__future__", "argparse", "datetime", "gettext", "json", "os", "re", "stat",
                   "sys", "unicodedata", "collections", "dataclasses", "pathlib", "typing"}
        self.assertLessEqual(mods, allowed, mods - allowed)
        self.assertFalse(mods & {"subprocess", "socket", "urllib", "http", "ctypes"})

    def test_no_extract_and_limits_exist(self) -> None:
        for name in ("MAX_FILE_BYTES", "MAX_TOTAL_BYTES", "MAX_ENTRIES", "MAX_RECORDS",
                     "MAX_PER_FILE", "MAX_DEPTH", "MAX_PROBLEMS"):
            self.assertIsInstance(getattr(mm, name), int)
        self.assertEqual(mm.STALE_DAYS, 14)





# --- swaps between the check of a name and its opening (simulated races) ------------------------


class Races(Tmp):
    def swap_before_open(self, folder: Path, name: str, replace) -> None:
        real_open = mm.os.open

        def fake_open(path, flags, *args, **kw):
            if path == name and kw.get("dir_fd") is not None:
                os.unlink(folder / name)
                replace(folder / name)
            return real_open(path, flags, *args, **kw)

        mm.os.open = fake_open
        self.addCleanup(setattr, mm.os, "open", real_open)

    def test_a_file_swapped_for_a_link_after_the_check_is_not_read(self) -> None:
        folder = self.folder()
        self.put(folder, rec(), "a.json")
        outside = self.tmp / "outside.json"
        outside.write_text(json.dumps(rec(result="fail", scenario="other")))
        self.swap_before_open(folder, "a.json", lambda p: p.symlink_to(outside))
        loaded = self.load(folder)
        self.assertEqual(loaded.records, [])
        self.assertTrue(loaded.problems)

    def test_a_file_swapped_for_a_fifo_after_the_check_does_not_block(self) -> None:
        folder = self.folder()
        self.put(folder, rec(), "a.json")
        self.swap_before_open(folder, "a.json", os.mkfifo)
        start = time.monotonic()
        loaded = self.load(folder)
        self.assertLess(time.monotonic() - start, 5)
        self.assertEqual(loaded.records, [])
        self.assertTrue(any("not a regular file" in p.message for p in loaded.problems))

    def test_a_file_that_grows_after_fstat_is_still_limited(self) -> None:
        folder = self.folder()
        path = self.put(folder, rec(), "a.json")
        real_read = mm.os.read
        grown = {"done": False}

        def fake_read(fd, n):
            if not grown["done"]:
                grown["done"] = True
                with open(path, "ab") as handle:
                    handle.write(b" " * (mm.MAX_FILE_BYTES + 10))
            return real_read(fd, n)

        mm.os.read = fake_read
        try:
            loaded = self.load(folder)
        finally:
            mm.os.read = real_read
        self.assertTrue(grown["done"])
        self.assertEqual(loaded.records, [])
        self.assertTrue(any("larger than" in p.message or "changed" in p.message
                            for p in loaded.problems))

    def test_validate_conflict_is_exit_1(self) -> None:
        folder = self.folder()
        self.put(folder, rec(result="pass"))
        self.put(folder, rec(result="partial"))
        code, out, _ = self.run_cli("validate", str(folder), "--today", "2026-12-16")
        self.assertEqual(code, 1)
        self.assertIn("conflict:", out)


if __name__ == "__main__":
    unittest.main()
