#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline coverage report for everyday requests across Gloxi's pure routers.

Reads a TOML corpus of everyday requests in uk, en, and es (grouped by the
categories of the public OpenAI/NBER study "How People Use ChatGPT", NBER
w34255) and runs each request through Gloxi's pure functions with no model and
no network:

  - gloxi.own.calc.calculate_report  (handled directly without a model)
  - gloxi.own.when.needed            (offers calculate and date_math to the model)
  - gloxi.recipes.which              (claims a fixed-step recipe)
  - gloxi.recipe_hints.backup_now    (adds the backup-now prompt hint)
  - gloxi.toolpick                   (is_phatic, scores, support_hits, clearly_better, apply)

Each request is placed in one primary bucket:
  - no_llm    solved directly without calling a model (calculate_report done)
  - tool      routed to a fixed recipe, an MCP tool via toolpick, or own R0 tools
  - llm_only  no direct handler or tool signal; stays with the model

The CLI works only with VILNA_EVERYDAY_COVERAGE=1 (off by default).
Exit codes: 0 ok, 1 check/threshold failed, 2 bad call, flag off, or invalid input.
"""

from __future__ import annotations

import argparse
import gettext
import importlib.util
import json
import os
import stat
import sys
import tomllib
import types
import unicodedata
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TextIO

DOMAIN = "vilna-everyday-coverage"
ENV_FLAG = "VILNA_EVERYDAY_COVERAGE"

MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_CASES = 5_000
MAX_TEXT_CHARS = 1_000
MAX_ID_CHARS = 128
MAX_SUBCATEGORY_CHARS = 64
MAX_DEPTH = 6
MIN_CHECK_CASES = 200

LANGUAGES: tuple[str, ...] = ("uk", "en", "es")
CATEGORIES: tuple[str, ...] = (
    "practical_guidance",
    "seeking_information",
    "writing",
    "technical_help",
    "multimedia",
    "self_expression",
    "other",
)
BUCKETS: tuple[str, ...] = ("no_llm", "tool", "llm_only")

_BIDI_CHARS: frozenset[str] = frozenset(
    {
        "\u061c",
        "\u200e",
        "\u200f",
        "\u202a",
        "\u202b",
        "\u202c",
        "\u202d",
        "\u202e",
        "\u2066",
        "\u2067",
        "\u2068",
        "\u2069",
    }
)
_ID_ALLOWED_PUNCT: frozenset[str] = frozenset({"_", "-", "."})


def N_(text: str) -> str:
    """Mark a people-facing English string for gettext without translating it."""
    return text


class Translator:
    """gettext wrapper for this tool; falls back to English keys when no catalogue exists."""

    def __init__(self, lang: str | None = None, localedir: Path | None = None) -> None:
        languages = [lang] if lang else None
        self._cat = gettext.translation(
            DOMAIN,
            localedir=str(localedir) if localedir else None,
            languages=languages,
            fallback=True,
        )

    def t(self, key: str, **values: object) -> str:
        text = self._cat.gettext(key)
        return text.format(**values) if values else text


class CasesError(ValueError):
    """Raised when the input TOML file is unreadable, oversized, or malformed."""


@dataclass(frozen=True)
class Case:
    """One everyday request from the TOML corpus."""

    id: str
    category: str
    lang: str
    text: str
    subcategory: str = ""


@dataclass(frozen=True)
class CaseResult:
    """Pure-function routing outcome for one everyday request."""

    case: Case
    bucket: str
    calc_direct: bool
    calc_value: str | None
    own_needed: bool
    recipe: str | None
    backup_hint: bool
    phatic: bool
    top_tool: str | None
    top_score: float
    matched_tools: tuple[tuple[str, float], ...]
    offered: tuple[str, ...]
    set_changed: bool

    def signals(self) -> tuple[str, ...]:
        active: list[str] = []
        if self.calc_direct:
            active.append("calc_direct")
        if self.recipe is not None:
            active.append("recipe")
        if not self.phatic and self.matched_tools:
            active.append("toolpick")
        if self.own_needed:
            active.append("own_needed")
        if self.backup_hint:
            active.append("backup_hint")
        if self.phatic:
            active.append("phatic")
        return tuple(active)

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.case.id,
            "category": self.case.category,
            "subcategory": self.case.subcategory,
            "lang": self.case.lang,
            "text": self.case.text,
            "bucket": self.bucket,
            "signals": list(self.signals()),
            "calc_direct": self.calc_direct,
            "calc_value": self.calc_value,
            "own_needed": self.own_needed,
            "recipe": self.recipe,
            "backup_hint": self.backup_hint,
            "phatic": self.phatic,
            "top_tool": self.top_tool,
            "top_score": self.top_score,
            "matched_tools": [[name, score] for name, score in self.matched_tools],
            "set_changed": self.set_changed,
        }


def is_enabled(env: Mapping[str, str] | None = None) -> bool:
    """Return True when the opt-in environment flag is enabled."""
    source = os.environ if env is None else env
    return source.get(ENV_FLAG, "").strip().lower() in {"1", "true", "yes", "on"}


def default_repo_root() -> Path:
    """Return the repository root that contains tools/ and gloxi/."""
    return Path(__file__).resolve().parent.parent


def default_cases_path(repo_root: Path | None = None) -> Path:
    """Return the default everyday_cases.toml path inside the repository."""
    root = default_repo_root() if repo_root is None else repo_root
    return root / "gloxi" / "src" / "gloxi" / "bench" / "everyday_cases.toml"


def _has_forbidden_chars(text: str, *, allow_whitespace: bool) -> bool:
    for ch in text:
        if ch in _BIDI_CHARS:
            return True
        cat = unicodedata.category(ch)
        if cat in {"Cc", "Cs"}:
            if allow_whitespace and ch in {"\t", "\n", "\r"}:
                continue
            return True
    return False


def _check_depth(obj: Any, depth: int = 0) -> None:
    if depth > MAX_DEPTH:
        raise CasesError(N_("TOML nesting exceeds maximum depth"))
    if isinstance(obj, dict):
        for value in obj.values():
            _check_depth(value, depth + 1)
    elif isinstance(obj, list):
        for item in obj:
            _check_depth(item, depth + 1)


def _valid_id(value: str) -> bool:
    if not value or len(value) > MAX_ID_CHARS:
        return False
    return all(ch.isascii() and (ch.isalnum() or ch in _ID_ALLOWED_PUNCT) for ch in value)


def load_cases(path: Path) -> list[Case]:
    """Read and validate everyday request cases from a TOML file."""
    try:
        st = os.lstat(path)
    except OSError as exc:
        raise CasesError(N_("Cannot stat cases file: {error}").format(error=exc)) from exc

    if not stat.S_ISREG(st.st_mode):
        raise CasesError(N_("Cases path must be a regular file"))
    if st.st_size > MAX_FILE_BYTES:
        raise CasesError(N_("Cases file exceeds size limit"))

    try:
        raw_bytes = path.read_bytes()
    except OSError as exc:
        raise CasesError(N_("Cannot read cases file: {error}").format(error=exc)) from exc

    if len(raw_bytes) > MAX_FILE_BYTES:
        raise CasesError(N_("Cases file exceeds size limit"))

    try:
        text_content = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CasesError(N_("Cases file is not valid UTF-8")) from exc

    try:
        data = tomllib.loads(text_content)
    except tomllib.TOMLDecodeError as exc:
        raise CasesError(N_("Malformed TOML: {error}").format(error=exc)) from exc

    _check_depth(data)

    raw_cases = data.get("case")
    if not isinstance(raw_cases, list) or not raw_cases:
        raise CasesError(N_("Missing or empty [[case]] table list"))
    if len(raw_cases) > MAX_CASES:
        raise CasesError(N_("Too many cases in corpus"))

    cases: list[Case] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(raw_cases, start=1):
        if not isinstance(item, dict):
            raise CasesError(N_("Case #{index} must be a table").format(index=idx))

        case_id = item.get("id")
        category = item.get("category")
        lang = item.get("lang")
        text = item.get("text")
        subcategory = item.get("subcategory", "")

        if not isinstance(case_id, str) or not _valid_id(case_id):
            raise CasesError(N_("Case #{index} has an invalid id").format(index=idx))
        if case_id in seen_ids:
            raise CasesError(N_("Duplicate case id: {case_id}").format(case_id=case_id))
        seen_ids.add(case_id)

        if not isinstance(category, str) or category not in CATEGORIES:
            raise CasesError(N_("Case {case_id} has unknown category").format(case_id=case_id))
        if not isinstance(lang, str) or lang not in LANGUAGES:
            raise CasesError(N_("Case {case_id} has unknown language").format(case_id=case_id))
        if not isinstance(text, str):
            raise CasesError(N_("Case {case_id} text must be a string").format(case_id=case_id))
        if _has_forbidden_chars(text, allow_whitespace=True):
            raise CasesError(
                N_("Case {case_id} contains forbidden control or bidi characters").format(
                    case_id=case_id
                )
            )
        stripped = text.strip()
        if not stripped or len(stripped) > MAX_TEXT_CHARS:
            raise CasesError(
                N_("Case {case_id} text is empty or exceeds length limit").format(case_id=case_id)
            )

        if not isinstance(subcategory, str) or len(subcategory) > MAX_SUBCATEGORY_CHARS:
            raise CasesError(
                N_("Case {case_id} has an invalid subcategory").format(case_id=case_id)
            )
        if _has_forbidden_chars(subcategory, allow_whitespace=False):
            raise CasesError(
                N_("Case {case_id} subcategory contains forbidden characters").format(
                    case_id=case_id
                )
            )

        cases.append(
            Case(
                id=case_id,
                category=category,
                lang=lang,
                text=stripped,
                subcategory=subcategory.strip(),
            )
        )

    return cases


def check_corpus(cases: Sequence[Case]) -> list[str]:
    """Validate corpus completeness and return a list of human-readable issues."""
    issues: list[str] = []
    if len(cases) < MIN_CHECK_CASES:
        issues.append(
            N_("Corpus has {count} cases; at least {minimum} required").format(
                count=len(cases), minimum=MIN_CHECK_CASES
            )
        )
    langs = {c.lang for c in cases}
    missing_langs = [lang for lang in LANGUAGES if lang not in langs]
    if missing_langs:
        issues.append(N_("Missing languages: {langs}").format(langs=", ".join(missing_langs)))
    cats = {c.category for c in cases}
    missing_cats = [cat for cat in CATEGORIES if cat not in cats]
    if missing_cats:
        issues.append(N_("Missing categories: {cats}").format(cats=", ".join(missing_cats)))
    seen_texts: set[tuple[str, str]] = set()
    dup_count = 0
    for c in cases:
        key = (c.lang, c.text.casefold())
        if key in seen_texts:
            dup_count += 1
        else:
            seen_texts.add(key)
    if dup_count:
        issues.append(
            N_("Found {count} duplicate request text(s) within the same language").format(
                count=dup_count
            )
        )
    return issues


def _ensure_gloxi_importable(repo_root: Path) -> None:
    src = str((repo_root / "gloxi" / "src").resolve())
    if src not in sys.path:
        sys.path.insert(0, src)
    # gloxi.recipes imports gloxi.llm for type annotations, which imports httpx.
    # Pure coverage evaluation never makes network calls, so a minimal stub lets
    # this tool run under bare stdlib Python when httpx is not installed.
    if "httpx" not in sys.modules and importlib.util.find_spec("httpx") is None:
        sys.modules["httpx"] = types.ModuleType("httpx")


class PureRouter:
    """Thin wrapper around Gloxi's pure routing functions for offline evaluation."""

    def __init__(self, repo_root: Path) -> None:
        # With gloxi installed, the imports and the manifests are found even
        # from a wrong root, so the checkout is looked for first.
        if not (repo_root / "gloxi" / "src" / "gloxi").is_dir():
            raise OSError(f"not a repository checkout: {repo_root}")
        _ensure_gloxi_importable(repo_root)
        from gloxi.bench import pick
        from gloxi.own import calc, when

        from gloxi import recipe_hints, recipes, toolpick

        self._calc = calc
        self._when = when
        self._recipes = recipes
        self._recipe_hints = recipe_hints
        self._toolpick = toolpick

        listed = pick.listed_programs(root=repo_root)
        self._tools = pick.file_tools(listed)
        self._tools.offered()
        self._ops = self._tools._programs
        self._order = {name: i for i, name in enumerate(self._ops)}
        self._index = toolpick.build_index(self._ops)
        self._initial_chosen = tuple(list(self._ops)[: toolpick.MAX_PROGRAM_FUNCTIONS])

    def evaluate(self, case: Case) -> CaseResult:
        """Evaluate one request with pure functions only (no model, no network)."""
        text = case.text
        calc_rep = self._calc.calculate_report(text)
        calc_direct = calc_rep.get("status") == "done"
        calc_value = str(calc_rep["result"]) if calc_direct and "result" in calc_rep else None

        own_needed = bool(self._when.needed(text))
        recipe_obj = self._recipes.which(self._tools, text)
        recipe_name = recipe_obj.name if recipe_obj is not None else None
        backup_hint = bool(self._recipe_hints.backup_now(text))
        phatic = bool(self._toolpick.is_phatic(text))

        matched_tools: list[tuple[str, float]] = []
        if not phatic:
            ranked = self._toolpick.scores(self._ops, text, index=self._index)
            support = self._toolpick.support_hits(self._ops, text, index=self._index)
            eligible = [
                (name, score)
                for name, score in ranked.items()
                if support.get(name) and self._toolpick.clearly_better(score, 0.0)
            ]
            eligible.sort(key=lambda item: (-item[1], self._order.get(item[0], 0)))
            matched_tools = [(name, round(score, 4)) for name, score in eligible[:3]]

        chosen, _asked, _queries, _prev = self._toolpick.apply(
            self._ops,
            text,
            chosen=self._initial_chosen,
            asked={},
            queries=0,
            previous="",
            index=self._index,
        )
        offered = tuple(chosen)
        set_changed = offered != self._initial_chosen

        if calc_direct:
            bucket = "no_llm"
        elif recipe_name is not None or (not phatic and bool(matched_tools)) or own_needed:
            bucket = "tool"
        else:
            bucket = "llm_only"

        top_tool = matched_tools[0][0] if matched_tools else None
        top_score = matched_tools[0][1] if matched_tools else 0.0

        return CaseResult(
            case=case,
            bucket=bucket,
            calc_direct=calc_direct,
            calc_value=calc_value,
            own_needed=own_needed,
            recipe=recipe_name,
            backup_hint=backup_hint,
            phatic=phatic,
            top_tool=top_tool,
            top_score=top_score,
            matched_tools=tuple(matched_tools),
            offered=offered,
            set_changed=set_changed,
        )


