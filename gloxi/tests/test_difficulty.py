# SPDX-License-Identifier: GPL-3.0-or-later
"""Local-or-suggest-cloud heuristic (D100). Nothing here talks to a cloud."""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

import pytest

from gloxi.difficulty import (
    ATTACHED_CHARS,
    COMPLEX_MIN_CHARS,
    DEFAULT_ENABLED,
    DEFAULT_LONG_CHARS,
    LANGUAGES,
    MIN_REQUESTS,
    REASON_CLOUD_OFF,
    REASON_CODE,
    REASON_COMPLEX_TASK,
    REASON_LONG,
    REASON_LONG_TRANSLATE,
    REASON_MANY_REQUESTS,
    REASON_SIMPLE,
    REASONS,
    Case,
    assess,
    evaluate_cases,
    format_report,
    load_cases,
    main,
    suggestion_for,
)

# Fictional only.
SHORT = "Hi! How are you today?"
ESSAY_EN = (
    "Write a detailed essay about the role of public libraries in small towns, "
    "with everyday examples and a short conclusion."
)
LIBRARY = (
    "On Saturday morning the Blue Oak Library in Zeleniv opened its windows to "
    "a warm wind. Marta placed a stack of picture books on the low table and "
    "waited for Andrius, who had promised to help with the children's reading "
    "hour. He arrived with a notebook of river birds and a paper boat folded "
    "from a used ticket. Three children sat on the rug, a kettle hummed in the "
    "staff room, and the clock above the desk moved slowly toward eleven. Marta "
    "asked everyone to listen to one short story before they made paper boats "
    "of their own."
)

# One clear "write an essay" (or the language's own word) in each of the 15 languages.
ESSAY_STEM_CASES = (
    ("uk", "Напиши розгорнуте есе про роль бібліотек у малих містечках."),
    ("en", "Write a detailed essay about public libraries in small towns."),
    ("es", "Escribe un ensayo detallado sobre las bibliotecas públicas."),
    ("pl", "Napisz szczegółowy esej o bibliotekach publicznych."),
    ("de", "Schreibe einen ausführlichen Aufsatz über öffentliche Bibliotheken."),
    ("fr", "Rédige un essai détaillé sur les bibliothèques publiques."),
    ("it", "Scrivi un saggio dettagliato sulle biblioteche pubbliche."),
    ("ro", "Scrie un eseu detaliat despre bibliotecile publice."),
    ("cs", "Napiš podrobnou esej o veřejných knihovnách."),
    ("lt", "Parašyk išsamų rašinį apie viešąsias bibliotekas."),
    ("ca", "Escriu un assaig detallat sobre les biblioteques públiques."),
    ("ca@valencia", "Escriu un assaig detallat sobre les biblioteques públiques."),
    ("gl", "Escribe un ensaio detallado sobre as bibliotecas públicas."),
    ("eu", "Idatzi saiakera xehatu bat liburutegi publikoei buruz."),
    ("pt", "Escreve um ensaio detalhado sobre as bibliotecas públicas."),
)

SOURCE = Path(__file__).resolve().parents[1] / "src" / "gloxi" / "difficulty.py"


def test_feature_is_off_by_default():
    assert DEFAULT_ENABLED is False
    assert suggestion_for(ESSAY_EN, cloud_allowed=True) is None
    assert suggestion_for(ESSAY_EN, cloud_allowed=True, enabled=False) is None


def test_cloud_off_never_suggests_even_for_hard_text():
    long_code = "```\n" + "def f(x):\n    return x\n" * 40 + "```"
    hard = (
        "Write a detailed essay and also analyse this:\n"
        + LIBRARY
        + "\n1. One\n2. Two\n3. Three\n"
        + long_code
        + ("x" * (DEFAULT_LONG_CHARS + 10))
    )
    found = assess(hard, cloud_allowed=False)
    assert found.verdict == "local"
    assert found.reason == REASON_CLOUD_OFF
    assert found.suggestion is None
    assert suggestion_for(hard, cloud_allowed=False, enabled=True) is None


def test_empty_and_whitespace_are_local():
    for text in ("", "   ", "\n\t"):
        found = assess(text, cloud_allowed=True)
        assert found.verdict == "local"
        assert found.reason == REASON_SIMPLE


def test_short_simple_is_local():
    found = assess(SHORT, cloud_allowed=True)
    assert found.verdict == "local"
    assert found.reason == REASON_SIMPLE
    assert suggestion_for(SHORT, cloud_allowed=True, enabled=True) is None


def test_length_threshold():
    short = "a" * DEFAULT_LONG_CHARS
    long = "a" * (DEFAULT_LONG_CHARS + 1)
    assert assess(short, cloud_allowed=True).verdict == "local"
    found = assess(long, cloud_allowed=True)
    assert found.verdict == "suggest_cloud"
    assert found.reason == REASON_LONG
    assert found.suggestion == "suggest_cloud"
    custom = assess("bbbbbb", cloud_allowed=True, long_message_chars=5)
    assert custom.verdict == "suggest_cloud"
    assert custom.reason == REASON_LONG


