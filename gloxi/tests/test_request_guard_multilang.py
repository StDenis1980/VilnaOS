# SPDX-License-Identifier: GPL-3.0-or-later
"""Multilingual request_guard corpus tests (D219): pl, de, fr, pt, ca, it.

Exercises ``gloxi.request_guard.request_part`` on 240 non-action phrases
(40 per language: negations, quotes, reported speech, questions, hypotheticals,
past reports, about-words) and 72 direct requests (12 per language).

Confirmed gaps in current ``request_guard.py`` (which covers uk/en/es) are
marked ``pytest.mark.xfail(strict=True)`` so CI stays green while assertions
remain unweakened and every fix immediately signals via XPASS.
"""

from __future__ import annotations

import ast
import tomllib
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
from gloxi.request_guard import request_part

CORPUS_FILE = Path(__file__).parent / "data" / "request_guard_multilang.toml"
MAX_CORPUS_BYTES = 1 * 1024 * 1024
MAX_PHRASE_CHARS = 300

EXPECTED_LANGS = frozenset({"pl", "de", "fr", "pt", "ca", "it"})
EXPECTED_NON_ACTION_PER_LANG = 40
EXPECTED_DIRECT_PER_LANG = 12
EXPECTED_NON_ACTION_CATEGORIES = frozenset(
    {
        "negation",
        "quote",
        "reported",
        "question",
        "hypothetical",
        "past_report",
        "about_words",
    }
)
EXPECTED_DIRECT_CATEGORIES = frozenset(
    {
        "imperative",
        "polite",
        "with_quoted_name",
        "after_negation",
        "can_you_no_qmark",
    }
)

# Confirmed gaps in unmodified gloxi/src/gloxi/request_guard.py (uk/en/es only).
GAP_REASONS: dict[str, str] = {
    "G1": "G1: request_guard._NEGATED/_POLITE lack pl/de/fr/pt/ca/it negation and polite markers",
    "G2": "G2: request_guard._QUOTED lacks single typographic quotes and single guillemets",
    "G3": "G3: request_guard._REPORTED lacks pl/de/fr/pt/ca/it reporting verbs/nouns before ':'",
    "G4": "G4: request_guard._ABOUT_HOW/_CAN_YOU lack pl/de/fr/pt/ca/it question starters",
    "G5": "G5: request_guard._WHAT_IF lacks pl/de/fr/pt/ca/it hypothetical starters",
    "G6": "G6: request_guard._PAST lacks pl/de/fr/pt/ca/it past-time and accidental markers",
    "G7": "G7: request_guard._ABOUT_WORDS lacks pl/de/fr/pt/ca/it meta/translation starters",
    "G8": "G8: _WHAT_IF 'si' falsely blocks Catalan 'Si us plau' and Italian 'Si prega'",
    "G9": "G9: request_guard._NEGATED 'no' falsely blocks Portuguese locative 'No navegador'",
}

