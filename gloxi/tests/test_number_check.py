# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit and hostile tests for gloxi.number_check (offline, no model, no network)."""

from __future__ import annotations

import ast
import json
import os
import sys
import time
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from gloxi.number_check import (
    FLAG_ENV,
    MAX_ANSWER_CHARS,
    MAX_CLI_INPUT_BYTES,
    MAX_JSON_DEPTH,
    MAX_TOKENS,
    UNGROUNDED_DATE,
    UNGROUNDED_MONEY,
    UNGROUNDED_NUMBER,
    UNGROUNDED_PERCENT,
    annotate,
    check_if_enabled,
    check_numbers,
    enabled,
    extract_tokens,
    main,
    mark_inline,
    sanitize_text,
)

from gloxi import number_check as nc


@dataclass(frozen=True)
class _FakeOutcome:
    """Minimal duck-typed ToolOutcome for offline tests."""

    operation: str = "read"
    status: str = "done"
    message: str = ""
    for_model: str = ""
    result: Any = None
    arguments: Any = None


# ---------------------------------------------------------------------------
# Feature flag (off by default)
# ---------------------------------------------------------------------------


def test_enabled_is_off_by_default():
    assert enabled({}) is False
    assert enabled({FLAG_ENV: ""}) is False
    assert enabled({FLAG_ENV: "0"}) is False
    assert enabled({FLAG_ENV: "false"}) is False
    assert enabled({FLAG_ENV: "no"}) is False


@pytest.mark.parametrize("val", ["1", "true", "TRUE", "yes", "on", " 1 "])
def test_enabled_accepts_truthy_values(val: str):
    assert enabled({FLAG_ENV: val}) is True


def test_check_if_enabled_skips_when_disabled():
    res = check_if_enabled(
        "The invoice is 999 EUR.",
        user_text="Show my invoice.",
        env={},
    )
    assert res.ok is True
    assert res.checked_count == 0
    assert res.findings == ()

    res_on = check_if_enabled(
        "The invoice is 999 EUR.",
        user_text="Show my invoice.",
        env={FLAG_ENV: "1"},
    )
    assert res_on.ok is False
    assert len(res_on.findings) == 1
    assert res_on.findings[0].kind == UNGROUNDED_MONEY


# ---------------------------------------------------------------------------
# Multi-locale extraction and cross-format grounding (uk, en, es, de)
# ---------------------------------------------------------------------------


def test_uk_formats_grounded_against_iso_json():
    outcome = _FakeOutcome(
        result={
            "total": 1234.5,
            "currency": "EUR",
            "date": "2026-12-22",
            "discount": 0.125,
            "bonus_uah": 500,
        }
    )
    answer = (
        "Сума до сплати: 1\u00a0234,50 € (або 1 234,50 EUR) станом на 22 грудня 2026 "
        "(22.12.2026). Знижка становить 12,5%, бонус 500 грн."
    )
    res = check_numbers(answer, user_text="Яка сума?", outcomes=[outcome], lang="uk")
    assert res.ok is True, res.findings
    assert res.checked_count == 6
    assert res.grounded_count == 6


def test_en_formats_grounded():
    outcome = _FakeOutcome(
        for_model=json.dumps(
            {
                "balance": 2450.75,
                "currency": "USD",
                "due_date": "2026-12-22",
                "apr": 4.25,
            }
        )
    )
    answer = "Your balance is $2,450.75 due on December 22, 2026 (12/22/2026) at 4.25%."
    res = check_numbers(answer, user_text="Check my balance", outcomes=[outcome], lang="en")
    assert res.ok is True, res.findings
    assert res.checked_count == 4


def test_es_formats_grounded():
    outcome = _FakeOutcome(
        result={"importe": 1234.56, "currency": "EUR", "fecha": "2026-12-22", "iva": 21}
    )
    answer = (
        "El importe es de 1.234,56 € con fecha 22 de diciembre de 2026 (22/12/2026) "
        "y un IVA del 21%."
    )
    res = check_numbers(answer, user_text="Resumen de factura", outcomes=[outcome], lang="es")
    assert res.ok is True, res.findings
    assert res.checked_count == 4