def test_short_translate_request_stays_local():
    found = assess("Please translate 'good morning' into Lithuanian.", cloud_allowed=True)
    assert found.verdict == "local"


def test_how_do_you_say_stays_local():
    found = assess('How do you say "thank you" in Basque? One word.', cloud_allowed=True)
    assert found.verdict == "local"


def test_long_text_to_translate():
    assert len(LIBRARY) >= ATTACHED_CHARS
    text = "Please translate the following text into Ukrainian:\n\n" + LIBRARY
    found = assess(text, cloud_allowed=True)
    assert found.verdict == "suggest_cloud"
    assert found.reason == REASON_LONG_TRANSLATE


def test_long_quoted_text_to_summarise():
    quoted = 'Please summarise this:\n"' + LIBRARY + '"'
    found = assess(quoted, cloud_allowed=True)
    assert found.verdict == "suggest_cloud"
    assert found.reason == REASON_LONG_TRANSLATE


def test_german_split_verb_zusammenfassen():
    text = "Fasse den folgenden Text kurz zusammen:\n\n" + LIBRARY
    found = assess(text, cloud_allowed=True)
    assert found.verdict == "suggest_cloud"
    assert found.reason == REASON_LONG_TRANSLATE


def test_code_fence_suggests_cloud():
    block = "```python\n" + "def demo(n):\n    return n * 2\n" * 20 + "```"
    assert len(block) >= 300
    found = assess("What does this do?\n" + block, cloud_allowed=True)
    assert found.verdict == "suggest_cloud"
    assert found.reason == REASON_CODE


def test_many_code_lines_without_fence():
    body = "\n".join(f"def item_{n}(x):" for n in range(10))
    found = assess("Please explain:\n" + body, cloud_allowed=True)
    assert found.verdict == "suggest_cloud"
    assert found.reason == REASON_CODE


def test_short_inline_code_stays_local():
    found = assess("What does the function `len` do in Python?", cloud_allowed=True)
    assert found.verdict == "local"


def test_three_numbered_requests_suggest_cloud():
    text = "Please do this:\n1. Wash the cups.\n2. Water the plants.\n3. Open the window."
    found = assess(text, cloud_allowed=True)
    assert found.verdict == "suggest_cloud"
    assert found.reason == REASON_MANY_REQUESTS
    two = "Please do this:\n1. Wash the cups.\n2. Water the plants."
    assert assess(two, cloud_allowed=True).verdict == "local"
    assert MIN_REQUESTS == 3


def test_essay_is_a_complex_task():
    found = assess(ESSAY_EN, cloud_allowed=True)
    assert found.verdict == "suggest_cloud"
    assert found.reason == REASON_COMPLEX_TASK


@pytest.mark.parametrize(("lang", "text"), ESSAY_STEM_CASES)
def test_essay_stems_in_all_languages(lang, text):
    found = assess(text, cloud_allowed=True)
    assert found.verdict == "suggest_cloud", lang
    assert found.reason == REASON_COMPLEX_TASK


def test_analyse_and_compare_need_some_substance():
    short = "Compare 3 and 5."
    assert len(short) < COMPLEX_MIN_CHARS
    assert assess(short, cloud_allowed=True).verdict == "local"
    long = (
        "Analyse and compare cycling and public transport for daily trips in a "
        "medium-sized city: cost, travel time, comfort in the rain and the effect "
        "on health. Give a detailed answer."
    )
    found = assess(long, cloud_allowed=True)
    assert found.verdict == "suggest_cloud"
    assert found.reason == REASON_COMPLEX_TASK


def test_plan_for_phrase():
    text = "Write a plan for the next two weeks of the river festival in Zeleniv."
    found = assess(text, cloud_allowed=True)
    assert found.verdict == "suggest_cloud"
    assert found.reason == REASON_COMPLEX_TASK
    assert assess("What's the plan tonight?", cloud_allowed=True).verdict == "local"


def test_suggestion_only_when_enabled_and_local():
    assert suggestion_for(ESSAY_EN, cloud_allowed=True, enabled=True) is not None
    assert suggestion_for(ESSAY_EN, cloud_allowed=True, enabled=True, target="cloud") is None
    assert suggestion_for(ESSAY_EN, cloud_allowed=False, enabled=True) is None
    assert suggestion_for(SHORT, cloud_allowed=True, enabled=True) is None


def test_reasons_are_gettext_keys():
    # N_ returns the English source string; these must stay stable for catalogues.
    assert REASON_CLOUD_OFF == "cloud is off"
    assert REASON_SIMPLE == "simple message"
    assert set(REASONS) == {
        REASON_CLOUD_OFF,
        REASON_SIMPLE,
        REASON_LONG,
        REASON_MANY_REQUESTS,
        REASON_CODE,
        REASON_LONG_TRANSLATE,
        REASON_COMPLEX_TASK,
    }


