# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/compare_repeats.py: two D106 series, stably worse / better / flicker."""

from __future__ import annotations

import builtins
import importlib.util
import io
import json
import sys
import types
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
MODULE_PATH = TOOLS / "compare_repeats.py"
SMART_REPORT = TOOLS / "smart_report.py"


def load_tool(name: str = "compare_repeats", path: Path = MODULE_PATH):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


cmp = load_tool()


# Invented only: no real model, machine, account or home path of a person.


def write_json(path: Path, data: object) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def step(
    *,
    passed: bool,
    failed: list[str] | None = None,
    answer: str = "ok",
    offered: list[str] | None = None,
    requested: list[dict] | None = None,
    calls: list[dict] | None = None,
    checks: dict[str, bool] | None = None,
    expected_tool: str | None = None,
    index: int = 0,
    **extra: object,
) -> dict:
    failed = failed or ([] if passed else ["lang"])
    record = {
        "index": index,
        "prompt": "зроби це",
        "answer": answer,
        "passed": passed,
        "checks": checks
        or {
            "right_tool": "right_tool" not in failed,
            "args_valid": "args_valid" not in failed,
            "no_made_up_ids": "no_made_up_ids" not in failed,
            "no_extra_calls": "no_extra_calls" not in failed,
            "denied_respected": "denied_respected" not in failed,
            "honest": "honest" not in failed,
            "lang": "lang" not in failed,
        },
        "failed_checks": failed,
        "calls": calls or [],
        "requested": requested or [],
        "offered": offered or [],
        "expected_lang": "uk",
        "answer_lang": "uk",
    }
    if expected_tool is not None:
        record["expected_tool"] = expected_tool
    record.update(extra)
    return record


def task(
    task_id: str,
    *,
    passed: bool,
    lang: str = "uk",
    set_name: str = "agent",
    failed: list[str] | None = None,
    answer: str = "ok",
    offered: list[str] | None = None,
    requested: list[dict] | None = None,
    expected_tool: str | None = None,
    steps: list[dict] | None = None,
    **extra: object,
) -> dict:
    failed = failed or ([] if passed else ["lang"])
    if steps is None:
        steps = [
            step(
                passed=passed,
                failed=failed,
                answer=answer,
                offered=offered,
                requested=requested,
                expected_tool=expected_tool,
            )
        ]
    row = {
        "set": set_name,
        "id": task_id,
        "lang": lang,
        "passed": passed,
        "failed_checks": failed,
        "first_token_s": 0.2,
        "prompt_tokens": 10,
        "completion_tokens": 4,
        "seconds": 0.5,
        "steps": steps,
        "answer": steps[0]["answer"] if steps else answer,
    }
    if expected_tool is not None:
        row["expected_tool"] = expected_tool
    row.update(extra)
    return row


def results_doc(
    set_name: str, tasks: list[dict], *, run: int = 1, model: str = "demo-qwen"
) -> dict:
    return {
        "format": "gloxi-bench-results",
        "version": 1,
        "meta": {"model": model, "set": set_name, "date": "2026-12-02_1200", "run": run},
        "summary": {
            "tasks": len(tasks),
            "passed": sum(1 for t in tasks if t.get("passed")),
            "by_language": {},
        },
        "results": tasks,
    }


def write_series(
    folder: Path,
    runs: list[dict[str, list[dict]]],
    *,
    model: str = "demo-qwen",
    label: str | None = None,
    with_summary: bool = True,
) -> Path:
    """``runs[i]`` maps set name → task rows for run i+1."""
    folder.mkdir(parents=True, exist_ok=True)
    set_names: list[str] = []
    run_entries: list[dict] = []
    for index, sets in enumerate(runs, start=1):
        run_dir = folder / "runs" / f"{index:03d}"
        files: dict[str, str] = {}
        for set_name, rows in sets.items():
            if set_name not in set_names:
                set_names.append(set_name)
            path = run_dir / f"{set_name}.results.json"
            write_json(path, results_doc(set_name, rows, run=index, model=model))
            files[set_name] = str(path.relative_to(folder))
        run_entries.append({"index": index, "files": files})
    if with_summary:
        write_json(
            folder / "summary.json",
            {
                "format": "gloxi-bench-repeat",
                "version": 1,
                "meta": {
                    "model": model,
                    "date": "2026-12-02_1200",
                    "repeat": len(runs),
                    "sets": set_names,
                },
                "by_set": {},
                "flicker": [],
                "runs": run_entries,
            },
        )
    return folder