def _pct(part: int, total: int) -> float:
    return round((part / total) * 100.0, 1) if total else 0.0


def _bucket_stats(results: Sequence[CaseResult]) -> dict[str, Any]:
    total = len(results)
    counts = Counter(r.bucket for r in results)
    return {
        "total": total,
        "no_llm": counts["no_llm"],
        "no_llm_pct": _pct(counts["no_llm"], total),
        "tool": counts["tool"],
        "tool_pct": _pct(counts["tool"], total),
        "llm_only": counts["llm_only"],
        "llm_only_pct": _pct(counts["llm_only"], total),
    }


def summarise(results: Sequence[CaseResult]) -> dict[str, Any]:
    """Aggregate case results by overall bucket, category, language, and signals."""
    sig_counts: Counter[str] = Counter()
    tool_counts: Counter[str] = Counter()
    recipe_counts: Counter[str] = Counter()
    for r in results:
        for sig in r.signals():
            sig_counts[sig] += 1
        if r.top_tool:
            tool_counts[r.top_tool] += 1
        if r.recipe:
            recipe_counts[r.recipe] += 1

    by_category: dict[str, dict[str, Any]] = {}
    for cat in CATEGORIES:
        subset = [r for r in results if r.case.category == cat]
        if subset:
            by_category[cat] = _bucket_stats(subset)

    by_lang: dict[str, dict[str, Any]] = {}
    for lang in LANGUAGES:
        subset = [r for r in results if r.case.lang == lang]
        if subset:
            by_lang[lang] = _bucket_stats(subset)

    return {
        "overall": _bucket_stats(results),
        "signals": {
            "calc_direct": sig_counts["calc_direct"],
            "recipe": sig_counts["recipe"],
            "toolpick": sig_counts["toolpick"],
            "own_needed": sig_counts["own_needed"],
            "backup_hint": sig_counts["backup_hint"],
            "phatic": sig_counts["phatic"],
        },
        "by_category": by_category,
        "by_lang": by_lang,
        "recipes": dict(recipe_counts.most_common()),
        "top_tools": [[name, count] for name, count in tool_counts.most_common(15)],
    }


