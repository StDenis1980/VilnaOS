#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/questionnaire_score.py (D286).

All CSV data is invented and written into a temporary folder. No network, no
root. Run: python3 tools/test_questionnaire_score.py
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import math
import os
import socket
import statistics
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOL = HERE / "questionnaire_score.py"

_spec = importlib.util.spec_from_file_location("questionnaire_score", TOOL)
assert _spec is not None and _spec.loader is not None
qs = importlib.util.module_from_spec(_spec)
sys.modules["questionnaire_score"] = qs
_spec.loader.exec_module(qs)

SUS_HEADER = ",".join(f"q{i}" for i in range(1, 11))
UEQ_HEADER = ",".join(f"ueq{i}" for i in range(1, 9))

# Invented SUS answers.
SUS_BEST = [5, 1, 5, 1, 5, 1, 5, 1, 5, 1]  # 100
SUS_WORST = [1, 5, 1, 5, 1, 5, 1, 5, 1, 5]  # 0
SUS_MID = [3] * 10  # 50
SUS_ROWS = [
    SUS_BEST,
    [4, 2, 4, 2, 4, 2, 4, 2, 4, 2],  # 75
    SUS_MID,
    [5, 2, 4, 1, 5, 2, 4, 1, 5, 2],  # 87.5
    [4, 1, 5, 2, 4, 1, 5, 2, 4, 1],  # 87.5
    [2, 4, 2, 4, 2, 4, 2, 4, 2, 4],  # 25
]
SUS_SCORES = [100.0, 75.0, 50.0, 87.5, 87.5, 25.0]

UEQ_ROWS = [
    [7, 6, 7, 6, 5, 6, 5, 6],
    [6, 6, 5, 6, 6, 5, 6, 5],
    [5, 5, 5, 5, 4, 4, 4, 4],
    [7, 7, 7, 7, 7, 7, 7, 7],
    [4, 4, 3, 4, 3, 3, 4, 3],
]


def csv_text(header: str, rows: list[list[object]], delim: str = ",") -> str:
    lines = [header] + [delim.join(str(v) for v in row) for row in rows]
    return "\n".join(lines) + "\n"


def run_cli(
    args: list[str], *, env_flag: str | None = "1", stdin: bytes | None = None
) -> tuple[int, str, str]:
    env = dict(os.environ)
    env.pop("VILNA_QUESTIONNAIRE_SCORE", None)
    if env_flag is not None:
        env["VILNA_QUESTIONNAIRE_SCORE"] = env_flag
    proc = subprocess.run(
        [sys.executable, str(TOOL), *args],
        input=stdin,
        capture_output=True,
        env=env,
        timeout=60,
        check=False,
    )
    return proc.returncode, proc.stdout.decode("utf-8"), proc.stderr.decode("utf-8")


class TempDirCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write(self, name: str, content: str | bytes) -> Path:
        path = self.dir / name
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")
        return path

    def score(self, path: Path, *extra: str) -> tuple[int, dict[str, object], str]:
        rc, out, err = run_cli(["--enable", "--json", str(path), *extra])
        data = json.loads(out) if out.strip() else {}
        return rc, data, err


# ------------------------------------------------------------------ scoring