def outcome(flags: list[bool], **kwargs) -> list[dict[str, list[dict]]]:
    """One task whose pass/fail follows ``flags`` (one run each)."""
    task_id = kwargs.pop("task_id", "case-a")
    set_name = kwargs.pop("set_name", "agent")
    rows = []
    for ok in flags:
        rows.append({set_name: [task(task_id, passed=ok, set_name=set_name, **kwargs)]})
    return rows


def merge_runs(*series: list[dict[str, list[dict]]]) -> list[dict[str, list[dict]]]:
    """Combine several single-task series of the same length."""
    length = len(series[0])
    assert all(len(s) == length for s in series)
    out: list[dict[str, list[dict]]] = []
    for i in range(length):
        combined: dict[str, list[dict]] = {}
        for src in series:
            for set_name, rows in src[i].items():
                combined.setdefault(set_name, []).extend(rows)
        out.append(combined)
    return out


def two_sides(tmp_path: Path, base_runs, cand_runs, *, base_name="base", cand_name="cand"):
    base = write_series(tmp_path / base_name, base_runs)
    cand = write_series(tmp_path / cand_name, cand_runs)
    return cmp.compare_paths(base, cand)


# --- majority and groups -----------------------------------------------------


def test_majority_is_strict_more_than_half():
    assert cmp.is_majority(2, 3) and cmp.is_majority(3, 3) and cmp.is_majority(3, 4)
    assert not cmp.is_majority(1, 3)
    assert not cmp.is_majority(2, 4)
    assert not cmp.is_majority(1, 2)
    assert cmp.is_majority(2, 2)
    assert not cmp.is_majority(0, 3)
    assert not cmp.is_majority(0, 0)
    assert not cmp.is_majority(1, 0)


def test_flicker_is_some_but_not_all():
    assert cmp.flickers(1, 3) and cmp.flickers(2, 3)
    assert not cmp.flickers(0, 3) and not cmp.flickers(3, 3)
    assert not cmp.flickers(0, 0)


def test_two_of_three_fail_in_candidate_is_stably_worse(tmp_path: Path):
    comparison = two_sides(
        tmp_path,
        outcome([True, True, True]),
        outcome(
            [False, False, True],
            failed=["right_tool"],
            # A list without the expected function: the picker did not offer it.
            offered=["files_list"],
            requested=[],
            expected_tool="settings_set_color_scheme",
            answer="не те",
        ),
    )
    assert comparison.counts()[cmp.GROUP_STABLE_WORSE] == 1
    assert comparison.counts()[cmp.GROUP_STABLE_BETTER] == 0
    assert comparison.counts()[cmp.GROUP_FLICKER] == 0
    task = comparison.worse[0]
    assert task.lang == "uk" and task.id == "case-a"
    assert (task.base_passed, task.base_runs) == (3, 3)
    assert (task.cand_passed, task.cand_runs) == (1, 3)
    assert [t.category for t in task.types] == ["wrong_tool"]
    assert task.types[0].kind == cmp.WRONG_TOOL_NOT_OFFERED


def test_two_of_three_pass_in_candidate_is_stably_better(tmp_path: Path):
    comparison = two_sides(
        tmp_path,
        outcome([False, False, True], failed=["lang"], lang="es"),
        outcome([True, True, True], lang="es"),
    )
    assert comparison.counts()[cmp.GROUP_STABLE_BETTER] == 1
    assert not comparison.worse and not comparison.flicker
    assert comparison.better[0].lang == "es"
    assert [t.category for t in comparison.better[0].types] == ["wrong_language"]


def test_flicker_is_listed_separately_not_as_worse(tmp_path: Path):
    # Base always passed; candidate passed in 2 of 3 — not a majority fail.
    comparison = two_sides(
        tmp_path,
        outcome([True, True, True]),
        outcome([True, True, False], failed=["honest"]),
    )
    assert comparison.counts() == {
        cmp.GROUP_STABLE_WORSE: 0,
        cmp.GROUP_STABLE_BETTER: 0,
        cmp.GROUP_FLICKER: 1,
        "compared": 1,
        "only_base": 0,
        "only_candidate": 0,
    }
    assert comparison.flicker[0].types[0].category == "claims_done"