def test_all_labelled_cases_are_correct():
    cases = load_cases()
    assert len(cases) == 150
    langs = {c.lang for c in cases}
    assert langs == set(LANGUAGES)
    for lang in LANGUAGES:
        rows = [c for c in cases if c.lang == lang]
        assert len(rows) == 10, lang
        assert sum(1 for c in rows if c.kind == "simple") == 5
        assert sum(1 for c in rows if c.kind == "complex") == 5
    ids = [c.id for c in cases]
    assert len(ids) == len(set(ids))
    report = evaluate_cases(cases)
    assert report.total == 150
    assert report.simple == 75
    assert report.false_cloud_on_simple == 0
    assert report.false_cloud_rate == 0.0
    assert report.correct == 150
    assert report.accuracy == 1.0
    assert report.missed == ()


def test_format_report_and_cli_on_the_builtin_set(capsys):
    report = evaluate_cases()
    text = format_report(report)
    assert "150" in text
    assert "100.0%" in text
    assert "false suggest_cloud on simple: 0/75" in text
    assert main([]) == 0
    out = capsys.readouterr().out
    assert "accuracy: 150/150" in out


def test_cli_assesses_one_message_and_does_not_send(capsys):
    assert main(["--assess", ESSAY_EN]) == 0
    off = capsys.readouterr().out
    assert off.startswith("local\tcloud is off")
    assert main(["--assess", ESSAY_EN, "--cloud-allowed"]) == 0
    on = capsys.readouterr().out
    assert on.startswith("suggest_cloud\t")
    assert main(["--long-message-chars", "0"]) == 2


def test_cli_rejects_a_broken_cases_file(tmp_path, capsys):
    path = tmp_path / "bad.toml"
    path.write_text("no_cases = true\n", encoding="utf-8")
    assert main(["--cases", str(path)]) == 2
    assert "no [[case]]" in capsys.readouterr().err


def test_load_cases_rejects_unknown_language(tmp_path):
    path = tmp_path / "cases.toml"
    path.write_text(
        "[[case]]\nid = 'x'\nlang = 'zz'\nexpect = 'local'\nkind = 'simple'\ntext = 'Hi'\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="unknown lang"):
        load_cases(path)


def test_kind_must_match_expect(tmp_path):
    path = tmp_path / "cases.toml"
    path.write_text(
        "[[case]]\nid = 'x'\nlang = 'en'\nexpect = 'local'\nkind = 'complex'\ntext = 'Hi'\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="does not match"):
        load_cases(path)


def test_assess_rejects_non_text_and_bad_threshold():
    with pytest.raises(TypeError):
        assess(None, cloud_allowed=True)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        assess(b"hello", cloud_allowed=True)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        assess("hi", cloud_allowed=True, long_message_chars=0)


def test_huge_input_finishes_and_suggests_for_length():
    # One megabyte of padding after a short greeting: scanned only at the start,
    # classified by length, not copied into extra huge strings for stems.
    huge = "Hello there. " + ("n" * 1_000_000)
    found = assess(huge, cloud_allowed=True)
    assert found.verdict == "suggest_cloud"
    assert found.reason == REASON_LONG
    # The same paste with the cloud off stays local.
    assert assess(huge, cloud_allowed=False).verdict == "local"


def test_bidi_and_nul_do_not_crash_or_force_a_suggestion():
    messy = SHORT + "\u202e" + "\x00" + "\u200b"
    found = assess(messy, cloud_allowed=True)
    assert found.verdict == "local"
    assert found.reason == REASON_SIMPLE


def test_module_has_no_network_client():
    source = SOURCE.read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module.split(".")[0])
    assert "httpx" not in imported
    assert "urllib" not in imported
    assert "requests" not in imported
    assert "socket" not in imported
    text = inspect.getsource(assess)
    assert "http" not in text.lower()
    assert "socket" not in text.lower()


def test_module_docstring_says_it_never_sends():
    from gloxi import difficulty

    assert "never sends" in (difficulty.__doc__ or "").lower()


def test_suggestion_for_uses_the_same_reasons():
    found = suggestion_for(ESSAY_EN, cloud_allowed=True, enabled=True)
    assert found is not None
    assert found.verdict == "suggest_cloud"
    assert found.reason == REASON_COMPLEX_TASK


def test_bare_essay_word_without_a_phrase():
    # The noun alone, no "write an essay" phrase, should still count.
    text = "An essay about daily work in the Blue Oak Library of Zeleniv, with sources."
    found = assess(text, cloud_allowed=True)
    assert found.verdict == "suggest_cloud"
    assert found.reason == REASON_COMPLEX_TASK


def test_evaluate_cases_reports_a_miss_and_a_false_suggestion():
    cases = (Case(id="x", lang="en", expect="local", kind="simple", text=ESSAY_EN),)
    report = evaluate_cases(cases)
    assert report.total == 1
    assert report.correct == 0
    assert report.accuracy == 0.0
    assert report.simple == 1
    assert report.false_cloud_on_simple == 1
    assert report.missed[0][0] == "x"
    assert report.missed[0][1] == "local"
    assert report.missed[0][2] == "suggest_cloud"
