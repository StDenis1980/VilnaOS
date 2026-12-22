#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/everyday_coverage.py and gloxi/src/gloxi/bench/everyday_cases.toml (D198).

Run: python3 tools/test_everyday_coverage.py
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))

import everyday_coverage as ec  # noqa: E402

TOOL = HERE / "everyday_coverage.py"
DEFAULT_CASES = ROOT / "gloxi" / "src" / "gloxi" / "bench" / "everyday_cases.toml"
ON = {ec.ENV_FLAG: "1"}


def _write_toml(directory: Path, name: str, content: str) -> Path:
    path = directory / name
    path.write_text(content, encoding="utf-8")
    return path


def _one_case_toml(
    *,
    case_id: str = "c_01",
    category: str = "technical_help",
    lang: str = "en",
    text: str = "240 * 15%",
    subcategory: str = "math",
) -> str:
    return (
        "[[case]]\n"
        f'id = "{case_id}"\n'
        f'category = "{category}"\n'
        f'subcategory = "{subcategory}"\n'
        f'lang = "{lang}"\n'
        f'text = "{text}"\n'
    )


class CorpusAndRoutingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.cases = ec.load_cases(DEFAULT_CASES)
        cls.router = ec.PureRouter(ROOT)
        cls.results = [cls.router.evaluate(c) for c in cls.cases]
        cls.summary = ec.summarise(cls.results)
        cls.by_id = {r.case.id: r for r in cls.results}

    def test_real_corpus_passes_check(self) -> None:
        self.assertGreaterEqual(len(self.cases), 200)
        self.assertEqual(ec.check_corpus(self.cases), [])

    def test_real_corpus_covers_all_languages_and_categories(self) -> None:
        self.assertEqual({c.lang for c in self.cases}, set(ec.LANGUAGES))
        self.assertEqual({c.category for c in self.cases}, set(ec.CATEGORIES))

    def test_direct_calc_cases_go_to_no_llm(self) -> None:
        for cid in ("th_01_uk", "th_01_en", "th_01_es"):
            res = self.by_id[cid]
            self.assertEqual(res.bucket, "no_llm", cid)
            self.assertTrue(res.calc_direct, cid)
            self.assertIsNotNone(res.calc_value, cid)
            self.assertIn("calc_direct", res.signals())

    def test_recipe_cases_detected(self) -> None:
        for cid in ("th_04_uk", "th_04_en", "th_04_es"):
            res = self.by_id[cid]
            self.assertEqual(res.recipe, "install", cid)
            self.assertEqual(res.bucket, "tool", cid)
            self.assertIn("recipe", res.signals())
        for cid in ("th_05_uk", "th_05_en", "th_05_es"):
            res = self.by_id[cid]
            self.assertEqual(res.recipe, "rollback", cid)
            self.assertEqual(res.bucket, "tool", cid)

    def test_toolpick_and_backup_hint_and_own_signals(self) -> None:
        dark = self.by_id["th_06_en"]
        self.assertEqual(dark.bucket, "tool")
        self.assertEqual(dark.top_tool, "settings_set_color_scheme")
        self.assertIn("toolpick", dark.signals())
        self.assertGreater(dark.top_score, 0.0)

        backup = self.by_id["th_08_en"]
        self.assertTrue(backup.backup_hint)
        self.assertIn("backup_hint", backup.signals())

        date_q = self.by_id["th_03_en"]
        self.assertTrue(date_q.own_needed)
        self.assertIn("own_needed", date_q.signals())

    def test_pure_llm_case_stays_llm_only(self) -> None:
        riddle = self.by_id["se_04_uk"]
        self.assertEqual(riddle.bucket, "llm_only")
        self.assertFalse(riddle.calc_direct)
        self.assertIsNone(riddle.recipe)
        self.assertIsNone(riddle.top_tool)

    def test_phatic_signal_recorded_on_bare_greeting(self) -> None:
        bare = ec.Case(id="ph_1", category="self_expression", lang="en", text="hello")
        res = self.router.evaluate(bare)
        self.assertTrue(res.phatic)
        self.assertEqual(res.bucket, "llm_only")
        self.assertIn("phatic", res.signals())

    def test_summary_totals_are_consistent(self) -> None:
        ov = self.summary["overall"]
        self.assertEqual(ov["total"], len(self.cases))
        self.assertEqual(ov["no_llm"] + ov["tool"] + ov["llm_only"], ov["total"])
        cat_total = sum(v["total"] for v in self.summary["by_category"].values())
        lang_total = sum(v["total"] for v in self.summary["by_lang"].values())
        self.assertEqual(cat_total, ov["total"])
        self.assertEqual(lang_total, ov["total"])
        for stats in (
            *self.summary["by_category"].values(),
            *self.summary["by_lang"].values(),
        ):
            self.assertEqual(
                stats["no_llm"] + stats["tool"] + stats["llm_only"],
                stats["total"],
            )

    def test_case_result_as_dict_shape(self) -> None:
        d = self.results[0].as_dict()
        for key in (
            "id",
            "category",
            "lang",
            "text",
            "bucket",
            "signals",
            "calc_direct",
            "own_needed",
            "recipe",
            "top_tool",
            "top_score",
            "matched_tools",
            "set_changed",
        ):
            self.assertIn(key, d)


