#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Compare gloxi-bench JSON runs: a baseline against one or more candidates.

    python3 tools/smart_report.py base.json candidate.json
    python3 tools/smart_report.py --base pick.json --base honesty.json \\
        --candidate after=pick-after.json --candidate after=honesty-after.json \\
        --output report.md

The Markdown report is a table of each set and language with pass counts (not
only percentages), the tasks that passed in the baseline and failed in a
candidate, prompt-token and first-token cost, and the hardware and model
with machine names, user names and home paths removed. It prints numbers
only: it does not call a difference significant.
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# The fifteen languages Gloxi ships, in the order of program_words.toml.
LANGUAGES: tuple[str, ...] = (
    "uk",
    "en",
    "es",
    "pl",
    "de",
    "fr",
    "it",
    "ro",
    "cs",
    "lt",
    "ca",
    "ca@valencia",
    "gl",
    "eu",
    "pt",
)
LANGUAGE_SET = frozenset(LANGUAGES)
UNKNOWN_LANG = "—"

# /home/name, /Users/name, /root, and Windows user profiles. The first path
# component after the prefix is replaced so the report keeps no user name.
_HOME = re.compile(
    r"(?i)(?:"
    r"(?P<posix>(?:/home|/Users|/root)/)(?P<user>[^/\s]+)"
    r"|(?P<win>(?:[A-Za-z]:[\\/]|\\\\)Users[\\/])(?P<winuser>[^\\/\s]+)"
    r")"
)
_MODEL_DATE = re.compile(r".+-\d{4}-\d{2}-\d{2}(?:_\d+)?$")

META_PRIVATE = frozenset(
    {"hostname", "username", "host", "user", "machine_name", "nodename", "home"}
)


class ReportError(Exception):
    """A file could not be read or was not a gloxi-bench results object."""


@dataclass(frozen=True)
class TaskResult:
    """One scored item (a bench task, a pick case, or a dialog)."""

    id: str
    lang: str
    passed: bool
    first_token_s: float | None = None
    prompt_tokens: int | None = None
    failed: tuple[str, ...] = ()


@dataclass
class SetRun:
    """Results of one set (or pick mode) inside a JSON file."""

    name: str
    tasks: list[TaskResult] = field(default_factory=list)
    # When the file already has per-language totals (the offline pick report),
    # use them for the table; per-task rows may only list the misses.
    lang_totals: dict[str, tuple[int, int]] = field(default_factory=dict)


@dataclass
class Run:
    """One named side of the comparison (the baseline, or one candidate)."""

    label: str
    sources: list[str]
    model: str | None = None
    hardware: dict[str, object] = field(default_factory=dict)
    prompt_tokens: int | None = None
    sets: dict[str, SetRun] = field(default_factory=dict)


# --- privacy -----------------------------------------------------------------


def _home_repl(match: re.Match[str]) -> str:
    if match.group("posix"):
        return match.group("posix") + "…"
    return match.group("win") + "…"


def scrub_text(value: str) -> str:
    """Drop home-directory user names from a string; leave the rest as-is."""
    return _HOME.sub(_home_repl, value)


def scrub_label(value: str) -> str:
    return scrub_text(Path(value).name)


# --- numbers -----------------------------------------------------------------


def as_float(value: object) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        number = float(value)
        if number != number or number in {float("inf"), float("-inf")}:
            return None
        return number
    return None


def as_int(value: object) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if value != value or value in {float("inf"), float("-inf")}:
            return None
        if value.is_integer():
            return int(value)
    return None


def as_bool(value: object) -> bool | None:
    if isinstance(value, bool):
        return value
    return None


def median(values: Sequence[float]) -> float | None:
    if not values:
        return None
    return float(statistics.median(values))


# --- language and set names --------------------------------------------------


def language_sort_key(lang: str) -> tuple[int, str]:
    if lang in LANGUAGE_SET:
        return (0, f"{LANGUAGES.index(lang):02d}")
    if lang == UNKNOWN_LANG:
        return (1, "")
    return (2, lang)


def language_of(raw: Mapping[str, Any], task_id: str) -> str:
    """An explicit lang field, else the second id segment when it is a language."""
    for key in ("lang", "language"):
        value = raw.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    parts = task_id.split("-")
    if len(parts) >= 3 and parts[1] in LANGUAGE_SET:
        return parts[1]
    return UNKNOWN_LANG