KNOWN_GAP_IDS: dict[str, frozenset[str]] = {
    "G1": frozenset(
        [
            "pl-na-01",
            "pl-na-02",
            "pl-na-03",
            "pl-na-04",
            "pl-na-05",
            "pl-na-06",
            "pl-na-07",
            "pl-na-08",
            "pl-na-09",
            "pl-na-10",
            "de-na-01",
            "de-na-02",
            "de-na-03",
            "de-na-04",
            "de-na-05",
            "de-na-06",
            "de-na-07",
            "de-na-08",
            "de-na-09",
            "de-na-10",
            "fr-na-01",
            "fr-na-02",
            "fr-na-03",
            "fr-na-04",
            "fr-na-05",
            "fr-na-06",
            "fr-na-07",
            "fr-na-08",
            "fr-na-09",
            "fr-na-10",
            "pt-na-01",
            "pt-na-03",
            "pt-na-04",
            "pt-na-05",
            "pt-na-06",
            "pt-na-07",
            "pt-na-08",
            "pt-na-09",
            "pt-na-10",
            "ca-na-02",
            "ca-na-03",
            "ca-na-10",
            "it-na-01",
            "it-na-02",
            "it-na-03",
            "it-na-04",
            "it-na-05",
            "it-na-06",
            "it-na-07",
            "it-na-09",
            "it-na-10",
        ]
    ),
    "G2": frozenset(["pl-na-14", "de-na-14", "de-na-15", "fr-na-14", "ca-na-14", "it-na-14"]),
    "G3": frozenset(
        [
            "pl-na-16",
            "pl-na-17",
            "pl-na-18",
            "pl-na-19",
            "pl-na-20",
            "de-na-16",
            "de-na-17",
            "de-na-18",
            "de-na-19",
            "de-na-20",
            "fr-na-17",
            "fr-na-18",
            "fr-na-19",
            "fr-na-20",
            "pt-na-17",
            "pt-na-18",
            "pt-na-19",
            "pt-na-20",
            "ca-na-17",
            "ca-na-18",
            "ca-na-19",
            "ca-na-20",
            "it-na-17",
            "it-na-18",
            "it-na-19",
            "it-na-20",
        ]
    ),
    "G4": frozenset(
        [
            "pl-na-21",
            "pl-na-22",
            "pl-na-23",
            "pl-na-24",
            "pl-na-25",
            "pl-na-26",
            "pl-na-27",
            "pl-na-28",
            "de-na-21",
            "de-na-22",
            "de-na-23",
            "de-na-24",
            "de-na-25",
            "de-na-26",
            "de-na-27",
            "de-na-28",
            "fr-na-21",
            "fr-na-22",
            "fr-na-23",
            "fr-na-24",
            "fr-na-25",
            "fr-na-26",
            "fr-na-27",
            "fr-na-28",
            "pt-na-21",
            "pt-na-22",
            "pt-na-23",
            "pt-na-24",
            "pt-na-25",
            "pt-na-26",
            "pt-na-27",
            "pt-na-28",
            "ca-na-21",
            "ca-na-22",
            "ca-na-23",
            "ca-na-24",
            "ca-na-25",
            "ca-na-26",
            "ca-na-27",
            "ca-na-28",
            "it-na-21",
            "it-na-22",
            "it-na-23",
            "it-na-24",
            "it-na-25",
            "it-na-26",
            "it-na-27",
        ]
    ),
    "G5": frozenset(
        [
            "pl-na-29",
            "pl-na-30",
            "pl-na-31",
            "pl-na-32",
            "pl-na-33",
            "pl-na-34",
            "de-na-29",
            "de-na-30",
            "de-na-31",
            "de-na-32",
            "de-na-33",
            "de-na-34",
            "fr-na-30",
            "fr-na-31",
            "fr-na-32",
            "fr-na-33",
            "fr-na-34",
            "pt-na-29",
            "pt-na-30",
            "pt-na-31",
            "pt-na-32",
            "pt-na-33",
            "pt-na-34",
            "ca-na-30",
            "ca-na-31",
            "ca-na-32",
            "ca-na-33",
            "ca-na-34",
            "it-na-29",
            "it-na-30",
            "it-na-31",
            "it-na-32",
            "it-na-33",
            "it-na-34",
        ]
    ),
    "G6": frozenset(
        [
            "pl-na-35",
            "pl-na-36",
            "pl-na-37",
            "pl-na-38",
            "de-na-35",
            "de-na-36",
            "de-na-37",
            "de-na-38",
            "fr-na-35",
            "fr-na-37",
            "pt-na-35",
            "pt-na-36",
            "pt-na-37",
            "pt-na-38",
            "ca-na-35",
            "ca-na-36",
            "ca-na-37",
            "ca-na-38",
            "it-na-35",
            "it-na-36",
            "it-na-37",
            "it-na-38",
        ]
    ),
    "G7": frozenset(
        [
            "pl-na-39",
            "pl-na-40",
            "de-na-39",
            "de-na-40",
            "fr-na-39",
            "fr-na-40",
            "pt-na-39",
            "pt-na-40",
            "ca-na-39",
            "ca-na-40",
            "it-na-39",
            "it-na-40",
        ]
    ),
    "G8": frozenset(["ca-dr-05", "it-dr-06"]),
    "G9": frozenset(["pt-dr-06"]),
}

CASE_GAP_REASON: dict[str, str] = {
    cid: GAP_REASONS[gap] for gap, cids in KNOWN_GAP_IDS.items() for cid in cids
}


def _load_corpus() -> list[dict[str, Any]]:
    raw = CORPUS_FILE.read_bytes()
    assert len(raw) <= MAX_CORPUS_BYTES
    data = tomllib.loads(raw.decode("utf-8"))
    cases = data.get("case")
    assert isinstance(cases, list)
    return cases


