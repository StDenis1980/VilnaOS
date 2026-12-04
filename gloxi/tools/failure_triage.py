#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Atlas of why agent and dialog tasks failed, across models (D108).

    python3 tools/failure_triage.py FILE_OR_DIR [FILE_OR_DIR ...]
    python3 tools/failure_triage.py --output atlas.md --json atlas.json runs/

Input is one or more D104 ``*.results.json`` files, folders that contain
them, or D106 repeat series (``summary.json`` plus ``runs/00N/``). The
report is a table of category × language × set for each model, then the
tasks that failed in every model (candidates for a code fix) and those
that failed in only one.

Classification is per step. The public functions ``classify_record``,
``classify_task``, ``classify`` and ``triage_task`` are the hook D107
looks for. ``wrong_tool`` is split into ``not_offered`` (the picker did
not offer the function) and ``offered_other`` (the function was offered,
the model took another).

This module does not copy ``results.py``, ``repeat.py``,
``compare_repeats.py`` or ``smart_report.py``. It imports ``smart_report``
for language and scrubbing, and imports ``gloxi.bench.results`` (or
``repeat``) to read a run when those modules are already in the tree;
otherwise it reads the same JSON itself.

Python standard library only. The report carries no machine names, user
names, home paths, or full prompts and answers.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

FORMAT = "gloxi-failure-triage"
VERSION = 1
RESULTS_FORMAT = "gloxi-bench-results"
REPEAT_FORMAT = "gloxi-bench-repeat"
RESULTS_SUFFIX = ".results.json"

# Default sets of this atlas. Mail and the other benches are skipped unless
# the caller names them with --sets.
DEFAULT_SETS: tuple[str, ...] = ("agent", "dialog")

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

# Check names used in D104 JSON → D108 categories.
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

KIND_TITLE = {
    WRONG_TOOL_NOT_OFFERED: "не запропоновано",
    WRONG_TOOL_OFFERED_OTHER: "запропоновано, модель взяла іншу",
    WRONG_TOOL_UNKNOWN: "невідомо: немає списку запропонованих",
}

UNKNOWN_MODEL = "—"
MAX_FILE_BYTES = 32 * 1024 * 1024
MAX_WALK_FILES = 2000
MAX_WALK_DEPTH = 8

_STEP_PREFIX = re.compile(r"^step\d+:")
_RUN_FOLDER = re.compile(r"^\d+$")
EXPECTED_KEYS = ("expected_tool", "expected", "want_tool")
PRIVATE_META = frozenset(
    {"hostname", "username", "host", "user", "machine_name", "nodename", "home", "path"}
)


class TriageError(Exception):
    """A results file could not be read, or the atlas could not be built."""


# --- optional neighbours (D104 / D106 / smart_report), never required --------
# smart_report itself is in this folder on main; we import it, we do not copy.


def _load_tool(name: str) -> Any | None:
    """A module from this folder (``tools/name.py``), if the file exists."""
    here = Path(__file__).resolve().parent
    if name in sys.modules and hasattr(sys.modules[name], "__file__"):
        existing = sys.modules[name]
        path = getattr(existing, "__file__", None)
        if path and Path(path).resolve().parent == here:
            return existing
    path = here / f"{name}.py"
    if not path.is_file():
        return None
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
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
        raise TriageError("cannot import tools/smart_report.py")
    return module


def _optional_pkg(name: str) -> Any | None:
    try:
        return __import__(name, fromlist=["*"])
    except ImportError:
        return None


def _results_mod() -> Any | None:
    return _optional_pkg("gloxi.bench.results")


def _repeat_mod() -> Any | None:
    return _optional_pkg("gloxi.bench.repeat")


def _report() -> Any:
    return _smart_report()


def scrub_text(value: str) -> str:
    return str(_report().scrub_text(value))


def scrub_label(value: str) -> str:
    return str(_report().scrub_label(value))


def language_of(raw: Mapping[str, Any], task_id: str) -> str:
    return str(_report().language_of(raw, task_id))


def language_sort_key(lang: str) -> tuple[int, str]:
    fn = getattr(_report(), "language_sort_key", None)
    if callable(fn):
        return tuple(fn(lang))
    return (0, lang)


def _as_bool(value: object) -> bool | None:
    fn = getattr(_report(), "as_bool", None)
    if callable(fn):
        return fn(value)
    return value if isinstance(value, bool) else None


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


