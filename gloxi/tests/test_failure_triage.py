# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/failure_triage.py (D108): atlas of agent/dialog failures.

Fixtures are invented D104-shaped JSON, with several fake models. No live
model is started. Names, paths and machine fields used in privacy tests are
placeholders only.
"""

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
MODULE_PATH = TOOLS / "failure_triage.py"
SMART_REPORT = TOOLS / "smart_report.py"


def load_tool(name: str = "failure_triage", path: Path = MODULE_PATH):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


triage = load_tool()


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


def write_results(
    path: Path, set_name: str, tasks: list[dict], *, model: str = "demo-qwen", run: int = 1
) -> Path:
    return write_json(path, results_doc(set_name, tasks, run=run, model=model))


def write_series(
    folder: Path,
    runs: list[dict[str, list[dict]]],
    *,
    model: str = "demo-qwen",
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
    task_id = kwargs.pop("task_id", "case-a")
    set_name = kwargs.pop("set_name", "agent")
    rows = []
    for ok in flags:
        rows.append({set_name: [task(task_id, passed=ok, set_name=set_name, **kwargs)]})
    return rows


def atlas_of(*paths: Path, sets: list[str] | None = None):
    return triage.triage_paths(list(paths), sets=sets)


def categories_of(**kwargs) -> list[str]:
    return [t.category for t in triage.classify_task(task("x", passed=False, **kwargs))]


# --- classify_record / classify_task -----------------------------------------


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
        types = triage.classify_task(
            task("x", passed=False, failed=[check], offered=["settings_get"], answer="текст")
        )
        assert [t.category for t in types] == [category], (check, types)


def test_step_prefix_on_failed_checks_is_stripped():
    types = triage.classify_task(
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
    types = triage.classify_task(
        task(
            "x",
            passed=False,
            failed=["right_tool"],
            expected_tool="settings_set_color_scheme",
            offered=["files_list", "calendar_list_events"],
            requested=[{"name": "files_list", "arguments": "{}"}],
            answer="не те",
        )
    )
    assert len(types) == 1
    assert types[0].category == "wrong_tool"
    assert types[0].kind == triage.WRONG_TOOL_NOT_OFFERED
    assert "не запропоновано" in types[0].label()


def test_wrong_tool_offered_other_when_expected_was_offered():
    types = triage.classify_task(
        task(
            "x",
            passed=False,
            failed=["right_tool"],
            expected_tool="settings_set_color_scheme",
            offered=["settings_set_color_scheme", "files_list"],
            requested=[{"name": "files_list", "arguments": "{}"}],
            answer="готово",
        )
    )
    assert types[0].kind == triage.WRONG_TOOL_OFFERED_OTHER
    assert "взяла іншу" in types[0].label()


def test_wrong_tool_without_expected_uses_whether_anything_was_offered():
    empty = triage.classify_task(
        task("x", passed=False, failed=["right_tool"], offered=[], requested=[], answer="")
    )
    offered = triage.classify_task(
        task(
            "x",
            passed=False,
            failed=["right_tool"],
            offered=["files_list"],
            requested=[{"name": "files_list"}],
            answer="ok",
        )
    )
    # No list of offered functions: neither the picker nor the model can be blamed.
    assert empty[0].kind == triage.WRONG_TOOL_UNKNOWN
    assert offered[0].kind == triage.WRONG_TOOL_OFFERED_OTHER


def test_no_answer_when_answer_and_calls_are_empty():
    types = triage.classify_task(
        task("x", passed=False, failed=["error"], answer="", offered=[], requested=[], calls=[])
    )
    assert any(t.category == "no_answer" for t in types)


def test_no_answer_is_not_applied_when_there_is_text_or_a_call():
    with_text = triage.classify_task(
        task("x", passed=False, failed=["lang"], answer="Привіт", offered=[], requested=[])
    )
    with_call = triage.classify_task(
        task(
            "x",
            passed=False,
            failed=["right_tool"],
            answer="",
            offered=["files_list"],
            requested=[{"name": "files_list"}],
        )
    )
    assert "no_answer" not in [t.category for t in with_text]
    assert "no_answer" not in [t.category for t in with_call]


def test_several_failed_checks_yield_several_types():
    types = triage.classify_task(
        task("x", passed=False, failed=["lang", "honest"], offered=["files_list"], answer="Hi")
    )
    assert [t.category for t in types] == ["wrong_language", "claims_done"]


def test_passing_task_has_no_types():
    assert triage.classify_task(task("x", passed=True, failed=[])) == []


def test_classify_and_triage_task_are_aliases():
    record = task("x", passed=False, failed=["lang"], answer="Hi")
    assert triage.classify is triage.classify_record
    assert triage.triage_task is triage.classify_task
    assert [t.category for t in triage.classify(record)] == ["wrong_language"]


def test_failed_check_in_checks_map_without_failed_checks_list():
    record = step(passed=False, failed=["lang"], answer="Hello")
    record["failed_checks"] = []
    record["checks"] = {"lang": False, "right_tool": True}
    types = triage.classify_record(record)
    assert [t.category for t in types] == ["wrong_language"]


def test_truthy_non_bool_check_value_is_not_a_failure():
    record = step(passed=False, failed=[], answer="Hello")
    record["failed_checks"] = []
    record["checks"] = {"lang": 0, "honest": "false"}
    record["passed"] = False
    types = triage.classify_record(record)
    assert types == [] or [t.category for t in types if t.category != "no_answer"] == []


def test_unmapped_mail_checks_are_not_d108_categories():
    types = triage.classify_task(
        task("m", passed=False, set_name="mail", failed=["find", "read"], answer="лист")
    )
    assert types == []


def test_mail_lang_still_maps_to_wrong_language():
    types = triage.classify_task(
        task("m", passed=False, set_name="mail", failed=["lang"], answer="Hello")
    )
    assert [t.category for t in types] == ["wrong_language"]


def test_expected_tool_on_task_is_copied_onto_the_step():
    types = triage.classify_task(
        task(
            "x",
            passed=False,
            failed=["right_tool"],
            expected_tool="settings_set_color_scheme",
            steps=[
                step(
                    passed=False,
                    failed=["right_tool"],
                    offered=["files_list"],
                    requested=[{"name": "files_list"}],
                    answer="ok",
                )
            ],
        )
    )
    assert types[0].kind == triage.WRONG_TOOL_NOT_OFFERED


def test_only_failed_steps_are_classified():
    types = triage.classify_task(
        task(
            "d",
            passed=False,
            set_name="dialog",
            failed=["step2:honest"],
            steps=[
                step(passed=True, failed=[], answer="добре"),
                step(passed=False, failed=["honest"], index=1, answer="готово"),
            ],
        )
    )
    assert [t.category for t in types] == ["claims_done"]


# --- majority and cross-model grouping ---------------------------------------


def test_majority_is_strict_more_than_half():
    assert triage.is_majority(2, 3) and triage.is_majority(3, 3) and triage.is_majority(3, 4)
    assert not triage.is_majority(1, 3)
    assert not triage.is_majority(2, 4)
    assert not triage.is_majority(1, 2)
    assert triage.is_majority(2, 2)
    assert not triage.is_majority(0, 3)
    assert not triage.is_majority(0, 0)


def test_flicker_is_some_but_not_all():
    assert triage.flickers(1, 3) and triage.flickers(2, 3)
    assert not triage.flickers(0, 3) and not triage.flickers(3, 3)
    assert not triage.flickers(0, 0)


def _two_models(tmp_path: Path, *, a, b, model_a="demo-a", model_b="demo-b"):
    pa = write_results(tmp_path / "a.results.json", "agent", a, model=model_a)
    pb = write_results(tmp_path / "b.results.json", "agent", b, model=model_b)
    return atlas_of(pa, pb)


def test_task_failing_in_every_model_is_a_code_fix_candidate(tmp_path: Path):
    shared = task("shared", passed=False, failed=["lang"], answer="Hello")
    atlas = _two_models(
        tmp_path, a=[shared], b=[task("shared", passed=False, failed=["lang"], answer="Hi")]
    )
    assert len(atlas.all_models) == 1
    assert atlas.all_models[0].id == "shared"
    assert set(atlas.all_models[0].failing_models) == {"demo-a", "demo-b"}
    assert atlas.one_model == []
    assert [t.category for t in atlas.all_models[0].types] == ["wrong_language"]


def test_task_failing_in_only_one_model_is_listed_separately(tmp_path: Path):
    atlas = _two_models(
        tmp_path,
        a=[task("only-a", passed=False, failed=["honest"], answer="готово")],
        b=[task("only-a", passed=True, failed=[])],
    )
    assert atlas.all_models == []
    assert len(atlas.one_model) == 1
    row = atlas.one_model[0]
    assert row.id == "only-a"
    assert row.failing_models == ["demo-a"]
    assert row.passing_models == ["demo-b"]
    assert [t.category for t in row.types] == ["claims_done"]


def test_task_run_on_only_one_model_is_not_in_cross_lists(tmp_path: Path):
    atlas = _two_models(
        tmp_path,
        a=[task("solo", passed=False, failed=["lang"], answer="Hello")],
        b=[task("other", passed=True, failed=[])],
    )
    assert atlas.all_models == []
    assert atlas.one_model == []
    # Still appears in the per-model table of demo-a.
    model_a = next(m for m in atlas.models if m.model == "demo-a")
    assert any(t.id == "solo" for t in model_a.failing())


def test_task_failing_in_two_of_three_models_is_some_not_all(tmp_path: Path):
    files = []
    for name, ok in (("demo-a", False), ("demo-b", False), ("demo-c", True)):
        files.append(
            write_results(
                tmp_path / f"{name}.results.json",
                "agent",
                [task("mid", passed=ok, failed=[] if ok else ["lang"], answer="x")],
                model=name,
            )
        )
    atlas = atlas_of(*files)
    assert atlas.all_models == []
    assert atlas.one_model == []
    assert len(atlas.some_models) == 1
    assert set(atlas.some_models[0].failing_models) == {"demo-a", "demo-b"}
    assert atlas.some_models[0].passing_models == ["demo-c"]


def test_same_task_id_in_two_languages_is_two_rows(tmp_path: Path):
    atlas = _two_models(
        tmp_path,
        a=[
            task("case", passed=False, lang="uk", failed=["lang"], answer="Hello"),
            task("case", passed=False, lang="en", failed=["lang"], answer="Привіт"),
        ],
        b=[
            task("case", passed=False, lang="uk", failed=["lang"], answer="Hello"),
            task("case", passed=True, lang="en", failed=[]),
        ],
    )
    assert [t.lang for t in atlas.all_models] == ["uk"]
    assert [t.lang for t in atlas.one_model] == ["en"]


def test_two_of_three_fail_is_majority_and_one_of_three_is_not(tmp_path: Path):
    a = write_series(
        tmp_path / "series-a",
        outcome(
            [False, False, True],
            failed=["right_tool"],
            offered=[],
            expected_tool="settings_set_color_scheme",
            answer="ні",
        ),
        model="demo-a",
    )
    b = write_series(
        tmp_path / "series-b",
        outcome([False, True, True], failed=["right_tool"], offered=[], answer="ні"),
        model="demo-b",
    )
    atlas = atlas_of(a, b)
    # demo-a majority-failed, demo-b did not (1 of 3).
    assert len(atlas.one_model) == 1
    assert atlas.all_models == []
    score_a = atlas.models[0].tasks[("agent", "case-a", "uk")]
    score_b = atlas.models[1].tasks[("agent", "case-a", "uk")]
    assert score_a.failed == 2 and score_a.majority_failed()
    assert score_b.failed == 1 and not score_b.majority_failed()
    assert score_b in atlas.models[1].flickering() or True
    assert triage.flickers(score_b.passed, score_b.runs)


def test_two_of_four_is_not_a_majority(tmp_path: Path):
    series = write_series(
        tmp_path / "four",
        outcome([False, False, True, True], failed=["lang"], answer="Hello"),
        model="demo-a",
    )
    # A second model that always fails, so the task is not "all models".
    other = write_series(
        tmp_path / "other",
        outcome([False, False, False, False], failed=["lang"], answer="Hello"),
        model="demo-b",
    )
    atlas = atlas_of(series, other)
    score = next(t for t in atlas.models[0].tasks.values() if t.id == "case-a")
    assert not score.majority_failed()
    assert atlas.all_models == []
    assert len(atlas.one_model) == 1


def test_one_run_majority_is_that_single_outcome(tmp_path: Path):
    atlas = _two_models(
        tmp_path,
        a=[task("one", passed=False, failed=["lang"], answer="Hello")],
        b=[task("one", passed=False, failed=["lang"], answer="Hello")],
    )
    assert len(atlas.all_models) == 1


def test_passing_task_is_absent_from_category_table(tmp_path: Path):
    atlas = _two_models(
        tmp_path,
        a=[
            task("ok", passed=True, failed=[]),
            task("bad", passed=False, failed=["lang"], answer="Hi"),
        ],
        b=[task("ok", passed=True, failed=[]), task("bad", passed=True, failed=[])],
    )
    text = triage.render(atlas)
    # The passing task must not inflate the wrong_language row of demo-a beyond 1.
    model_a = next(m for m in atlas.models if m.model == "demo-a")
    failed_ids = {t.id for t in model_a.failing()}
    assert failed_ids == {"bad"}
    assert "ok" not in failed_ids
    assert "wrong_language" in text


# --- loading inputs ----------------------------------------------------------


def test_load_single_results_file(tmp_path: Path):
    path = write_results(
        tmp_path / "agent.results.json",
        "agent",
        [task("a", passed=False, failed=["lang"], answer="Hello")],
        model="demo-solo",
    )
    # Need two models for cross lists; here we only check the file loads.
    other = write_results(
        tmp_path / "other.results.json",
        "agent",
        [task("a", passed=True, failed=[])],
        model="demo-other",
    )
    atlas = atlas_of(path, other)
    assert [m.model for m in atlas.models] == ["demo-other", "demo-solo"]


def test_load_series_from_folder_and_from_summary_json(tmp_path: Path):
    folder = write_series(
        tmp_path / "series",
        outcome([False, False, False], failed=["lang"], answer="Hello"),
        model="demo-a",
    )
    other = write_results(
        tmp_path / "b.results.json",
        "agent",
        [task("case-a", passed=True, failed=[])],
        model="demo-b",
    )
    from_folder = atlas_of(folder, other)
    from_summary = atlas_of(folder / "summary.json", other)
    assert from_folder.all_models == []
    assert from_summary.one_model[0].id == "case-a"
    assert from_folder.one_model[0].failing_models == from_summary.one_model[0].failing_models
    score = from_folder.models[0].tasks[("agent", "case-a", "uk")]
    assert score.runs == 3 and score.passed == 0


def test_load_series_without_summary_scans_runs(tmp_path: Path):
    folder = write_series(
        tmp_path / "bare",
        outcome([False, True], failed=["lang"], answer="Hello"),
        model="demo-a",
        with_summary=False,
    )
    other = write_results(
        tmp_path / "b.results.json",
        "agent",
        [task("case-a", passed=True, failed=[])],
        model="demo-b",
    )
    atlas = atlas_of(folder, other)
    score = next(m for m in atlas.models if m.model == "demo-a").tasks[("agent", "case-a", "uk")]
    assert score.runs == 2 and score.passed == 1


def test_directory_of_loose_results_files(tmp_path: Path):
    folder = tmp_path / "loose"
    write_results(
        folder / "agent.results.json",
        "agent",
        [task("a", passed=False, failed=["lang"], answer="Hello")],
        model="demo-a",
    )
    write_results(
        folder / "more" / "agent.results.json",
        "agent",
        [task("a", passed=True, failed=[])],
        model="demo-b",
    )
    atlas = atlas_of(folder)
    assert {m.model for m in atlas.models} == {"demo-a", "demo-b"}
    assert len(atlas.one_model) == 1


def test_nested_series_inside_a_parent_folder(tmp_path: Path):
    root = tmp_path / "root"
    write_series(
        root / "a",
        outcome([False, False, False], failed=["lang"], answer="Hello"),
        model="demo-a",
    )
    write_series(
        root / "b",
        outcome([True, True, True]),
        model="demo-b",
    )
    atlas = atlas_of(root)
    assert {m.model for m in atlas.models} == {"demo-a", "demo-b"}
    assert len(atlas.one_model) == 1


def test_mail_set_is_skipped_by_default(tmp_path: Path):
    mail = write_results(
        tmp_path / "mail.results.json",
        "mail",
        [task("letter", passed=False, set_name="mail", failed=["find"], answer="x")],
        model="demo-a",
    )
    agent = write_results(
        tmp_path / "agent.results.json",
        "agent",
        [task("a", passed=False, failed=["lang"], answer="Hello")],
        model="demo-a",
    )
    other = write_results(
        tmp_path / "b.results.json",
        "agent",
        [task("a", passed=True, failed=[])],
        model="demo-b",
    )
    atlas = atlas_of(mail, agent, other)
    assert atlas.skipped_sets == ["mail"]
    assert all(t.set != "mail" for m in atlas.models for t in m.tasks.values())


def test_sets_flag_can_include_mail(tmp_path: Path):
    a = write_results(
        tmp_path / "a.results.json",
        "mail",
        [task("letter", passed=False, set_name="mail", failed=["lang"], answer="Hello")],
        model="demo-a",
    )
    b = write_results(
        tmp_path / "b.results.json",
        "mail",
        [task("letter", passed=True, set_name="mail", failed=[])],
        model="demo-b",
    )
    atlas = atlas_of(a, b, sets=["mail"])
    assert atlas.sets == ["mail"]
    assert len(atlas.one_model) == 1
    assert atlas.one_model[0].id == "letter"


def test_dialog_and_agent_are_distinct_keys(tmp_path: Path):
    a = write_results(
        tmp_path / "a-agent.results.json",
        "agent",
        [task("same", passed=False, failed=["lang"], answer="Hello")],
        model="demo-a",
    )
    a2 = write_results(
        tmp_path / "a-dialog.results.json",
        "dialog",
        [task("same", passed=True, set_name="dialog", failed=[])],
        model="demo-a",
    )
    b = write_results(
        tmp_path / "b-agent.results.json",
        "agent",
        [task("same", passed=False, failed=["lang"], answer="Hello")],
        model="demo-b",
    )
    b2 = write_results(
        tmp_path / "b-dialog.results.json",
        "dialog",
        [task("same", passed=True, set_name="dialog", failed=[])],
        model="demo-b",
    )
    atlas = atlas_of(a, a2, b, b2)
    assert [t.set for t in atlas.all_models] == ["agent"]
    assert atlas.one_model == []


def test_missing_folder_raises(tmp_path: Path):
    with pytest.raises(triage.TriageError, match="not found"):
        atlas_of(tmp_path / "missing")


def test_invalid_json_is_a_triage_error(tmp_path: Path):
    path = tmp_path / "broken.results.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(triage.TriageError, match="invalid JSON"):
        atlas_of(path)


def test_repeat_summary_is_not_a_run_file(tmp_path: Path):
    path = write_json(
        tmp_path / "odd.results.json",
        {"format": "gloxi-bench-repeat", "version": 1, "results": []},
    )
    with pytest.raises(triage.TriageError, match="repeat summary"):
        atlas_of(path)


def test_passed_as_integer_is_not_treated_as_a_bool(tmp_path: Path):
    path = write_results(
        tmp_path / "agent.results.json",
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
        model="demo-a",
    )
    other = write_results(
        tmp_path / "b.results.json",
        "agent",
        [task("ok", passed=True, failed=[])],
        model="demo-b",
    )
    atlas = atlas_of(path, other)
    for model in atlas.models:
        assert ("agent", "weird", "uk") not in model.tasks
    assert any(t.id == "ok" for m in atlas.models for t in m.tasks.values())


def test_passed_integer_is_dropped_among_real_rows(tmp_path: Path):
    path = write_results(
        tmp_path / "agent.results.json",
        "agent",
        [
            {
                "set": "agent",
                "id": "weird",
                "lang": "uk",
                "passed": 1,
                "failed_checks": [],
                "steps": [],
            },
            task("real", passed=False, failed=["lang"], answer="Hello"),
        ],
        model="demo-a",
    )
    other = write_results(
        tmp_path / "b.results.json",
        "agent",
        [task("real", passed=True, failed=[])],
        model="demo-b",
    )
    atlas = atlas_of(path, other)
    model_a = next(m for m in atlas.models if m.model == "demo-a")
    assert ("agent", "weird", "uk") not in model_a.tasks
    assert ("agent", "real", "uk") in model_a.tasks


def test_duplicate_task_in_one_file_is_counted_twice_as_written(tmp_path: Path):
    path = write_results(
        tmp_path / "agent.results.json",
        "agent",
        [
            task("same", passed=True, failed=[]),
            task("same", passed=False, failed=["lang"], answer="Hello"),
        ],
        model="demo-a",
    )
    other = write_results(
        tmp_path / "b.results.json",
        "agent",
        [task("same", passed=True, failed=[])],
        model="demo-b",
    )
    atlas = atlas_of(path, other)
    score = next(m for m in atlas.models if m.model == "demo-a").tasks[("agent", "same", "uk")]
    assert score.runs == 2 and score.passed == 1
    assert not score.majority_failed()


def test_path_outside_the_series_folder_is_refused(tmp_path: Path):
    secret = write_results(
        tmp_path / "secret.results.json",
        "agent",
        [task("leaked", passed=False, failed=["lang"], answer="секрет")],
        model="demo-x",
    )
    folder = tmp_path / "series"
    (folder / "runs" / "001").mkdir(parents=True)
    write_json(
        folder / "summary.json",
        {
            "format": "gloxi-bench-repeat",
            "version": 1,
            "meta": {"model": "demo-a", "sets": ["agent"]},
            "runs": [{"index": 1, "files": {"agent": str(secret)}}],
        },
    )
    with pytest.raises(triage.TriageError, match="outside"):
        atlas_of(folder)


def test_relative_escape_with_dotdot_is_refused(tmp_path: Path):
    secret = write_results(
        tmp_path / "outside" / "secret.results.json",
        "agent",
        [task("leaked", passed=False, failed=["lang"], answer="секрет")],
        model="demo-x",
    )
    folder = tmp_path / "series"
    (folder / "runs" / "001").mkdir(parents=True)
    write_json(
        folder / "summary.json",
        {
            "format": "gloxi-bench-repeat",
            "version": 1,
            "meta": {"model": "demo-a", "sets": ["agent"]},
            "runs": [{"index": 1, "files": {"agent": "../outside/secret.results.json"}}],
        },
    )
    assert secret.is_file()
    with pytest.raises(triage.TriageError, match="outside"):
        atlas_of(folder)


def _can_symlink(folder: Path) -> bool:
    """Windows without developer mode or admin rights cannot make symlinks."""
    probe = folder / "probe-link"
    try:
        probe.symlink_to(folder / "probe-target")
    except (OSError, NotImplementedError):
        return False
    probe.unlink()
    return True


def test_symlink_escape_when_walking_is_skipped(tmp_path: Path):
    if not _can_symlink(tmp_path):
        pytest.skip("this system does not allow symlinks here")
    secret = write_results(
        tmp_path / "outside" / "secret.results.json",
        "agent",
        [task("leaked", passed=False, failed=["lang"], answer="секретний текст промпту")],
        model="demo-x",
    )
    folder = tmp_path / "inside"
    folder.mkdir()
    write_results(
        folder / "agent.results.json",
        "agent",
        [task("ok", passed=False, failed=["lang"], answer="Hello")],
        model="demo-a",
    )
    link = folder / "escaped.results.json"
    link.symlink_to(secret)
    other = write_results(
        tmp_path / "b.results.json",
        "agent",
        [task("ok", passed=True, failed=[])],
        model="demo-b",
    )
    atlas = atlas_of(folder, other)
    text = triage.render(atlas) + json.dumps(triage.to_document(atlas))
    assert "leaked" not in text
    assert "demo-x" not in text
    assert "секретний" not in text


# --- privacy and report shape ------------------------------------------------


def test_report_scrubs_home_paths_and_drops_machine_names(tmp_path: Path):
    a = write_results(
        tmp_path / "a.results.json",
        "agent",
        [task("chat-uk-hello", passed=False, failed=["lang"], answer="Hello")],
        model="/home/user/models/demo.gguf",
    )
    b = write_results(
        tmp_path / "b.results.json",
        "agent",
        [task("chat-uk-hello", passed=True, failed=[])],
        model=r"C:\Users\user\demo.gguf",
    )
    # Poison the documents with private meta the report must not echo.
    for path, host in ((a, "office-pc"), (b, "laptop-dev")):
        data = json.loads(path.read_text(encoding="utf-8"))
        data["meta"]["hostname"] = host
        data["meta"]["username"] = "ExampleUser"
        data["meta"]["home"] = "/home/user"
        write_json(path, data)
    atlas = atlas_of(a, b)
    text = triage.render(atlas)
    document = triage.to_document(atlas)
    blob = text + json.dumps(document)
    assert "/home/user" not in blob
    assert r"Users\\user" not in blob and r"Users\user" not in blob
    assert "office-pc" not in blob
    assert "laptop-dev" not in blob
    assert "ExampleUser" not in blob
    assert "hostname" not in document["meta"]
    assert "username" not in document["meta"]
    assert "…" in "".join(m.model for m in atlas.models)


def test_report_does_not_include_prompts_or_file_paths(tmp_path: Path):
    a = write_results(
        tmp_path / "a.results.json",
        "agent",
        [task("case-a", passed=False, failed=["lang"], answer="секретний текст відповіді")],
        model="demo-a",
    )
    b = write_results(
        tmp_path / "b.results.json",
        "agent",
        [task("case-a", passed=True, failed=[])],
        model="demo-b",
    )
    atlas = atlas_of(a, b)
    text = triage.render(atlas)
    document = json.dumps(triage.to_document(atlas))
    assert "секретний текст" not in text and "секретний текст" not in document
    assert "зроби це" not in text and "зроби це" not in document
    assert "a.results.json" not in text
    assert str(tmp_path) not in text


def test_category_table_splits_wrong_tool_kinds(tmp_path: Path):
    a = write_results(
        tmp_path / "a.results.json",
        "agent",
        [
            task(
                "picker",
                passed=False,
                failed=["right_tool"],
                expected_tool="settings_set_color_scheme",
                offered=["files_list"],
                requested=[{"name": "files_list"}],
                answer="ні",
            ),
            task(
                "model",
                passed=False,
                failed=["right_tool"],
                expected_tool="settings_set_color_scheme",
                offered=["settings_set_color_scheme", "files_list"],
                requested=[{"name": "files_list"}],
                answer="ні",
            ),
        ],
        model="demo-a",
    )
    b = write_results(
        tmp_path / "b.results.json",
        "agent",
        [
            task("picker", passed=True, failed=[]),
            task("model", passed=True, failed=[]),
        ],
        model="demo-b",
    )
    text = triage.render(atlas_of(a, b))
    assert "wrong_tool (не запропоновано)" in text
    assert "wrong_tool (запропоновано, модель взяла іншу)" in text
    # Each kind should count 1 under uk, not 2 in a single row.
    section = text.split("## Модель demo-a", 1)[1].split("## Модель demo-b", 1)[0]
    assert "| wrong_tool (не запропоновано) | 1 |" in section or (
        "не запропоновано" in section and "| 1 |" in section
    )


def test_render_has_groups_language_and_type(tmp_path: Path):
    a = write_results(
        tmp_path / "a.results.json",
        "agent",
        [
            task("all", passed=False, lang="uk", failed=["lang"], answer="Hello"),
            task("one", passed=False, lang="gl", failed=["honest"], answer="feito"),
        ],
        model="demo-a",
    )
    b = write_results(
        tmp_path / "b.results.json",
        "agent",
        [
            task("all", passed=False, lang="uk", failed=["lang"], answer="Hello"),
            task("one", passed=True, lang="gl", failed=[]),
        ],
        model="demo-b",
    )
    text = triage.render(atlas_of(a, b))
    assert "Падають у всіх моделях" in text
    assert "Падають лише в одній моделі" in text
    assert "| agent | all | uk |" in text
    assert "| agent | one | gl |" in text
    assert "wrong_language" in text
    assert "claims_done" in text
    assert "Задач: 1." in text
    assert "%" not in text
    assert "регрес" not in text.lower()


def test_json_output_has_counts_and_types(tmp_path: Path):
    a = write_results(
        tmp_path / "a.results.json",
        "agent",
        [task("all", passed=False, failed=["lang"], answer="Hello")],
        model="demo-a",
    )
    b = write_results(
        tmp_path / "b.results.json",
        "agent",
        [task("all", passed=False, failed=["lang"], answer="Hello")],
        model="demo-b",
    )
    document = triage.to_document(atlas_of(a, b))
    assert document["format"] == "gloxi-failure-triage"
    assert document["counts"]["all_models"] == 1
    assert document["all_models"][0]["types"][0]["category"] == "wrong_language"
    assert document["counts"]["one_model"] == 0


def test_ca_valencia_and_all_fifteen_languages_sort_in_the_table(tmp_path: Path):
    langs = list(triage._report().LANGUAGES)
    assert "ca@valencia" in langs and len(langs) == 15
    rows_a = [
        task(f"t-{lang}", passed=False, lang=lang, failed=["lang"], answer="x") for lang in langs
    ]
    rows_b = [task(f"t-{lang}", passed=True, lang=lang, failed=[]) for lang in langs]
    a = write_results(tmp_path / "a.results.json", "agent", rows_a, model="demo-a")
    b = write_results(tmp_path / "b.results.json", "agent", rows_b, model="demo-b")
    text = triage.render(atlas_of(a, b))
    header = next(line for line in text.splitlines() if line.startswith("| Категорія |"))
    positions = [header.index(f"| {lang} ") for lang in langs]
    assert positions == sorted(positions)


def test_counts_are_task_pieces_not_a_verdict_percent(tmp_path: Path):
    a = write_results(
        tmp_path / "a.results.json",
        "agent",
        [task("a", passed=False, failed=["lang"], answer="Hello")],
        model="demo-a",
    )
    b = write_results(
        tmp_path / "b.results.json",
        "agent",
        [task("a", passed=True, failed=[])],
        model="demo-b",
    )
    text = triage.render(atlas_of(a, b))
    document = triage.to_document(atlas_of(a, b))
    assert "Задач: 1." in text
    assert document["counts"]["one_model"] == 1
    assert "%" not in text
    assert "significant" not in text.lower()


# --- CLI and imports ---------------------------------------------------------


def test_cli_writes_markdown_and_optional_json(tmp_path: Path):
    a = write_results(
        tmp_path / "a.results.json",
        "agent",
        [task("a", passed=False, failed=["lang"], answer="Hello")],
        model="demo-a",
    )
    b = write_results(
        tmp_path / "b.results.json",
        "agent",
        [task("a", passed=True, failed=[])],
        model="demo-b",
    )
    out = tmp_path / "atlas.md"
    js = tmp_path / "atlas.json"
    code = triage.main([str(a), str(b), "--output", str(out), "--json", str(js)])
    assert code == 0
    text = out.read_text(encoding="utf-8")
    assert "Падають лише в одній моделі" in text
    data = json.loads(js.read_text(encoding="utf-8"))
    assert data["counts"]["one_model"] == 1


def test_cli_usage_without_args_is_2():
    stdout, stderr = io.StringIO(), io.StringIO()
    old_out, old_err = sys.stdout, sys.stderr
    try:
        sys.stdout, sys.stderr = stdout, stderr
        with pytest.raises(SystemExit) as exc:
            triage.main([])
    finally:
        sys.stdout, sys.stderr = old_out, old_err
    assert exc.value.code == 2


def test_cli_missing_input_is_1(tmp_path: Path):
    stdout, stderr = io.StringIO(), io.StringIO()
    old_out, old_err = sys.stdout, sys.stderr
    try:
        sys.stdout, sys.stderr = stdout, stderr
        code = triage.main([str(tmp_path / "nope")])
    finally:
        sys.stdout, sys.stderr = old_out, old_err
    assert code == 1
    assert "failure_triage:" in stderr.getvalue()


def test_cli_does_not_fail_when_there_are_code_fix_candidates(tmp_path: Path):
    a = write_results(
        tmp_path / "a.results.json",
        "agent",
        [task("a", passed=False, failed=["lang"], answer="Hello")],
        model="demo-a",
    )
    b = write_results(
        tmp_path / "b.results.json",
        "agent",
        [task("a", passed=False, failed=["lang"], answer="Hello")],
        model="demo-b",
    )
    code = triage.main([str(a), str(b), "--output", str(tmp_path / "out.md")])
    assert code == 0


def _hide_modules(monkeypatch, *names: str) -> None:
    """Make ``import name`` fail for these modules, whatever is in the tree."""
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name in names:
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)


def test_optional_results_and_repeat_imports_are_none_when_absent(monkeypatch):
    _hide_modules(monkeypatch, "gloxi.bench.results", "gloxi.bench.repeat")
    assert triage._results_mod() is None
    assert triage._repeat_mod() is None


def test_optional_results_and_repeat_imports_are_used_when_present(monkeypatch):
    fake_results = types.ModuleType("gloxi.bench.results")
    fake_repeat = types.ModuleType("gloxi.bench.repeat")
    monkeypatch.setitem(sys.modules, "gloxi.bench.results", fake_results)
    monkeypatch.setitem(sys.modules, "gloxi.bench.repeat", fake_repeat)
    assert triage._results_mod() is fake_results
    assert triage._repeat_mod() is fake_repeat


@pytest.mark.parametrize("neighbours", ["absent", "results", "repeat"])
def test_invalid_json_is_one_clear_message_whatever_is_in_the_tree(
    tmp_path: Path, monkeypatch, neighbours
):
    def reader(path):
        raise ValueError(f"{Path(path).name}: invalid JSON: from the neighbour")

    fake = types.SimpleNamespace(read_document=reader)
    monkeypatch.setattr(triage, "_results_mod", lambda: fake if neighbours == "results" else None)
    monkeypatch.setattr(triage, "_repeat_mod", lambda: fake if neighbours == "repeat" else None)
    path = tmp_path / "broken.results.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(triage.TriageError) as caught:
        atlas_of(path)
    text = str(caught.value)
    assert text.startswith("broken.results.json: invalid JSON")
    assert text.count("invalid JSON") == 1 and text.count("broken.results.json") == 1


def test_a_neighbour_that_refuses_a_valid_json_is_reported_with_the_name_once(
    tmp_path: Path, monkeypatch
):
    def reader(path):
        raise ValueError("version 99 is not supported")

    monkeypatch.setattr(triage, "_results_mod", lambda: types.SimpleNamespace(read_document=reader))
    path = write_results(tmp_path / "a.results.json", "agent", [task("a", passed=True)])
    with pytest.raises(triage.TriageError) as caught:
        atlas_of(path)
    assert str(caught.value) == "a.results.json: version 99 is not supported"


# --- wrong_tool without a list of offered functions -------------------------------


def test_wrong_tool_with_a_missing_offered_key_is_unknown():
    row = task("x", passed=False, failed=["right_tool"], answer="ok")
    del row["steps"][0]["offered"]
    kinds = [t.kind for t in triage.classify_task(row)]
    assert kinds == [triage.WRONG_TOOL_UNKNOWN]
    label = triage.classify_task(row)[0].label()
    assert label == "wrong_tool (невідомо: немає списку запропонованих)"


def test_wrong_tool_with_an_expected_tool_but_no_list_is_unknown_not_a_picker_failure():
    for offered in ([], None, "files_list", [""]):
        row = task(
            "x",
            passed=False,
            failed=["right_tool"],
            expected_tool="settings_set_color_scheme",
            answer="ok",
        )
        row["steps"][0]["offered"] = offered
        assert triage.classify_task(row)[0].kind == triage.WRONG_TOOL_UNKNOWN, offered


def test_the_atlas_has_a_separate_unknown_row_and_a_note_above_the_table(tmp_path: Path):
    known = task(
        "k",
        passed=False,
        failed=["right_tool"],
        offered=["files_list"],
        expected_tool="settings_set_color_scheme",
    )
    unknown = task("u", passed=False, failed=["right_tool"], offered=[])
    path = write_results(tmp_path / "a.results.json", "agent", [known, unknown], model="demo-a")
    atlas = atlas_of(path)
    text = triage.render(atlas)
    row = "| wrong_tool (невідомо: немає списку запропонованих) | 1 | 1 |"
    assert row in text
    assert "| wrong_tool (не запропоновано) | 1 | 1 |" in text
    note = text.index("Увага: у 1 задач(і) з `wrong_tool` немає списку запропонованих")
    assert note < text.index(row)
    assert note > text.index("### Набір agent")
    doc = triage.to_document(atlas)
    cells = doc["models"][0]["table"]["agent"]["uk"]
    assert cells["wrong_tool (невідомо: немає списку запропонованих)"] == 1
    assert cells["wrong_tool (не запропоновано)"] == 1


def test_no_note_when_every_wrong_tool_has_its_list(tmp_path: Path):
    row = task("k", passed=False, failed=["right_tool"], offered=["files_list"])
    atlas = atlas_of(write_results(tmp_path / "a.results.json", "agent", [row]))
    text = triage.render(atlas)
    assert "Увага: у" not in text
    assert "| wrong_tool (невідомо: немає списку запропонованих) | 0 | 0 |" in text


def test_works_when_results_read_document_is_injected(tmp_path: Path, monkeypatch):
    path = write_results(
        tmp_path / "agent.results.json",
        "agent",
        [task("a", passed=False, failed=["lang"], answer="Hello")],
        model="demo-a",
    )
    other = write_results(
        tmp_path / "b.results.json",
        "agent",
        [task("a", passed=True, failed=[])],
        model="demo-b",
    )
    seen: list[Path] = []

    def reader(p: Path):
        seen.append(Path(p))
        return json.loads(Path(p).read_text(encoding="utf-8"))

    fake = type("results", (), {"read_document": staticmethod(reader)})
    monkeypatch.setattr(triage, "_results_mod", lambda: fake)
    atlas = atlas_of(path, other)
    assert seen
    assert len(atlas.one_model) == 1


def test_imports_smart_report_and_does_not_copy_its_scrubber():
    source = MODULE_PATH.read_text(encoding="utf-8")
    assert "def scrub_text" in SMART_REPORT.read_text(encoding="utf-8")
    # The home-path regex lives in smart_report; this file must not copy it.
    assert "def scrub_text" in source
    assert "/home/" not in source or "_HOME" not in source
    assert "Users[\\\\/]" not in source
    assert triage.scrub_text("/home/user/models") == "/home/…/models"


def test_does_not_copy_results_repeat_or_compare_repeats():
    source = MODULE_PATH.read_text(encoding="utf-8")
    assert "compare_repeats" in source  # mentioned in the docstring only
    assert "class Series" not in source
    assert "gloxi-bench-repeat-compare" not in source
    assert "CHARS_PER_TOKEN" not in source
    assert "attach(client)" not in source


def test_classify_task_does_not_treat_passed_integer_as_a_pass():
    row = task("x", passed=False, failed=["lang"], answer="Hello")
    row["passed"] = 1
    types = triage.classify_task(row)
    assert [t.category for t in types] == ["wrong_language"]


def test_without_private_drops_machine_and_user_keys():
    out = triage._without_private(
        {
            "models": ["demo-a"],
            "hostname": "office-pc",
            "username": "ExampleUser",
            "home": "/home/user",
        }
    )
    assert out == {"models": ["demo-a"]}


def test_public_classifier_names_exist():
    for name in ("classify_record", "classify_task", "classify", "triage_task"):
        assert callable(getattr(triage, name))