class ScoringTests(unittest.TestCase):
    def test_sus_best_worst_middle(self) -> None:
        self.assertEqual(qs.sus_score(SUS_BEST), 100.0)
        self.assertEqual(qs.sus_score(SUS_WORST), 0.0)
        self.assertEqual(qs.sus_score(SUS_MID), 50.0)
        self.assertEqual(qs.sus_score([1] * 10), 50.0)
        self.assertEqual(qs.sus_score([5] * 10), 50.0)

    def test_sus_rows(self) -> None:
        self.assertEqual([qs.sus_score(r) for r in SUS_ROWS], SUS_SCORES)

    def test_sus_single_item_changes(self) -> None:
        base = qs.sus_score(SUS_MID)
        odd = list(SUS_MID)
        odd[0] = 4
        even = list(SUS_MID)
        even[1] = 4
        self.assertEqual(qs.sus_score(odd), base + 2.5)
        self.assertEqual(qs.sus_score(even), base - 2.5)

    def test_ueqs_extremes(self) -> None:
        self.assertEqual(qs.ueqs_scores([7] * 8), (3.0, 3.0, 3.0))
        self.assertEqual(qs.ueqs_scores([1] * 8), (-3.0, -3.0, -3.0))
        self.assertEqual(qs.ueqs_scores([4] * 8), (0.0, 0.0, 0.0))

    def test_ueqs_scales(self) -> None:
        p, h, o = qs.ueqs_scores(UEQ_ROWS[0])
        self.assertEqual(p, 2.5)
        self.assertEqual(h, 1.5)
        self.assertEqual(o, 2.0)
        p, h, o = qs.ueqs_scores(UEQ_ROWS[4])
        self.assertEqual(p, -0.25)
        self.assertEqual(h, -0.75)
        self.assertEqual(o, -0.5)

    def test_benchmark_bands(self) -> None:
        cases = [
            ("pragmatic", 0.72, "bad"),
            ("pragmatic", 0.73, "below average"),
            ("pragmatic", 1.17, "below average"),
            ("pragmatic", 1.18, "above average"),
            ("pragmatic", 1.55, "above average"),
            ("pragmatic", 1.56, "good"),
            ("pragmatic", 1.74, "good"),
            ("pragmatic", 1.75, "excellent"),
            ("hedonic", 0.35, "bad"),
            ("hedonic", 0.36, "below average"),
            ("hedonic", 0.86, "above average"),
            ("hedonic", 1.21, "good"),
            ("hedonic", 1.60, "excellent"),
            ("overall", 0.59, "bad"),
            ("overall", 0.60, "below average"),
            ("overall", 0.99, "above average"),
            ("overall", 1.32, "good"),
            ("overall", 1.59, "excellent"),
            ("overall", -3.0, "bad"),
            ("pragmatic", 3.0, "excellent"),
        ]
        for scale, mean, band in cases:
            with self.subTest(scale=scale, mean=mean):
                self.assertEqual(qs.benchmark_band(scale, mean), band)


# ------------------------------------------------------------------ t critical values


class StudentTTests(unittest.TestCase):
    def test_textbook_95_values(self) -> None:
        for df, expected in ((1, 12.706), (2, 4.303), (4, 2.776), (9, 2.262), (29, 2.045)):
            with self.subTest(df=df):
                self.assertAlmostEqual(qs.student_t_critical(df, 0.95), expected, places=3)

    def test_table_df_1_to_100(self) -> None:
        self.assertEqual(len(qs.T95_TABLE), 100)
        for df in range(1, 101):
            with self.subTest(df=df):
                self.assertAlmostEqual(
                    qs.student_t_critical(df, 0.95), qs.T95_TABLE[df - 1], delta=6e-4
                )

    def test_other_levels(self) -> None:
        self.assertAlmostEqual(qs.student_t_critical(1, 0.99), 63.657, places=3)
        self.assertAlmostEqual(qs.student_t_critical(5, 0.99), 4.032, places=3)
        self.assertAlmostEqual(qs.student_t_critical(10, 0.90), 1.812, places=3)
        self.assertAlmostEqual(qs.student_t_critical(30, 0.99), 2.750, places=3)
        self.assertAlmostEqual(qs.student_t_critical(1000, 0.95), 1.962, places=3)

    def test_large_df_approaches_normal(self) -> None:
        z = statistics.NormalDist().inv_cdf(0.975)
        self.assertAlmostEqual(qs.student_t_critical(10_000_000, 0.95), z, places=5)

    def test_beta_symmetry(self) -> None:
        self.assertAlmostEqual(qs.regularised_beta(2.0, 2.0, 0.5), 0.5, places=12)
        self.assertEqual(qs.regularised_beta(1.0, 1.0, 0.3), 0.3)
        self.assertEqual(qs.regularised_beta(3.0, 1.0, 0.0), 0.0)
        self.assertEqual(qs.regularised_beta(3.0, 1.0, 1.0), 1.0)


# ------------------------------------------------------------------ summary statistics


