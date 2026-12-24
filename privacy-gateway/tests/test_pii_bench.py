# SPDX-License-Identifier: Apache-2.0
"""Offline tests for privacy-gateway/bench/pii_bench.py and pii_cases.toml."""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

import pii_bench
import pytest

from privacy_gateway import Kind

REPO_ROOT = Path(__file__).resolve().parents[2]
CORPUS_PATH = pii_bench.DEFAULT_CORPUS
RUNNER_PATH = Path(pii_bench.__file__).resolve()


# --- corpus integrity & repo safety checks -----------------------------------


def test_default_corpus_loads_and_covers_languages_and_types():
    cases = pii_bench.load_corpus(CORPUS_PATH)
    assert len(cases) >= 100
    positives = [c for c in cases if not c.is_negative]
    negatives = [c for c in cases if c.is_negative]
    assert len(positives) >= 80
    assert len(negatives) >= 25

    langs = {c.lang for c in cases}
    assert {"uk", "en", "es", "pl", "de", "fr", "it", "ro", "cs", "lt"} <= langs
    assert {"ca", "pt"} <= langs

    kinds = {e.kind for c in positives for e in c.expected}
    assert {
        Kind.NATIONAL_ID,
        Kind.TAX_ID,
        Kind.IBAN,
        Kind.PHONE,
        Kind.ADDRESS,
        Kind.EMAIL,
        Kind.NAME,
        Kind.SECRET,
        Kind.PASSPORT,
        Kind.CARD,
        Kind.IP,
        Kind.BIRTH_DATE,
    } <= kinds

    # Unique IDs and every expected value appears verbatim in text.
    ids = [c.id for c in cases]
    assert len(ids) == len(set(ids))
    for case in positives:
        for exp in case.expected:
            assert exp.value in case.text, f"{case.id}: {exp.value!r} not in text"


def test_corpus_and_runner_pass_repo_personal_data_and_secrets_checks():
    tools_dir = REPO_ROOT / "tools"
    if not tools_dir.is_dir():
        pytest.skip("repo tools/ directory not present")
    sys.path.insert(0, str(tools_dir))
    try:
        import check_personal_data as cpd
        import check_secrets as cs
    finally:
        sys.path.remove(str(tools_dir))

    for path in (CORPUS_PATH, RUNNER_PATH):
        rel = path.relative_to(REPO_ROOT).as_posix()
        text = path.read_text(encoding="utf-8")

        pd_hits = cpd.scan_text(text)
        pd_errors = [
            h
            for h in pd_hits
            if not any(cpd.matches(row, h[1], rel, h[2]) for row in cpd.EXCEPTIONS)
        ]
        assert pd_errors == [], f"{rel} has check_personal_data errors: {pd_errors}"

        sec_findings = cs.check_text(rel, text)
        assert sec_findings == [], f"{rel} has check_secrets findings: {sec_findings}"


def test_runner_is_strictly_offline():
    tree = ast.parse(RUNNER_PATH.read_text(encoding="utf-8"))
    forbidden = {
        "socket",
        "urllib",
        "http",
        "ftplib",
        "smtplib",
        "ssl",
        "subprocess",
        "requests",
        "httpx",
        "aiohttp",
    }
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported.isdisjoint(forbidden), f"forbidden imports: {imported & forbidden}"


# --- scoring math & evaluation -----------------------------------------------


def test_metrics_precision_recall_f1():
    m = pii_bench.Metrics(tp=8, fp=2, fn=2)
    assert m.precision == pytest.approx(0.8)
    assert m.recall == pytest.approx(0.8)
    assert m.f1 == pytest.approx(0.8)

    asym = pii_bench.Metrics(tp=2, fp=0, fn=6)
    assert asym.precision == pytest.approx(1.0)
    assert asym.recall == pytest.approx(0.25)
    assert asym.f1 == pytest.approx(0.4)

    empty = pii_bench.Metrics()
    assert empty.precision == 1.0
    assert empty.recall == 1.0
    assert empty.f1 == 1.0

    all_miss = pii_bench.Metrics(tp=0, fp=1, fn=3)
    assert all_miss.precision == 0.0
    assert all_miss.recall == 0.0
    assert all_miss.f1 == 0.0


def test_evaluate_case_positive_and_negative():
    pos = pii_bench.BenchCase(
        id="t-pos",
        lang="en",
        category="EMAIL",
        text="Email olena@example.com now.",
        expected=(pii_bench.ExpectedEntity(Kind.EMAIL, "olena@example.com"),),
    )
    out_pos = pii_bench.evaluate_case(pos)
    assert out_pos.tp == 1
    assert out_pos.fn == 0
    assert out_pos.fp == 0
    assert out_pos.masked_leaks == 0

    neg = pii_bench.BenchCase(
        id="t-neg",
        lang="en",
        category="NEGATIVE",
        text="Meeting on Tuesday at 10:00.",
        expected=(),
    )
    out_neg = pii_bench.evaluate_case(neg)
    assert out_neg.tp == 0
    assert out_neg.fn == 0
    assert out_neg.fp == 0