def _set_sort_key(name: str) -> tuple[int, str]:
    if name in DEFAULT_SETS:
        return (0, str(DEFAULT_SETS.index(name)))
    return (1, name)


# --- classifier (public; D107 will pick this up after the merge) -------------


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


def classify_record(record: Mapping[str, Any]) -> list[FailureType]:
    """D108 categories for one failed task or step."""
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
    for name in _failed_check_names(record):
        category = CHECK_TO_CATEGORY.get(name)
        if category is None:
            continue
        if category == "wrong_tool":
            add(category, _wrong_tool_kind(record, expected))
        else:
            add(category)
    if _is_no_answer(record):
        add("no_answer")
    return found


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


# Aliases D107 also looks for (classify_record is tried first).
classify = classify_record
triage_task = classify_task


def _merge_types(groups: Iterable[Iterable[FailureType]]) -> list[FailureType]:
    found: list[FailureType] = []
    seen: set[tuple[str, str | None]] = set()
    for group in groups:
        for item in group:
            key = (item.category, item.kind)
            if key in seen:
                continue
            seen.add(key)
            found.append(item)
    return found


def _type_sort_key(item: FailureType) -> tuple[int, int, str]:
    cat = CATEGORIES.index(item.category) if item.category in CATEGORIES else 99
    kind = WRONG_TOOL_KINDS.index(item.kind) if item.kind in WRONG_TOOL_KINDS else 99
    return (cat, kind, item.category)


# --- loading D104 JSON and D106 series ---------------------------------------


def _confined(path: Path, root: Path) -> Path:
    """Refuse a path that would read outside ``root``."""
    root = Path(root).resolve()
    raw = Path(path)
    target = raw if raw.is_absolute() else (root / raw)
    try:
        resolved = target.resolve()
        resolved.relative_to(root)
    except (ValueError, OSError) as exc:
        raise TriageError(
            f"refusing a path outside the input folder: {scrub_text(str(path))}"
        ) from exc
    return resolved


def _check_size(path: Path) -> None:
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise TriageError(f"{path.name}: cannot read: {exc}") from exc
    if size > MAX_FILE_BYTES:
        raise TriageError(f"{path.name}: file is too large")


def _read_json(path: Path) -> Any:
    _check_size(path)
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise TriageError(f"{path.name}: cannot read: {exc}") from exc
    except (json.JSONDecodeError, ValueError, RecursionError, UnicodeError) as exc:
        raise TriageError(f"{path.name}: invalid JSON: {exc}") from exc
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
            raise TriageError(_one_message(path, exc)) from exc
        if not isinstance(data, dict):
            raise TriageError(f"{path.name}: not a results object")
        return data
    if not isinstance(data, dict):
        raise TriageError(f"{path.name}: JSON root must be an object")
    if data.get("format") == REPEAT_FORMAT:
        raise TriageError(f"{path.name}: this is a repeat summary, not a run")
    if not isinstance(data.get("results"), list):
        raise TriageError(f"{path.name}: not a gloxi-bench results object")
    fmt = data.get("format")
    if fmt is not None and fmt != RESULTS_FORMAT:
        raise TriageError(f"{path.name}: not a {RESULTS_FORMAT} file")
    return data


def _set_name_of(data: Mapping[str, Any], path: Path) -> str:
    meta = data.get("meta")
    if isinstance(meta, Mapping):
        for key in ("set", "tasks", "suite"):
            value = meta.get(key)
            if isinstance(value, str) and value.strip():
                if key == "tasks" and ("," in value or " " in value.strip()):
                    continue
                return value.strip()
    name = path.name
    stem = name[: -len(RESULTS_SUFFIX)] if name.endswith(RESULTS_SUFFIX) else path.stem
    return stem or "set"


def _model_of(data: Mapping[str, Any], fallback: str | None = None) -> str:
    meta = data.get("meta")
    raw: object = None
    if isinstance(meta, Mapping):
        raw = meta.get("model")
    if isinstance(raw, str) and raw.strip():
        return scrub_text(raw.strip())
    if fallback:
        return fallback
    return UNKNOWN_MODEL


def _is_repeat_data(data: object) -> bool:
    return isinstance(data, dict) and data.get("format") == REPEAT_FORMAT