class SummaryTests(unittest.TestCase):
    def test_n0(self) -> None:
        s = qs.summarise([], 0.95, 5, (0.0, 100.0))
        self.assertEqual(s["n"], 0)
        self.assertIsNone(s["mean"])
        self.assertTrue(s["insufficient_data"])
        self.assertEqual(s["note"], "no valid responses")

    def test_n1(self) -> None:
        s = qs.summarise([72.5], 0.95, 5, (0.0, 100.0))
        self.assertEqual(s["mean"], 72.5)
        self.assertIsNone(s["sd"])
        self.assertIsNone(s["ci_low"])
        self.assertTrue(s["insufficient_data"])
        self.assertIn("too few responses", str(s["note"]))

    def test_small_n_below_min(self) -> None:
        s = qs.summarise([50.0, 60.0, 70.0], 0.95, 5, (0.0, 100.0))
        self.assertIsNotNone(s["sd"])
        self.assertIsNotNone(s["ci_low"])
        self.assertTrue(s["insufficient_data"])
        self.assertIn("not enough data", str(s["note"]))

    def test_enough(self) -> None:
        s = qs.summarise(SUS_SCORES, 0.95, 5, (0.0, 100.0))
        self.assertFalse(s["insufficient_data"])
        self.assertAlmostEqual(float(s["mean"]), statistics.fmean(SUS_SCORES))  # type: ignore[arg-type]
        self.assertAlmostEqual(float(s["sd"]), statistics.stdev(SUS_SCORES))  # type: ignore[arg-type]
        self.assertEqual(s["median"], statistics.median(SUS_SCORES))
        self.assertEqual(s["min"], 25.0)
        self.assertEqual(s["max"], 100.0)
        q1, _q2, q3 = statistics.quantiles(SUS_SCORES, n=4, method="inclusive")
        self.assertAlmostEqual(float(s["q1"]), q1)  # type: ignore[arg-type]
        self.assertAlmostEqual(float(s["iqr"]), q3 - q1)  # type: ignore[arg-type]

    def test_ci_formula(self) -> None:
        vals = [40.0, 55.0, 62.5, 70.0, 80.0, 47.5, 90.0]
        s = qs.summarise(vals, 0.95, 5, (0.0, 100.0))
        mean = statistics.fmean(vals)
        half = qs.student_t_critical(6, 0.95) * statistics.stdev(vals) / math.sqrt(len(vals))
        self.assertAlmostEqual(float(s["ci_low"]), mean - half)  # type: ignore[arg-type]
        self.assertAlmostEqual(float(s["ci_high"]), mean + half)  # type: ignore[arg-type]

    def test_ci_clamped(self) -> None:
        s = qs.summarise([100.0, 97.5, 100.0, 95.0, 100.0, 60.0], 0.95, 5, (0.0, 100.0))
        self.assertTrue(s["ci_clamped"])
        self.assertGreater(float(s["ci_high"]), 100.0)  # type: ignore[arg-type]
        self.assertEqual(s["ci_high_clamped"], 100.0)
        u = qs.summarise([-3.0, -3.0, -2.5, -3.0, 1.0], 0.95, 5, (-3.0, 3.0))
        self.assertTrue(u["ci_clamped"])
        self.assertEqual(u["ci_low_clamped"], -3.0)

    def test_identical_values(self) -> None:
        s = qs.summarise([50.0] * 6, 0.95, 5, (0.0, 100.0))
        self.assertEqual(s["sd"], 0.0)
        self.assertEqual(s["ci_low"], 50.0)
        self.assertEqual(s["ci_high"], 50.0)

    def test_min_n_one_still_needs_two_for_ci(self) -> None:
        s = qs.summarise([10.0], 0.95, 1, (0.0, 100.0))
        self.assertTrue(s["insufficient_data"])
        self.assertIsNone(s["ci_low"])


# ------------------------------------------------------------------ CLI: flags and arguments


class CliFlagTests(TempDirCase):
    def test_disabled_by_default(self) -> None:
        p = self.write("s.csv", csv_text(SUS_HEADER, SUS_ROWS))
        rc, out, err = run_cli([str(p)], env_flag=None)
        self.assertEqual(rc, 2)
        self.assertEqual(out, "")
        self.assertIn("disabled", err)

    def test_flag_other_value_is_off(self) -> None:
        p = self.write("s.csv", csv_text(SUS_HEADER, SUS_ROWS))
        rc, _out, _err = run_cli([str(p)], env_flag="yes")
        self.assertEqual(rc, 2)

    def test_env_flag_enables(self) -> None:
        p = self.write("s.csv", csv_text(SUS_HEADER, SUS_ROWS))
        rc, out, _err = run_cli([str(p)], env_flag="1")
        self.assertEqual(rc, 0)
        self.assertIn("SUS (0..100): n=6", out)

    def test_help_without_flag(self) -> None:
        rc, out, _err = run_cli(["--help"], env_flag=None)
        self.assertEqual(rc, 0)
        self.assertIn("--min-n", out)

    def test_bad_arguments(self) -> None:
        p = self.write("s.csv", csv_text(SUS_HEADER, SUS_ROWS))
        for extra in (
            ["--mode", "ueq"],
            ["--min-n", "0"],
            ["--min-n", "x"],
            ["--confidence", "0.2"],
            ["--confidence", "1.5"],
            ["--confidence", "nan"],
            ["--max-bytes", "0"],
            ["--max-rows", "-3"],
            ["--unknown"],
        ):
            with self.subTest(extra=extra):
                rc, _out, _err = run_cli(["--enable", str(p), *extra])
                self.assertEqual(rc, 2)

    def test_no_file(self) -> None:
        rc, _out, err = run_cli(["--enable"])
        self.assertEqual(rc, 2)
        self.assertIn("no input file", err)

    def test_missing_file(self) -> None:
        rc, _out, err = run_cli(["--enable", str(self.dir / "missing.csv")])
        self.assertEqual(rc, 2)
        self.assertIn("cannot read", err)

    def test_confidence_percent(self) -> None:
        p = self.write("s.csv", csv_text(SUS_HEADER, SUS_ROWS))
        rc, data, _err = self.score(p, "--confidence", "99")
        self.assertEqual(rc, 0)
        self.assertEqual(data["confidence"], 0.99)