def test_evaluate_case_kind_mismatch_not_leaked():
    # Value is detected as EMAIL, but we expect PHONE -> kind mismatch, not leaked.
    case = pii_bench.BenchCase(
        id="t-mismatch",
        lang="en",
        category="PHONE",
        text="Contact olena@example.com please.",
        expected=(pii_bench.ExpectedEntity(Kind.PHONE, "olena@example.com"),),
    )
    out = pii_bench.evaluate_case(case)
    assert out.tp == 0
    assert out.fn == 1
    assert out.kind_mismatches == 1
    assert out.masked_leaks == 0
    assert out.misses[0].detected_as == "EMAIL"
    assert out.misses[0].leaked is False


def test_evaluate_corpus_aggregates_by_kind_lang_and_tag():
    cases = pii_bench.load_corpus(CORPUS_PATH)
    report = pii_bench.evaluate_corpus(cases)
    assert report.total_cases == len(cases)
    assert report.positive_cases + report.negative_cases == len(cases)
    assert report.overall.tp > 0
    assert sum(m.tp for m in report.by_lang.values()) == report.overall.tp
    assert sum(m.fn for m in report.by_lang.values()) == report.overall.fn
    assert sum(m.fp for m in report.by_lang.values()) == report.overall.fp
    assert sum(m.tp for m in report.by_kind.values()) == report.overall.tp
    assert sum(m.fn for m in report.by_kind.values()) == report.overall.fn
    assert sum(m.fp for m in report.by_kind.values()) == report.overall.fp


# --- flag, CLI exit codes & report formats -----------------------------------


def test_cli_disabled_by_default(monkeypatch, capsys):
    monkeypatch.delenv(pii_bench.ENV_FLAG, raising=False)
    rc = pii_bench.main([])
    assert rc == 2
    err = capsys.readouterr().err
    assert pii_bench.ENV_FLAG in err