def format_markdown(
    summary: Mapping[str, Any],
    results: Sequence[CaseResult],
    tr: Translator,
    *,
    details: bool = False,
) -> str:
    """Render the coverage report as Markdown."""
    ov = summary["overall"]
    sig = summary["signals"]
    lines: list[str] = [
        f"# {tr.t(N_('Everyday request coverage report'))}",
        "",
        f"- {tr.t(N_('Total cases: {total}'), total=ov['total'])}",
        "- "
        + tr.t(
            N_("Without model (no_llm): {n} ({pct}%)"),
            n=ov["no_llm"],
            pct=ov["no_llm_pct"],
        ),
        "- "
        + tr.t(
            N_("Routed to tool/recipe (tool): {n} ({pct}%)"),
            n=ov["tool"],
            pct=ov["tool_pct"],
        ),
        "- "
        + tr.t(
            N_("Left to model (llm_only): {n} ({pct}%)"),
            n=ov["llm_only"],
            pct=ov["llm_only_pct"],
        ),
        "",
        f"## {tr.t(N_('Pure-function signals'))}",
        "",
        f"- `gloxi.own.calc` (direct): {sig['calc_direct']}",
        f"- `gloxi.recipes.which`: {sig['recipe']}",
        f"- `gloxi.toolpick` (supported match): {sig['toolpick']}",
        f"- `gloxi.own.when.needed`: {sig['own_needed']}",
        f"- `gloxi.recipe_hints.backup_now`: {sig['backup_hint']}",
        f"- `gloxi.toolpick.is_phatic`: {sig['phatic']}",
        "",
        f"## {tr.t(N_('By category (OpenAI/NBER w34255)'))}",
        "",
        "| Category | Total | no_llm | tool | llm_only |",
        "|---|---:|---:|---:|---:|",
    ]
    for cat, st in summary["by_category"].items():
        lines.append(
            f"| {cat} | {st['total']} | {st['no_llm']} ({st['no_llm_pct']}%) "
            f"| {st['tool']} ({st['tool_pct']}%) | {st['llm_only']} ({st['llm_only_pct']}%) |"
        )
    lines.extend(
        [
            "",
            f"## {tr.t(N_('By language'))}",
            "",
            "| Language | Total | no_llm | tool | llm_only |",
            "|---|---:|---:|---:|---:|",
        ]
    )
    for lang, st in summary["by_lang"].items():
        lines.append(
            f"| {lang} | {st['total']} | {st['no_llm']} ({st['no_llm_pct']}%) "
            f"| {st['tool']} ({st['tool_pct']}%) | {st['llm_only']} ({st['llm_only_pct']}%) |"
        )

    if summary["top_tools"]:
        lines.extend(["", f"## {tr.t(N_('Top matched tools'))}", ""])
        for name, count in summary["top_tools"]:
            lines.append(f"- `{name}`: {count}")

    if details and results:
        lines.extend(
            [
                "",
                f"## {tr.t(N_('Per-case results'))}",
                "",
                "| ID | Category | Lang | Bucket | Signals | Top tool |",
                "|---|---|---|---|---|---|",
            ]
        )
        for r in results:
            sigs = ", ".join(r.signals()) or "-"
            top = f"{r.top_tool} ({r.top_score:.2f})" if r.top_tool else "-"
            lines.append(
                f"| {r.case.id} | {r.case.category} | {r.case.lang} | {r.bucket} | {sigs} | {top} |"
            )
    return "\n".join(lines) + "\n"


