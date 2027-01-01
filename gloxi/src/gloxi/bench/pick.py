#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline check: whether Gloxi offers the model the function a message needs.

Gloxi gives the model at most eight program functions at a time, chosen from
the words of the person's message (``FileTools.programs``). This module does
not run a model: it builds ``FileTools`` from the real operation lists of
Vilna's programs, sends each case through that picker, and reports how often
the needed function is among those offered, and how often the offered set
changes (the cache cost of the local server).
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
import tomllib
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TextIO

from gloxi.bench import tools_picker
from gloxi.tools import FILES_TOOL, MAX_PROGRAM_FUNCTIONS, NOT_GENERIC, FileTools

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

CASES_NAME = "pick_cases.toml"
EMPTY_SCHEMA: dict[str, Any] = {"type": "object", "properties": {}}
# A path only stored on FileTools so files_* functions are offered; nothing is
# read or written there.
FILES_ROOT = Path("/home/person/Documents")

# Python sources that declare the operations a program shows the model.
# system, vpn and the network tool have no tree under mcp/; their lists come
# from the security-layer manifests alone.
MCP_OPERATION_SOURCES: dict[str, tuple[str, ...]] = {
    "org.vilna.mcp.apps": ("mcp/apps/src/vilna_mcp_apps/server.py",),
    "org.vilna.mcp.atspi": ("mcp/desktop/src/vilna_mcp_desktop/atspi.py",),
    "org.vilna.mcp.backup": ("mcp/backup/src/vilna_mcp_backup/server.py",),
    "org.vilna.mcp.calendar": ("mcp/calendar/src/vilna_mcp_calendar/server.py",),
    "org.vilna.mcp.cloudfolders": ("mcp/cloudfolders/src/vilna_mcp_cloudfolders/server.py",),
    "org.vilna.mcp.desktop": ("mcp/desktop/src/vilna_mcp_desktop/desktop.py",),
    "org.vilna.mcp.files": ("mcp/files/src/vilna_mcp_files/server.py",),
    "org.vilna.mcp.launcher": ("mcp/apps/src/vilna_mcp_apps/launcher.py",),
    "org.vilna.mcp.mail": ("mcp/mail/src/vilna_mcp_mail/server.py",),
    "org.vilna.mcp.portals": ("mcp/desktop/src/vilna_mcp_desktop/portals.py",),
    "org.vilna.mcp.settings": ("mcp/settings/src/vilna_mcp_settings/server.py",),
    "org.vilna.mcp.websearch": ("mcp/websearch/src/vilna_mcp_websearch/server.py",),
    "org.vilna.mcp.reference": ("mcp/reference/src/vilna_mcp_reference/server.py",),
    "org.vilna.mcp.news": ("mcp/news/src/vilna_mcp_news/server.py",),
    "org.vilna.mcp.rates": ("mcp/rates/src/vilna_mcp_rates/server.py",),
    "org.vilna.mcp.weather": ("mcp/weather/src/vilna_mcp_weather/server.py",),
    "org.vilna.mcp.hardware": ("mcp/hardware/src/vilna_mcp_hardware/server.py",),
    "org.vilna.mcp.reminders": ("mcp/reminders/src/vilna_mcp_reminders/server.py",),
    "org.vilna.mcp.speedtest": ("mcp/speedtest/src/vilna_mcp_speedtest/server.py",),
}

# MCP packages that declare operations but have no security-layer manifest, so
# Gloxi never receives them as program functions.
MCP_UNLISTED: tuple[str, ...] = (
    "mcp/installer/src/vilna_mcp_installer/server.py",
    # A read-only prototype behind VILNA_MCP_MATRIX, without a manifest yet (#661).
    "mcp/matrix/src/vilna_mcp_matrix/server.py",
)


@dataclass(frozen=True)
class Case:
    """One wording of one intent in one language."""

    intent: str
    lang: str
    variant: int
    text: str
    # (tool, operation) pairs that count as a hit; empty means no function needed.
    accept: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Turn:
    case: Case
    mode: str  # isolated | sequential
    offered: tuple[str, ...]
    expected: tuple[str, ...]
    hit: bool
    set_changed: bool


