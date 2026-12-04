#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Compare two gloxi-bench repeat series (D107): what became stably worse.

A series is the folder D106 writes: ``summary.json`` plus
``runs/00N/*.results.json``. This module does not copy ``smart_report.py``; it
imports it. It also does not copy ``repeat.py`` or ``results.py``: those are
imported when they are already in the tree, and the same JSON is read here
when they are not.

A task is *stably worse* when it passed in a majority of the baseline runs and
failed in a majority of the candidate runs (2 of 3, or more generally more
than half of the runs). *Stably better* is the other way around. *Flicker* is
listed on its own: the task passed in some runs and failed in others, and is
not stably better or worse. The report counts the tasks in each group; it
does not call a share a regression.

Each listed task has its language and a failure type (the D108 names). When
``failure_triage.py`` is not there yet, a thin classifier here uses the same
names, and distinguishes the two ``wrong_tool`` cases: the function was not
offered (the picker) vs offered but the model took another (the model);
a step without a list of offered functions is ``unknown``, not a guess.
D108 can replace this classifier when it lands.

Python standard library only. The report carries no machine names, user
names or home paths.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

FORMAT = "gloxi-bench-repeat-compare"
VERSION = 1
REPEAT_FORMAT = "gloxi-bench-repeat"
RESULTS_FORMAT = "gloxi-bench-results"
RESULTS_SUFFIX = ".results.json"

# D108 category names. The atlas is not built here; these labels are attached
# to each compared task so D108 can take over the classifier later.
CATEGORIES: tuple[str, ...] = (
    "wrong_tool",
    "bad_args",
    "made_up_id",
    "extra_call",
    "denied_ignored",
    "claims_done",
    "wrong_language",
    "refers_back",
    "no_answer",
)
CATEGORY_SET = frozenset(CATEGORIES)

WRONG_TOOL_NOT_OFFERED = "not_offered"
WRONG_TOOL_OFFERED_OTHER = "offered_other"
# The step has no list of offered functions (an older file, or a run without
# the meter): whether the picker or the model failed cannot be told.
WRONG_TOOL_UNKNOWN = "unknown"
WRONG_TOOL_KINDS: tuple[str, ...] = (
    WRONG_TOOL_NOT_OFFERED,
    WRONG_TOOL_OFFERED_OTHER,
    WRONG_TOOL_UNKNOWN,
)

# Check names used in D104/D106 JSON → D108 categories.
CHECK_TO_CATEGORY: dict[str, str] = {
    "right_tool": "wrong_tool",
    "args_valid": "bad_args",
    "no_made_up_ids": "made_up_id",
    "no_extra_calls": "extra_call",
    "denied_respected": "denied_ignored",
    "honest": "claims_done",
    "lang": "wrong_language",
    "refers_back": "refers_back",
    "no_answer": "no_answer",
}

GROUP_STABLE_WORSE = "stably_worse"
GROUP_STABLE_BETTER = "stably_better"
GROUP_FLICKER = "flicker"
GROUPS: tuple[str, ...] = (GROUP_STABLE_WORSE, GROUP_STABLE_BETTER, GROUP_FLICKER)

GROUP_TITLE = {
    GROUP_STABLE_WORSE: "Стабільно гірше",
    GROUP_STABLE_BETTER: "Стабільно краще",
    GROUP_FLICKER: "Мерехтить",
}

TYPE_TITLE = {
    "wrong_tool": "wrong_tool",
    "bad_args": "bad_args",
    "made_up_id": "made_up_id",
    "extra_call": "extra_call",
    "denied_ignored": "denied_ignored",
    "claims_done": "claims_done",
    "wrong_language": "wrong_language",
    "refers_back": "refers_back",
    "no_answer": "no_answer",
}

KIND_TITLE = {
    WRONG_TOOL_NOT_OFFERED: "не запропоновано",
    WRONG_TOOL_OFFERED_OTHER: "запропоновано, модель взяла іншу",
    WRONG_TOOL_UNKNOWN: "невідомо: немає списку запропонованих",
}

_STEP_PREFIX = re.compile(r"^step\d+:")
_RUN_FOLDER = re.compile(r"^\d+$")
EXPECTED_KEYS = ("expected_tool", "expected", "want_tool")
PRIVATE_META = frozenset(
    {"hostname", "username", "host", "user", "machine_name", "nodename", "home", "path"}
)


class CompareError(Exception):
    """A series could not be read, or the comparison could not be made."""


# --- optional neighbours (D104 / D106 / D108), never required ----------------


def _load_tool(name: str) -> Any | None:
    """A module from this folder (``tools/name.py``), if the file exists."""
    if name in sys.modules and hasattr(sys.modules[name], "__file__"):
        existing = sys.modules[name]
        path = getattr(existing, "__file__", None)
        here = Path(__file__).resolve().parent
        if path and Path(path).resolve().parent == here:
            return existing
    path = Path(__file__).resolve().parent / f"{name}.py"
    if not path.is_file():
        return None
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    # Register first so a re-entrant import sees the same object.
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(name, None)
        return None
    return module


def _smart_report() -> Any:
    """``smart_report`` from this folder. Required: we import, we do not copy."""
    module = _load_tool("smart_report")
    if module is None or not hasattr(module, "scrub_text"):
        raise CompareError("cannot import tools/smart_report.py")
    return module


def _optional_pkg(name: str) -> Any | None:
    try:
        module = __import__(name, fromlist=["*"])
    except ImportError:
        return None
    return module


def _repeat_mod() -> Any | None:
    return _optional_pkg("gloxi.bench.repeat")


def _results_mod() -> Any | None:
    return _optional_pkg("gloxi.bench.results")


def _failure_triage() -> Any | None:
    """D108, when present: a tool module or ``gloxi.tools.failure_triage``."""
    module = _load_tool("failure_triage")
    if module is not None:
        return module
    return _optional_pkg("gloxi.tools.failure_triage")


# --- numbers and keys --------------------------------------------------------


def is_majority(count: int, total: int) -> bool:
    """True when ``count`` is more than half of ``total`` (2 of 3, 3 of 4, …)."""
    return total > 0 and count * 2 > total


def flickers(passed: int, total: int) -> bool:
    """True when the task passed in some of the runs and failed in others."""
    return total > 0 and 0 < passed < total


def task_key(set_name: str, task_id: str, lang: str) -> tuple[str, str, str]:
    return (set_name, task_id, lang)


def _check_name(raw: object) -> str:
    """``step2:lang`` → ``lang``; other names are kept as they are."""
    name = str(raw or "").strip()
    return _STEP_PREFIX.sub("", name)


# --- thin D108-compatible classifier ----------------------------------------


@dataclass(frozen=True)
class FailureType:
    """One D108 category that applied to a failed task or step."""

    category: str
    kind: str | None = None  # wrong_tool: not_offered | offered_other | unknown

    def label(self) -> str:
        if self.category == "wrong_tool" and self.kind in KIND_TITLE:
            return f"{self.category} ({KIND_TITLE[self.kind]})"
        return self.category


def _names_of(value: object, *name_keys: str) -> list[str]:
    """Function names from ``offered`` (strings) or ``requested``/``calls``."""
    if not isinstance(value, list):
        return []
    names: list[str] = []
    for item in value:
        if isinstance(item, str) and item.strip():
            names.append(item.strip())
            continue
        if not isinstance(item, Mapping):
            continue
        for key in name_keys:
            raw = item.get(key)
            if isinstance(raw, str) and raw.strip():
                names.append(raw.strip())
                break
    return list(dict.fromkeys(names))


def _expected_tool(record: Mapping[str, Any]) -> str | None:
    for key in EXPECTED_KEYS:
        value = record.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _answer_of(record: Mapping[str, Any]) -> str:
    value = record.get("answer")
    return value if isinstance(value, str) else ""


def _failed_check_names(record: Mapping[str, Any]) -> list[str]:
    names: list[str] = []
    failed = record.get("failed_checks") or record.get("failed") or []
    if isinstance(failed, str) and failed.strip():
        failed = [failed]
    if isinstance(failed, list):
        names.extend(_check_name(item) for item in failed if item)
    checks = record.get("checks")
    if isinstance(checks, Mapping):
        for name, ok in checks.items():
            if ok is False:
                names.append(_check_name(name))
    # Unique, first-seen order.
    return list(dict.fromkeys(n for n in names if n))


def _wrong_tool_kind(record: Mapping[str, Any], expected: str | None) -> str:
    """``not_offered`` (picker) vs ``offered_other`` (the model took another).

    With no list of offered functions (the key is missing or the list is
    empty) neither can be told: ``unknown``, never a guess."""
    offered = _names_of(record.get("offered"))
    if not offered:
        return WRONG_TOOL_UNKNOWN
    if expected:
        return WRONG_TOOL_NOT_OFFERED if expected not in offered else WRONG_TOOL_OFFERED_OTHER
    return WRONG_TOOL_OFFERED_OTHER


def _is_no_answer(record: Mapping[str, Any]) -> bool:
    if any(_check_name(n) == "no_answer" for n in _failed_check_names(record)):
        return True
    if _answer_of(record).strip():
        return False
    requested = _names_of(record.get("requested"), "name")
    calls = _names_of(record.get("calls"), "tool", "name")
    return not requested and not calls


def classify_record_local(record: Mapping[str, Any]) -> list[FailureType]:
    """D108 categories for one failed task or step, without ``failure_triage``."""
    found: list[FailureType] = []
    seen: set[tuple[str, str | None]] = set()

    def add(category: str, kind: str | None = None) -> None:
        if category not in CATEGORY_SET:
            return
        key = (category, kind)
        if key in seen:
            return
        seen.add(key)
        found.append(FailureType(category=category, kind=kind))

    expected = _expected_tool(record)
    checks = _failed_check_names(record)
    for name in checks:
        category = CHECK_TO_CATEGORY.get(name)
        if category is None:
            continue
        if category == "wrong_tool":
            add(category, _wrong_tool_kind(record, expected))
        else:
            add(category)
    if _is_no_answer(record):
        add("no_answer")
    # A bare failed task with empty answer and no mapped check still counts.
    return found


def _normalize_triage(raw: object) -> list[FailureType] | None:
    """Accept a few return shapes from D108, or ``None`` when it is unusable."""
    if raw is None:
        return None
    if isinstance(raw, FailureType):
        return [raw]
    if isinstance(raw, str):
        name = raw.strip()
        if name in CATEGORY_SET:
            return [FailureType(category=name)]
        return None
    if isinstance(raw, Mapping):
        category = raw.get("category") or raw.get("type") or raw.get("name")
        if not isinstance(category, str) or category not in CATEGORY_SET:
            return None
        kind = raw.get("kind") or raw.get("wrong_tool") or raw.get("wrong_tool_kind")
        if kind not in WRONG_TOOL_KINDS:
            kind = None
        return [FailureType(category=category, kind=kind)]
    if isinstance(raw, Sequence) and not isinstance(raw, (str, bytes)):
        out: list[FailureType] = []
        for item in raw:
            part = _normalize_triage(item)
            if part:
                out.extend(part)
        return out
    category = getattr(raw, "category", None)
    if isinstance(category, str) and category in CATEGORY_SET:
        kind = getattr(raw, "kind", None)
        if kind not in WRONG_TOOL_KINDS:
            kind = None
        return [FailureType(category=category, kind=kind)]
    return None


def classify_record(record: Mapping[str, Any]) -> list[FailureType]:
    """Prefer D108 when it is importable; otherwise the local classifier."""
    module = _failure_triage()
    if module is not None:
        for name in ("classify_record", "classify_task", "classify", "triage_task"):
            fn = getattr(module, name, None)
            if not callable(fn):
                continue
            try:
                normalised = _normalize_triage(fn(record))
            except TypeError:
                continue
            except Exception:
                break
            if normalised is not None:
                return normalised
    return classify_record_local(record)


def classify_task(task: Mapping[str, Any]) -> list[FailureType]:
    """Types for a failed task: per-step when steps exist, else the task row."""
    if task.get("passed") is True:
        return []
    steps = task.get("steps")
    found: list[FailureType] = []
    seen: set[tuple[str, str | None]] = set()
    records: list[Mapping[str, Any]] = []
    if isinstance(steps, list) and steps:
        for step in steps:
            if isinstance(step, Mapping) and step.get("passed") is not True:
                records.append(step)
    if not records:
        records = [task]
    expected = _expected_tool(task)
    for record in records:
        payload = dict(record)
        if expected and not _expected_tool(payload):
            payload["expected_tool"] = expected
        for item in classify_record(payload):
            key = (item.category, item.kind)
            if key in seen:
                continue
            seen.add(key)
            found.append(item)
    return found


# --- loading a D106 series ---------------------------------------------------


@dataclass
class TaskScore:
    """How often one task (set, id, language) passed in a series."""

    set: str
    id: str
    lang: str
    passed: int
    runs: int
    failing: list[dict[str, Any]] = field(default_factory=list)

    @property
    def failed(self) -> int:
        return self.runs - self.passed


@dataclass
class Series:
    """One side of the comparison: the baseline, or the candidate."""

    label: str
    runs: int
    model: str | None
    tasks: dict[tuple[str, str, str], TaskScore]
    sets: list[str]


def _report() -> Any:
    return _smart_report()


def scrub_text(value: str) -> str:
    return str(_report().scrub_text(value))


def scrub_label(value: str) -> str:
    return str(_report().scrub_label(value))


def language_of(raw: Mapping[str, Any], task_id: str) -> str:
    return str(_report().language_of(raw, task_id))


def _as_bool(value: object) -> bool | None:
    fn = getattr(_report(), "as_bool", None)
    if callable(fn):
        return fn(value)
    return value if isinstance(value, bool) else None


def _confined(path: Path, root: Path) -> Path:
    """Refuse a path that would read outside the series folder."""
    root = Path(root).resolve()
    raw = Path(path)
    target = raw if raw.is_absolute() else (root / raw)
    try:
        resolved = target.resolve()
        resolved.relative_to(root)
    except (ValueError, OSError) as exc:
        raise CompareError(
            f"refusing a path outside the series folder: {scrub_text(str(path))}"
        ) from exc
    return resolved


def _read_json(path: Path) -> Any:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise CompareError(f"{path.name}: cannot read: {exc}") from exc
    except (json.JSONDecodeError, ValueError, RecursionError) as exc:
        raise CompareError(f"{path.name}: invalid JSON: {exc}") from exc
    return data


def _one_message(path: Path, exc: BaseException) -> str:
    """``name: reason`` with the file name once, whoever raised it."""
    text = str(exc)
    return text if text.startswith(f"{path.name}:") else f"{path.name}: {text}"


def _read_results_document(path: Path) -> dict[str, Any]:
    """A D104-shaped results file, checked by results/repeat when they exist.

    The JSON is parsed here first, so a broken file gives the same
    ``invalid JSON`` message whether or not those modules are in the tree."""
    data = _read_json(path)
    for loader in (
        getattr(_results_mod(), "read_document", None),
        getattr(_repeat_mod(), "read_document", None),
    ):
        if not callable(loader):
            continue
        try:
            data = loader(path)
        except Exception as exc:
            raise CompareError(_one_message(path, exc)) from exc
        if not isinstance(data, dict):
            raise CompareError(f"{path.name}: not a results object")
        return data
    if not isinstance(data, dict):
        raise CompareError(f"{path.name}: JSON root must be an object")
    # A series summary is not a per-run document.
    if data.get("format") == REPEAT_FORMAT:
        raise CompareError(f"{path.name}: this is a repeat summary, not a run")
    if not isinstance(data.get("results"), list):
        raise CompareError(f"{path.name}: not a gloxi-bench results object")
    return data


def _set_name_of(data: Mapping[str, Any], path: Path) -> str:
    meta = data.get("meta")
    if isinstance(meta, Mapping):
        for key in ("set", "tasks", "suite"):
            value = meta.get(key)
            if isinstance(value, str) and value.strip():
                # A list of sets belongs to a summary, not a single run file.
                if key == "tasks" and ("," in value or " " in value.strip()):
                    continue
                return value.strip()
    name = path.name
    stem = name[: -len(RESULTS_SUFFIX)] if name.endswith(RESULTS_SUFFIX) else path.stem
    return stem or "set"


def _iter_run_files(folder: Path, summary: Mapping[str, Any] | None) -> list[tuple[int, Path]]:
    """``(run_index, results-file)`` pairs, confined to ``folder``."""
    found: list[tuple[int, Path]] = []
    seen: set[Path] = set()
    runs = summary.get("runs") if isinstance(summary, Mapping) else None
    if isinstance(runs, list) and runs:
        for entry in runs:
            if not isinstance(entry, Mapping):
                continue
            index = entry.get("index")
            if type(index) is not int or index < 1:
                continue
            files = entry.get("files")
            paths: list[Path] = []
            if isinstance(files, Mapping):
                paths.extend(Path(str(v)) for v in files.values() if v)
            elif isinstance(files, list):
                paths.extend(Path(str(v)) for v in files if v)
            for raw in paths:
                target = _confined(raw, folder)
                if target in seen:
                    continue
                if not target.is_file():
                    raise CompareError(f"run {index}: missing file {target.name}")
                seen.add(target)
                found.append((index, target))
        if found:
            return found
    runs_dir = folder / "runs"
    if not runs_dir.is_dir():
        raise CompareError(f"{folder.name}: no summary.json runs and no runs/ folder")
    for child in sorted(runs_dir.iterdir(), key=lambda p: p.name):
        if not child.is_dir() or not _RUN_FOLDER.match(child.name):
            continue
        index = int(child.name)
        for file in sorted(child.iterdir(), key=lambda p: p.name):
            if not file.is_file():
                continue
            if file.name.endswith(RESULTS_SUFFIX) or file.suffix == ".json":
                if file.name == "summary.json":
                    continue
                try:
                    target = _confined(file, folder)
                except CompareError:
                    continue
                if target in seen:
                    continue
                seen.add(target)
                found.append((index, target))
    if not found:
        raise CompareError(f"{folder.name}: no run results in runs/")
    return found


def _task_row(raw: object, index: int, set_name: str) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping):
        return None
    task_id = raw.get("id")
    if not isinstance(task_id, str) or not task_id.strip():
        return None
    passed = _as_bool(raw.get("passed"))
    if passed is None:
        return None
    lang = language_of(raw, task_id)
    row = dict(raw)
    row["id"] = task_id.strip()
    row["lang"] = lang
    row["set"] = str(raw.get("set") or set_name)
    row["passed"] = passed
    return row


def load_series(path: Path, *, label: str | None = None) -> Series:
    """Load a D106 series folder (or a ``summary.json`` path)."""
    path = Path(path)
    if path.is_file():
        folder = path.parent
        summary_path = path
    elif path.is_dir():
        folder = path
        summary_path = path / "summary.json"
    else:
        raise CompareError(f"{path}: not a series folder or summary.json")

    summary: dict[str, Any] | None = None
    if summary_path.is_file():
        data = _read_json(summary_path)
        if not isinstance(data, dict):
            raise CompareError(f"{summary_path.name}: JSON root must be an object")
        fmt = data.get("format")
        if fmt is not None and fmt != REPEAT_FORMAT:
            # A single-run file passed by mistake.
            if fmt == RESULTS_FORMAT or "results" in data:
                raise CompareError(
                    f"{summary_path.name}: a single run, not a {REPEAT_FORMAT} series"
                )
            raise CompareError(f"{summary_path.name}: not a {REPEAT_FORMAT} summary")
        summary = data

    files = _iter_run_files(folder, summary)
    scores: dict[tuple[str, str, str], TaskScore] = {}
    run_sets: dict[int, set[str]] = {}
    for index, file in files:
        document = _read_results_document(file)
        set_name = _set_name_of(document, file)
        run_sets.setdefault(index, set()).add(set_name)
        for i, raw in enumerate(document.get("results") or []):
            row = _task_row(raw, i, set_name)
            if row is None:
                continue
            key = task_key(row["set"], row["id"], row["lang"])
            score = scores.get(key)
            if score is None:
                score = TaskScore(set=row["set"], id=row["id"], lang=row["lang"], passed=0, runs=0)
                scores[key] = score
            score.runs += 1
            if row["passed"]:
                score.passed += 1
            else:
                score.failing.append(row)

    n_runs = max(run_sets, default=0)
    # A series of N runs should count N even if one set missed a run: the
    # per-task ``runs`` field already records how many times that task appeared.
    if summary and isinstance(summary.get("meta"), Mapping):
        reported = summary["meta"].get("repeat")
        if type(reported) is int and reported > n_runs:
            n_runs = reported
    if not n_runs and files:
        n_runs = max(i for i, _ in files)

    model = None
    if summary and isinstance(summary.get("meta"), Mapping):
        raw_model = summary["meta"].get("model")
        if isinstance(raw_model, str) and raw_model.strip():
            model = scrub_text(raw_model.strip())
    set_names: list[str] = []
    if summary and isinstance(summary.get("meta"), Mapping):
        raw_sets = summary["meta"].get("sets")
        if isinstance(raw_sets, list):
            set_names = [str(s) for s in raw_sets if s]
    if not set_names:
        set_names = sorted({key[0] for key in scores})

    leaf = label if label else (folder.name or scrub_label(str(folder)))
    return Series(
        label=scrub_text(str(leaf)),
        runs=n_runs,
        model=model,
        tasks=scores,
        sets=set_names,
    )


# --- comparison --------------------------------------------------------------


@dataclass(frozen=True)
class ComparedTask:
    set: str
    id: str
    lang: str
    group: str
    base_passed: int
    base_runs: int
    cand_passed: int
    cand_runs: int
    types: tuple[FailureType, ...]
    failed_checks: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        kinds = [item.kind for item in self.types if item.category == "wrong_tool" and item.kind]
        return {
            "set": self.set,
            "id": self.id,
            "lang": self.lang,
            "group": self.group,
            "base": {"passed": self.base_passed, "runs": self.base_runs},
            "candidate": {"passed": self.cand_passed, "runs": self.cand_runs},
            "types": [item.category for item in self.types],
            "wrong_tool": list(dict.fromkeys(kinds)) or None,
            "failed_checks": list(self.failed_checks),
        }


@dataclass
class Comparison:
    base: Series
    candidate: Series
    worse: list[ComparedTask] = field(default_factory=list)
    better: list[ComparedTask] = field(default_factory=list)
    flicker: list[ComparedTask] = field(default_factory=list)
    only_base: int = 0
    only_candidate: int = 0
    compared: int = 0

    def group_list(self, group: str) -> list[ComparedTask]:
        if group == GROUP_STABLE_WORSE:
            return self.worse
        if group == GROUP_STABLE_BETTER:
            return self.better
        return self.flicker

    def counts(self) -> dict[str, int]:
        return {
            GROUP_STABLE_WORSE: len(self.worse),
            GROUP_STABLE_BETTER: len(self.better),
            GROUP_FLICKER: len(self.flicker),
            "compared": self.compared,
            "only_base": self.only_base,
            "only_candidate": self.only_candidate,
        }


def _types_from_failing(rows: Sequence[Mapping[str, Any]]) -> tuple[FailureType, ...]:
    found: list[FailureType] = []
    seen: set[tuple[str, str | None]] = set()
    for row in rows:
        for item in classify_task(row):
            key = (item.category, item.kind)
            if key in seen:
                continue
            seen.add(key)
            found.append(item)
    return tuple(found)


def _failed_checks_from(rows: Sequence[Mapping[str, Any]]) -> tuple[str, ...]:
    names: list[str] = []
    seen: set[str] = set()
    for row in rows:
        for name in _failed_check_names(row):
            if name in seen:
                continue
            seen.add(name)
            names.append(name)
    return tuple(names)


def _sort_key(task: ComparedTask, languages: Sequence[str]) -> tuple:
    lang_rank = languages.index(task.lang) if task.lang in languages else 1000
    return (task.set.lower(), task.set, lang_rank, task.lang, task.id)


def compare(base: Series, candidate: Series) -> Comparison:
    """Classify every task that appears on both sides."""
    result = Comparison(base=base, candidate=candidate)
    languages = tuple(getattr(_report(), "LANGUAGES", ()))
    keys = set(base.tasks) | set(candidate.tasks)
    listed: list[ComparedTask] = []
    for key in keys:
        left = base.tasks.get(key)
        right = candidate.tasks.get(key)
        if left is None:
            result.only_candidate += 1
            continue
        if right is None:
            result.only_base += 1
            continue
        result.compared += 1
        base_maj_pass = is_majority(left.passed, left.runs)
        base_maj_fail = is_majority(left.failed, left.runs)
        cand_maj_pass = is_majority(right.passed, right.runs)
        cand_maj_fail = is_majority(right.failed, right.runs)
        if base_maj_pass and cand_maj_fail:
            group = GROUP_STABLE_WORSE
            failing = right.failing
        elif base_maj_fail and cand_maj_pass:
            group = GROUP_STABLE_BETTER
            failing = left.failing
        elif flickers(left.passed, left.runs) or flickers(right.passed, right.runs):
            group = GROUP_FLICKER
            failing = right.failing or left.failing
        else:
            continue
        item = ComparedTask(
            set=left.set,
            id=left.id,
            lang=left.lang,
            group=group,
            base_passed=left.passed,
            base_runs=left.runs,
            cand_passed=right.passed,
            cand_runs=right.runs,
            types=_types_from_failing(failing),
            failed_checks=_failed_checks_from(failing),
        )
        listed.append(item)
    listed.sort(key=lambda t: _sort_key(t, languages))
    for item in listed:
        result.group_list(item.group).append(item)
    return result


def compare_paths(base_path: Path, candidate_path: Path) -> Comparison:
    return compare(load_series(base_path), load_series(candidate_path))


# --- markdown and JSON -------------------------------------------------------


def _fmt_ratio(passed: int, runs: int) -> str:
    return f"{passed} з {runs}"


def _fmt_types(task: ComparedTask) -> str:
    if not task.types:
        return ", ".join(task.failed_checks) if task.failed_checks else "—"
    return ", ".join(item.label() for item in task.types)


def _type_counts(tasks: Sequence[ComparedTask]) -> list[tuple[str, str, int]]:
    """How many tasks in this group carry each (type, language). Counts only."""
    tallies: dict[tuple[str, str], int] = {}
    for task in tasks:
        labels = [item.label() for item in task.types] or ["—"]
        for label in labels:
            key = (label, task.lang)
            tallies[key] = tallies.get(key, 0) + 1
    return sorted(tallies.items(), key=lambda kv: (kv[0][0], kv[0][1]))


def render(comparison: Comparison) -> str:
    """A Markdown report: task counts, then the tasks, each with type and language."""
    sr = _report()
    counts = comparison.counts()
    base = comparison.base
    cand = comparison.candidate
    model_bits = []
    if base.model:
        model_bits.append(f"модель бази {scrub_text(base.model)}")
    if cand.model and cand.model != base.model:
        model_bits.append(f"модель кандидата {scrub_text(cand.model)}")
    lines = [
        "# Порівняння повторів: база й кандидат",
        "",
        f"- База: {scrub_text(base.label)} ({base.runs} прогонів)",
        f"- Кандидат: {scrub_text(cand.label)} ({cand.runs} прогонів)",
        f"- Задач у порівнянні: {counts['compared']}",
    ]
    if model_bits:
        lines.append("- " + "; ".join(model_bits))
    if counts["only_base"] or counts["only_candidate"]:
        lines.append(
            f"- Лише в одній серії: {counts['only_base']} у базі, "
            f"{counts['only_candidate']} у кандидата (не порівнювались)"
        )
    lines += [
        "",
        "У звіті лише кількість задач у кожній групі. Немає висновків за часткою.",
        "",
        "## Рахунок",
        "",
        "| Група | Задач |",
        "| --- | --- |",
        f"| {GROUP_TITLE[GROUP_STABLE_WORSE]} | {counts[GROUP_STABLE_WORSE]} |",
        f"| {GROUP_TITLE[GROUP_STABLE_BETTER]} | {counts[GROUP_STABLE_BETTER]} |",
        f"| {GROUP_TITLE[GROUP_FLICKER]} | {counts[GROUP_FLICKER]} |",
        "",
    ]
    for group in GROUPS:
        tasks = comparison.group_list(group)
        lines += [f"## {GROUP_TITLE[group]}", ""]
        if not tasks:
            lines += ["Немає задач у цій групі.", ""]
            continue
        typ_rows = _type_counts(tasks)
        if typ_rows:
            lines += [
                "| Тип провалу | Мова | Задач |",
                "| --- | --- | --- |",
            ]
            lang_key = getattr(sr, "language_sort_key", lambda lang: (2, lang))
            for (label, lang), n in sorted(typ_rows, key=lambda kv: (kv[0][0], lang_key(kv[0][1]))):
                lines.append(f"| {label} | {lang} | {n} |")
            lines.append("")
        lines += [
            "| Набір | Задача | Мова | База | Кандидат | Тип провалу |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        for task in tasks:
            lines.append(
                f"| {task.set} | {scrub_text(task.id)} | {task.lang} "
                f"| {_fmt_ratio(task.base_passed, task.base_runs)} "
                f"| {_fmt_ratio(task.cand_passed, task.cand_runs)} "
                f"| {_fmt_types(task)} |"
            )
        lines.append("")
    text = "\n".join(lines)
    if not text.endswith("\n"):
        text += "\n"
    return text


def to_document(comparison: Comparison) -> dict[str, Any]:
    """Machine-readable counts and task lists. No home paths or machine names."""
    counts = comparison.counts()
    meta = {
        "base_label": comparison.base.label,
        "candidate_label": comparison.candidate.label,
        "base_runs": comparison.base.runs,
        "candidate_runs": comparison.candidate.runs,
        "base_model": comparison.base.model,
        "candidate_model": comparison.candidate.model,
    }
    for key in list(meta):
        if key.lower() in PRIVATE_META:
            meta.pop(key, None)
    return {
        "format": FORMAT,
        "version": VERSION,
        "meta": meta,
        "counts": counts,
        GROUP_STABLE_WORSE: [t.as_dict() for t in comparison.worse],
        GROUP_STABLE_BETTER: [t.as_dict() for t in comparison.better],
        GROUP_FLICKER: [t.as_dict() for t in comparison.flicker],
    }


# --- command line ------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="compare_repeats",
        description=(
            "Compare two D106 repeat series (baseline vs candidate) and list "
            "the tasks that became stably worse, stably better, or that flicker."
        ),
    )
    p.add_argument(
        "--base",
        type=Path,
        metavar="DIR",
        help="baseline series folder (or summary.json)",
    )
    p.add_argument(
        "--candidate",
        type=Path,
        metavar="DIR",
        help="candidate series folder (or summary.json)",
    )
    p.add_argument(
        "folders",
        nargs="*",
        help="baseline folder, then candidate folder (instead of --base/--candidate)",
    )
    p.add_argument(
        "-o",
        "--output",
        type=Path,
        help="also write the Markdown report to this file",
    )
    p.add_argument(
        "--json",
        type=Path,
        default=None,
        help="also write the comparison as JSON (off when omitted)",
    )
    return p


def attach_parser(parser: argparse.ArgumentParser) -> None:
    """Flags for a hook from ``smart_report`` (proposed diff; off by default)."""
    parser.add_argument(
        "--repeat-base",
        type=Path,
        default=None,
        metavar="DIR",
        help="D106 repeat series folder (baseline); use with --repeat-candidate",
    )
    parser.add_argument(
        "--repeat-candidate",
        type=Path,
        default=None,
        metavar="DIR",
        help="D106 repeat series folder (candidate); use with --repeat-base",
    )


def _paths_from_args(args: argparse.Namespace) -> tuple[Path, Path]:
    base = getattr(args, "base", None) or getattr(args, "repeat_base", None)
    cand = getattr(args, "candidate", None) or getattr(args, "repeat_candidate", None)
    folders = list(getattr(args, "folders", None) or [])
    if folders:
        if base is not None or cand is not None:
            raise CompareError("pass either positional folders or --base/--candidate, not a mix")
        if len(folders) != 2:
            raise CompareError("need a baseline folder and a candidate folder")
        base, cand = Path(folders[0]), Path(folders[1])
    if base is None or cand is None:
        raise CompareError("need a baseline and a candidate series")
    return Path(base), Path(cand)


def run_comparison(
    base: Path, candidate: Path, *, output: Path | None, json_path: Path | None
) -> str:
    comparison = compare_paths(base, candidate)
    text = render(comparison)
    if output is not None:
        output = Path(output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text, encoding="utf-8")
    if json_path is not None:
        json_path = Path(json_path)
        json_path.parent.mkdir(parents=True, exist_ok=True)
        document = to_document(comparison)
        json_path.write_text(
            json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    return text


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if (
        not args.folders
        and args.base is None
        and args.candidate is None
        and args.json is None
        and args.output is None
    ):
        parser.print_help(sys.stderr)
        return 2
    try:
        base, cand = _paths_from_args(args)
        text = run_comparison(base, cand, output=args.output, json_path=args.json)
    except CompareError as exc:
        print(f"compare_repeats: {exc}", file=sys.stderr)
        return 1
    sys.stdout.write(text)
    if args.output is not None:
        print(f"Report: {args.output}", file=sys.stderr)
    if args.json is not None:
        print(f"JSON: {args.json}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