# ------------------------------------------------------------------ CLI: SUS and UEQ-S files


class CliScoreTests(TempDirCase):
    def test_sus_report(self) -> None:
        p = self.write("s.csv", csv_text(SUS_HEADER, SUS_ROWS))
        rc, data, _err = self.score(p)
        self.assertEqual(rc, 0)
        s = data["questionnaires"]["sus"]["score"]  # type: ignore[index]
        self.assertEqual(s["n"], 6)
        self.assertAlmostEqual(s["mean"], 70.833333, places=5)
        self.assertEqual(s["df"], 5)
        self.assertAlmostEqual(s["t_critical"], 2.570582, places=5)
        self.assertFalse(data["insufficient_data"])

    def test_ueqs_report(self) -> None:
        p = self.write("u.csv", csv_text(UEQ_HEADER, UEQ_ROWS))
        rc, data, _err = self.score(p)
        self.assertEqual(rc, 0)
        scales = data["questionnaires"]["ueq-s"]["scales"]  # type: ignore[index]
        self.assertAlmostEqual(scales["pragmatic"]["stats"]["mean"], 1.6)
        self.assertAlmostEqual(scales["hedonic"]["stats"]["mean"], 1.05)
        self.assertAlmostEqual(scales["overall"]["stats"]["mean"], 1.325)
        self.assertEqual(scales["pragmatic"]["benchmark"], "good")
        self.assertEqual(scales["hedonic"]["benchmark"], "above average")
        self.assertEqual(scales["overall"]["benchmark"], "good")

    def test_semicolon_and_tab(self) -> None:
        rows = [[str(v) for v in r] for r in UEQ_ROWS]
        p = self.write("semi.csv", csv_text(UEQ_HEADER.replace(",", ";"), rows, ";"))
        rc, data, _err = self.score(p)
        self.assertEqual(rc, 0)
        self.assertEqual(data["delimiter"], ";")
        p2 = self.write("tab.csv", csv_text(SUS_HEADER.replace(",", "\t"), SUS_ROWS, "\t"))
        rc, data, _err = self.score(p2)
        self.assertEqual(rc, 0)
        self.assertEqual(data["delimiter"], "tab")

    def test_bom_and_crlf(self) -> None:
        text = csv_text(SUS_HEADER, SUS_ROWS).replace("\n", "\r\n")
        p = self.write("bom.csv", b"\xef\xbb\xbf" + text.encode("utf-8"))
        rc, data, _err = self.score(p)
        self.assertEqual(rc, 0)
        self.assertEqual(data["questionnaires"]["sus"]["score"]["n"], 6)  # type: ignore[index]

    def test_header_aliases_and_order(self) -> None:
        header = ",".join(f"SUS_{i}" for i in range(10, 0, -1))
        rows = [list(reversed(r)) for r in SUS_ROWS]
        p = self.write("alias.csv", csv_text(header, rows))
        rc, data, _err = self.score(p)
        self.assertEqual(rc, 0)
        self.assertAlmostEqual(data["questionnaires"]["sus"]["score"]["mean"], 70.833333, places=5)  # type: ignore[index]

    def test_generic_items_sus(self) -> None:
        header = ",".join(f"item{i}" for i in range(1, 11))
        p = self.write("items.csv", csv_text(header, SUS_ROWS))
        rc, data, _err = self.score(p)
        self.assertEqual(rc, 0)
        self.assertIn("sus", data["questionnaires"])  # type: ignore[operator]

    def test_generic_items_ueq(self) -> None:
        header = ",".join(f"item{i}" for i in range(1, 9))
        p = self.write("items8.csv", csv_text(header, UEQ_ROWS))
        rc, data, _err = self.score(p)
        self.assertEqual(rc, 0)
        self.assertIn("ueq-s", data["questionnaires"])  # type: ignore[operator]
        rc, data, _err = self.score(p, "--mode", "sus")
        self.assertEqual(rc, 2)

    def test_generic_items_ambiguous(self) -> None:
        header = ",".join(f"item{i}" for i in range(1, 8))
        p = self.write("items7.csv", csv_text(header, [r[:7] for r in UEQ_ROWS]))
        rc, _out, err = run_cli(["--enable", str(p)])
        self.assertEqual(rc, 2)
        self.assertIn("--mode", err)
        rc, data, _err = self.score(p, "--mode", "ueq-s")
        self.assertEqual(rc, 2)  # item 8 missing

    def test_both_questionnaires(self) -> None:
        header = SUS_HEADER + "," + UEQ_HEADER
        rows = [a + b for a, b in zip(SUS_ROWS[:5], UEQ_ROWS, strict=True)]
        p = self.write("both.csv", csv_text(header, rows))
        rc, data, _err = self.score(p)
        self.assertEqual(rc, 0)
        self.assertEqual(set(data["questionnaires"]), {"sus", "ueq-s"})  # type: ignore[arg-type]
        rc, data, _err = self.score(p, "--mode", "sus")
        self.assertEqual(set(data["questionnaires"]), {"sus"})  # type: ignore[arg-type]

    def test_missing_item_column(self) -> None:
        header = ",".join(f"q{i}" for i in range(1, 10))
        p = self.write("miss.csv", csv_text(header, [r[:9] for r in SUS_ROWS]))
        rc, _out, err = run_cli(["--enable", str(p)])
        self.assertEqual(rc, 2)
        self.assertIn("missing: 10", err)

    def test_mode_without_columns(self) -> None:
        p = self.write("s.csv", csv_text(SUS_HEADER, SUS_ROWS))
        rc, _out, err = run_cli(["--enable", "--mode", "ueq-s", str(p)])
        self.assertEqual(rc, 2)
        self.assertIn("no UEQ-S columns", err)

    def test_stdin(self) -> None:
        data = csv_text(SUS_HEADER, SUS_ROWS).encode("utf-8")
        rc, out, _err = run_cli(["--enable", "-"], stdin=data)
        self.assertEqual(rc, 0)
        self.assertIn("n=6", out)

    def test_anonymous_tags_allowed_not_printed(self) -> None:
        header = "cohort," + SUS_HEADER + ",language"
        rows = [["alpha-cohort-zz", *r, "uk"] for r in SUS_ROWS]
        p = self.write("tags.csv", csv_text(header, rows))
        rc, out, _err = run_cli(["--enable", str(p)])
        self.assertEqual(rc, 0)
        self.assertNotIn("alpha-cohort-zz", out)
        rc, out, _err = run_cli(["--enable", "--json", str(p)])
        self.assertNotIn("alpha-cohort-zz", out)

    def test_decimal_zero_accepted(self) -> None:
        rows = [[f"{v}.0" for v in r] for r in SUS_ROWS]
        p = self.write("dec.csv", csv_text(SUS_HEADER, rows))
        rc, data, _err = self.score(p)
        self.assertEqual(rc, 0)
        self.assertEqual(data["questionnaires"]["sus"]["score"]["n"], 6)  # type: ignore[index]