@dataclass
class Bucket:
    hit: int = 0
    total: int = 0
    set_changes: int = 0
    # language -> misses (only used on intent buckets)
    misses_by_language: Counter[str] = field(default_factory=Counter)

    def add(self, turn: Turn) -> None:
        self.total += 1
        if turn.hit:
            self.hit += 1
        else:
            self.misses_by_language[turn.case.lang] += 1
        if turn.set_changed:
            self.set_changes += 1

    def as_dict(self) -> dict[str, Any]:
        return {
            "hit": self.hit,
            "total": self.total,
            "rate": _rate(self.hit, self.total),
            "set_changes": self.set_changes,
        }


def cases_path() -> Path:
    return Path(__file__).resolve().parent / CASES_NAME


def load_cases(path: Path | None = None) -> list[Case]:
    """Load ``pick_cases.toml``. Languages are emitted in ``LANGUAGES`` order."""
    raw = tomllib.loads((path or cases_path()).read_text(encoding="utf-8"))
    intents = raw.get("intent")
    if not isinstance(intents, list) or not intents:
        raise ValueError("pick cases: missing [[intent]] tables")
    out: list[Case] = []
    seen: set[str] = set()
    for entry in intents:
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
            raise ValueError("pick cases: each intent needs an id")
        intent_id = entry["id"]
        if intent_id in seen:
            raise ValueError(f"pick cases: duplicate intent id {intent_id!r}")
        seen.add(intent_id)
        accept = _accept(entry)
        messages = entry.get("messages")
        if not isinstance(messages, dict) or not messages:
            raise ValueError(f"pick cases: {intent_id} has no messages")
        unknown = set(messages) - set(LANGUAGES)
        if unknown:
            raise ValueError(f"pick cases: {intent_id} has unknown languages {sorted(unknown)}")
        for lang in LANGUAGES:
            block = messages.get(lang)
            if not isinstance(block, dict) or not isinstance(block.get("texts"), list):
                raise ValueError(f"pick cases: {intent_id}/{lang} needs texts")
            texts = block["texts"]
            if len(texts) < 2 or any(not isinstance(t, str) or not t.strip() for t in texts):
                raise ValueError(f"pick cases: {intent_id}/{lang} needs two non-empty wordings")
            for variant, text in enumerate(texts):
                out.append(
                    Case(
                        intent=intent_id,
                        lang=lang,
                        variant=variant,
                        text=text.strip(),
                        accept=accept,
                    )
                )
    return out


def _accept(entry: dict[str, Any]) -> tuple[tuple[str, str], ...]:
    rows: list[tuple[str, str]] = []
    tool, operation = entry.get("tool"), entry.get("operation")
    if tool or operation:
        if not isinstance(tool, str) or not isinstance(operation, str):
            raise ValueError(
                f"pick cases: {entry.get('id')!r} needs tool and operation, or neither"
            )
        rows.append((tool, operation))
    for item in entry.get("accept") or []:
        if not isinstance(item, dict) or not isinstance(item.get("tool"), str):
            raise ValueError(f"pick cases: {entry.get('id')!r} has a bad accept entry")
        if not isinstance(item.get("operation"), str):
            raise ValueError(f"pick cases: {entry.get('id')!r} has a bad accept entry")
        pair = (item["tool"], item["operation"])
        if pair not in rows:
            rows.append(pair)
    none = entry.get("none")
    if none and rows:
        raise ValueError(f"pick cases: {entry.get('id')!r} cannot be both none and a function")
    if not rows and not none:
        raise ValueError(f"pick cases: {entry.get('id')!r} needs tool+operation or none=true")
    return tuple(rows)


def repo_root(start: Path | None = None) -> Path | None:
    """The VilnaOS checkout that contains ``sandro/`` and ``mcp/``, if any."""
    here = start or Path(__file__).resolve()
    for path in (here, *here.parents):
        if (path / "sandro" / "src" / "sandro" / "manifests").is_dir() and (path / "mcp").is_dir():
            return path
    return None