def _looks_like_series(folder: Path) -> bool:
    summary = folder / "summary.json"
    if summary.is_file():
        try:
            data = _read_json(summary)
        except TriageError:
            data = None
        if _is_repeat_data(data):
            return True
    runs = folder / "runs"
    if not runs.is_dir():
        return False
    try:
        children = list(runs.iterdir())
    except OSError:
        return False
    return any(child.is_dir() and _RUN_FOLDER.match(child.name) for child in children)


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
                    raise TriageError(f"run {index}: missing file {target.name}")
                seen.add(target)
                found.append((index, target))
        if found:
            return found
    runs_dir = folder / "runs"
    if not runs_dir.is_dir():
        raise TriageError(f"{folder.name}: no summary.json runs and no runs/ folder")
    for child in sorted(runs_dir.iterdir(), key=lambda p: p.name):
        if not child.is_dir() or not _RUN_FOLDER.match(child.name):
            continue
        index = int(child.name)
        try:
            entries = list(child.iterdir())
        except OSError:
            continue
        for file in sorted(entries, key=lambda p: p.name):
            if not file.is_file():
                continue
            if file.name.endswith(RESULTS_SUFFIX) or file.suffix == ".json":
                if file.name == "summary.json":
                    continue
                try:
                    target = _confined(file, folder)
                except TriageError:
                    continue
                if target in seen:
                    continue
                seen.add(target)
                found.append((index, target))
    if not found:
        raise TriageError(f"{folder.name}: no run results in runs/")
    return found


def _task_row(raw: object, set_name: str) -> dict[str, Any] | None:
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


@dataclass
class Observation:
    """One task row from one run file, without the prompt or the answer."""

    model: str
    set: str
    id: str
    lang: str
    passed: bool
    types: list[FailureType]


def _observations_from_document(
    data: Mapping[str, Any], path: Path, *, model: str
) -> list[Observation]:
    set_name = _set_name_of(data, path)
    out: list[Observation] = []
    for raw in data.get("results") or []:
        row = _task_row(raw, set_name)
        if row is None:
            continue
        types = classify_task(row) if row["passed"] is False else []
        out.append(
            Observation(
                model=model,
                set=row["set"],
                id=row["id"],
                lang=row["lang"],
                passed=row["passed"],
                types=types,
            )
        )
    return out


def _from_results_file(path: Path, *, model_hint: str | None = None) -> list[Observation]:
    data = _read_results_document(path)
    model = _model_of(data, model_hint)
    return _observations_from_document(data, path, model=model)


def _from_series(path: Path) -> list[Observation]:
    path = Path(path)
    if path.is_file():
        folder = path.parent
        summary_path = path
    elif path.is_dir():
        folder = path
        summary_path = path / "summary.json"
    else:
        raise TriageError(f"{path}: not a series folder or summary.json")
    try:
        folder = folder.resolve()
    except OSError as exc:
        raise TriageError(f"{path}: cannot read: {exc}") from exc
    summary: dict[str, Any] | None = None
    if summary_path.is_file():
        data = _read_json(summary_path)
        if not isinstance(data, dict):
            raise TriageError(f"{summary_path.name}: JSON root must be an object")
        fmt = data.get("format")
        if fmt is not None and fmt != REPEAT_FORMAT:
            if fmt == RESULTS_FORMAT or "results" in data:
                raise TriageError(f"{summary_path.name}: this is a run file, not a series")
            raise TriageError(f"{summary_path.name}: not a {REPEAT_FORMAT} file")
        if fmt == REPEAT_FORMAT or fmt is None:
            summary = data
    files = _iter_run_files(folder, summary)
    hint = _model_of(summary or {}, None)
    out: list[Observation] = []
    for _index, file in files:
        out.extend(_from_results_file(file, model_hint=hint or None))
    return out


def _iter_dirs_confined(root: Path) -> Iterable[tuple[Path, list[str], list[str]]]:
    root = root.resolve()
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        current = Path(dirpath)
        try:
            resolved = current.resolve()
            resolved.relative_to(root)
        except (ValueError, OSError):
            dirnames.clear()
            continue
        depth = len(resolved.relative_to(root).parts)
        if depth >= MAX_WALK_DEPTH:
            dirnames.clear()
        dirnames[:] = sorted(dirnames)
        yield resolved, dirnames, filenames


