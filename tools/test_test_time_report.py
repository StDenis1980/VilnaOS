#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit, hostile and CLI tests for tools/test_time_report.py (D257).

All logs below are invented or copied from the shape of real pytest 9 / unittest
output with made-up test names. Nothing touches the network or needs root.
"""

from __future__ import annotations

import ast
import contextlib
import io
import json
import math
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True

import test_time_report as ttr  # noqa: E402

TOOL = HERE / "test_time_report.py"

PYTEST_VV = """============================= test session starts ==============================
platform linux -- Python 3.13.5, pytest-9.2.0, pluggy-1.7.0
collected 8 items

tests/test_alpha.py::test_ok PASSED                                      [ 12%]
tests/test_alpha.py::test_fail FAILED                                    [ 25%]
tests/test_alpha.py::test_skip SKIPPED (later)                           [ 37%]
tests/test_alpha.py::test_xf XFAIL                                       [ 50%]
tests/test_alpha.py::test_err ERROR                                      [ 62%]
tests/test_alpha.py::test_p[1] PASSED                                    [ 75%]
tests/test_alpha.py::test_p[a b] PASSED                                  [ 87%]
tests/test_alpha.py::TestC::test_m PASSED                                [100%]

============================= slowest durations ================================
0.31s call     tests/test_alpha.py::test_ok
0.02s setup    tests/test_alpha.py::test_ok
0.01s teardown tests/test_alpha.py::test_ok
0.05s call     tests/test_alpha.py::test_fail
0.00s call     tests/test_alpha.py::test_skip
0.00s call     tests/test_alpha.py::test_xf
0.00s setup    tests/test_alpha.py::test_err
0.01s call     tests/test_alpha.py::test_p[1]
0.01s call     tests/test_alpha.py::test_p[a b]
0.02s call     tests/test_alpha.py::TestC::test_m
=========================== short test summary info ============================
PASSED tests/test_alpha.py::test_ok
FAILED tests/test_alpha.py::test_fail - assert 1 == 2
SKIPPED [1] tests/test_alpha.py:4: later
XFAIL tests/test_alpha.py::test_xf
ERROR tests/test_alpha.py::test_err - ValueError: setup
========== 1 failed, 4 passed, 1 skipped, 1 xfailed, 1 error in 0.45s ==========
"""

UNITTEST_V = """test_error (test_beta.BetaTests.test_error) ... ERROR
test_fail (test_beta.BetaTests.test_fail) ... FAIL
test_ok (test_beta.BetaTests.test_ok) ... ok
test_skip (test_beta.BetaTests.test_skip) ... skipped 'later'
test_sub (test_beta.BetaTests.test_sub) ...{" "}
  test_sub (test_beta.BetaTests.test_sub) (i=1) ... FAIL
test_xfail (test_beta.BetaTests.test_xfail) ... expected failure
test_doc (test_beta.BetaTests.test_doc)
Doc here. ... ok

======================================================================
ERROR: test_error (test_beta.BetaTests.test_error)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/invented/test_beta.py", line 15, in test_error
    raise RuntimeError("boom")
RuntimeError: boom

======================================================================
FAIL: test_fail (test_beta.BetaTests.test_fail)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/invented/test_beta.py", line 7, in test_fail
    self.assertEqual(1, 2)
AssertionError: 1 != 2

======================================================================
FAIL: test_sub (test_beta.BetaTests.test_sub) (i=1)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/invented/test_beta.py", line 19, in test_sub
    self.assertTrue(i < 1)
AssertionError: False is not true

----------------------------------------------------------------------
Ran 8 tests in 0.123s

FAILED (failures=2, errors=1, skipped=1, expected failures=1)
"""

UNITTEST_DURATIONS_TAIL = """
Slowest test durations
----------------------------------------------------------------------
0.200s     test_ok (test_beta.BetaTests.test_ok)
0.050s     test_fail (test_beta.BetaTests.test_fail)
0.010s     test_doc (test_beta.BetaTests.test_doc)

----------------------------------------------------------------------
Ran 8 tests in 0.300s

FAILED (failures=2, errors=1, skipped=1, expected failures=1)
"""

JUNIT = """<?xml version="1.0" encoding="utf-8"?><testsuites name="pytest tests"><testsuite
 name="pytest" errors="1" failures="1" skipped="2" tests="5" time="0.5">
<testcase classname="tests.test_alpha" name="test_ok" time="0.300" />
<testcase classname="tests.test_alpha" name="test_fail" time="0.050"><failure
 message="assert 1 == 2">details</failure></testcase>
<testcase classname="tests.test_alpha" name="test_skip" time="0.000"><skipped
 type="pytest.skip" message="later" /></testcase>
<testcase classname="tests.test_alpha" name="test_xf" time="0.000"><skipped
 type="pytest.xfail" message="" /></testcase>
<testcase classname="tests.test_alpha.TestC" name="test_m" time="0.020"><error
 message="setup">details</error></testcase>
