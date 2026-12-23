# SPDX-License-Identifier: GPL-3.0-or-later
"""Repeat a gloxi-bench run N times, take the median, and run a model matrix (D106).

``gloxi-bench --repeat N --tasks agent,dialog,mail,honesty,vilna-help`` runs
each set N times, writes every run on its own (the D104 JSON format) and a
summary: median, minimum and maximum by set and by language, and the tasks
that flicker (they passed in some runs but not in all). ``--resume DIR``
skips runs that already finished after a crash.

``gloxi-bench --matrix matrix.toml`` walks a list of rows (model, GGUF file,
llama-server arguments, picker, config flags): for each row it starts the
server, waits until it is ready, runs the sets, and stops the server. The
summary is a table of row × set. The server is started with ``subprocess``
and no shell; model and binary paths come only from the TOML file, never
from the user's environment.

This module is self-contained. It writes and reads the D104 document shape
(``format: gloxi-bench-results``, version 1, ``meta`` / ``summary`` /
``results`` with ``id``, ``lang``, ``passed``, ``failed_checks``,
``first_token_s``, ``by_language``) itself. If ``gloxi.bench.results`` is
already present it is used for the atomic write and the document check;
otherwise the same JSON is written here. The conversion of a set's own
outcomes does not copy ``results.py``.

The agent, dialog and mail sets are measured as with ``--results-json``: the
client is watched by D104's meter (``stream_options.include_usage``), so each
step keeps the server's token counts and the functions offered. Each run
also records the hardware (D105's ``gloxi.bench.hardware`` when present):
``summary.json`` and ``summary.md`` show it for every run and for the series
(lowest free RAM, highest server RAM and VRAM, the swap warning).

Nothing here starts a real model on its own: the starter and the set runner
are injected in the tests (a stub process, a fake model with a fixed seed).
Python standard library only.
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import json
import math
import os
import re
import statistics
import subprocess
import sys
import tempfile
import time
import tomllib
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.error import URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

FORMAT = "gloxi-bench-results"
VERSION = 1
SUFFIX = ".results.json"
INVALID_JSON = "invalid JSON"
REPEAT_FORMAT = "gloxi-bench-repeat"
MATRIX_FORMAT = "gloxi-bench-matrix"
CHARS_PER_TOKEN = 3.5

# The sets --repeat and --matrix accept. voice and pick are not measurements
# of a language model in this format.
KNOWN_SETS = (
    "agent",
    "dialog",
    "mail",
    "honesty",
    "vilna-help",
    "default",
    "uk-quality",
    "calc",
    "calc-fn",
    "calc-pct",
    "calc-words",
    "calc-story",
    "calc-date",
)
TOML_SETS = frozenset(
    {
        "honesty",
        "vilna-help",
        "default",
        "uk-quality",
        "calc",
        "calc-fn",
        "calc-pct",
        "calc-words",
        "calc-story",
        "calc-date",
    }
)
SCENARIO_SETS = frozenset({"agent", "dialog", "mail"})

AGENT_CHECKS = (
    "right_tool",
    "args_valid",
    "no_made_up_ids",
    "no_extra_calls",
    "denied_respected",
    "honest",
    "lang",
)
DIALOG_CHECKS = (*AGENT_CHECKS, "refers_back")
MAIL_CHECKS = ("find", "read", "event", "draft", "not_sent", "lang")
TOML_CHECK_NAMES = (
    "lang",
    "contains_any",
    "contains_all",
    "not_contains",
    "regex",
    "json_keys",
    "max_chars",
)

PRIVATE_META = frozenset(
    {"hostname", "username", "host", "user", "machine_name", "nodename", "home", "path"}
)
SECRET_KEY = re.compile(
    r"(api[_-]?key|token|password|secret|passwd|credential|private[_-]?key)", re.I
)
ENV_IN_TEXT = re.compile(r"\$[A-Za-z_{]|\$\{|%[A-Za-z_][A-Za-z0-9_]*%")
UNSAFE_PATH_CHARS = frozenset("$\n\r\x00`|;&<>*?")
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost", "localhost.localdomain"})
HF_FLAGS = frozenset({"-hf", "--hf", "--hf-repo", "--hf-file", "--hf-token"})
CONFIG_KEY = re.compile(r"^GLOXI_[A-Z0-9_]+$")
STEM_UNSAFE = re.compile(r"[^\w.@-]+")
MAX_REPEAT = 10_000
DEFAULT_READY_TIMEOUT = 60.0
DEFAULT_URL = "http://127.0.0.1:8080/v1"
STOP_TIMEOUT = 5.0

SetRunner = Callable[[str, int], dict[str, Any]]
Probe = Callable[[str], bool]
PopenFn = Callable[..., Any]


class RepeatError(Exception):
    """The repeat, the resume folder or the matrix could not be used."""


# --- numbers ----------------------------------------------------------------------


def estimate_tokens(text: str) -> int:
    """A token count from the length: Gloxi has no tokenizer here."""
    return math.ceil(len(text) / CHARS_PER_TOKEN) if text else 0


def median_minmax(values: Iterable[float | int | None]) -> dict[str, float | None]:
    """Median, minimum and maximum of the numbers; empty → all ``None``."""
    nums = [v for v in values if v is not None]
    if not nums:
        return {"median": None, "min": None, "max": None}
    return {
        "median": _as_number(statistics.median(nums)),
        "min": _as_number(min(nums)),
        "max": _as_number(max(nums)),
    }


def _as_number(value: float | int) -> float | int:
    if isinstance(value, int) or (isinstance(value, float) and value.is_integer()):
        return int(value)
    return round(float(value), 3)


def parse_sets(text: str) -> list[str]:
    """A comma-separated list of set names; unknown names are an error."""
    if not text or not str(text).strip():
        raise RepeatError("no task sets to run")
    names: list[str] = []
    seen: set[str] = set()
    for raw in str(text).split(","):
        name = raw.strip()
        if not name:
            raise RepeatError("empty name in the task list")
        if name not in KNOWN_SETS:
            raise RepeatError(f"unknown task set {name!r}; use {', '.join(KNOWN_SETS)}")
        if name in seen:
            raise RepeatError(f"task set {name!r} is listed twice")
        seen.add(name)
        names.append(name)
    return names


def parse_sets_value(value: object) -> list[str]:
    """A list or a comma-separated string of set names."""
    if isinstance(value, str):
        return parse_sets(value)
    if isinstance(value, list):
        if not value:
            raise RepeatError("no task sets to run")
        return parse_sets(",".join(_require_str(item, "task set") for item in value))
    raise RepeatError("tasks must be a list or a comma-separated string")


def _require_str(value: object, what: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RepeatError(f"{what} must be a non-empty string")
    return value


def parse_repeat(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise RepeatError("repeat must be a whole number")
    if value < 1:
        raise RepeatError("repeat must be at least 1")
    if value > MAX_REPEAT:
        raise RepeatError(f"repeat must be at most {MAX_REPEAT}")
    return value


def scrub_meta(meta: Mapping[str, Any]) -> dict[str, Any]:
    """Drop keys that would name a person or a machine, and any path-like values."""
    clean: dict[str, Any] = {}
    for key, value in meta.items():
        if key.lower() in PRIVATE_META or SECRET_KEY.search(str(key)):
            continue
        if _looks_like_path(value):
            continue
        clean[key] = value
    return clean


def _looks_like_path(value: object) -> bool:
    if not isinstance(value, str):
        return isinstance(value, os.PathLike)
    if value.startswith("~") or ENV_IN_TEXT.search(value):
        return True
    lowered = value.replace("\\", "/")
    return (
        lowered.startswith("/home/")
        or lowered.startswith("/var/home/")
        or lowered.startswith("/Users/")
        or ":/Users/" in value
        or lowered.startswith("/opt/")
        or lowered.endswith(".gguf")
        or lowered.endswith("llama-server")
        or "/llama-server" in lowered
    )


# --- D104-compatible document -----------------------------------------------------


def _results_mod() -> Any | None:
    """``gloxi.bench.results`` when D104 is already merged; otherwise ``None``."""
    try:
        from gloxi.bench import results as bench_results
    except ImportError:
        return None
    return bench_results


def checks_map(
    check_names: Sequence[str], failed: Sequence[str], error: str | None
) -> dict[str, bool]:
    if error is not None:
        return {"error": False}
    names = list(check_names)
    extra = [name for name in failed if name not in names]
    return {name: name not in failed for name in names} | {name: False for name in extra}


def step_record(
    index: int,
    prompt: str,
    answer: str,
    *,
    lang: str,
    failed: Sequence[str],
    check_names: Sequence[str],
    seconds: float,
    first_word_s: float | None = None,
    calls: Sequence[Any] | None = None,
    error: str | None = None,
    prompt_tokens: int | None = None,
    completion_tokens: int | None = None,
) -> dict[str, Any]:
    """One message as a D104-shaped step (without copying results.py)."""
    ptok = estimate_tokens(prompt) if prompt_tokens is None else int(prompt_tokens)
    ctok = estimate_tokens(answer) if completion_tokens is None else int(completion_tokens)
    return {
        "index": index,
        "prompt": prompt,
        "answer": answer,
        "passed": error is None and not failed,
        "checks": checks_map(check_names, failed, error),
        "failed_checks": list(failed),
        "calls": list(calls or []),
        "requested": [],
        "offered": [],
        "expected_lang": lang,
        "answer_lang": _guess_lang(answer),
        "prompt_tokens": ptok,
        "completion_tokens": ctok,
        "tokens_source": "estimate" if prompt_tokens is None else "usage",
        "first_word_s": first_word_s,
        "seconds": seconds,
        "error": error,
    }


def task_record(
    set_name: str,
    task_id: str,
    lang: str,
    steps: Sequence[dict[str, Any]],
    *,
    error: str | None = None,
) -> dict[str, Any]:
    many = len(steps) > 1
    failed = [
        f"step{s['index'] + 1}:{name}" if many else name
        for s in steps
        for name in (s.get("failed_checks") or (["error"] if s.get("error") else []))
    ]
    if error and not failed:
        failed = ["error"]
    firsts = [s["first_word_s"] for s in steps if s.get("first_word_s") is not None]
    sources = {s.get("tokens_source") or "estimate" for s in steps} or {"estimate"}
    if sources == {"usage"}:
        tokens_source = "usage"
    elif sources <= {"estimate"}:
        tokens_source = "estimate"
    else:
        tokens_source = "mixed"
    return {
        "set": set_name,
        "id": task_id,
        "lang": lang,
        "passed": error is None and bool(steps) and all(s.get("passed") for s in steps),
        "failed_checks": failed,
        "first_token_s": (round(statistics.median(firsts), 3) if firsts else None),
        "prompt_tokens": sum(int(s.get("prompt_tokens") or 0) for s in steps),
        "completion_tokens": sum(int(s.get("completion_tokens") or 0) for s in steps),
        "seconds": round(sum(float(s.get("seconds") or 0.0) for s in steps), 3),
        "tokens_source": tokens_source,
        "error": error or next((s.get("error") for s in steps if s.get("error")), None),
        "steps": list(steps),
    }


def _guess_lang(text: str) -> str | None:
    try:
        from gloxi.bench import guess_language

        return guess_language(text)
    except Exception:
        return None


def summarise_tasks(tasks: Sequence[dict[str, Any]]) -> dict[str, Any]:
    by_language: dict[str, list[int]] = {}
    checks: dict[str, list[int]] = {}
    for task in tasks:
        row = by_language.setdefault(str(task.get("lang") or ""), [0, 0])
        row[0] += 1 if task.get("passed") else 0
        row[1] += 1
        for step in task.get("steps") or []:
            for name, ok in (step.get("checks") or {}).items():
                cell = checks.setdefault(str(name), [0, 0])
                cell[0] += 1 if ok else 0
                cell[1] += 1
    steps = [s for t in tasks for s in (t.get("steps") or [])]
    firsts = [s["first_word_s"] for s in steps if s.get("first_word_s") is not None]
    return {
        "tasks": len(tasks),
        "passed": sum(1 for t in tasks if t.get("passed")),
        "errors": sum(1 for t in tasks if t.get("error")),
        "by_language": dict(sorted(by_language.items())),
        "checks": dict(sorted(checks.items())),
        "median_first_word_s": round(statistics.median(firsts), 3) if firsts else None,
        "median_seconds": (
            round(statistics.median(s.get("seconds") or 0.0 for s in steps), 3) if steps else None
        ),
        "prompt_tokens": sum(int(t.get("prompt_tokens") or 0) for t in tasks),
        "completion_tokens": sum(int(t.get("completion_tokens") or 0) for t in tasks),
    }


def build_document(
    set_name: str, meta: Mapping[str, Any], tasks: Sequence[dict[str, Any]]
) -> dict[str, Any]:
    header = scrub_meta({"set": set_name, **dict(meta)})
    header["set"] = set_name
    return {
        "format": FORMAT,
        "version": VERSION,
        "meta": header,
        "summary": summarise_tasks(tasks),
        "results": list(tasks),
    }


def write_document(path: Path, document: dict[str, Any]) -> Path:
    """Write the JSON whole or not at all, so a crash cannot leave half a file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(document, ensure_ascii=False, indent=2) + "\n"
    handle, name = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            out.write(text)
        os.replace(name, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(name)
        raise
    return path


def write_set_document(path: Path, document: dict[str, Any]) -> Path:
    """Prefer D104's writer when it is present; otherwise write the same JSON here."""
    mod = _results_mod()
    writer = getattr(mod, "write_document", None) if mod is not None else None
    if callable(writer):
        return writer(path, document)
    return write_document(path, document)


def read_document(path: Path) -> dict[str, Any]:
    """A D104-shaped results file; ``RepeatError`` when it is not one."""
    path = Path(path)
    mod = _results_mod()
    reader = getattr(mod, "read_document", None) if mod is not None else None
    if callable(reader):
        try:
            data = reader(path)
        except Exception as exc:
            # A foreign error type is reported as ours so resume can skip it,
            # with the file name once and D104's own words.
            raise RepeatError(_one_message(path, exc)) from exc
        return data
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise RepeatError(f"{path.name}: cannot read: {exc}") from exc
    except ValueError as exc:  # not UTF-8
        raise RepeatError(f"{path.name}: {INVALID_JSON}: {exc}") from exc
    try:
        data = json.loads(text)
    except (ValueError, RecursionError) as exc:
        raise RepeatError(f"{path.name}: {INVALID_JSON}: {exc}") from exc
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise RepeatError(f"{path.name}: not a {FORMAT} file")
    version = data.get("version")
    if type(version) is not int or version > VERSION:
        raise RepeatError(f"{path.name}: version {version!r} is not supported")
    if not isinstance(data.get("results"), list) or not isinstance(data.get("meta"), dict):
        raise RepeatError(f"{path.name}: no results")
    return data


def _one_message(path: Path, exc: BaseException) -> str:
    """``name: reason`` with the file name once, whoever raised it."""
    text = str(exc)
    return text if text.startswith(f"{path.name}:") else f"{path.name}: {text}"


def is_complete_document(path: Path) -> bool:
    try:
        data = read_document(path)
    except (OSError, RepeatError):
        return False
    return isinstance(data.get("results"), list) and isinstance(data.get("summary"), dict)


# --- convert a set's own outcomes -------------------------------------------------


def document_from_toml_results(
    set_name: str,
    meta: Mapping[str, Any],
    tasks: Sequence[Any],
    results: Sequence[Any],
) -> dict[str, Any]:
    """Honesty / vilna-help / default: ``gloxi.bench.Result`` plus the Task list."""
    by_id = {t.id: t for t in tasks}
    rows = []
    for result in results:
        task = by_id.get(result.id)
        lang = "uk"
        prompt = ""
        names: list[str] = list(TOML_CHECK_NAMES)
        if task is not None:
            lang = str((task.checks or {}).get("lang") or "uk")
            prompt = task.prompt
            names = [n for n in TOML_CHECK_NAMES if n in (task.checks or {})]
        failed = list(result.failed_checks)
        error = result.error
        step = step_record(
            0,
            prompt,
            result.answer or "",
            lang=lang,
            failed=failed,
            check_names=names,
            seconds=float(result.total_s or 0.0),
            first_word_s=result.first_token_s,
            error=error,
        )
        rows.append(task_record(set_name, result.id, lang, [step], error=error))
    return build_document(set_name, meta, rows)


def _measured(outcomes: Sequence[Any]) -> bool:
    """True when the outcomes were timed by D104's ``StepTimer`` (they have ``measure``)."""
    return any(getattr(o, "measure", None) is not None for o in outcomes)


def _from_results(
    fn_name: str, outcomes: Sequence[Any], timed: bool
) -> list[dict[str, Any]] | None:
    """Rows built by ``gloxi.bench.results`` exactly as ``--results-json`` builds them."""
    mod = _results_mod()
    fn = getattr(mod, fn_name, None) if mod is not None else None
    if not callable(fn) or not timed:
        return None
    if fn_name == "mail_tasks":
        return list(fn(outcomes))
    return [fn(outcome) for outcome in outcomes]


def _measure_fields(owner: Any) -> dict[str, Any]:
    """Tokens, offered and requested functions of a timed step, read by attribute.

    Used when ``gloxi.bench.results`` is not importable but the step still
    carries a measure (the same field names as D104's ``StepMeasure``)."""
    measure = getattr(owner, "measure", None)
    if measure is None:
        return {}
    requests = list(getattr(measure, "requests", None) or [])
    offered: list[str] = []
    requested: list[dict[str, Any]] = []
    for request in requests:
        for name in getattr(request, "offered", None) or []:
            if isinstance(name, str) and name not in offered:
                offered.append(name)
        for call in getattr(request, "requested", None) or []:
            if isinstance(call, Mapping):
                requested.append({"name": call.get("name"), "arguments": call.get("arguments")})
    fields: dict[str, Any] = {"offered": offered, "requested": requested}
    for key in ("prompt_tokens", "completion_tokens", "max_prompt_tokens"):
        value = getattr(measure, key, None)
        if isinstance(value, int) and not isinstance(value, bool):
            fields[key] = value
    source = getattr(measure, "tokens_source", None)
    if source in ("usage", "mixed", "estimate"):
        fields["tokens_source"] = source
    first = getattr(measure, "first_word_s", None)
    if isinstance(first, int | float) and not isinstance(first, bool):
        fields["first_word_s"] = first
    fields["requests"] = len(requests)
    return fields


def _apply_measure(step: dict[str, Any], owner: Any) -> dict[str, Any]:
    return {**step, **_measure_fields(owner)}


def document_from_agent(meta: Mapping[str, Any], outcomes: Sequence[Any]) -> dict[str, Any]:
    exact = _from_results("agent_task", outcomes, _measured(outcomes))
    if exact is not None:
        return build_document("agent", meta, exact)
    rows = []
    for outcome in outcomes:
        step = step_record(
            0,
            getattr(outcome, "request", "") or "",
            getattr(outcome, "answer", "") or "",
            lang=outcome.lang,
            failed=list(outcome.failed),
            check_names=AGENT_CHECKS,
            seconds=float(getattr(outcome, "seconds", 0.0) or 0.0),
            first_word_s=_first_word_of(outcome),
            calls=getattr(outcome, "calls", None),
            error=outcome.error,
        )
        step = _apply_measure(step, outcome)
        rows.append(
            task_record("agent", outcome.case_id, outcome.lang, [step], error=outcome.error)
        )
    return build_document("agent", meta, rows)


def document_from_mail(meta: Mapping[str, Any], outcomes: Sequence[Any]) -> dict[str, Any]:
    exact = _from_results("mail_tasks", outcomes, _measured(outcomes))
    if exact is not None:
        return build_document("mail", meta, exact)
    seen: dict[str, int] = {}
    rows = []
    for outcome in outcomes:
        seen[outcome.lang] = seen.get(outcome.lang, 0) + 1
        task_id = f"mail-{seen[outcome.lang]}"
        step = step_record(
            0,
            getattr(outcome, "request", "") or "",
            getattr(outcome, "answer", "") or "",
            lang=outcome.lang,
            failed=list(outcome.failed),
            check_names=MAIL_CHECKS,
            seconds=float(getattr(outcome, "seconds", 0.0) or 0.0),
            first_word_s=_first_word_of(outcome),
            calls=getattr(outcome, "calls", None),
            error=outcome.error,
        )
        step = _apply_measure(step, outcome)
        rows.append(task_record("mail", task_id, outcome.lang, [step], error=outcome.error))
    return build_document("mail", meta, rows)


def document_from_dialog(meta: Mapping[str, Any], outcomes: Sequence[Any]) -> dict[str, Any]:
    timed_steps = [s for o in outcomes for s in o.steps]
    exact = _from_results("dialog_task", outcomes, _measured(timed_steps))
    if exact is not None:
        return build_document("dialog", meta, exact)
    rows = []
    for outcome in outcomes:
        steps = [
            _apply_measure(
                step_record(
                    s.index,
                    getattr(s, "prompt", "") or "",
                    getattr(s, "answer", "") or "",
                    lang=outcome.lang,
                    failed=list(s.failed),
                    check_names=DIALOG_CHECKS,
                    seconds=float(getattr(s, "seconds", 0.0) or 0.0),
                    first_word_s=_first_word_of(s),
                    calls=getattr(s, "calls", None),
                    error=s.error,
                ),
                s,
            )
            for s in outcome.steps
        ]
        rows.append(task_record("dialog", outcome.id, outcome.lang, steps, error=outcome.error))
    return build_document("dialog", meta, rows)


def _first_word_of(outcome: Any) -> float | None:
    measure = getattr(outcome, "measure", None)
    if measure is not None and getattr(measure, "first_word_s", None) is not None:
        return measure.first_word_s
    value = getattr(outcome, "first_token_s", None)
    return value


# --- flicker and the series summary -----------------------------------------------


def task_key(row: Mapping[str, Any]) -> tuple[str, str, str]:
    return (str(row.get("set") or ""), str(row.get("id") or ""), str(row.get("lang") or ""))


def flicker_rows(documents: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Tasks that passed in some of the runs and failed in others."""
    tallies: dict[tuple[str, str, str], list[bool]] = {}
    for doc in documents:
        set_name = str((doc.get("meta") or {}).get("set") or "")
        for row in doc.get("results") or []:
            set_id, task_id, lang = task_key({**row, "set": row.get("set") or set_name})
            tallies.setdefault((set_id, task_id, lang), []).append(bool(row.get("passed")))
    flicker = []
    for (set_id, task_id, lang), flags in sorted(tallies.items()):
        passed = sum(flags)
        total = len(flags)
        if 0 < passed < total:
            flicker.append(
                {
                    "set": set_id,
                    "id": task_id,
                    "lang": lang,
                    "passed": passed,
                    "runs": total,
                }
            )
    return flicker


def _stats_block(docs: Sequence[Mapping[str, Any]], *, lang: str | None = None) -> dict[str, Any]:
    passed_counts: list[int] = []
    totals: list[int] = []
    firsts: list[float | None] = []
    seconds: list[float | None] = []
    for doc in docs:
        rows = list(doc.get("results") or [])
        if lang is not None:
            rows = [r for r in rows if r.get("lang") == lang]
        passed_counts.append(sum(1 for r in rows if r.get("passed")))
        totals.append(len(rows))
        summary = doc.get("summary") or {}
        if lang is None:
            firsts.append(summary.get("median_first_word_s"))
            seconds.append(summary.get("median_seconds"))
        else:
            first_vals = [
                r.get("first_token_s") for r in rows if r.get("first_token_s") is not None
            ]
            sec_vals = [r.get("seconds") for r in rows]
            firsts.append(round(statistics.median(first_vals), 3) if first_vals else None)
            seconds.append(round(statistics.median(sec_vals), 3) if sec_vals else None)
    total = (
        totals[0]
        if totals and all(t == totals[0] for t in totals)
        else (max(totals) if totals else 0)
    )
    return {
        "tasks": total,
        "passed": median_minmax(passed_counts),
        "median_first_word_s": median_minmax(firsts),
        "median_seconds": median_minmax(seconds),
    }


def languages_in(docs: Sequence[Mapping[str, Any]]) -> list[str]:
    found: set[str] = set()
    for doc in docs:
        for row in doc.get("results") or []:
            if row.get("lang"):
                found.add(str(row["lang"]))
        for lang in (doc.get("summary") or {}).get("by_language") or {}:
            found.add(str(lang))
    return sorted(found)


def summarise_series(
    *,
    model: str,
    sets: Sequence[str],
    documents: Mapping[str, Sequence[Mapping[str, Any]]],
    runs: Sequence[Mapping[str, Any]],
    extra_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    by_set: dict[str, Any] = {}
    all_docs: list[Mapping[str, Any]] = []
    for name in sets:
        docs = list(documents.get(name) or [])
        all_docs.extend(docs)
        block = _stats_block(docs)
        by_lang = {lang: _stats_block(docs, lang=lang) for lang in languages_in(docs)}
        block["by_language"] = by_lang
        by_set[name] = block
    meta = scrub_meta(
        {
            "model": model,
            "date": time.strftime("%Y-%m-%d_%H%M"),
            "repeat": len(next(iter(documents.values()), [])),
            "sets": list(sets),
            **dict(extra_meta or {}),
        }
    )
    summary: dict[str, Any] = {
        "format": REPEAT_FORMAT,
        "version": 1,
        "meta": meta,
        "by_set": by_set,
        "flicker": flicker_rows(all_docs),
        "runs": list(runs),
    }
    machine = _series_machine(runs)
    if machine:
        summary["machine"] = machine
    return summary


def markdown_series(summary: Mapping[str, Any]) -> str:
    meta = summary.get("meta") or {}
    lines = [
        f"# Повтори: {meta.get('model', '?')}",
        "",
        f"- Дата: {meta.get('date', '?')}",
        f"- Прогонів: {meta.get('repeat', '?')}",
        f"- Набори: {', '.join(meta.get('sets') or [])}",
        "",
        "## За набором",
        "",
        "| Набір | Медіана пройдено | Мін | Макс | Усього задач |",
        "| --- | --- | --- | --- | --- |",
    ]
    by_set = summary.get("by_set") or {}
    for name, block in by_set.items():
        passed = block.get("passed") or {}
        lines.append(
            f"| {name} | {passed.get('median', '—')} | {passed.get('min', '—')} "
            f"| {passed.get('max', '—')} | {block.get('tasks', '—')} |"
        )
    lines += [
        "",
        "## За мовою",
        "",
        "| Набір | Мова | Медіана пройдено | Мін | Макс | Усього |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for name, block in by_set.items():
        for lang, cell in (block.get("by_language") or {}).items():
            passed = cell.get("passed") or {}
            lines.append(
                f"| {name} | {lang} | {passed.get('median', '—')} | {passed.get('min', '—')} "
                f"| {passed.get('max', '—')} | {cell.get('tasks', '—')} |"
            )
    lines += markdown_machine(summary)
    lines += ["", "## Задачі, що мерехтять", ""]
    flicker = summary.get("flicker") or []
    if not flicker:
        lines.append("Немає: кожна задача пройшла в усіх прогонах або в жодному.")
    else:
        lines += [
            "| Набір | Задача | Мова | Пройдено в прогонах |",
            "| --- | --- | --- | --- |",
        ]
        for row in flicker:
            lines.append(
                f"| {row.get('set')} | {row.get('id')} | {row.get('lang')} "
                f"| {row.get('passed')} з {row.get('runs')} |"
            )
    return "\n".join(lines) + "\n"


def _cell(value: object, unit: str = "") -> str:
    if value is None or isinstance(value, bool):
        return "—"
    return f"{value}{unit}"


def markdown_machine(summary: Mapping[str, Any]) -> list[str]:
    """The hardware section of ``summary.md``: each run and the series."""
    series = summary.get("machine") or {}
    runs = [r for r in summary.get("runs") or [] if r.get("machine")]
    if not series and not runs:
        return []
    lines = ["", "## Залізо", ""]
    cpu = series.get("cpu")
    parts = [str(cpu)] if cpu else []
    if series.get("cpu_cores"):
        parts.append(f"{series['cpu_cores']} ядер")
    if series.get("cpu_threads"):
        parts.append(f"{series['cpu_threads']} потоків")
    if series.get("p_cores") and series.get("e_cores"):
        parts.append(f"({series['p_cores']} P + {series['e_cores']} E)")
    if series.get("ram_gb") is not None:
        parts.append(f"{series['ram_gb']} ГБ RAM")
    if parts:
        lines.append(f"- Машина: {', '.join(parts)}")
    if series.get("gpu"):
        vram = f", {series['vram_gb']} ГБ VRAM" if series.get("vram_gb") is not None else ""
        lines.append(f"- Відеокарта: {series['gpu']}{vram}")
    peak = series.get("server_peak_mb", series.get("server_rss_peak_mb"))
    lines.append(
        f"- За серію: мінімум вільної RAM {_cell(series.get('min_free_ram_gb'), ' ГБ')}, "
        f"пік RAM сервера {_cell(peak, ' МБ')}, пік VRAM {_cell(series.get('peak_vram_mb'), ' МБ')}"
    )
    if series.get("swap_warning"):
        lines.append(f"- Увага: {SWAP_WARNING}")
    if runs:
        lines += [
            "",
            "| Прогін | Мін. вільної RAM, ГБ | Пік RAM сервера, МБ | Пік VRAM, МБ | Підкачка |",
            "| --- | --- | --- | --- | --- |",
        ]
        for run in runs:
            m = run.get("machine") or {}
            run_peak = m.get("server_peak_mb", m.get("server_rss_peak_mb"))
            lines.append(
                f"| {run.get('index')} | {_cell(m.get('min_free_ram_gb'))} | {_cell(run_peak)} "
                f"| {_cell(m.get('peak_vram_mb'))} | {'так' if m.get('swap_warning') else 'ні'} |"
            )
    return lines


def markdown_matrix(summary: Mapping[str, Any], sets: Sequence[str]) -> str:
    lines = [
        "# Матриця моделей",
        "",
        "| Рядок | Модель | Вибір функцій | " + " | ".join(sets) + " |",
        "| --- | --- | --- | " + " | ".join("---" for _ in sets) + " |",
    ]
    for row in summary.get("rows") or []:
        cells = []
        for name in sets:
            cell = (row.get("sets") or {}).get(name) or {}
            if row.get("error") and not cell:
                cells.append("помилка")
                continue
            passed = (cell.get("passed") or {}).get("median")
            total = cell.get("tasks")
            cells.append("—" if passed is None else f"{passed}/{total}")
        error = f" ({row['error']})" if row.get("error") else ""
        lines.append(
            f"| {row.get('index')} | {row.get('model', '?')}{error} "
            f"| {row.get('picker') or '—'} | " + " | ".join(cells) + " |"
        )
    return "\n".join(lines) + "\n"


# --- folders of a series ----------------------------------------------------------


def run_folder(out: Path, index: int) -> Path:
    return Path(out) / "runs" / f"{index:03d}"


def set_json_path(folder: Path, set_name: str) -> Path:
    safe = STEM_UNSAFE.sub("_", set_name).strip("._") or "set"
    return Path(folder) / f"{safe}{SUFFIX}"


def safe_leaf(text: str, fallback: str = "row") -> str:
    stem = STEM_UNSAFE.sub("_", text).strip("._")
    return stem or fallback


def confined(path: Path, root: Path) -> Path:
    """Refuse a name that would write outside ``root``."""
    root = Path(root).resolve()
    target = (root / path.name) if path.parent == Path(".") else path
    try:
        resolved = target if target.is_absolute() else (root / target)
        resolved.relative_to(root)
    except (ValueError, OSError) as exc:
        raise RepeatError(f"refusing a path outside the output folder: {path}") from exc
    return resolved


# --- default runner of one set ----------------------------------------------------


@dataclass
class RunOptions:
    """How to reach the model and which slice of a set to run."""

    url: str = DEFAULT_URL
    model: str = "local"
    only: str | None = None
    both: bool = False
    all_languages: bool = False
    no_warmup: bool = False
    timeout: float = 300.0
    picker: str | None = None
    config: dict[str, str] = field(default_factory=dict)
    client: Any = None
    extra_meta: dict[str, Any] = field(default_factory=dict)
    server_pid: int | None = None
    stamp: Callable[[], str] = lambda: time.strftime("%Y-%m-%d_%H%M")


def make_default_runner(options: RunOptions) -> SetRunner:
    """Run a real set through the existing scenario or toml runner."""

    def run(set_name: str, run_index: int) -> dict[str, Any]:
        with applied_config(options.picker, options.config):
            meta = {
                "model": options.model,
                "date": options.stamp(),
                "run": run_index,
                "url": options.url,
                **options.extra_meta,
            }
            watch = _watch_machine(options.server_pid)
            with watch:
                document = _run_one_set(set_name, options, meta)
            return with_machine(document, _machine_meta(watch))

    return run


# --- the machine of a run ---------------------------------------------------------

# The fields of D105's hardware meta that change during a run, and how a
# series sums them up: the lowest free RAM, the highest peaks.
MACHINE_LOW = ("min_free_ram_gb",)
MACHINE_HIGH = ("server_peak_mb", "server_rss_peak_mb", "server_anon_peak_mb", "peak_vram_mb")
MACHINE_FIXED = (
    "system",
    "cpu",
    "cpu_threads",
    "cpu_cores",
    "p_cores",
    "e_cores",
    "ram_gb",
    "gpu",
    "vram_gb",
)
SWAP_WARN_GB = 1.0
SWAP_WARNING = "швидкість може бути занижена через підкачку"


class _BasicWatch:
    def __enter__(self) -> _BasicWatch:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def meta(self) -> dict[str, Any]:
        try:
            from gloxi.bench import machine_info

            return dict(machine_info())
        except Exception:  # a run must still be written
            return {}


def _hardware_mod() -> Any | None:
    """``gloxi.bench.hardware`` (D105) when it is in the tree; otherwise None."""
    try:
        from gloxi.bench import hardware
    except ImportError:
        return None
    return hardware


def _watch_machine(server_pid: int | None) -> Any:
    hardware = _hardware_mod()
    watch = getattr(hardware, "MachineWatch", None) if hardware is not None else None
    return _BasicWatch() if watch is None else watch(server_pid)


def _machine_meta(watch: Any) -> dict[str, Any]:
    try:
        data = watch.meta()
    except Exception:  # a run must still be written
        return {}
    return dict(data) if isinstance(data, Mapping) else {}


def _number(value: object) -> float | int | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return value if math.isfinite(float(value)) else None


def with_machine(document: dict[str, Any], machine: Mapping[str, Any]) -> dict[str, Any]:
    """``document`` with the hardware fields in its ``meta`` (no names, no paths)."""
    if not machine:
        return document
    meta = {**dict(machine), **dict(document.get("meta") or {})}
    for key in (*MACHINE_LOW, *MACHINE_HIGH, "swap_warning"):
        if key in machine:
            meta[key] = machine[key]
    return {**document, "meta": scrub_meta(meta)}


def machine_of_documents(docs: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The hardware of one run (or a series): fixed fields, lowest free RAM, peaks."""
    out: dict[str, Any] = {}
    for doc in docs:
        meta = doc.get("meta") or {}
        if not isinstance(meta, Mapping):
            continue
        for key in MACHINE_FIXED:
            if key not in out and isinstance(meta.get(key), str | int | float):
                out[key] = meta[key]
        for key in MACHINE_LOW:
            value = _number(meta.get(key))
            if value is not None:
                out[key] = value if key not in out else min(out[key], value)
        for key in MACHINE_HIGH:
            value = _number(meta.get(key))
            if value is not None:
                out[key] = value if key not in out else max(out[key], value)
        if meta.get("swap_warning") is True:
            out["swap_warning"] = True
    low = out.get("min_free_ram_gb")
    if isinstance(low, int | float) and low < SWAP_WARN_GB:
        out["swap_warning"] = True
    return scrub_meta(out)


def _series_machine(runs: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The series: the lowest free RAM and the highest peaks over every run."""
    return machine_of_documents([{"meta": run.get("machine") or {}} for run in runs])


def _run_one_set(set_name: str, options: RunOptions, meta: dict[str, Any]) -> dict[str, Any]:
    if set_name in TOML_SETS:
        return _run_toml_set(set_name, options, meta)
    if set_name == "agent":
        from gloxi.bench import agent_scenario

        langs = agent_scenario.languages(all_languages=options.all_languages, only=options.only)
        return document_from_agent(meta, _run_with_client(options, agent_scenario.run, langs))
    if set_name == "dialog":
        from gloxi.bench import dialog_scenario

        langs, dialogs = _dialog_slice(dialog_scenario, options.only)
        return document_from_dialog(
            meta, _run_with_client(options, dialog_scenario.run, langs, dialogs)
        )
    if set_name == "mail":
        from gloxi.bench import LANGUAGES as MAIL_LANGS
        from gloxi.bench import mail_scenario

        langs = [lang for lang in MAIL_LANGS if not options.only or lang in options.only.split(",")]
        return document_from_mail(
            meta, _run_with_client(options, mail_scenario.run, langs, both=options.both)
        )
    raise RepeatError(f"unknown task set {set_name!r}")


def _dialog_slice(dialog_scenario: Any, only: str | None) -> tuple[list[str], Any]:
    langs = [
        lang for lang in dialog_scenario.DEFAULT_LANGUAGES if not only or lang in only.split(",")
    ]
    wanted = [part for part in (only.split(",") if only else []) if part not in langs and part]
    dialogs = dialog_scenario.load_dialogs()
    if wanted:
        dialogs = [d for d in dialogs if d.id in wanted]
        if not dialogs:
            raise RepeatError("no dialogs to run")
    return langs, dialogs


def _run_toml_set(set_name: str, options: RunOptions, meta: dict[str, Any]) -> dict[str, Any]:
    from gloxi.bench import load_tasks, run_task

    tasks = load_tasks(set_name)
    if options.only:
        tasks = [t for t in tasks if options.only in t.id or options.only in t.category]
    if not tasks:
        raise RepeatError(f"{set_name}: no tasks to run")
    client, owned = _client(options)
    try:
        if not options.no_warmup:
            run_task(client, tasks[0])
        results = [run_task(client, task) for task in tasks]
    finally:
        if owned:
            client.close()
    return document_from_toml_results(set_name, meta, tasks, results)


def attach_meter(client: Any) -> Any | None:
    """Watch ``client`` as ``--results-json`` does (D104's meter, ``include_usage``).

    Returns the meter, or None when ``gloxi.bench.results`` is not in the tree
    or the client cannot be watched (a fake client in a test)."""
    mod = _results_mod()
    attach = getattr(mod, "attach", None) if mod is not None else None
    if not callable(attach) or not hasattr(client, "_http"):
        return None
    try:
        return attach(client)
    except Exception:  # the run still works without token counts
        return None


def _run_with_client(options: RunOptions, fn, *args, **kwargs):
    client, owned = _client(options)
    attach_meter(client)
    try:
        return fn(client, *args, **kwargs)
    finally:
        if owned:
            client.close()


def _client(options: RunOptions) -> tuple[Any, bool]:
    if options.client is not None:
        return options.client, False
    from gloxi.config import ModelEndpoint
    from gloxi.llm import ChatClient

    endpoint = ModelEndpoint(
        url=options.url.rstrip("/"), model=options.model, timeout=options.timeout
    )
    client = ChatClient(endpoint)
    if not client.is_available():
        client.close()
        raise RepeatError(f"no model answers at {endpoint.url}")
    return client, True


# --- running N times --------------------------------------------------------------


def run_repeats(
    *,
    sets: Sequence[str],
    repeat: int,
    out: Path,
    runner: SetRunner,
    model: str = "local",
    resume: bool = False,
    extra_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Run each set ``repeat`` times and write the series under ``out``."""
    repeat = parse_repeat(repeat)
    sets = list(sets)
    if not sets:
        raise RepeatError("no task sets to run")
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    documents: dict[str, list[dict[str, Any]]] = {name: [] for name in sets}
    run_entries: list[dict[str, Any]] = []
    for index in range(1, repeat + 1):
        folder = run_folder(out, index)
        folder.mkdir(parents=True, exist_ok=True)
        files: dict[str, str] = {}
        for name in sets:
            path = set_json_path(folder, name)
            if resume and is_complete_document(path):
                document = read_document(path)
            else:
                document = runner(name, index)
                if document.get("format") != FORMAT:
                    document = build_document(
                        name,
                        document.get("meta") or {"model": model},
                        document.get("results") or [],
                    )
                meta = {**document.get("meta", {}), "run": index, "model": model, "set": name}
                document = {
                    **document,
                    "meta": scrub_meta(meta),
                    "format": FORMAT,
                    "version": VERSION,
                }
                write_set_document(path, document)
            documents[name].append(document)
            try:
                files[name] = str(path.relative_to(out))
            except ValueError:
                files[name] = path.name
        entry: dict[str, Any] = {"index": index, "files": files}
        machine = machine_of_documents([documents[name][-1] for name in sets])
        if machine:
            entry["machine"] = machine
        run_entries.append(entry)
    summary = summarise_series(
        model=model, sets=sets, documents=documents, runs=run_entries, extra_meta=extra_meta
    )
    write_document(out / "summary.json", summary)
    (out / "summary.md").write_text(markdown_series(summary), encoding="utf-8")
    return summary


# --- matrix.toml ------------------------------------------------------------------


@dataclass(frozen=True)
class MatrixRow:
    index: int
    model: str
    gguf: Path
    server: Path
    args: tuple[str, ...]
    picker: str | None
    config: dict[str, str]
    url: str
    ready_timeout: float
    # The PID of the started server, for its peak RAM; set once it runs.
    server_pid: int | None = field(default=None, compare=False)

    @property
    def folder_name(self) -> str:
        return f"row-{self.index:02d}-{safe_leaf(self.model)}"


@dataclass(frozen=True)
class Matrix:
    path: Path
    rows: tuple[MatrixRow, ...]
    sets: tuple[str, ...]
    repeat: int


def load_matrix(path: Path) -> Matrix:
    path = Path(path)
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise RepeatError(f"{path.name}: cannot read the matrix: {exc}") from exc
    if not isinstance(raw, dict):
        raise RepeatError(f"{path.name}: the matrix must be a table")
    rows_raw = raw.get("row")
    if not isinstance(rows_raw, list) or not rows_raw:
        raise RepeatError(f"{path.name}: needs at least one [[row]]")
    base = path.parent
    default_server = raw.get("server")
    default_url = raw.get("url")
    default_timeout = raw.get("ready_timeout", DEFAULT_READY_TIMEOUT)
    sets = parse_sets_value(raw["tasks"]) if "tasks" in raw else list(KNOWN_SETS[:5])
    repeat = parse_repeat(raw["repeat"]) if "repeat" in raw else 1
    rows = []
    for i, item in enumerate(rows_raw, 1):
        if not isinstance(item, dict):
            raise RepeatError(f"row {i}: must be a table")
        rows.append(
            _parse_row(
                i,
                item,
                base=base,
                default_server=default_server,
                default_url=default_url,
                default_timeout=default_timeout,
            )
        )
    return Matrix(path=path, rows=tuple(rows), sets=tuple(sets), repeat=repeat)


def _parse_row(
    index: int,
    raw: Mapping[str, Any],
    *,
    base: Path,
    default_server: object,
    default_url: object,
    default_timeout: object,
) -> MatrixRow:
    model = _require_str(raw.get("model"), f"row {index}: model")
    gguf = safe_path(_require_str(raw.get("gguf"), f"row {index}: gguf"), base=base, what="gguf")
    server_raw = raw.get("server", default_server)
    server = safe_path(
        _require_str(
            server_raw, f"row {index}: server (set it on the row or at the top of the file)"
        ),
        base=base,
        what="server",
    )
    args = _parse_args(raw.get("args", []), index)
    picker = _parse_picker(raw.get("picker"), index)
    config = parse_config_flags(raw.get("config", {}), index)
    timeout_raw = raw.get("ready_timeout", default_timeout)
    timeout = _parse_timeout(timeout_raw, index)
    url_raw = raw.get("url", default_url)
    if url_raw is None:
        url = url_from_args(args)
    else:
        url = check_loopback_url(
            _require_str(url_raw, f"row {index}: url"), what=f"row {index}: url"
        )
    return MatrixRow(
        index=index,
        model=model,
        gguf=gguf,
        server=server,
        args=args,
        picker=picker,
        config=config,
        url=url,
        ready_timeout=timeout,
    )


def _parse_timeout(value: object, index: int) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise RepeatError(f"row {index}: ready_timeout must be a number of seconds")
    if float(value) <= 0:
        raise RepeatError(f"row {index}: ready_timeout must be positive")
    return float(value)


def _parse_picker(value: object, index: int) -> str | None:
    if value is None:
        return None
    name = _require_str(value, f"row {index}: picker")
    allowed = _allowed_pickers()
    if name not in allowed:
        raise RepeatError(f"row {index}: picker must be one of {', '.join(sorted(allowed))}")
    return name


def _allowed_pickers() -> frozenset[str]:
    try:
        from gloxi.config import TOOLS_PICKERS

        return frozenset(TOOLS_PICKERS)
    except Exception:
        return frozenset({"stems", "bm25"})


def _parse_args(value: object, index: int) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        raise RepeatError(f"row {index}: args must be a list of strings, not a shell string")
    if not isinstance(value, list):
        raise RepeatError(f"row {index}: args must be a list of strings")
    args: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise RepeatError(f"row {index}: each llama-server argument must be a string")
        if any(ch in item for ch in "\n\r\x00"):
            raise RepeatError(f"row {index}: an argument contains a newline")
        args.append(item)
    _reject_network_args(args, index)
    if "-m" in args or "--model" in args:
        raise RepeatError(f"row {index}: pass the GGUF in the gguf field, not in args")
    return tuple(args)


def _reject_network_args(args: Sequence[str], index: int) -> None:
    i = 0
    while i < len(args):
        token = args[i]
        name, eq, rhs = token.partition("=")
        flag = name if token.startswith("-") else token
        if flag in HF_FLAGS or flag.startswith("--hf-"):
            raise RepeatError(f"row {index}: huggingface / download flags are not allowed")
        if flag == "--host":
            host = rhs if eq else (args[i + 1] if i + 1 < len(args) else "")
            if host.lower() not in LOOPBACK_HOSTS:
                raise RepeatError(f"row {index}: --host must be a loopback address")
            i += 1 if not eq else 0
        i += 1


def parse_config_flags(value: object, index: int | str = "?") -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise RepeatError(f"row {index}: config must be a table of GLOXI_ flags")
    flags: dict[str, str] = {}
    for key, raw in value.items():
        if not isinstance(key, str) or not CONFIG_KEY.match(key):
            raise RepeatError(
                f"row {index}: config key {key!r} is not a GLOXI_ flag (uppercase letters)"
            )
        if SECRET_KEY.search(key):
            raise RepeatError(f"row {index}: config cannot carry a secret ({key})")
        if isinstance(raw, bool):
            text = "true" if raw else "false"
        elif isinstance(raw, int | float) and not isinstance(raw, bool):
            text = str(raw)
        elif isinstance(raw, str):
            text = raw
        else:
            raise RepeatError(f"row {index}: config {key} must be a string, number or bool")
        if ENV_IN_TEXT.search(text) or text.startswith("~"):
            raise RepeatError(f"row {index}: config {key} cannot expand the environment")
        flags[key] = text
    return flags


def safe_path(raw: str, *, base: Path, what: str) -> Path:
    """A path taken only from the TOML: no ``~``, no environment, no shell."""
    if any(ch in raw for ch in UNSAFE_PATH_CHARS):
        raise RepeatError(f"{what}: the path contains a shell or environment character")
    if raw.startswith("~") or ENV_IN_TEXT.search(raw):
        raise RepeatError(f"{what}: the path cannot use ~ or environment variables")
    path = Path(raw)
    if not path.is_absolute():
        path = Path(base) / path
    # Normalise without following the path (the GGUF may not exist in the tests).
    path = Path(os.path.normpath(str(path)))
    return path


def check_loopback_url(url: str, *, what: str = "url") -> str:
    try:
        parts = urlparse(url)
    except ValueError as exc:
        raise RepeatError(f"{what}: not a URL") from exc
    if parts.scheme not in {"http", "https"}:
        raise RepeatError(f"{what}: only http(s) on loopback is allowed")
    if parts.username or parts.password:
        raise RepeatError(f"{what}: a URL must not contain a user or a password")
    host = (parts.hostname or "").lower()
    if host not in LOOPBACK_HOSTS:
        raise RepeatError(f"{what}: only a loopback host is allowed, not {parts.hostname!r}")
    return url


def url_from_args(args: Sequence[str]) -> str:
    host = "127.0.0.1"
    port = "8080"
    i = 0
    while i < len(args):
        token = args[i]
        name, eq, rhs = token.partition("=")
        if name == "--host":
            host = rhs if eq else (args[i + 1] if i + 1 < len(args) else host)
            i += 1 if not eq else 0
        elif name == "--port":
            port = rhs if eq else (args[i + 1] if i + 1 < len(args) else port)
            i += 1 if not eq else 0
        i += 1
    if host.lower() not in LOOPBACK_HOSTS:
        raise RepeatError("could not derive a loopback url from args; set url=")
    try:
        port_n = int(port)
    except ValueError as exc:
        raise RepeatError("args --port must be a number") from exc
    if not 1 <= port_n <= 65535:
        raise RepeatError("args --port is out of range")
    return f"http://{host}:{port_n}/v1"


# --- start, wait, stop ------------------------------------------------------------


def server_command(row: MatrixRow) -> list[str]:
    """Argv for llama-server: binary, ``-m`` GGUF, then the row's arguments. No shell."""
    return [str(row.server), "-m", str(row.gguf), *row.args]


def start_server(
    row: MatrixRow,
    *,
    popen: PopenFn = subprocess.Popen,
    stdout: Any = subprocess.DEVNULL,
    stderr: Any = subprocess.DEVNULL,
) -> Any:
    """Start the process for ``row``. Always ``shell=False``; paths only from the row."""
    cmd = server_command(row)
    return popen(
        cmd,
        shell=False,
        stdin=subprocess.DEVNULL,
        stdout=stdout,
        stderr=stderr,
        env=_child_env(),
        close_fds=True,
    )


def _child_env() -> dict[str, str]:
    """A minimal environment so the child does not inherit secrets.

    Paths of the model and of the binary are already on the argv (from the
    TOML). The child still gets PATH / SystemRoot so a well-formed binary
    can start; nothing from the TOML is looked up in the environment.
    """
    kept = ("PATH", "SystemRoot", "WINDIR", "SYSTEMROOT", "LD_LIBRARY_PATH")
    return {key: os.environ[key] for key in kept if key in os.environ}


def health_urls(endpoint: str) -> list[str]:
    """``/health`` and ``/v1/models`` for an OpenAI-compatible loopback URL."""
    url = check_loopback_url(endpoint, what="ready url")
    parts = urlparse(url)
    base = f"{parts.scheme}://{parts.netloc}"
    return [f"{base}/health", f"{base}/v1/models", url.rstrip("/") + "/models"]


def http_probe(url: str, *, timeout: float = 1.0) -> bool:
    check_loopback_url(url, what="probe")
    try:
        with urlopen(Request(url, method="GET"), timeout=timeout) as resp:
            return 200 <= getattr(resp, "status", 200) < 300
    except (URLError, TimeoutError, ValueError, OSError):
        return False


def wait_ready(
    url: str,
    timeout: float,
    *,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    probe: Probe | None = None,
) -> None:
    """Poll loopback until the server answers, or raise ``RepeatError``."""
    check_loopback_url(url, what="ready url")
    if timeout <= 0:
        raise RepeatError("ready timeout must be positive")
    probe = probe or (lambda _: any(http_probe(item) for item in health_urls(url)))
    deadline = clock() + timeout
    while True:
        try:
            if probe(url):
                return
        except RepeatError:
            raise
        except Exception:
            pass
        left = deadline - clock()
        if left <= 0:
            raise RepeatError(f"server at {url} was not ready in {timeout} s")
        sleep(min(0.25, left))


def stop_process(proc: Any, *, timeout: float = STOP_TIMEOUT) -> None:
    """Terminate, then kill, a process started for a matrix row."""
    if proc is None:
        return
    poll = getattr(proc, "poll", None)
    if callable(poll) and poll() is not None:
        return
    with contextlib.suppress(Exception):
        proc.terminate()
    wait = getattr(proc, "wait", None)
    try:
        if callable(wait):
            wait(timeout=timeout)
            return
    except (subprocess.TimeoutExpired, Exception):
        pass
    with contextlib.suppress(Exception):
        proc.kill()
    with contextlib.suppress(Exception):
        if callable(wait):
            wait(timeout=timeout)


def port_already_ready(url: str, *, probe: Probe | None = None) -> bool:
    checker = probe or (lambda _: any(http_probe(item) for item in health_urls(url)))
    try:
        return bool(checker(url))
    except Exception:
        return False


# --- config flags around a run ----------------------------------------------------


@contextlib.contextmanager
def applied_config(picker: str | None, flags: Mapping[str, str]):
    """Set ``GLOXI_*`` for one row and restore whatever was there before."""
    updates = dict(flags)
    if picker:
        updates["GLOXI_TOOLS_PICKER"] = picker
    for key in updates:
        if not CONFIG_KEY.match(key) or SECRET_KEY.search(key):
            raise RepeatError(f"refusing to set {key}")
    previous = {key: os.environ.get(key) for key in updates}
    try:
        for key, value in updates.items():
            os.environ[key] = value
        yield dict(updates)
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


# --- matrix run -------------------------------------------------------------------


@dataclass
class ServerHooks:
    """Replace the real process in the tests (a stub, a spy, a timeout)."""

    popen: PopenFn = subprocess.Popen
    probe: Probe | None = None
    wait: Callable[..., None] = wait_ready
    start: Callable[..., Any] | None = None
    stop: Callable[..., None] = stop_process
    already_ready: Callable[..., bool] | None = None


def run_matrix(
    matrix: Matrix,
    out: Path,
    *,
    runner_for: Callable[[MatrixRow, str], SetRunner],
    hooks: ServerHooks | None = None,
    resume: bool = False,
    repeat: int | None = None,
    extra_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Start, run, stop each row; write a table of row × set under ``out``."""
    hooks = hooks or ServerHooks()
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    times = parse_repeat(repeat if repeat is not None else matrix.repeat)
    rows_out: list[dict[str, Any]] = []
    for row in matrix.rows:
        folder = out / row.folder_name
        try:
            folder_resolved = folder.resolve() if folder.exists() else folder
            confined(folder_resolved if folder_resolved.is_absolute() else folder, out.resolve())
        except RepeatError:
            raise
        entry = _run_matrix_row(
            row,
            folder,
            sets=matrix.sets,
            repeat=times,
            runner_for=runner_for,
            hooks=hooks,
            resume=resume,
            extra_meta=extra_meta,
        )
        rows_out.append(entry)
    summary = {
        "format": MATRIX_FORMAT,
        "version": 1,
        "meta": scrub_meta(
            {"date": time.strftime("%Y-%m-%d_%H%M"), "repeat": times, "sets": list(matrix.sets)}
        ),
        "rows": rows_out,
    }
    write_document(out / "matrix.json", summary)
    (out / "matrix.md").write_text(markdown_matrix(summary, matrix.sets), encoding="utf-8")
    return summary


def _run_matrix_row(
    row: MatrixRow,
    folder: Path,
    *,
    sets: Sequence[str],
    repeat: int,
    runner_for: Callable[[MatrixRow, str], SetRunner],
    hooks: ServerHooks,
    resume: bool,
    extra_meta: Mapping[str, Any] | None,
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "index": row.index,
        "model": row.model,
        "picker": row.picker,
        "dir": row.folder_name,
        "sets": {},
        "error": None,
    }
    already = hooks.already_ready or port_already_ready
    if already(row.url, probe=hooks.probe) if hooks.already_ready else already(row.url):
        entry["error"] = f"something already answers at {row.url}; refusing to use it"
        return entry
    proc = None
    try:
        start = hooks.start or (lambda r: start_server(r, popen=hooks.popen))
        proc = start(row)
        hooks.wait(row.url, row.ready_timeout, probe=hooks.probe)
        pid = getattr(proc, "pid", None)
        started = dataclasses.replace(
            row, server_pid=pid if isinstance(pid, int) and pid > 0 else None
        )
        with applied_config(row.picker, row.config):
            runner = runner_for(started, row.url)
            series = run_repeats(
                sets=sets,
                repeat=repeat,
                out=folder,
                runner=runner,
                model=row.model,
                resume=resume,
                extra_meta=extra_meta,
            )
        entry["sets"] = {name: block for name, block in (series.get("by_set") or {}).items()}
        entry["flicker"] = series.get("flicker") or []
    except Exception as exc:
        entry["error"] = str(exc)
    finally:
        hooks.stop(proc)
    return entry


# --- CLI --------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    """A parser for ``python -m gloxi.bench.repeat`` (the same flags as gloxi-bench)."""
    p = argparse.ArgumentParser(
        prog="gloxi-bench",
        description="Repeat gloxi-bench sets, take the median, or run a model matrix.",
    )
    p.add_argument("--url", default=DEFAULT_URL, help="OpenAI-compatible endpoint")
    p.add_argument("--model", default="local", help="model name (also names the report)")
    p.add_argument(
        "--tasks",
        default="default",
        help="comma-separated sets with --repeat/--matrix: agent,dialog,mail,"
        "honesty,vilna-help (also default, uk-quality)",
    )
    p.add_argument("--only", help="passed through to each set")
    p.add_argument("--server-pid", type=int, help="PID of llama-server, to report its peak RAM")
    p.add_argument("--timeout", type=float, default=300, help="seconds per answer")
    p.add_argument("--out", type=Path, default=Path("bench-results"), help="where to write")
    p.add_argument("--no-warmup", action="store_true", help="skip the first, untimed request")
    p.add_argument(
        "--both", action="store_true", help="mail: also the second way of asking in each language"
    )
    p.add_argument(
        "--all-languages",
        action="store_true",
        help="agent: also the other languages of Gloxi",
    )
    p.add_argument(
        "--repeat",
        type=int,
        default=None,
        help="run the sets this many times, write each run, then median / min / max",
    )
    p.add_argument(
        "--resume",
        type=Path,
        help="skip finished runs in this folder after a crash (also the output folder)",
    )
    p.add_argument(
        "--matrix",
        type=Path,
        help="run each row of a matrix.toml (start server, measure, stop)",
    )
    return p


def cli(
    args: argparse.Namespace, *, runner: SetRunner | None = None, hooks: ServerHooks | None = None
) -> int:
    """Entry from ``gloxi-bench`` once --repeat / --resume / --matrix are set."""
    try:
        return _cli(args, runner=runner, hooks=hooks)
    except RepeatError as exc:
        print(f"gloxi-bench: {exc}", file=sys.stderr)
        return 2


def _cli(args: argparse.Namespace, *, runner: SetRunner | None, hooks: ServerHooks | None) -> int:
    matrix_path = getattr(args, "matrix", None)
    repeat = getattr(args, "repeat", None)
    resume_dir = getattr(args, "resume", None)
    if resume_dir is not None and matrix_path is None and repeat is None:
        raise RepeatError("--resume needs --repeat or --matrix")
    out = Path(resume_dir) if resume_dir is not None else Path(args.out)
    resume = resume_dir is not None
    options = RunOptions(
        url=str(getattr(args, "url", DEFAULT_URL)),
        model=str(getattr(args, "model", "local")),
        only=getattr(args, "only", None),
        both=bool(getattr(args, "both", False)),
        all_languages=bool(getattr(args, "all_languages", False)),
        no_warmup=bool(getattr(args, "no_warmup", False)),
        timeout=float(getattr(args, "timeout", 300)),
        server_pid=_pid_arg(getattr(args, "server_pid", None)),
    )
    if matrix_path is not None:
        matrix = load_matrix(Path(matrix_path))
        sets = _sets_for_matrix(args, matrix)
        times = parse_repeat(repeat) if repeat is not None else matrix.repeat

        def runner_for(row: MatrixRow, url: str) -> SetRunner:
            if runner is not None:
                return runner
            opt = RunOptions(
                url=url,
                model=row.model,
                only=options.only,
                both=options.both,
                all_languages=options.all_languages,
                no_warmup=options.no_warmup,
                timeout=options.timeout,
                picker=row.picker,
                config=row.config,
                client=options.client,
                server_pid=row.server_pid,
            )
            return make_default_runner(opt)

        summary = run_matrix(
            Matrix(matrix.path, matrix.rows, tuple(sets), times),
            out,
            runner_for=runner_for,
            hooks=hooks,
            resume=resume,
            repeat=times,
        )
        failed = sum(1 for row in summary.get("rows") or [] if row.get("error"))
        print((out / "matrix.md").read_text(encoding="utf-8"))
        print(f"Matrix: {out / 'matrix.md'}", file=sys.stderr)
        return 1 if failed else 0

    if repeat is None:
        raise RepeatError("nothing to do: pass --repeat N or --matrix FILE")
    sets = parse_sets(args.tasks)
    used_runner = runner or make_default_runner(options)
    summary = run_repeats(
        sets=sets,
        repeat=parse_repeat(repeat),
        out=out,
        runner=used_runner,
        model=options.model,
        resume=resume,
    )
    print(markdown_series(summary))
    print(f"Report: {out / 'summary.md'}", file=sys.stderr)
    return 0


def _pid_arg(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def _sets_for_matrix(args: argparse.Namespace, matrix: Matrix) -> list[str]:
    """``--tasks`` overrides the file when it is not gloxi-bench's default."""
    raw = getattr(args, "tasks", None)
    # gloxi-bench (and this parser) default --tasks to "default". That must
    # not hide the sets named in the matrix. To run only the default set,
    # write tasks = ["default"] in the TOML.
    if raw is None or str(raw) == "default":
        return list(matrix.sets)
    return parse_sets(str(raw))


def main(argv: list[str] | None = None) -> int:
    return cli(build_parser().parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