# ------------------------------------------------------------------ honest "not enough data"


class NotEnoughDataTests(TempDirCase):
    def test_header_only(self) -> None:
        p = self.write("empty.csv", SUS_HEADER + "\n")
        rc, data, _err = self.score(p)
        self.assertEqual(rc, 1)
        s = data["questionnaires"]["sus"]["score"]  # type: ignore[index]
        self.assertEqual(s["n"], 0)
        self.assertTrue(data["insufficient_data"])

    def test_one_response(self) -> None:
        p = self.write("one.csv", csv_text(SUS_HEADER, [SUS_BEST]))
        rc, out, _err = run_cli(["--enable", str(p)])
        self.assertEqual(rc, 1)
        self.assertIn("too few responses", out)
        self.assertIn("not enough data", out)

    def test_three_responses(self) -> None:
        p = self.write("three.csv", csv_text(UEQ_HEADER, UEQ_ROWS[:3]))
        rc, data, _err = self.score(p)
        self.assertEqual(rc, 1)
        st = data["questionnaires"]["ueq-s"]["scales"]["overall"]  # type: ignore[index]
        self.assertTrue(st["stats"]["insufficient_data"])
        self.assertIsNone(st["benchmark"])
        self.assertIsNotNone(st["stats"]["ci_low"])

    def test_min_n_option(self) -> None:
        p = self.write("three.csv", csv_text(SUS_HEADER, SUS_ROWS[:3]))
        rc, data, _err = self.score(p, "--min-n", "3")
        self.assertEqual(rc, 0)
        self.assertFalse(data["insufficient_data"])
        rc, _data, _err = self.score(p, "--min-n", "4")
        self.assertEqual(rc, 1)

    def test_two_responses_have_ci(self) -> None:
        p = self.write("two.csv", csv_text(SUS_HEADER, SUS_ROWS[:2]))
        rc, data, _err = self.score(p)
        self.assertEqual(rc, 1)
        s = data["questionnaires"]["sus"]["score"]  # type: ignore[index]
        self.assertAlmostEqual(s["t_critical"], 12.706205, places=5)