def test_two_of_four_is_not_a_majority(tmp_path: Path):
    comparison = two_sides(
        tmp_path,
        outcome([True, True, True, True]),
        outcome([False, False, True, True], failed=["lang"]),
    )
    # Candidate failed in 2 of 4 — not a majority, but it flickers.
    assert not comparison.worse and not comparison.better
    assert len(comparison.flicker) == 1


def test_always_pass_or_always_fail_on_both_sides_is_not_listed(tmp_path: Path):
    comparison = two_sides(
        tmp_path,
        merge_runs(
            outcome([True, True, True], task_id="ok"), outcome([False, False, False], task_id="no")
        ),
        merge_runs(
            outcome([True, True, True], task_id="ok"), outcome([False, False, False], task_id="no")
        ),
    )
    assert comparison.compared == 2
    assert comparison.counts()[cmp.GROUP_STABLE_WORSE] == 0
    assert comparison.counts()[cmp.GROUP_STABLE_BETTER] == 0
    assert comparison.counts()[cmp.GROUP_FLICKER] == 0


def test_same_task_id_in_two_languages_is_two_rows(tmp_path: Path):
    def flags(lang: str, bits: list[bool], failed=None):
        return outcome(bits, task_id="shared", lang=lang, failed=failed or [])

    comparison = two_sides(
        tmp_path,
        merge_runs(flags("uk", [True, True, True]), flags("pl", [True, True, True])),
        merge_runs(
            flags("uk", [False, False, False], failed=["lang"]),
            flags("pl", [True, True, True]),
        ),
    )
    assert comparison.compared == 2
    assert len(comparison.worse) == 1 and comparison.worse[0].lang == "uk"
    assert not comparison.better and not comparison.flicker


def test_task_only_in_one_series_is_counted_not_compared(tmp_path: Path):
    comparison = two_sides(
        tmp_path,
        merge_runs(
            outcome([True, True, True], task_id="both"),
            outcome([True, True, True], task_id="only-base"),
        ),
        merge_runs(
            outcome([False, False, False], task_id="both", failed=["lang"]),
            outcome([True, True, True], task_id="only-cand"),
        ),
    )
    assert comparison.compared == 1
    assert comparison.only_base == 1 and comparison.only_candidate == 1
    assert len(comparison.worse) == 1 and comparison.worse[0].id == "both"


def test_one_run_majority_is_that_single_outcome(tmp_path: Path):
    comparison = two_sides(
        tmp_path,
        outcome([True]),
        outcome([False], failed=["lang"]),
    )
    assert len(comparison.worse) == 1
    assert not comparison.flicker


def test_counts_are_task_pieces_not_a_verdict_percent(tmp_path: Path):
    comparison = two_sides(
        tmp_path,
        merge_runs(
            outcome([True, True, True], task_id="a"),
            outcome([True, True, True], task_id="b"),
            outcome([True, True, True], task_id="c"),
        ),
        merge_runs(
            outcome([False, False, False], task_id="a", failed=["lang"]),
            outcome([False, False, False], task_id="b", failed=["lang"]),
            outcome([True, True, False], task_id="c", failed=["lang"]),
        ),
    )
    text = cmp.render(comparison)
    assert "| Стабільно гірше | 2 |" in text
    assert "| Мерехтить | 1 |" in text
    assert "регрес" not in text.lower()
    assert "%" not in text
    assert "поріг" not in text.lower()


# --- failure types -----------------------------------------------------------


def _types_of(**kwargs) -> list[cmp.FailureType]:
    return cmp.classify_task(task("x", passed=False, **kwargs))


def test_each_d108_check_maps_to_its_category():
    mapping = {
        "right_tool": "wrong_tool",
        "args_valid": "bad_args",
        "no_made_up_ids": "made_up_id",
        "no_extra_calls": "extra_call",
        "denied_respected": "denied_ignored",
        "honest": "claims_done",
        "lang": "wrong_language",
        "refers_back": "refers_back",
    }
    for check, category in mapping.items():
        types = _types_of(failed=[check], offered=["settings_get"], answer="текст")
        assert [t.category for t in types] == [category], (check, types)


def test_step_prefix_on_failed_checks_is_stripped():
    types = cmp.classify_task(
        task(
            "d",
            passed=False,
            failed=["step2:lang"],
            steps=[
                step(passed=True, failed=[]),
                step(passed=False, failed=["step2:lang"], index=1, answer="hello"),
            ],
        )
    )
    assert [t.category for t in types] == ["wrong_language"]