def format_text(
    summary: Mapping[str, Any],
    results: Sequence[CaseResult],
    tr: Translator,
    *,
    details: bool = False,
) -> str:
    """Render the coverage report as plain text."""
    ov = summary["overall"]
    lines: list[str] = [
        tr.t(N_("Everyday request coverage report")),
        tr.t(N_("Total cases: {total}"), total=ov["total"]),
        tr.t(N_("Without model (no_llm): {n} ({pct}%)"), n=ov["no_llm"], pct=ov["no_llm_pct"]),
        tr.t(
            N_("Routed to tool/recipe (tool): {n} ({pct}%)"),
            n=ov["tool"],
            pct=ov["tool_pct"],
        ),
        tr.t(
            N_("Left to model (llm_only): {n} ({pct}%)"),
            n=ov["llm_only"],
            pct=ov["llm_only_pct"],
        ),
        "",
        tr.t(N_("By category:")),
    ]
    for cat, st in summary["by_category"].items():
        lines.append(
            f"  {cat:22s} total={st['total']:3d}  no_llm={st['no_llm']:2d}  "
            f"tool={st['tool']:3d}  llm_only={st['llm_only']:3d}"
        )
    lines.append("")
    lines.append(tr.t(N_("By language:")))
    for lang, st in summary["by_lang"].items():
        lines.append(
            f"  {lang:4s} total={st['total']:3d}  no_llm={st['no_llm']:2d}  "
            f"tool={st['tool']:3d}  llm_only={st['llm_only']:3d}"
        )
    if details and results:
        lines.append("")
        lines.append(tr.t(N_("Per-case results:")))
        for r in results:
            top = f" top={r.top_tool}" if r.top_tool else ""
            lines.append(f"  {r.case.id:12s} [{r.case.lang}/{r.case.category}] -> {r.bucket}{top}")
    return "\n".join(lines) + "\n"


