# SPDX-License-Identifier: GPL-3.0-or-later
"""Short-phrase benchmark tests for gloxi.langid and gloxi.lang_hint (D208)."""

from __future__ import annotations

import json
import re
import sys
import tomllib
from collections import Counter
from pathlib import Path

import pytest

GLOXI_ROOT = Path(__file__).resolve().parents[1]
if str(GLOXI_ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(GLOXI_ROOT / "tools"))

import langid_short_bench as bench  # noqa: E402

from gloxi import lang_hint, langid  # noqa: E402

EXISTING_CASES_FILE = GLOXI_ROOT / "tests" / "data" / "langid_cases.toml"


@pytest.fixture(scope="module")
def phrases() -> tuple[bench.Phrase, ...]:
    return bench.load_dataset(bench.DEFAULT_DATASET)


# --- dataset integrity --------------------------------------------------------------


def test_dataset_covers_all_six_languages_and_five_categories_evenly(
    phrases: tuple[bench.Phrase, ...],
):
    assert len(phrases) == 240
    per_lang = Counter(p.lang for p in phrases)
    assert set(per_lang) == set(bench.TARGET_LANGUAGES)
    for lang in bench.TARGET_LANGUAGES:
        assert per_lang[lang] == 40, lang
    per_pair = Counter((p.lang, p.category) for p in phrases)
    assert len(per_pair) == len(bench.TARGET_LANGUAGES) * len(bench.CATEGORIES)
    assert set(per_pair.values()) == {8}


def test_dataset_phrases_are_short_unique_and_do_not_duplicate_langid_cases(
    phrases: tuple[bench.Phrase, ...],
):
    existing = tomllib.loads(EXISTING_CASES_FILE.read_text(encoding="utf-8"))["case"]
    existing_pairs = {(c["lang"], c["text"].strip().lower()) for c in existing}

    seen: set[tuple[str, str]] = set()
    short_3_or_less = 0
    for p in phrases:
        words = p.text.split()
        assert 1 <= len(words) <= 5, p
        if len(words) <= langid.SHORT_WORDS:
            short_3_or_less += 1
        key = (p.lang, p.text.strip().lower())
        assert key not in seen, f"duplicate in short dataset: {key}"
        assert key not in existing_pairs, f"duplicates langid_cases.toml: {key}"
        seen.add(key)
    # Majority of the dataset exercises langid.SHORT_WORDS (1-3 words).
    assert short_3_or_less >= 200


def test_dataset_contains_no_personal_data_or_real_addresses(
    phrases: tuple[bench.Phrase, ...],
):
    phone_re = re.compile(r"\+?\d[\d\s\-]{6,}\d")
    for p in phrases:
        assert "@" not in p.text, p.text
        assert "http://" not in p.text and "https://" not in p.text, p.text
        assert not phone_re.search(p.text), p.text


# --- accuracy and confusion matrix invariants ---------------------------------------


@pytest.mark.parametrize("mode", bench.MODES)
def test_confusion_matrix_and_counts_are_consistent(phrases: tuple[bench.Phrase, ...], mode: str):
    report = bench.evaluate(phrases, mode)
    assert report.total == len(phrases)
    assert 0 <= report.right <= report.total
    assert sum(hits for hits, _ in report.per_language.values()) == report.right
    assert sum(count for _, count in report.per_language.values()) == report.total
    assert sum(hits for hits, _ in report.per_category.values()) == report.right
    assert sum(count for _, count in report.per_category.values()) == report.total
    assert set(report.confusion) == set(bench.TARGET_LANGUAGES)
    for lang, row in report.confusion.items():
        assert set(row) == set(report.columns)
        assert sum(row.values()) == 40, (mode, lang, row)


def test_ukrainian_short_phrases_are_100_percent_accurate_across_all_modes(
    phrases: tuple[bench.Phrase, ...],
):
    for mode in bench.MODES:
        report = bench.evaluate(phrases, mode)
        assert report.language_accuracy("uk") == 1.0, (mode, report.per_language["uk"])


def test_context_improves_iberian_short_phrase_accuracy(phrases: tuple[bench.Phrase, ...]):
    raw = bench.evaluate(phrases, "langid_raw")
    with_ui = bench.evaluate(phrases, "langid_ui")
    with_prev = bench.evaluate(phrases, "langid_prev")

    assert raw.language_accuracy("ru") >= 0.5
    for lang in ("es", "ca", "gl", "pt"):
        assert with_ui.language_accuracy(lang) >= raw.language_accuracy(lang) + 0.5, lang
        assert with_ui.language_accuracy(lang) >= 0.95, (lang, with_ui.per_language[lang])
        assert with_prev.language_accuracy(lang) == 1.0, (lang, with_prev.per_language[lang])


