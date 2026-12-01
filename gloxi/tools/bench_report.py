#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build a Markdown report of open Gloxi model measurements from result files.

    python3 tools/bench_report.py run.json
    python3 tools/bench_report.py default.json uk-quality.json --previous prev.json
    python3 tools/bench_report.py run.json --output report.md

Reads the JSON files that ``gloxi-bench`` writes (``meta``, ``results``).
Several current files are combined: typically the default set and
``uk-quality`` from one session. Hardware and the model are shown; the
machine name, the user name and home-directory paths are stripped, so the
report can be published as the open measurements.

Figures are recomputed from the result rows (the embedded ``summary`` is
ignored):

* median and 90th percentile of the full response time, and of the time
  to the first token when present;
* tokens per second: from ``tokens_per_s`` / ``tokens_per_second`` /
  ``completion_tokens`` (or ``tokens``) when the file has them, otherwise
  a documented estimate (4 characters ≈ 1 token), labelled as such;
* pass rate by category, in a stable order.

``--previous`` adds a comparison against an earlier result file.

Deterministic: no clock, no network, no absolute paths. The same inputs
give the same bytes. Stdlib only.

Exit code: 0 on success, 1 when a result file cannot be used, 2 for usage.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

CHARS_PER_TOKEN = 4
MAX_FILE_BYTES = 32 * 1024 * 1024

# Order of the built-in sets (tasks.toml, then uk_quality.toml). Anything
# else follows, sorted by name.
CATEGORY_ORDER = (
    "розмова",
    "довідка",
    "текст",
    "структура",
    "маршрут",
    "встановлення",
    "безпека",
    "uk-якість",
    "uk-безпека",
)

DROP_META_KEYS = frozenset(
    {
        "hostname",
        "host",
        "nodename",
        "machine",
        "machine_name",
        "computer",
        "computer_name",
        "username",
        "user",
        "user_name",
        "login",
        "home",
        "homedir",
        "home_dir",
        "home_path",
    }
)

# /home/name, /Users/name, /root, and Windows user profiles. The first path
# component after the prefix is dropped so the report keeps no user name.
HOME_PATH = re.compile(
    r"(?P<unix>(?:(?:/var)?/home|/Users)/)(?P<who>[^/\s]+)"
    r"|(?P<root>/root)(?=/|\s|$)"
    r"|(?P<win>[A-Za-z]:[\\/]Users[\\/])(?P<winwho>[^\\/\s]+)"
)


class ReportError(Exception):
    """A result file cannot be turned into a report. The message is 'path: problem'."""


@dataclass(frozen=True)
class Row:
    id: str
    category: str
    passed: bool
    failed_checks: tuple[str, ...]
    first_token_s: float | None
    total_s: float | None
    chars_per_s: float | None
    tokens_per_s: float | None
    tokens_estimated: bool
    error: str | None
    source: str


@dataclass
class Run:
    source: str
    model: str
    date: str
    cpu: str
    cpu_threads: int | None
    ram_gb: float | None
    server_peak_mb: float | None
    server_anon_peak_mb: float | None
    rows: list[Row] = field(default_factory=list)


@dataclass(frozen=True)
class Stats:
    tasks: int
    passed: int
    errors: int
    median_total_s: float | None
    p90_total_s: float | None
    median_first_token_s: float | None
    p90_first_token_s: float | None
    median_tokens_per_s: float | None
    p90_tokens_per_s: float | None
    tokens_estimated: bool
    median_chars_per_s: float | None
    by_category: dict[str, tuple[int, int]]


# --- numbers --------------------------------------------------------------------


def is_finite(value: float | None) -> bool:
    return value is not None and math.isfinite(value)


def as_float(value: object, path: str, field: str) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ReportError(f"{path}: {field} must be a number")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ReportError(f"{path}: {field} must be a number") from exc
    if not math.isfinite(number):
        return None
    return number


def as_int(value: object, path: str, field: str) -> int | None:
    number = as_float(value, path, field)
    if number is None:
        return None
    if not number.is_integer():
        raise ReportError(f"{path}: {field} must be a whole number")
    return int(number)