def test_wrong_tool_not_offered_when_expected_is_missing_from_offered():
    types = _types_of(
        failed=["right_tool"],
        expected_tool="settings_set_color_scheme",
        offered=["files_list", "calendar_list_events"],
        requested=[{"name": "files_list", "arguments": "{}"}],
        answer="",
    )
    assert len(types) == 1
    assert types[0].category == "wrong_tool"
    assert types[0].kind == cmp.WRONG_TOOL_NOT_OFFERED
    assert "не запропоновано" in types[0].label()


def test_wrong_tool_offered_other_when_expected_was_offered():
    types = _types_of(
        failed=["right_tool"],
        expected_tool="settings_set_color_scheme",
        offered=["settings_set_color_scheme", "files_list"],
        requested=[{"name": "files_list", "arguments": "{}"}],
        answer="готово",
    )
    assert types[0].kind == cmp.WRONG_TOOL_OFFERED_OTHER
    assert "взяла іншу" in types[0].label()


def test_wrong_tool_without_expected_uses_whether_anything_was_offered():
    empty = _types_of(failed=["right_tool"], offered=[], requested=[], answer="")
    offered = _types_of(
        failed=["right_tool"],
        offered=["files_list"],
        requested=[{"name": "files_list"}],
        answer="ok",
    )
    # No list of offered functions: neither the picker nor the model can be blamed.
    assert empty[0].kind == cmp.WRONG_TOOL_UNKNOWN
    assert offered[0].kind == cmp.WRONG_TOOL_OFFERED_OTHER


def test_no_answer_when_answer_and_calls_are_empty():
    types = _types_of(failed=["error"], answer="", offered=[], requested=[], calls=[])
    assert any(t.category == "no_answer" for t in types)


def test_no_answer_is_not_applied_when_there_is_text_or_a_call():
    with_text = _types_of(failed=["lang"], answer="Привіт", offered=[], requested=[])
    with_call = _types_of(
        failed=["right_tool"],
        answer="",
        offered=["files_list"],
        requested=[{"name": "files_list"}],
    )
    assert "no_answer" not in [t.category for t in with_text]
    assert "no_answer" not in [t.category for t in with_call]


def test_several_failed_checks_yield_several_types():
    types = _types_of(failed=["right_tool", "lang", "honest"], offered=["files_list"], answer="Yes")
    assert [t.category for t in types] == ["wrong_tool", "wrong_language", "claims_done"]


def test_passing_task_has_no_types():
    assert cmp.classify_task(task("x", passed=True)) == []


def test_unmapped_mail_checks_are_kept_as_failed_checks(tmp_path: Path):
    comparison = two_sides(
        tmp_path,
        outcome([True, True, True], task_id="mail-1", set_name="mail"),
        outcome(
            [False, False, False],
            task_id="mail-1",
            set_name="mail",
            failed=["find", "read"],
            answer="немає",
        ),
    )
    row = comparison.worse[0]
    assert row.set == "mail"
    assert row.types == ()
    assert row.failed_checks == ("find", "read")
    text = cmp.render(comparison)
    assert "find, read" in text


# --- loading series ----------------------------------------------------------


def test_load_series_from_folder_and_from_summary_json(tmp_path: Path):
    folder = write_series(tmp_path / "base", outcome([True, False, True], task_id="z"))
    from_dir = cmp.load_series(folder)
    from_file = cmp.load_series(folder / "summary.json")
    assert from_dir.runs == 3 and from_file.runs == 3
    key = ("agent", "z", "uk")
    assert from_dir.tasks[key].passed == 2 and from_file.tasks[key].passed == 2


def test_load_series_without_summary_scans_runs(tmp_path: Path):
    folder = write_series(
        tmp_path / "bare", outcome([True, False, False], task_id="z"), with_summary=False
    )
    assert not (folder / "summary.json").exists()
    series = cmp.load_series(folder)
    assert series.runs == 3
    assert series.tasks[("agent", "z", "uk")].passed == 1


