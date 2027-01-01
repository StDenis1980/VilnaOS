# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the general-question corpus and its report (D249).

bench/general_question_cases.toml holds 300 ordinary questions (100 uk, 100 en, 100 es)
that need no tool of this computer. tools/general_question_bench.py runs them through
gloxi.general_question, gloxi.toolpick (via FileTools.programs) and the older stems picker.

The assertions are strict: a question that needs no tool must not get a program function
picked for it, and a comparison of things in the world must be recognised by
general_question. The questions that fail today are marked xfail(strict=True) with the
exact reason, so a fix turns them into XPASS failures and a new regression fails loudly.
All names and places are public historical or geographical ones, or invented.
"""

from __future__ import annotations

import importlib.util
import io
import json
import os
import subprocess
import sys
import tomllib
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
BENCH = ROOT / "tools" / "general_question_bench.py"
CORPUS = ROOT / "bench" / "general_question_cases.toml"

_spec = importlib.util.spec_from_file_location("general_question_bench", BENCH)
assert _spec is not None and _spec.loader is not None
bench = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = bench
_spec.loader.exec_module(bench)

LANGUAGES = ("uk", "en", "es")
CATEGORIES = (
    "science",
    "history",
    "geography",
    "culture",
    "language",
    "creative",
    "practical_advice",
    "comparison",
    "tech_concept",
    "everyday_words",
)

# Questions that need no tool but for which the bm25 picker (gloxi.toolpick) offers a
# program function outside the starting set, while general_question does not withhold
# the functions. Measured on origin/main; see the delivery report.
KNOWN_FALSE_PICKS: dict[str, str] = {
    "uk-091": "atspi_read_window, atspi_describe",
    "en-091": (
        "atspi_read_window, atspi_describe, launcher_launch, mail_read_message, "
        "atspi_list_windows"
    ),
    "es-091": "weather_now, mail_read_message, launcher_launch, vpn_open_portal, atspi_read_window",
}

# Spanish comparisons that general_question.is_comparison does not recognise.
KNOWN_MISSED_COMPARISONS: dict[str, str] = {}


@pytest.fixture(scope="module")
def cases():
    return bench.read_corpus(CORPUS)


@pytest.fixture(scope="module")
def routers():
    return bench.Routers(ROOT)


@pytest.fixture(scope="module")
def results(cases, routers):
    return {r.case.id: r for r in (routers.evaluate(case) for case in cases)}


def _raw_cases() -> list[dict[str, str]]:
    return tomllib.loads(CORPUS.read_text(encoding="utf-8"))["case"]


# ------------------------------------------------------------------ corpus


def test_corpus_has_300_questions_100_per_language(cases):
    assert len(cases) == 300
    assert Counter(case.lang for case in cases) == {"uk": 100, "en": 100, "es": 100}


def test_corpus_has_ten_categories_of_ten_per_language(cases):
    counts = Counter((case.lang, case.category) for case in cases)
    assert set(case.category for case in cases) == set(CATEGORIES)
    for lang in LANGUAGES:
        for category in CATEGORIES:
            assert counts[(lang, category)] == 10, (lang, category)


def test_corpus_questions_are_parallel_triples(cases):
    groups: dict[str, list[str]] = {}
    for case in cases:
        groups.setdefault(case.parallel, []).append(case.lang)
    assert len(groups) == 100
    assert all(sorted(langs) == ["en", "es", "uk"] for langs in groups.values())


def test_corpus_ids_are_unique_and_texts_are_not_repeated(cases):
    assert len({case.id for case in cases}) == 300
    for lang in LANGUAGES:
        texts = [case.text.casefold() for case in cases if case.lang == lang]
        assert len(set(texts)) == 100


def test_corpus_has_the_spdx_header():
    assert CORPUS.read_text(encoding="utf-8").startswith(
        "# SPDX-License-Identifier: GPL-3.0-or-later"
    )
    assert BENCH.read_text(encoding="utf-8").splitlines()[1] == (
        "# SPDX-License-Identifier: GPL-3.0-or-later"
    )


def test_known_lists_name_only_corpus_ids(cases):
    ids = {case.id for case in cases}
    assert set(KNOWN_FALSE_PICKS) <= ids
    assert set(KNOWN_MISSED_COMPARISONS) <= ids
    assert all(cid.startswith("es-") for cid in KNOWN_MISSED_COMPARISONS)


# ------------------------------------------------------------------ behaviour


def _pick_params(cases_list):
    params = []
    for case in cases_list:
        marks = ()
        if case.id in KNOWN_FALSE_PICKS:
            marks = pytest.mark.xfail(
                strict=True,
                reason=(
                    "bm25 picker (toolpick) offers "
                    + KNOWN_FALSE_PICKS[case.id]
                    + " for a question that needs no tool"
                ),
            )
        params.append(pytest.param(case.id, marks=marks, id=case.id))
    return params


def pytest_generate_tests(metafunc):
    if "pick_id" in metafunc.fixturenames:
        cases_list = bench.read_corpus(CORPUS)
        metafunc.parametrize("pick_id", _pick_params(cases_list))
    if "comparison_id" in metafunc.fixturenames:
        ids = [
            case.id
            for case in bench.read_corpus(CORPUS)
            if case.category == "comparison"
        ]
        params = []
        for cid in ids:
            marks = ()
            if cid in KNOWN_MISSED_COMPARISONS:
                marks = pytest.mark.xfail(
                    strict=True,
                    reason="general_question misses this comparison: "
                    + KNOWN_MISSED_COMPARISONS[cid],
                )
            params.append(pytest.param(cid, marks=marks, id=cid))
        metafunc.parametrize("comparison_id", params)


def test_question_that_needs_no_tool_gets_none_picked(pick_id, results):
    result = results[pick_id]
    assert not result.false_pick, (
        f"{pick_id}: entered {result.entered['bm25']}, recipe {result.recipe}"
    )


def test_comparison_of_things_in_the_world_is_recognised(comparison_id, results):
    assert results[comparison_id].comparison


def test_known_false_picks_match_the_measured_functions(results):
    """The recorded reasons stay exact: same ids and same functions as measured."""
    measured = {
        cid: ", ".join(r.entered["bm25"]) for cid, r in results.items() if r.false_pick
    }
    assert measured == KNOWN_FALSE_PICKS


def test_no_recipe_claims_a_general_question(results):
    assert [cid for cid, r in results.items() if r.recipe] == []


def test_no_general_question_is_taken_for_live_data_or_a_calculation(results):
    assert [cid for cid, r in results.items() if r.live] == []
    assert [cid for cid, r in results.items() if r.calc_done or r.when_needed] == []


def test_recognised_comparisons_are_withheld_from_functions(results):
    for r in results.values():
        assert r.withheld == (r.comparison and not r.live)


def test_each_question_starts_from_the_same_fresh_set(routers, cases):
    first = routers.evaluate(cases[0])
    again = routers.evaluate(cases[0])
    assert first.offered == again.offered
    assert routers.initial["bm25"] == routers.initial["stems"]


def test_evaluation_matches_file_tools_programs(routers, cases, results):
    tools = routers._fresh("bm25")
    offered = [op.function for op in tools.programs(cases[10].text)]
    assert offered == results[cases[10].id].offered["bm25"]


# ------------------------------------------------------------------ corpus validation


def _write(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "corpus.toml"
    path.write_text(body, encoding="utf-8")
    return path


GOOD = '[[case]]\nid = "uk-001"\nlang = "uk"\ncategory = "science"\ntext = "Чому небо блакитне?"\n'


def test_small_valid_corpus_is_read(tmp_path):
    cases = bench.read_corpus(_write(tmp_path, GOOD))
    assert [case.id for case in cases] == ["uk-001"]


@pytest.mark.parametrize(
    "body",
    [
        "",
        "case = 3\n",
        GOOD + "extra = 1\n",
        GOOD.replace('lang = "uk"', 'lang = "pl"'),
        GOOD.replace('id = "uk-001"', 'id = "../x"'),
        GOOD.replace('text = "Чому небо блакитне?"', 'text = "   "'),
        GOOD.replace('text = "Чому небо блакитне?"', "text = 5"),
        GOOD.replace('category = "science"', 'category = "Bad Category"'),
        GOOD + "\n" + GOOD,
        GOOD + 'note = "x"\n',
        GOOD.replace("Чому", "Чому\\u0007"),
        GOOD.replace("блакитне", "блакитне" + "\u0301" * 0 + "и\u0306"),
        "[[case]\n",
    ],
)
def test_invalid_corpus_is_rejected(tmp_path, body):
    with pytest.raises(bench.CorpusError):
        bench.read_corpus(_write(tmp_path, body))


def test_too_long_text_is_rejected(tmp_path):
    body = GOOD.replace("Чому небо блакитне?", "а" * (bench.MAX_TEXT_CHARS + 1))
    with pytest.raises(bench.CorpusError):
        bench.read_corpus(_write(tmp_path, body))


def test_too_large_file_is_rejected(tmp_path):
    path = tmp_path / "big.toml"
    path.write_bytes(b"#" * (bench.MAX_FILE_BYTES + 1))
    with pytest.raises(bench.CorpusError):
        bench.read_corpus(path)


def test_directory_and_missing_file_are_rejected(tmp_path):
    with pytest.raises(bench.CorpusError):
        bench.read_corpus(tmp_path)
    with pytest.raises(bench.CorpusError):
        bench.read_corpus(tmp_path / "missing.toml")


def test_too_many_cases_are_rejected(tmp_path):
    rows = [
        f'[[case]]\nid = "c{n}"\nlang = "en"\ncategory = "science"\ntext = "Why?"\n'
        for n in range(bench.MAX_CASES + 1)
    ]
    with pytest.raises(bench.CorpusError):
        bench.read_corpus(_write(tmp_path, "\n".join(rows)))


# ------------------------------------------------------------------ CLI


def run_cli(
    *args: str, env_flag: str | None = None
) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env.pop(bench.ENV_FLAG, None)
    if env_flag is not None:
        env[bench.ENV_FLAG] = env_flag
    return subprocess.run(
        [sys.executable, str(BENCH), *args],
        capture_output=True,
        text=True,
        env=env,
        cwd=ROOT,
        timeout=300,
        check=False,
    )


def test_cli_is_off_by_default():
    done = run_cli()
    assert done.returncode == 2
    assert bench.ENV_FLAG in done.stderr


def test_cli_validate_only_with_flag_in_environment():
    done = run_cli("--validate-only", env_flag="1")
    assert done.returncode == 0
    assert done.stdout.strip() == "300 cases: uk 100, en 100, es 100"


def test_cli_json_report():
    done = run_cli("--enable", "--format", "json")
    assert done.returncode == 0
    data = json.loads(done.stdout)
    assert data["total"]["questions"] == 300
    assert data["total"]["false_tool_pick"] == len(KNOWN_FALSE_PICKS)
    assert set(data["by_language"]) == set(LANGUAGES)


def test_cli_markdown_report_for_one_language():
    done = run_cli("--enable", "--lang", "es")
    assert done.returncode == 0
    assert "| es | 100 |" in done.stdout
    assert "| uk | 0 |" in done.stdout  # the table lists every language, with zero rows
    assert "es-073" in done.stdout


def test_cli_threshold_exit_codes():
    assert run_cli("--enable", "--max-false-picks", "0").returncode == 1
    assert run_cli("--enable", "--max-false-picks", "1000").returncode == 0
    assert run_cli("--enable", "--max-false-picks", "-1").returncode == 2


def test_cli_bad_arguments_and_bad_corpus(tmp_path):
    assert run_cli("--enable", "--format", "xml").returncode == 2
    assert (
        run_cli("--enable", "--corpus", str(tmp_path / "missing.toml")).returncode == 2
    )
    bad = _write(tmp_path, GOOD.replace('lang = "uk"', 'lang = "de"'))
    assert run_cli("--enable", "--corpus", str(bad)).returncode == 2
    assert run_cli("--enable", "--repo-root", str(tmp_path)).returncode == 2


def test_main_writes_to_given_stream():
    out = io.StringIO()
    assert bench.main(["--enable", "--validate-only"], stdout=out) == 0
    assert "300 cases" in out.getvalue()


def test_unknown_language_filter_gives_no_cases_is_not_an_error_for_validate(tmp_path):
    only_uk = _write(tmp_path, GOOD)
    done = run_cli("--enable", "--corpus", str(only_uk), "--lang", "es")
    assert done.returncode == 2
