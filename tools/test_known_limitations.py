#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit and hostile tests for tools/known_limitations.py (issue #506)."""

from __future__ import annotations

import copy
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import known_limitations as kl  # noqa: E402


def _base_doc() -> dict[str, Any]:
    return {
        "version": 1,
        "release": "Vilna Blavet Alpha",
        "issue": "#506",
        "updated": "2026-12-22",
        "repo_url": "https://github.com/StDenis1980/VilnaOS",
        "limitation": [
            {
                "id": "open-high",
                "issue": "#492",
                "status": "open",
                "severity": "high",
                "area": "boot-and-updates",
                "since": "2026-12-15",
                "title": {
                    "en": "Boot limit",
                    "uk": "Обмеження завантаження",
                    "es": "Límite de arranque",
                },
                "summary": {
                    "en": "Boot summary.",
                    "uk": "Опис завантаження.",
                    "es": "Resumen de arranque.",
                },
                "workaround": {
                    "en": "Boot workaround.",
                    "uk": "Обхід для завантаження.",
                    "es": "Solución de arranque.",
                },
            },
            {
                "id": "open-low",
                "issue": "#506",
                "status": "open",
                "severity": "low",
                "area": "gloxi",
                "since": "2026-12-16",
                "title": {
                    "en": "Gloxi limit",
                    "uk": "Обмеження Gloxi",
                    "es": "Límite de Gloxi",
                },
                "summary": {
                    "en": "Gloxi summary.",
                    "uk": "Опис Gloxi.",
                    "es": "Resumen de Gloxi.",
                },
                "workaround": {
                    "en": "Gloxi workaround.",
                    "uk": "Обхід для Gloxi.",
                    "es": "Solución de Gloxi.",
                },
            },
        ],
    }


