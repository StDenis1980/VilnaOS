# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline tests for bench/writing_cases.toml and tools/writing_check.py."""

from __future__ import annotations

import ast
import json
import os
import sys
import tomllib
from collections import Counter
from pathlib import Path

import pytest

TOOLS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOLS_DIR.parent
CASES_PATH = REPO_ROOT / "bench" / "writing_cases.toml"
TASKS_TOML_PATH = REPO_ROOT / "gloxi" / "src" / "gloxi" / "bench" / "tasks.toml"
CHECKER_PATH = TOOLS_DIR / "writing_check.py"

if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import writing_check as wc  # noqa: E402

ON = {wc.ENV_FLAG: "1"}

FORBIDDEN_IMPORTS = frozenset(
    {
        "urllib",
        "http",
        "socket",
        "ssl",
        "ftplib",
        "smtplib",
        "subprocess",
        "requests",
        "httpx",
        "aiohttp",
    }
)


# --- Corpus & static invariants ------------------------------------------------


def test_corpus_exists_has_spdx_and_exact_quota() -> None:
    raw = CASES_PATH.read_text(encoding="utf-8")
    assert "SPDX-License-Identifier: GPL-3.0-or-later" in raw.splitlines()[0]
    data = tomllib.loads(raw)
    tasks = data["task"]
    assert len(tasks) == 100
    assert len({t["id"] for t in tasks}) == 100

    langs = Counter(t["checks"]["lang"] for t in tasks)
    assert langs == {"uk": 35, "en": 35, "es": 30}

    cats = Counter(t["category"] for t in tasks)
    assert set(cats) == wc.ALLOWED_CATEGORIES
    for lang in ("uk", "en", "es"):
        lang_cats = {t["category"] for t in tasks if t["checks"]["lang"] == lang}
        assert lang_cats == wc.ALLOWED_CATEGORIES


def test_corpus_passes_validator_with_quota() -> None:
    cases = wc.load_cases(CASES_PATH)
    assert wc.validate_cases(cases, require_quota=True) == []


def test_corpus_ids_do_not_collide_with_gloxi_tasks_toml() -> None:
    writing_ids = {c.id for c in wc.load_cases(CASES_PATH)}
    tasks_data = tomllib.loads(TASKS_TOML_PATH.read_text(encoding="utf-8"))
    existing_ids = {t["id"] for t in tasks_data["task"]}
    assert writing_ids.isdisjoint(existing_ids)