def _from_tree(folder: Path) -> list[Observation]:
    folder = folder.resolve()
    if _looks_like_series(folder):
        return _from_series(folder)
    out: list[Observation] = []
    seen = 0
    for current, dirnames, filenames in _iter_dirs_confined(folder):
        # A nested series is loaded as a whole; do not walk its runs/.
        if current != folder and _looks_like_series(current):
            out.extend(_from_series(current))
            dirnames.clear()
            continue
        for name in sorted(filenames):
            if not name.endswith(RESULTS_SUFFIX):
                continue
            seen += 1
            if seen > MAX_WALK_FILES:
                raise TriageError(f"{folder.name}: too many results files")
            file = current / name
            try:
                target = _confined(file, folder)
            except TriageError:
                continue
            if not target.is_file():
                continue
            try:
                out.extend(_from_results_file(target))
            except TriageError:
                # A stray JSON next to real results is skipped when walking.
                continue
    if not out:
        raise TriageError(f"{folder.name}: no {RESULTS_SUFFIX} files or repeat series")
    return out


def collect(path: Path) -> list[Observation]:
    """All task observations under a user-supplied file or folder."""
    raw = Path(path)
    if not raw.exists():
        raise TriageError(f"{scrub_text(str(path))}: not found")
    try:
        target = raw.resolve()
    except OSError as exc:
        raise TriageError(f"{scrub_text(str(path))}: cannot read: {exc}") from exc
    if target.is_file():
        # A summary.json is a series; a results file is a single run.
        try:
            data = _read_json(target)
        except TriageError:
            data = None
        if target.name == "summary.json" or _is_repeat_data(data):
            if target.name.endswith(RESULTS_SUFFIX) and target.name != "summary.json":
                raise TriageError(f"{target.name}: this is a repeat summary, not a run")
            return _from_series(target)
        return _from_results_file(target)
    if not target.is_dir():
        raise TriageError(f"{scrub_text(str(path))}: not a file or folder")
    return _from_tree(target)


# --- atlas -------------------------------------------------------------------


@dataclass
class TaskScore:
    """How often one task (set, id, language) passed for one model."""

    set: str
    id: str
    lang: str
    passed: int
    runs: int
    types: list[FailureType] = field(default_factory=list)

    @property
    def failed(self) -> int:
        return self.runs - self.passed

    def majority_failed(self) -> bool:
        return is_majority(self.failed, self.runs)

    def majority_passed(self) -> bool:
        return is_majority(self.passed, self.runs)


@dataclass
class ModelAtlas:
    """The failing tasks of one model, across its runs."""

    model: str
    runs: int
    tasks: dict[tuple[str, str, str], TaskScore]
    sets: list[str]
    languages: list[str]

    def failing(self) -> list[TaskScore]:
        return [t for t in self._ordered() if t.majority_failed()]

    def flickering(self) -> list[TaskScore]:
        return [t for t in self._ordered() if flickers(t.passed, t.runs)]

    def _ordered(self) -> list[TaskScore]:
        return sorted(
            self.tasks.values(),
            key=lambda t: (_set_sort_key(t.set), t.id, language_sort_key(t.lang)),
        )


@dataclass
class CrossTask:
    """One task compared across the models that ran it."""

    set: str
    id: str
    lang: str
    failing_models: list[str]
    passing_models: list[str]
    types: list[FailureType]
    by_model: dict[str, TaskScore]


@dataclass
class Atlas:
    """The full triage: per-model tables and the cross-model lists."""

    models: list[ModelAtlas]
    sets: list[str]
    languages: list[str]
    all_models: list[CrossTask]
    one_model: list[CrossTask]
    some_models: list[CrossTask]
    skipped_sets: list[str]


def _wanted_sets(requested: Sequence[str] | None) -> set[str] | None:
    if requested is None:
        return set(DEFAULT_SETS)
    names = [n.strip() for n in requested if n and n.strip()]
    return set(names) if names else set(DEFAULT_SETS)


def _filter_obs(rows: Sequence[Observation], wanted: set[str] | None) -> list[Observation]:
    if wanted is None:
        return list(rows)
    return [row for row in rows if row.set in wanted]


