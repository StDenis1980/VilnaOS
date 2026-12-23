#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/recipe_coverage.py and gloxi/tests/data/recipe_coverage_cases.toml."""

from __future__ import annotations

import ast
import io
import json
import sys
from collections import Counter
from pathlib import Path

import pytest

TOOLS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOLS_DIR.parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import recipe_coverage as rc  # noqa: E402

CORPUS_PATH = REPO_ROOT / "gloxi" / "tests" / "data" / "recipe_coverage_cases.toml"
TOOL_PATH = TOOLS_DIR / "recipe_coverage.py"


def _write_toml(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8")
    return path


def test_real_corpus_schema_and_balance() -> None:
    cases = rc.load_cases(CORPUS_PATH)
    assert len(cases) == 300

    by_lang = Counter(c.lang for c in cases)
    assert by_lang == {"uk": 100, "en": 100, "es": 100}

    by_recipe = Counter(c.expected for c in cases)
    assert set(by_recipe) == set(rc.RECIPES)
    for recipe in rc.RECIPES:
        assert by_recipe[recipe] >= 90

    for lang in rc.LANGUAGES:
        lang_recipes = Counter(c.expected for c in cases if c.lang == lang)
        assert set(lang_recipes) == set(rc.RECIPES)
        for recipe in rc.RECIPES:
            assert lang_recipes[recipe] >= 30

    assert all(c.style in rc.STYLES for c in cases)


def test_real_corpus_recipes_match_gloxi_module() -> None:
    rc._ensure_gloxi_importable(REPO_ROOT)
    from gloxi import recipes

    module_names = tuple(r.name for r in recipes.RECIPES)
    assert module_names == rc.RECIPES


def test_is_enabled_flag_off_by_default() -> None:
    assert rc.is_enabled({}) is False
    assert rc.is_enabled({rc.ENV_FLAG: ""}) is False
    assert rc.is_enabled({rc.ENV_FLAG: "0"}) is False
    assert rc.is_enabled({rc.ENV_FLAG: "false"}) is False
    for val in ("1", "true", "TRUE", "yes", "on", " 1 "):
        assert rc.is_enabled({rc.ENV_FLAG: val}) is True
    assert rc.is_enabled({}, enable_flag=True) is True


def test_cli_disabled_by_default_exits_2() -> None:
    out, err = io.StringIO(), io.StringIO()
    code = rc.main([], env={}, stdout=out, stderr=err)
    assert code == 2
    assert rc.ENV_FLAG in err.getvalue()
    assert out.getvalue() == ""


def test_cli_help_and_bad_args() -> None:
    out, err = io.StringIO(), io.StringIO()
    assert rc.main(["--help"], env={}, stdout=out, stderr=err) == 0

    out, err = io.StringIO(), io.StringIO()
    assert rc.main(["--unknown-flag"], env={rc.ENV_FLAG: "1"}, stdout=out, stderr=err) == 2

    out, err = io.StringIO(), io.StringIO()
    assert rc.main(["--enable", "--min-rate", "105"], env={}, stdout=out, stderr=err) == 2

    out, err = io.StringIO(), io.StringIO()
    assert rc.main(["--enable", "--min-rate", "-1"], env={}, stdout=out, stderr=err) == 2

    out, err = io.StringIO(), io.StringIO()
    assert rc.main(["--enable", "--max-misrouted", "-1"], env={}, stdout=out, stderr=err) == 2


def test_cli_runs_real_corpus_markdown_and_json() -> None:
    out_md, err_md = io.StringIO(), io.StringIO()
    code_md = rc.main([], env={rc.ENV_FLAG: "1"}, stdout=out_md, stderr=err_md)
    assert code_md == 0
    assert err_md.getvalue() == ""
    md = out_md.getvalue()
    assert "# Gloxi Recipe Coverage Report" in md
    assert "## Summary" in md
    assert "## By Language" in md
    assert "## By Expected Recipe" in md
    assert "## By Phrase Style" in md
    assert "## Confusion Matrix (Expected vs Actual)" in md
    assert "## Misrouted Phrases" in md
    assert "## Unrecognized Phrases" in md
    assert "| Total phrases | 300 | 100.0% |" in md

    out_js, err_js = io.StringIO(), io.StringIO()
    code_js = rc.main(
        ["--enable", "--format", "json", "--include-matched"],
        env={},
        stdout=out_js,
        stderr=err_js,
    )
    assert code_js == 0
    payload = json.loads(out_js.getvalue())
    ov = payload["overall"]
    assert ov["total"] == 300
    assert ov["matched"] + ov["unrecognized"] + ov["misrouted"] == 300
    assert len(payload["matched"]) == ov["matched"]
    assert len(payload["unrecognized"]) == ov["unrecognized"]
    assert len(payload["misrouted"]) == ov["misrouted"]
    assert sum(sum(row.values()) for row in payload["confusion"].values()) == 300


def test_synthetic_outcomes_matched_unrecognized_misrouted(tmp_path: Path) -> None:
    corpus = _write_toml(
        tmp_path / "mini.toml",
        """
[[case]]
id = "c1"
lang = "en"
expected = "rollback"
style = "direct"
text = "Roll back the system to the previous snapshot."

[[case]]
id = "c2"
lang = "en"
expected = "copy"
style = "colloquial"
text = "Duplicate report.pdf into Archive."

[[case]]
id = "c3"
lang = "en"
expected = "install"
style = "overlap"
text = "Install an app for copying files like FreeFileSync."
""",
    )
    cases = rc.load_cases(corpus)
    evaluator = rc.RecipeEvaluator(repo_root=REPO_ROOT)
    outcomes = evaluator.evaluate_all(cases)
    report = rc.summarize(outcomes)

    assert report.overall.total == 3
    assert report.overall.matched == 1
    assert report.overall.unrecognized == 1
    assert report.overall.misrouted == 1
    assert pytest.approx(report.overall.hit_rate, rel=1e-3) == 100.0 / 3.0
    assert report.confusion["rollback"]["rollback"] == 1
    assert report.confusion["copy"]["none"] == 1
    assert report.confusion["install"]["copy"] == 1
    assert [o.case.id for o in report.unrecognized] == ["c2"]
    assert [o.case.id for o in report.misrouted] == ["c3"]

    # Threshold exit codes
    out, err = io.StringIO(), io.StringIO()
    assert rc.main(["--enable", "--corpus", str(corpus)], env={}, stdout=out, stderr=err) == 0

    out, err = io.StringIO(), io.StringIO()
    assert (
        rc.main(
            ["--enable", "--corpus", str(corpus), "--min-rate", "50"],
            env={},
            stdout=out,
            stderr=err,
        )
        == 1
    )
    assert "below --min-rate" in err.getvalue()

    out, err = io.StringIO(), io.StringIO()
    assert (
        rc.main(
            ["--enable", "--corpus", str(corpus), "--max-misrouted", "0"],
            env={},
            stdout=out,
            stderr=err,
        )
        == 1
    )
    assert "exceeds --max-misrouted" in err.getvalue()

    out, err = io.StringIO(), io.StringIO()
    assert (
        rc.main(
            ["--enable", "--corpus", str(corpus), "--strict"],
            env={},
            stdout=out,
            stderr=err,
        )
        == 1
    )
    assert "Strict mode failed" in err.getvalue()


def test_empty_bucket_and_all_passing_markdown(tmp_path: Path) -> None:
    empty = rc.BucketStats(total=0, matched=0, unrecognized=0, misrouted=0)
    assert empty.hit_rate == 0.0

    corpus = _write_toml(
        tmp_path / "pass.toml",
        """
[[case]]
id = "ok1"
lang = "en"
expected = "install"
text = "Install Firefox."
""",
    )
    out, err = io.StringIO(), io.StringIO()
    code = rc.main(
        ["--enable", "--corpus", str(corpus), "--strict"],
        env={},
        stdout=out,
        stderr=err,
    )
    assert code == 0
    md = out.getvalue()
    assert "## Misrouted Phrases (0)\n\nNone." in md
    assert "## Unrecognized Phrases (0)\n\nNone." in md
    assert "## By Phrase Style" not in md


def test_output_file_and_symlink_protection(tmp_path: Path) -> None:
    corpus = _write_toml(
        tmp_path / "ok.toml",
        """
[[case]]
id = "ok1"
lang = "en"
expected = "install"
text = "Install Firefox."
""",
    )
    dest = tmp_path / "report.md"
    out, err = io.StringIO(), io.StringIO()
    code = rc.main(
        ["--enable", "--corpus", str(corpus), "--output", str(dest)],
        env={},
        stdout=out,
        stderr=err,
    )
    assert code == 0
    assert out.getvalue() == ""
    assert "# Gloxi Recipe Coverage Report" in dest.read_text(encoding="utf-8")

    # Symlink destination must be refused
    target = tmp_path / "victim.txt"
    target.write_text("do not overwrite", encoding="utf-8")
    link = tmp_path / "link.md"
    link.symlink_to(target)
    out, err = io.StringIO(), io.StringIO()
    code = rc.main(
        ["--enable", "--corpus", str(corpus), "--output", str(link)],
        env={},
        stdout=out,
        stderr=err,
    )
    assert code == 2
    assert target.read_text(encoding="utf-8") == "do not overwrite"


def test_hostile_input_files_rejected(tmp_path: Path) -> None:
    # Missing file
    with pytest.raises(rc.CorpusError):
        rc.load_cases(tmp_path / "missing.toml")

    # Directory instead of file
    with pytest.raises(rc.CorpusError):
        rc.load_cases(tmp_path)

    # Symlink input rejected via O_NOFOLLOW
    real = _write_toml(
        tmp_path / "real.toml",
        '[[case]]\nid = "a"\nlang = "en"\nexpected = "install"\ntext = "Install Firefox."\n',
    )
    sym = tmp_path / "sym.toml"
    sym.symlink_to(real)
    with pytest.raises(rc.CorpusError):
        rc.load_cases(sym)

    # Oversized file
    big = tmp_path / "big.toml"
    big.write_bytes(b"a" * (rc.MAX_FILE_BYTES + 1))
    with pytest.raises(rc.CorpusError, match="size limit"):
        rc.load_cases(big)

    # Invalid UTF-8
    bad_utf8 = tmp_path / "bad_utf8.toml"
    bad_utf8.write_bytes(b"\xff\xfe\xfd")
    with pytest.raises(rc.CorpusError, match="UTF-8"):
        rc.load_cases(bad_utf8)

    # Malformed TOML
    bad_toml = _write_toml(tmp_path / "bad.toml", "[[case]\nid = ")
    with pytest.raises(rc.CorpusError, match="Malformed TOML"):
        rc.load_cases(bad_toml)

    # Excessive nesting depth
    deep = _write_toml(
        tmp_path / "deep.toml",
        "a = [[[[[[[1]]]]]]]\n",
    )
    with pytest.raises(rc.CorpusError, match="depth"):
        rc.load_cases(deep)


@pytest.mark.parametrize(
    ("toml_body", "match"),
    [
        ("other = 1\n", "Missing or empty"),
        ('case = ["not-a-table"]\n', "must be a table"),
        ('[[case]]\nid = ""\nlang = "en"\nexpected = "copy"\ntext = "Copy a"\n', "invalid id"),
        (
            '[[case]]\nid = "українська"\nlang = "en"\nexpected = "copy"\ntext = "Copy a"\n',
            "invalid id",
        ),
        (
            '[[case]]\nid = "a"\nlang = "en"\nexpected = "copy"\ntext = "Copy a"\n'
            '[[case]]\nid = "a"\nlang = "en"\nexpected = "copy"\ntext = "Copy b"\n',
            "Duplicate case id",
        ),
        (
            '[[case]]\nid = "a"\nlang = "de"\nexpected = "copy"\ntext = "Copy a"\n',
            "unknown language",
        ),
        (
            '[[case]]\nid = "a"\nlang = "en"\nexpected = "delete"\ntext = "Copy a"\n',
            "unknown expected",
        ),
        ('[[case]]\nid = "a"\nlang = "en"\nexpected = "copy"\ntext = 123\n', "must be a string"),
        ('[[case]]\nid = "a"\nlang = "en"\nexpected = "copy"\ntext = "   "\n', "empty or exceeds"),
        (
            '[[case]]\nid = "a"\nlang = "en"\nexpected = "copy"\n'
            f'text = "{"x" * (rc.MAX_TEXT_CHARS + 1)}"\n',
            "empty or exceeds",
        ),
        (
            '[[case]]\nid = "a"\nlang = "en"\nexpected = "copy"\ntext = "Copy file\\u0007"\n',
            "forbidden control or bidi",
        ),
        (
            '[[case]]\nid = "a"\nlang = "en"\nexpected = "copy"\ntext = "Copy \\u202efile"\n',
            "forbidden control or bidi",
        ),
        (
            '[[case]]\nid = "a"\nlang = "en"\nexpected = "copy"\ntext = "Copy report.pdf"\n'
            '[[case]]\nid = "b"\nlang = "en"\nexpected = "copy"\ntext = "copy report.pdf"\n',
            "Duplicate phrase",
        ),
        (
            '[[case]]\nid = "a"\nlang = "en"\nexpected = "copy"\n'
            'style = "weird"\ntext = "Copy a"\n',
            "unknown style",
        ),
        (
            '[[case]]\nid = "a"\nlang = "en"\nexpected = "copy"\n'
            'style = "dir\\u202eect"\ntext = "Copy a"\n',
            "forbidden characters",
        ),
    ],
)
def test_schema_validation_errors(tmp_path: Path, toml_body: str, match: str) -> None:
    p = _write_toml(tmp_path / "invalid.toml", toml_body)
    with pytest.raises(rc.CorpusError, match=match):
        rc.load_cases(p)


def test_bad_repo_root_exits_2(tmp_path: Path) -> None:
    corpus = _write_toml(
        tmp_path / "ok.toml",
        '[[case]]\nid = "a"\nlang = "en"\nexpected = "install"\ntext = "Install Firefox."\n',
    )
    out, err = io.StringIO(), io.StringIO()
    code = rc.main(
        ["--enable", "--corpus", str(corpus), "--repo-root", str(tmp_path)],
        env={},
        stdout=out,
        stderr=err,
    )
    assert code == 2
    assert "Not a VilnaOS repository checkout" in err.getvalue()


def test_sanitize_markdown() -> None:
    bt = chr(96)
    raw = f"Copy\tfile\nwith | pipe {bt}code{bt} \\slash\u202e\x07end"
    sanitized = rc.sanitize_markdown(raw)
    assert "\n" not in sanitized
    assert "\t" not in sanitized
    assert "\u202e" not in sanitized
    assert "\x07" not in sanitized
    assert "\\|" in sanitized
    assert f"\\{bt}" in sanitized
    assert "\\\\slash" in sanitized


def test_no_network_or_subprocess_imports_in_tool() -> None:
    tree = ast.parse(TOOL_PATH.read_text(encoding="utf-8"))
    forbidden = {"socket", "http", "urllib", "requests", "httpx", "subprocess", "ssl"}
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported.isdisjoint(forbidden)


def test_check_thresholds_strict_each_branch() -> None:
    unrec_only = rc.CoverageReport(
        overall=rc.BucketStats(total=2, matched=1, unrecognized=1, misrouted=0),
        by_lang={},
        by_recipe={},
        by_style={},
        confusion={},
        outcomes=(),
    )
    assert any("unrecognized" in m for m in rc.check_thresholds(unrec_only, strict=True))

    mis_only = rc.CoverageReport(
        overall=rc.BucketStats(total=2, matched=1, unrecognized=0, misrouted=1),
        by_lang={},
        by_recipe={},
        by_style={},
        confusion={},
        outcomes=(),
    )
    assert any("misrouted" in m for m in rc.check_thresholds(mis_only, strict=True))


if __name__ == "__main__":
    sys.exit(pytest.main([__file__]))
