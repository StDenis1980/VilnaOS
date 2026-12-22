#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit, hostile and CLI tests for tools/llm_timing_report.py (D211)."""

from __future__ import annotations

import ast
import json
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

import llm_timing_report as ltr  # noqa: E402

TOOL = HERE / "llm_timing_report.py"
FIXTURES = HERE / "fixtures" / "llm_timing"


class TestFixturesAndParsing(unittest.TestCase):
    def test_before_classic_fixture(self) -> None:
        text = ltr.read_log_safely(FIXTURES / "before_classic.log")
        records, stats = ltr.parse_log_text(text)
        self.assertEqual(len(records), 4)
        self.assertEqual(stats.malformed_lines, 0)
        self.assertEqual(stats.oversized_lines, 0)
        self.assertEqual(stats.formats_seen, ("classic",))

        summary = ltr.summarize(records, stats)
        self.assertEqual(summary.requests, 4)
        self.assertEqual(summary.total_prompt_tokens, 2240)
        self.assertEqual(summary.total_cached_tokens, 2160)
        self.assertEqual(summary.total_predicted_tokens, 312)
        self.assertEqual(summary.cache_records, 4)
        self.assertAlmostEqual(summary.gen_tok_s_weighted or 0.0, 312 / 12.7, places=4)
        self.assertAlmostEqual(summary.prompt_tok_s_weighted or 0.0, 500.0, places=4)
        self.assertAlmostEqual(summary.cache_share_weighted or 0.0, 2160 / 4400, places=4)
        # TTFTs: 1640, 841.6667, 1000, 1161.6667 -> median = (1000 + 1161.6667)/2 = 1080.8333
        self.assertAlmostEqual(summary.ttft_ms_p50 or 0.0, 1080.8333, places=3)
        self.assertAlmostEqual(summary.ttft_ms_min or 0.0, 841.6667, places=3)
        self.assertAlmostEqual(summary.ttft_ms_max or 0.0, 1640.0, places=3)

    def test_after_classic_fixture(self) -> None:
        text = ltr.read_log_safely(FIXTURES / "after_classic.log")
        records, stats = ltr.parse_log_text(text)
        self.assertEqual(len(records), 4)
        summary = ltr.summarize(records, stats)
        self.assertAlmostEqual(summary.gen_tok_s_weighted or 0.0, 32.0, places=4)
        self.assertAlmostEqual(summary.prompt_tok_s_weighted or 0.0, 666.6667, places=3)
        # Cached tokens: 0 + 840 + 1020 + 1200 = 3060 of 4400 = 69.545%
        self.assertEqual(summary.total_cached_tokens, 3060)
        self.assertAlmostEqual(summary.cache_share_weighted or 0.0, 3060 / 4400, places=4)

    def test_modern_jsonl_fixture(self) -> None:
        text = ltr.read_log_safely(FIXTURES / "modern_jsonl.log")
        records, stats = ltr.parse_log_text(text)
        self.assertEqual(len(records), 3)
        self.assertEqual(stats.malformed_lines, 0)
        self.assertEqual(stats.formats_seen, ("jsonl",))
        # Record 3 has explicit ttft_ms = 145.0
        self.assertAlmostEqual(records[2].ttft_ms, 145.0, places=4)
        self.assertEqual(records[2].slot_id, 1)
        self.assertEqual(records[2].task_id, 12)
        summary = ltr.summarize(records, stats)
        self.assertAlmostEqual(summary.gen_tok_s_weighted or 0.0, 40.0, places=4)
        self.assertEqual(summary.total_cached_tokens, 1490)

    def test_kv_and_mixed_formats(self) -> None:
        log = "\n".join(
            [
                "srv  log_server_r: POST /v1/chat/completions 200 | id 0 | task 5 | "
                "cache_n=900 prompt_n=100 prompt_ms=200.0 predicted_n=50 predicted_ms=1000.0",
                "slot update_slots: id 1 | task 6 | n_prompt_tokens_cache = 500, "
                "n_prompt_tokens_processed = 500",
                "llama_print_timings: prompt eval time = 500.0 ms / 500 tokens",
                "llama_print_timings: eval time = 2000.0 ms / 100 tokens",
                '{"prompt_n": 200, "prompt_ms": 250.0, "predicted_n": 40, "predicted_ms": 800.0}',
            ]
        )
        records, stats = ltr.parse_log_text(log)
        self.assertEqual(len(records), 3)
        self.assertEqual(stats.malformed_lines, 0)
        self.assertEqual(stats.formats_seen, ("classic", "jsonl", "kv"))
        self.assertEqual(records[0].cache_n, 900)
        self.assertAlmostEqual(records[0].cache_share or 0.0, 0.9, places=4)
        self.assertEqual(records[1].cache_n, 500)
        self.assertAlmostEqual(records[1].cache_share or 0.0, 0.5, places=4)
        self.assertIsNone(records[2].cache_n)
        self.assertIsNone(records[2].cache_share)

    def test_kv_with_explicit_ttft(self) -> None:
        line = (
            "slot print_timing: id 2 | task 9 | cache_n = 100, prompt_n = 100, "
            "prompt_ms = 120.0, predicted_n = 20, predicted_ms = 400.0, ttft_ms = 135.5"
        )
        records, stats = ltr.parse_log_text(line)
        self.assertEqual(len(records), 1)
        self.assertEqual(stats.malformed_lines, 0)
        self.assertAlmostEqual(records[0].ttft_ms, 135.5, places=4)
        self.assertEqual(records[0].slot_id, 2)
        self.assertEqual(records[0].task_id, 9)

    def test_zero_division_and_full_cache_hit(self) -> None:
        rec_full_cache = ltr.TimingRecord(
            prompt_n=0, prompt_ms=0.0, predicted_n=50, predicted_ms=1000.0, cache_n=500
        )
        self.assertIsNone(rec_full_cache.prompt_tok_s)
        self.assertAlmostEqual(rec_full_cache.gen_tok_s or 0.0, 50.0, places=4)
        self.assertAlmostEqual(rec_full_cache.ttft_ms, 20.0, places=4)
        self.assertAlmostEqual(rec_full_cache.cache_share or 0.0, 1.0, places=4)

        rec_zero_all = ltr.TimingRecord(
            prompt_n=0, prompt_ms=0.0, predicted_n=0, predicted_ms=0.0, cache_n=0
        )
        self.assertIsNone(rec_zero_all.prompt_tok_s)
        self.assertIsNone(rec_zero_all.gen_tok_s)
        self.assertAlmostEqual(rec_zero_all.ttft_ms, 0.0, places=4)
        self.assertIsNone(rec_zero_all.cache_share)

    def test_empty_records_summary(self) -> None:
        stats = ltr.ParseStats(lines_read=0, malformed_lines=0, oversized_lines=0, formats_seen=())
        summary = ltr.summarize([], stats)
        self.assertEqual(summary.requests, 0)
        self.assertIsNone(summary.gen_tok_s_weighted)
        self.assertIsNone(summary.ttft_ms_p50)
        self.assertIsNone(summary.cache_share_weighted)
        md = ltr.render_summary_markdown(summary, label="empty.log")
        self.assertIn("N/A", md)