def test_lang_hint_confusable_group_eliminates_iberian_cross_confusion(
    phrases: tuple[bench.Phrase, ...],
):
    report = bench.evaluate(phrases, "lang_hint_ui")
    iberian = ("es", "ca", "gl", "pt")
    for lang in iberian:
        for other in iberian:
            if other != lang:
                assert report.confusion[lang][other] == 0, (lang, other, report.confusion[lang])


def test_lang_hint_not_reminded_excludes_catalan_and_valencian():
    assert "ca" in lang_hint.NOT_REMINDED
    assert "ca@valencia" in lang_hint.NOT_REMINDED
    for lang in ("uk", "es", "gl", "pt"):
        assert lang not in lang_hint.NOT_REMINDED
        assert lang_hint.hint(lang) is not None


# --- real bugs discovered by the short-phrase bench (xfail strict) ------------------


@pytest.mark.xfail(
    strict=True,
    reason="F6: _TOKEN drops inverted punctuation so LETTERS['es'] never scores it",
)
@pytest.mark.parametrize("text", ["¡estupendo!", "¿hay actualizaciones pendientes?", "¿hola?"])
def test_spanish_inverted_punctuation_scores_spanish(text: str):
    det = langid.details(text)
    assert det.scores["es"] > 0.0
    assert det.lang == "es"


@pytest.mark.xfail(
    strict=True,
    reason="F6: _TOKEN splits on middle dot · so LETTERS['ca'] and PIECES['ca'] 'l·l' never match",
)
@pytest.mark.parametrize("text", ["instal·lar", "col·laborar"])
def test_catalan_ela_geminada_scores_catalan(text: str):
    det = langid.details(text)
    assert det.scores["ca"] > 0.0
    assert det.lang == "ca"


@pytest.mark.xfail(
    strict=True,
    reason=("F1/F2: unshared eu/de pieces beat shared Iberian articles and bypass _CONFUSABLE"),
)
@pytest.mark.parametrize(
    ("text", "ui_lang"),
    [
        ("busca la factura", "es"),
        ("guarda o ficheiro", "pt"),
        ("garda o ficheiro", "gl"),
    ],
)
def test_short_iberian_commands_not_hijacked_by_basque_or_german(text: str, ui_lang: str):
    chosen = lang_hint.choose(langid.guess(lang_hint.prose(text)), ui_lang)
    assert chosen == ui_lang


@pytest.mark.xfail(
    strict=True,
    reason=("F4: langid.guess collapses russian to uk, so lang_hint routes ru to uk in non-uk UI"),
)
def test_russian_through_lang_hint_uses_non_uk_interface():
    chosen = lang_hint.choose(langid.guess(lang_hint.prose("привет")), "es")
    assert chosen == "es"


# --- CLI, flag, exit codes, and input limit tests -----------------------------------


def test_enabled_flag_is_off_by_default_and_parses_truthy_values():
    assert bench.enabled({}) is False
    for off in ("", "0", "false", "no", "off", "  "):
        assert bench.enabled({bench.FLAG_ENV: off}) is False
    for on in ("1", "true", "TRUE", " yes ", "On"):
        assert bench.enabled({bench.FLAG_ENV: on}) is True


def test_cli_disabled_by_default_exits_0_with_notice(capsys: pytest.CaptureFixture[str]):
    code = bench.main([], env={})
    captured = capsys.readouterr()
    assert code == bench.EXIT_OK
    assert captured.out == ""
    assert bench.FLAG_ENV in captured.err


def test_cli_runs_with_env_flag_and_markdown_output(capsys: pytest.CaptureFixture[str]):
    code = bench.main(["--mode", "langid_raw"], env={bench.FLAG_ENV: "1"})
    captured = capsys.readouterr()
    assert code == bench.EXIT_OK
    assert "### Mode: langid_raw" in captured.out
    assert "| Actual \\ Predicted |" in captured.out
    assert "| uk | 40 | 40 | 100.0% |" in captured.out