def build_parser(tr: Translator) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="everyday_coverage.py",
        description=tr.t(
            N_("Evaluate everyday requests against Gloxi's pure toolpick, recipes, and own modules")
        ),
    )
    parser.add_argument(
        "cases",
        nargs="?",
        type=Path,
        default=None,
        help=tr.t(
            N_("Path to everyday_cases.toml (default: gloxi/src/gloxi/bench/everyday_cases.toml)")
        ),
    )
    parser.add_argument(
        "--format",
        choices=("markdown", "text", "json"),
        default="markdown",
        help=tr.t(N_("Output format")),
    )
    parser.add_argument(
        "--category",
        choices=CATEGORIES,
        default=None,
        help=tr.t(N_("Filter to one NBER category")),
    )
    parser.add_argument(
        "--lang",
        choices=LANGUAGES,
        default=None,
        help=tr.t(N_("Filter to one language")),
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help=tr.t(N_("Check corpus completeness (>=200 cases, all languages and categories)")),
    )
    parser.add_argument(
        "--min-cases",
        type=int,
        default=0,
        help=tr.t(N_("Exit with code 1 if fewer than N cases are evaluated")),
    )
    parser.add_argument(
        "--max-llm-pct",
        type=float,
        default=None,
        help=tr.t(N_("Exit with code 1 if llm_only percentage exceeds this value")),
    )
    parser.add_argument(
        "--details",
        action="store_true",
        help=tr.t(N_("Include per-case routing details in output")),
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=None,
        help=tr.t(N_("Repository root containing gloxi/, sandro/, and mcp/")),
    )
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    out = sys.stdout if stdout is None else stdout
    err = sys.stderr if stderr is None else stderr
    tr = Translator()

    if not is_enabled(env):
        print(
            tr.t(
                N_("Everyday coverage tool is disabled; set {flag}=1 to run."),
                flag=ENV_FLAG,
            ),
            file=err,
        )
        return 2

    parser = build_parser(tr)
    try:
        args = parser.parse_args(list(argv) if argv is not None else None)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 2
        return code

    if args.min_cases < 0:
        print(tr.t(N_("--min-cases must be non-negative")), file=err)
        return 2
    if args.max_llm_pct is not None and not (0.0 <= args.max_llm_pct <= 100.0):
        print(tr.t(N_("--max-llm-pct must be between 0 and 100")), file=err)
        return 2

    repo_root = default_repo_root() if args.repo_root is None else args.repo_root.resolve()
    cases_path = default_cases_path(repo_root) if args.cases is None else args.cases

    try:
        cases = load_cases(cases_path)
    except CasesError as exc:
        print(str(exc), file=err)
        return 2

    failed = False
    if args.check:
        issues = check_corpus(cases)
        if issues:
            failed = True
            for issue in issues:
                print(issue, file=err)

    filtered = [
        c
        for c in cases
        if (args.category is None or c.category == args.category)
        and (args.lang is None or c.lang == args.lang)
    ]

    if len(filtered) < args.min_cases:
        print(
            tr.t(
                N_("Evaluated {count} cases, below --min-cases {minimum}"),
                count=len(filtered),
                minimum=args.min_cases,
            ),
            file=err,
        )
        failed = True

    try:
        router = PureRouter(repo_root)
    except (OSError, ImportError, ValueError) as exc:
        print(tr.t(N_("Failed to load Gloxi routing modules: {error}"), error=exc), file=err)
        return 2

    results = [router.evaluate(c) for c in filtered]
    summary = summarise(results)

    if args.max_llm_pct is not None and summary["overall"]["llm_only_pct"] > args.max_llm_pct:
        print(
            tr.t(
                N_("llm_only share {actual}% exceeds --max-llm-pct {limit}%"),
                actual=summary["overall"]["llm_only_pct"],
                limit=args.max_llm_pct,
            ),
            file=err,
        )
        failed = True

    if args.format == "json":
        payload: dict[str, Any] = dict(summary)
        if args.details:
            payload["cases"] = [r.as_dict() for r in results]
        print(json.dumps(payload, ensure_ascii=False, indent=2), file=out)
    elif args.format == "text":
        print(format_text(summary, results, tr, details=args.details), file=out, end="")
    else:
        print(format_markdown(summary, results, tr, details=args.details), file=out, end="")

    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