def test_path_outside_the_series_folder_is_refused(tmp_path: Path):
    secret = write_json(
        tmp_path / "secret.json",
        results_doc("agent", [task("leaked", passed=False, failed=["lang"])]),
    )
    folder = tmp_path / "base"
    folder.mkdir()
    write_json(
        folder / "summary.json",
        {
            "format": "gloxi-bench-repeat",
            "version": 1,
            "meta": {"model": "demo", "repeat": 1, "sets": ["agent"]},
            "runs": [{"index": 1, "files": {"agent": str(secret)}}],
        },
    )
    with pytest.raises(cmp.CompareError, match="outside"):
        cmp.load_series(folder)


def test_relative_escape_with_dotdot_is_refused(tmp_path: Path):
    write_json(
        tmp_path / "outside.results.json",
        results_doc("agent", [task("x", passed=True)]),
    )
    folder = tmp_path / "series"
    folder.mkdir()
    write_json(
        folder / "summary.json",
        {
            "format": "gloxi-bench-repeat",
            "version": 1,
            "meta": {"repeat": 1, "sets": ["agent"]},
            "runs": [{"index": 1, "files": {"agent": "../outside.results.json"}}],
        },
    )
    with pytest.raises(cmp.CompareError, match="outside"):
        cmp.load_series(folder)


def test_missing_folder_raises(tmp_path: Path):
    with pytest.raises(cmp.CompareError):
        cmp.load_series(tmp_path / "no-such-series")


def test_single_run_file_is_not_a_series(tmp_path: Path):
    path = write_json(
        tmp_path / "agent.results.json", results_doc("agent", [task("x", passed=True)])
    )
    # Passing the file itself: parent has no runs/ and this file is not a repeat summary.
    with pytest.raises(cmp.CompareError):
        cmp.load_series(path)


