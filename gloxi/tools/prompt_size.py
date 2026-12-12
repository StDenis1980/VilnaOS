#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""How many tokens the system prompt and the function descriptions take (D115).

    python3 tools/prompt_size.py
    python3 tools/prompt_size.py --compare --top 20
    python3 tools/prompt_size.py --compact --json size.json --output size.md

On a processor without a graphics card the local model reads the request at
a few tens of tokens a second, so each thousand tokens of system prompt and
function descriptions is about half a minute before the first word whenever
the set of functions changes. This tool counts them, without a model:

- the system prompt: Gloxi's own sentence, the date line, and every paragraph
  ``FileTools.prompt()`` adds when all of Vilna's programs are listed;
- the files_* functions, and every program function (whole definition, its
  description, its parameters);
- the notes that go back to the model with a result (not in the prompt);
- the longest descriptions (``--top``);
- a whole request: the prompt, the files_* functions and the (at most eight)
  program functions the picker offered, for every message of the offline pick
  cases (``bench/pick_cases.toml``), as mean, least and most, and the seconds
  that is at ``--speed`` tokens a second.

``--compact`` measures with the short descriptions of ``gloxi.compact``;
``--compare`` measures both and shows what is saved. The picker is not
touched by compact (it ranks with the original descriptions), so the offered
sets are the same in both; the tool checks this on every message and says so.

Tokens are the estimate of ``gloxi.context_budget`` (characters per token),
not a tokenizer's count: they show how much changes, not the exact number the
model sees. Python standard library only. The report has no machine names,
user names or home paths.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any

_SRC = Path(__file__).resolve().parent.parent / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from gloxi import compact  # noqa: E402
from gloxi.bench import pick  # noqa: E402
from gloxi.chat import today_line  # noqa: E402
from gloxi.config import DEFAULT_SYSTEM_PROMPT  # noqa: E402
from gloxi.context_budget import (  # noqa: E402
    MESSAGE_OVERHEAD_TOKENS,
    estimate_tokens,
    tools_tokens,
)
from gloxi.tools import (  # noqa: E402
    DENIED_NOTE,
    ERROR_NOTE,
    EXTERNAL_NOTE,
    TIMEOUT_NOTE,
    WARNING_NOTE,
    FileTools,
    ProgramOperation,
)

FORMAT = "gloxi-prompt-size"
VERSION = 1
# The reading speed the brief of D115 names: about 32 tokens a second.
DEFAULT_SPEED = 32.0
DEFAULT_TOP = 20
# A fixed day, so that the date line is the same length every day of the year
# but one (the weekday name changes the length by a few characters).
SAMPLE_DAY = date(2026, 12, 7)

NOTES = {
    "external-data": EXTERNAL_NOTE,
    "warning": WARNING_NOTE,
    "denied": DENIED_NOTE,
    "timeout": TIMEOUT_NOTE,
    "error": ERROR_NOTE,
}


class SizeError(Exception):
    """Something the report cannot be made from (an unreadable cases file)."""


def definition(op: ProgramOperation, description: str | None = None) -> dict[str, Any]:
    """The function as ``FileTools.definitions`` sends it to the model."""
    return {
        "type": "function",
        "function": {
            "name": op.function,
            "description": op.description if description is None else description,
            "parameters": op.parameters,
        },
    }


def _compact_description(op: ProgramOperation) -> str:
    return compact.describe(op.tool, op.name, op.description, on=True)


def function_row(kind: str, item: dict[str, Any], tool: str = "", operation: str = "") -> dict:
    fn = item["function"]
    description = str(fn.get("description") or "")
    return {
        "name": fn["name"],
        "kind": kind,
        "tool": tool,
        "operation": operation,
        "tokens": tools_tokens([item]),
        "description_tokens": estimate_tokens(description),
        "description_chars": len(description),
        "parameter_tokens": estimate_tokens(
            json.dumps(fn.get("parameters", {}), ensure_ascii=False)
        ),
        "description": description,
    }