CASES = _load_corpus()
NON_ACTION_CASES = [c for c in CASES if c.get("kind") == "non_action"]
DIRECT_CASES = [c for c in CASES if c.get("kind") == "direct"]


def _param(case: dict[str, Any]) -> Any:
    cid = case["id"]
    label = f"{cid}-{case['category']}"
    reason = CASE_GAP_REASON.get(cid)
    if reason is not None:
        return pytest.param(
            case,
            id=label,
            marks=pytest.mark.xfail(strict=True, reason=reason),
        )
    return pytest.param(case, id=label)


def test_corpus_schema_and_exact_counts() -> None:
    assert len(NON_ACTION_CASES) == EXPECTED_NON_ACTION_PER_LANG * len(EXPECTED_LANGS)
    assert len(DIRECT_CASES) == EXPECTED_DIRECT_PER_LANG * len(EXPECTED_LANGS)
    assert len(CASES) == len(NON_ACTION_CASES) + len(DIRECT_CASES)

    seen_ids: set[str] = set()
    seen_texts: set[str] = set()
    na_by_lang = Counter(c["lang"] for c in NON_ACTION_CASES)
    dr_by_lang = Counter(c["lang"] for c in DIRECT_CASES)

    assert set(na_by_lang) == EXPECTED_LANGS
    assert set(dr_by_lang) == EXPECTED_LANGS
    for lang in EXPECTED_LANGS:
        assert na_by_lang[lang] == EXPECTED_NON_ACTION_PER_LANG
        assert dr_by_lang[lang] == EXPECTED_DIRECT_PER_LANG

    for case in CASES:
        cid = case["id"]
        text = case["text"]
        assert cid not in seen_ids, f"duplicate id: {cid}"
        seen_ids.add(cid)
        assert text not in seen_texts, f"duplicate text: {text!r}"
        seen_texts.add(text)
        assert 1 <= len(text) <= MAX_PHRASE_CHARS
        assert "\x00" not in text
        if case["kind"] == "non_action":
            assert case["category"] in EXPECTED_NON_ACTION_CATEGORIES
            assert isinstance(case["expect_empty"], bool)
            assert isinstance(case["forbidden"], str) and case["forbidden"]
        else:
            assert case["kind"] == "direct"
            assert case["category"] in EXPECTED_DIRECT_CATEGORIES
            assert isinstance(case["kept"], str) and case["kept"]


def test_known_gap_ids_exist_in_corpus() -> None:
    corpus_ids = {c["id"] for c in CASES}
    for gap, cids in KNOWN_GAP_IDS.items():
        assert cids, f"empty gap set for {gap}"
        assert cids <= corpus_ids, f"unknown case ids in {gap}: {cids - corpus_ids}"


@pytest.mark.parametrize("case", [_param(c) for c in NON_ACTION_CASES])
def test_non_action_does_not_trigger(case: dict[str, Any]) -> None:
    result = request_part(case["text"])
    forbidden = case["forbidden"].casefold()
    if case["expect_empty"]:
        assert result == "", (
            f"[{case['id']}] ({case['lang']}/{case['category']}) "
            f"expected empty request_part, got {result!r} for {case['text']!r}"
        )
    assert forbidden not in result.casefold(), (
        f"[{case['id']}] ({case['lang']}/{case['category']}) "
        f"forbidden fragment {forbidden!r} leaked into {result!r}"
    )


@pytest.mark.parametrize("case", [_param(c) for c in DIRECT_CASES])
def test_direct_request_is_preserved(case: dict[str, Any]) -> None:
    result = request_part(case["text"])
    kept = case["kept"]
    assert kept in result, (
        f"[{case['id']}] ({case['lang']}/{case['category']}) "
        f"expected {kept!r} in {result!r} for {case['text']!r}"
    )


def test_empty_and_whitespace_inputs() -> None:
    for blank in ("", "   ", "\t\n  "):
        assert request_part(blank) == ""


def test_curly_apostrophe_normalization_and_idempotence() -> None:
    text = "Ouvre l\u2019application Lumen."
    first = request_part(text)
    assert "Ouvre" in first
    assert request_part(first) == first


def test_no_network_imports_in_test_module() -> None:
    forbidden_mods = {"socket", "urllib", "http", "httpx", "requests", "aiohttp"}
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] not in forbidden_mods
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert node.module.split(".")[0] not in forbidden_mods