# ------------------------------------------------------------------ invalid rows


class InvalidRowTests(TempDirCase):
    def _with_bad(self, bad: list[object]) -> tuple[int, dict[str, object]]:
        rows: list[list[object]] = [*SUS_ROWS, bad]
        p = self.write("bad.csv", csv_text(SUS_HEADER, rows))
        rc, data, _err = self.score(p)
        return rc, data

    def test_out_of_range(self) -> None:
        for bad in (
            [6, 1, 5, 1, 5, 1, 5, 1, 5, 1],
            [0, 1, 5, 1, 5, 1, 5, 1, 5, 1],
            [-1, 1, 5, 1, 5, 1, 5, 1, 5, 1],
        ):
            with self.subTest(bad=bad):
                rc, data = self._with_bad(bad)
                self.assertEqual(rc, 1)
                self.assertEqual(data["rows_skipped"], 1)
                self.assertIn("outside the scale", str(data["skipped"]))

    def test_nan_and_inf(self) -> None:
        for word in ("NaN", "nan", "inf", "-inf", "Infinity"):
            with self.subTest(word=word):
                rc, data = self._with_bad([word, 1, 5, 1, 5, 1, 5, 1, 5, 1])
                self.assertEqual(rc, 1)
                self.assertEqual(data["rows_skipped"], 1)

    def test_non_integer(self) -> None:
        for word in ("3.5", "four", "3,5", "1e0"):
            with self.subTest(word=word):
                rc, data = self._with_bad([f'"{word}"', 1, 5, 1, 5, 1, 5, 1, 5, 1])
                self.assertEqual(rc, 1)
                self.assertIn("not an integer", str(data["skipped"]))

    def test_incomplete_row(self) -> None:
        rc, data = self._with_bad([5, 1, 5, "", 5, 1, 5, 1, 5, 1])
        self.assertEqual(rc, 1)
        self.assertIn("missing answer", str(data["skipped"]))
        rc, data = self._with_bad([5, 1, 5])
        self.assertEqual(rc, 1)
        self.assertIn("wrong number of fields", str(data["skipped"]))

    def test_ueq_range(self) -> None:
        rows: list[list[object]] = [*UEQ_ROWS, [8, 6, 7, 6, 5, 6, 5, 6]]
        p = self.write("u.csv", csv_text(UEQ_HEADER, rows))
        rc, data, _err = self.score(p)
        self.assertEqual(rc, 1)
        self.assertEqual(data["rows_skipped"], 1)
        self.assertEqual(data["questionnaires"]["ueq-s"]["scales"]["overall"]["stats"]["n"], 5)  # type: ignore[index]

    def test_all_rows_invalid(self) -> None:
        p = self.write("allbad.csv", csv_text(SUS_HEADER, [[9] * 10, ["x"] * 10]))
        rc, data, _err = self.score(p)
        self.assertEqual(rc, 1)
        self.assertEqual(data["rows_skipped"], 2)
        self.assertEqual(data["questionnaires"]["sus"]["score"]["n"], 0)  # type: ignore[index]

    def test_strict_clamped_warning(self) -> None:
        rows = [
            SUS_BEST,
            SUS_BEST,
            [5, 1, 5, 1, 5, 1, 5, 1, 5, 2],
            SUS_BEST,
            [4, 1, 5, 1, 5, 1, 5, 1, 5, 1],
        ]
        p = self.write("high.csv", csv_text(SUS_HEADER, rows))
        rc, data, _err = self.score(p)
        self.assertEqual(rc, 0)
        self.assertTrue(data["warnings"])
        rc, _data, _err = self.score(p, "--strict")
        self.assertEqual(rc, 1)


# ------------------------------------------------------------------ personal data