def set_name_of(data: Mapping[str, Any], path: Path, override: str | None) -> str:
    if override:
        return override
    meta = data.get("meta")
    if isinstance(meta, Mapping):
        for key in ("set", "tasks", "suite"):
            value = meta.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    summary = data.get("summary")
    if isinstance(summary, Mapping) and "by_dialog" in summary:
        return "dialog"
    title = data.get("title")
    if isinstance(title, str) and "function pick" in title.lower():
        return "pick"
    stem = path.stem
    if stem and not _MODEL_DATE.match(stem):
        return stem
    return "default"


# --- loading -----------------------------------------------------------------


def _failed_of(raw: Mapping[str, Any]) -> tuple[str, ...]:
    for key in ("failed_checks", "failed"):
        value = raw.get(key)
        if isinstance(value, list):
            return tuple(str(item) for item in value)
        if isinstance(value, str) and value:
            return (value,)
    return ()


def _task_from_result(raw: object, index: int) -> TaskResult:
    if not isinstance(raw, Mapping):
        raise ReportError(f"results[{index}] must be an object")
    task_id = raw.get("id")
    if not isinstance(task_id, str) or not task_id.strip():
        # Pick misses use intent/lang/variant instead of id.
        intent = raw.get("intent")
        lang = raw.get("lang")
        variant = raw.get("variant")
        if isinstance(intent, str) and isinstance(lang, str):
            tag = variant if isinstance(variant, str) and variant else str(index)
            task_id = f"{intent}/{lang}/{tag}"
        else:
            raise ReportError(f"results[{index}] has no id")
    lang = language_of(raw, task_id)
    passed = as_bool(raw.get("passed"))
    if passed is None and "hit" in raw:
        passed = bool(raw.get("hit"))
    if passed is None:
        raise ReportError(f"results[{index}] ({task_id}) has no passed flag")
    return TaskResult(
        id=task_id,
        lang=lang,
        passed=passed,
        first_token_s=as_float(raw.get("first_token_s")),
        prompt_tokens=as_int(raw.get("prompt_tokens")),
        failed=_failed_of(raw),
    )


def _totals_from_by_language(block: Mapping[str, Any]) -> dict[str, tuple[int, int]]:
    raw = block.get("by_language")
    if not isinstance(raw, Mapping):
        return {}
    out: dict[str, tuple[int, int]] = {}
    for lang, row in raw.items():
        if not isinstance(lang, str):
            continue
        if isinstance(row, Mapping):
            # pick.Bucket: hit/total, or passed/total, or a [passed, total] pair
            passed = as_int(row.get("hit"))
            if passed is None:
                passed = as_int(row.get("passed"))
            total = as_int(row.get("total"))
            if passed is None or total is None:
                continue
            out[lang] = (passed, total)
        elif isinstance(row, list) and len(row) >= 2:
            passed, total = as_int(row[0]), as_int(row[1])
            if passed is None or total is None:
                continue
            out[lang] = (passed, total)
    return out


def _pick_set(name: str, block: Mapping[str, Any]) -> SetRun:
    tasks: list[TaskResult] = []
    misses = block.get("misses")
    if isinstance(misses, list):
        for i, raw in enumerate(misses):
            if not isinstance(raw, Mapping):
                continue
            intent = raw.get("intent")
            lang = raw.get("lang") if isinstance(raw.get("lang"), str) else UNKNOWN_LANG
            variant = raw.get("variant")
            # pick writes the variant as an int: a position in the list of
            # misses would differ between runs and invent regressions.
            if isinstance(variant, bool) or not isinstance(variant, (int, str)) or variant == "":
                tag = str(i)
            else:
                tag = str(variant)
            if not isinstance(intent, str):
                intent = f"miss-{i}"
            tasks.append(
                TaskResult(
                    id=f"{intent}/{lang}/{tag}",
                    lang=str(lang),
                    passed=False,
                    failed=("miss",),
                )
            )
    return SetRun(name=name, tasks=tasks, lang_totals=_totals_from_by_language(block))


def _meta_hardware(meta: Mapping[str, Any]) -> dict[str, object]:
    hardware: dict[str, object] = {}
    for key in ("cpu", "cpu_threads", "ram_gb", "server_peak_mb", "server_anon_peak_mb"):
        if key in meta and meta[key] is not None:
            value = meta[key]
            hardware[key] = scrub_text(value) if isinstance(value, str) else value
    return hardware


def _meta_prompt_tokens(meta: Mapping[str, Any]) -> int | None:
    for key in ("prompt_tokens", "system_prompt_tokens", "system_tokens"):
        value = as_int(meta.get(key))
        if value is not None:
            return value
    return None