def _paragraphs(prompt: str) -> list[dict[str, Any]]:
    out = []
    for chunk in prompt.split("\n\n"):
        chunk = chunk.strip()
        if chunk:
            label = " ".join(chunk.split()[:6])
            out.append({"label": label, "tokens": estimate_tokens(chunk), "chars": len(chunk)})
    return out


def system_part(tools: FileTools, system_prompt: str = DEFAULT_SYSTEM_PROMPT) -> dict[str, Any]:
    base = estimate_tokens(system_prompt)
    today = estimate_tokens(today_line(SAMPLE_DAY))
    prompt = tools.prompt()
    paragraphs = _paragraphs(prompt)
    prompt_tokens = estimate_tokens(prompt)
    return {
        "base_tokens": base,
        "today_tokens": today,
        "tools_prompt_tokens": prompt_tokens,
        "paragraphs": paragraphs,
        "total_tokens": base + today + prompt_tokens + MESSAGE_OVERHEAD_TOKENS,
    }


def measure_functions(listed: Sequence[dict[str, Any]], *, compacted: bool) -> dict[str, Any]:
    """Sizes of the system prompt, the files_* functions and every program function."""
    tools = pick.file_tools(listed)
    tools.offered()
    files = [d for d in tools.definitions() if d["function"]["name"].startswith("files_")]
    file_rows = [function_row("files", d) for d in files]
    program_rows = []
    for op in tools._programs.values():
        description = _compact_description(op) if compacted else op.description
        program_rows.append(function_row("program", definition(op, description), op.tool, op.name))
    return {
        "system": system_part(tools),
        "files": {"count": len(file_rows), "tokens": tools_tokens(files), "functions": file_rows},
        "programs": {
            "count": len(program_rows),
            "tokens": sum(r["tokens"] for r in program_rows),
            "description_tokens": sum(r["description_tokens"] for r in program_rows),
            "parameter_tokens": sum(r["parameter_tokens"] for r in program_rows),
            "functions": program_rows,
        },
        "notes": [{"name": k, "tokens": estimate_tokens(v)} for k, v in NOTES.items()],
        "_tools": tools,
        "_files": files,
    }


def offered_sets(
    listed: Sequence[dict[str, Any]], cases: Sequence[pick.Case]
) -> list[tuple[str, ...]]:
    """The functions the picker offered for each message (every message alone)."""
    return [turn.offered for turn in pick.run_isolated(cases, listed)]


def request_part(
    measured: dict[str, Any],
    sets: Sequence[tuple[str, ...]],
    *,
    compacted: bool,
    speed: float,
) -> dict[str, Any]:
    """Tokens of a whole request (prompt, files_* and the offered program functions)."""
    tools: FileTools = measured["_tools"]
    files = measured["_files"]
    ops = tools._programs
    by_name = {
        op.function: definition(op, _compact_description(op) if compacted else op.description)
        for op in ops.values()
    }
    system = measured["system"]["total_tokens"]
    memo: dict[tuple[str, ...], int] = {}
    totals = []
    for names in sets:
        if names not in memo:
            chosen = [by_name[n] for n in names if n in by_name]
            memo[names] = system + tools_tokens([*files, *chosen])
        totals.append(memo[names])
    if not totals:
        return {"messages": 0}
    mean = sum(totals) / len(totals)
    return {
        "messages": len(totals),
        "tokens_mean": round(mean, 1),
        "tokens_min": min(totals),
        "tokens_max": max(totals),
        "seconds_mean": round(mean / speed, 1),
        "seconds_max": round(max(totals) / speed, 1),
        "speed": speed,
    }


def measure(
    listed: Sequence[dict[str, Any]],
    *,
    compacted: bool,
    cases: Sequence[pick.Case] = (),
    sets: Sequence[tuple[str, ...]] | None = None,
    speed: float = DEFAULT_SPEED,
    top: int = DEFAULT_TOP,
) -> dict[str, Any]:
    measured = measure_functions(listed, compacted=compacted)
    if sets is None:
        sets = offered_sets(listed, cases) if cases else []
    request = request_part(measured, sets, compacted=compacted, speed=speed)
    rows = sorted(
        measured["programs"]["functions"],
        key=lambda r: (-r["description_tokens"], -r["description_chars"], r["name"]),
    )
    longest = [
        {k: r[k] for k in ("name", "description_tokens", "description_chars", "description")}
        for r in rows[: max(0, top)]
    ]
    measured["longest"] = longest
    measured["request"] = request
    measured["compact"] = compacted
    measured.pop("_tools")
    measured.pop("_files")
    return measured