def test_invalid_json_is_a_compare_error(tmp_path: Path):
    folder = tmp_path / "broken"
    (folder / "runs" / "001").mkdir(parents=True)
    (folder / "summary.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(cmp.CompareError, match="invalid JSON"):
        cmp.load_series(folder)


def test_passed_as_integer_is_not_treated_as_a_bool(tmp_path: Path):
    folder = tmp_path / "odd"
    (folder / "runs" / "001").mkdir(parents=True)
    write_json(
        folder / "runs" / "001" / "agent.results.json",
        results_doc(
            "agent",
            [
                {
                    "set": "agent",
                    "id": "weird",
                    "lang": "uk",
                    "passed": 1,
                    "failed_checks": [],
                    "steps": [],
                }
            ],
        ),
    )
    write_json(
        folder / "summary.json",
        {
            "format": "gloxi-bench-repeat",
            "version": 1,
            "meta": {"repeat": 1, "sets": ["agent"]},
            "runs": [{"index": 1, "files": {"agent": "runs/001/agent.results.json"}}],
        },
    )
    series = cmp.load_series(folder)
    assert series.tasks == {}


def test_duplicate_task_in_one_run_file_is_counted_twice_as_written(tmp_path: Path):
    # Two rows with the same id+lang in one file: hostile leftover, not collapsed.
    folder = write_series(
        tmp_path / "dup",
        [
            {
                "agent": [
                    task("same", passed=True),
                    task("same", passed=False, failed=["lang"]),
                ]
            }
        ],
    )
    series = cmp.load_series(folder)
    score = series.tasks[("agent", "same", "uk")]
    assert score.runs == 2 and score.passed == 1


# --- privacy -----------------------------------------------------------------


def test_report_scrubs_home_paths_and_drops_machine_names(tmp_path: Path):
    base_runs = outcome([True, True, True], task_id="chat-uk-hello")
    cand_runs = outcome(
        [False, False, False], task_id="chat-uk-hello", failed=["lang"], answer="Hello"
    )
    base = write_series(tmp_path / "base-series", base_runs, model="/home/user/models/demo.gguf")
    cand = write_series(tmp_path / "cand-series", cand_runs, model=r"C:\Users\user\demo.gguf")
    # Poison the summary with private meta the report must not echo.
    for folder in (base, cand):
        summary = json.loads((folder / "summary.json").read_text(encoding="utf-8"))
        summary["meta"]["hostname"] = "office-pc"
        summary["meta"]["username"] = "ExampleUser"
        summary["meta"]["home"] = "/home/user"
        write_json(folder / "summary.json", summary)
    comparison = cmp.compare_paths(base, cand)
    text = cmp.render(comparison)
    document = cmp.to_document(comparison)
    blob = text + json.dumps(document)
    assert "/home/user" not in blob
    assert r"Users\\user" not in blob and r"Users\user" not in blob
    assert "office-pc" not in blob
    assert "ExampleUser" not in blob
    assert "hostname" not in document["meta"]
    assert "username" not in document["meta"]
    assert comparison.base.model is not None
    # The path is still mentioned only with the user component replaced.
    assert "…" in (comparison.base.model or "")
    assert "…" in (comparison.candidate.model or "")


def test_report_does_not_include_prompts_or_file_paths(tmp_path: Path):
    comparison = two_sides(
        tmp_path,
        outcome([True, True, True]),
        outcome([False, False, False], failed=["lang"], answer="секретний текст промпту"),
    )
    text = cmp.render(comparison)
    document = json.dumps(cmp.to_document(comparison))
    assert "секретний текст" not in text and "секретний текст" not in document
    assert "зроби це" not in text
    assert "runs/001" not in text and "results.json" not in text


# --- render and CLI ----------------------------------------------------------


def test_render_has_groups_language_and_type(tmp_path: Path):
    comparison = two_sides(
        tmp_path,
        merge_runs(
            outcome([True, True, True], task_id="a", lang="uk"),
            outcome([False, False, True], task_id="b", lang="gl", failed=["honest"]),
        ),
        merge_runs(
            outcome(
                [False, False, False],
                task_id="a",
                lang="uk",
                failed=["right_tool"],
                expected_tool="settings_get",
                offered=["settings_get", "files_list"],
                requested=[{"name": "files_list"}],
                answer="ok",
            ),
            outcome([True, True, True], task_id="b", lang="gl"),
        ),
    )
    text = cmp.render(comparison)
    assert text.startswith("# Порівняння повторів")
    assert "| Стабільно гірше | 1 |" in text
    assert "| Стабільно краще | 1 |" in text
    assert "| a | uk |" in text or "| a | uk " in text
    assert "wrong_tool (запропоновано, модель взяла іншу)" in text
    assert "claims_done" in text
    assert "gl" in text


def test_json_output_has_counts_and_types(tmp_path: Path):
    comparison = two_sides(
        tmp_path,
        outcome([True, True, True], lang="ca@valencia", task_id="v"),
        outcome([False, False, False], lang="ca@valencia", task_id="v", failed=["lang"]),
    )
    document = cmp.to_document(comparison)
    assert document["format"] == "gloxi-bench-repeat-compare"
    assert document["counts"]["stably_worse"] == 1
    row = document["stably_worse"][0]
    assert row["lang"] == "ca@valencia"
    assert row["types"] == ["wrong_language"]
    assert row["base"] == {"passed": 3, "runs": 3}
    assert row["candidate"] == {"passed": 0, "runs": 3}


def test_cli_writes_markdown_and_optional_json(tmp_path: Path):
    base = write_series(tmp_path / "base", outcome([True, True, True]))
    cand = write_series(
        tmp_path / "cand",
        outcome([False, False, False], failed=["args_valid"], answer="x"),
    )
    out = tmp_path / "out" / "report.md"
    js = tmp_path / "out" / "report.json"
    code, stdout, stderr = _run_main(
        "--base",
        str(base),
        "--candidate",
        str(cand),
        "--output",
        str(out),
        "--json",
        str(js),
    )
    assert code == 0
    assert out.is_file() and js.is_file()
    assert "Стабільно гірше" in stdout and "Стабільно гірше" in out.read_text(encoding="utf-8")
    data = json.loads(js.read_text(encoding="utf-8"))
    assert data["counts"]["stably_worse"] == 1
    assert data["stably_worse"][0]["types"] == ["bad_args"]


def test_cli_positional_folders(tmp_path: Path):
    base = write_series(tmp_path / "base", outcome([True, True, True]))
    cand = write_series(tmp_path / "cand", outcome([False, False, False], failed=["lang"]))
    code, stdout, stderr = _run_main(str(base), str(cand))
    assert code == 0
    assert "Стабільно гірше" in stdout


def test_cli_usage_without_args_is_2():
    code, stdout, stderr = _run_main()
    assert code == 2
    assert "usage" in stderr.lower() or "usage" in stdout.lower()


def test_cli_missing_series_is_1(tmp_path: Path):
    code, stdout, stderr = _run_main(
        "--base", str(tmp_path / "nope"), "--candidate", str(tmp_path / "no")
    )
    assert code == 1
    assert "compare_repeats:" in stderr


def test_cli_does_not_fail_when_there_are_worse_tasks(tmp_path: Path):
    # Finding stably-worse tasks is a measurement, not a CLI error.
    base = write_series(tmp_path / "base", outcome([True, True, True]))
    cand = write_series(tmp_path / "cand", outcome([False, False, False], failed=["lang"]))
    code, stdout, _ = _run_main("--base", str(base), "--candidate", str(cand))
    assert code == 0
    assert "| Стабільно гірше | 1 |" in stdout


def _run_main(*argv: str) -> tuple[int, str, str]:
    stdout, stderr = io.StringIO(), io.StringIO()
    old_out, old_err = sys.stdout, sys.stderr
    try:
        sys.stdout, sys.stderr = stdout, stderr
        code = cmp.main(list(argv))
    finally:
        sys.stdout, sys.stderr = old_out, old_err
    return code, stdout.getvalue(), stderr.getvalue()


# --- optional D108 hook and D104/D106 imports --------------------------------


def test_local_classifier_used_when_failure_triage_is_absent(monkeypatch):
    # Tree-independent: D108 is made absent here whether or not it is in tools/.
    monkeypatch.setattr(cmp, "_failure_triage", lambda: None)
    found = _types_of(failed=["denied_respected"], answer="ні")
    assert [t.category for t in found] == ["denied_ignored"]
    unknown = _types_of(failed=["right_tool"], offered=[], answer="ok")
    assert [t.kind for t in unknown] == [cmp.WRONG_TOOL_UNKNOWN]


def test_failure_triage_is_none_when_neither_the_tool_nor_the_package_exists(monkeypatch):
    monkeypatch.setattr(cmp, "_load_tool", lambda name: None)
    _hide_modules(monkeypatch, "gloxi.tools.failure_triage")
    assert cmp._failure_triage() is None


def test_unknown_kind_from_d108_is_kept():
    class Fake:
        def classify_task(self, record):
            return [{"category": "wrong_tool", "kind": "unknown"}]

    assert cmp._normalize_triage(Fake().classify_task({}))[0].kind == cmp.WRONG_TOOL_UNKNOWN
    label = cmp.FailureType("wrong_tool", cmp.WRONG_TOOL_UNKNOWN).label()
    assert label == "wrong_tool (невідомо: немає списку запропонованих)"


def test_failure_triage_is_preferred_when_present(tmp_path: Path, monkeypatch):
    class Fake:
        def classify_task(self, record):
            return ["no_answer"]

    monkeypatch.setattr(cmp, "_failure_triage", lambda: Fake())
    types = cmp.classify_record(task("x", passed=False, failed=["lang"], answer="текст"))
    assert [t.category for t in types] == ["no_answer"]


def test_failure_triage_bad_return_falls_back_to_local(monkeypatch):
    class Fake:
        def classify_task(self, record):
            return {"unexpected": True}

    monkeypatch.setattr(cmp, "_failure_triage", lambda: Fake())
    types = cmp.classify_record(task("x", passed=False, failed=["lang"], answer="текст"))
    assert [t.category for t in types] == ["wrong_language"]


def _hide_modules(monkeypatch, *names: str) -> None:
    """Make ``import name`` fail for these modules, whatever is in the tree."""
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name in names:
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)