def _run_cli(
    argv: list[str],
    env: dict[str, str] | None = None,
) -> tuple[int, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = kl.main(argv, env=env if env is not None else {})
    return code, out.getvalue(), err.getvalue()


class TestFeatureFlagAndCli(unittest.TestCase):
    def test_disabled_by_default(self) -> None:
        code, out, err = _run_cli(["validate"], env={})
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn(kl.ENV_FLAG, err)

    def test_env_flag_values(self) -> None:
        for val in ("1", "true", "TRUE", "yes", "On"):
            self.assertTrue(kl.is_enabled(env={kl.ENV_FLAG: val}))
        for val in ("", "0", "false", "no", "off", "maybe"):
            self.assertFalse(kl.is_enabled(env={kl.ENV_FLAG: val}))
        self.assertTrue(kl.is_enabled(env={}, cli_enable=True))

    def test_help_works_when_disabled(self) -> None:
        code, out, _ = _run_cli(["--help"], env={})
        self.assertEqual(code, 0)
        self.assertIn("known_limitations.py", out)

    def test_enable_flag_runs_validate(self) -> None:
        code, out, err = _run_cli(["--enable", "validate"], env={})
        self.assertEqual(code, 0, err)
        self.assertIn("OK:", out)

    def test_bad_arguments_exit_2(self) -> None:
        code, _, _ = _run_cli(["--enable", "unknown-cmd"], env={})
        self.assertEqual(code, 2)


class TestRepoCatalogAndDeterminism(unittest.TestCase):
    def test_repo_toml_validates_and_matches_docs(self) -> None:
        env = {kl.ENV_FLAG: "1"}
        code, out, err = _run_cli(["validate"], env=env)
        self.assertEqual(code, 0, err)
        self.assertIn("12 limitations validated (12 open)", out)

        code, out, err = _run_cli(["check", "--out-dir", str(ROOT / "docs")], env=env)
        self.assertEqual(code, 0, err)
        self.assertIn("OK:", out)

    def test_deterministic_rendering_independent_of_input_order(self) -> None:
        doc_a = _base_doc()
        doc_b = _base_doc()
        doc_b["limitation"] = list(reversed(doc_b["limitation"]))

        cat_a, issues_a = kl.validate_document(doc_a)
        cat_b, issues_b = kl.validate_document(doc_b)
        self.assertEqual(issues_a, [])
        self.assertEqual(issues_b, [])
        assert cat_a is not None and cat_b is not None

        for lang in kl.LANGUAGES:
            md_a = kl.render_markdown(cat_a, lang)
            md_b = kl.render_markdown(cat_b, lang)
            self.assertEqual(md_a, md_b)
            # High severity appears before low severity.
            self.assertLess(md_a.index("open-high"), md_a.index("open-low"))

        self.assertEqual(kl.render_json(cat_a, "all"), kl.render_json(cat_b, "all"))

    def test_render_cli_md_and_json(self) -> None:
        env = {kl.ENV_FLAG: "1"}
        code, out, err = _run_cli(["render", "--lang", "all"], env=env)
        self.assertEqual(code, 0, err)
        self.assertIn("Known limitations", out)
        self.assertIn("Відомі обмеження", out)
        self.assertIn("Limitaciones conocidas", out)

        code, out, err = _run_cli(["render", "--lang", "uk", "--format", "json"], env=env)
        self.assertEqual(code, 0, err)
        parsed = json.loads(out)
        self.assertEqual(parsed["open_count"], 12)
        self.assertEqual(set(parsed["limitations"][0]["title"].keys()), {"uk"})

    def test_render_markdown_unsupported_lang_raises(self) -> None:
        cat, issues = kl.validate_document(_base_doc())
        self.assertEqual(issues, [])
        assert cat is not None
        with self.assertRaises(ValueError):
            kl.render_markdown(cat, "fr")


class TestOpenLimitationNonHidingInvariant(unittest.TestCase):
    def test_open_limitation_cannot_be_hidden(self) -> None:
        doc = _base_doc()
        doc["limitation"][0]["hidden"] = True
        cat, issues = kl.validate_document(doc)
        self.assertIsNone(cat)
        self.assertTrue(any("cannot be hidden" in i.message for i in issues))

    def test_mitigated_limitation_cannot_be_hidden(self) -> None:
        doc = _base_doc()
        doc["limitation"][0]["status"] = "mitigated"
        doc["limitation"][0]["hidden"] = True
        cat, issues = kl.validate_document(doc)
        self.assertIsNone(cat)
        self.assertTrue(any("cannot be hidden" in i.message for i in issues))

    def test_resolved_limitation_may_be_hidden_while_open_stays_visible(self) -> None:
        doc = _base_doc()
        doc["limitation"][1]["status"] = "resolved"
        doc["limitation"][1]["resolved_date"] = "2026-12-20"
        doc["limitation"][1]["hidden"] = True
        cat, issues = kl.validate_document(doc)
        self.assertEqual(issues, [])
        assert cat is not None
        md = kl.render_markdown(cat, "en")
        self.assertIn("`open-high`", md)
        self.assertNotIn("`open-low`", md)

    def test_resolved_limitation_visible_when_not_hidden(self) -> None:
        doc = _base_doc()
        doc["limitation"][1]["status"] = "resolved"
        doc["limitation"][1]["resolved_date"] = "2026-12-20"
        doc["limitation"][1]["hidden"] = False
        cat, issues = kl.validate_document(doc)
        self.assertEqual(issues, [])
        assert cat is not None
        md = kl.render_markdown(cat, "en")
        self.assertIn("## Resolved limitations (1)", md)
        self.assertIn("`open-low`", md)
        self.assertIn("2026-12-20", md)

    def test_mitigated_section_rendered(self) -> None:
        doc = _base_doc()
        doc["limitation"][1]["status"] = "mitigated"
        cat, issues = kl.validate_document(doc)
        self.assertEqual(issues, [])
        assert cat is not None
        md = kl.render_markdown(cat, "uk")
        self.assertIn("## Пом'якшені обмеження (1)", md)
        self.assertIn("`open-low`", md)

    def test_no_open_items_renders_empty_notice(self) -> None:
        doc = _base_doc()
        for item in doc["limitation"]:
            item["status"] = "resolved"
            item["resolved_date"] = "2026-12-21"
        cat, issues = kl.validate_document(doc)
        self.assertEqual(issues, [])
        assert cat is not None
        md = kl.render_markdown(cat, "en")
        self.assertIn("no open limitations recorded", md)

    def test_sneaky_suppression_keys_rejected(self) -> None:
        for key in ("visible", "suppress", "omit", "draft", "internal", "public"):
            doc = _base_doc()
            doc["limitation"][0][key] = False
            cat, issues = kl.validate_document(doc)
            self.assertIsNone(cat)
            self.assertTrue(any(key in i.path for i in issues))

    def test_non_bool_hidden_rejected(self) -> None:
        for bad in ("true", 1, 0, None):
            doc = _base_doc()
            doc["limitation"][0]["hidden"] = bad
            cat, issues = kl.validate_document(doc)
            self.assertIsNone(cat)
            self.assertTrue(any(i.path.endswith(".hidden") for i in issues))

    def test_verify_open_limitations_visible_catches_omissions_and_comments(self) -> None:
        cat, issues = kl.validate_document(_base_doc())
        self.assertEqual(issues, [])
        assert cat is not None
        md = kl.render_markdown(cat, "en")
        self.assertEqual(kl.verify_open_limitations_visible(cat, "en", md), [])

        missing_id = md.replace("`open-high`", "`redacted`")
        probs = kl.verify_open_limitations_visible(cat, "en", missing_id)
        self.assertTrue(any("open-high" in p for p in probs))

        missing_issue = md.replace("#492", "#999")
        probs = kl.verify_open_limitations_visible(cat, "en", missing_issue)
        self.assertTrue(any("#492" in p for p in probs))

        missing_title = md.replace("Boot limit", "Something else")
        probs = kl.verify_open_limitations_visible(cat, "en", missing_title)
        self.assertTrue(any("title" in p for p in probs))

        commented = md.replace("## Open limitations", "<!--\n## Open limitations") + "-->\n"
        probs = kl.verify_open_limitations_visible(cat, "en", commented)
        self.assertTrue(any("HTML comment" in p for p in probs))


class TestValidationAndParity(unittest.TestCase):
    def test_missing_and_extra_translations(self) -> None:
        for lang in kl.LANGUAGES:
            doc = _base_doc()
            del doc["limitation"][0]["title"][lang]
            cat, issues = kl.validate_document(doc)
            self.assertIsNone(cat)
            self.assertTrue(any(f"title.{lang}" in i.path for i in issues))

        doc = _base_doc()
        doc["limitation"][0]["summary"]["fr"] = "Bonjour"
        cat, issues = kl.validate_document(doc)
        self.assertIsNone(cat)
        self.assertTrue(any("summary.fr" in i.path for i in issues))

    def test_non_string_and_invisible_translations_rejected(self) -> None:
        doc = _base_doc()
        doc["limitation"][0]["title"]["es"] = 123
        cat, issues = kl.validate_document(doc)
        self.assertIsNone(cat)
        self.assertTrue(any("title.es" in i.path for i in issues))

        doc2 = _base_doc()
        doc2["limitation"][0]["workaround"]["uk"] = "\u202e\u200b\ufeff   \t\n"
        cat2, issues2 = kl.validate_document(doc2)
        self.assertIsNone(cat2)
        self.assertTrue(any("workaround.uk" in i.path for i in issues2))

    def test_duplicate_id_and_schema_errors(self) -> None:
        doc = _base_doc()
        doc["limitation"][1]["id"] = "open-high"
        cat, issues = kl.validate_document(doc)
        self.assertIsNone(cat)
        self.assertTrue(any("duplicate" in i.message for i in issues))

        bad_cases: list[tuple[str, Any]] = [
            ("version", 2),
            ("version", True),
            ("issue", "#0"),
            ("issue", "506"),
            ("updated", "2026-02-30"),
            ("repo_url", "http://github.com/StDenis1980/VilnaOS"),
            ("repo_url", "https://example.com/a/b"),
            ("repo_url", "https://github.com/a/b?x=1"),
            ("extra_key", "nope"),
        ]
        for key, val in bad_cases:
            d = _base_doc()
            d[key] = val
            c, iss = kl.validate_document(d)
            self.assertIsNone(c, f"expected failure for {key}={val!r}")
            self.assertTrue(len(iss) > 0)

    def test_item_field_constraints(self) -> None:
        bad_item_cases = [
            ("id", "Bad_ID"),
            ("issue", "abc"),
            ("status", "closed"),
            ("severity", "critical"),
            ("area", "unknown"),
            ("since", "not-a-date"),
        ]
        for key, val in bad_item_cases:
            d = _base_doc()
            d["limitation"][0][key] = val
            c, iss = kl.validate_document(d)
            self.assertIsNone(c, f"expected failure for {key}={val!r}")
            self.assertTrue(any(key in i.path for i in iss))

    def test_resolved_date_rules(self) -> None:
        # Missing resolved_date on resolved item.
        d1 = _base_doc()
        d1["limitation"][0]["status"] = "resolved"
        c1, iss1 = kl.validate_document(d1)
        self.assertIsNone(c1)
        self.assertTrue(any("resolved_date" in i.path for i in iss1))

        # resolved_date on open item.
        d2 = _base_doc()
        d2["limitation"][0]["resolved_date"] = "2026-12-20"
        c2, iss2 = kl.validate_document(d2)
        self.assertIsNone(c2)
        self.assertTrue(any("only allowed" in i.message for i in iss2))

        # resolved_date earlier than since.
        d3 = _base_doc()
        d3["limitation"][0]["status"] = "resolved"
        d3["limitation"][0]["resolved_date"] = "2026-12-01"
        c3, iss3 = kl.validate_document(d3)
        self.assertIsNone(c3)
        self.assertTrue(any("earlier than since" in i.message for i in iss3))

    def test_empty_and_too_many_limitations(self) -> None:
        d1 = _base_doc()
        d1["limitation"] = []
        c1, iss1 = kl.validate_document(d1)
        self.assertIsNone(c1)
        self.assertTrue(any(i.path == "limitation" for i in iss1))

        d2 = _base_doc()
        item = d2["limitation"][0]
        d2["limitation"] = [copy.deepcopy(item) for _ in range(kl.MAX_LIMITATIONS + 1)]
        c2, iss2 = kl.validate_document(d2)
        self.assertIsNone(c2)
        self.assertTrue(any("too many" in i.message for i in iss2))

    def test_field_length_limit(self) -> None:
        d = _base_doc()
        d["limitation"][0]["title"]["en"] = "A" * (kl.MAX_TITLE_CHARS + 1)
        c, iss = kl.validate_document(d)
        self.assertIsNone(c)
        self.assertTrue(any("maximum length" in i.message for i in iss))


class TestHostileInputsAndCheckMode(unittest.TestCase):
    def test_sanitization_neutralizes_html_comments_bidi_and_pipes(self) -> None:
        d = _base_doc()
        d["limitation"][0]["title"]["en"] = "A | B [C] <!-- hide -->\u202e\u200b"
        d["limitation"][0]["summary"]["en"] = "Line1\nLine2\t<script>alert(1)</script>"
        cat, issues = kl.validate_document(d)
        self.assertEqual(issues, [])
        assert cat is not None
        md = kl.render_markdown(cat, "en")
        self.assertNotIn("\u202e", md)
        self.assertNotIn("\u200b", md)
        # No raw HTML comment markers after the 2-line header.
        body = "\n".join(md.splitlines()[2:])
        self.assertNotIn("<!--", body)
        self.assertNotIn("-->", body)
        self.assertIn("&lt;!-- hide --&gt;", body)
        self.assertIn("&lt;script&gt;", body)
        self.assertIn(r"A \| B \[C\]", body)

    def test_nul_byte_in_sanitize_text(self) -> None:
        cleaned, probs = kl.sanitize_text("abc\x00def", max_len=100)
        self.assertEqual(cleaned, "")
        self.assertTrue(any("NUL" in p for p in probs))

    def test_generate_and_check_detect_drift_and_hidden_open_item(self) -> None:
        env = {kl.ENV_FLAG: "1"}
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "pages"
            code, _, err = _run_cli(["generate", "--out-dir", str(out_dir)], env=env)
            self.assertEqual(code, 0, err)

            code, _, err = _run_cli(["check", "--out-dir", str(out_dir)], env=env)
            self.assertEqual(code, 0, err)

            # Tamper: delete an open limitation from English page.
            en_page = out_dir / "known-limitations.md"
            text = en_page.read_text(encoding="utf-8")
            tampered = text.replace("secure-boot-alpha", "redacted-item")
            en_page.write_text(tampered, encoding="utf-8")

            code, _, err = _run_cli(["check", "--out-dir", str(out_dir)], env=env)
            self.assertEqual(code, 1)
            self.assertIn("secure-boot-alpha", err)
            self.assertIn("out of date", err)

            # Delete Spanish page completely.
            (out_dir / "known-limitations.es.md").unlink()
            code, _, err = _run_cli(["check", "--out-dir", str(out_dir)], env=env)
            self.assertEqual(code, 1)
            self.assertIn("missing generated page", err)

    def test_check_invalid_utf8_in_existing_page(self) -> None:
        env = {kl.ENV_FLAG: "1"}
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "pages"
            _run_cli(["generate", "--out-dir", str(out_dir)], env=env)
            (out_dir / "known-limitations.uk.md").write_bytes(b"\xff\xfe\xfd")
            code, _, err = _run_cli(["check", "--out-dir", str(out_dir)], env=env)
            self.assertEqual(code, 1)
            self.assertIn("not valid UTF-8", err)

    def test_corrupted_bom_nul_oversized_and_deep_toml(self) -> None:
        env = {kl.ENV_FLAG: "1"}
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)

            # Corrupted TOML
            bad_toml = tmp_dir / "bad.toml"
            bad_toml.write_text("version = [1, 2\n", encoding="utf-8")
            code, _, err = _run_cli(["validate", str(bad_toml)], env=env)
            self.assertEqual(code, 2)
            self.assertIn("invalid TOML", err)

            # UTF-8 BOM
            bom_toml = tmp_dir / "bom.toml"
            bom_toml.write_bytes(b"\xef\xbb\xbfversion = 1\n")
            code, _, err = _run_cli(["validate", str(bom_toml)], env=env)
            self.assertEqual(code, 2)
            self.assertIn("BOM", err)

            # Invalid UTF-8
            bin_toml = tmp_dir / "bin.toml"
            bin_toml.write_bytes(b"\x80\x81\x82")
            code, _, err = _run_cli(["validate", str(bin_toml)], env=env)
            self.assertEqual(code, 2)
            self.assertIn("UTF-8", err)

            # NUL byte
            nul_toml = tmp_dir / "nul.toml"
            nul_toml.write_bytes(b"version = 1\x00\n")
            code, _, err = _run_cli(["validate", str(nul_toml)], env=env)
            self.assertEqual(code, 2)
            self.assertIn("NUL", err)

            # Oversized (> 1 MiB)
            huge_toml = tmp_dir / "huge.toml"
            huge_toml.write_bytes(b"#" + b"a" * (kl.MAX_BYTES + 10) + b"\n")
            code, _, err = _run_cli(["validate", str(huge_toml)], env=env)
            self.assertEqual(code, 2)
            self.assertIn("size limit", err)

            # Deeply nested TOML (> MAX_NESTING_DEPTH)
            deep_toml = tmp_dir / "deep.toml"
            nested = "[" * (kl.MAX_NESTING_DEPTH + 3) + "1" + "]" * (kl.MAX_NESTING_DEPTH + 3)
            deep_toml.write_text(f"a = {nested}\n", encoding="utf-8")
            code, _, err = _run_cli(["validate", str(deep_toml)], env=env)
            self.assertEqual(code, 2)
            self.assertIn("nesting", err)

    def test_symlinks_rejected_for_input_outdir_and_target_files(self) -> None:
        env = {kl.ENV_FLAG: "1"}
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            real_toml = ROOT / "data" / "known_limitations.toml"
            link_toml = tmp_dir / "link.toml"
            link_toml.symlink_to(real_toml)

            # Symlink input TOML
            code, _, err = _run_cli(["validate", str(link_toml)], env=env)
            self.assertEqual(code, 2)
            self.assertIn("symbolic link", err)

            # Symlink out-dir for generate and check
            real_dir = tmp_dir / "real_dir"
            real_dir.mkdir()
            link_dir = tmp_dir / "link_dir"
            link_dir.symlink_to(real_dir)

            code, _, err = _run_cli(["generate", "--out-dir", str(link_dir)], env=env)
            self.assertEqual(code, 2)
            self.assertIn("symbolic link", err)

            code, _, err = _run_cli(["check", "--out-dir", str(link_dir)], env=env)
            self.assertEqual(code, 2)
            self.assertIn("symbolic link", err)

            # Symlink target file inside real_dir must NOT be overwritten
            victim = tmp_dir / "victim.txt"
            victim.write_text("do not touch", encoding="utf-8")
            (real_dir / "known-limitations.md").symlink_to(victim)

            code, _, err = _run_cli(["generate", "--out-dir", str(real_dir)], env=env)
            self.assertEqual(code, 2)
            self.assertIn("symbolic link", err)
            self.assertEqual(victim.read_text(encoding="utf-8"), "do not touch")

            # Symlink target file during check is also refused
            code, _, err = _run_cli(["check", "--out-dir", str(real_dir)], env=env)
            self.assertEqual(code, 2)
            self.assertIn("symbolic link", err)

    def test_missing_or_directory_paths_exit_2(self) -> None:
        env = {kl.ENV_FLAG: "1"}
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            code, _, _ = _run_cli(["validate", str(tmp_dir / "missing.toml")], env=env)
            self.assertEqual(code, 2)

            code, _, _ = _run_cli(["validate", str(tmp_dir)], env=env)
            self.assertEqual(code, 2)

            code, _, _ = _run_cli(["check", "--out-dir", str(tmp_dir / "missing_dir")], env=env)
            self.assertEqual(code, 2)

            not_a_dir = tmp_dir / "file.txt"
            not_a_dir.write_text("hi", encoding="utf-8")
            code, _, _ = _run_cli(["generate", "--out-dir", str(not_a_dir)], env=env)
            self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