def _build_model(name: str, rows: Sequence[Observation]) -> ModelAtlas:
    tasks: dict[tuple[str, str, str], TaskScore] = {}
    # Each observation is one run of one task. Duplicates count separately.
    for row in rows:
        key = task_key(row.set, row.id, row.lang)
        score = tasks.get(key)
        if score is None:
            score = TaskScore(set=row.set, id=row.id, lang=row.lang, passed=0, runs=0)
            tasks[key] = score
        score.runs += 1
        if row.passed:
            score.passed += 1
        elif row.types:
            score.types = _merge_types([score.types, row.types])
    # How many distinct run files contributed? We only have a flat list, so
    # "runs" on the model is the maximum of per-task run counts.
    run_count = max((t.runs for t in tasks.values()), default=0)
    sets = sorted({t.set for t in tasks.values()}, key=_set_sort_key)
    langs = sorted({t.lang for t in tasks.values()}, key=language_sort_key)
    return ModelAtlas(model=name, runs=run_count, tasks=tasks, sets=sets, languages=langs)


def _cross_tasks(models: Sequence[ModelAtlas]) -> tuple[list[CrossTask], ...]:
    keys: set[tuple[str, str, str]] = set()
    for model in models:
        keys.update(model.tasks)
    all_models: list[CrossTask] = []
    one_model: list[CrossTask] = []
    some_models: list[CrossTask] = []
    for key in keys:
        by_model: dict[str, TaskScore] = {}
        failing: list[str] = []
        passing: list[str] = []
        for model in models:
            score = model.tasks.get(key)
            if score is None:
                continue
            by_model[model.model] = score
            if score.majority_failed():
                failing.append(model.model)
            else:
                passing.append(model.model)
        if len(by_model) < 2:
            continue
        types = _merge_types(by_model[name].types for name in failing)
        types = sorted(types, key=_type_sort_key)
        item = CrossTask(
            set=key[0],
            id=key[1],
            lang=key[2],
            failing_models=failing,
            passing_models=passing,
            types=types,
            by_model=by_model,
        )
        if failing and not passing:
            all_models.append(item)
        elif len(failing) == 1 and passing:
            one_model.append(item)
        elif failing and passing:
            some_models.append(item)

    def order(items: list[CrossTask]) -> list[CrossTask]:
        return sorted(
            items,
            key=lambda t: (_set_sort_key(t.set), t.id, language_sort_key(t.lang)),
        )

    return order(all_models), order(one_model), order(some_models)


def build_atlas(rows: Sequence[Observation], *, sets: Sequence[str] | None = None) -> Atlas:
    wanted = _wanted_sets(sets)
    kept = _filter_obs(rows, wanted)
    skipped = sorted({row.set for row in rows if wanted and row.set not in wanted})
    if not kept:
        raise TriageError("no tasks in the selected sets")
    by_model: dict[str, list[Observation]] = {}
    for row in kept:
        by_model.setdefault(row.model, []).append(row)
    models = [_build_model(name, by_model[name]) for name in sorted(by_model)]
    all_models, one_model, some_models = _cross_tasks(models)
    set_names = sorted({t.set for m in models for t in m.tasks.values()}, key=_set_sort_key)
    langs = sorted({t.lang for m in models for t in m.tasks.values()}, key=language_sort_key)
    return Atlas(
        models=models,
        sets=set_names,
        languages=langs,
        all_models=all_models,
        one_model=one_model,
        some_models=some_models,
        skipped_sets=skipped,
    )


def triage_paths(paths: Sequence[Path], *, sets: Sequence[str] | None = None) -> Atlas:
    rows: list[Observation] = []
    if not paths:
        raise TriageError("no input files")
    for path in paths:
        rows.extend(collect(Path(path)))
    return build_atlas(rows, sets=sets)


# --- rendering ---------------------------------------------------------------


def _type_labels(types: Sequence[FailureType]) -> str:
    if not types:
        return "—"
    return ", ".join(item.label() for item in types)


def _cell(count: int) -> str:
    return str(count)


def _table_rows(model: ModelAtlas, set_name: str) -> tuple[list[str], list[list[str]]]:
    langs = [lang for lang in model.languages]
    # A category row is either a plain category or a wrong_tool kind.
    labels: list[tuple[str, str | None, str]] = []
    for category in CATEGORIES:
        if category == "wrong_tool":
            for kind in WRONG_TOOL_KINDS:
                labels.append((category, kind, FailureType(category, kind).label()))
        else:
            labels.append((category, None, category))
    failing = [t for t in model.failing() if t.set == set_name]
    header = ["Категорія", *langs, "разом"]
    body: list[list[str]] = []
    for category, kind, title in labels:
        counts = []
        total = 0
        for lang in langs:
            n = sum(
                1
                for t in failing
                if t.lang == lang
                and any(x.category == category and x.kind == kind for x in t.types)
            )
            counts.append(n)
            total += n
        body.append([title, *(_cell(n) for n in counts), _cell(total)])
    return header, body