class TestComparison(unittest.TestCase):
    def _summary_from_records(self, records: list[ltr.TimingRecord]) -> ltr.LogSummary:
        stats = ltr.ParseStats(
            lines_read=len(records), malformed_lines=0, oversized_lines=0, formats_seen=("jsonl",)
        )
        return ltr.summarize(records, stats)

    def test_before_after_fixtures_improved(self) -> None:
        b_rec, b_st = ltr.parse_log_text(ltr.read_log_safely(FIXTURES / "before_classic.log"))
        a_rec, a_st = ltr.parse_log_text(ltr.read_log_safely(FIXTURES / "after_classic.log"))
        report = ltr.compare_summaries(ltr.summarize(b_rec, b_st), ltr.summarize(a_rec, a_st))
        self.assertFalse(report.has_regression)
        by_name = {m.name: m for m in report.metrics}
        self.assertEqual(by_name["gen_tok_s_weighted"].status, "IMPROVED")
        self.assertEqual(by_name["ttft_ms_p50"].status, "IMPROVED")
        self.assertEqual(by_name["cache_share_weighted"].status, "IMPROVED")
        md = ltr.render_comparison_markdown(report)
        self.assertIn("Result: OK", md)

    def test_regression_in_gen_speed(self) -> None:
        before = self._summary_from_records(
            [
                ltr.TimingRecord(
                    prompt_n=100, prompt_ms=100.0, predicted_n=100, predicted_ms=2500.0, cache_n=400
                ),
            ]
        )
        after = self._summary_from_records(
            [
                ltr.TimingRecord(
                    prompt_n=100, prompt_ms=100.0, predicted_n=100, predicted_ms=3000.0, cache_n=400
                ),
            ]
        )
        report = ltr.compare_summaries(before, after)
        self.assertTrue(report.has_regression)
        self.assertIn("gen_tok_s_weighted", report.regressions)

    def test_regression_in_ttft(self) -> None:
        before = self._summary_from_records(
            [
                ltr.TimingRecord(
                    prompt_n=100, prompt_ms=200.0, predicted_n=100, predicted_ms=2500.0, cache_n=400
                ),
            ]
        )
        after = self._summary_from_records(
            [
                ltr.TimingRecord(
                    prompt_n=100, prompt_ms=300.0, predicted_n=100, predicted_ms=2500.0, cache_n=400
                ),
            ]
        )
        report = ltr.compare_summaries(before, after)
        self.assertTrue(report.has_regression)
        self.assertIn("ttft_ms_p50", report.regressions)

    def test_regression_in_cache_share(self) -> None:
        before = self._summary_from_records(
            [
                ltr.TimingRecord(
                    prompt_n=200, prompt_ms=200.0, predicted_n=100, predicted_ms=2500.0, cache_n=800
                ),
            ]
        )
        after = self._summary_from_records(
            [
                ltr.TimingRecord(
                    prompt_n=300, prompt_ms=200.0, predicted_n=100, predicted_ms=2500.0, cache_n=700
                ),
            ]
        )
        report = ltr.compare_summaries(before, after)
        self.assertTrue(report.has_regression)
        self.assertIn("cache_share_weighted", report.regressions)

    def test_within_thresholds_is_ok(self) -> None:
        # Within defaults: 4% gen drop (<5%), 5% TTFT rise (<10%), 2pp cache drop (<5pp)
        before = self._summary_from_records(
            [
                ltr.TimingRecord(
                    prompt_n=200, prompt_ms=200.0, predicted_n=100, predicted_ms=2500.0, cache_n=800
                ),
            ]
        )
        after = self._summary_from_records(
            [
                ltr.TimingRecord(
                    prompt_n=220, prompt_ms=210.0, predicted_n=96, predicted_ms=2500.0, cache_n=780
                ),
            ]
        )
        report = ltr.compare_summaries(before, after)
        self.assertFalse(report.has_regression)
        by_name = {m.name: m for m in report.metrics}
        self.assertEqual(by_name["gen_tok_s_weighted"].status, "OK")
        self.assertEqual(by_name["ttft_ms_p50"].status, "OK")
        self.assertEqual(by_name["cache_share_weighted"].status, "OK")

    def test_missing_cache_gives_na_without_regression(self) -> None:
        before = self._summary_from_records(
            [
                ltr.TimingRecord(
                    prompt_n=100, prompt_ms=100.0, predicted_n=50, predicted_ms=1000.0, cache_n=None
                ),
            ]
        )
        after = self._summary_from_records(
            [
                ltr.TimingRecord(
                    prompt_n=100, prompt_ms=100.0, predicted_n=50, predicted_ms=1000.0, cache_n=None
                ),
            ]
        )
        report = ltr.compare_summaries(before, after)
        self.assertFalse(report.has_regression)
        by_name = {m.name: m for m in report.metrics}
        self.assertEqual(by_name["cache_share_weighted"].status, "N/A")


