#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/wake_eval.py on synthetic detector scores (no audio at all)."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parent / "wake_eval.py"
_spec = importlib.util.spec_from_file_location("wake_eval", TOOL)
wake_eval = importlib.util.module_from_spec(_spec)
sys.modules["wake_eval"] = wake_eval
_spec.loader.exec_module(wake_eval)

HOUR_WINDOWS = 22500  # one hour at the 0.16 s hop of tools/wake_training/evaluate.py


def run(*args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    e = {k: v for k, v in os.environ.items() if k != "VILNA_WAKE_EVAL"}
    e.update(env or {})
    return subprocess.run(
        [sys.executable, str(TOOL), *args], capture_output=True, text=True, env=e, timeout=120
    )


def jsonl(rows: list[dict]) -> str:
    return "\n".join(json.dumps(r) for r in rows) + "\n"


def negative(lang, scores, stream="neg", duration_s=None, **extra):
    rows = []
    for i, s in enumerate(scores):
        r = {"kind": "negative", "lang": lang, "stream": stream, "index": i, "score": s}
        if duration_s is not None:
            r["duration_s"] = duration_s
        r.update(extra)
        rows.append(r)
    return rows


def positive(lang, bests, prefix="clip"):
    return [
        {"kind": "positive", "lang": lang, "clip": f"{prefix}-{i}", "score": s}
        for i, s in enumerate(bests)
    ]


def quiet_hour(lang, hits=(), level=0.95, stream="neg"):
    """One hour of low scores with activations at the given window indexes."""
    scores = [0.05] * HOUR_WINDOWS
    for i in hits:
        scores[i] = level
    return negative(lang, scores, stream=stream)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name: str, text: str | bytes) -> str:
        p = self.dir / name
        if isinstance(text, bytes):
            p.write_bytes(text)
        else:
            p.write_text(text, encoding="utf-8")
        return str(p)

    def report(self, *args: str) -> tuple[int, dict, str]:
        r = run("--enable", "--output", "json", *args)
        data = json.loads(r.stdout) if r.stdout.strip() else {}
        return r.returncode, data, r.stderr


def good_language(lang, fah_hits=(100,), positives=None):
    positives = positives if positives is not None else [0.99] * 9 + [0.5]
    return quiet_hour(lang, fah_hits) + positive(lang, positives)


class TestFlagAndUsage(Base):
    def test_off_by_default(self):
        f = self.write("a.jsonl", jsonl(good_language("ca")))
        r = run(f)
        self.assertEqual(r.returncode, 2)
        self.assertIn("wake_eval is off", r.stderr)

    def test_env_flag_values(self):
        f = self.write("a.jsonl", jsonl(good_language("ca")))
        for value, code in (("1", 0), ("0", 2), ("", 2), ("yes", 2), ("true", 2)):
            with self.subTest(value=value):
                self.assertEqual(run(f, env={"VILNA_WAKE_EVAL": value}).returncode, code)

    def test_enable_option(self):
        f = self.write("a.jsonl", jsonl(good_language("ca")))
        self.assertEqual(run("--enable", f).returncode, 0)

    def test_help(self):
        r = run("--help")
        self.assertEqual(r.returncode, 0)
        self.assertIn("--refractory", r.stdout)

    def test_unknown_option(self):
        self.assertEqual(run("--enable", "--bogus").returncode, 2)

    def test_no_files(self):
        r = run("--enable")
        self.assertEqual(r.returncode, 2)
        self.assertIn("no score files", r.stderr)

    def test_bad_numeric_options(self):
        f = self.write("a.jsonl", jsonl(good_language("ca")))
        for opt in (
            ["--refractory", "-1"],
            ["--refractory", "nan"],
            ["--max-fah", "inf"],
            ["--max-miss", "1.5"],
            ["--threshold", "2"],
            ["--hop", "0"],
            ["--sweep", "0.5,abc"],
            ["--sweep", "1.2"],
            ["--sweep", ""],
            ["--require", "english!"],
        ):
            with self.subTest(opt=opt):
                self.assertEqual(run("--enable", f, *opt).returncode, 2)