</testsuite></testsuites>"""


def parse(text: str, name: str = "run.log") -> list[ttr.Run]:
    stats = ttr.ParseStats()
    if ttr.looks_like_xml(text):
        return ttr.parse_junit(text, name, stats)
    return ttr.parse_text(text, name, stats, ttr.DEFAULT_MAX_LINES)


def outcomes(run: ttr.Run) -> dict[str, str | None]:
    return {n: r.final_outcome for n, r in run.tests.items()}


def pytest_run(results: dict[str, tuple[str, float | None]]) -> str:
    """Build a small invented pytest -vv --durations log."""
    lines = [
        "============================= test session starts =============================="
    ]
    for name, (status, _) in results.items():
        lines.append(f"tests/test_gamma.py::{name} {status}")
    lines.append(
        "============================= slowest durations ================================"
    )
    for name, (_, secs) in results.items():
        if secs is not None:
            lines.append(f"{secs:.3f}s call     tests/test_gamma.py::{name}")
    lines.append(
        "============================== 1 passed in 0.10s ==============================="
    )
    return "\n".join(lines) + "\n"


class TempDirCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def write(self, name: str, content: str | bytes) -> Path:
        path = self.dir / name
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")
        return path

    def run_cli(
        self, *args: str, env: dict[str, str] | None = None, enable: bool = True
    ) -> tuple[int, str, str]:
        argv = (["--enable"] if enable else []) + list(args)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = ttr.main(argv, env={} if env is None else env)
        return code, out.getvalue(), err.getvalue()

    def run_json(self, *args: str) -> tuple[int, dict]:
        code, out, err = self.run_cli("--json", *args)
        self.assertTrue(out, err)
        return code, json.loads(out)


# ------------------------------------------------------------------ pytest text


class TestPytestParsing(unittest.TestCase):
    def test_verbose_outcomes(self) -> None:
        runs = parse(PYTEST_VV)
        self.assertEqual(len(runs), 1)
        got = outcomes(runs[0])
        self.assertEqual(runs[0].fmt, "pytest")
        self.assertEqual(got["tests/test_alpha.py::test_ok"], "passed")
        self.assertEqual(got["tests/test_alpha.py::test_fail"], "failed")
        self.assertEqual(got["tests/test_alpha.py::test_skip"], "skipped")
        self.assertEqual(got["tests/test_alpha.py::test_xf"], "xfail")
        self.assertEqual(got["tests/test_alpha.py::test_err"], "error")
        self.assertEqual(got["tests/test_alpha.py::test_p[a b]"], "passed")
        self.assertEqual(got["tests/test_alpha.py::TestC::test_m"], "passed")
        self.assertEqual(len(got), 8)

    def test_durations_sum_setup_call_teardown(self) -> None:
        run = parse(PYTEST_VV)[0]
        ok = run.tests["tests/test_alpha.py::test_ok"]
        self.assertEqual(ok.phases, {"call": 0.31, "setup": 0.02, "teardown": 0.01})
        self.assertAlmostEqual(ok.seconds or 0.0, 0.34)
        self.assertAlmostEqual(
            run.tests["tests/test_alpha.py::test_fail"].seconds or 0.0, 0.05
        )
        self.assertAlmostEqual(run.total_seconds or 0.0, 0.45)

    def test_count_style_progress(self) -> None:
        text = (
            "tests/test_a.py::test_one PASSED                                     [1/2]\n"
            "tests/test_a.py::test_two FAILED                                     [2/2]\n"
        )
        self.assertEqual(
            outcomes(parse(text)[0]),
            {
                "tests/test_a.py::test_one": "passed",
                "tests/test_a.py::test_two": "failed",
            },
        )

    def test_classic_style_without_percent(self) -> None:
        text = "tests/test_a.py::test_one PASSED\ntests/test_a.py::test_two XPASS\n"
        self.assertEqual(
            outcomes(parse(text)[0]),
            {
                "tests/test_a.py::test_one": "passed",
                "tests/test_a.py::test_two": "xpass",
            },
        )

    def test_xdist_prefix(self) -> None:
        text = "[gw1] [ 50%] PASSED tests/test_a.py::test_one \n"
        run = parse(text)[0]
        self.assertEqual(outcomes(run), {"tests/test_a.py::test_one": "passed"})
        text2 = "[gw1] [ 50%] tests/test_a.py::test_two FAILED\n"
        self.assertEqual(
            outcomes(parse(text2)[0]), {"tests/test_a.py::test_two": "failed"}
        )

    def test_summary_only_quiet_run(self) -> None:
        text = (
            ".FsxE                                     [100%]\n"
            "=========================== short test summary info ============================\n"
            "SKIPPED [1] tests/test_a.py:4: later\n"
            "XFAIL tests/test_a.py::test_xf\n"
            "ERROR tests/test_a.py::test_err - ValueError: setup\n"
            "FAILED tests/test_a.py::test_fail - assert 1 == 2\n"
            "1 failed, 1 passed, 1 skipped, 1 xfailed, 1 error in 0.05s\n"
        )
        got = outcomes(parse(text)[0])
        self.assertEqual(got["tests/test_a.py::test_xf"], "xfail")
        self.assertEqual(got["tests/test_a.py::test_err"], "error")
        self.assertEqual(got["tests/test_a.py::test_fail"], "failed")

    def test_skipped_summary_resolved_when_unambiguous(self) -> None:
        text = (
            "============================= slowest durations ================================\n"
            "0.10s call     tests/test_a.py::test_one\n"
            "0.00s setup    tests/test_a.py::test_quiet\n"
            "=========================== short test summary info ============================\n"
            "PASSED tests/test_a.py::test_one\n"
            "SKIPPED [1] tests/test_a.py:4: later\n"
        )
        got = outcomes(parse(text)[0])
        self.assertEqual(got["tests/test_a.py::test_quiet"], "skipped")
        self.assertEqual(got["tests/test_a.py::test_one"], "passed")

    def test_skipped_summary_not_guessed_when_ambiguous(self) -> None:
        text = (
            "0.00s setup    tests/test_a.py::test_quiet\n"
            "0.00s setup    tests/test_a.py::test_other\n"
            "SKIPPED [1] tests/test_a.py:4: later\n"
        )
        got = outcomes(parse(text)[0])
        self.assertIsNone(got["tests/test_a.py::test_quiet"])
        self.assertIsNone(got["tests/test_a.py::test_other"])

    def test_failure_not_overwritten_by_later_pass_in_same_run(self) -> None:
        text = (
            "tests/test_a.py::test_one FAILED   [100%]\nFAILED tests/test_a.py::test_one\n"
            "PASSED tests/test_a.py::test_one\n"
        )
        self.assertEqual(
            outcomes(parse(text)[0])["tests/test_a.py::test_one"], "failed"
        )

    def test_two_sessions_in_one_file_are_two_runs(self) -> None:
        runs = parse(PYTEST_VV + PYTEST_VV)
        self.assertEqual(len(runs), 2)
        self.assertEqual(len(runs[1].tests), 8)

    def test_two_quiet_sessions_split_on_final_line(self) -> None:
        one = (
            "tests/test_a.py::test_one PASSED [100%]\n"
            "============================== 1 passed in 0.01s ===============================\n"
        )
        two = (
            "tests/test_a.py::test_one FAILED [100%]\n"
            "============================== 1 failed in 0.01s ===============================\n"
        )
        runs = parse(one + two)
        self.assertEqual(len(runs), 2)
        self.assertEqual(outcomes(runs[1])["tests/test_a.py::test_one"], "failed")

    def test_durations_only(self) -> None:
        text = "0.50s call     tests/test_a.py::test_one\n1.25s call     tests/test_a.py::test_two\n"
        run = parse(text)[0]
        self.assertAlmostEqual(
            run.tests["tests/test_a.py::test_two"].seconds or 0, 1.25
        )
        self.assertIsNone(run.tests["tests/test_a.py::test_two"].outcome)


# --------------------------------------------------------------- unittest text


class TestUnittestParsing(unittest.TestCase):
    def test_verbose_outcomes(self) -> None:
        runs = parse(UNITTEST_V)
        self.assertEqual(len(runs), 1)
        run = runs[0]
        self.assertEqual(run.fmt, "unittest")
        got = outcomes(run)
        self.assertEqual(got["test_error (test_beta.BetaTests.test_error)"], "error")
        self.assertEqual(got["test_fail (test_beta.BetaTests.test_fail)"], "failed")
        self.assertEqual(got["test_ok (test_beta.BetaTests.test_ok)"], "passed")
        self.assertEqual(got["test_skip (test_beta.BetaTests.test_skip)"], "skipped")
        self.assertEqual(got["test_sub (test_beta.BetaTests.test_sub)"], "failed")
        self.assertEqual(got["test_xfail (test_beta.BetaTests.test_xfail)"], "xfail")
        self.assertEqual(got["test_doc (test_beta.BetaTests.test_doc)"], "passed")
        self.assertEqual(len(got), 7)
        self.assertAlmostEqual(run.total_seconds or 0.0, 0.123)

    def test_subtest_lines_do_not_create_tests(self) -> None:
        run = parse(UNITTEST_V)[0]
        self.assertFalse(any("(i=1)" in n for n in run.tests))

    def test_passing_subtests_keep_parent_passed(self) -> None:
        text = (
            "test_sub (m.C.test_sub) ... \n"
            "  test_sub (m.C.test_sub) (i=0) ... ok\n"
            "  test_sub (m.C.test_sub) (i=1) ... ok\n"
            "\n----------------------------------------------------------------------\n"
            "Ran 1 test in 0.001s\n\nOK\n"
        )
        self.assertIsNone(outcomes(parse(text)[0])["test_sub (m.C.test_sub)"])

    def test_durations_section(self) -> None:
        head = UNITTEST_V.split("\n----------------------------------------")[0]
        run = parse(head + UNITTEST_DURATIONS_TAIL)[0]
        self.assertAlmostEqual(
            run.tests["test_ok (test_beta.BetaTests.test_ok)"].seconds or 0, 0.2
        )
        self.assertAlmostEqual(
            run.tests["test_fail (test_beta.BetaTests.test_fail)"].seconds or 0, 0.05
        )
        self.assertEqual(
            outcomes(run)["test_ok (test_beta.BetaTests.test_ok)"], "passed"
        )

    def test_inline_timing(self) -> None:
        text = (
            "test_ok (m.C.test_ok) ... ok (0.123s)\n"
            "test_bad (m.C.test_bad) ... FAIL (1.5s)\n"
            "test_doc (m.C.test_doc)\nSome doc. ... ok (0.25s)\n"
            "Ran 3 tests in 2.0s\n"
        )
        run = parse(text)[0]
        self.assertAlmostEqual(run.tests["test_ok (m.C.test_ok)"].seconds or 0, 0.123)
        self.assertAlmostEqual(run.tests["test_bad (m.C.test_bad)"].seconds or 0, 1.5)
        self.assertAlmostEqual(run.tests["test_doc (m.C.test_doc)"].seconds or 0, 0.25)
        self.assertEqual(outcomes(run)["test_bad (m.C.test_bad)"], "failed")

    def test_non_verbose_names_failures_only(self) -> None:
        text = UNITTEST_V[UNITTEST_V.index("========") :]
        got = outcomes(parse(text)[0])
        self.assertEqual(got["test_error (test_beta.BetaTests.test_error)"], "error")
        self.assertEqual(got["test_fail (test_beta.BetaTests.test_fail)"], "failed")
        self.assertEqual(got["test_sub (test_beta.BetaTests.test_sub)"], "failed")
        self.assertNotIn("test_ok (test_beta.BetaTests.test_ok)", got)

    def test_unexpected_success(self) -> None:
        text = "test_u (m.C.test_u) ... unexpected success\nRan 1 test in 0.0s\n"
        self.assertEqual(outcomes(parse(text)[0])["test_u (m.C.test_u)"], "xpass")

    def test_two_unittest_runs_in_one_file(self) -> None:
        runs = parse(
            UNITTEST_V + UNITTEST_V.replace("test_ok (test_beta", "test_ok (test_beta")
        )
        self.assertEqual(len(runs), 2)
        self.assertEqual(len(runs[1].tests), 7)

    def test_docstring_failure(self) -> None:
        text = "test_doc (m.C.test_doc)\nSome doc. ... FAIL\nRan 1 test in 0.0s\n"
        self.assertEqual(outcomes(parse(text)[0])["test_doc (m.C.test_doc)"], "failed")


# ------------------------------------------------------------------ JUnit XML


class TestJunitParsing(unittest.TestCase):
    def test_outcomes_and_times(self) -> None:
        runs = parse(JUNIT)
        self.assertEqual(len(runs), 1)
        run = runs[0]
        self.assertEqual(run.fmt, "junit")
        got = outcomes(run)
        self.assertEqual(got["tests.test_alpha::test_ok"], "passed")
        self.assertEqual(got["tests.test_alpha::test_fail"], "failed")
        self.assertEqual(got["tests.test_alpha::test_skip"], "skipped")
        self.assertEqual(got["tests.test_alpha::test_xf"], "xfail")
        self.assertEqual(got["tests.test_alpha.TestC::test_m"], "error")
        self.assertAlmostEqual(run.tests["tests.test_alpha::test_ok"].seconds or 0, 0.3)
        self.assertAlmostEqual(run.total_seconds or 0, 0.5)

    def test_single_testsuite_root(self) -> None:
        xml = '<testsuite name="u"><testcase classname="m.C" name="test_a" time="1.5"/></testsuite>'
        run = parse(xml)[0]
        self.assertAlmostEqual(run.tests["m.C::test_a"].seconds or 0, 1.5)

    def test_several_suites_are_several_runs(self) -> None:
        xml = (
            "<testsuites>"
            '<testsuite name="a"><testcase classname="m" name="t" time="1"/></testsuite>'
            '<testsuite name="b"><testcase classname="m" name="t" time="2">'
            '<failure message="x"/></testcase></testsuite>'
            "</testsuites>"
        )
        runs = parse(xml)
        self.assertEqual(len(runs), 2)
        self.assertEqual(outcomes(runs[1])["m::t"], "failed")

    def test_dtd_rejected(self) -> None:
        xml = '<?xml version="1.0"?><!DOCTYPE a [<!ENTITY x "y">]><testsuite/>'
        with self.assertRaises(ttr.InputError):
            parse(xml)

    def test_malformed_or_truncated_xml_rejected(self) -> None:
        with self.assertRaises(ttr.InputError):
            parse('<testsuite><testcase classname="m" name="t"')

    def test_deep_xml_rejected(self) -> None:
        xml = "<testsuite>" + "<a>" * 100 + "</a>" * 100 + "</testsuite>"
        with self.assertRaises(ttr.InputError):
            parse(xml)

    def test_wrong_root_rejected(self) -> None:
        with self.assertRaises(ttr.InputError):
            parse("<?xml version='1.0'?><other/>")

    def test_bad_time_counted(self) -> None:
        xml = '<testsuite><testcase classname="m" name="t" time="nan"/></testsuite>'
        run = parse(xml)[0]
        self.assertEqual(run.bad_durations, 1)
        self.assertIsNone(run.tests["m::t"].seconds)


# --------------------------------------------------------------- hostile input


class TestHostileText(unittest.TestCase):
    def test_ansi_colors_removed(self) -> None:
        text = (
            "\x1b[1mtests/test_a.py::test_one\x1b[0m \x1b[32mPASSED\x1b[0m   [100%]\n"
            "\x1b[32mPASSED\x1b[0m tests/test_a.py::\x1b[1mtest_one\x1b[0m\n"
            "\x1b[0m0.40s\x1b[0m call     tests/test_a.py::test_one\n"
        )
        run = parse(text)[0]
        self.assertEqual(outcomes(run), {"tests/test_a.py::test_one": "passed"})
        self.assertAlmostEqual(run.tests["tests/test_a.py::test_one"].seconds or 0, 0.4)

    def test_bidi_and_control_chars_removed(self) -> None:
        text = (
            "tests/test_a.py::test_\u202eeno PASSED [100%]\x07\n"
            "\u200btest_ok (m.C.test_ok) ... ok\n"
        )
        got = outcomes(parse(text)[0])
        self.assertIn("tests/test_a.py::test_eno", got)
        self.assertIn("test_ok (m.C.test_ok)", got)
        for name in got:
            self.assertTrue(all(ord(c) >= 32 for c in name))

    def test_clean_line_counts_removed(self) -> None:
        line, removed = ttr.clean_line("a\u202eb\x1b[31mc\x00d\te")
        self.assertEqual(line, "abcd e")
        self.assertEqual(removed, 2)

    def test_truncated_log(self) -> None:
        cut = PYTEST_VV[: PYTEST_VV.index("============================= slowest")]
        run = parse(cut)[0]
        self.assertEqual(len(run.tests), 8)
        self.assertEqual(outcomes(run)["tests/test_alpha.py::test_fail"], "failed")

    def test_truncated_unittest_docstring(self) -> None:
        run = parse("test_doc (m.C.test_doc)\n")[0]
        self.assertIn("test_doc (m.C.test_doc)", run.tests)

    def test_empty_text(self) -> None:
        runs = parse("")
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0].tests, {})

    def test_bad_durations_are_ignored_and_counted(self) -> None:
        text = (
            "nan s call     tests/test_a.py::test_nan\n"
            "inf s call     tests/test_a.py::test_inf\n"
            "-1.0s call     tests/test_a.py::test_neg\n"
            "999999999999s call     tests/test_a.py::test_huge\n"
            "1e300s call     tests/test_a.py::test_exp\n"
            "0.5s call     tests/test_a.py::test_ok\n"
            "test_u (m.C.test_u) ... ok (nan s)\n"
        )
        run = parse(text)[0]
        self.assertEqual(run.bad_durations, 6)
        for name, res in run.tests.items():
            if not name.endswith("test_ok"):
                self.assertIsNone(res.seconds, name)

    def test_parse_seconds_bounds(self) -> None:
        self.assertEqual(ttr.parse_seconds("1.5"), 1.5)
        self.assertEqual(ttr.parse_seconds("0"), 0.0)
        self.assertEqual(ttr.parse_seconds(".25"), 0.25)
        self.assertEqual(ttr.parse_seconds(str(ttr.MAX_SECONDS)), ttr.MAX_SECONDS)
        for bad in (
            "nan",
            "inf",
            "-inf",
            "-0.1",
            "1e999",
            str(ttr.MAX_SECONDS + 1),
            "abc",
        ):
            self.assertIsNone(ttr.parse_seconds(bad), bad)

    def test_long_line_ignored(self) -> None:
        stats = ttr.ParseStats()
        text = (
            "x" * (ttr.MAX_LINE_CHARS + 1)
            + " PASSED\ntests/a.py::test_ok PASSED [100%]\n"
        )
        runs = ttr.parse_text(text, "r", stats, ttr.DEFAULT_MAX_LINES)
        self.assertEqual(stats.ignored_long_lines, 1)
        self.assertEqual(list(runs[0].tests), ["tests/a.py::test_ok"])

    def test_line_limit(self) -> None:
        with self.assertRaises(ttr.InputError):
            ttr.parse_text("a\nb\nc\n", "r", ttr.ParseStats(), 2)

    def test_long_name_truncated(self) -> None:
        stats = ttr.ParseStats()
        name = "tests/a.py::test_" + "x" * 2000
        runs = ttr.parse_text(name + " PASSED [100%]\n", "r", stats, 10)
        only = next(iter(runs[0].tests))
        self.assertEqual(len(only), ttr.MAX_NAME_CHARS)
        self.assertTrue(only.endswith("..."))
        self.assertEqual(stats.names_truncated, 1)

    def test_hostile_lines_are_fast(self) -> None:
        lines = [
            "(" * 20000,
            "test_x " + "(" * 5000 + ")" * 5000 + " ... ok",
            "9" * 30000 + "s call x",
            " " * 30000 + "PASSED",
            "PASSED " + "a " * 15000,
            "a::b" + " PASSED" * 5000,
            "1." + "0" * 30000,
        ]
        start = time.monotonic()
        for line in lines:
            ttr.parse_text(line[: ttr.MAX_LINE_CHARS] + "\n", "r", ttr.ParseStats(), 10)
        self.assertLess(time.monotonic() - start, 10.0)

    def test_crlf_endings(self) -> None:
        run = parse(PYTEST_VV.replace("\n", "\r\n"))[0]
        self.assertEqual(len(run.tests), 8)
        self.assertAlmostEqual(
            run.tests["tests/test_alpha.py::test_ok"].seconds or 0, 0.34
        )


# ------------------------------------------------------------------- statistics


class TestStatistics(unittest.TestCase):
    def test_percentile_and_median(self) -> None:
        self.assertIsNone(ttr.percentile([], 95))
        self.assertEqual(ttr.percentile([2.0], 95), 2.0)
        self.assertAlmostEqual(ttr.percentile([1.0, 2.0, 3.0, 4.0], 50) or 0, 2.5)
        self.assertAlmostEqual(ttr.percentile([1.0, 2.0, 3.0], 95) or 0, 2.9)
        self.assertIsNone(ttr.median([]))
        self.assertEqual(ttr.median([3.0, 1.0, 2.0]), 2.0)
        self.assertEqual(ttr.median([4.0, 1.0, 2.0, 3.0]), 2.5)

    def _stats(self, runs: list[ttr.Run]) -> dict[str, ttr.TestStats]:
        res = ttr.analyse(runs, cv_threshold=0.5, unstable_ratio=3.0)
        return {s.name: s for s in res}

    def test_aggregates(self) -> None:
        runs = []
        for secs in (1.0, 2.0, 6.0):
            runs += parse(pytest_run({"test_a": ("PASSED", secs)}))
        s = self._stats(runs)["tests/test_gamma.py::test_a"]
        self.assertEqual(s.durations, [1.0, 2.0, 6.0])
        self.assertAlmostEqual(s.mean or 0, 3.0)
        self.assertAlmostEqual(s.median or 0, 2.0)
        self.assertAlmostEqual(s.p95 or 0, 5.6)
        self.assertEqual(s.max, 6.0)
        self.assertEqual(s.min, 1.0)
        self.assertEqual(s.total, 9.0)
        self.assertAlmostEqual(s.cv or 0, math.sqrt(7.0) / 3.0)
        self.assertAlmostEqual(s.spread or 0, 6.0)
        self.assertTrue(s.unstable_time)
        self.assertFalse(s.flaky)

    def test_stable_timing_not_unstable(self) -> None:
        runs = []
        for secs in (1.0, 1.1, 0.9):
            runs += parse(pytest_run({"test_a": ("PASSED", secs)}))
        self.assertFalse(self._stats(runs)["tests/test_gamma.py::test_a"].unstable_time)

    def test_zero_times(self) -> None:
        runs = parse(pytest_run({"test_a": ("PASSED", 0.0)})) * 2
        s = self._stats(runs)["tests/test_gamma.py::test_a"]
        self.assertEqual(s.cv, 0.0)
        self.assertEqual(s.spread, 1.0)
        runs = parse(pytest_run({"test_a": ("PASSED", 0.0)})) + parse(
            pytest_run({"test_a": ("PASSED", 5.0)})
        )
        s = self._stats(runs)["tests/test_gamma.py::test_a"]
        self.assertTrue(math.isinf(s.spread or 0))
        self.assertIsNone(s.to_dict()["max_over_min"])

    def test_single_run_has_no_cv(self) -> None:
        s = self._stats(parse(pytest_run({"test_a": ("PASSED", 1.0)})))[
            "tests/test_gamma.py::test_a"
        ]
        self.assertIsNone(s.cv)
        self.assertFalse(s.unstable_time)

    def test_flaky_detection(self) -> None:
        seq = [
            {"t": ("PASSED", 1.0), "u": ("FAILED", 1.0), "v": ("ERROR", 1.0)},
            {"t": ("FAILED", 1.0), "u": ("FAILED", 1.0), "v": ("PASSED", 1.0)},
            {"t": ("PASSED", 1.0), "u": ("FAILED", 1.0), "v": ("XFAIL", 1.0)},
        ]
        runs: list[ttr.Run] = []
        for r in seq:
            runs += parse(pytest_run(r))
        st = self._stats(runs)
        self.assertTrue(st["tests/test_gamma.py::t"].flaky)
        self.assertFalse(st["tests/test_gamma.py::u"].flaky)
        self.assertTrue(st["tests/test_gamma.py::v"].flaky)

    def test_one_run_never_flaky(self) -> None:
        st = self._stats(parse(pytest_run({"t": ("FAILED", 1.0)})))
        self.assertFalse(st["tests/test_gamma.py::t"].flaky)

    def test_intermittent_skip(self) -> None:
        runs = parse(
            pytest_run({"t": ("SKIPPED", 0.0), "u": ("SKIPPED", 0.0)})
        ) + parse(pytest_run({"t": ("PASSED", 1.0), "u": ("SKIPPED", 0.0)}))
        st = self._stats(runs)
        self.assertTrue(st["tests/test_gamma.py::t"].intermittent_skip)
        self.assertFalse(st["tests/test_gamma.py::u"].intermittent_skip)
        self.assertFalse(st["tests/test_gamma.py::t"].flaky)

    def test_missing_runs_counted(self) -> None:
        runs = parse(pytest_run({"t": ("PASSED", 1.0), "u": ("PASSED", 1.0)})) + parse(
            pytest_run({"t": ("PASSED", 1.0)})
        )
        st = self._stats(runs)
        self.assertEqual(st["tests/test_gamma.py::u"].missing_runs, 1)
        self.assertEqual(st["tests/test_gamma.py::u"].runs_seen, 1)
        self.assertEqual(st["tests/test_gamma.py::u"].outcomes, ["passed", None])
        self.assertEqual(st["tests/test_gamma.py::t"].missing_runs, 0)

    def test_ranking(self) -> None:
        runs = parse(
            pytest_run(
                {
                    "b": ("PASSED", 1.0),
                    "a": ("PASSED", 1.0),
                    "c": ("PASSED", 3.0),
                    "d": ("PASSED", None),
                }
            )
        )
        stats = ttr.analyse(runs, cv_threshold=0.5, unstable_ratio=3.0)
        ranked = [s.name for s in ttr.rank_slowest(stats, 10)]
        self.assertEqual(
            ranked,
            [
                "tests/test_gamma.py::c",
                "tests/test_gamma.py::a",
                "tests/test_gamma.py::b",
            ],
        )
        self.assertEqual(len(ttr.rank_slowest(stats, 2)), 2)


# -------------------------------------------------------------------------- CLI


class TestCli(TempDirCase):
    def _three_runs(self) -> list[str]:
        paths = []
        data = [
            {"stable": ("PASSED", 1.0), "flip": ("PASSED", 0.1)},
            {"stable": ("PASSED", 1.2), "flip": ("FAILED", 0.1)},
            {"stable": ("PASSED", 0.8), "flip": ("PASSED", 0.1)},
        ]
        for i, d in enumerate(data):
            paths.append(str(self.write(f"run{i}.log", pytest_run(d))))
        return paths

    def test_disabled_by_default(self) -> None:
        p = self.write("a.log", PYTEST_VV)
        code, out, err = self.run_cli(str(p), enable=False)
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("VILNA_TEST_TIME_REPORT=1", err)

    def test_env_flag_values(self) -> None:
        p = str(self.write("a.log", PYTEST_VV))
        self.assertEqual(
            self.run_cli(p, enable=False, env={"VILNA_TEST_TIME_REPORT": "1"})[0], 0
        )
        for value in ("0", "", "true", "yes", "2"):
            self.assertEqual(
                self.run_cli(p, enable=False, env={"VILNA_TEST_TIME_REPORT": value})[0],
                2,
                value,
            )
        self.assertFalse(ttr.enabled({}))
        self.assertTrue(ttr.enabled({}, cli_enable=True))

    def test_clean_report_exit_0(self) -> None:
        p = str(self.write("a.log", PYTEST_VV))
        code, out, _ = self.run_cli(p)
        self.assertEqual(code, 0)
        self.assertIn("# Test time report", out)
        self.assertIn("tests/test_alpha.py::test_ok", out)
        self.assertIn("Only one run", out)
        self.assertIn("Result: OK", out)

    def test_flaky_exit_1(self) -> None:
        runs = self._three_runs()
        code, report = self.run_json(*runs)
        self.assertEqual(code, 1)
        self.assertEqual(
            [f["name"] for f in report["flaky"]], ["tests/test_gamma.py::flip"]
        )
        self.assertEqual(report["flaky"][0]["outcomes"], ["passed", "failed", "passed"])
        self.assertEqual(report["run_count"], 3)
        self.assertEqual(report["slowest"][0]["name"], "tests/test_gamma.py::stable")
        self.assertEqual(report["exit_code"], 1)

    def test_fail_on_never(self) -> None:
        runs = self._three_runs()
        code, report = self.run_json("--fail-on", "never", *runs)
        self.assertEqual(code, 0)
        self.assertIn("flaky", report["findings"])

    def test_slow_threshold(self) -> None:
        p = str(self.write("a.log", PYTEST_VV))
        code, report = self.run_json("--slow-threshold", "0.3", p)
        self.assertEqual(code, 0)  # default fail-on=unstable
        self.assertEqual(
            [s["name"] for s in report["over_slow_threshold"]],
            ["tests/test_alpha.py::test_ok"],
        )
        code, report = self.run_json("--slow-threshold", "0.3", "--fail-on", "any", p)
        self.assertEqual(code, 1)
        code, report = self.run_json("--slow-threshold", "0.34", p)
        self.assertEqual(len(report["over_slow_threshold"]), 1)  # boundary is inclusive
        code, report = self.run_json("--slow-threshold", "0.35", "--fail-on", "any", p)
        self.assertEqual(report["over_slow_threshold"], [])
        self.assertEqual(code, 0)

    def test_no_tests_finding(self) -> None:
        p = str(self.write("empty.log", ""))
        code, report = self.run_json(p)
        self.assertEqual(code, 0)
        self.assertEqual(report["findings"], ["no_tests"])
        self.assertEqual(self.run_json("--fail-on", "any", p)[0], 1)

    def test_top(self) -> None:
        p = str(self.write("a.log", PYTEST_VV))
        _, report = self.run_json("--top", "2", p)
        self.assertEqual(len(report["slowest"]), 2)
        self.assertEqual(report["top"], 2)

    def test_usage_errors_exit_2(self) -> None:
        p = str(self.write("a.log", PYTEST_VV))
        bad = [
            (),
            ("--top", "0", p),
            ("--top", "1001", p),
            ("--top", "x", p),
            ("--top", "-1", p),
            ("--slow-threshold", "nan", p),
            ("--slow-threshold", "0", p),
            ("--slow-threshold", "inf", p),
            ("--cv-threshold", "-1", p),
            ("--unstable-ratio", "0.5", p),
            ("--fail-on", "sometimes", p),
            ("--format", "nose", p),
            ("--max-bytes", "0", p),
            ("--max-files", "0", p),
            ("--unknown-option", p),
            ("--js", p),  # abbreviations are off
        ]
        for args in bad:
            self.assertEqual(self.run_cli(*args)[0], 2, args)

    def test_help_exit_0(self) -> None:
        code, out, _ = self.run_cli("--help", enable=False)
        self.assertEqual(code, 0)
        self.assertIn("--slow-threshold", out)

    def test_missing_file(self) -> None:
        code, _, err = self.run_cli(str(self.dir / "nope.log"))
        self.assertEqual(code, 2)
        self.assertIn("not found", err)

    def test_directory_rejected(self) -> None:
        self.assertEqual(self.run_cli(str(self.dir))[0], 2)

    def test_symlink_rejected(self) -> None:
        target = self.write("a.log", PYTEST_VV)
        link = self.dir / "link.log"
        link.symlink_to(target)
        code, _, err = self.run_cli(str(link))
        self.assertEqual(code, 2)
        self.assertIn("symbolic", err)

    def test_fifo_rejected_without_hanging(self) -> None:
        fifo = self.dir / "fifo.log"
        os.mkfifo(fifo)
        proc = subprocess.run(
            [sys.executable, str(TOOL), "--enable", str(fifo)],
            capture_output=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(proc.returncode, 2)

    def test_oversized_file(self) -> None:
        p = str(self.write("a.log", PYTEST_VV))
        self.assertEqual(self.run_cli("--max-bytes", "10", p)[0], 2)
        self.assertEqual(self.run_cli("--max-bytes", str(len(PYTEST_VV)), p)[0], 0)

    def test_line_limit_cli(self) -> None:
        p = str(self.write("a.log", PYTEST_VV))
        self.assertEqual(self.run_cli("--max-lines", "3", p)[0], 2)

    def test_too_many_files(self) -> None:
        paths = [str(self.write(f"r{i}.log", PYTEST_VV)) for i in range(3)]
        self.assertEqual(self.run_cli("--max-files", "2", *paths)[0], 2)
        self.assertEqual(self.run_cli("--max-files", "3", *paths)[0], 0)

    def test_same_file_twice_rejected(self) -> None:
        p = str(self.write("a.log", PYTEST_VV))
        code, _, err = self.run_cli(p, p)
        self.assertEqual(code, 2)
        self.assertIn("twice", err)
        hard = self.dir / "hard.log"
        os.link(p, hard)
        self.assertEqual(self.run_cli(p, str(hard))[0], 2)

    def test_non_utf8_replaced(self) -> None:
        raw = PYTEST_VV.encode() + b"\xff\xfe garbage\n"
        p = str(self.write("bad.log", raw))
        code, report = self.run_json(p)
        self.assertEqual(code, 0)
        self.assertEqual(report["parse"]["replacement_chars"], 2)
        self.assertEqual(report["test_count"], 8)

    def test_nul_bytes_rejected(self) -> None:
        p = str(self.write("bin.log", b"tests/a.py::t PASSED\n\x00\n"))
        self.assertEqual(self.run_cli(p)[0], 2)

    def test_dtd_xml_cli_exit_2(self) -> None:
        p = str(self.write("d.xml", '<!DOCTYPE a [<!ENTITY x "y">]><testsuite/>'))
        self.assertEqual(self.run_cli(p)[0], 2)

    def test_format_junit_on_text_rejected(self) -> None:
        p = str(self.write("a.log", PYTEST_VV))
        self.assertEqual(self.run_cli("--format", "junit", p)[0], 2)
        self.assertEqual(self.run_cli("--format", "pytest", p)[0], 0)

    def test_json_is_valid_and_ascii_safe(self) -> None:
        p = str(self.write("a.log", "tests/a.py::test_\u0430 PASSED [100%]\n"))
        code, out, _ = self.run_cli("--json", p)
        self.assertEqual(code, 0)
        self.assertTrue(out.isascii())
        data = json.loads(out)
        self.assertEqual(data["tool"], "test_time_report")
        self.assertEqual(data["test_count"], 1)

    def test_markdown_escapes_pipes_in_names(self) -> None:
        p = str(self.write("a.log", "0.5s call     tests/a.py::test_p[a|b]\n"))
        code, out, _ = self.run_cli(p)
        self.assertEqual(code, 0)
        self.assertIn("test_p[a\\|b]", out)

    def test_markdown_control_chars_never_printed(self) -> None:
        p = str(
            self.write("a.log", "tests/a.py::test_\u202eevil\x1b[2J PASSED [100%]\n")
        )
        _, out, _ = self.run_cli(p)
        self.assertNotIn("\u202e", out)
        self.assertNotIn("\x1b", out)

    def test_mixed_formats_across_runs(self) -> None:
        a = str(self.write("u1.log", UNITTEST_V))
        b = str(self.write("p1.log", PYTEST_VV))
        code, report = self.run_json(a, b)
        self.assertEqual([r["format"] for r in report["runs"]], ["unittest", "pytest"])
        self.assertEqual(report["test_count"], 15)

    def test_always_failing_listed_not_flaky(self) -> None:
        a = str(self.write("a.log", pytest_run({"t": ("FAILED", 1.0)})))
        b = str(self.write("b.log", pytest_run({"t": ("ERROR", 1.0)})))
        code, report = self.run_json(a, b)
        self.assertEqual(code, 0)
        self.assertEqual(report["always_failing"], ["tests/test_gamma.py::t"])
        self.assertEqual(report["flaky"], [])

    def test_subprocess_exit_codes(self) -> None:
        p = str(self.write("a.log", PYTEST_VV))
        env = dict(os.environ)
        env.pop("VILNA_TEST_TIME_REPORT", None)
        off = subprocess.run(
            [sys.executable, str(TOOL), p], capture_output=True, env=env, check=False
        )
        self.assertEqual(off.returncode, 2)
        env["VILNA_TEST_TIME_REPORT"] = "1"
        on = subprocess.run(
            [sys.executable, str(TOOL), "--json", p],
            capture_output=True,
            env=env,
            check=False,
        )
        self.assertEqual(on.returncode, 0)
        json.loads(on.stdout)

    def test_real_runners_if_available(self) -> None:
        """Run the real unittest and pytest (if installed) and parse their output."""
        src = self.dir / "test_live_sample.py"
        src.write_text(
            "import unittest\n\n\n"
            "class Live(unittest.TestCase):\n"
            "    def test_ok(self):\n        pass\n\n"
            "    def test_bad(self):\n        self.assertTrue(False)\n",
            encoding="utf-8",
        )
        ut = subprocess.run(
            [sys.executable, "-m", "unittest", "-v", "test_live_sample"],
            cwd=self.dir,
            capture_output=True,
            text=True,
            check=False,
        )
        p1 = str(self.write("live_ut.log", ut.stderr))
        _, report = self.run_json(p1)
        self.assertEqual(report["runs"][0]["format"], "unittest")
        self.assertEqual(report["test_count"], 2)
        try:
            import pytest  # noqa: F401
        except ImportError:
            return
        pt = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "-vv",
                "--durations=0",
                "-rA",
                "-p",
                "no:cacheprovider",
            ],
            cwd=self.dir,
            capture_output=True,
            text=True,
            check=False,
        )
        p2 = str(self.write("live_pt.log", pt.stdout))
        _, report = self.run_json(p2)
        self.assertEqual(report["runs"][0]["format"], "pytest")
        self.assertEqual(report["test_count"], 2)
        self.assertEqual(report["timed_test_count"], 2)


class TestSource(unittest.TestCase):
    def test_stdlib_only_and_spdx_header(self) -> None:
        self.assertIn(
            "SPDX-License-Identifier: GPL-3.0-or-later",
            Path(__file__).read_text(encoding="utf-8")[:200],
        )
        for path in (TOOL,):
            source = path.read_text(encoding="utf-8")
            self.assertIn("SPDX-License-Identifier: GPL-3.0-or-later", source[:200])
            tree = ast.parse(source)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertIn(alias.name.split(".")[0], sys.stdlib_module_names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    self.assertIn(node.module.split(".")[0], sys.stdlib_module_names)

    def test_no_network_or_process_modules(self) -> None:
        source = TOOL.read_text(encoding="utf-8")
        for bad in ("socket", "subprocess", "urllib", "http.client"):
            self.assertNotIn(f"import {bad}", source)


# ------------------------------------------------------- extra strict checks


class TestStrictOutputs(TempDirCase):
    def _junit(self, cases: str) -> str:
        return f'<testsuite name="s">{cases}</testsuite>'

    def test_junit_duplicate_case_keeps_failure(self) -> None:
        xml = self._junit(
            '<testcase classname="m" name="t" time="1"><failure message="x"/></testcase>'
            '<testcase classname="m" name="t" time="1"/>'
        )
        self.assertEqual(outcomes(parse(xml)[0])["m::t"], "failed")

    def test_junit_skipped_without_type_and_other_children(self) -> None:
        xml = self._junit(
            '<testcase classname="m" name="s" time="0"><skipped/></testcase>'
            '<testcase classname="m" name="o" time="0"><system-out>text</system-out></testcase>'
        )
        got = outcomes(parse(xml)[0])
        self.assertEqual(got["m::s"], "skipped")
        self.assertEqual(got["m::o"], "passed")

    def test_junit_file_with_bom(self) -> None:
        self.assertTrue(ttr.looks_like_xml("\ufeff" + JUNIT))
        self.assertFalse(ttr.looks_like_xml(PYTEST_VV))

    def test_subtest_failure_without_parent_status(self) -> None:
        text = "FAIL: test_sub (m.C.test_sub) (i=1)\nRan 1 test in 0.0s\n"
        self.assertEqual(outcomes(parse(text)[0])["test_sub (m.C.test_sub)"], "failed")
        res = ttr.TestResult(outcome="skipped", subtest_failed=True)
        self.assertEqual(res.final_outcome, "skipped")
        self.assertEqual(
            ttr.TestResult(outcome=None, subtest_failed=True).final_outcome, "failed"
        )

    def test_split_subtest(self) -> None:
        self.assertEqual(
            ttr._split_subtest("test_a (m.C.test_a) (i=1)"),
            ("test_a (m.C.test_a)", True),
        )
        self.assertEqual(
            ttr._split_subtest("test_a (m.C.test_a)"), ("test_a (m.C.test_a)", False)
        )

    def test_durations_with_space_before_s(self) -> None:
        run = parse(
            "0.5 s call     tests/a.py::test_one\ntest_u (m.C.test_u) ... ok (0.25 s)\n"
        )[0]
        self.assertAlmostEqual(run.tests["tests/a.py::test_one"].seconds or 0, 0.5)
        self.assertAlmostEqual(run.tests["test_u (m.C.test_u)"].seconds or 0, 0.25)

    def test_skipped_summary_module_forms(self) -> None:
        text = (
            "0.0s call     test_quiet (tests.test_u.U.test_quiet)\n"
            "SKIPPED [1] tests/test_u.py:4: later\n"
        )
        got = outcomes(parse(text)[0])
        self.assertEqual(got["test_quiet (tests.test_u.U.test_quiet)"], "skipped")
        text2 = "0.0s call     tests.test_u\nSKIPPED [1] tests/test_u.py:4: later\n"
        self.assertEqual(outcomes(parse(text2)[0])["tests.test_u"], "skipped")

    def test_skipped_summary_counts_repeats_take_max(self) -> None:
        text = (
            "0.0s call     tests/a.py::test_q1\n"
            "0.0s call     tests/a.py::test_q2\n"
            "SKIPPED [2] tests/a.py:4: later\n"
            "SKIPPED [1] tests/a.py:4: later\n"
        )
        got = outcomes(parse(text)[0])
        self.assertEqual(got["tests/a.py::test_q1"], "skipped")
        self.assertEqual(got["tests/a.py::test_q2"], "skipped")

    def test_unittest_duration_block_ends_at_separator_then_summary(self) -> None:
        text = (
            "test_ok (m.C.test_ok) ... ok\n"
            "Slowest test durations\n"
            "----------------------------------------------------------------------\n"
            "0.300s     test_ok (m.C.test_ok)\n"
            "\n"
            "----------------------------------------------------------------------\n"
            "Ran 1 test in 0.300s\n\nOK\n"
            "test_next (m.C.test_next) ... FAIL\n"
            "Ran 1 test in 0.1s\n"
        )
        runs = parse(text)
        self.assertEqual(len(runs), 2)
        self.assertAlmostEqual(runs[0].tests["test_ok (m.C.test_ok)"].seconds or 0, 0.3)
        self.assertEqual(outcomes(runs[1])["test_next (m.C.test_next)"], "failed")

    def test_unittest_ok_line_ends_run(self) -> None:
        text = (
            "test_a (m.C.test_a) ... ok\nRan 1 test in 0.1s\n\nOK\n"
            "test_a (m.C.test_a) ... FAIL\nRan 1 test in 0.1s\n\nFAILED (failures=1)\n"
        )
        runs = parse(text)
        self.assertEqual(len(runs), 2)
        self.assertEqual(outcomes(runs[1])["test_a (m.C.test_a)"], "failed")

    def test_lines_counted_exactly(self) -> None:
        stats = ttr.ParseStats()
        ttr.parse_text("a\nb\nc", "r", stats, 10)
        self.assertEqual(stats.lines, 3)
        ttr.parse_text("a\nb\nc\n", "r", stats, 10)
        self.assertEqual(stats.lines, 7)
        with self.assertRaises(ttr.InputError):
            ttr.parse_text("a\nb\nc", "r", ttr.ParseStats(), 2)
        ttr.parse_text("a\nb", "r", ttr.ParseStats(), 2)

    def test_pending_cleared_by_other_lines(self) -> None:
        text = "test_doc (m.C.test_doc)\nsome unrelated line\nDoc. ... ok\n"
        got = outcomes(parse(text)[0])
        self.assertNotIn("test_doc (m.C.test_doc)", got)
        text2 = "Summary line\nDoc. ... ok\n"
        self.assertEqual(parse(text2)[0].tests, {})

    def test_long_line_clears_pending(self) -> None:
        text = (
            "test_doc (m.C.test_doc)\n"
            + "y" * (ttr.MAX_LINE_CHARS + 1)
            + "\nDoc. ... FAIL\n"
        )
        runs = ttr.parse_text(text, "r", ttr.ParseStats(), 10)
        self.assertNotIn("test_doc (m.C.test_doc)", runs[0].tests)

    def test_percentile_edges(self) -> None:
        self.assertEqual(ttr.percentile([1.0, 5.0], 0.0), 1.0)
        self.assertEqual(ttr.percentile([1.0, 5.0], 100.0), 5.0)
        self.assertAlmostEqual(ttr.percentile([0.0, 10.0], 25.0) or 0, 2.5)

    def test_median_even_unsorted(self) -> None:
        self.assertEqual(ttr.median([10.0, 1.0, 3.0, 2.0]), 2.5)

    def test_round_helper(self) -> None:
        self.assertIsNone(ttr._r(None))
        self.assertIsNone(ttr._r(math.inf))
        self.assertIsNone(ttr._r(math.nan))
        self.assertEqual(ttr._r(1.23456), 1.235)
        self.assertEqual(ttr._r(1.23456, 2), 1.23)

    def test_fmt_helper(self) -> None:
        self.assertEqual(ttr._fmt(None), "-")
        self.assertEqual(ttr._fmt(math.inf), "inf")
        self.assertEqual(ttr._fmt(1.5), "1.500")
        self.assertEqual(ttr._fmt(0.12345, 2), "0.12")

    def test_cell_and_letters(self) -> None:
        self.assertEqual(ttr._cell("a|b" + chr(96)), "a\\|b'")
        letters = ttr._outcome_letters(
            ["passed", "failed", "error", "skipped", "xfail", "xpass", "unknown", None]
        )
        self.assertEqual(letters, "PFESxX.?")

    def test_intermittent_skip_exit_1(self) -> None:
        a = str(self.write("a.log", pytest_run({"t": ("SKIPPED", 0.0)})))
        b = str(self.write("b.log", pytest_run({"t": ("PASSED", 1.0)})))
        code, report = self.run_json(a, b)
        self.assertEqual(code, 1)
        self.assertEqual(report["findings"], ["intermittent_skip"])
        code, out, _ = self.run_cli(a, b)
        self.assertIn("## Sometimes skipped", out)
        self.assertIn("| tests/test_gamma.py::t | SP |", out)

    def test_always_failing_with_skips_and_unknown(self) -> None:
        a = str(
            self.write(
                "a.log", pytest_run({"t": ("FAILED", 1.0), "u": ("SKIPPED", 0.0)})
            )
        )
        b = str(
            self.write(
                "b.log", pytest_run({"t": ("SKIPPED", 0.0), "u": ("PASSED", 1.0)})
            )
        )
        _, report = self.run_json(a, b)
        self.assertEqual(report["always_failing"], ["tests/test_gamma.py::t"])

    def test_top_share(self) -> None:
        data = {f"t{i}": ("PASSED", 1.0) for i in range(4)}
        p = str(self.write("a.log", pytest_run(data)))
        _, report = self.run_json("--top", "1", p)
        self.assertEqual(report["top_share_of_time"], 0.25)
        self.assertEqual(report["total_test_seconds"], 4.0)
        _, out, _ = self.run_cli("--top", "1", p)
        self.assertIn("These tests take 25.0% of the summed test time.", out)

    def test_markdown_full_content(self) -> None:
        runs = []
        data = [
            {
                "stable": ("PASSED", 1.0),
                "flip": ("PASSED", 0.5),
                "vary": ("PASSED", 0.1),
            },
            {
                "stable": ("PASSED", 1.0),
                "flip": ("ERROR", 0.5),
                "vary": ("PASSED", 2.0),
            },
        ]
        for i, d in enumerate(data):
            runs.append(str(self.write(f"m{i}.log", pytest_run(d))))
        code, out, _ = self.run_cli("--slow-threshold", "1.5", *runs)
        self.assertEqual(code, 1)
        self.assertIn("Runs: 2; distinct tests: 3; tests with a time: 3", out)
        self.assertIn("| 1 | m0.log | pytest | 3 | 3 |", out)
        self.assertIn("| 2 | m1.log | pytest | 3 | 3 |", out)
        self.assertIn(
            "| 1 | tests/test_gamma.py::vary | 2 | 1.050 | 1.050 | 1.905 | 2.000 | 2.100 |",
            out,
        )
        self.assertIn("## Unstable tests: outcome differs between runs", out)
        self.assertIn("| tests/test_gamma.py::flip | PE | 0.500 | 0.00 | 1.0 |", out)
        self.assertIn("## Unstable timing", out)
        self.assertIn("| tests/test_gamma.py::vary | PP | 1.050 | 1.28 | 20.0 |", out)
        self.assertIn("## Slower than 1.5 s", out)
        self.assertIn("| tests/test_gamma.py::vary | PP |", out)
        self.assertNotIn("Only one run", out)
        self.assertIn("Result: findings: flaky, slow_threshold", out)
        self.assertIn("Parsing: files 2, lines", out)
        self.assertIn("Legend: P passed", out)
        _, one, _ = self.run_cli(runs[0])
        self.assertNotIn("## Slower than", one)
        self.assertIn("## Sometimes skipped\n\nNone found.", one)
        self.assertIn("## Unstable timing\n\nNone found.", one)

    def test_markdown_no_times_message(self) -> None:
        p = str(self.write("a.log", "tests/a.py::test_one PASSED [100%]\n"))
        _, out, _ = self.run_cli("--fail-on", "never", p)
        self.assertIn("No test times found", out)
        p2 = str(self.write("b.log", pytest_run({"t": ("FAILED", 1.0)})))
        _, out2, _ = self.run_cli(p2)
        self.assertIn(
            "## Failing in every run where seen\n\n- tests/test_gamma.py::t", out2
        )

    def test_json_parse_counters_and_runs(self) -> None:
        raw = (PYTEST_VV + "\u200b\n").encode() + b"\xff\n"
        p = str(self.write("a.log", raw))
        _, report = self.run_json(p)
        self.assertEqual(report["parse"]["files"], 1)
        self.assertEqual(report["parse"]["replacement_chars"], 1)
        self.assertEqual(report["parse"]["control_chars_removed"], 1)
        self.assertEqual(report["runs"][0]["timed_tests"], 8)
        self.assertEqual(report["runs"][0]["tests"], 8)
        self.assertEqual(report["fail_on"], "unstable")

    def test_bad_duration_in_json(self) -> None:
        p = str(self.write("a.log", "nan s call     tests/a.py::t\n"))
        _, report = self.run_json("--fail-on", "never", p)
        self.assertEqual(report["parse"]["bad_durations"], 1)
        self.assertEqual(report["runs"][0]["bad_durations"], 1)

    def test_format_option_sets_label(self) -> None:
        p = str(self.write("a.log", "nothing recognised here\n"))
        _, report = self.run_json("--fail-on", "never", "--format", "unittest", p)
        self.assertEqual(report["runs"][0]["format"], "unittest")
        _, report = self.run_json("--fail-on", "never", p)
        self.assertEqual(report["runs"][0]["format"], "unknown")

    def test_cv_threshold_option(self) -> None:
        a = str(self.write("a.log", pytest_run({"t": ("PASSED", 1.0)})))
        b = str(self.write("b.log", pytest_run({"t": ("PASSED", 4.0)})))
        _, report = self.run_json(a, b)
        self.assertEqual(len(report["unstable_timing"]), 1)
        _, report = self.run_json("--cv-threshold", "5", a, b)
        self.assertEqual(report["unstable_timing"], [])
        _, report = self.run_json("--unstable-ratio", "10", a, b)
        self.assertEqual(report["unstable_timing"], [])

    def test_bounded_number_syntax(self) -> None:
        p = str(self.write("a.log", PYTEST_VV))
        for args in (
            ("--top", "1_0"),
            ("--top", "+3"),
            ("--top", " 3"),
            ("--top", "1234567890123"),
            ("--slow-threshold", "1" * 33),
            ("--slow-threshold", "1e9"),
        ):
            self.assertEqual(self.run_cli(*args, p)[0], 2, args)
        self.assertEqual(self.run_cli("--top", "1000", p)[0], 0)

    def test_default_top_is_10(self) -> None:
        data = {f"t{i:02d}": ("PASSED", float(i + 1)) for i in range(12)}
        p = str(self.write("a.log", pytest_run(data)))
        _, report = self.run_json(p)
        self.assertEqual(len(report["slowest"]), 10)
        self.assertEqual(report["slowest"][0]["name"], "tests/test_gamma.py::t11")

    def test_read_errors_messages(self) -> None:
        code, _, err = self.run_cli(str(self.dir / "missing.log"))
        self.assertIn("file not found: missing.log", err)
        code, _, err = self.run_cli(str(self.dir))
        self.assertEqual(code, 2)
        self.assertIn("regular file", err)

    def test_constants(self) -> None:
        self.assertEqual(ttr.MAX_SECONDS, 604800.0)
        self.assertEqual(ttr.DEFAULT_TOP, 10)
        self.assertEqual(ttr.ENV_FLAG, "VILNA_TEST_TIME_REPORT")
        self.assertEqual(ttr.DEFAULT_CV_THRESHOLD, 0.5)
        self.assertEqual(ttr.DEFAULT_UNSTABLE_RATIO, 3.0)


class TestMoreEdges(TempDirCase):
    def test_indented_subtest_failure_marks_parent(self) -> None:
        text = (
            "test_sub (m.C.test_sub) ... \n  test_sub (m.C.test_sub) ... FAIL\nRan 1 test in 0.0s\n"
        ).replace("... \n  ", "..." + " " + "\n  ")
        self.assertEqual(outcomes(parse(text)[0])["test_sub (m.C.test_sub)"], "failed")

    def test_always_failing_needs_a_failure(self) -> None:
        a = str(
            self.write(
                "a.log", pytest_run({"s": ("SKIPPED", 0.0), "f": ("FAILED", 1.0)})
            )
        )
        b = str(
            self.write(
                "b.log", pytest_run({"s": ("SKIPPED", 0.0), "f": ("FAILED", 1.0)})
            )
        )
        _, report = self.run_json(a, b)
        self.assertEqual(report["always_failing"], ["tests/test_gamma.py::f"])

    def test_xml_depth_counts_nesting_not_siblings(self) -> None:
        siblings = "".join(
            f'<testcase classname="m" name="t{i}" time="0"/>' for i in range(100)
        )
        run = parse(f'<testsuite name="s">{siblings}</testsuite>')[0]
        self.assertEqual(len(run.tests), 100)
        deep_ok = "<testsuite>" + "<a>" * 60 + "</a>" * 60 + "</testsuite>"
        self.assertEqual(len(parse(deep_ok)), 1)

    def test_parse_seconds_invalid_text(self) -> None:
        self.assertIsNone(ttr.parse_seconds(""))
        self.assertIsNone(ttr.parse_seconds("1.2.3"))

    def test_cv_none_for_untimed(self) -> None:
        runs = parse("tests/a.py::t PASSED [100%]\n") + parse(
            "tests/a.py::t FAILED [100%]\n"
        )
        stats = ttr.analyse(runs, cv_threshold=0.5, unstable_ratio=3.0)
        self.assertIsNone(stats[0].cv)
        self.assertTrue(stats[0].flaky)
        self.assertEqual(stats[0].to_dict()["timed_runs"], 0)


if __name__ == "__main__":
    unittest.main()