def test_cli_enable_flag_and_min_accuracy_exit_codes(capsys: pytest.CaptureFixture[str]):
    ok = bench.main(["--enable", "--mode", "langid_prev", "--min-accuracy", "0.90"], env={})
    assert ok == bench.EXIT_OK
    capsys.readouterr()
    fail = bench.main(["--enable", "--mode", "langid_raw", "--min-accuracy", "0.99"], env={})
    assert fail == bench.EXIT_FAIL


def test_cli_json_stdout_and_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    code = bench.main(["--enable", "--mode", "langid_ui", "--json", "-"], env={})
    assert code == bench.EXIT_OK
    data = json.loads(capsys.readouterr().out)
    assert data["phrases"] == 240
    assert len(data["reports"]) == 1
    rep = data["reports"][0]
    assert rep["mode"] == "langid_ui"
    assert rep["total"] == 240
    assert rep["per_language"]["uk"]["accuracy"] == 1.0

    out_file = tmp_path / "out.json"
    code2 = bench.main(["--enable", "--mode", "langid_ui", "--json", str(out_file)], env={})
    assert code2 == bench.EXIT_OK
    file_data = json.loads(out_file.read_text(encoding="utf-8"))
    assert file_data["reports"][0]["right"] == rep["right"]


def test_cli_exit_2_on_bad_arguments_and_unwritable_json(tmp_path: Path):
    assert bench.main(["--unknown-option"], env={bench.FLAG_ENV: "1"}) == bench.EXIT_ERROR
    assert bench.main(["--enable", "--min-accuracy", "1.5"], env={}) == bench.EXIT_ERROR
    assert bench.main(["--enable", "--min-accuracy", "-0.1"], env={}) == bench.EXIT_ERROR
    assert bench.main(["--enable", "--json", str(tmp_path)], env={}) == bench.EXIT_ERROR
    assert bench.main(["--help"], env={}) == bench.EXIT_OK


def test_load_dataset_rejects_missing_non_regular_and_oversized_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    with pytest.raises(bench.DatasetError):
        bench.load_dataset(tmp_path / "missing.toml")
    with pytest.raises(bench.DatasetError):
        bench.load_dataset(tmp_path)

    big = tmp_path / "big.toml"
    big.write_text("x" * 200, encoding="utf-8")
    monkeypatch.setattr(bench, "MAX_FILE_BYTES", 100)
    with pytest.raises(bench.DatasetError, match="MAX_FILE_BYTES"):
        bench.load_dataset(big)


@pytest.mark.parametrize(
    "content",
    [
        "not valid = [toml",
        "phrase = []",
        "[[phrase]]\nlang = 'de'\ncategory = 'command'\ntext = 'hallo'",
        "[[phrase]]\nlang = 'uk'\ncategory = 'bad'\ntext = 'привіт'",
        "[[phrase]]\nlang = 'uk'\ncategory = 'command'\ntext = '   '",
        "[[phrase]]\nlang = 'uk'\ncategory = 'command'\ntext = 'привіт'\nextra = 1",
        "phrase = [123]",
    ],
)
def test_load_dataset_rejects_malformed_schema(tmp_path: Path, content: str):
    bad = tmp_path / "bad.toml"
    bad.write_text(content, encoding="utf-8")
    with pytest.raises(bench.DatasetError):
        bench.load_dataset(bad)
    assert bench.main(["--enable", "--dataset", str(bad)], env={}) == bench.EXIT_ERROR


def test_load_dataset_enforces_max_cases_and_max_text_chars(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    many = tmp_path / "many.toml"
    many.write_text(
        '[[phrase]]\nlang = "uk"\ncategory = "command"\ntext = "привіт"\n' * 3,
        encoding="utf-8",
    )
    monkeypatch.setattr(bench, "MAX_CASES", 2)
    with pytest.raises(bench.DatasetError, match="MAX_CASES"):
        bench.load_dataset(many)

    long_text = tmp_path / "long.toml"
    long_text.write_text(
        f'[[phrase]]\nlang = "uk"\ncategory = "command"\ntext = "{"а" * 50}"\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(bench, "MAX_TEXT_CHARS", 20)
    with pytest.raises(bench.DatasetError, match="MAX_TEXT_CHARS"):
        bench.load_dataset(long_text)


def test_evaluate_rejects_unknown_mode(phrases: tuple[bench.Phrase, ...]):
    with pytest.raises(ValueError, match="unsupported mode"):
        bench.evaluate(phrases, "bogus")
    with pytest.raises(ValueError, match="unsupported mode"):
        bench.evaluate([], "bogus")
