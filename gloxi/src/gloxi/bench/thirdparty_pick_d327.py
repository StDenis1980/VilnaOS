#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline check: does the needed tool of a newly enabled third-party app reach the model?

Gloxi offers the local model at most ``MAX_PROGRAM_FUNCTIONS`` program
functions at a time (``FileTools.programs``). A third-party app from the
catalogue describes itself in English only and has no words in
``program_words.toml``; since #1022 a message that names the app by its name
brings its functions in.

This module runs no model and uses no network. It adds the invented app of
``thirdparty_pick_cases_d327.toml`` (Marigold Notes) to the program list of a
system where every built-in program is on, sends each of the 200 requests
(uk/en/es) through the real selection, and reports how often the needed tool
of the app is among the functions offered:

- isolated: every request starts a new conversation, after the warm-up;
- sequential: all requests in one conversation, in file order.

It also reports whether any tool of the app was offered, the rank of the
needed tool in the offered list and in the BM25 ranking, and lists misses.
Exit codes: 0 measured, 1 a file cannot be read, 2 bad input or a dataset
that fails the self-check.
"""

from __future__ import annotations

import argparse
import json
import sys
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TextIO

from gloxi.bench import pick, tools_picker
from gloxi.tools import MAX_PROGRAM_FUNCTIONS, _program_operations

CASES_NAME = "thirdparty_pick_cases_d327.toml"
LANGUAGES: tuple[str, ...] = ("uk", "en", "es")
EXPECTED_REQUESTS = 200
MODES: tuple[str, ...] = ("isolated", "sequential")

# Input limits: a dataset or program list larger than this is refused.
MAX_CASES_BYTES = 1_000_000
MAX_LISTED_BYTES = 4_000_000
MAX_TEXT_CHARS = 500
MAX_OPERATIONS = 64
MAX_REQUESTS = 5000


class InputError(ValueError):
    """The dataset or the program list is not usable."""


@dataclass(frozen=True)
class Request:
    id: str
    lang: str
    text: str
    tool: str  # operation name of the app
    names_app: bool


@dataclass(frozen=True)
class Dataset:
    app: dict[str, Any]
    requests: tuple[Request, ...]

    @property
    def operations(self) -> tuple[str, ...]:
        return tuple(op["name"] for op in self.app["operations"])


@dataclass(frozen=True)
class Outcome:
    request: Request
    mode: str
    expected: str  # function name the model would see
    offered: tuple[str, ...]  # program functions offered, in order
    reached: bool
    app_reached: bool  # any function of the app was offered
    offered_rank: int | None  # 1-based place of the needed tool among those offered
    score_rank: int | None  # 1-based place in the BM25 ranking of all program functions


def cases_path() -> Path:
    return Path(__file__).resolve().parent / CASES_NAME


def _read_limited(path: Path, limit: int) -> bytes:
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise FileNotFoundError(f"thirdparty pick: cannot read {path}: {exc.strerror}") from exc
    if size > limit:
        raise InputError(f"thirdparty pick: {path} is larger than {limit} bytes")
    try:
        return path.read_bytes()
    except OSError as exc:
        raise FileNotFoundError(f"thirdparty pick: cannot read {path}: {exc.strerror}") from exc


def _text(value: Any, what: str, limit: int = MAX_TEXT_CHARS) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InputError(f"thirdparty pick: {what} must be a non-empty string")
    if len(value) > limit:
        raise InputError(f"thirdparty pick: {what} is longer than {limit} characters")
    return value


def load_dataset(path: Path | None = None) -> Dataset:
    """Read and check the dataset file (structure only; see ``check_dataset``)."""
    raw_bytes = _read_limited(path or cases_path(), MAX_CASES_BYTES)
    try:
        raw = tomllib.loads(raw_bytes.decode("utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise InputError(f"thirdparty pick: dataset is not valid TOML: {exc}") from exc
    app = raw.get("app")
    if not isinstance(app, dict):
        raise InputError("thirdparty pick: missing [app] table")
    tool = _text(app.get("tool"), "app.tool", 200)
    if tool.startswith("org.vilna."):
        raise InputError("thirdparty pick: app.tool must be a third-party tool id")
    description = _text(app.get("description"), "app.description")
    ops_raw = app.get("operations")
    if not isinstance(ops_raw, list) or not ops_raw:
        raise InputError("thirdparty pick: app has no [[app.operations]]")
    if len(ops_raw) > MAX_OPERATIONS:
        raise InputError(f"thirdparty pick: more than {MAX_OPERATIONS} app operations")
    operations = []
    for i, op in enumerate(ops_raw):
        if not isinstance(op, dict):
            raise InputError(f"thirdparty pick: app operation {i} is not a table")
        operations.append(
            {
                "name": _text(op.get("name"), f"app operation {i} name", 100),
                "summary": _text(op.get("summary"), f"app operation {i} summary"),
                "level": str(op.get("level") or "R0"),
                "returns_external": bool(op.get("returns_external", False)),
                "resource_args": [],
                "server_description": str(op.get("description") or ""),
                "input_schema": {"type": "object", "properties": {}},
            }
        )
    rows = raw.get("request")
    if not isinstance(rows, list) or not rows:
        raise InputError("thirdparty pick: dataset has no [[request]] tables")
    if len(rows) > MAX_REQUESTS:
        raise InputError(f"thirdparty pick: more than {MAX_REQUESTS} requests")
    requests = []
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            raise InputError(f"thirdparty pick: request {i} is not a table")
        named = row.get("names_app", False)
        if not isinstance(named, bool):
            raise InputError(f"thirdparty pick: request {i}: names_app must be true or false")
        requests.append(
            Request(
                id=_text(row.get("id"), f"request {i} id", 100),
                lang=_text(row.get("lang"), f"request {i} lang", 20),
                text=_text(row.get("text"), f"request {i} text"),
                tool=_text(row.get("tool"), f"request {i} tool", 100),
                names_app=named,
            )
        )
    listed_app = {"tool": tool, "description": description, "operations": operations}
    return Dataset(app=listed_app, requests=tuple(requests))


def check_dataset(data: Dataset, *, expected: int | None = EXPECTED_REQUESTS) -> list[str]:
    """Self-check: problems of the dataset (empty list means it is sound)."""
    problems: list[str] = []
    rows = data.requests
    if expected is not None and len(rows) != expected:
        problems.append(f"{len(rows)} requests, expected {expected}")
    ids = [r.id for r in rows]
    if len(set(ids)) != len(ids):
        problems.append("duplicate request ids")
    texts = [" ".join(r.text.split()).casefold() for r in rows]
    if len(set(texts)) != len(texts):
        dup = sorted({t for t in texts if texts.count(t) > 1})
        problems.append(f"duplicate requests: {dup[:5]}")
    bad_langs = sorted({r.lang for r in rows} - set(LANGUAGES))
    if bad_langs:
        problems.append(f"languages outside uk/en/es: {bad_langs}")
    for lang in LANGUAGES:
        if not any(r.lang == lang for r in rows):
            problems.append(f"no requests in {lang}")
    ops = data.operations
    if len(set(ops)) != len(ops):
        problems.append("duplicate app operation names")
    unknown = sorted({r.tool for r in rows} - set(ops))
    if unknown:
        problems.append(f"expected tools the app does not have: {unknown}")
    functions = _program_operations([data.app])
    if len(functions) != len(ops):
        problems.append("some app operations do not become functions for the model")
    name = data.app["description"].partition(":")[0]
    for r in rows:
        if r.names_app != (name.casefold() in r.text.casefold()):
            problems.append(f"{r.id}: names_app does not match the text")
    return problems


def app_functions(data: Dataset) -> dict[str, str]:
    """operation -> function name, as Gloxi builds it for the app alone."""
    return {p.name: f for f, p in _program_operations([data.app]).items()}


def _score_ranks(tools: Any, query: str) -> dict[str, int]:
    from gloxi import toolpick

    ops = tools._programs
    scores = toolpick.scores(ops, query)
    order = sorted(ops, key=lambda name: (-scores[name], list(ops).index(name)))
    return {name: i + 1 for i, name in enumerate(order)}


def _outcome(
    tools: Any, data: Dataset, request: Request, mode: str, names: dict[str, str]
) -> Outcome:
    offered_ops = tools.programs(request.text)
    offered = tuple(p.function for p in offered_ops)
    by_op = {p.name: p.function for p in tools._programs.values() if p.tool == data.app["tool"]}
    expected = by_op.get(request.tool) or names.get(request.tool) or request.tool
    reached = expected in offered
    ranks = _score_ranks(tools, request.text)
    return Outcome(
        request=request,
        mode=mode,
        expected=expected,
        offered=offered,
        reached=reached,
        app_reached=any(p.tool == data.app["tool"] for p in offered_ops),
        offered_rank=offered.index(expected) + 1 if reached else None,
        score_rank=ranks.get(expected),
    )


def _new_tools(listed: Sequence[dict[str, Any]], picker: str) -> Any:
    tools = pick.file_tools(listed)
    tools.picker = picker
    tools.definitions(None)  # warm-up, as a conversation starts
    return tools


def run_isolated(data: Dataset, listed: Sequence[dict[str, Any]], picker: str) -> list[Outcome]:
    names = app_functions(data)
    out = []
    for request in data.requests:
        tools = _new_tools(listed, picker)
        out.append(_outcome(tools, data, request, "isolated", names))
    return out


def run_sequential(data: Dataset, listed: Sequence[dict[str, Any]], picker: str) -> list[Outcome]:
    names = app_functions(data)
    tools = _new_tools(listed, picker)
    return [_outcome(tools, data, request, "sequential", names) for request in data.requests]


def _rate(hit: int, total: int) -> float:
    return 0.0 if total == 0 else round(hit / total, 4)


def _bucket(outcomes: Sequence[Outcome]) -> dict[str, Any]:
    total = len(outcomes)
    reached = sum(o.reached for o in outcomes)
    app_hit = sum(o.app_reached for o in outcomes)
    ranks = [o.offered_rank for o in outcomes if o.offered_rank is not None]
    return {
        "reached": reached,
        "total": total,
        "rate": _rate(reached, total),
        "app_reached": app_hit,
        "app_rate": _rate(app_hit, total),
        "mean_offered_rank": round(sum(ranks) / len(ranks), 2) if ranks else None,
        "first_place": sum(1 for r in ranks if r == 1),
    }


def summarise(outcomes: Sequence[Outcome], data: Dataset) -> dict[str, Any]:
    def group(items: Sequence[Outcome], key: Any, keys: Sequence[str]) -> dict[str, Any]:
        return {k: _bucket([o for o in items if key(o) == k]) for k in keys}

    misses = [
        {
            "id": o.request.id,
            "lang": o.request.lang,
            "text": o.request.text,
            "expected": o.expected,
            "names_app": o.request.names_app,
            "app_reached": o.app_reached,
            "score_rank": o.score_rank,
            "offered": list(o.offered),
        }
        for o in outcomes
        if not o.reached
    ]
    return {
        "overall": _bucket(outcomes),
        "by_language": group(outcomes, lambda o: o.request.lang, LANGUAGES),
        "by_tool": group(outcomes, lambda o: o.request.tool, data.operations),
        "by_language_and_tool": {
            lang: group(
                [o for o in outcomes if o.request.lang == lang],
                lambda o: o.request.tool,
                data.operations,
            )
            for lang in LANGUAGES
        },
        "named_app": {
            "named": _bucket([o for o in outcomes if o.request.names_app]),
            "not_named": _bucket([o for o in outcomes if not o.request.names_app]),
        },
        "misses": misses,
    }


def measure(
    data: Dataset,
    listed: Sequence[dict[str, Any]],
    *,
    picker: str = "bm25",
) -> dict[str, Any]:
    everything = [*listed, data.app]
    probe = pick.file_tools(everything)
    probe.offered()
    program_functions = len(probe._programs)
    app_count = sum(1 for p in probe._programs.values() if p.tool == data.app["tool"])
    return {
        "title": "Third-party app tools reaching the model (offline, D327)",
        "picker": picker,
        "max_program_functions": MAX_PROGRAM_FUNCTIONS,
        "app": data.app["tool"],
        "app_functions": app_count,
        "program_functions": program_functions,
        "requests": len(data.requests),
        "isolated": summarise(run_isolated(data, everything, picker), data),
        "sequential": summarise(run_sequential(data, everything, picker), data),
    }


def _pct(rate: float) -> str:
    return f"{rate * 100:.1f}%"


def _row(label: str, b: dict[str, Any]) -> str:
    rank = "—" if b["mean_offered_rank"] is None else f"{b['mean_offered_rank']:.2f}"
    return (
        f"| {label} | {b['reached']} | {b['total']} | {_pct(b['rate'])} | "
        f"{b['app_reached']} ({_pct(b['app_rate'])}) | {rank} |"
    )


HEADER = (
    "| | Reached | Total | Rate | Any app tool | Mean rank |",
    "| --- | ---: | ---: | ---: | ---: | ---: |",
)


def markdown(data: dict[str, Any]) -> str:
    lines = [
        f"# {data['title']}",
        "",
        f"Requests: {data['requests']}. Picker: {data['picker']}. "
        f"Program functions: {data['program_functions']} "
        f"({data['app_functions']} of {data['app']}); "
        f"at most {data['max_program_functions']} offered at once.",
        "",
    ]
    for mode in MODES:
        block = data[mode]
        lines += [f"## {mode.capitalize()}", "", *HEADER, _row("overall", block["overall"]), ""]
        lines += ["### By language", "", *HEADER]
        lines += [_row(lang, block["by_language"][lang]) for lang in LANGUAGES]
        lines += ["", "### By tool", "", *HEADER]
        lines += [_row(tool, row) for tool, row in block["by_tool"].items()]
        lines += ["", "### Named the app or not", "", *HEADER]
        lines += [_row(k, v) for k, v in block["named_app"].items()]
        lines += ["", "### Misses", ""]
        if not block["misses"]:
            lines.append("None.")
        for m in block["misses"]:
            app = "app offered" if m["app_reached"] else "no app tool offered"
            lines.append(
                f"- {m['id']} [{m['lang']}] {m['text']} -> {m['expected']} "
                f"({app}; BM25 rank {m['score_rank']}); offered: {', '.join(m['offered'])}"
            )
        lines.append("")
    return "\n".join(lines) + "\n"


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="gloxi-bench-thirdparty-pick",
        description="Offline: whether the needed tool of an enabled third-party app "
        "is offered to the model.",
    )
    p.add_argument("--cases", type=Path, help="dataset TOML (default: the built-in set)")
    p.add_argument("--root", type=Path, help="VilnaOS checkout (for the built-in manifests)")
    p.add_argument("--listed", type=Path, help="JSON program list instead of the manifests")
    p.add_argument(
        "--picker", choices=("bm25", "stems"), help="picker (default: GLOXI_TOOLS_PICKER or bm25)"
    )
    p.add_argument("--check", action="store_true", help="only run the dataset self-check")
    p.add_argument(
        "--allow-any-count",
        action="store_true",
        help="do not require exactly 200 requests (for other datasets)",
    )
    p.add_argument("--json", action="store_true", help="print JSON instead of Markdown")
    return p


def _listed(args: argparse.Namespace) -> list[dict[str, Any]]:
    if args.listed is None:
        return pick.listed_programs(root=args.root)
    raw = _read_limited(args.listed, MAX_LISTED_BYTES)
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, RecursionError) as exc:
        raise InputError(f"thirdparty pick: program list is not valid JSON: {exc}") from exc
    if not isinstance(data, list) or not all(isinstance(t, dict) for t in data):
        raise InputError("thirdparty pick: program list must be a JSON array of tables")
    return data


def main(argv: list[str] | None = None, *, stdout: TextIO | None = None) -> int:
    args = build_parser().parse_args(argv)
    out = stdout or sys.stdout
    try:
        data = load_dataset(args.cases)
        problems = check_dataset(data, expected=None if args.allow_any_count else EXPECTED_REQUESTS)
        if problems:
            for problem in problems:
                print(f"thirdparty pick: dataset: {problem}", file=sys.stderr)
            return 2
        if args.check:
            langs = {lang: sum(r.lang == lang for r in data.requests) for lang in LANGUAGES}
            out.write(
                f"dataset ok: {len(data.requests)} unique requests, "
                f"languages {', '.join(f'{k} {v}' for k, v in langs.items())}, "
                f"app {data.app['tool']} with {len(data.operations)} tools\n"
            )
            return 0
        picker = args.picker or tools_picker()
        result = measure(data, _listed(args), picker=picker)
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except InputError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if args.json:
        out.write(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    else:
        out.write(markdown(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