def manifests_dir(root: Path | None = None) -> Path:
    found = root or repo_root()
    if found is not None:
        path = found / "sandro" / "src" / "sandro" / "manifests"
        if path.is_dir():
            return path
    try:
        import sandro
    except ImportError as exc:
        raise FileNotFoundError(
            "pick: cannot find security-layer manifests (no checkout, and sandro is not installed)"
        ) from exc
    path = Path(sandro.__file__).resolve().parent / "manifests"
    if not path.is_dir():
        raise FileNotFoundError(f"pick: no manifests at {path}")
    return path


def listed_programs(
    *,
    root: Path | None = None,
    manifests: Path | None = None,
) -> list[dict[str, Any]]:
    """What a system security layer lists when every built-in program is on.

    An operation is included when its manifest allows it (not forbidden) and,
    if a Python MCP source is in this checkout, the server also declares it.
    The input schema and the server's own description come from that source
    when they can be read; otherwise the schema is empty and only the
    manifest summary is kept. Tests compare this list with the MCP sources
    so it cannot silently drift.
    """
    checkout = root or repo_root()
    directory = manifests or manifests_dir(checkout)
    server_ops = mcp_operations(checkout) if checkout is not None else {}
    listed: list[dict[str, Any]] = []
    for path in sorted(directory.glob("*.toml")):
        manifest = tomllib.loads(path.read_text(encoding="utf-8"))
        tool = manifest.get("tool")
        if not isinstance(tool, str):
            continue
        known = server_ops.get(tool)
        operations = []
        for name in sorted(manifest.get("operations") or {}):
            op = manifest["operations"][name]
            if not isinstance(op, dict) or op.get("level") == "forbidden":
                continue
            if known is not None and name not in known:
                continue
            extra = known.get(name, {}) if known is not None else {}
            schema = extra.get("input_schema") or EMPTY_SCHEMA
            operations.append(
                {
                    "name": name,
                    "summary": op.get("summary", name),
                    "level": op.get("level"),
                    "returns_external": op.get("returns_external", False),
                    "resource_args": list(op.get("resource_args") or []),
                    "server_description": extra.get("description") or "",
                    "input_schema": schema,
                }
            )
        if operations:
            listed.append(
                {
                    "tool": tool,
                    "description": manifest.get("description", ""),
                    "operations": operations,
                }
            )
    return listed


def mcp_operations(root: Path) -> dict[str, dict[str, dict[str, Any]]]:
    """``tool -> operation -> {description, input_schema}`` from MCP sources."""
    out: dict[str, dict[str, dict[str, Any]]] = {}
    for tool, rels in MCP_OPERATION_SOURCES.items():
        found: dict[str, dict[str, Any]] = {}
        for rel in rels:
            path = root / rel
            if not path.is_file():
                continue
            found.update(parse_mcp_tools(path))
        if found:
            out[tool] = found
    return out