class FlagAndCliTests(unittest.TestCase):
    def test_is_enabled_values(self) -> None:
        for val in ("1", "true", "TRUE", "yes", "on", " 1 "):
            self.assertTrue(ec.is_enabled({ec.ENV_FLAG: val}))
        for val in ("", "0", "false", "no", "off", "maybe"):
            self.assertFalse(ec.is_enabled({ec.ENV_FLAG: val}))
        self.assertFalse(ec.is_enabled({}))

    def test_cli_disabled_by_default_returns_2(self) -> None:
        out, err = io.StringIO(), io.StringIO()
        code = ec.main([], env={}, stdout=out, stderr=err)
        self.assertEqual(code, 2)
        self.assertIn(ec.ENV_FLAG, err.getvalue())
        self.assertEqual(out.getvalue(), "")

    def test_cli_markdown_text_json_and_details(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_toml(Path(tmp), "small.toml", _one_case_toml())

            out_md, err_md = io.StringIO(), io.StringIO()
            self.assertEqual(
                ec.main(
                    [str(path), "--format", "markdown", "--details"],
                    env=ON,
                    stdout=out_md,
                    stderr=err_md,
                ),
                0,
            )
            self.assertIn("# Everyday request coverage report", out_md.getvalue())
            self.assertIn("c_01", out_md.getvalue())

            out_txt, err_txt = io.StringIO(), io.StringIO()
            self.assertEqual(
                ec.main(
                    [str(path), "--format", "text", "--details"],
                    env=ON,
                    stdout=out_txt,
                    stderr=err_txt,
                ),
                0,
            )
            self.assertIn("Total cases: 1", out_txt.getvalue())
            self.assertIn("c_01", out_txt.getvalue())

            out_js, err_js = io.StringIO(), io.StringIO()
            self.assertEqual(
                ec.main(
                    [str(path), "--format", "json", "--details"],
                    env=ON,
                    stdout=out_js,
                    stderr=err_js,
                ),
                0,
            )
            parsed = json.loads(out_js.getvalue())
            self.assertEqual(parsed["overall"]["no_llm"], 1)
            self.assertEqual(len(parsed["cases"]), 1)
            self.assertEqual(parsed["cases"][0]["id"], "c_01")

    def test_cli_filters_and_thresholds(self) -> None:
        out, err = io.StringIO(), io.StringIO()
        code = ec.main(
            ["--lang", "uk", "--category", "technical_help", "--format", "json"],
            env=ON,
            stdout=out,
            stderr=err,
        )
        self.assertEqual(code, 0)
        data = json.loads(out.getvalue())
        self.assertEqual(data["overall"]["total"], 9)
        self.assertEqual(list(data["by_lang"].keys()), ["uk"])
        self.assertEqual(list(data["by_category"].keys()), ["technical_help"])

        # --min-cases failure -> exit 1
        out2, err2 = io.StringIO(), io.StringIO()
        code2 = ec.main(
            [
                "--lang",
                "uk",
                "--category",
                "self_expression",
                "--min-cases",
                "10",
                "--format",
                "text",
            ],
            env=ON,
            stdout=out2,
            stderr=err2,
        )
        self.assertEqual(code2, 1)
        self.assertIn("--min-cases", err2.getvalue())

        # --max-llm-pct failure -> exit 1
        out3, err3 = io.StringIO(), io.StringIO()
        code3 = ec.main(
            ["--category", "self_expression", "--max-llm-pct", "1.0", "--format", "text"],
            env=ON,
            stdout=out3,
            stderr=err3,
        )
        self.assertEqual(code3, 1)
        self.assertIn("--max-llm-pct", err3.getvalue())

    def test_cli_bad_option_values_return_2(self) -> None:
        for bad_args in (
            ["--min-cases", "-1"],
            ["--max-llm-pct", "101"],
            ["--max-llm-pct", "-5"],
            ["--unknown"],
        ):
            out, err = io.StringIO(), io.StringIO()
            code = ec.main(bad_args, env=ON, stdout=out, stderr=err)
            self.assertEqual(code, 2, bad_args)

    def test_cli_check_fails_on_incomplete_corpus(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            content = (
                _one_case_toml(case_id="a1", text="2 + 2")
                + "\n"
                + _one_case_toml(case_id="a2", text="2 + 2")
            )
            path = _write_toml(Path(tmp), "dup.toml", content)
            out, err = io.StringIO(), io.StringIO()
            code = ec.main(
                [str(path), "--check", "--format", "text"], env=ON, stdout=out, stderr=err
            )
            self.assertEqual(code, 1)
            msg = err.getvalue()
            self.assertIn("at least 200 required", msg)
            self.assertIn("Missing languages", msg)
            self.assertIn("Missing categories", msg)
            self.assertIn("duplicate request text", msg)

    def test_cli_bad_repo_root_returns_2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_toml(Path(tmp), "ok.toml", _one_case_toml())
            out, err = io.StringIO(), io.StringIO()
            code = ec.main(
                [str(path), "--repo-root", tmp],
                env=ON,
                stdout=out,
                stderr=err,
            )
            self.assertEqual(code, 2)
            self.assertIn("Failed to load", err.getvalue())

    def test_subprocess_flag_off_and_on(self) -> None:
        clean_env = {k: v for k, v in os.environ.items() if k != ec.ENV_FLAG}
        res_off = subprocess.run(
            [sys.executable, str(TOOL)],
            env=clean_env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res_off.returncode, 2)
        self.assertIn(ec.ENV_FLAG, res_off.stderr)

        res_on = subprocess.run(
            [sys.executable, str(TOOL), "--check", "--format", "json"],
            env={**clean_env, ec.ENV_FLAG: "1"},
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res_on.returncode, 0, res_on.stderr)
        data = json.loads(res_on.stdout)
        self.assertGreaterEqual(data["overall"]["total"], 200)

    def test_translator_fallback_and_format(self) -> None:
        tr = ec.Translator("uk")
        self.assertEqual(tr.t("Total cases: {total}", total=5), "Total cases: 5")
        self.assertEqual(tr.t("Plain key"), "Plain key")


class HostileCorpusTests(unittest.TestCase):
    def test_missing_file_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "nope.toml"
            with self.assertRaises(ec.CasesError):
                ec.load_cases(missing)
            out, err = io.StringIO(), io.StringIO()
            self.assertEqual(ec.main([str(missing)], env=ON, stdout=out, stderr=err), 2)

    def test_directory_and_symlink_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            with self.assertRaises(ec.CasesError):
                ec.load_cases(d)
            real = _write_toml(d, "real.toml", _one_case_toml())
            link = d / "link.toml"
            link.symlink_to(real)
            with self.assertRaises(ec.CasesError):
                ec.load_cases(link)

    def test_oversized_file_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "big.toml"
            path.write_bytes(b"#" * (ec.MAX_FILE_BYTES + 1))
            with self.assertRaises(ec.CasesError):
                ec.load_cases(path)

    def test_invalid_utf8_and_malformed_toml_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            bad_utf8 = d / "bad_utf8.toml"
            bad_utf8.write_bytes(b"\xff\xfe[[case]]")
            with self.assertRaises(ec.CasesError):
                ec.load_cases(bad_utf8)

            malformed = _write_toml(d, "bad.toml", "[[case]\nid = 'broken\n")
            with self.assertRaises(ec.CasesError):
                ec.load_cases(malformed)

    def test_deeply_nested_toml_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            nested = "[a.b.c.d.e.f.g]\nx = 1\n" + _one_case_toml()
            path = _write_toml(Path(tmp), "deep.toml", nested)
            with self.assertRaises(ec.CasesError):
                ec.load_cases(path)

    def test_missing_or_empty_cases_and_too_many_cases(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            empty = _write_toml(d, "empty.toml", "[meta]\nversion = 1\n")
            with self.assertRaises(ec.CasesError):
                ec.load_cases(empty)

            two = _write_toml(
                d,
                "two.toml",
                _one_case_toml(case_id="c1") + "\n" + _one_case_toml(case_id="c2"),
            )
            with mock.patch.object(ec, "MAX_CASES", 1), self.assertRaises(ec.CasesError):
                ec.load_cases(two)

    def test_hostile_fields_rejected(self) -> None:
        hostile_cases = [
            ("non_table", "case = [123]\n"),
            ("bad_id_space", _one_case_toml(case_id="bad id")),
            ("bad_id_long", _one_case_toml(case_id="x" * (ec.MAX_ID_CHARS + 1))),
            ("bad_id_unicode", _one_case_toml(case_id="привіт_1")),
            ("dup_id", _one_case_toml(case_id="dup") + "\n" + _one_case_toml(case_id="dup")),
            ("unknown_cat", _one_case_toml(category="invented_cat")),
            ("unknown_lang", _one_case_toml(lang="fr")),
            ("empty_text", _one_case_toml(text="   ")),
            ("huge_text", _one_case_toml(text="a" * (ec.MAX_TEXT_CHARS + 1))),
            ("non_str_text", '[[case]]\nid = "c1"\ncategory = "other"\nlang = "en"\ntext = 42\n'),
            ("bidi_rlo", _one_case_toml(text="Hello \u202e world")),
            ("bidi_lri", _one_case_toml(text="Hello \u2066 world")),
            ("ctrl_bell", _one_case_toml(text="Hello \u0007 world")),
            ("ctrl_esc", _one_case_toml(text="Hello \u001b[31m red")),
            ("bad_subcat_long", _one_case_toml(subcategory="s" * (ec.MAX_SUBCATEGORY_CHARS + 1))),
            ("bad_subcat_bidi", _one_case_toml(subcategory="sub\u202ecat")),
            ("bad_subcat_ctrl", _one_case_toml(subcategory="sub\u0009cat")),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            for name, body in hostile_cases:
                with self.subTest(hostile=name):
                    path = _write_toml(d, f"{name}.toml", body)
                    with self.assertRaises(ec.CasesError):
                        ec.load_cases(path)

    def test_boundary_limits_accepted_at_exact_max(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            # Exact max id, text, subcategory, and allowed tab/newline in text
            exact = _one_case_toml(
                case_id="a" * ec.MAX_ID_CHARS,
                subcategory="s" * ec.MAX_SUBCATEGORY_CHARS,
                text="x" * (ec.MAX_TEXT_CHARS - 1) + "\t",
            )
            # Put tab inside text so stripping does not remove it
            exact = _one_case_toml(
                case_id="a" * ec.MAX_ID_CHARS,
                subcategory="s" * ec.MAX_SUBCATEGORY_CHARS,
                text="x" + "\t" + "y" * (ec.MAX_TEXT_CHARS - 2),
            )
            path = _write_toml(d, "exact.toml", exact)
            loaded = ec.load_cases(path)
            self.assertEqual(len(loaded), 1)
            self.assertEqual(len(loaded[0].id), ec.MAX_ID_CHARS)
            self.assertEqual(len(loaded[0].text), ec.MAX_TEXT_CHARS)
            self.assertEqual(len(loaded[0].subcategory), ec.MAX_SUBCATEGORY_CHARS)

            # Exact MAX_CASES accepted
            with mock.patch.object(ec, "MAX_CASES", 1):
                self.assertEqual(len(ec.load_cases(path)), 1)

            # Exact MAX_DEPTH accepted (root=0 -> a=1 -> b=2 -> c=3 -> d=4 -> e=5 -> x=6)
            depth_ok = "[a.b.c.d.e]\nx = 1\n" + _one_case_toml()
            self.assertEqual(len(ec.load_cases(_write_toml(d, "d_ok.toml", depth_ok))), 1)

            # Exact MAX_FILE_BYTES accepted
            with mock.patch.object(ec, "MAX_FILE_BYTES", path.stat().st_size):
                self.assertEqual(len(ec.load_cases(path)), 1)

            # Empty [[case]] list rejected
            empty_list = _write_toml(d, "empty_list.toml", "case = []\n")
            with self.assertRaises(ec.CasesError):
                ec.load_cases(empty_list)

    def test_exact_check_and_cli_thresholds_and_formatting(self) -> None:
        # default_cases_path() with None resolves to DEFAULT_CASES
        self.assertEqual(ec.default_cases_path(), DEFAULT_CASES)

        # Exact MIN_CHECK_CASES passes check_corpus
        exact_200 = [
            ec.Case(
                id=f"c_{i}",
                category=ec.CATEGORIES[i % len(ec.CATEGORIES)],
                lang=ec.LANGUAGES[i % len(ec.LANGUAGES)],
                text=f"Unique request number {i}",
            )
            for i in range(ec.MIN_CHECK_CASES)
        ]
        self.assertEqual(ec.check_corpus(exact_200), [])

        with tempfile.TemporaryDirectory() as tmp:
            # Pure llm_only case (no signals) renders "-" in markdown --details,
            # and --details omitted hides per-case section
            path = _write_toml(
                Path(tmp),
                "llm.toml",
                _one_case_toml(
                    case_id="llm1",
                    category="self_expression",
                    lang="uk",
                    text="Загадай мені коротку загадку на логіку",
                ),
            )
            out_no, err_no = io.StringIO(), io.StringIO()
            code_no = ec.main(
                [str(path), "--format", "markdown", "--min-cases", "1", "--max-llm-pct", "100.0"],
                env=ON,
                stdout=out_no,
                stderr=err_no,
            )
            self.assertEqual(code_no, 0)
            self.assertNotIn("Per-case results", out_no.getvalue())

            out_det, err_det = io.StringIO(), io.StringIO()
            code_det = ec.main(
                [str(path), "--format", "markdown", "--details"],
                env=ON,
                stdout=out_det,
                stderr=err_det,
            )
            self.assertEqual(code_det, 0)
            self.assertIn("| llm1 | self_expression | uk | llm_only | - | - |", out_det.getvalue())

            out_txt, err_txt = io.StringIO(), io.StringIO()
            self.assertEqual(
                ec.main([str(path), "--format", "text"], env=ON, stdout=out_txt, stderr=err_txt),
                0,
            )
            self.assertNotIn("Per-case results:", out_txt.getvalue())

    def test_set_changed_true_on_tool_and_false_on_riddle(self) -> None:
        router = ec.PureRouter(ROOT)
        dark = router.evaluate(
            ec.Case(id="t1", category="technical_help", lang="en", text="Turn on dark mode")
        )
        riddle = router.evaluate(
            ec.Case(
                id="t2",
                category="self_expression",
                lang="uk",
                text="Загадай мені коротку загадку на логіку",
            )
        )
        self.assertTrue(dark.set_changed)
        self.assertFalse(riddle.set_changed)


if __name__ == "__main__":
    unittest.main()
