#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline coverage benchmark for Gloxi's fixed-step recipes (gloxi.recipes).

Reads a TOML corpus of natural user paraphrases (uk, en, es) that SHOULD trigger
a recipe in gloxi.recipes (rollback, copy, install), evaluates every phrase
against gloxi.recipes.which with no model and no network, and reports:

  - overall, per-language, per-recipe, and per-style hit rates;
  - confusion matrix (expected recipe vs actual recipe or None);
  - every unrecognized phrase (matched None);
  - every misrouted phrase (matched a different recipe than expected).

Opt-in flag (off by default): set VILNA_RECIPE_COVERAGE=1 or pass --enable.
Exit codes: 0 ok, 1 threshold failed, 2 flag off, bad arguments, or invalid input.
"""

from __future__ import annotations

import argparse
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

ENV_FLAG = "VILNA_RECIPE_COVERAGE"

MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_CASES = 5_000
MAX_TEXT_CHARS = 1_000
MAX_ID_CHARS = 128
MAX_STYLE_CHARS = 64
MAX_DEPTH = 6

LANGUAGES: tuple[str, ...] = ("uk", "en", "es")
RECIPES: tuple[str, ...] = ("rollback", "copy", "install")
STYLES: tuple[str, ...] = ("direct", "polite", "colloquial", "contextual", "overlap")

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
_BACKTICK = chr(96)


class CorpusError(ValueError):
    """Raised when the input corpus file is unreadable, oversized, or malformed."""


@dataclass(frozen=True)
class RecipeCase:
    """One positive paraphrase from the TOML corpus."""

    id: str
    lang: str
    expected: str
    text: str
    style: str = ""


@dataclass(frozen=True)
class CaseOutcome:
    """Evaluation result of one paraphrase against gloxi.recipes.which."""

    case: RecipeCase
    actual: str | None

    @property
    def status(self) -> str:
        if self.actual == self.case.expected:
            return "matched"
        if self.actual is None:
            return "unrecognized"
        return "misrouted"

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.case.id,
            "lang": self.case.lang,
            "expected": self.case.expected,
            "actual": self.actual,
            "style": self.case.style,
            "status": self.status,
            "text": self.case.text,
        }


@dataclass(frozen=True)
class BucketStats:
    """Aggregated counts for one slice (overall, language, recipe, or style)."""

    total: int
    matched: int
    unrecognized: int
    misrouted: int

    @property
    def hit_rate(self) -> float:
        if self.total == 0:
            return 0.0
        return (self.matched / self.total) * 100.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "total": self.total,
            "matched": self.matched,
            "unrecognized": self.unrecognized,
            "misrouted": self.misrouted,
            "hit_rate_pct": round(self.hit_rate, 2),
        }


@dataclass(frozen=True)
class CoverageReport:
    """Full aggregated recipe coverage report."""

    overall: BucketStats
    by_lang: dict[str, BucketStats]
    by_recipe: dict[str, BucketStats]
    by_style: dict[str, BucketStats]
    confusion: dict[str, dict[str, int]]
    outcomes: tuple[CaseOutcome, ...]

    @property
    def unrecognized(self) -> tuple[CaseOutcome, ...]:
        return tuple(o for o in self.outcomes if o.status == "unrecognized")

    @property
    def misrouted(self) -> tuple[CaseOutcome, ...]:
        return tuple(o for o in self.outcomes if o.status == "misrouted")


def is_enabled(env: Mapping[str, str] | None = None, *, enable_flag: bool = False) -> bool:
    """Return True when --enable is passed or VILNA_RECIPE_COVERAGE is truthy."""
    if enable_flag:
        return True
    source = os.environ if env is None else env
    return source.get(ENV_FLAG, "").strip().lower() in {"1", "true", "yes", "on"}


def default_repo_root() -> Path:
    """Return the repository root that contains tools/ and gloxi/."""
    return Path(__file__).resolve().parent.parent


def default_corpus_path(repo_root: Path | None = None) -> Path:
    """Return the default recipe_coverage_cases.toml path inside the repository."""
    root = default_repo_root() if repo_root is None else repo_root
    return root / "gloxi" / "tests" / "data" / "recipe_coverage_cases.toml"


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


def sanitize_markdown(text: str) -> str:
    """Sanitize a string for safe inclusion in a Markdown table cell."""
    cleaned_chars: list[str] = []
    for ch in text:
        if ch in _BIDI_CHARS:
            continue
        cat = unicodedata.category(ch)
        if cat in {"Cc", "Cs"}:
            if ch in {"\n", "\r", "\t"}:
                cleaned_chars.append(" ")
            continue
        cleaned_chars.append(ch)
    collapsed = " ".join("".join(cleaned_chars).split())
    return collapsed.replace("\\", "\\\\").replace("|", "\\|").replace(_BACKTICK, "\\" + _BACKTICK)


def _check_depth(obj: Any, depth: int = 0) -> None:
    if depth > MAX_DEPTH:
        raise CorpusError("TOML nesting exceeds maximum depth")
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


def _read_regular_file_bytes(path: Path, max_bytes: int) -> bytes:
    """Open a regular file without following symlinks and enforce a byte cap."""
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise CorpusError(f"Cannot open corpus file safely: {exc}") from exc

    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise CorpusError("Corpus path must be a regular file")
        if st.st_size > max_bytes:
            raise CorpusError("Corpus file exceeds size limit")

        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise CorpusError("Corpus file exceeds size limit")
            chunks.append(chunk)
        return b"".join(chunks)
    except OSError as exc:
        raise CorpusError(f"Cannot read corpus file: {exc}") from exc
    finally:
        os.close(fd)


def _write_regular_file_text(path: Path, content: str) -> None:
    """Write output text without following a symlink at the destination."""
    if path.is_symlink():
        raise CorpusError("Output path must not be a symlink")
    if path.exists() and not path.is_file():
        raise CorpusError("Output path must be a regular file")

    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(path, flags, 0o644)
    except OSError as exc:
        raise CorpusError(f"Cannot open output file safely: {exc}") from exc

    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise CorpusError("Output path must be a regular file")
        data = content.encode("utf-8")
        view = memoryview(data)
        written = 0
        while written < len(view):
            written += os.write(fd, view[written:])
    except OSError as exc:
        raise CorpusError(f"Cannot write output file: {exc}") from exc
    finally:
        os.close(fd)


def load_cases(path: Path) -> list[RecipeCase]:
    """Read and validate positive recipe coverage cases from a TOML file."""
    raw_bytes = _read_regular_file_bytes(path, MAX_FILE_BYTES)
    try:
        text_content = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CorpusError("Corpus file is not valid UTF-8") from exc

    try:
        data = tomllib.loads(text_content)
    except tomllib.TOMLDecodeError as exc:
        raise CorpusError(f"Malformed TOML: {exc}") from exc

    _check_depth(data)

    raw_cases = data.get("case")
    if not isinstance(raw_cases, list) or not raw_cases:
        raise CorpusError("Missing or empty [[case]] table list")
    if len(raw_cases) > MAX_CASES:
        raise CorpusError("Too many cases in corpus")

    cases: list[RecipeCase] = []
    seen_ids: set[str] = set()
    seen_texts: set[tuple[str, str]] = set()

    for idx, item in enumerate(raw_cases, start=1):
        if not isinstance(item, dict):
            raise CorpusError(f"Case #{idx} must be a table")

        case_id = item.get("id")
        lang = item.get("lang")
        expected = item.get("expected")
        text = item.get("text")
        style = item.get("style", "")

        if not isinstance(case_id, str) or not _valid_id(case_id):
            raise CorpusError(f"Case #{idx} has an invalid id")
        if case_id in seen_ids:
            raise CorpusError(f"Duplicate case id: {case_id}")
        seen_ids.add(case_id)

        if not isinstance(lang, str) or lang not in LANGUAGES:
            raise CorpusError(f"Case {case_id} has unknown language")
        if not isinstance(expected, str) or expected not in RECIPES:
            raise CorpusError(f"Case {case_id} has unknown expected recipe")
        if not isinstance(text, str):
            raise CorpusError(f"Case {case_id} text must be a string")
        if _has_forbidden_chars(text, allow_whitespace=True):
            raise CorpusError(f"Case {case_id} contains forbidden control or bidi characters")
        stripped = text.strip()
        if not stripped or len(stripped) > MAX_TEXT_CHARS:
            raise CorpusError(f"Case {case_id} text is empty or exceeds length limit")

        text_key = (lang, stripped.casefold())
        if text_key in seen_texts:
            raise CorpusError(f"Duplicate phrase in language {lang}: {case_id}")
        seen_texts.add(text_key)

        if not isinstance(style, str) or len(style) > MAX_STYLE_CHARS:
            raise CorpusError(f"Case {case_id} has an invalid style")
        if _has_forbidden_chars(style, allow_whitespace=False):
            raise CorpusError(f"Case {case_id} style contains forbidden characters")
        style_clean = style.strip()
        if style_clean and style_clean not in STYLES:
            raise CorpusError(f"Case {case_id} has unknown style: {style_clean}")

        cases.append(
            RecipeCase(
                id=case_id,
                lang=lang,
                expected=expected,
                text=stripped,
                style=style_clean,
            )
        )

    return cases


def _ensure_gloxi_importable(repo_root: Path) -> None:
    src = str((repo_root / "gloxi" / "src").resolve())
    if src not in sys.path:
        sys.path.insert(0, src)
    # gloxi.recipes imports gloxi.llm for type annotations, which imports httpx.
    # Pure offline evaluation never makes network calls, so a minimal stub lets
    # this tool run under stdlib-only Python when httpx is not installed.
    if "httpx" not in sys.modules and importlib.util.find_spec("httpx") is None:
        sys.modules["httpx"] = types.ModuleType("httpx")


class _RecipeToolsStub:
    """Offline stub exposing all functions needed by gloxi.recipes.RECIPES."""

    def __init__(self, programs: Mapping[tuple[str, str], str]) -> None:
        self._programs = dict(programs)

    def function_for(self, tool: str, operation: str) -> str | None:
        return self._programs.get((tool, operation))

    def offered(self) -> tuple[str, ...]:
        return ("list", "copy")


class RecipeEvaluator:
    """Evaluate positive paraphrases against gloxi.recipes.which offline."""

    def __init__(self, repo_root: Path | None = None) -> None:
        root = default_repo_root() if repo_root is None else repo_root
        if not (root / "gloxi" / "src" / "gloxi").is_dir():
            raise CorpusError(f"Not a VilnaOS repository checkout: {root}")
        _ensure_gloxi_importable(root)
        from gloxi import recipes
        from gloxi.tools import FILES_TOOL, SYSTEM_TOOL

        self._recipes = recipes
        self._tools = _RecipeToolsStub(
            {
                (SYSTEM_TOOL, "list_snapshots"): "system_list_snapshots",
                (SYSTEM_TOOL, "rollback"): "system_rollback",
                (FILES_TOOL, "list"): "files_list",
                (FILES_TOOL, "copy"): "files_copy",
                (recipes.APPS_TOOL, "search"): "apps_search",
                (recipes.APPS_TOOL, "install"): "apps_install",
            }
        )

    def evaluate(self, case: RecipeCase) -> CaseOutcome:
        """Run gloxi.recipes.which on one case and return its outcome."""
        matched = self._recipes.which(self._tools, case.text)
        actual = matched.name if matched is not None else None
        return CaseOutcome(case=case, actual=actual)

    def evaluate_all(self, cases: Sequence[RecipeCase]) -> list[CaseOutcome]:
        return [self.evaluate(case) for case in cases]


def _bucket(outcomes: Sequence[CaseOutcome]) -> BucketStats:
    counts = Counter(o.status for o in outcomes)
    return BucketStats(
        total=len(outcomes),
        matched=counts["matched"],
        unrecognized=counts["unrecognized"],
        misrouted=counts["misrouted"],
    )


def summarize(outcomes: Sequence[CaseOutcome]) -> CoverageReport:
    """Aggregate case outcomes into a CoverageReport."""
    overall = _bucket(outcomes)

    by_lang: dict[str, BucketStats] = {}
    for lang in LANGUAGES:
        subset = [o for o in outcomes if o.case.lang == lang]
        if subset:
            by_lang[lang] = _bucket(subset)

    by_recipe: dict[str, BucketStats] = {}
    for recipe in RECIPES:
        subset = [o for o in outcomes if o.case.expected == recipe]
        if subset:
            by_recipe[recipe] = _bucket(subset)

    by_style: dict[str, BucketStats] = {}
    for style in STYLES:
        subset = [o for o in outcomes if o.case.style == style]
        if subset:
            by_style[style] = _bucket(subset)

    columns = (*RECIPES, "none")
    confusion: dict[str, dict[str, int]] = {
        expected: {col: 0 for col in columns} for expected in RECIPES
    }
    for o in outcomes:
        actual_key = o.actual if o.actual is not None else "none"
        confusion[o.case.expected][actual_key] = confusion[o.case.expected].get(actual_key, 0) + 1

    return CoverageReport(
        overall=overall,
        by_lang=by_lang,
        by_recipe=by_recipe,
        by_style=by_style,
        confusion=confusion,
        outcomes=tuple(outcomes),
    )


def check_thresholds(
    report: CoverageReport,
    *,
    min_rate: float = 0.0,
    max_misrouted: int | None = None,
    strict: bool = False,
) -> list[str]:
    """Return a list of threshold violations (empty when all checks pass)."""
    failures: list[str] = []
    if strict:
        if report.overall.unrecognized > 0:
            failures.append(f"Strict mode failed: {report.overall.unrecognized} unrecognized")
        if report.overall.misrouted > 0:
            failures.append(f"Strict mode failed: {report.overall.misrouted} misrouted")
        return failures

    if report.overall.hit_rate < min_rate:
        failures.append(
            f"Hit rate {report.overall.hit_rate:.2f}% is below --min-rate {min_rate:.2f}%"
        )
    if max_misrouted is not None and report.overall.misrouted > max_misrouted:
        failures.append(
            f"Misrouted count {report.overall.misrouted} exceeds --max-misrouted {max_misrouted}"
        )
    return failures


def render_markdown(report: CoverageReport) -> str:
    """Render a human-readable Markdown coverage report."""
    lines: list[str] = []
    ov = report.overall
    lines.append("# Gloxi Recipe Coverage Report")
    lines.append("")
    lines.append("## Summary")
    lines.append("")
    lines.append("| Metric | Count | Share |")
    lines.append("| --- | ---: | ---: |")
    lines.append(f"| Total phrases | {ov.total} | 100.0% |")
    lines.append(f"| Matched expected recipe | {ov.matched} | {ov.hit_rate:.1f}% |")
    unrec_pct = (ov.unrecognized / ov.total * 100.0) if ov.total else 0.0
    mis_pct = (ov.misrouted / ov.total * 100.0) if ov.total else 0.0
    lines.append(f"| Unrecognized (None) | {ov.unrecognized} | {unrec_pct:.1f}% |")
    lines.append(f"| Misrouted (wrong recipe) | {ov.misrouted} | {mis_pct:.1f}% |")
    lines.append("")

    lines.append("## By Language")
    lines.append("")
    lines.append("| Language | Total | Matched | Hit rate | Unrecognized | Misrouted |")
    lines.append("| --- | ---: | ---: | ---: | ---: | ---: |")
    for lang, st in report.by_lang.items():
        lines.append(
            f"| {lang} | {st.total} | {st.matched} | {st.hit_rate:.1f}% "
            f"| {st.unrecognized} | {st.misrouted} |"
        )
    lines.append("")

    lines.append("## By Expected Recipe")
    lines.append("")
    lines.append("| Recipe | Total | Matched | Hit rate | Unrecognized | Misrouted |")
    lines.append("| --- | ---: | ---: | ---: | ---: | ---: |")
    for recipe, st in report.by_recipe.items():
        lines.append(
            f"| {recipe} | {st.total} | {st.matched} | {st.hit_rate:.1f}% "
            f"| {st.unrecognized} | {st.misrouted} |"
        )
    lines.append("")

    if report.by_style:
        lines.append("## By Phrase Style")
        lines.append("")
        lines.append("| Style | Total | Matched | Hit rate | Unrecognized | Misrouted |")
        lines.append("| --- | ---: | ---: | ---: | ---: | ---: |")
        for style, st in report.by_style.items():
            lines.append(
                f"| {style} | {st.total} | {st.matched} | {st.hit_rate:.1f}% "
                f"| {st.unrecognized} | {st.misrouted} |"
            )
        lines.append("")

    lines.append("## Confusion Matrix (Expected vs Actual)")
    lines.append("")
    lines.append("| Expected \\ Actual | rollback | copy | install | none |")
    lines.append("| --- | ---: | ---: | ---: | ---: |")
    for expected in RECIPES:
        row = report.confusion[expected]
        lines.append(
            f"| {expected} | {row['rollback']} | {row['copy']} | {row['install']} | {row['none']} |"
        )
    lines.append("")

    lines.append(f"## Misrouted Phrases ({len(report.misrouted)})")
    lines.append("")
    if not report.misrouted:
        lines.append("None.")
    else:
        lines.append("| ID | Lang | Expected | Actual | Style | Phrase |")
        lines.append("| --- | --- | --- | --- | --- | --- |")
        for o in report.misrouted:
            lines.append(
                f"| {sanitize_markdown(o.case.id)} | {o.case.lang} | {o.case.expected} "
                f"| {o.actual} | {sanitize_markdown(o.case.style or '-')} "
                f"| {sanitize_markdown(o.case.text)} |"
            )
    lines.append("")

    lines.append(f"## Unrecognized Phrases ({len(report.unrecognized)})")
    lines.append("")
    if not report.unrecognized:
        lines.append("None.")
    else:
        lines.append("| ID | Lang | Expected | Style | Phrase |")
        lines.append("| --- | --- | --- | --- | --- |")
        for o in report.unrecognized:
            lines.append(
                f"| {sanitize_markdown(o.case.id)} | {o.case.lang} | {o.case.expected} "
                f"| {sanitize_markdown(o.case.style or '-')} "
                f"| {sanitize_markdown(o.case.text)} |"
            )
    lines.append("")
    return "\n".join(lines)


def render_json(report: CoverageReport, *, include_matched: bool = False) -> str:
    """Render a machine-readable JSON coverage report."""
    payload: dict[str, Any] = {
        "overall": report.overall.as_dict(),
        "by_lang": {k: v.as_dict() for k, v in report.by_lang.items()},
        "by_recipe": {k: v.as_dict() for k, v in report.by_recipe.items()},
        "by_style": {k: v.as_dict() for k, v in report.by_style.items()},
        "confusion": report.confusion,
        "misrouted": [o.as_dict() for o in report.misrouted],
        "unrecognized": [o.as_dict() for o in report.unrecognized],
    }
    if include_matched:
        payload["matched"] = [o.as_dict() for o in report.outcomes if o.status == "matched"]
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="recipe_coverage.py",
        description="Measure gloxi.recipes coverage on a positive paraphrase TOML corpus.",
    )
    parser.add_argument(
        "--enable",
        action="store_true",
        help=f"Enable this tool (alternative to {ENV_FLAG}=1).",
    )
    parser.add_argument(
        "--corpus",
        type=Path,
        default=None,
        help="Path to the TOML corpus (default: gloxi/tests/data/recipe_coverage_cases.toml).",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=None,
        help="Repository root containing gloxi/src (default: parent of tools/).",
    )
    parser.add_argument(
        "--format",
        choices=("markdown", "json"),
        default="markdown",
        help="Output format (default: markdown).",
    )
    parser.add_argument(
        "--include-matched",
        action="store_true",
        help="Include matched cases in JSON output.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional path to write the rendered report (never follows symlinks).",
    )
    parser.add_argument(
        "--min-rate",
        type=float,
        default=0.0,
        help="Minimum overall hit rate percentage (0-100); exits 1 if below.",
    )
    parser.add_argument(
        "--max-misrouted",
        type=int,
        default=None,
        help="Maximum allowed misrouted phrases; exits 1 if exceeded.",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit 1 if any phrase is unrecognized or misrouted.",
    )
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    """CLI entry point. Exit codes: 0 ok, 1 threshold failed, 2 error or flag off."""
    out = sys.stdout if stdout is None else stdout
    err = sys.stderr if stderr is None else stderr

    parser = _build_parser()
    try:
        args = parser.parse_args(list(argv) if argv is not None else None)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 2
        return 0 if code == 0 else 2

    if not is_enabled(env, enable_flag=args.enable):
        print(
            f"recipe_coverage is disabled by default; set {ENV_FLAG}=1 or pass --enable.",
            file=err,
        )
        return 2

    if not (0.0 <= args.min_rate <= 100.0):
        print("--min-rate must be between 0 and 100.", file=err)
        return 2
    if args.max_misrouted is not None and args.max_misrouted < 0:
        print("--max-misrouted must be >= 0.", file=err)
        return 2

    repo_root = default_repo_root() if args.repo_root is None else args.repo_root
    corpus_path = default_corpus_path(repo_root) if args.corpus is None else args.corpus

    try:
        cases = load_cases(corpus_path)
        evaluator = RecipeEvaluator(repo_root=repo_root)
        outcomes = evaluator.evaluate_all(cases)
        report = summarize(outcomes)
        rendered = (
            render_json(report, include_matched=args.include_matched)
            if args.format == "json"
            else render_markdown(report)
        )
        if args.output is not None:
            _write_regular_file_text(args.output, rendered)
        else:
            out.write(rendered)
    except CorpusError as exc:
        print(f"Error: {exc}", file=err)
        return 2

    failures = check_thresholds(
        report,
        min_rate=args.min_rate,
        max_misrouted=args.max_misrouted,
        strict=args.strict,
    )
    if failures:
        for msg in failures:
            print(f"Threshold failed: {msg}", file=err)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