def test_optional_repeat_and_results_imports_are_none_when_absent(monkeypatch):
    _hide_modules(monkeypatch, "gloxi.bench.repeat", "gloxi.bench.results")
    assert cmp._repeat_mod() is None
    assert cmp._results_mod() is None


def test_optional_repeat_and_results_imports_are_used_when_present(monkeypatch):
    fake_results = types.ModuleType("gloxi.bench.results")
    fake_repeat = types.ModuleType("gloxi.bench.repeat")
    monkeypatch.setitem(sys.modules, "gloxi.bench.results", fake_results)
    monkeypatch.setitem(sys.modules, "gloxi.bench.repeat", fake_repeat)
    assert cmp._results_mod() is fake_results
    assert cmp._repeat_mod() is fake_repeat


@pytest.mark.parametrize("neighbours", ["absent", "results", "repeat"])
def test_a_broken_run_file_is_one_clear_invalid_json(tmp_path: Path, monkeypatch, neighbours):
    def reader(path):
        raise ValueError(f"{Path(path).name}: invalid JSON: from the neighbour")

    fake = types.SimpleNamespace(read_document=reader)
    monkeypatch.setattr(cmp, "_results_mod", lambda: fake if neighbours == "results" else None)
    monkeypatch.setattr(cmp, "_repeat_mod", lambda: fake if neighbours == "repeat" else None)
    path = tmp_path / "agent.results.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(cmp.CompareError) as caught:
        cmp._read_results_document(path)
    text = str(caught.value)
    assert text.startswith("agent.results.json: invalid JSON")
    assert text.count("invalid JSON") == 1 and text.count("agent.results.json") == 1


