# SPDX-License-Identifier: GPL-3.0-or-later
"""False-trigger corpus (10 languages) and phrase-matching tests for gloxi.voice.wake (D207)."""

from __future__ import annotations

import tomllib
from collections import Counter
from pathlib import Path

import pytest

from gloxi.voice.wake import GREETINGS, NAMES, _is_name, _plain, match

LANGUAGES = ("uk", "en", "es", "pl", "de", "fr", "it", "ro", "cs", "lt")
KINDS = ("similar_word", "greeting_other", "everyday", "mid_sentence", "punctuation_case")

CORPUS_FILE = Path(__file__).parent / "data" / "wake_false_triggers.toml"
CASES: list[dict[str, str]] = tomllib.loads(CORPUS_FILE.read_text(encoding="utf-8"))["case"]

# Real false positives in current wake.match() (finding W1: SequenceMatcher >= 0.86 on 5-7 char
# NAMES accepts real dictionary words missing the leading g/г, core ks/x cluster, or final vowel,
# compounded by W2 allowing multi-word phrases without a greeting).
KNOWN_W1_FALSE_POSITIVES = frozenset(
    {
        "Глоки зберігаються у тирі під замком.",
        "Глоси на полях старого рукопису.",
        "Глосі бракує точного пояснення.",
        "Glocks are listed in the historical catalogue.",
        "Hey, Glocks are not allowed in the park.",
        "Glosy na marginesie starej księgi.",
        "Glosy k novému zákonu vyšly v tisku.",
    }
)


def _corpus_params() -> list:
    params = []
    for idx, case in enumerate(CASES):
        case_id = f"{case['lang']}-{case['kind']}-{idx:03d}"
        marks = []
        if case["text"] in KNOWN_W1_FALSE_POSITIVES:
            marks.append(
                pytest.mark.xfail(
                    strict=True,
                    reason=(
                        "W1: _is_name() matches real near-miss word via SequenceMatcher >= 0.86"
                    ),
                )
            )
        params.append(pytest.param(case["text"], id=case_id, marks=marks))
    return params


# -- corpus structure and hygiene ------------------------------------------------------------


def test_corpus_covers_all_ten_languages_and_all_kinds():
    per_lang = Counter(c["lang"] for c in CASES)
    assert set(per_lang) == set(LANGUAGES)
    for lang in LANGUAGES:
        mine = [c for c in CASES if c["lang"] == lang]
        assert len(mine) >= 20, f"{lang}: expected at least 20 cases, got {len(mine)}"
        seen_kinds = {c["kind"] for c in mine}
        assert seen_kinds == set(KINDS), f"{lang}: missing kinds {set(KINDS) - seen_kinds}"


def test_corpus_schema_and_uniqueness():
    seen_texts: set[str] = set()
    for case in CASES:
        assert set(case) == {"lang", "kind", "text"}, case
        assert case["lang"] in LANGUAGES, case
        assert case["kind"] in KINDS, case
        text = case["text"]
        assert isinstance(text, str) and text.strip(), case
        assert text not in seen_texts, f"duplicate corpus entry: {text!r}"
        seen_texts.add(text)


# -- false triggers across 10 languages ------------------------------------------------------


@pytest.mark.parametrize("text", _corpus_params())
def test_false_trigger_corpus_does_not_wake(text: str):
    assert match(text) is None, f"false wake on {text!r}"