def parse_data(data: Mapping[str, Any], path: Path, set_override: str | None) -> list[SetRun]:
    """Normalise one JSON object into one or more sets."""
    if "isolated" in data and "sequential" in data:
        isolated = data["isolated"]
        sequential = data["sequential"]
        if not isinstance(isolated, Mapping) or not isinstance(sequential, Mapping):
            raise ReportError(f"{path.name}: pick report is missing mode objects")
        base = set_name_of(data, path, set_override)
        if base == path.stem and base in {"pick", "pick.json"}:
            base = "pick"
        return [
            _pick_set(f"{base} / isolated", isolated),
            _pick_set(f"{base} / sequential", sequential),
        ]

    results = data.get("results")
    if not isinstance(results, list):
        raise ReportError(
            f"{path.name}: not a gloxi-bench results object (need 'results' or a pick report)"
        )
    name = set_name_of(data, path, set_override)
    tasks = [_task_from_result(raw, i) for i, raw in enumerate(results)]
    totals = {}
    summary = data.get("summary")
    if isinstance(summary, Mapping):
        totals = _totals_from_by_language(summary)
    if not totals:
        counts: dict[str, list[int]] = defaultdict(lambda: [0, 0])
        for task in tasks:
            counts[task.lang][1] += 1
            if task.passed:
                counts[task.lang][0] += 1
        totals = {lang: (vals[0], vals[1]) for lang, vals in counts.items()}
    return [SetRun(name=name, tasks=tasks, lang_totals=totals)]