def test_de_formats_grounded():
    outcome = _FakeOutcome(
        result={"betrag": 3450.9, "currency": "EUR", "datum": "2026-03-15", "rabatt": 10.5}
    )
    answer = "Der Betrag lautet 3.450,90 EUR am 15. März 2026 (15.03.2026) inklusive 10,5 % Rabatt."
    res = check_numbers(
        answer, user_text="Wie hoch ist die Rechnung?", outcomes=[outcome], lang="de"
    )
    assert res.ok is True, res.findings
    assert res.checked_count == 4


def test_day_month_without_year_matches_full_iso_date():
    outcome = _FakeOutcome(result={"meeting": "2026-12-22"})
    res_uk = check_numbers("Зустріч 22 грудня.", outcomes=[outcome], lang="uk")
    assert res_uk.ok is True
    res_en = check_numbers("Meeting on Dec 22.", outcomes=[outcome], lang="en")
    assert res_en.ok is True


def test_locale_ambiguous_three_digit_group():
    toks_en, _ = extract_tokens("Total is 1,200.", lang="en")
    assert toks_en[0].value == Decimal("1200")

    toks_de, _ = extract_tokens("Summe ist 1.200.", lang="de")
    assert toks_de[0].value == Decimal("1200")

    toks_uk, _ = extract_tokens("Вага 1,200 кг.", lang="uk")
    assert toks_uk[0].value == Decimal("1.200")


# ---------------------------------------------------------------------------
# Fabricated / ungrounded values detection
# ---------------------------------------------------------------------------


def test_flags_fabricated_number_money_date_percent():
    outcome = _FakeOutcome(
        result={"price": 100, "currency": "EUR", "date": "2026-12-22", "tax": 20}
    )
    answer = "The price is 250 EUR on 2026-12-25 with 35% tax and 99 items."
    res = check_numbers(answer, outcomes=[outcome], lang="en")
    assert res.ok is False
    kinds = {f.kind for f in res.findings}
    assert kinds == {UNGROUNDED_MONEY, UNGROUNDED_DATE, UNGROUNDED_PERCENT, UNGROUNDED_NUMBER}
    assert len(res.findings) == 4


def test_flags_currency_mismatch():
    outcome = _FakeOutcome(for_model="Invoice total: 49.99 USD")
    res = check_numbers("Your invoice is 49.99 EUR.", outcomes=[outcome], lang="en")
    assert res.ok is False
    assert len(res.findings) == 1
    assert res.findings[0].kind == UNGROUNDED_MONEY
    assert res.findings[0].reason == "currency_mismatch"


def test_flags_sign_flip():
    outcome = _FakeOutcome(result={"delta": -15})
    res_ok = check_numbers("Change: -15 and −15.", outcomes=[outcome], lang="en")
    assert res_ok.ok is True

    res_bad = check_numbers("Change: +15.", outcomes=[outcome], lang="en")
    assert res_bad.ok is False
    assert res_bad.findings[0].canonical == "15"


def test_boolean_in_json_does_not_ground_zero_or_one():
    outcome = _FakeOutcome(result={"ok": True, "errors": False})
    res = check_numbers("There are 1 warning and 0 notes.", outcomes=[outcome], lang="en")
    assert res.ok is False
    assert {f.canonical for f in res.findings} == {"1", "0"}


def test_user_query_grounds_numbers():
    res = check_numbers(
        "With a budget of 500 € and 10% buffer, you can plan ahead.",
        user_text="My budget is 500 EUR with a 10% buffer.",
        lang="en",
    )
    assert res.ok is True


# ---------------------------------------------------------------------------
# Rounding rules
# ---------------------------------------------------------------------------