def unknown_wrong_tool(model: ModelAtlas, set_name: str) -> int:
    """Failing tasks of ``set_name`` whose ``wrong_tool`` kind cannot be told."""
    return sum(
        1
        for t in model.failing()
        if t.set == set_name
        and any(x.category == "wrong_tool" and x.kind == WRONG_TOOL_UNKNOWN for x in t.types)
    )


def _md_table(header: Sequence[str], rows: Sequence[Sequence[str]]) -> list[str]:
    lines = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join("---" for _ in header) + " |",
    ]
    for row in rows:
        lines.append("| " + " | ".join(row) + " |")
    return lines


def render(atlas: Atlas) -> str:
    """Markdown atlas. No home paths, machine names, prompts or answers."""
    lines: list[str] = ["# Атлас провалів", ""]
    model_names = [m.model for m in atlas.models]
    lines.append(f"- Моделей: {len(atlas.models)} ({', '.join(model_names)})")
    lines.append(f"- Набори: {', '.join(atlas.sets) if atlas.sets else '—'}")
    if atlas.skipped_sets:
        lines.append("- Пропущено набори (не agent/dialog): " + ", ".join(atlas.skipped_sets))
    lines.append(
        "- У клітинках таблиці — кількість задач, що падають у більшості "
        "прогонів цієї моделі й мають цю категорію. Одна задача може бути "
        "в кількох рядках. Це штуки задач, не відсотки."
    )
    lines.append(
        "- `wrong_tool` розрізняє «не запропоновано» (провал вибору функцій) "
        "і «запропоновано, модель взяла іншу» (провал моделі). Коли в результатах "
        "немає списку запропонованих функцій, задача йде в окремий рядок "
        "«невідомо: немає списку запропонованих» і не рахується як провал вибору."
    )
    lines.append("")
    for model in atlas.models:
        lines.append(f"## Модель {model.model}")
        lines.append("")
        failed = len(model.failing())
        flicker = len(model.flickering())
        lines.append(
            f"Прогонів: {model.runs}. Задач: {len(model.tasks)}, "
            f"падають у більшості: {failed}, мерехтять: {flicker}."
        )
        lines.append("")
        for set_name in model.sets:
            lines.append(f"### Набір {set_name}")
            lines.append("")
            header, body = _table_rows(model, set_name)
            unknown = unknown_wrong_tool(model, set_name)
            if unknown:
                lines.append(
                    f"Увага: у {unknown} задач(і) з `wrong_tool` немає списку запропонованих "
                    "функцій (старіший файл або прогін без лічильника). Для них не видно, "
                    "чи підвів вибір функцій, чи модель; вони в рядку "
                    f"«{FailureType('wrong_tool', WRONG_TOOL_UNKNOWN).label()}»."
                )
                lines.append("")
            lines.extend(_md_table(header, body))
            lines.append("")
    lines.append("## Падають у всіх моделях")
    lines.append("")
    lines.append(
        "Кандидати на виправлення кодом: задача провалилась у більшості "
        "прогонів кожної моделі, яка її ганяла (щонайменше дві моделі)."
    )
    lines.append("")
    lines.append(f"Задач: {len(atlas.all_models)}.")
    lines.append("")
    if atlas.all_models:
        lines.extend(
            _md_table(
                ["Набір", "id", "мова", "моделі", "типи"],
                [
                    [
                        t.set,
                        scrub_text(t.id),
                        t.lang,
                        ", ".join(t.failing_models),
                        _type_labels(t.types),
                    ]
                    for t in atlas.all_models
                ],
            )
        )
        lines.append("")
    lines.append("## Падають лише в одній моделі")
    lines.append("")
    lines.append(
        "Провалилась у більшості прогонів рівно однієї моделі; принаймні "
        "ще одна модель її ганяла і не дала більшості провалів."
    )
    lines.append("")
    lines.append(f"Задач: {len(atlas.one_model)}.")
    lines.append("")
    if atlas.one_model:
        lines.extend(
            _md_table(
                ["Набір", "id", "мова", "модель, що падає", "типи", "інші моделі"],
                [
                    [
                        t.set,
                        scrub_text(t.id),
                        t.lang,
                        ", ".join(t.failing_models),
                        _type_labels(t.types),
                        ", ".join(t.passing_models) or "—",
                    ]
                    for t in atlas.one_model
                ],
            )
        )
        lines.append("")
    if atlas.some_models:
        lines.append("## Падають у кількох, але не в усіх")
        lines.append("")
        lines.append(
            "Провалилась у більшості прогонів більш ніж однієї моделі, "
            "але принаймні в одній іншій більшості провалів немає. "
            "Це не кандидати на виправлення кодом."
        )
        lines.append("")
        lines.append(f"Задач: {len(atlas.some_models)}.")
        lines.append("")
        lines.extend(
            _md_table(
                ["Набір", "id", "мова", "падають", "не падають", "типи"],
                [
                    [
                        t.set,
                        scrub_text(t.id),
                        t.lang,
                        ", ".join(t.failing_models),
                        ", ".join(t.passing_models) or "—",
                        _type_labels(t.types),
                    ]
                    for t in atlas.some_models
                ],
            )
        )
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _type_payload(item: FailureType) -> dict[str, str]:
    payload = {"category": item.category}
    if item.kind:
        payload["kind"] = item.kind
    return payload