class TestHostileInputs(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_rejects_symlink(self) -> None:
        real = self.tmp / "real.log"
        real.write_text("ok\n", encoding="utf-8")
        link = self.tmp / "link.log"
        link.symlink_to(real)
        with self.assertRaises(ltr.InputError):
            ltr.read_log_safely(link)

    def test_rejects_directory_and_missing(self) -> None:
        with self.assertRaises(ltr.InputError):
            ltr.read_log_safely(self.tmp)
        with self.assertRaises(ltr.InputError):
            ltr.read_log_safely(self.tmp / "does_not_exist.log")

    def test_rejects_oversized_file(self) -> None:
        big = self.tmp / "big.log"
        big.write_bytes(b"a" * 2048)
        with self.assertRaises(ltr.InputError):
            ltr.read_log_safely(big, max_bytes=1024)

    def test_rejects_binary_nul_and_invalid_utf8(self) -> None:
        nul = self.tmp / "nul.log"
        nul.write_bytes(b"prompt_n=10\x00predicted_n=5\n")
        with self.assertRaises(ltr.InputError):
            ltr.read_log_safely(nul)

        bad_utf8 = self.tmp / "bad.log"
        bad_utf8.write_bytes(b"\xff\xfe\xfd\n")
        with self.assertRaises(ltr.InputError):
            ltr.read_log_safely(bad_utf8)

    def test_rejects_excessive_line_count(self) -> None:
        text = "info line\n" * 50
        with self.assertRaises(ltr.InputError):
            ltr.parse_log_text(text, max_lines=20)

    def test_skips_oversized_line_and_survives_redos_shape(self) -> None:
        huge_line = "prompt eval time = " + (" " * 70_000) + "10 ms / 5 tokens"
        redos_line = "n_past = 1 " + ("a " * 25_000) + "n_prompt_tokens = 2"
        valid = '{"prompt_n": 100, "prompt_ms": 100.0, "predicted_n": 20, "predicted_ms": 400.0}'
        t0 = time.monotonic()
        records, stats = ltr.parse_log_text(f"{huge_line}\n{redos_line}\n{valid}\n")
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 0.5)
        self.assertEqual(len(records), 1)
        self.assertEqual(stats.oversized_lines, 1)

    def test_malformed_json_nan_inf_negative_bool_and_deep_nesting(self) -> None:
        deep = ('{"a":' * 40) + "1" + ("}" * 40)
        lines = [
            "{not json at all",
            "[1, 2, 3]",
            deep,
            '{"prompt_n": 10, "prompt_ms": NaN, "predicted_n": 5, "predicted_ms": 100.0}',
            '{"prompt_n": 10, "prompt_ms": Infinity, "predicted_n": 5, "predicted_ms": 100.0}',
            '{"prompt_n": -1, "prompt_ms": 10.0, "predicted_n": 5, "predicted_ms": 100.0}',
            '{"prompt_n": true, "prompt_ms": 10.0, "predicted_n": 5, "predicted_ms": 100.0}',
            '{"prompt_n": 10, "prompt_ms": true, "predicted_n": 5, "predicted_ms": 100.0}',
            '{"prompt_n": 10.5, "prompt_ms": 10.0, "predicted_n": 5, "predicted_ms": 100.0}',
            '{"prompt_n": 10, "prompt_ms": 10.0, "predicted_n": 5, '
            '"predicted_ms": 100.0, "cache_n": -3}',
            '{"prompt_n": 10, "prompt_ms": 10.0, "predicted_n": 5, '
            '"predicted_ms": 100.0, "ttft_ms": -1.0}',
            '{"prompt_n": 10, "prompt_ms": 10.0, "predicted_n": 5, "predicted_ms": 100.0}',
        ]
        records, stats = ltr.parse_log_text("\n".join(lines))
        self.assertEqual(len(records), 1)
        # "[1, 2, 3]" does not start with "{", so 9 malformed JSON lines
        self.assertEqual(stats.malformed_lines, 10)

    def test_malformed_kv_and_classic_partial_blocks(self) -> None:
        lines = [
            "srv: prompt_ms=100.0 predicted_ms=200.0",  # missing prompt_n, predicted_n
            "srv: prompt_n=10 prompt_ms=-5.0 predicted_n=5 predicted_ms=100.0",
            "srv: prompt_n=10 prompt_ms=10.0 predicted_n=5 predicted_ms=100.0 cache_n=-1",
            "slot update_slots: id 0 | task 1 | "
            "n_past = 0, n_prompt_tokens = 50, n_prompt_tokens_processed = 100",
            "llama_perf_context_print: eval time = 500.0 ms / 10 runs",  # orphan eval
            "llama_perf_context_print: prompt eval time = 100.0 ms / 50 tokens",
            "llama_perf_context_print: total time = 100.0 ms / 50 tokens",  # flushes prompt-only
            "llama_perf_context_print: eval time = 500.0 ms / 10 runs",  # must be orphan now
        ]
        records, stats = ltr.parse_log_text("\n".join(lines))
        self.assertEqual(len(records), 0)
        self.assertEqual(stats.malformed_lines, 6)