def test_rounding_allows_valid_truncation_but_rejects_drift():
    outcome = _FakeOutcome(result={"avg": 12.3456, "count": 12})
    assert check_numbers("Average is 12.35.", outcomes=[outcome], lang="en").ok is True
    assert check_numbers("Average is 12.3.", outcomes=[outcome], lang="en").ok is True
    assert check_numbers("Average is 12.36.", outcomes=[outcome], lang="en").ok is False
    assert check_numbers("Count is 13.", outcomes=[outcome], lang="en").ok is False


# ---------------------------------------------------------------------------
# Harmless non-factual numbers (lists, ordinals, URLs, identifiers, ranges)
# ---------------------------------------------------------------------------


def test_skips_list_indices_ordinals_urls_emails_placeholders_and_word_hyphens():
    answer = (
        "1. Check https://example.com/v2/page42 for details.\n"
        "2) Contact support99@example.com or <PERSON_1>.\n"
        "3. This is the 1st and 2nd step (UTF-8, COVID-19, 1-й пункт, 2ª edición)."
    )
    res = check_numbers(answer, user_text="Help me", outcomes=[], lang="en")
    assert res.ok is True, res.findings
    assert res.checked_count == 0


def test_ranges_extract_positive_endpoints():
    outcome = _FakeOutcome(result={"min": 10, "max": 20})
    res = check_numbers("Expected range is 10-20 (or 10–20).", outcomes=[outcome], lang="en")
    assert res.ok is True, res.findings
    assert res.checked_count == 4


def test_prefix_and_suffix_negative_money():
    outcome = _FakeOutcome(for_model="Refund: -15.50 EUR")
    res = check_numbers("Refund issued: -€15.50 (-15,50 €).", outcomes=[outcome], lang="uk")
    assert res.ok is True, res.findings


# ---------------------------------------------------------------------------
# Non-destructive annotation and inline marking
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("lang", "expected_prefix"),
    [
        ("en", "Note: these values did not appear in the source data:"),
        ("uk", "Примітка: цих значень не було у вихідних даних:"),
        ("es", "Nota: estos valores no aparecían en los datos de origen:"),
        ("de", "Hinweis: Diese Werte kamen in den Quelldaten nicht vor:"),
    ],
)
def test_annotate_localized_and_non_destructive(lang: str, expected_prefix: str):
    original = "Total is 777 EUR and 777 EUR."
    res = check_numbers(original, outcomes=[_FakeOutcome(result={"total": 100})], lang=lang)
    assert res.annotated is not None
    assert res.annotated.startswith(original)
    assert expected_prefix in res.annotated
    # Deduplicated in note
    note_line = res.annotated.split("\n\n", 1)[1]
    assert note_line.count("777 EUR") == 1


def test_mark_inline_preserves_text_and_marks_only_ungrounded():
    outcome = _FakeOutcome(result={"ok_val": 10})
    answer = "Keep 10, flag 99 and 2026-05-01."
    res = check_numbers(answer, outcomes=[outcome], lang="en")
    marked = mark_inline(answer, res.findings)
    assert marked == "Keep 10, flag 99 [?] and 2026-05-01 [?]."


def test_annotate_empty_findings_returns_unchanged():
    assert annotate("Hello 42", []) == "Hello 42"
    assert mark_inline("Hello 42", []) == "Hello 42"


# ---------------------------------------------------------------------------
# Hostile and security tests
# ---------------------------------------------------------------------------


def test_hostile_bidi_nul_and_zero_width_cannot_hide_fabricated_number():
    # Embed RLO, ZWSP and NUL inside a fabricated amount.
    hostile_answer = "Total: \u202e9\u200b9\x009 EUR"
    res = check_numbers(hostile_answer, outcomes=[_FakeOutcome(result={"total": 10})], lang="en")
    assert res.ok is False
    assert res.findings[0].canonical == "999 EUR"
    assert "\u202e" not in (res.annotated or "")
    assert "\x00" not in (res.annotated or "")
    assert sanitize_text("a\u202eb\x00c\n") == "abc\n"