def saved(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """What compact saves, as numbers."""
    b, a = before["programs"], after["programs"]
    changed = [
        {
            "name": x["name"],
            "chars_before": x["description_chars"],
            "chars_after": y["description_chars"],
            "tokens_saved": x["tokens"] - y["tokens"],
        }
        for x, y in zip(b["functions"], a["functions"], strict=True)
        if x["description"] != y["description"]
    ]
    out: dict[str, Any] = {
        "functions_changed": len(changed),
        "all_programs_tokens": b["tokens"] - a["tokens"],
        "changed": sorted(changed, key=lambda c: (-c["tokens_saved"], c["name"])),
    }
    rb, ra = before["request"], after["request"]
    if rb.get("messages") and ra.get("messages"):
        out["request_tokens_mean"] = round(rb["tokens_mean"] - ra["tokens_mean"], 1)
        out["request_tokens_max"] = rb["tokens_max"] - ra["tokens_max"]
        out["request_seconds_mean"] = round(rb["seconds_mean"] - ra["seconds_mean"], 1)
    return out


def report(
    listed: Sequence[dict[str, Any]],
    *,
    compare: bool = False,
    compacted: bool = False,
    cases: Sequence[pick.Case] = (),
    speed: float = DEFAULT_SPEED,
    top: int = DEFAULT_TOP,
) -> dict[str, Any]:
    if speed <= 0:
        raise SizeError("speed must be above zero")
    sets = offered_sets(listed, cases) if cases else []
    first = measure(listed, compacted=compacted and not compare, sets=sets, speed=speed, top=top)
    out: dict[str, Any] = {
        "format": FORMAT,
        "version": VERSION,
        "estimate": "characters per token (gloxi.context_budget), not a tokenizer",
        "messages": len(sets),
        "before" if compare else "measured": first,
    }
    if compare:
        after = measure(listed, compacted=True, sets=sets, speed=speed, top=top)
        out["after"] = after
        out["saved"] = saved(first, after)
    return out


# -- text ---------------------------------------------------------------------


def _row(cells: Sequence[object]) -> str:
    return "| " + " | ".join(str(c).replace("|", "\\|") for c in cells) + " |"


def _section(title: str, data: dict[str, Any], top: int) -> list[str]:
    lines = [f"## {title}", ""]
    system = data["system"]
    lines += [
        f"- System prompt: **{system['total_tokens']}** tokens "
        f"(Gloxi's sentence {system['base_tokens']}, date {system['today_tokens']}, "
        f"added for the functions {system['tools_prompt_tokens']}).",
        f"- files_* functions: **{data['files']['tokens']}** tokens "
        f"({data['files']['count']} functions).",
        f"- Program functions, all {data['programs']['count']} of them: "
        f"**{data['programs']['tokens']}** tokens "
        f"(descriptions {data['programs']['description_tokens']}, "
        f"parameters {data['programs']['parameter_tokens']}). "
        "Only up to eight are sent at a time.",
        "",
        "Paragraphs added to the system prompt:",
        "",
        _row(["Starts with", "Tokens"]),
        _row(["---", "---:"]),
    ]
    lines += [_row([p["label"], p["tokens"]]) for p in system["paragraphs"]]
    lines += ["", "Notes that go back to the model with a result (not in the prompt):", ""]
    lines += [_row(["Note", "Tokens"]), _row(["---", "---:"])]
    lines += [_row([n["name"], n["tokens"]]) for n in data["notes"]]
    lines += ["", f"Longest descriptions (top {top}):", ""]
    lines += [
        _row(["Function", "Tokens", "Chars", "Description"]),
        _row(["---", "---:", "---:", "---"]),
    ]
    lines += [
        _row([r["name"], r["description_tokens"], r["description_chars"], r["description"]])
        for r in data["longest"]
    ]
    req = data["request"]
    if req.get("messages"):
        lines += [
            "",
            f"A whole request over {req['messages']} messages of the pick cases: "
            f"mean **{req['tokens_mean']}** tokens (least {req['tokens_min']}, most "
            f"{req['tokens_max']}); at {req['speed']:g} tokens a second that is "
            f"{req['seconds_mean']} s on average and {req['seconds_max']} s at most.",
        ]
    lines.append("")
    return lines


def render(data: dict[str, Any], *, top: int = DEFAULT_TOP) -> str:
    lines = ["# Prompt and function size (estimate)", ""]
    lines += [
        f"Tokens are an estimate ({data['estimate']}). Messages measured: {data['messages']}.",
        "",
    ]
    if "measured" in data:
        title = "With short descriptions" if data["measured"]["compact"] else "As it is now"
        lines += _section(title, data["measured"], top)
    else:
        lines += _section("As it is now", data["before"], top)
        lines += _section("With short descriptions ([tools] compact = true)", data["after"], top)
        s = data["saved"]
        lines += [
            "## Saved",
            "",
            f"- Functions with a shorter description: {s['functions_changed']}.",
            f"- All program functions together: {s['all_programs_tokens']} tokens.",
        ]
        if "request_tokens_mean" in s:
            lines.append(
                f"- A request: {s['request_tokens_mean']} tokens on average, "
                f"{s['request_tokens_max']} at most ({s['request_seconds_mean']} s on average)."
            )
        lines += ["", _row(["Function", "Chars before", "Chars after", "Tokens saved"])]
        lines += [_row(["---", "---:", "---:", "---:"])]
        lines += [
            _row([c["name"], c["chars_before"], c["chars_after"], c["tokens_saved"]])
            for c in s["changed"]
        ]
        lines.append("")
    return "\n".join(lines).rstrip("\n") + "\n"


def to_document(data: dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def load_cases(path: Path | None) -> list[pick.Case]:
    try:
        return pick.load_cases(path)
    except (OSError, ValueError) as exc:
        raise SizeError(f"cases: {exc}") from exc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="prompt_size", description="Tokens of the system prompt and function descriptions."
    )
    parser.add_argument("--root", type=Path, help="VilnaOS checkout (manifests and MCP sources)")
    parser.add_argument("--compact", action="store_true", help="with the short descriptions")
    parser.add_argument("--compare", action="store_true", help="now and with short descriptions")
    parser.add_argument("--top", type=int, default=DEFAULT_TOP, help="longest descriptions to list")
    parser.add_argument("--speed", type=float, default=DEFAULT_SPEED, help="tokens read a second")
    parser.add_argument("--cases", type=Path, help="pick cases TOML (default: the built-in set)")
    parser.add_argument("--no-pick", action="store_true", help="skip the request over pick cases")
    parser.add_argument("--json", type=Path, dest="json_path", help="write the numbers here")
    parser.add_argument("--output", type=Path, help="write the report here, not to the screen")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    try:
        listed = pick.listed_programs(root=args.root)
        cases = [] if args.no_pick else load_cases(args.cases)
        data = report(
            listed,
            compare=args.compare,
            compacted=args.compact,
            cases=cases,
            speed=args.speed,
            top=args.top,
        )
        text = render(data, top=args.top)
        if args.output is not None:
            args.output.write_text(text, encoding="utf-8")
        else:
            sys.stdout.write(text)
        if args.json_path is not None:
            args.json_path.write_text(to_document(data), encoding="utf-8")
    except (SizeError, FileNotFoundError, OSError) as exc:
        print(f"prompt_size: {exc}", file=sys.stderr)
        return 1
    return 0


__all__ = [
    "DEFAULT_SPEED",
    "FORMAT",
    "SizeError",
    "definition",
    "main",
    "measure",
    "report",
    "render",
    "saved",
]

if __name__ == "__main__":
    sys.exit(main())