class TestCLIAndContracts(unittest.TestCase):
    def _run(
        self, *args: str, env_override: dict[str, str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        env = {k: v for k, v in os.environ.items() if k != ltr.ENV_FLAG}
        if env_override:
            env.update(env_override)
        return subprocess.run(
            [sys.executable, str(TOOL), *args],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )

    def test_switched_off_by_default(self) -> None:
        res = self._run("report", str(FIXTURES / "before_classic.log"))
        self.assertEqual(res.returncode, 2)
        self.assertIn(ltr.ENV_FLAG, res.stderr)

    def test_help_works_when_switched_off(self) -> None:
        res = self._run("--help")
        self.assertEqual(res.returncode, 0)
        self.assertIn("llama-server", res.stdout)

    def test_report_markdown_and_json(self) -> None:
        res_md = self._run(
            "report",
            str(FIXTURES / "before_classic.log"),
            env_override={ltr.ENV_FLAG: "1"},
        )
        self.assertEqual(res_md.returncode, 0, res_md.stderr)
        self.assertIn("LLM timing report", res_md.stdout)
        self.assertIn("Requests parsed", res_md.stdout)

        res_json = self._run(
            "--enable",
            "--format",
            "json",
            "report",
            str(FIXTURES / "modern_jsonl.log"),
        )
        self.assertEqual(res_json.returncode, 0, res_json.stderr)
        payload = json.loads(res_json.stdout)
        self.assertEqual(payload["requests"], 3)
        self.assertEqual(payload["gen_tok_s_weighted"], 40.0)

    def test_require_records_exit_1_on_empty(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            empty = Path(td) / "empty.log"
            empty.write_text("just noise\n", encoding="utf-8")
            res0 = self._run("--enable", "report", str(empty))
            self.assertEqual(res0.returncode, 0)
            res1 = self._run("--enable", "report", "--require-records", str(empty))
            self.assertEqual(res1.returncode, 1)

    def test_compare_exit_0_and_exit_1(self) -> None:
        ok = self._run(
            "--enable",
            "compare",
            str(FIXTURES / "before_classic.log"),
            str(FIXTURES / "after_classic.log"),
        )
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertIn("Result: OK", ok.stdout)

        # Swapping before and after turns improvements into regressions -> exit 1
        reg = self._run(
            "--enable",
            "--format",
            "json",
            "compare",
            str(FIXTURES / "after_classic.log"),
            str(FIXTURES / "before_classic.log"),
        )
        self.assertEqual(reg.returncode, 1)
        payload = json.loads(reg.stdout)
        self.assertTrue(payload["has_regression"])
        self.assertIn("gen_tok_s_weighted", payload["regressions"])
        self.assertIn("ttft_ms_p50", payload["regressions"])
        self.assertIn("cache_share_weighted", payload["regressions"])

    def test_cli_usage_and_input_errors_exit_2(self) -> None:
        self.assertEqual(self._run("--enable", "unknown-cmd").returncode, 2)
        self.assertEqual(self._run("--enable", "--max-bytes", "0", "report", "x").returncode, 2)
        self.assertEqual(
            self._run("--enable", "report", "/nonexistent/path/for/d211.log").returncode, 2
        )

    def test_stdlib_only_and_spdx_header(self) -> None:
        source = TOOL.read_text(encoding="utf-8")
        self.assertIn("SPDX-License-Identifier: GPL-3.0-or-later", source[:200])
        tree = ast.parse(source)
        stdlib = sys.stdlib_module_names
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    self.assertIn(top, stdlib, f"non-stdlib import: {top}")
            elif isinstance(node, ast.ImportFrom) and node.module:
                top = node.module.split(".")[0]
                self.assertIn(top, stdlib, f"non-stdlib import: {top}")


if __name__ == "__main__":
    unittest.main()