def load_file(
    path: Path, set_override: str | None = None
) -> tuple[dict[str, object], list[SetRun]]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ReportError(f"{path}: cannot read: {exc}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ReportError(f"{path.name}: invalid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ReportError(f"{path.name}: JSON root must be an object")
    sets = parse_data(data, path, set_override)
    meta = data.get("meta") if isinstance(data.get("meta"), Mapping) else {}
    header = {
        "model": meta.get("model") if isinstance(meta.get("model"), str) else data.get("title"),
        "hardware": _meta_hardware(meta) if isinstance(meta, Mapping) else {},
        "prompt_tokens": _meta_prompt_tokens(meta) if isinstance(meta, Mapping) else None,
        "date": meta.get("date") if isinstance(meta, Mapping) else None,
    }
    return header, sets


def parse_spec(spec: str) -> tuple[str | None, Path]:
    """LABEL=PATH, or just PATH (LABEL is then a set override only for --base)."""
    if "=" in spec and not spec.startswith("="):
        label, raw = spec.split("=", 1)
        label = label.strip()
        if label and raw:
            return label, Path(raw)
    return None, Path(spec)


def add_file(run: Run, path: Path, set_override: str | None) -> None:
    header, sets = load_file(path, set_override)
    run.sources.append(scrub_label(str(path)))
    model = header.get("model")
    if isinstance(model, str) and model.strip() and not run.model:
        run.model = scrub_text(model.strip())
    hardware = header.get("hardware")
    if isinstance(hardware, dict) and hardware and not run.hardware:
        run.hardware = hardware
    tokens = header.get("prompt_tokens")
    if isinstance(tokens, int):
        run.prompt_tokens = (run.prompt_tokens or 0) + tokens
    for item in sets:
        if item.name in run.sets:
            existing = run.sets[item.name]
            existing.tasks.extend(item.tasks)
            for lang, pair in item.lang_totals.items():
                passed, total = existing.lang_totals.get(lang, (0, 0))
                existing.lang_totals[lang] = (passed + pair[0], total + pair[1])
        else:
            run.sets[item.name] = item


def build_run(label: str, specs: Sequence[str], *, label_is_set: bool) -> Run:
    run = Run(label=label, sources=[])
    for spec in specs:
        override, path = parse_spec(spec)
        # --base NAME=file.json  → NAME is the set. --candidate after=file.json
        # → "after" is the candidate label (already applied by the caller).
        set_override = override if label_is_set else None
        add_file(run, path, set_override)
    if run.prompt_tokens is None:
        summed = 0
        found = False
        for item in run.sets.values():
            for task in item.tasks:
                if task.prompt_tokens is not None:
                    summed += task.prompt_tokens
                    found = True
        if found:
            run.prompt_tokens = summed
    return run


def first_token_median(run: Run) -> float | None:
    values = [
        task.first_token_s
        for item in run.sets.values()
        for task in item.tasks
        if task.first_token_s is not None
    ]
    return median(values)


# --- markdown ----------------------------------------------------------------


def cell_counts(passed: int, total: int) -> str:
    if total == 0:
        return "—"
    rate = 100.0 * passed / total
    # One decimal when needed, no trailing artefact; always with the counts.
    pct = f"{int(rate)}%" if rate == int(rate) else f"{rate:.1f}%"
    return f"{passed}/{total} ({pct})"


def cell_delta(base_passed: int, cand_passed: int) -> str:
    delta = cand_passed - base_passed
    if delta == 0:
        return "0"
    return f"{delta:+d}"


def set_sort_key(name: str) -> tuple[str, str]:
    return (name.lower(), name)


def iter_set_langs(base: Run, cand: Run) -> list[tuple[str, str]]:
    names = sorted(set(base.sets) | set(cand.sets), key=set_sort_key)
    rows: list[tuple[str, str]] = []
    for name in names:
        langs = set()
        if name in base.sets:
            langs.update(base.sets[name].lang_totals)
        if name in cand.sets:
            langs.update(cand.sets[name].lang_totals)
        for lang in sorted(langs, key=language_sort_key):
            rows.append((name, lang))
    return rows


def counts_of(run: Run, name: str, lang: str) -> tuple[int, int] | None:
    item = run.sets.get(name)
    if item is None:
        return None
    if lang in item.lang_totals:
        return item.lang_totals[lang]
    return (0, 0)


def hardware_lines(run: Run) -> list[str]:
    hw = run.hardware
    bits: list[str] = []
    cpu = hw.get("cpu")
    threads = hw.get("cpu_threads")
    ram = hw.get("ram_gb")
    if cpu or threads or ram is not None:
        parts = []
        if isinstance(cpu, str) and cpu.strip():
            parts.append(scrub_text(cpu.strip()))
        if threads is not None:
            parts.append(f"{threads} потоків")
        if ram is not None:
            parts.append(f"{ram} ГБ RAM")
        bits.append(", ".join(parts))
    peak = hw.get("server_peak_mb")
    anon = hw.get("server_anon_peak_mb")
    if peak is not None:
        bits.append(f"пік пам'яті сервера моделі {peak} МБ")
    if anon is not None:
        bits.append(f"власна пам'ять сервера (без файла моделі) {anon} МБ")
    return bits


def fmt_tokens(value: int | None) -> str:
    return "не виміряно" if value is None else str(value)


def fmt_seconds(value: float | None) -> str:
    if value is None:
        return "не виміряно"
    return f"{value:.2f}"


def task_key(task: TaskResult) -> tuple[str, str]:
    """Identity of a scored item: id plus language (dialogs reuse one id)."""
    return (task.id, task.lang)


def task_index(item: SetRun) -> dict[tuple[str, str], TaskResult]:
    """The last row wins when the same id and language appear twice."""
    return {task_key(task): task for task in item.tasks}


def _miss_only(item: SetRun) -> bool:
    """True when the file lists misses, not every case (offline pick report)."""
    if not item.lang_totals:
        return False
    return not _has_full_task_list(item)


def regressions(base: Run, cand: Run) -> list[tuple[str, str, TaskResult, TaskResult]]:
    out: list[tuple[str, str, TaskResult, TaskResult]] = []
    for name in sorted(set(base.sets) & set(cand.sets), key=set_sort_key):
        left_item, right_item = base.sets[name], cand.sets[name]
        if _miss_only(left_item) or _miss_only(right_item):
            left_misses = {task.id: task for task in left_item.tasks if not task.passed}
            right_misses = {task.id: task for task in right_item.tasks if not task.passed}
            for task_id in sorted(set(right_misses) - set(left_misses)):
                b = right_misses[task_id]
                a = TaskResult(id=b.id, lang=b.lang, passed=True)
                out.append((name, b.lang, a, b))
            continue
        left = task_index(left_item)
        right = task_index(right_item)
        for key in sorted(set(left) & set(right)):
            a, b = left[key], right[key]
            if a.passed and not b.passed:
                out.append((name, b.lang or a.lang, a, b))
    return out


def only_in(left: Run, right: Run) -> list[tuple[str, str]]:
    rows: list[tuple[str, str]] = []
    for name in sorted(set(left.sets) | set(right.sets), key=set_sort_key):
        if name not in left.sets or name not in right.sets:
            continue
        a = task_index(left.sets[name])
        b = task_index(right.sets[name])
        # Skip pick-style sets: they only list misses, so "only in" would
        # just be "missed here, not there" and is already the regression list.
        if left.sets[name].lang_totals and not _has_full_task_list(left.sets[name]):
            continue
        if right.sets[name].lang_totals and not _has_full_task_list(right.sets[name]):
            continue
        for key in sorted(set(a) - set(b)):
            rows.append((name, _id_label(*key)))
    return rows


def _id_label(task_id: str, lang: str) -> str:
    if lang and lang != UNKNOWN_LANG and lang not in task_id:
        return f"{task_id} ({lang})"
    return task_id


def _has_full_task_list(item: SetRun) -> bool:
    total = sum(pair[1] for pair in item.lang_totals.values())
    return bool(item.tasks) and len(item.tasks) == total


def render_comparison(base: Run, cand: Run) -> list[str]:
    lines = [
        f"## Порівняння: {scrub_text(base.label)} → {scrub_text(cand.label)}",
        "",
        "| Набір | Мова | База | Кандидат | Різниця |",
        "| --- | --- | --- | --- | --- |",
    ]
    rows = iter_set_langs(base, cand)
    if not rows:
        lines.append("| — | — | — | — | — |")
    for name, lang in rows:
        left = counts_of(base, name, lang)
        right = counts_of(cand, name, lang)
        left_cell = cell_counts(*left) if left is not None else "немає"
        right_cell = cell_counts(*right) if right is not None else "немає"
        if left is not None and right is not None:
            # Difference in passed counts. If the totals differ, still show it
            # and name the totals in the cells; do not invent a verdict.
            delta = cell_delta(left[0], right[0])
            if left[1] != right[1]:
                delta = f"{delta} (різний знаменник: {left[1]} → {right[1]})"
        else:
            delta = "—"
        lines.append(
            f"| {scrub_text(name)} | {scrub_text(lang)} | {left_cell} | {right_cell} | {delta} |"
        )
    lines.append("")

    worse = regressions(base, cand)
    lines += ["### Що стало гірше", ""]
    if not worse:
        lines.append("Немає: жодна спільна задача не пройшла в базі й не провалилась у кандидата.")
        lines.append("")
    else:
        lines += [
            f"Задач, що пройшли в базі й провалились у кандидата: {len(worse)}.",
            "",
            "| Набір | Мова | Задача | Перевірки кандидата |",
            "| --- | --- | --- | --- |",
        ]
        for name, lang, _a, b in worse:
            failed = ", ".join(scrub_text(x) for x in b.failed) or "провал"
            lines.append(
                f"| {scrub_text(name)} | {scrub_text(lang)} | {scrub_text(b.id)} | {failed} |"
            )
        lines.append("")

    missing = only_in(base, cand)
    extra = only_in(cand, base)
    if missing or extra:
        lines += ["### Задачі не в обох прогонах", ""]
        if missing:
            lines.append("Лише в базі: " + ", ".join(f"{n}/{i}" for n, i in missing) + ".")
        if extra:
            lines.append("Лише в кандидата: " + ", ".join(f"{n}/{i}" for n, i in extra) + ".")
        lines.append("")
    return lines


def render_cost(base: Run, candidates: Sequence[Run]) -> list[str]:
    lines = [
        "## Ціна",
        "",
        "| Прогін | Токени промпту | Медіана часу до першого слова, с |",
        "| --- | --- | --- |",
    ]
    for run in (base, *candidates):
        lines.append(
            f"| {scrub_text(run.label)} | {fmt_tokens(run.prompt_tokens)} | "
            f"{fmt_seconds(first_token_median(run))} |"
        )
    lines.append("")
    return lines


def render_hardware(base: Run, candidates: Sequence[Run]) -> list[str]:
    lines = ["## Залізо й модель", ""]
    for run in (base, *candidates):
        model = scrub_text(run.model) if run.model else "не вказано"
        lines.append(f"- {scrub_text(run.label)}: модель {model}")
        bits = hardware_lines(run)
        if bits:
            for bit in bits:
                lines.append(f"  - {bit}")
        else:
            lines.append("  - залізо не вказано")
    lines.append("")
    lines.append("Імена машин, імена користувачів і шляхи домівки у звіт не входять.")
    lines.append("")
    return lines


def render(base: Run, candidates: Sequence[Run]) -> str:
    sources = ", ".join(base.sources)
    lines = [
        "# Звіт «до / після»",
        "",
        f"База: {scrub_text(base.label)} (файли: {sources}).",
        "Кандидати: "
        + ", ".join(f"{scrub_text(c.label)} ({', '.join(c.sources)})" for c in candidates)
        + ".",
        "",
        "Числа — кількість пройдених задач і частка, без вигаданих порогів.",
        "",
    ]
    for cand in candidates:
        lines += render_comparison(base, cand)
    lines += render_cost(base, candidates)
    lines += render_hardware(base, candidates)
    return "\n".join(lines) + "\n"


# --- command line ------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="smart_report",
        description=(
            "Compare gloxi-bench JSON results (baseline vs candidates) "
            "and write a Markdown before/after report."
        ),
    )
    p.add_argument(
        "files",
        nargs="*",
        help="baseline JSON, then one or more candidate JSON files",
    )
    p.add_argument(
        "--base",
        action="append",
        default=[],
        metavar="[SET=]PATH",
        help="baseline results (repeatable; SET= overrides the set name)",
    )
    p.add_argument(
        "--candidate",
        action="append",
        default=[],
        metavar="[NAME=]PATH",
        help="candidate results (repeatable; NAME= groups files as one candidate)",
    )
    p.add_argument(
        "-o",
        "--output",
        type=Path,
        help="also write the Markdown report to this file",
    )
    # D107: off unless both flags are passed. Existing one-file comparisons
    # stay unchanged.
    p.add_argument(
        "--repeat-base",
        type=Path,
        default=None,
        metavar="DIR",
        help="D106 repeat series folder (baseline); use with --repeat-candidate",
    )
    p.add_argument(
        "--repeat-candidate",
        type=Path,
        default=None,
        metavar="DIR",
        help="D106 repeat series folder (candidate); use with --repeat-base",
    )
    return p