def _without_private(meta: Mapping[str, Any]) -> dict[str, Any]:
    """Drop keys that would name a machine, a user or a home path."""
    return {k: v for k, v in meta.items() if k.lower() not in PRIVATE_META}


def to_document(atlas: Atlas) -> dict[str, Any]:
    """Machine-readable counts and task lists. No home paths or machine names."""

    def task_payload(task: CrossTask) -> dict[str, Any]:
        return {
            "set": task.set,
            "id": scrub_text(task.id),
            "lang": task.lang,
            "failing_models": list(task.failing_models),
            "passing_models": list(task.passing_models),
            "types": [_type_payload(t) for t in task.types],
        }

    models = []
    for model in atlas.models:
        table: dict[str, dict[str, dict[str, int]]] = {}
        for set_name in model.sets:
            by_lang: dict[str, dict[str, int]] = {}
            for lang in model.languages:
                cells: dict[str, int] = {}
                for t in model.failing():
                    if t.set != set_name or t.lang != lang:
                        continue
                    for item in t.types:
                        key = item.label()
                        cells[key] = cells.get(key, 0) + 1
                if cells:
                    by_lang[lang] = cells
            table[set_name] = by_lang
        models.append(
            {
                "model": model.model,
                "runs": model.runs,
                "tasks": len(model.tasks),
                "failed": len(model.failing()),
                "flicker": len(model.flickering()),
                "sets": list(model.sets),
                "languages": list(model.languages),
                "table": table,
            }
        )
    return {
        "format": FORMAT,
        "version": VERSION,
        "meta": _without_private(
            {
                "models": [m.model for m in atlas.models],
                "sets": list(atlas.sets),
                "languages": list(atlas.languages),
                "skipped_sets": list(atlas.skipped_sets),
            }
        ),
        "models": models,
        "all_models": [task_payload(t) for t in atlas.all_models],
        "one_model": [task_payload(t) for t in atlas.one_model],
        "some_models": [task_payload(t) for t in atlas.some_models],
        "counts": {
            "models": len(atlas.models),
            "all_models": len(atlas.all_models),
            "one_model": len(atlas.one_model),
            "some_models": len(atlas.some_models),
        },
    }


# --- CLI ---------------------------------------------------------------------


def _parse_sets(raw: str | None) -> list[str] | None:
    if raw is None:
        return None
    return [part.strip() for part in raw.split(",") if part.strip()]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Atlas of why agent and dialog tasks failed, across models. "
            "Reads D104 results JSON (and D106 repeat series)."
        )
    )
    parser.add_argument(
        "paths",
        nargs="+",
        type=Path,
        help="results JSON files, folders, or D106 series folders",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="write Markdown here instead of stdout",
    )
    parser.add_argument(
        "--json",
        dest="json_path",
        type=Path,
        default=None,
        help="also write a machine-readable JSON document",
    )
    parser.add_argument(
        "--sets",
        default=None,
        help="comma-separated sets to include (default: agent,dialog)",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        atlas = triage_paths(args.paths, sets=_parse_sets(args.sets))
        text = render(atlas)
        if args.output is not None:
            args.output.write_text(text, encoding="utf-8")
        else:
            sys.stdout.write(text)
        if args.json_path is not None:
            payload = to_document(atlas)
            args.json_path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
    except TriageError as exc:
        print(f"failure_triage: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