def test_cli_env_flag_enables_markdown_output(monkeypatch, capsys):
    monkeypatch.setenv(pii_bench.ENV_FLAG, "1")
    rc = pii_bench.main(["--lang", "en"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "# Privacy Gateway Multilingual PII Benchmark" in out
    assert "## By PII Type" in out
    assert "## By Language" in out


def test_cli_enable_flag_json_output_and_strict(monkeypatch, capsys):
    monkeypatch.delenv(pii_bench.ENV_FLAG, raising=False)
    rc = pii_bench.main(["--enable", "--strict", "--format", "json", "--lang", "uk,es"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["strict"] is True
    assert set(payload["by_lang"]) == {"uk", "es"}
    assert "precision" in payload["overall"]
    assert "recall" in payload["overall"]
    assert "negative_fp_rate" in payload


def test_cli_thresholds_return_exit_code_1(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv(pii_bench.ENV_FLAG, "1")
    # Synthetic corpus with one intentional miss (unlabelled name) and one FP-like
    # case (valid email in a negative control) so threshold enforcement is tested
    # independently of the built-in corpus's improving accuracy.
    corpus = tmp_path / "thresholds.toml"
    corpus.write_text(
        "[[case]]\n"
        'id = "t-miss"\n'
        'lang = "en"\n'
        'category = "NAME"\n'
        'text = "Hello Taras Melnyk in free text."\n'
        'expected = [{ kind = "NAME", value = "Taras Melnyk" }]\n\n'
        "[[case]]\n"
        'id = "t-fp"\n'
        'lang = "en"\n'
        'category = "NEGATIVE"\n'
        'text = "Contact olena@example.com for info."\n'
        "expected = []\n",
        encoding="utf-8",
    )
    assert pii_bench.main(["--corpus", str(corpus), "--min-recall", "1.0"]) == 1
    assert pii_bench.main(["--corpus", str(corpus), "--max-fp", "0"]) == 1
    assert pii_bench.main(["--corpus", str(corpus), "--max-leaks", "0"]) == 1
    assert pii_bench.main(["--min-recall", "0.95", "--min-precision", "0.95"]) == 0
    capsys.readouterr()


@pytest.mark.parametrize(
    "bad_args",
    [
        ["--enable", "--min-recall", "1.5"],
        ["--enable", "--min-precision", "-0.1"],
        ["--enable", "--max-fp", "-1"],
        ["--enable", "--max-leaks", "-1"],
        ["--enable", "--lang", "zz-nonexistent"],
        ["--enable", "--unknown-option"],
    ],
)
def test_cli_invalid_args_return_exit_code_2(monkeypatch, capsys, bad_args):
    monkeypatch.delenv(pii_bench.ENV_FLAG, raising=False)
    assert pii_bench.main(bad_args) == 2
    capsys.readouterr()


def test_cli_out_writes_regular_file_and_refuses_symlink(monkeypatch, tmp_path):
    monkeypatch.setenv(pii_bench.ENV_FLAG, "1")
    out_file = tmp_path / "report.json"
    rc = pii_bench.main(["--format", "json", "--lang", "en", "--out", str(out_file)])
    assert rc == 0
    data = json.loads(out_file.read_text(encoding="utf-8"))
    assert data["overall"]["tp"] > 0

    real_target = tmp_path / "real.json"
    real_target.write_text("original", encoding="utf-8")
    link = tmp_path / "link.json"
    link.symlink_to(real_target)
    assert pii_bench.main(["--format", "json", "--lang", "en", "--out", str(link)]) == 2
    assert real_target.read_text(encoding="utf-8") == "original"


# --- hostile / corrupt / oversized / symlink inputs --------------------------


def test_symlink_and_directory_corpus_rejected(tmp_path):
    link = tmp_path / "corpus_link.toml"
    link.symlink_to(CORPUS_PATH)
    with pytest.raises(pii_bench.CorpusError, match="symlink"):
        pii_bench.load_corpus(link)

    with pytest.raises(pii_bench.CorpusError, match="regular file"):
        pii_bench.load_corpus(tmp_path)


def test_oversized_corpus_rejected(tmp_path):
    big = tmp_path / "big.toml"
    big.write_bytes(b"a" * (pii_bench.MAX_CORPUS_BYTES + 1))
    with pytest.raises(pii_bench.CorpusError, match="exceeds"):
        pii_bench.load_corpus(big)


@pytest.mark.parametrize(
    ("raw", "match"),
    [
        (b"\xff\xfeinvalid", "UTF-8"),
        (b"[[case]\nbad toml", "TOML"),
        (b"foo = 1\n", "non-empty"),
        (
            b'[[case]]\nid = "a"\nlang = "en"\ncategory = "EMAIL"\ntext = "hi"\nexpected = []\n'
            b'[[case]]\nid = "a"\nlang = "en"\ncategory = "EMAIL"\ntext = "hi"\nexpected = []\n',
            "duplicate",
        ),
        (
            b'[[case]]\nid = "a"\nlang = "en"\ncategory = "EMAIL"\ntext = "hi"\n'
            b'expected = [{ kind = "NO_SUCH_KIND", value = "hi" }]\n',
            "unknown kind",
        ),
        (
            b'[[case]]\nid = "a"\nlang = "en"\ncategory = "EMAIL"\ntext = "hi"\n'
            b'expected = [{ kind = "EMAIL", value = "missing@example.com" }]\n',
            "not found in text",
        ),
    ],
)
def test_corrupt_or_invalid_schema_rejected(raw, match):
    with pytest.raises(pii_bench.CorpusError, match=match):
        pii_bench.parse_corpus(raw)


def test_excessive_toml_depth_rejected():
    nested = (
        b"a = "
        + b"[" * (pii_bench.MAX_TOML_DEPTH + 2)
        + b"1"
        + b"]" * (pii_bench.MAX_TOML_DEPTH + 2)
    )
    with pytest.raises(pii_bench.CorpusError, match="depth"):
        pii_bench.parse_corpus(nested)


def test_oversized_case_text_rejected():
    long_text = "x" * (pii_bench.MAX_TEXT_CHARS + 1)
    raw = (
        f'[[case]]\nid = "big"\nlang = "en"\ncategory = "NEGATIVE"\n'
        f'text = "{long_text}"\nexpected = []\n'
    ).encode()
    with pytest.raises(pii_bench.CorpusError, match="exceeds"):
        pii_bench.parse_corpus(raw)


# --- Markdown & BiDi sanitization -------------------------------------------


def test_sanitize_markdown_neutralizes_bidi_controls_and_pipes():
    hostile = "a|b\n\r\u202eevil\u200f`code`[x]<script>"
    clean = pii_bench.sanitize_markdown(hostile)
    assert "\n" not in clean
    assert "\r" not in clean
    assert "\u202e" not in clean
    assert "\u200f" not in clean
    assert "\\u202e" in clean
    assert "\\|" in clean
    assert "\\`" in clean
    assert "\\[" in clean
    assert "\\<" in clean