def test_hostile_redos_patterns_stay_fast():
    adversarial = "1." * 25_000 + " " + "€" * 10_000 + " " + "9" * 25_000 + " " + "1 234 " * 5_000
    t0 = time.monotonic()
    toks, _ = extract_tokens(adversarial, lang="en")
    elapsed = time.monotonic() - t0
    assert elapsed < 1.5, f"Too slow on adversarial input: {elapsed:.2f}s"
    assert len(toks) <= MAX_TOKENS


def test_input_size_and_token_caps():
    huge = "x" * (MAX_ANSWER_CHARS + 500) + " 42"
    res = check_numbers(huge, lang="en")
    assert res.truncated is True
    assert res.checked_count == 0  # 42 was beyond MAX_ANSWER_CHARS

    many = "; ".join(str(i) for i in range(1, MAX_TOKENS + 200))
    toks, trunc = extract_tokens(many, lang="en")
    assert trunc is True
    assert len(toks) == MAX_TOKENS


def test_deeply_nested_json_and_non_finite_floats():
    nested: Any = {"val": 42}
    for _ in range(MAX_JSON_DEPTH + 20):
        nested = {"wrap": nested}
    # Must not raise RecursionError; also test NaN/Inf floats.
    outcome = _FakeOutcome(result=[nested, float("nan"), float("inf"), float("-inf"), 7])
    res = check_numbers("Result is 7.", outcomes=[outcome], lang="en")
    assert res.ok is True


# ---------------------------------------------------------------------------
# CLI entrypoint (exit codes 0 / 1 / 2, flag off by default, O_NOFOLLOW, size)
# ---------------------------------------------------------------------------


def test_cli_disabled_by_default(capsys):
    code = main(["--answer", "Total 10", "--source", "10"], env={})
    assert code == 2
    assert FLAG_ENV in capsys.readouterr().err


def test_cli_exit_0_and_1_with_json_and_annotate(capsys):
    code_ok = main(
        ["--enable", "--answer", "Total 10 EUR", "--source", '{"total": 10, "currency": "EUR"}'],
        env={},
    )
    assert code_ok == 0
    assert "OK" in capsys.readouterr().out

    code_bad = main(
        ["--answer", "Total 99 EUR", "--source", "10 EUR", "--json"],
        env={FLAG_ENV: "1"},
    )
    assert code_bad == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False
    assert payload["findings"][0]["kind"] == UNGROUNDED_MONEY

    code_ann = main(
        ["--enable", "--lang", "uk", "--answer", "Сума 99 €", "--source", "10 €", "--annotate"],
        env={},
    )
    assert code_ann == 1
    assert "Примітка:" in capsys.readouterr().out


def test_cli_file_limits_and_symlink_rejection(tmp_path: Path, capsys):
    real = tmp_path / "ans.txt"
    real.write_text("Total 10", encoding="utf-8")
    link = tmp_path / "link.txt"
    os.symlink(real, link)

    # Symlink rejected via O_NOFOLLOW
    assert main(["--enable", "--answer-file", str(link), "--source", "10"], env={}) == 2
    capsys.readouterr()

    # Oversized file rejected
    big = tmp_path / "big.txt"
    big.write_bytes(b"a" * (MAX_CLI_INPUT_BYTES + 10))
    assert main(["--enable", "--answer-file", str(big), "--source", "10"], env={}) == 2
    capsys.readouterr()

    # Mutually exclusive / missing answer args
    assert main(["--enable", "--answer", "1", "--answer-file", str(real)], env={}) == 2
    assert main(["--enable", "--source", "1"], env={}) == 2


# ---------------------------------------------------------------------------
# Stdlib-only and no-network static check
# ---------------------------------------------------------------------------


def test_module_uses_only_stdlib_and_no_network_or_subprocess():
    src_path = Path(nc.__file__)
    tree = ast.parse(src_path.read_text(encoding="utf-8"))
    forbidden = {"urllib", "http", "socket", "httpx", "requests", "subprocess", "ssl"}
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert not (imported & forbidden), f"Forbidden imports: {imported & forbidden}"
    assert imported <= sys.stdlib_module_names, (
        f"Non-stdlib imports: {imported - sys.stdlib_module_names}"
    )