class PersonalDataTests(TempDirCase):
    def _refused(self, content: str, needle: str = "personal") -> None:
        p = self.write("pii.csv", content)
        rc, out, err = run_cli(["--enable", str(p)])
        self.assertEqual(rc, 2, err)
        self.assertEqual(out, "")
        self.assertIn(needle, err)

    def test_pii_headers(self) -> None:
        for name in (
            "name",
            "Full Name",
            "e-mail",
            "Email",
            "phone",
            "IP",
            "address",
            "user_id",
            "username",
            "participant_id",
            "comments",
            "birth date",
        ):
            with self.subTest(name=name):
                header = SUS_HEADER + "," + name
                rows = [[*r, "x"] for r in SUS_ROWS]
                self._refused(csv_text(header, rows))

    def test_unknown_column_refused(self) -> None:
        header = SUS_HEADER + ",colour"
        rows = [[*r, "blue"] for r in SUS_ROWS]
        self._refused(csv_text(header, rows), "unknown column")

    def test_email_in_tag_value(self) -> None:
        rows: list[list[object]] = [["tester@example.com", *r] for r in SUS_ROWS]
        self._refused(csv_text("cohort," + SUS_HEADER, rows), "e-mail")

    def test_phone_in_tag_value(self) -> None:
        rows: list[list[object]] = [["+1 212 555 0199", *r] for r in SUS_ROWS]
        self._refused(csv_text("session," + SUS_HEADER, rows), "phone")

    def test_ip_in_tag_value(self) -> None:
        for ip in ("192.0.2.10", "2001:db8::1"):
            with self.subTest(ip=ip):
                rows: list[list[object]] = [[ip, *r] for r in SUS_ROWS]
                self._refused(csv_text("group," + SUS_HEADER, rows), "IP")

    def test_iban_in_tag_value(self) -> None:
        rows: list[list[object]] = [["XX0012345678000000000000", *r] for r in SUS_ROWS]
        self._refused(csv_text("wave," + SUS_HEADER, rows), "IBAN")

    def test_pii_in_extra_field(self) -> None:
        text = csv_text(SUS_HEADER, SUS_ROWS) + ",".join(["3"] * 10) + ",someone@example.org\n"
        self._refused(text, "e-mail")

    def test_pii_message_does_not_repeat_value(self) -> None:
        rows: list[list[object]] = [["tester@example.com", *r] for r in SUS_ROWS]
        p = self.write("pii.csv", csv_text("cohort," + SUS_HEADER, rows))
        _rc, _out, err = run_cli(["--enable", str(p)])
        self.assertNotIn("tester@example.com", err)


# ------------------------------------------------------------------ hostile files