# -- true positives across 10 languages ------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Gloxi", ""),
        ("Gloxi.", ""),
        ("Gloxi!", ""),
        ("Глокси", ""),
        ("Глоксі.", ""),
        ("Hey Gloxi", ""),
        ("HEY, GLOXI!", ""),
        ("Hey Gloxi, what is the weather?", "what is the weather?"),
        ("Гей, Глокси!", ""),
        ("Гей, Глокси, яка сьогодні погода?", "яка сьогодні погода?"),
        ("Привіт, Глоксі, відкрий налаштування", "відкрий налаштування"),
        ("Геї, глокси!", ""),
        ("Hola Gloxi, ¿qué hora es?", "¿qué hora es?"),
        ("¡Hola, Gloxi!", ""),
        ("Hej Gloxi, otwórz kalendarz", "otwórz kalendarz"),
        ("Hallo Gloxi, wie spät ist es?", "wie spät ist es?"),
        ("Salut Gloxi, ouvre la météo", "ouvre la météo"),
        ("Ciao Gloxi, imposta un timer", "imposta un timer"),
        ("Salut, Gloxi, cât este ceasul?", "cât este ceasul?"),
        ("Ahoj Gloxi, jaké je počasí?", "jaké je počasí?"),
        ("Labas Gloxi, koks šiandien oras?", "koks šiandien oras?"),
        ("Sveiki, Gloxi, atidaryk kalendorių", "atidaryk kalendorių"),
        ("  Hey — Gloxi: check mail  ", "check mail"),
        ("Гей-гей, Глокси, постав таймер", "постав таймер"),
        ("Héy Gloxi", ""),
    ],
)
def test_true_wake_phrases_match_across_languages(text: str, expected: str):
    assert match(text) == expected


# -- documented contract and edge cases (W2, W3, W4) -----------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "Gloxi is a local voice assistant.",
        "Глокси працює лише локально.",
        "Gloxi nie wysyła nagrań do chmury.",
        "Gloxi funktioniert ohne Internet.",
    ],
)
@pytest.mark.xfail(
    strict=True,
    reason="W2: match() does not enforce single-word rule when greeting is omitted",
)
def test_name_without_greeting_only_matches_standalone(text: str):
    # Per wake.match docstring: "The greeting may be left out only if the name stands alone".
    assert match(text) is None


@pytest.mark.parametrize(
    "text",
    [
        "Gloxi?",
        "Hey Gloxi?",
        "Hey Gloxi…",
        'Hey, "Gloxi"',
        "«Gloxi»",
    ],
)
@pytest.mark.xfail(
    strict=True,
    reason="W3: trailing question mark, ellipsis or quotes leak into returned tail",
)
def test_trailing_punctuation_on_bare_call_returns_empty_tail(text: str):
    assert match(text) == ""


@pytest.mark.parametrize(
    "text",
    [
        "He\u0301y Gloxi",
        "Glox\u0069\u0301",
        "G\u0301loxi",
        "Гей, Глокс\u0456\u0308!",
    ],
)
@pytest.mark.xfail(
    strict=True,
    reason="W4: NFD combining marks split spans or leak into the returned command tail",
)
def test_nfd_combining_marks_match_cleanly(text: str):
    assert match(text) == ""


# -- unicode, homoglyphs, empty and hostile inputs -------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "",
        "   ",
        "\n\t\r",
        "...",
        "?!.,—–-",
        "🎙️🔊",
        "Hey",
        "Гей!",
        "Hey, hey Gloxi",
        "Oh hey Gloxi",
        "Please tell Gloxi hello",
        "Hey Gl\u043exi",  # Cyrillic 'о' inside Latin Gloxi
        "Гей Глoкси",  # Latin 'o' inside Cyrillic Глокси
        "Hey Glo\u200bxi",  # zero-width space inside name
        "Hey, 'Gloxi'",
        "Hey, -Gloxi-",
        "\x00\x01\x02",
        "Well, Gloxi, what now?",
    ],
)
def test_non_matching_edge_and_homoglyph_inputs(text: str):
    assert match(text) is None


def test_huge_non_matching_inputs_do_not_crash():
    assert match("hello " * 50_000) is None
    assert match("a" * 100_000) is None
    assert match(" ".join(["glock"] * 10_000)) is None


def test_plain_preserves_ukrainian_short_i_and_strips_accents():
    assert _plain("Гей, Геї!") == ["гей", "геі"]
    assert _plain("Héy, Glóxí!") == ["hey", "gloxi"]
    assert _plain("   ...   ") == []


def test_is_name_boundaries():
    for canonical in NAMES:
        assert _is_name(canonical), canonical
    for rejected in ("", "a", "glock", "glossy", "galaxy", "gloxinia", "глобус", "голос"):
        assert not _is_name(rejected), rejected
    assert "hey" in GREETINGS and "гей" in GREETINGS