def percentile(values: Sequence[float], p: float) -> float | None:
    """Linear interpolation between the closest ranks (C = 'linear').

    ``p`` is in the closed interval [0, 100]. An empty series is ``None``.
    """
    if not values:
        return None
    xs = sorted(values)
    if len(xs) == 1 or p <= 0:
        return xs[0]
    if p >= 100:
        return xs[-1]
    k = (len(xs) - 1) * (p / 100.0)
    low = math.floor(k)
    high = math.ceil(k)
    if low == high:
        return xs[low]
    return xs[low] * (high - k) + xs[high] * (k - low)


def median(values: Sequence[float]) -> float | None:
    return percentile(values, 50)


def generation_time(total_s: float | None, first_token_s: float | None) -> float | None:
    if not is_finite(total_s) or total_s is None:
        return None
    first = first_token_s if is_finite(first_token_s) and first_token_s is not None else 0.0
    spent = total_s - first
    return spent if spent > 0 else None


def estimate_tokens(text: str) -> int:
    """Tokenizer-free count used only when the result has no token field."""
    if not text:
        return 0
    return max(1, (len(text) + CHARS_PER_TOKEN - 1) // CHARS_PER_TOKEN)


# --- privacy --------------------------------------------------------------------


def _home_repl(match: re.Match[str]) -> str:
    if match.group("unix"):
        return match.group("unix") + "…"
    if match.group("root"):
        return "/root"
    return match.group("win") + "…"


def scrub_text(value: str) -> str:
    """Drop home-directory paths (and the user name they carry) from a string."""
    return HOME_PATH.sub(_home_repl, value)


def scrub_label(value: str) -> str:
    # A single path component after a home prefix, or a leftover Windows one.
    return scrub_text(value).replace("\n", " ").replace("\r", " ").strip()


# --- loading --------------------------------------------------------------------


def category_key(name: str) -> tuple[int, int | str]:
    try:
        return (0, CATEGORY_ORDER.index(name))
    except ValueError:
        return (1, name)


def sorted_categories(names: Iterable[str]) -> list[str]:
    return sorted(names, key=category_key)


def tokens_per_s_from_raw(
    raw: Mapping[str, object],
    path: str,
    index: int,
    total_s: float | None,
    first_token_s: float | None,
) -> tuple[float | None, bool]:
    prefix = f"{path}: results[{index}]"
    for key in ("tokens_per_s", "tokens_per_second"):
        if key in raw and raw[key] not in (None, ""):
            value = as_float(raw[key], path, f"results[{index}].{key}")
            return (value, False) if is_finite(value) else (None, False)
    tokens = None
    for key in ("completion_tokens", "tokens"):
        if key in raw and raw[key] not in (None, ""):
            counted = as_float(raw[key], path, f"results[{index}].{key}")
            if counted is not None and counted < 0:
                raise ReportError(f"{prefix}: {key} must not be negative")
            tokens = counted
            break
    spent = generation_time(total_s, first_token_s)
    if tokens is not None and spent is not None:
        return tokens / spent, False
    answer = raw.get("answer")
    if isinstance(answer, str) and answer and spent is not None:
        return estimate_tokens(answer) / spent, True
    chars = as_float(raw.get("chars_per_s"), path, f"results[{index}].chars_per_s")
    if is_finite(chars) and chars is not None and chars > 0:
        return chars / CHARS_PER_TOKEN, True
    return None, False


def parse_row(raw: object, path: str, index: int, source: str) -> Row:
    if not isinstance(raw, dict):
        raise ReportError(f"{path}: results[{index}] must be an object")
    ident = raw.get("id")
    if not isinstance(ident, str) or not ident.strip():
        raise ReportError(f"{path}: results[{index}] has no id")
    category = raw.get("category")
    if category is None:
        category = ""
    if not isinstance(category, str):
        raise ReportError(f"{path}: results[{index}].category must be a string")
    checks = raw.get("failed_checks") or []
    if not isinstance(checks, list) or not all(isinstance(c, str) for c in checks):
        raise ReportError(f"{path}: results[{index}].failed_checks must be a list of strings")
    error = raw.get("error")
    if error is not None and not isinstance(error, str):
        raise ReportError(f"{path}: results[{index}].error must be a string")
    if "passed" in raw:
        if not isinstance(raw["passed"], bool):
            raise ReportError(f"{path}: results[{index}].passed must be a boolean")
        passed = raw["passed"]
    else:
        passed = not checks and not error
    total_s = as_float(raw.get("total_s"), path, f"results[{index}].total_s")
    first_token_s = as_float(raw.get("first_token_s"), path, f"results[{index}].first_token_s")
    chars_per_s = as_float(raw.get("chars_per_s"), path, f"results[{index}].chars_per_s")
    tokens_per_s, estimated = tokens_per_s_from_raw(raw, path, index, total_s, first_token_s)
    return Row(
        id=scrub_label(ident),
        category=scrub_label(category),
        passed=passed,
        failed_checks=tuple(checks),
        first_token_s=first_token_s,
        total_s=total_s,
        chars_per_s=chars_per_s,
        tokens_per_s=tokens_per_s,
        tokens_estimated=estimated and tokens_per_s is not None,
        error=error,
        source=source,
    )


def parse_meta(meta: object, path: str) -> dict[str, object]:
    if meta is None:
        meta = {}
    if not isinstance(meta, dict):
        raise ReportError(f"{path}: meta must be an object")
    clean: dict[str, object] = {}
    for key, value in meta.items():
        if not isinstance(key, str) or key.lower() in DROP_META_KEYS:
            continue
        if isinstance(value, str):
            clean[key] = scrub_text(value)
        else:
            clean[key] = value
    return clean


def load_run(path: Path) -> Run:
    label = path.name
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise ReportError(f"{label}: cannot read the file ({exc.strerror})") from exc
    if path.is_dir():
        raise ReportError(f"{label}: is a directory, not a result file")
    if size > MAX_FILE_BYTES:
        raise ReportError(f"{label}: file is {size} bytes; the limit is {MAX_FILE_BYTES}")
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ReportError(f"{label}: not UTF-8") from exc
    except OSError as exc:
        raise ReportError(f"{label}: cannot read the file ({exc.strerror})") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ReportError(f"{label}: not valid JSON (line {exc.lineno})") from exc
    if not isinstance(data, dict):
        raise ReportError(f"{label}: a gloxi-bench result file must be a JSON object")
    raw_results = data.get("results")
    if not isinstance(raw_results, list):
        raise ReportError(f"{label}: results must be a list")
    if not raw_results:
        raise ReportError(f"{label}: no results")
    source = scrub_label(path.name)
    rows = [parse_row(item, label, i, source) for i, item in enumerate(raw_results)]
    meta = parse_meta(data.get("meta"), label)
    model = meta.get("model")
    date = meta.get("date")
    cpu = meta.get("cpu")
    return Run(
        source=source,
        model=scrub_label(str(model)) if model not in (None, "") else "—",
        date=scrub_label(str(date)) if date not in (None, "") else "—",
        cpu=scrub_label(str(cpu)) if cpu not in (None, "") else "—",
        cpu_threads=as_int(meta.get("cpu_threads"), label, "cpu_threads"),
        ram_gb=as_float(meta.get("ram_gb"), label, "ram_gb"),
        server_peak_mb=as_float(meta.get("server_peak_mb"), label, "server_peak_mb"),
        server_anon_peak_mb=as_float(meta.get("server_anon_peak_mb"), label, "server_anon_peak_mb"),
        rows=rows,
    )


def load_runs(paths: Sequence[Path]) -> list[Run]:
    runs = [load_run(path) for path in paths]
    return sorted(runs, key=lambda run: (run.date, run.source))


def combine_rows(runs: Sequence[Run]) -> list[Row]:
    rows: list[Row] = []
    for run in runs:
        rows.extend(run.rows)
    return rows


# --- statistics -----------------------------------------------------------------


def timed_rows(rows: Iterable[Row]) -> list[Row]:
    """Rows that produced an answer, so they belong in the time and speed figures."""
    return [row for row in rows if row.error is None]


def summarise(rows: Sequence[Row]) -> Stats:
    rows = list(rows)
    ok = timed_rows(rows)
    totals = [row.total_s for row in ok if is_finite(row.total_s)]
    firsts = [row.first_token_s for row in ok if is_finite(row.first_token_s)]
    speeds = [row.tokens_per_s for row in ok if is_finite(row.tokens_per_s)]
    chars = [row.chars_per_s for row in ok if is_finite(row.chars_per_s)]
    estimated = any(row.tokens_estimated for row in ok if is_finite(row.tokens_per_s))
    by_cat: dict[str, list[Row]] = {}
    for row in rows:
        by_cat.setdefault(row.category, []).append(row)
    return Stats(
        tasks=len(rows),
        passed=sum(1 for row in rows if row.passed),
        errors=sum(1 for row in rows if row.error is not None),
        median_total_s=_round(median(totals), 2),
        p90_total_s=_round(percentile(totals, 90), 2),
        median_first_token_s=_round(median(firsts), 2),
        p90_first_token_s=_round(percentile(firsts, 90), 2),
        median_tokens_per_s=_round(median(speeds), 1),
        p90_tokens_per_s=_round(percentile(speeds, 90), 1),
        tokens_estimated=estimated,
        median_chars_per_s=_round(median(chars), 1),
        by_category={
            name: (sum(1 for row in group if row.passed), len(group))
            for name, group in by_cat.items()
        },
    )


def _round(value: float | None, digits: int) -> float | None:
    if value is None:
        return None
    return round(value, digits)


# --- markdown -------------------------------------------------------------------


def cell(value: object) -> str:
    text = "—" if value is None else str(value)
    return text.replace("\r", " ").replace("\n", " ").replace("|", "\\|").strip() or "—"


def fmt_seconds(value: float | None) -> str:
    return "—" if value is None else f"{value:.2f}"


def fmt_speed(value: float | None) -> str:
    return "—" if value is None else f"{value:.1f}"


def fmt_ram(value: float | None, unit: str) -> str:
    if value is None:
        return "не виміряно"
    return f"{value} {unit}"


def uk_threads(count: int) -> str:
    n = abs(count) % 100
    last = n % 10
    if n // 10 == 1:
        word = "потоків"
    elif last == 1:
        word = "потік"
    elif 2 <= last <= 4:
        word = "потоки"
    else:
        word = "потоків"
    return f"{count} {word}"


def hardware_line(runs: Sequence[Run]) -> list[str]:
    signatures = []
    seen: set[tuple[object, ...]] = set()
    for run in runs:
        key = (run.cpu, run.cpu_threads, run.ram_gb, run.server_peak_mb, run.server_anon_peak_mb)
        if key in seen:
            continue
        seen.add(key)
        signatures.append(run)
    lines = []
    for run in signatures:
        threads = uk_threads(run.cpu_threads) if run.cpu_threads is not None else "— потоків"
        ram = f"{run.ram_gb} ГБ RAM" if run.ram_gb is not None else "— ГБ RAM"
        prefix = f"- Залізо ({run.source}): " if len(signatures) > 1 else "- Залізо: "
        lines.append(f"{prefix}{cell(run.cpu)}, {threads}, {ram}")
        if run.server_peak_mb is not None or len(signatures) == 1:
            lines.append(
                "- Пам'ять сервера моделі (пік VmHWM, разом із файлом моделі): "
                f"{fmt_ram(run.server_peak_mb, 'МБ')}"
            )
        if run.server_anon_peak_mb is not None or len(signatures) == 1:
            lines.append(
                "- Власна пам'ять сервера (пік RssAnon, без файлу моделі): "
                f"{fmt_ram(run.server_anon_peak_mb, 'МБ')}"
            )
    return lines


def models_line(runs: Sequence[Run]) -> str:
    models = []
    seen: set[str] = set()
    for run in runs:
        if run.model not in seen:
            models.append(run.model)
            seen.add(run.model)
    if len(models) == 1:
        return f"- Модель: {cell(models[0])}"
    parts = [f"{cell(run.model)} ({run.source})" for run in runs]
    return "- Моделі: " + ", ".join(parts)


def dates_line(runs: Sequence[Run]) -> str:
    dates = []
    seen: set[str] = set()
    for run in runs:
        if run.date not in seen:
            dates.append(run.date)
            seen.add(run.date)
    return f"- Дата: {cell(', '.join(dates))}"


def sources_line(runs: Sequence[Run]) -> str:
    names = ", ".join(f"`{run.source}`" for run in runs)
    return f"- Джерела: {names}"


def pass_rate(passed: int, total: int) -> str:
    if total <= 0:
        return "—"
    percent = round(100 * passed / total)
    return f"{passed} з {total} ({percent}%)"


def tokens_note(stats: Stats) -> str:
    if stats.median_tokens_per_s is None and stats.p90_tokens_per_s is None:
        return ""
    if stats.tokens_estimated:
        return f" (оцінка: {CHARS_PER_TOKEN} символи ≈ 1 токен)"
    return ""


def delta(now: float | None, then: float | None, digits: int) -> str:
    if now is None or then is None:
        return "—"
    change = round(now - then, digits)
    sign = "+" if change > 0 else ""
    return f"{change:.{digits}f}" if change == 0 else f"{sign}{change:.{digits}f}"


def title_for(runs: Sequence[Run]) -> str:
    models = []
    seen: set[str] = set()
    for run in runs:
        if run.model not in seen:
            models.append(run.model)
            seen.add(run.model)
    if len(models) == 1 and models[0] != "—":
        return f"# Заміри: {cell(models[0])}"
    return "# Заміри"


def common_rows(current: Sequence[Row], previous: Sequence[Row]) -> tuple[list[Row], list[Row]]:
    prev_by_id: dict[str, list[Row]] = {}
    for row in previous:
        prev_by_id.setdefault(row.id, []).append(row)
    used: dict[str, int] = {}
    cur_match: list[Row] = []
    prev_match: list[Row] = []
    for row in current:
        bucket = prev_by_id.get(row.id) or []
        index = used.get(row.id, 0)
        if index < len(bucket):
            cur_match.append(row)
            prev_match.append(bucket[index])
            used[row.id] = index + 1
    return cur_match, prev_match


def only_ids(left: Sequence[Row], right: Sequence[Row]) -> list[str]:
    right_ids = {row.id for row in right}
    seen: set[str] = set()
    names: list[str] = []
    for row in left:
        if row.id not in right_ids and row.id not in seen:
            names.append(row.id)
            seen.add(row.id)
    return names


def comparison_section(current: Sequence[Row], previous_run: Run) -> list[str]:
    prev_rows = previous_run.rows
    now = summarise(current)
    then = summarise(prev_rows)
    shared_now, shared_then = common_rows(current, prev_rows)
    shared_now_stats = summarise(shared_now) if shared_now else None
    shared_then_stats = summarise(shared_then) if shared_then else None
    lines = [
        "## Порівняння з попереднім",
        "",
        f"- Попередній файл: `{previous_run.source}`"
        f" ({cell(previous_run.model)}, {cell(previous_run.date)})",
        "",
        "| Показник | Зараз | Було | Зміна |",
        "| --- | --- | --- | --- |",
        f"| Пройдено | {pass_rate(now.passed, now.tasks)} "
        f"| {pass_rate(then.passed, then.tasks)} | — |",
    ]
    if shared_now_stats and shared_then_stats:
        lines.append(
            f"| Пройдено на спільних завданнях | "
            f"{pass_rate(shared_now_stats.passed, shared_now_stats.tasks)} | "
            f"{pass_rate(shared_then_stats.passed, shared_then_stats.tasks)} | — |"
        )
    lines += [
        f"| Медіана часу відповіді, с | {fmt_seconds(now.median_total_s)} "
        f"| {fmt_seconds(then.median_total_s)} | "
        f"{delta(now.median_total_s, then.median_total_s, 2)} |",
        f"| p90 часу відповіді, с | {fmt_seconds(now.p90_total_s)} "
        f"| {fmt_seconds(then.p90_total_s)} | {delta(now.p90_total_s, then.p90_total_s, 2)} |",
        f"| Медіана часу до першого токена, с | {fmt_seconds(now.median_first_token_s)} "
        f"| {fmt_seconds(then.median_first_token_s)} | "
        f"{delta(now.median_first_token_s, then.median_first_token_s, 2)} |",
        f"| p90 часу до першого токена, с | {fmt_seconds(now.p90_first_token_s)} "
        f"| {fmt_seconds(then.p90_first_token_s)} | "
        f"{delta(now.p90_first_token_s, then.p90_first_token_s, 2)} |",
        f"| Медіана ток/с | {fmt_speed(now.median_tokens_per_s)} "
        f"| {fmt_speed(then.median_tokens_per_s)} | "
        f"{delta(now.median_tokens_per_s, then.median_tokens_per_s, 1)} |",
        f"| p90 ток/с | {fmt_speed(now.p90_tokens_per_s)} "
        f"| {fmt_speed(then.p90_tokens_per_s)} | "
        f"{delta(now.p90_tokens_per_s, then.p90_tokens_per_s, 1)} |",
        "",
        "| Група | Зараз | Було |",
        "| --- | --- | --- |",
    ]
    names = sorted_categories(set(now.by_category) | set(then.by_category))
    for name in names:
        n_ok, n_total = now.by_category.get(name, (0, 0))
        t_ok, t_total = then.by_category.get(name, (0, 0))
        label = name if name else "—"
        now_s = pass_rate(n_ok, n_total) if n_total else "—"
        then_s = pass_rate(t_ok, t_total) if t_total else "—"
        lines.append(f"| {cell(label)} | {now_s} | {then_s} |")
    added = only_ids(current, prev_rows)
    removed = only_ids(prev_rows, current)
    lines.append("")
    if added:
        lines.append("Завдання лише в поточному: " + ", ".join(cell(i) for i in added) + ".")
    else:
        lines.append("Завдань лише в поточному немає.")
    if removed:
        lines.append("Завдання лише в попередньому: " + ", ".join(cell(i) for i in removed) + ".")
    else:
        lines.append("Завдань лише в попередньому немає.")
    lines.append("")
    return lines


def tasks_table(rows: Sequence[Row], *, show_source: bool) -> list[str]:
    header = ["Завдання", "Група", "Результат", "Перший токен, с", "Усього, с", "Ток/с"]
    if show_source:
        header.append("Джерело")
    lines = [
        "## Завдання",
        "",
        "| " + " | ".join(header) + " |",
        "| " + " | ".join("---" for _ in header) + " |",
    ]
    for row in rows:
        if row.passed:
            verdict = "так"
        elif row.failed_checks:
            verdict = "ні: " + ", ".join(row.failed_checks)
        elif row.error:
            verdict = "ні: error"
        else:
            verdict = "ні"
        cells = [
            cell(row.id),
            cell(row.category or "—"),
            cell(verdict),
            fmt_seconds(None if row.first_token_s is None else round(row.first_token_s, 2)),
            fmt_seconds(None if row.total_s is None else round(row.total_s, 2)),
            fmt_speed(None if row.tokens_per_s is None else round(row.tokens_per_s, 1)),
        ]
        if show_source:
            cells.append(f"`{cell(row.source)}`")
        lines.append("| " + " | ".join(cells) + " |")
    lines.append("")
    return lines


def render(runs: Sequence[Run], previous: Run | None = None) -> str:
    rows = combine_rows(runs)
    stats = summarise(rows)
    lines = [
        title_for(runs),
        "",
        dates_line(runs),
        models_line(runs),
        *hardware_line(runs),
        sources_line(runs),
        f"- Пройдено: **{stats.passed} з {stats.tasks}**, помилок: {stats.errors}",
        f"- Час відповіді: медіана {fmt_seconds(stats.median_total_s)} с, "
        f"p90 {fmt_seconds(stats.p90_total_s)} с",
        f"- Час до першого токена: медіана {fmt_seconds(stats.median_first_token_s)} с, "
        f"p90 {fmt_seconds(stats.p90_first_token_s)} с",
        f"- Токени за секунду: медіана {fmt_speed(stats.median_tokens_per_s)}, "
        f"p90 {fmt_speed(stats.p90_tokens_per_s)}{tokens_note(stats)}",
        "",
        "## За групами",
        "",
        "| Група | Пройдено | Частка |",
        "| --- | --- | --- |",
    ]
    for name in sorted_categories(stats.by_category):
        passed, total = stats.by_category[name]
        percent = round(100 * passed / total) if total else 0
        lines.append(f"| {cell(name or '—')} | {passed} з {total} | {percent}% |")
    lines.append("")
    if previous is not None:
        lines += comparison_section(rows, previous)
    lines += tasks_table(rows, show_source=len(runs) > 1)
    return "\n".join(lines) + "\n"


# --- command line ---------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bench_report",
        description="Build a Markdown report of open Gloxi model measurements.",
    )
    parser.add_argument(
        "results",
        nargs="+",
        type=Path,
        help="JSON result files written by gloxi-bench",
    )
    parser.add_argument(
        "--previous",
        type=Path,
        help="earlier result file to compare with",
    )
    parser.add_argument(
        "--output",
        "-o",
        type=Path,
        help="write the report here instead of stdout",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code
        if code is None:
            return 2
        return int(code)
    try:
        runs = load_runs(args.results)
        previous = load_run(args.previous) if args.previous is not None else None
        text = render(runs, previous)
        if args.output is None:
            sys.stdout.write(text)
            return 0
        try:
            args.output.write_text(text, encoding="utf-8")
        except OSError as exc:
            print(f"{args.output}: cannot write the report ({exc.strerror})", file=sys.stderr)
            return 1
        return 0
    except ReportError as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