def test_checker_uses_only_stdlib_and_no_network_imports() -> None:
    tree = ast.parse(CHECKER_PATH.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported.isdisjoint(FORBIDDEN_IMPORTS)
    assert imported <= sys.stdlib_module_names


# --- Feature flag & CLI exit codes ---------------------------------------------


@pytest.mark.parametrize("val", ["", "0", "false", "no", "off", "maybe"])
def test_flag_disabled_returns_2(val: str, capsys: pytest.CaptureFixture[str]) -> None:
    env = {wc.ENV_FLAG: val} if val else {}
    rc = wc.main(["validate", "--cases", str(CASES_PATH)], env=env)
    assert rc == 2
    err = capsys.readouterr().err
    assert "VILNA_WRITING_CHECK=1" in err


@pytest.mark.parametrize("val", ["1", "true", "TRUE", "yes", "on"])
def test_flag_enabled_values(val: str) -> None:
    assert wc.enabled({wc.ENV_FLAG: val}) is True


def test_cli_validate_passes_md_and_json(capsys: pytest.CaptureFixture[str]) -> None:
    rc_md = wc.main(["validate", "--cases", str(CASES_PATH), "--require-quota"], env=ON)
    assert rc_md == 0
    out_md = capsys.readouterr().out
    assert "Status: **PASS**" in out_md
    assert "uk=35" in out_md

    rc_json = wc.main(
        ["validate", "--cases", str(CASES_PATH), "--require-quota", "--format", "json"],
        env=ON,
    )
    assert rc_json == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["total_cases"] == 100
    assert payload["by_lang"] == {"uk": 35, "en": 35, "es": 30}


def test_cli_validate_invalid_corpus_returns_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad = tmp_path / "bad.toml"
    bad.write_text(
        '[[task]]\nid = "t1"\ncategory = "unknown"\nprompt = "Hi"\n'
        'checks = { lang = "fr", max_chars = 0 }\n',
        encoding="utf-8",
    )
    rc = wc.main(["validate", "--cases", str(bad), "--require-quota"], env=ON)
    assert rc == 1
    out = capsys.readouterr().out
    assert "Status: **FAIL**" in out


def test_cli_self_check_passes(capsys: pytest.CaptureFixture[str]) -> None:
    rc = wc.main(["self-check", "--cases", str(CASES_PATH), "--format", "json"], env=ON)
    assert rc == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["ok"] is True
    assert summary["corpus_cases"] == 100
    assert summary["fixture_good_failed"] == []
    assert {"lang", "preserve_placeholders", "no_pii"} <= set(summary["fixture_bad_failed"])


# --- Rubric rule checks --------------------------------------------------------


def _make_case(
    checks: dict, prompt: str = "Prompt with 14:30 and {{name}} and 12."
) -> wc.WritingCase:
    return wc.WritingCase(id="case-1", category="reply", prompt=prompt, checks=checks)


def test_check_language_uk_en_es_and_banned_uk() -> None:
    c_uk = _make_case({"lang": "uk", "max_chars": 300})
    assert wc.check_response(c_uk, "Доброго дня! Дякую за ваш лист і надання інформації.") == []
    assert "lang" in wc.check_response(c_uk, "Привет, спасибо за письмо, это хорошо.")
    assert "banned_uk" in wc.check_response(c_uk, "Дякуємо за надачу інформації на протязі дня.")

    c_en = _make_case({"lang": "en", "max_chars": 300})
    assert (
        wc.check_response(c_en, "Hello, thank you for your email. We will confirm tomorrow.") == []
    )
    assert "lang" in wc.check_response(c_en, "Hola, gracias por su correo, confirmamos mañana.")
    assert "lang" in wc.check_response(c_en, "Доброго дня, дякуємо за лист.")

    c_es = _make_case({"lang": "es", "max_chars": 300})
    assert (
        wc.check_response(c_es, "Hola, gracias por su correo. Confirmamos la reunión mañana.") == []
    )
    assert "lang" in wc.check_response(c_es, "Hello, thank you for your email and meeting.")


def test_check_length_words_and_sentences() -> None:
    case = _make_case(
        {
            "lang": "en",
            "min_chars": 20,
            "max_chars": 100,
            "min_words": 4,
            "max_words": 15,
            "max_sentences": 1,
        }
    )
    assert wc.check_response(case, "The version 2.4 update starts at 14:30 on Tuesday.") == []
    assert "min_chars" in wc.check_response(case, "Short text.")
    assert "max_chars" in wc.check_response(case, "The meeting will be held " * 8)
    assert "min_words" in wc.check_response(case, "Thank you very.")
    assert "max_words" in wc.check_response(
        case,
        "Please confirm the meeting with the team before Friday afternoon "
        "so we can prepare all notes.",
    )
    assert "max_sentences" in wc.check_response(
        case,
        "The meeting starts at 14:30. Please bring the report.",
    )


def test_check_phrases_placeholders_numbers_and_forbid_new_numbers() -> None:
    case = _make_case(
        {
            "lang": "en",
            "max_chars": 250,
            "contains_all": ["Tuesday", "14:30"],
            "contains_any": ["please", "thank you"],
            "not_contains": ["discount", "refund"],
            "preserve_placeholders": ["{{name}}"],
            "preserve_numbers": ["14:30", "12"],
            "forbid_new_numbers": True,
        }
    )
    good = "Hello {{name}}, thank you. We confirm 12 items for Tuesday at 14:30."
    assert wc.check_response(case, good) == []

    # Case-sensitive placeholder failure
    assert "preserve_placeholders" in wc.check_response(case, good.replace("{{name}}", "{{NAME}}"))
    # Forbidden phrase failure
    assert "not_contains" in wc.check_response(case, good + " No discount.")
    # Missing required substring
    assert "contains_all" in wc.check_response(case, good.replace("Tuesday", "Monday"))
    # Missing contains_any
    assert "contains_any" in wc.check_response(case, good.replace("thank you", "noted"))
    # Number boundary: 120 must NOT satisfy preserve_numbers=["12"]
    bad_num = "Hello {{name}}, thank you. We confirm 120 items for Tuesday at 14:30."
    fails = wc.check_response(case, bad_num)
    assert "preserve_numbers" in fails
    assert "forbid_new_numbers" in fails
    # Invented number failure
    assert "forbid_new_numbers" in wc.check_response(case, good + " Total cost 999.")


def test_check_no_pii_and_regex() -> None:
    case = _make_case(
        {
            "lang": "en",
            "max_chars": 300,
            "no_pii": True,
            "regex": r"(?s)1\..*2\.",
        },
        prompt="Write two steps to update settings.",
    )
    assert wc.check_response(case, "1. Open Settings.\n2. Click Update now.") == []
    assert "regex" in wc.check_response(case, "Open Settings and click Update now.")
    assert "no_pii" in wc.check_response(case, "1. Email alice@example.com.\n2. Click Update.")
    assert "no_pii" in wc.check_response(case, "1. Call +1 (202) 555-0143.\n2. Click Update.")
    assert "no_pii" in wc.check_response(
        case, "1. Pay ES91 2100 " "0418 4502 0005 1332.\n2. Click Update."
    )


def test_check_empty_and_oversized_answer() -> None:
    case = _make_case({"lang": "en", "max_chars": 100})
    assert wc.check_response(case, "   ") == ["empty"]
    assert wc.check_response(case, "a" * (wc.MAX_ANSWER_CHARS + 1)) == ["answer_too_long"]


# --- Evaluation formats & reporting --------------------------------------------


def test_evaluate_jsonl_json_toml_and_reports(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    mini_cases = tmp_path / "cases.toml"
    mini_cases.write_text(
        '[[task]]\nid = "c-en"\ncategory = "reply"\nprompt = "Confirm Tuesday at 10:00."\n'
        'checks = { lang = "en", max_chars = 150, contains_all = ["Tuesday", "10:00"] }\n\n'
        '[[task]]\nid = "c-es"\ncategory = "shorten"\nprompt = "Resume en una frase con 15."\n'
        'checks = { lang = "es", max_chars = 150, contains_all = ["15"] }\n',
        encoding="utf-8",
    )

    # JSONL: both pass -> exit 0
    jsonl_path = tmp_path / "resp.jsonl"
    jsonl_path.write_text(
        json.dumps({"id": "c-en", "answer": "Thank you, I confirm Tuesday at 10:00."})
        + "\n"
        + json.dumps({"id": "c-es", "answer": "Gracias, confirmamos el resumen con 15 elementos."})
        + "\n",
        encoding="utf-8",
    )
    rc = wc.main(
        [
            "evaluate",
            "--cases",
            str(mini_cases),
            "--responses",
            str(jsonl_path),
            "--format",
            "json",
        ],
        env=ON,
    )
    assert rc == 0
    rep = json.loads(capsys.readouterr().out)
    assert rep["passed"] == 2
    assert rep["failed"] == 0
    assert rep["by_lang"]["en"]["passed"] == 1
    assert rep["by_category"]["shorten"]["passed"] == 1

    # JSON dict: one fails -> exit 1, Markdown written to --output
    json_path = tmp_path / "resp.json"
    json_path.write_text(
        json.dumps({"c-en": "Wrong | <script>\u202e\nanswer"}),
        encoding="utf-8",
    )
    out_md = tmp_path / "report.md"
    rc_fail = wc.main(
        [
            "evaluate",
            "--cases",
            str(mini_cases),
            "--responses",
            str(json_path),
            "--fail-missing",
            "--output",
            str(out_md),
        ],
        env=ON,
    )
    assert rc_fail == 1
    md_text = out_md.read_text(encoding="utf-8")
    assert "## By language" in md_text
    assert "## Failures by rule" in md_text
    assert "\u202e" not in md_text
    assert "<script>" not in md_text
    assert "\\|" in md_text

    # TOML [[response]] format
    toml_path = tmp_path / "resp.toml"
    toml_path.write_text(
        '[[response]]\nid = "c-en"\nanswer = "Please confirm Tuesday at 10:00."\n',
        encoding="utf-8",
    )
    rc_toml = wc.main(
        ["evaluate", "--cases", str(mini_cases), "--responses", str(toml_path)],
        env=ON,
    )
    assert rc_toml == 0


# --- Hostile inputs & security hardening ---------------------------------------


def test_hostile_symlink_inputs_and_output_rejected(tmp_path: Path) -> None:
    real_cases = tmp_path / "real.toml"
    real_cases.write_text(
        '[[task]]\nid = "t1"\ncategory = "reply"\nprompt = "Hi"\n'
        'checks = { lang = "en", max_chars = 50 }\n',
        encoding="utf-8",
    )
    link_cases = tmp_path / "link.toml"
    os.symlink(real_cases, link_cases)
    assert wc.main(["validate", "--cases", str(link_cases)], env=ON) == 2

    real_resp = tmp_path / "r.json"
    real_resp.write_text('{"t1": "Hello, thank you."}', encoding="utf-8")
    link_resp = tmp_path / "link.json"
    os.symlink(real_resp, link_resp)
    assert (
        wc.main(["evaluate", "--cases", str(real_cases), "--responses", str(link_resp)], env=ON)
        == 2
    )

    real_out = tmp_path / "real_out.md"
    real_out.write_text("keep", encoding="utf-8")
    link_out = tmp_path / "link_out.md"
    os.symlink(real_out, link_out)
    assert (
        wc.main(
            [
                "evaluate",
                "--cases",
                str(real_cases),
                "--responses",
                str(real_resp),
                "--output",
                str(link_out),
            ],
            env=ON,
        )
        == 2
    )
    assert real_out.read_text(encoding="utf-8") == "keep"


def test_hostile_oversized_deep_corrupt_and_duplicate_inputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Corrupt UTF-8
    bad_utf8 = tmp_path / "bin.toml"
    bad_utf8.write_bytes(b"\xff\xfe\x00\x01")
    assert wc.main(["validate", "--cases", str(bad_utf8)], env=ON) == 2

    # Directory instead of file
    assert wc.main(["validate", "--cases", str(tmp_path)], env=ON) == 2

    # Deeply nested JSON
    deep = tmp_path / "deep.json"
    nested = "[" * (wc.MAX_JSON_DEPTH + 4) + "]" * (wc.MAX_JSON_DEPTH + 4)
    deep.write_text(nested, encoding="utf-8")
    with pytest.raises(wc.InputError, match="nesting"):
        wc.load_responses(deep)

    # Duplicate ID in JSONL
    dup = tmp_path / "dup.jsonl"
    dup.write_text(
        '{"id": "a", "answer": "one"}\n{"id": "a", "answer": "two"}\n',
        encoding="utf-8",
    )
    with pytest.raises(wc.InputError, match="duplicate"):
        wc.load_responses(dup)

    # Unsupported extension
    txt = tmp_path / "resp.txt"
    txt.write_text("hello", encoding="utf-8")
    with pytest.raises(wc.InputError, match="unsupported"):
        wc.load_responses(txt)

    # Oversized file via monkeypatched limit
    small_cases = tmp_path / "small.toml"
    small_cases.write_text(
        '[[task]]\nid = "t1"\ncategory = "reply"\nprompt = "Hello world"\n'
        'checks = { lang = "en", max_chars = 50 }\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(wc, "MAX_CASES_BYTES", 20)
    with pytest.raises(wc.InputError, match="size limit"):
        wc.load_cases(small_cases)


def test_sanitize_text_strips_bidi_and_escapes_markdown() -> None:
    assert wc.sanitize_text("ab\u202ecd\u200bef") == "abcdef"
    assert wc.sanitize_text("a|b<c>\n\x00d") == "a\\|b&lt;c&gt; d"