def parse_mcp_tools(path: Path) -> dict[str, dict[str, Any]]:
    """Operation names and descriptions from a ``TOOLS = [...]`` assignment."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    out: dict[str, dict[str, Any]] = {}
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        if not any(isinstance(t, ast.Name) and t.id == "TOOLS" for t in node.targets):
            continue
        if not isinstance(node.value, ast.List):
            continue
        for elt in node.value.elts:
            parsed = _tool_entry(elt)
            if parsed is not None:
                out[parsed[0]] = parsed[1]
    return out


def _tool_entry(node: ast.AST) -> tuple[str, dict[str, Any]] | None:
    if isinstance(node, ast.Call) and node.args:
        name = _const_str(node.args[0])
        if not name:
            return None
        description = _const_str(node.args[1]) if len(node.args) > 1 else ""
        schema = EMPTY_SCHEMA
        if len(node.args) >= 4:
            props = _literal_or_empty(node.args[2])
            required = _literal_or_empty(node.args[3])
            if isinstance(props, dict):
                schema = {
                    "type": "object",
                    "properties": props if all(isinstance(k, str) for k in props) else {},
                    "required": required if isinstance(required, list) else [],
                }
        return name, {"description": description or "", "input_schema": schema}
    if isinstance(node, ast.Dict):
        keys = [_const_str(k) for k in node.keys]
        values = dict(zip(keys, node.values, strict=False))
        name = _const_str(values.get("name")) if "name" in values else None
        if not name:
            return None
        description = _const_str(values.get("description")) or ""
        schema = _literal_or_empty(values.get("inputSchema")) or EMPTY_SCHEMA
        if not isinstance(schema, dict):
            schema = EMPTY_SCHEMA
        return name, {"description": description, "input_schema": schema}
    return None


def _const_str(node: ast.AST | None) -> str | None:
    if node is None:
        return None
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        parts = []
        for part in node.values:
            if isinstance(part, ast.Constant) and isinstance(part.value, str):
                parts.append(part.value)
            elif isinstance(part, ast.FormattedValue):
                parts.append(" ")
            else:
                return None
        text = " ".join("".join(parts).split())
        return text or None
    return None


def _literal_or_empty(node: ast.AST | None) -> Any:
    if node is None:
        return None
    try:
        return ast.literal_eval(node)
    except (ValueError, TypeError):
        return None


def mcp_tool_files(root: Path) -> list[Path]:
    """Python files under ``mcp/`` that assign ``TOOLS`` (for drift checks)."""
    found: list[Path] = []
    for path in sorted((root / "mcp").rglob("*.py")):
        if "/tests/" in path.as_posix() or path.name.startswith("test_"):
            continue
        text = path.read_text(encoding="utf-8")
        if "\nTOOLS =" in text or text.startswith("TOOLS ="):
            found.append(path)
    return found


class _Listing:
    """A stand-in for the security layer that only returns a fixed program list."""

    def __init__(self, listed: Sequence[dict[str, Any]]) -> None:
        self.listed = list(listed)

    def tools(self) -> list[dict[str, Any]]:
        return self.listed

    def request_action(self, **kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("the pick bench does not call programs")

    def close(self) -> None:
        return None


def file_tools(
    listed: Sequence[dict[str, Any]], *, roots: Sequence[Path] | None = None
) -> FileTools:
    """``FileTools`` wired to a fixed program list; files_* need a root."""
    listing = _Listing(listed)
    return FileTools(
        lambda: listing,
        roots if roots is not None else (FILES_ROOT,),
        home=Path("/home/person"),
        picker=tools_picker(),
    )


def offered_names(tools: FileTools, query: str | None = None) -> tuple[str, ...]:
    return tuple(d["function"]["name"] for d in tools.definitions(query))


def expected_names(tools: FileTools, case: Case) -> tuple[str, ...]:
    """Function names the picker should offer for ``case`` (empty: none needed)."""
    tools.offered()
    names: list[str] = []
    for tool, operation in case.accept:
        if tool == FILES_TOOL:
            names.append(f"files_{operation}")
            continue
        found = tools.function_for(tool, operation)
        names.append(found if found is not None else _would_be_name(tool, operation))
    return tuple(names)


def _would_be_name(tool: str, operation: str) -> str:
    """The name Gloxi would give a generic function, even if it does not offer it."""
    label = _slug(tool.rsplit(".", 1)[-1]) or "program"
    op = _slug(operation)
    return f"{label}_{op}"


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def run_isolated(cases: Sequence[Case], listed: Sequence[dict[str, Any]]) -> list[Turn]:
    """Each message starts a new conversation, after the same warm-up as chat."""
    return [_one_conversation(case, listed)[0] for case in cases]


def run_sequential(cases: Sequence[Case], listed: Sequence[dict[str, Any]]) -> list[Turn]:
    """All messages in one conversation, in case-file order."""
    tools = file_tools(listed)
    previous = offered_names(tools)  # as Conversation.warm() does
    turns: list[Turn] = []
    for case in cases:
        turns.append(_turn(tools, case, "sequential", previous))
        previous = turns[-1].offered
    return turns


def _one_conversation(case: Case, listed: Sequence[dict[str, Any]]) -> list[Turn]:
    tools = file_tools(listed)
    previous = offered_names(tools)
    return [_turn(tools, case, "isolated", previous)]


def _turn(tools: FileTools, case: Case, mode: str, previous: tuple[str, ...]) -> Turn:
    offered = offered_names(tools, case.text)
    expected = expected_names(tools, case)
    hit = True if not expected else any(name in offered for name in expected)
    return Turn(
        case=case,
        mode=mode,
        offered=offered,
        expected=expected,
        hit=hit,
        set_changed=offered != previous,
    )


def summarise(turns: Sequence[Turn]) -> dict[str, Any]:
    overall = Bucket()
    by_language: dict[str, Bucket] = {lang: Bucket() for lang in LANGUAGES}
    by_intent: dict[str, Bucket] = {}
    expected_of: dict[str, tuple[str, ...]] = {}
    misses: list[dict[str, Any]] = []
    for turn in turns:
        overall.add(turn)
        if turn.case.lang in by_language:
            by_language[turn.case.lang].add(turn)
        else:
            by_language.setdefault(turn.case.lang, Bucket()).add(turn)
        by_intent.setdefault(turn.case.intent, Bucket()).add(turn)
        expected_of.setdefault(turn.case.intent, turn.expected)
        if not turn.hit:
            misses.append(
                {
                    "intent": turn.case.intent,
                    "lang": turn.case.lang,
                    "variant": turn.case.variant,
                    "text": turn.case.text,
                    "expected": list(turn.expected),
                    "offered": list(turn.offered),
                }
            )
    intent_out = {}
    for intent, bucket in by_intent.items():
        row = bucket.as_dict()
        row["expected"] = list(expected_of[intent])
        row["misses_by_language"] = {
            lang: bucket.misses_by_language[lang]
            for lang in LANGUAGES
            if bucket.misses_by_language[lang]
        }
        intent_out[intent] = row
    return {
        "overall": overall.as_dict(),
        "by_language": {lang: by_language[lang].as_dict() for lang in by_language},
        "by_intent": intent_out,
        "misses": misses,
    }


def report(
    *,
    cases: Sequence[Case],
    listed: Sequence[dict[str, Any]],
    isolated: Sequence[Turn],
    sequential: Sequence[Turn],
) -> dict[str, Any]:
    tools = file_tools(listed)
    tools.offered()
    program_functions = sorted(tools._programs)
    return {
        "title": "Gloxi function pick (offline)",
        "max_program_functions": MAX_PROGRAM_FUNCTIONS,
        "cases": len(cases),
        "intents": len(list(dict.fromkeys(c.intent for c in cases))),
        "languages": list(LANGUAGES),
        "listed_tools": [t["tool"] for t in listed],
        "program_functions": program_functions,
        "program_function_count": len(program_functions),
        "not_generic": sorted(NOT_GENERIC),
        "isolated": summarise(isolated),
        "sequential": summarise(sequential),
    }


def markdown(data: dict[str, Any]) -> str:
    """A deterministic Markdown report of ``report()``."""
    lines = [
        f"# {data['title']}",
        "",
        f"Cases: {data['cases']} messages, {data['intents']} intents, "
        f"{len(data['languages'])} languages. "
        f"Program functions listed: {data['program_function_count']} "
        f"(at most {data['max_program_functions']} offered at once).",
        "",
    ]
    for mode in ("isolated", "sequential"):
        block = data[mode]
        overall = block["overall"]
        lines += [
            f"## {mode.capitalize()}",
            "",
            f"Hit: {overall['hit']}/{overall['total']} ({_pct(overall['rate'])}). "
            f"Set changes: {overall['set_changes']}.",
            "",
            "### By language",
            "",
            "| Language | Hit | Total | Rate | Set changes |",
            "| --- | ---: | ---: | ---: | ---: |",
        ]
        for lang in data["languages"]:
            row = block["by_language"][lang]
            rate, changes = _pct(row["rate"]), row["set_changes"]
            lines.append(f"| {lang} | {row['hit']} | {row['total']} | {rate} | {changes} |")
        lines += [
            "",
            "### By intent",
            "",
            "| Intent | Expected | Hit | Total | Rate | Set changes |",
            "| --- | --- | ---: | ---: | ---: | ---: |",
        ]
        for intent, row in block["by_intent"].items():
            expected = ", ".join(row["expected"]) or "none"
            lines.append(
                f"| {intent} | {expected} | {row['hit']} | {row['total']} | "
                f"{_pct(row['rate'])} | {row['set_changes']} |"
            )
        worst = _worst_intents(block["by_intent"])
        lines += ["", "### Intents that fail most often", ""]
        if not worst:
            lines.append("None: every intent had a perfect hit rate.")
        else:
            for intent, row in worst:
                langs = (
                    ", ".join(f"{lang} {n}" for lang, n in row["misses_by_language"].items()) or "—"
                )
                lines.append(
                    f"- {intent} ({', '.join(row['expected']) or 'none'}): "
                    f"{row['hit']}/{row['total']} ({_pct(row['rate'])}); misses: {langs}"
                )
        lines.append("")
    return "\n".join(lines) + "\n"


def _worst_intents(
    by_intent: dict[str, Any], *, limit: int = 15
) -> list[tuple[str, dict[str, Any]]]:
    failed = [(intent, row) for intent, row in by_intent.items() if row["hit"] < row["total"]]
    failed.sort(key=lambda item: (item[1]["rate"], item[1]["hit"] - item[1]["total"], item[0]))
    return failed[:limit]


def _rate(hit: int, total: int) -> float:
    return 0.0 if total == 0 else round(hit / total, 4)


def _pct(rate: float) -> str:
    return f"{rate * 100:.1f}%"


def filter_cases(cases: Sequence[Case], only: str | None) -> list[Case]:
    if not only:
        return list(cases)
    needles = [part.strip() for part in only.split(",") if part.strip()]
    if not needles:
        return list(cases)
    return [
        case
        for case in cases
        if any(needle == case.lang or needle in case.intent for needle in needles)
    ]


def write_results(directory: Path, data: dict[str, Any], text: str) -> tuple[Path, Path]:
    directory.mkdir(parents=True, exist_ok=True)
    json_path = directory / "pick.json"
    md_path = directory / "pick.md"
    json_path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    md_path.write_text(text, encoding="utf-8")
    return json_path, md_path


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="gloxi-bench-pick",
        description="Offline: whether Gloxi offers the model the function a message needs.",
    )
    p.add_argument("--cases", type=Path, help="cases TOML (default: the built-in set)")
    p.add_argument("--root", type=Path, help="VilnaOS checkout (for manifests and MCP sources)")
    p.add_argument("--out", type=Path, help="write pick.json and pick.md here")
    p.add_argument("--only", help="run only these intent ids or languages, comma-separated")
    p.add_argument("--json", action="store_true", help="print JSON instead of Markdown")
    return p


def run(
    *,
    cases_file: Path | None = None,
    root: Path | None = None,
    listed: Sequence[dict[str, Any]] | None = None,
    only: str | None = None,
) -> dict[str, Any]:
    cases = filter_cases(load_cases(cases_file), only)
    if not cases:
        raise ValueError("pick: no cases to run")
    programs = list(listed) if listed is not None else listed_programs(root=root)
    isolated = run_isolated(cases, programs)
    sequential = run_sequential(cases, programs)
    return report(cases=cases, listed=programs, isolated=isolated, sequential=sequential)


def main(argv: list[str] | None = None, *, stdout: TextIO | None = None) -> int:
    args = build_parser().parse_args(argv)
    out = stdout or sys.stdout
    try:
        data = run(cases_file=args.cases, root=args.root, only=args.only)
    except FileNotFoundError as exc:
        print(f"pick: {exc}", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"pick: {exc}", file=sys.stderr)
        return 2
    text = markdown(data)
    if args.out:
        write_results(args.out, data, text)
    if args.json:
        out.write(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    else:
        out.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