class TestMath(Base):
    def test_false_accepts_per_hour_exact(self):
        # Two activations an hour apart in one hour: 2.0 an hour.
        rows = quiet_hour("ca", (100, 100 + 22500 // 2)) + positive("ca", [0.9])
        code, rep, _ = self.report(self.write("a.jsonl", jsonl(rows)))
        self.assertEqual(code, 0)
        m = rep["languages"]["ca"]["at_detector_threshold"]
        self.assertEqual(m["false_accepts"], 2)
        self.assertAlmostEqual(m["negative_hours"], 1.0)
        self.assertAlmostEqual(m["false_accepts_per_hour"], 2.0)

    def test_consecutive_windows_are_one_activation(self):
        rows = quiet_hour("ca", (100, 101, 102, 103, 109)) + positive("ca", [0.9])
        _, rep, _ = self.report(self.write("a.jsonl", jsonl(rows)))
        self.assertEqual(rep["languages"]["ca"]["at_detector_threshold"]["false_accepts"], 1)

    def test_refractory_boundary(self):
        # 10 windows of 0.16 s are exactly 1.6 s: a new activation. 9 windows are not.
        for gap, expected in ((9, 1), (10, 2), (11, 2)):
            with self.subTest(gap=gap):
                rows = quiet_hour("ca", (100, 100 + gap)) + positive("ca", [0.9])
                _, rep, _ = self.report(self.write(f"g{gap}.jsonl", jsonl(rows)))
                got = rep["languages"]["ca"]["at_detector_threshold"]["false_accepts"]
                self.assertEqual(got, expected)

    def test_long_activation_stays_one(self):
        # 40 windows in a row above the threshold (6.4 s) are one activation.
        rows = quiet_hour("ca", range(100, 140)) + positive("ca", [0.9])
        _, rep, _ = self.report(self.write("a.jsonl", jsonl(rows)))
        self.assertEqual(rep["languages"]["ca"]["at_detector_threshold"]["false_accepts"], 1)

    def test_refractory_option(self):
        rows = quiet_hour("ca", (100, 105)) + positive("ca", [0.9])
        f = self.write("a.jsonl", jsonl(rows))
        _, rep, _ = self.report(f, "--refractory", "0")
        self.assertEqual(rep["languages"]["ca"]["at_detector_threshold"]["false_accepts"], 2)
        _, rep, _ = self.report(f, "--refractory", "5")
        self.assertEqual(rep["languages"]["ca"]["at_detector_threshold"]["false_accepts"], 1)

    def test_streams_do_not_share_cooldown(self):
        rows = negative("ca", [0.95, 0.1], stream="a", duration_s=1800)
        rows += negative("ca", [0.95, 0.1], stream="b", duration_s=1800)
        rows += positive("ca", [0.9])
        _, rep, _ = self.report(self.write("a.jsonl", jsonl(rows)))
        e = rep["languages"]["ca"]
        self.assertEqual(e["negative_streams"], 2)
        self.assertEqual(e["at_detector_threshold"]["false_accepts"], 2)

    def test_threshold_is_inclusive(self):
        # voice/wakenet.py: score >= threshold.
        rows = quiet_hour("ca", (100,), level=0.85) + positive("ca", [0.85, 0.8499])
        _, rep, _ = self.report(self.write("a.jsonl", jsonl(rows)))
        m = rep["languages"]["ca"]["at_detector_threshold"]
        self.assertEqual(m["false_accepts"], 1)
        self.assertEqual(m["misses"], 1)

    def test_clip_windows_joined_by_clip(self):
        rows = quiet_hour("ca")
        rows += [
            {"kind": "positive", "lang": "ca", "clip": "c1", "score": 0.2},
            {"kind": "positive", "lang": "ca", "clip": "c1", "score": 0.9},
            {"kind": "positive", "lang": "ca", "clip": "c2", "score": 0.3},
        ]
        _, rep, _ = self.report(self.write("a.jsonl", jsonl(rows)))
        e = rep["languages"]["ca"]
        self.assertEqual(e["positive_clips"], 2)
        self.assertAlmostEqual(e["at_detector_threshold"]["miss_rate"], 0.5)

    def test_miss_rate_exact(self):
        rows = quiet_hour("gl") + positive("gl", [0.99, 0.9, 0.86, 0.85, 0.84, 0.2, 0.1, 0.95])
        _, rep, _ = self.report(self.write("a.jsonl", jsonl(rows)))
        m = rep["languages"]["gl"]["at_detector_threshold"]
        self.assertEqual(m["misses"], 3)
        self.assertAlmostEqual(m["miss_rate"], 3 / 8)

    def test_duration_from_field_and_hop(self):
        rows = negative("eu", [0.1] * 10, duration_s=7200) + positive("eu", [0.9])
        _, rep, _ = self.report(self.write("a.jsonl", jsonl(rows)))
        self.assertAlmostEqual(rep["languages"]["eu"]["negative_hours"], 2.0)
        rows = negative("eu", [0.1] * 10) + positive("eu", [0.9])
        _, rep, _ = self.report(self.write("b.jsonl", jsonl(rows)))
        self.assertAlmostEqual(rep["languages"]["eu"]["negative_hours"], 10 * 0.16 / 3600)
        _, rep, _ = self.report(self.write("b.jsonl", jsonl(rows)), "--hop", "0.1")
        self.assertAlmostEqual(rep["languages"]["eu"]["negative_hours"], 1.0 / 3600)

    def test_timestamps_unsorted_are_sorted_with_note(self):
        rows = []
        for t, s in ((3.2, 0.95), (0.0, 0.95), (1.6, 0.1), (0.16, 0.95)):
            rows.append({"kind": "negative", "lang": "ca", "stream": "t", "t": t, "score": s})
        rows += positive("ca", [0.9])
        _, rep, _ = self.report(self.write("a.jsonl", jsonl(rows)))
        # sorted: 0.0 (0.95), 0.16 (0.95), 1.6 (0.1), 3.2 (0.95): two activations
        self.assertEqual(rep["languages"]["ca"]["at_detector_threshold"]["false_accepts"], 2)
        self.assertTrue(any("not sorted" in w for w in rep["warnings"]))

    def test_indexes_unsorted_are_sorted(self):
        rows = [
            {"kind": "negative", "lang": "ca", "index": 30, "score": 0.95},
            {"kind": "negative", "lang": "ca", "index": 0, "score": 0.95},
            {"kind": "negative", "lang": "ca", "index": 5, "score": 0.95},
        ] + positive("ca", [0.9])
        _, rep, _ = self.report(self.write("a.jsonl", jsonl(rows)))
        self.assertEqual(rep["languages"]["ca"]["at_detector_threshold"]["false_accepts"], 2)
        self.assertTrue(any("not sorted" in w for w in rep["warnings"]))

    def test_all_zero_scores(self):
        rows = negative("ca", [0.0] * HOUR_WINDOWS) + positive("ca", [0.0] * 5)
        _, rep, _ = self.report(self.write("a.jsonl", jsonl(rows)))
        e = rep["languages"]["ca"]
        self.assertEqual(e["at_detector_threshold"]["false_accepts"], 0)
        self.assertEqual(e["at_detector_threshold"]["miss_rate"], 1.0)
        # Threshold 0 fires on every score, and the whole hour is one activation.
        sweep = {p["threshold"]: p for p in e["sweep"]}
        self.assertEqual(e["recommended"], None)
        self.assertIn(0.5, sweep)

    def test_zero_hour_negative(self):
        rows = negative("ca", [0.9, 0.1], duration_s=0) + positive("ca", [0.9])
        code, rep, _ = self.report(self.write("a.jsonl", jsonl(rows)), "--check")
        e = rep["languages"]["ca"]
        self.assertIsNone(e["at_detector_threshold"]["false_accepts_per_hour"])
        self.assertIsNone(e["recommended"])
        self.assertEqual(code, 1)
        self.assertTrue(any("zero length" in w for w in rep["warnings"]))


class TestRecommendation(Base):
    def test_recommended_threshold_exact(self):
        # Negatives: one activation at 0.90 in an hour -> FAH 1 at <= 0.90, 0 above.
        # Positives: 0.95 x8, 0.88, 0.80. Target FAH <= 0.3 needs threshold > 0.90;
        # the lowest such is 0.95 (miss 2 of 10 = 0.2).
        rows = quiet_hour("eu", (500,), level=0.90)
        rows += positive("eu", [0.95] * 8 + [0.88, 0.80])
        _, rep, _ = self.report(self.write("a.jsonl", jsonl(rows)))
        r = rep["languages"]["eu"]["recommended"]
        self.assertAlmostEqual(r["threshold"], 0.95)
        self.assertEqual(r["false_accepts"], 0)
        self.assertAlmostEqual(r["miss_rate"], 0.2)

    def test_fewest_misses_wins(self):
        # No false accepts at all: the lowest threshold that keeps misses <= 20 %.
        # 1 of 5 missed is 0.2, the target; 2 of 5 would be 0.4.
        rows = quiet_hour("ca") + positive("ca", [0.3, 0.6, 0.7, 0.8, 0.9])
        _, rep, _ = self.report(self.write("a.jsonl", jsonl(rows)))
        r = rep["languages"]["ca"]["recommended"]
        self.assertAlmostEqual(r["threshold"], 0.3)
        self.assertEqual(r["misses"], 0)

    def test_tie_fewest_false_accepts_then_lowest(self):
        rows = quiet_hour("gl", (10,), level=0.5) + positive("gl", [0.9] * 5)
        _, rep, _ = self.report(self.write("a.jsonl", jsonl(rows)))
        r = rep["languages"]["gl"]["recommended"]
        # misses 0 for thresholds up to 0.9; above 0.5 no false accepts; lowest is >0.5 -> 0.9
        self.assertEqual(r["misses"], 0)
        self.assertEqual(r["false_accepts"], 0)
        self.assertAlmostEqual(r["threshold"], 0.9)

    def test_never_threshold_when_all_missed_allowed(self):
        # Every negative window scores 1.0, so only a threshold above 1 is quiet.
        rows = negative("ca", [1.0] * HOUR_WINDOWS) + positive("ca", [0.1] * 5)
        _, rep, _ = self.report(
            self.write("a.jsonl", jsonl(rows)), "--max-miss", "1", "--max-fah", "0"
        )
        self.assertEqual(rep["languages"]["ca"]["recommended"]["threshold"], ">1")

    def test_no_threshold_meets_targets(self):
        rows = quiet_hour("eu", (100,), level=0.99) + positive("eu", [0.5] * 5)
        code, rep, _ = self.report(self.write("a.jsonl", jsonl(rows)))
        self.assertEqual(code, 0)
        self.assertIsNone(rep["languages"]["eu"]["recommended"])
        self.assertTrue(any("no threshold meets" in w for w in rep["warnings"]))
        code, rep, _ = self.report(self.write("a.jsonl", jsonl(rows)), "--check")
        self.assertEqual(code, 1)
        self.assertTrue(any(f.startswith("eu: no threshold") for f in rep["failures"]))

    def test_targets_are_configurable(self):
        rows = quiet_hour("eu", (100,), level=0.99) + positive("eu", [0.5] * 5)
        f = self.write("a.jsonl", jsonl(rows))
        _, rep, _ = self.report(f, "--max-fah", "2", "--max-miss", "1")
        self.assertIsNotNone(rep["languages"]["eu"]["recommended"])

    def test_three_languages_and_overall(self):
        rows = []
        for lang in ("ca", "gl", "eu"):
            rows += good_language(lang)
        code, rep, _ = self.report(self.write("a.jsonl", jsonl(rows)), "--check")
        self.assertEqual(code, 0, rep.get("failures"))
        self.assertEqual(list(rep["languages"]), ["ca", "eu", "gl", "all"])
        self.assertEqual(rep["languages"]["all"]["positive_clips"], 30)
        self.assertAlmostEqual(rep["languages"]["all"]["negative_hours"], 3.0)
        for lang in ("ca", "gl", "eu", "all"):
            self.assertIsNotNone(rep["languages"][lang]["recommended"])

    def test_missing_language(self):
        rows = good_language("ca") + good_language("gl")
        f = self.write("a.jsonl", jsonl(rows))
        code, rep, _ = self.report(f)
        self.assertEqual(code, 0)
        self.assertEqual(rep["languages"]["eu"]["status"], "no data")
        self.assertIn("eu: no data for this language", rep["warnings"])
        code, rep, _ = self.report(f, "--check")
        self.assertEqual(code, 1)
        self.assertIn("eu: no data for this language", rep["failures"])
        code, _, _ = self.report(f, "--check", "--require", "")
        self.assertEqual(code, 0)

    def test_valencian_is_normalised(self):
        rows = good_language("ca-valencia")
        rows += negative("ca_ES@valencia", [0.05] * HOUR_WINDOWS, stream="neg2")
        rows += positive("ca_ES@valencia", [0.99] * 9 + [0.5], prefix="other")
        _, rep, _ = self.report(self.write("a.jsonl", jsonl(rows)))
        self.assertIn("ca@valencia", rep["languages"])
        self.assertEqual(rep["languages"]["ca@valencia"]["positive_clips"], 20)

    def test_check_threshold_pass_and_fail(self):
        rows = []
        for lang in ("ca", "gl", "eu"):
            rows += good_language(lang, fah_hits=(), positives=[0.99] * 8 + [0.5] * 2)
        f = self.write("a.jsonl", jsonl(rows))
        code, rep, _ = self.report(f, "--check", "--threshold", "0.85")
        self.assertEqual(code, 0, rep["failures"])
        self.assertIn("at_check_threshold", rep["languages"]["ca"])
        rows_low = []
        for lang in ("ca", "gl", "eu"):
            rows_low += quiet_hour(lang, (100,), level=0.6)
            rows_low += positive(lang, [0.99] * 8 + [0.5] * 2)
        low = self.write("low.jsonl", jsonl(rows_low))
        code, rep, _ = self.report(low, "--check", "--threshold", "0.55")
        self.assertEqual(code, 1)
        self.assertTrue(any("false accepts an hour at 0.55" in x for x in rep["failures"]))
        code, rep, _ = self.report(f, "--check", "--threshold", "0.995")
        self.assertEqual(code, 1)
        self.assertTrue(any("miss rate" in x for x in rep["failures"]))
        # Without --check a missed target is only reported.
        code, _, _ = self.report(low, "--threshold", "0.55")
        self.assertEqual(code, 0)

    def test_sweep_points(self):
        rows = good_language("ca")
        _, rep, _ = self.report(self.write("a.jsonl", jsonl(rows)), "--sweep", "0.99,0.5,0.5")
        self.assertEqual([p["threshold"] for p in rep["languages"]["ca"]["sweep"]], [0.5, 0.99])
        _, rep, _ = self.report(self.write("a.jsonl", jsonl(rows)))
        self.assertEqual(
            [p["threshold"] for p in rep["languages"]["ca"]["sweep"]],
            [0.5, 0.7, 0.85, 0.92, 0.97, 0.99],
        )


class TestFormats(Base):
    def base_rows(self):
        rows = []
        for lang in ("ca", "gl", "eu"):
            rows += quiet_hour(lang, (100,)) + positive(lang, [0.9] * 4 + [0.7])
        return rows

    def test_csv(self):
        rows = self.base_rows()
        cols = ["kind", "lang", "stream", "clip", "index", "score"]
        text = ",".join(cols) + "\n"
        for r in rows:
            text += ",".join(str(r.get(c, "")) for c in cols) + "\n"
        code, rep, _ = self.report(self.write("a.csv", text))
        self.assertEqual(code, 0)
        self.assertEqual(rep["languages"]["ca"]["at_detector_threshold"]["false_accepts"], 1)
        self.assertAlmostEqual(rep["languages"]["gl"]["at_detector_threshold"]["miss_rate"], 0.2)

    def test_json_document(self):
        doc = {"hop_s": 0.16, "negative": [], "positive": []}
        for lang in ("ca", "gl", "eu"):
            scores = [0.05] * HOUR_WINDOWS
            scores[100] = 0.95
            doc["negative"].append({"lang": lang, "stream": "n", "scores": scores})
            for s in [0.9] * 4 + [0.7]:
                doc["positive"].append({"lang": lang, "scores": [0.1, s]})
        code, rep, _ = self.report(self.write("a.json", json.dumps(doc)))
        self.assertEqual(code, 0)
        self.assertEqual(rep["languages"]["eu"]["at_detector_threshold"]["false_accepts"], 1)
        self.assertEqual(rep["languages"]["eu"]["positive_clips"], 5)
        self.assertAlmostEqual(rep["languages"]["eu"]["at_detector_threshold"]["miss_rate"], 0.2)

    def test_json_document_hop(self):
        doc = {"hop_s": 0.1, "negative": [{"lang": "ca", "scores": [0.1] * 100}]}
        _, rep, _ = self.report(self.write("a.json", json.dumps(doc)))
        self.assertAlmostEqual(rep["languages"]["ca"]["negative_hours"], 10 / 3600)

    def test_format_option_and_unknown_suffix(self):
        f = self.write("scores.txt", jsonl(self.base_rows()))
        self.assertEqual(run("--enable", f).returncode, 2)
        self.assertEqual(run("--enable", "--format", "jsonl", f).returncode, 0)

    def test_several_files(self):
        a = self.write("ca.jsonl", jsonl(good_language("ca")))
        b = self.write("gl.jsonl", jsonl(good_language("gl")))
        c = self.write("eu.jsonl", jsonl(good_language("eu")))
        code, rep, _ = self.report(a, b, c, "--check")
        self.assertEqual(code, 0, rep["failures"])

    def test_text_and_markdown_output(self):
        f = self.write("a.jsonl", jsonl(self.base_rows()))
        r = run("--enable", f)
        self.assertEqual(r.returncode, 0)
        self.assertIn("recommended", r.stdout)
        self.assertIn("result: OK", r.stdout)
        r = run("--enable", "--output", "markdown", f, "--no-sweep")
        self.assertIn("| language |", r.stdout)
        self.assertNotIn("Sweep", r.stdout)

    def test_library_functions(self):
        st = wake_eval.Stream("ca", "s", [0.0, 0.16, 1.6, 1.76], [0.9, 0.9, 0.5, 0.9], 2.0)
        self.assertEqual(wake_eval.false_accepts(st, 0.85, 1.6), 2)
        self.assertEqual(wake_eval.false_accepts(st, 0.95, 1.6), 0)


class TestHostileInput(Base):
    def assertInputError(self, *args, text=None):
        r = run("--enable", *args)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertEqual(r.stdout, "")
        if text:
            self.assertIn(text, r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_missing_file(self):
        self.assertInputError(str(self.dir / "nope.jsonl"), text="cannot read")

    def test_empty_file(self):
        self.assertInputError(self.write("a.jsonl", ""), text="empty")
        self.assertInputError(self.write("b.jsonl", "\n\n"), text="empty")

    def test_directory(self):
        self.assertInputError(str(self.dir))
        self.assertInputError("--format", "jsonl", str(self.dir), text="not a regular file")

    def test_symlink(self):
        f = self.write("a.jsonl", jsonl(good_language("ca")))
        link = self.dir / "link.jsonl"
        link.symlink_to(f)
        self.assertInputError(str(link), text="symbolic link")

    def test_fifo(self):
        fifo = self.dir / "fifo.jsonl"
        os.mkfifo(fifo)
        self.assertInputError(str(fifo), text="not a regular file")

    def test_oversized(self):
        p = self.dir / "big.jsonl"
        with p.open("wb") as fh:
            fh.truncate(wake_eval.MAX_FILE_BYTES + 1)
        self.assertInputError(str(p), text="larger than")

    def test_nul_and_not_utf8(self):
        self.assertInputError(self.write("a.jsonl", b"{}\x00\n"), text="NUL")
        self.assertInputError(self.write("b.jsonl", b"\xff\xfe\n"), text="UTF-8")

    def test_deeply_nested(self):
        deep = "[" * 40 + "]" * 40
        self.assertInputError(self.write("a.jsonl", '{"kind": ' + deep + "}\n"), text="deeper")
        self.assertInputError(self.write("b.json", '{"negative": ' + deep + "}"), text="deeper")
        # Brackets inside strings do not count.
        rows = good_language("ca")
        rows[0]["stream"] = "[" * 40
        self.assertEqual(run("--enable", self.write("c.jsonl", jsonl(rows))).returncode, 0)

    def test_malformed_json(self):
        for text in ("{bad\n", "[1, 2]\n", '{"kind": "negative", "kind": "positive"}\n'):
            with self.subTest(text=text):
                self.assertInputError(self.write("a.jsonl", text))

    def test_nan_inf_and_range(self):
        for bad in ("NaN", "Infinity", "-Infinity", "1.5", "-0.1", '"high"', "true", "null"):
            line = '{"kind": "negative", "lang": "ca", "score": ' + bad + "}\n"
            with self.subTest(bad=bad):
                self.assertInputError(self.write("a.jsonl", line))
        self.assertInputError(
            self.write("c.csv", "kind,lang,score\nnegative,ca,nan\n"), text="finite"
        )

    def test_bad_fields(self):
        cases = [
            {"kind": "maybe", "lang": "ca", "score": 0.1},
            {"lang": "ca", "score": 0.1},
            {"kind": "negative", "score": 0.1},
            {"kind": "negative", "lang": "", "score": 0.1},
            {"kind": "negative", "lang": 5, "score": 0.1},
            {"kind": "negative", "lang": "ca"},
            {"kind": "negative", "lang": "ca", "score": 0.1, "index": -1},
            {"kind": "negative", "lang": "ca", "score": 0.1, "index": 1.5},
            {"kind": "negative", "lang": "ca", "score": 0.1, "t": -2},
            {"kind": "negative", "lang": "ca", "score": 0.1, "hop_s": 0},
            {"kind": "negative", "lang": "ca", "score": 0.1, "duration_s": -1},
            {"kind": "negative", "lang": "ca", "score": 0.1, "stream": "a\u0007b"},
            {"kind": "positive", "lang": "ca", "score": 0.1, "clip": ["x"]},
        ]
        for rec in cases:
            with self.subTest(rec=rec):
                self.assertInputError(self.write("a.jsonl", jsonl([rec])))

    def test_duplicate_index(self):
        rows = [
            {"kind": "negative", "lang": "ca", "index": 3, "score": 0.1},
            {"kind": "negative", "lang": "ca", "index": 3, "score": 0.2},
        ]
        self.assertInputError(self.write("a.jsonl", jsonl(rows)), text="twice")

    def test_conflicting_duration(self):
        rows = negative("ca", [0.1, 0.2])
        rows[0]["duration_s"] = 10
        rows[1]["duration_s"] = 20
        self.assertInputError(self.write("a.jsonl", jsonl(rows)), text="several duration_s")

    def test_bad_csv(self):
        self.assertInputError(self.write("a.csv", "lang,score\nca,0.1\n"), text="kind")
        self.assertInputError(self.write("b.csv", "kind,lang,score\nnegative,ca\n"), text="cells")
        self.assertInputError(self.write("c.csv", "kind,kind,lang,score\n"), text="repeats")

    def test_bad_json_document(self):
        self.assertInputError(self.write("a.json", "[]"))
        self.assertInputError(self.write("b.json", '{"negative": {}}'))
        self.assertInputError(self.write("c.json", '{"negative": [{"lang": "ca", "scores": 0.1}]}'))
        self.assertInputError(
            self.write("d.json", '{"negative": [{"lang": "ca", "scores": [0.1], "t": []}]}')
        )
        self.assertInputError(self.write("e.json", '{"negative": [], "positive": []}'))

    def test_unknown_fields_are_noted(self):
        rows = good_language("ca")
        rows[0]["speaker"] = "synthetic"
        code, rep, _ = self.report(self.write("a.jsonl", jsonl(rows)))
        self.assertEqual(code, 0)
        self.assertTrue(any("unknown fields" in w for w in rep["warnings"]))

    def test_bom_is_accepted(self):
        f = self.write("a.jsonl", b"\xef\xbb\xbf" + jsonl(good_language("ca")).encode())
        self.assertEqual(run("--enable", f).returncode, 0)

    def test_too_many_files(self):
        f = self.write("a.jsonl", jsonl(good_language("ca")))
        self.assertInputError(*([f] * (wake_eval.MAX_FILES + 1)), text="more than")


if __name__ == "__main__":
    unittest.main()