def collect_runs(args: argparse.Namespace) -> tuple[Run, list[Run]]:
    base_specs = list(args.base)
    cand_groups: dict[str, list[str]] = {}
    cand_order: list[str] = []
    for spec in args.candidate:
        name, path = parse_spec(spec)
        if name is None:
            label = scrub_label(str(path))
            cand_groups.setdefault(label, []).append(str(path))
            if label not in cand_order:
                cand_order.append(label)
        else:
            cand_groups.setdefault(name, []).append(str(path))
            if name not in cand_order:
                cand_order.append(name)

    positionals = list(args.files)
    if positionals and not base_specs:
        base_specs.append(positionals.pop(0))
        while positionals:
            raw = positionals.pop(0)
            label = scrub_label(raw)
            cand_groups.setdefault(label, []).append(raw)
            if label not in cand_order:
                cand_order.append(label)
    elif positionals:
        raise ReportError("pass either positional files or --base/--candidate, not a mix")

    if not base_specs or not cand_order:
        raise ReportError("need a baseline and at least one candidate")

    base = build_run("база", base_specs, label_is_set=True)
    candidates = [build_run(name, cand_groups[name], label_is_set=False) for name in cand_order]
    return base, candidates


def _load_compare_repeats():
    """``tools/compare_repeats.py`` (D107), loaded from this folder."""
    import importlib.util

    path = Path(__file__).resolve().parent / "compare_repeats.py"
    if not path.is_file():
        return None
    name = "compare_repeats"
    if name in sys.modules and getattr(sys.modules[name], "__file__", None):
        existing = Path(sys.modules[name].__file__).resolve()
        if existing == path.resolve():
            return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _run_repeat_compare(args: argparse.Namespace) -> int:
    """Dispatch to D107 when ``--repeat-base`` / ``--repeat-candidate`` are set."""
    if args.repeat_base is None or args.repeat_candidate is None:
        print(
            "smart_report: need both --repeat-base and --repeat-candidate",
            file=sys.stderr,
        )
        return 2
    module = _load_compare_repeats()
    if module is None:
        print("smart_report: cannot import tools/compare_repeats.py", file=sys.stderr)
        return 1
    argv = [
        "--base",
        str(args.repeat_base),
        "--candidate",
        str(args.repeat_candidate),
    ]
    if args.output is not None:
        argv += ["--output", str(args.output)]
    return int(module.main(argv))


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.repeat_base is not None or args.repeat_candidate is not None:
        return _run_repeat_compare(args)
    if not args.files and not args.base and not args.candidate:
        parser.print_help(sys.stderr)
        return 2
    try:
        base, candidates = collect_runs(args)
        text = render(base, candidates)
    except ReportError as exc:
        print(f"smart_report: {exc}", file=sys.stderr)
        return 1
    sys.stdout.write(text)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
        print(f"Report: {args.output}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