class HostileFileTests(TempDirCase):
    def test_symlink_refused(self) -> None:
        target = self.write("s.csv", csv_text(SUS_HEADER, SUS_ROWS))
        link = self.dir / "link.csv"
        link.symlink_to(target)
        rc, _out, err = run_cli(["--enable", str(link)])
        self.assertEqual(rc, 2)
        self.assertIn("symbolic link", err)

    def test_directory_refused(self) -> None:
        rc, _out, err = run_cli(["--enable", str(self.dir)])
        self.assertEqual(rc, 2)
        self.assertIn("not a regular file", err)

    def test_fifo_refused_without_hanging(self) -> None:
        fifo = self.dir / "fifo.csv"
        os.mkfifo(fifo)
        rc, _out, err = run_cli(["--enable", str(fifo)])
        self.assertEqual(rc, 2)
        self.assertIn("not a regular file", err)

    def test_socket_refused(self) -> None:
        sock_path = self.dir / "sock"
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            srv.bind(str(sock_path))
            rc, _out, err = run_cli(["--enable", str(sock_path)])
        finally:
            srv.close()
        self.assertEqual(rc, 2)
        self.assertIn("not a regular file", err)

    def test_invalid_utf8(self) -> None:
        p = self.write("bad.csv", SUS_HEADER.encode() + b"\n\xff\xfe\n")
        rc, _out, err = run_cli(["--enable", str(p)])
        self.assertEqual(rc, 2)
        self.assertIn("UTF-8", err)

    def test_utf16_bom(self) -> None:
        p = self.write("u16.csv", csv_text(SUS_HEADER, SUS_ROWS).encode("utf-16"))
        rc, _out, _err = run_cli(["--enable", str(p)])
        self.assertEqual(rc, 2)

    def test_nul_bytes(self) -> None:
        p = self.write("nul.csv", csv_text(SUS_HEADER, SUS_ROWS).encode() + b"\x00")
        rc, _out, err = run_cli(["--enable", str(p)])
        self.assertEqual(rc, 2)
        self.assertIn("NUL", err)

    def test_control_characters(self) -> None:
        p = self.write("ctl.csv", csv_text(SUS_HEADER, SUS_ROWS).encode() + b"\x07")
        rc, _out, err = run_cli(["--enable", str(p)])
        self.assertEqual(rc, 2)
        self.assertIn("control", err)

    def test_size_limit(self) -> None:
        p = self.write("s.csv", csv_text(SUS_HEADER, SUS_ROWS))
        rc, _out, err = run_cli(["--enable", "--max-bytes", "20", str(p)])
        self.assertEqual(rc, 2)
        self.assertIn("larger", err)

    def test_row_limit(self) -> None:
        p = self.write("s.csv", csv_text(SUS_HEADER, SUS_ROWS))
        rc, _out, err = run_cli(["--enable", "--max-rows", "3", str(p)])
        self.assertEqual(rc, 2)
        self.assertIn("data rows", err)

    def test_column_limit(self) -> None:
        header = SUS_HEADER + "," + ",".join(f"cohort{i}" for i in range(60))
        p = self.write("wide.csv", header + "\n")
        rc, _out, err = run_cli(["--enable", str(p)])
        self.assertEqual(rc, 2)
        self.assertIn("columns", err)

    def test_field_length_limit(self) -> None:
        rows: list[list[object]] = [["a" * 300, *r] for r in SUS_ROWS]
        p = self.write("long.csv", csv_text("cohort," + SUS_HEADER, rows))
        rc, _out, err = run_cli(["--enable", str(p)])
        self.assertEqual(rc, 2)
        self.assertIn("longer", err)

    def test_long_header(self) -> None:
        p = self.write("lh.csv", SUS_HEADER + "," + "h" * 80 + "\n")
        rc, _out, err = run_cli(["--enable", str(p)])
        self.assertEqual(rc, 2)
        self.assertIn("column name is longer", err)

    def test_malformed_quotes(self) -> None:
        p = self.write("mq.csv", SUS_HEADER + '\n"5,1,5,1,5,1,5,1,5,1\n')
        rc, _out, _err = run_cli(["--enable", str(p)])
        self.assertIn(rc, (1, 2))

    def test_empty_file(self) -> None:
        p = self.write("e.csv", "")
        rc, _out, err = run_cli(["--enable", str(p)])
        self.assertEqual(rc, 2)
        self.assertIn("empty", err)

    def test_duplicate_header(self) -> None:
        p = self.write("dup.csv", SUS_HEADER + ",q1\n")
        rc, _out, err = run_cli(["--enable", str(p)])
        self.assertEqual(rc, 2)
        self.assertIn("duplicate", err)

    def test_empty_header_name(self) -> None:
        p = self.write("eh.csv", SUS_HEADER + ",\n")
        rc, _out, err = run_cli(["--enable", str(p)])
        self.assertEqual(rc, 2)
        self.assertIn("empty column name", err)

    def test_formula_header_sanitised(self) -> None:
        p = self.write("f.csv", SUS_HEADER + ",=cmd|calc\n")
        rc, out, err = run_cli(["--enable", str(p)])
        self.assertEqual(rc, 2)
        self.assertIn("'=cmd", err)
        self.assertNotIn("\x1b", err + out)

    def test_bidi_header_sanitised(self) -> None:
        p = self.write("b.csv", SUS_HEADER + ",evil\u202ename\n")
        rc, _out, err = run_cli(["--enable", str(p)])
        self.assertEqual(rc, 2)
        self.assertNotIn("\u202e", err)

    def test_formula_in_answer_is_skipped_not_echoed(self) -> None:
        rows: list[list[object]] = [*SUS_ROWS, ["=1+1", 1, 5, 1, 5, 1, 5, 1, 5, 1]]
        p = self.write("fa.csv", csv_text(SUS_HEADER, rows))
        rc, out, _err = run_cli(["--enable", str(p)])
        self.assertEqual(rc, 1)
        self.assertNotIn("=1+1", out)


# ------------------------------------------------------------------ library entry


class LibraryTests(unittest.TestCase):
    def test_score_text(self) -> None:
        result = qs.score_text(csv_text(SUS_HEADER, SUS_ROWS), qs.Options())
        self.assertFalse(result["insufficient_data"])
        text = qs.render_text(result)
        self.assertIn("SUS", text)

    def test_main_returns_codes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "s.csv"
            p.write_text(csv_text(SUS_HEADER, SUS_ROWS), encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = qs.main(["--enable", str(p)])
            self.assertEqual(rc, 0)
            self.assertIn("n=6", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