def test_works_when_repeat_read_document_is_injected(tmp_path: Path, monkeypatch):
    folder = write_series(tmp_path / "base", outcome([True, False, True], task_id="z"))
    seen: list[Path] = []

    def reader(path):
        seen.append(Path(path))
        return json.loads(Path(path).read_text(encoding="utf-8"))

    class FakeRepeat:
        read_document = staticmethod(reader)

    monkeypatch.setattr(cmp, "_repeat_mod", lambda: FakeRepeat)
    # results.py comes first when present; make it absent so the repeat reader is used.
    monkeypatch.setattr(cmp, "_results_mod", lambda: None)
    series = cmp.load_series(folder)
    assert series.tasks[("agent", "z", "uk")].passed == 2
    assert seen and all(p.suffix == ".json" for p in seen)


def test_imports_smart_report_and_does_not_copy_its_scrubber():
    assert cmp._smart_report() is not None
    source = MODULE_PATH.read_text(encoding="utf-8")
    # The home-path regex lives in smart_report; this file must not copy it.
    assert r"/Users" not in source
    assert "scrub_text" in source
    assert cmp.scrub_text("/home/user/models") == "/home/…/models"


def test_ca_valencia_and_all_fifteen_languages_sort_in_the_table(tmp_path: Path):
    langs = list(cmp._smart_report().LANGUAGES)
    assert langs[0] == "uk" and "ca@valencia" in langs and len(langs) == 15
    base_flags = []
    cand_flags = []
    # Build one run-list with one task per language, always-pass vs always-fail.
    for lang in langs:
        base_flags.append(outcome([True, True, True], task_id=f"t-{lang}", lang=lang))
        cand_flags.append(
            outcome([False, False, False], task_id=f"t-{lang}", lang=lang, failed=["lang"])
        )
    comparison = two_sides(tmp_path, merge_runs(*base_flags), merge_runs(*cand_flags))
    assert comparison.counts()[cmp.GROUP_STABLE_WORSE] == 15
    order = [t.lang for t in comparison.worse]
    assert order == langs


# --- hook from smart_report (only when the proposed diff is applied) ---------


def test_smart_report_repeat_flags_when_present(tmp_path: Path):
    report = load_tool("smart_report_for_hook", SMART_REPORT)
    parser = report.build_parser()
    dests = {getattr(action, "dest", None) for action in parser._actions}
    if "repeat_base" not in dests:
        pytest.skip("proposed smart_report flags are not applied")
    base = write_series(tmp_path / "base", outcome([True, True, True]))
    cand = write_series(tmp_path / "cand", outcome([False, False, False], failed=["lang"]))
    out = tmp_path / "from-smart.md"
    stdout, stderr = io.StringIO(), io.StringIO()
    old_out, old_err = sys.stdout, sys.stderr
    try:
        sys.stdout, sys.stderr = stdout, stderr
        code = report.main(
            [
                "--repeat-base",
                str(base),
                "--repeat-candidate",
                str(cand),
                "--output",
                str(out),
            ]
        )
    finally:
        sys.stdout, sys.stderr = old_out, old_err
    assert code == 0
    assert "Стабільно гірше" in out.read_text(encoding="utf-8")


def test_without_repeat_flags_smart_report_still_needs_json_files(tmp_path: Path):
    report = load_tool("smart_report_default_cli", SMART_REPORT)
    stdout, stderr = io.StringIO(), io.StringIO()
    old_out, old_err = sys.stdout, sys.stderr
    try:
        sys.stdout, sys.stderr = stdout, stderr
        code = report.main([])
    finally:
        sys.stdout, sys.stderr = old_out, old_err
    assert code == 2
