#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline report: which ordinary questions that need no tool still get one picked.

Reads a TOML corpus of ordinary questions in uk, en and es (bench/general_question_cases.toml)
that a person asks a chat assistant and that need no function of this computer, and runs
each question through Gloxi's pure routers, with no model and no network:

  - gloxi.general_question.is_comparison  (chat.py sends a comparison of things in the
    world with its own short system prompt and NO functions, unless the question is
    about live data);
  - gloxi.live_data.kind                  (a comparison about weather, rates or news keeps
    the functions);
  - FileTools.programs                    (the program functions offered to the model for
    the message; default picker bm25 = gloxi.toolpick, and the older stems picker);
  - gloxi.recipes.which                   (a fixed-step recipe claims the message);
  - gloxi.own.calc.calculate_report and gloxi.own.when.needed (own calculation tools).

Every question starts from a fresh FileTools, as the first message of a conversation.
A question is a FALSE TOOL PICK when functions are not withheld by general_question and
either a program function outside the starting set is offered for it, or a recipe claims
it. The report lists every such question, by language, category and function.

The checker is imported from the repository's gloxi/src (or --gloxi-src). Nothing is
opened, sent or written except the report on standard output.

Opt-in flag (off by default): set VILNA_GENERAL_QUESTION_BENCH=1 or pass --enable.
Exit codes: 0 ok, 1 a threshold failed, 2 flag off, bad arguments, or invalid input.
"""

from __future__ import annotations

import argparse
import gettext
import importlib.util
import json
import os
import re
import stat
import sys
import tomllib
import types
import unicodedata
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TextIO

ENV_FLAG = "VILNA_GENERAL_QUESTION_BENCH"

MAX_FILE_BYTES = 4 * 1024 * 1024
MAX_CASES = 10_000
MAX_TEXT_CHARS = 2_000
MAX_ID_CHARS = 64

LANGUAGES = ("uk", "en", "es")
PICKERS = ("bm25", "stems")
REQUIRED_KEYS = frozenset({"id", "lang", "category", "text"})
OPTIONAL_KEYS = frozenset({"parallel"})
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_CATEGORY = re.compile(r"[a-z][a-z0-9_]{0,31}")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

DEFAULT_CORPUS = (
    Path(__file__).resolve().parent.parent / "bench" / "general_question_cases.toml"
)

_translation = gettext.NullTranslations()
_ = _translation.gettext

MESSAGES = {
    "flag_off": "The general-question benchmark is off. Set {flag}=1 or pass --enable.",
    "bad_corpus": "Cannot read the corpus: {reason}",
    "bad_repo": "Not a Vilna OS checkout: {path}",
    "threshold": "False tool picks: {count}, more than the allowed {limit}.",
}


class CorpusError(ValueError):
    """The corpus file is not a valid general-question corpus."""


@dataclass(frozen=True)
class Case:
    id: str
    lang: str
    category: str
    text: str
    parallel: str = ""


@dataclass
class Result:
    case: Case
    comparison: bool
    live: str | None
    withheld: bool
    offered: dict[str, list[str]] = field(default_factory=dict)
    entered: dict[str, list[str]] = field(default_factory=dict)
    recipe: str | None = None
    calc_done: bool = False
    when_needed: bool = False

    @property
    def false_pick(self) -> bool:
        """A tool is chosen although the question needs none, and functions are offered."""
        return not self.withheld and (
            bool(self.entered["bm25"]) or self.recipe is not None
        )

    @property
    def picker_moved(self) -> bool:
        return bool(self.entered["bm25"])


# ------------------------------------------------------------------ corpus


def read_corpus(path: Path) -> list[Case]:
    try:
        info = path.stat()
    except OSError as exc:
        raise CorpusError(f"{path}: {exc.strerror or exc}") from exc
    if not stat.S_ISREG(info.st_mode):
        raise CorpusError(f"{path}: not a regular file")
    if info.st_size > MAX_FILE_BYTES:
        raise CorpusError(f"{path}: larger than {MAX_FILE_BYTES} bytes")
    try:
        raw = path.read_bytes()
        data = tomllib.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise CorpusError(f"{path}: {exc}") from exc
    extra = set(data) - {"case"}
    if extra:
        raise CorpusError(f"{path}: unknown top-level keys: {', '.join(sorted(extra))}")
    rows = data.get("case")
    if not isinstance(rows, list) or not rows:
        raise CorpusError(f"{path}: no [[case]] entries")
    if len(rows) > MAX_CASES:
        raise CorpusError(f"{path}: more than {MAX_CASES} cases")
    cases: list[Case] = []
    seen: set[str] = set()
    for number, row in enumerate(rows, 1):
        where = f"{path}: case {number}"
        if not isinstance(row, dict):
            raise CorpusError(f"{where}: not a table")
        keys = set(row)
        missing = REQUIRED_KEYS - keys
        unknown = keys - REQUIRED_KEYS - OPTIONAL_KEYS
        if missing:
            raise CorpusError(f"{where}: missing {', '.join(sorted(missing))}")
        if unknown:
            raise CorpusError(f"{where}: unknown keys {', '.join(sorted(unknown))}")
        for key in keys:
            if not isinstance(row[key], str):
                raise CorpusError(f"{where}: {key} is not a string")
        cid, lang, category, text = row["id"], row["lang"], row["category"], row["text"]
        parallel = row.get("parallel", "")
        if not _ID.fullmatch(cid) or len(cid) > MAX_ID_CHARS:
            raise CorpusError(f"{where}: bad id {cid!r}")
        if cid in seen:
            raise CorpusError(f"{where}: duplicate id {cid}")
        seen.add(cid)
        if lang not in LANGUAGES:
            raise CorpusError(
                f"{where}: language {lang!r} is not one of {', '.join(LANGUAGES)}"
            )
        if not _CATEGORY.fullmatch(category):
            raise CorpusError(f"{where}: bad category {category!r}")
        if parallel and not _ID.fullmatch(parallel):
            raise CorpusError(f"{where}: bad parallel id {parallel!r}")
        if not text.strip():
            raise CorpusError(f"{where}: empty text")
        if len(text) > MAX_TEXT_CHARS:
            raise CorpusError(f"{where}: text longer than {MAX_TEXT_CHARS} characters")
        if _CONTROL.search(text):
            raise CorpusError(f"{where}: control character in text")
        if unicodedata.normalize("NFC", text) != text:
            raise CorpusError(f"{where}: text is not in NFC")
        cases.append(Case(cid, lang, category, text, parallel))
    return cases


# ------------------------------------------------------------------ routers


def default_repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


class Routers:
    """Gloxi's pure routers over the program list a system security layer would give."""

    def __init__(self, repo_root: Path, gloxi_src: Path | None = None) -> None:
        if not (repo_root / "gloxi" / "src" / "gloxi").is_dir():
            raise OSError(_(MESSAGES["bad_repo"]).format(path=repo_root))
        src = str((gloxi_src or repo_root / "gloxi" / "src").resolve())
        if src not in sys.path:
            sys.path.insert(0, src)
        # gloxi.recipes imports gloxi.llm for type annotations, which imports httpx.
        # Nothing here makes a network call; a stub lets the tool run on bare stdlib.
        if "httpx" not in sys.modules and importlib.util.find_spec("httpx") is None:
            sys.modules["httpx"] = types.ModuleType("httpx")
        from gloxi.bench import pick
        from gloxi.own import calc, when

        from gloxi import general_question, live_data, recipes
        from gloxi.tools import MAX_PROGRAM_FUNCTIONS, FileTools

        self._FileTools = FileTools
        self._general = general_question
        self._live = live_data
        self._recipes = recipes
        self._calc = calc
        self._when = when
        self._listed = pick.listed_programs(root=repo_root)
        self._max = MAX_PROGRAM_FUNCTIONS
        self.initial = {
            picker: [op.function for op in self._fresh(picker).programs(None)]
            for picker in PICKERS
        }
        self.operations = len(self._fresh("bm25")._programs)

    def _fresh(self, picker: str) -> Any:
        listed = self._listed

        class _Listing:
            def tools(self) -> list[dict[str, Any]]:
                return listed

        tools = self._FileTools(
            _Listing,
            (Path("/home/user/Documents"),),
            home=Path("/home/user"),
            picker=picker,
        )
        tools.offered()
        return tools

    def evaluate(self, case: Case) -> Result:
        text = case.text
        comparison = bool(self._general.is_comparison(text))
        live = self._live.kind(text)
        result = Result(
            case=case,
            comparison=comparison,
            live=live,
            withheld=comparison and not live,
        )
        for picker in PICKERS:
            offered = [op.function for op in self._fresh(picker).programs(text)]
            result.offered[picker] = offered
            start = set(self.initial[picker])
            result.entered[picker] = [name for name in offered if name not in start]
        recipe = self._recipes.which(self._fresh("bm25"), text)
        result.recipe = getattr(recipe, "name", None) if recipe is not None else None
        result.calc_done = self._calc.calculate_report(text).get("status") == "done"
        result.when_needed = bool(self._when.needed(text))
        return result


# ------------------------------------------------------------------ report


def _pct(part: int, total: int) -> str:
    return f"{(100.0 * part / total):.1f}%" if total else "-"


def summarise(results: Sequence[Result], routers: Routers) -> dict[str, Any]:
    def block(rows: Sequence[Result]) -> dict[str, Any]:
        return {
            "questions": len(rows),
            "false_tool_pick": sum(1 for r in rows if r.false_pick),
            "bm25_moved": sum(1 for r in rows if r.picker_moved),
            "stems_moved": sum(1 for r in rows if r.entered["stems"]),
            "withheld_by_general_question": sum(1 for r in rows if r.withheld),
            "comparison": sum(1 for r in rows if r.comparison),
            "recipe": sum(1 for r in rows if r.recipe),
        }

    by_function: dict[str, Counter[str]] = {lang: Counter() for lang in LANGUAGES}
    for r in results:
        if r.false_pick:
            for name in r.entered["bm25"]:
                by_function[r.case.lang][name] += 1
    functions: Counter[str] = Counter()
    for counter in by_function.values():
        functions.update(counter)
    categories = sorted({r.case.category for r in results})
    return {
        "operations": routers.operations,
        "initial_offered": routers.initial,
        "total": block(results),
        "by_language": {
            lang: block([r for r in results if r.case.lang == lang])
            for lang in LANGUAGES
        },
        "by_category": {
            cat: {
                lang: block(
                    [
                        r
                        for r in results
                        if r.case.category == cat and r.case.lang == lang
                    ]
                )
                for lang in LANGUAGES
            }
            for cat in categories
        },
        "functions": [
            {
                "function": name,
                "total": count,
                **{lang: by_function[lang][name] for lang in LANGUAGES},
            }
            for name, count in sorted(
                functions.items(), key=lambda item: (-item[1], item[0])
            )
        ],
        "comparison_category": {
            lang: {
                "questions": sum(
                    1
                    for r in results
                    if r.case.lang == lang and r.case.category == "comparison"
                ),
                "recognised": sum(
                    1
                    for r in results
                    if r.case.lang == lang
                    and r.case.category == "comparison"
                    and r.comparison
                ),
            }
            for lang in LANGUAGES
        },
        "comparisons_outside_category": [
            {"id": r.case.id, "text": r.case.text}
            for r in results
            if r.comparison and r.case.category != "comparison"
        ],
        "cases": [
            {
                "id": r.case.id,
                "lang": r.case.lang,
                "category": r.case.category,
                "parallel": r.case.parallel,
                "text": r.case.text,
                "comparison": r.comparison,
                "live": r.live,
                "withheld": r.withheld,
                "entered_bm25": r.entered["bm25"],
                "entered_stems": r.entered["stems"],
                "recipe": r.recipe,
                "calc_done": r.calc_done,
                "when_needed": r.when_needed,
                "false_tool_pick": r.false_pick,
            }
            for r in results
        ],
    }


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def markdown(data: dict[str, Any]) -> str:
    out: list[str] = []
    total = data["total"]
    out.append("# General questions that need no tool: where a tool is still picked")
    out.append("")
    out.append(
        f"Program operations in the list: {data['operations']}. "
        f"Starting set (bm25): {', '.join(data['initial_offered']['bm25'])}."
    )
    out.append("")
    out.append(
        "A false tool pick: functions are not withheld by general_question, and the bm25 "
        "picker offers a program function outside the starting set, or a recipe claims the "
        "question."
    )
    out.append("")
    out.append("## Summary")
    out.append("")
    out.append(
        "| language | questions | false tool pick | bm25 moved | stems moved | "
        "withheld by general_question | recipe |"
    )
    out.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: |")
    for lang in LANGUAGES:
        b = data["by_language"][lang]
        out.append(
            f"| {lang} | {b['questions']} | {b['false_tool_pick']} "
            f"({_pct(b['false_tool_pick'], b['questions'])}) | {b['bm25_moved']} | "
            f"{b['stems_moved']} | {b['withheld_by_general_question']} | {b['recipe']} |"
        )
    out.append(
        f"| all | {total['questions']} | {total['false_tool_pick']} "
        f"({_pct(total['false_tool_pick'], total['questions'])}) | {total['bm25_moved']} | "
        f"{total['stems_moved']} | {total['withheld_by_general_question']} | {total['recipe']} |"
    )
    out.append("")
    out.append("## By category (false tool picks / questions)")
    out.append("")
    out.append("| category | uk | en | es |")
    out.append("| --- | ---: | ---: | ---: |")
    for cat, langs in data["by_category"].items():
        cells = [
            f"{langs[lang]['false_tool_pick']}/{langs[lang]['questions']}"
            for lang in LANGUAGES
        ]
        out.append(f"| {cat} | " + " | ".join(cells) + " |")
    out.append("")
    out.append("## Functions brought in by false tool picks (bm25)")
    out.append("")
    out.append("| function | all | uk | en | es |")
    out.append("| --- | ---: | ---: | ---: | ---: |")
    for row in data["functions"]:
        out.append(
            f"| {row['function']} | {row['total']} | {row['uk']} | {row['en']} | {row['es']} |"
        )
    out.append("")
    out.append("## general_question on the comparison questions")
    out.append("")
    out.append("| language | comparison questions | recognised |")
    out.append("| --- | ---: | ---: |")
    for lang in LANGUAGES:
        c = data["comparison_category"][lang]
        out.append(f"| {lang} | {c['questions']} | {c['recognised']} |")
    out.append("")
    out.append(
        "Comparisons outside the comparison category that general_question recognises:"
    )
    out.append("")
    if data["comparisons_outside_category"]:
        for row in data["comparisons_outside_category"]:
            out.append(f"- {row['id']}: {_cell(row['text'])}")
    else:
        out.append("- none")
    out.append("")
    out.append("## Every question where a tool is picked or the set moves")
    out.append("")
    out.append(
        "| id | category | question | false pick | entered (bm25) | entered (stems) | "
        "comparison | recipe |"
    )
    out.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for row in data["cases"]:
        if not (
            row["entered_bm25"]
            or row["entered_stems"]
            or row["recipe"]
            or row["comparison"]
        ):
            continue
        out.append(
            f"| {row['id']} | {row['category']} | {_cell(row['text'])} | "
            f"{'yes' if row['false_tool_pick'] else 'no'} | "
            f"{', '.join(row['entered_bm25']) or '-'} | {', '.join(row['entered_stems']) or '-'} | "
            f"{'yes' if row['comparison'] else 'no'} | {row['recipe'] or '-'} |"
        )
    out.append("")
    return "\n".join(out)


# ------------------------------------------------------------------ CLI


class _Parser(argparse.ArgumentParser):
    def error(
        self, message: str
    ) -> Any:  # argparse exits with 2 already; keep it explicit
        self.print_usage(sys.stderr)
        print(f"{self.prog}: error: {message}", file=sys.stderr)
        raise SystemExit(2)


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(
        description="Report where ordinary questions still get a tool picked."
    )
    parser.add_argument(
        "--enable", action="store_true", help=f"run even if {ENV_FLAG} is not 1"
    )
    parser.add_argument(
        "--corpus", type=Path, default=DEFAULT_CORPUS, help="corpus TOML file"
    )
    parser.add_argument("--repo-root", type=Path, default=default_repo_root())
    parser.add_argument("--gloxi-src", type=Path, default=None)
    parser.add_argument(
        "--lang", choices=LANGUAGES, default=None, help="only this language"
    )
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    parser.add_argument(
        "--validate-only", action="store_true", help="check the corpus and stop"
    )
    parser.add_argument(
        "--max-false-picks",
        type=int,
        default=None,
        help="exit 1 if more questions are false tool picks",
    )
    return parser


def main(argv: Sequence[str] | None = None, *, stdout: TextIO | None = None) -> int:
    stdout = stdout or sys.stdout
    args = build_parser().parse_args(argv)
    if not args.enable and os.environ.get(ENV_FLAG) != "1":
        print(_(MESSAGES["flag_off"]).format(flag=ENV_FLAG), file=sys.stderr)
        return 2
    if args.max_false_picks is not None and args.max_false_picks < 0:
        print("--max-false-picks must be 0 or more", file=sys.stderr)
        return 2
    try:
        cases = read_corpus(args.corpus)
    except CorpusError as exc:
        print(_(MESSAGES["bad_corpus"]).format(reason=exc), file=sys.stderr)
        return 2
    if args.lang:
        cases = [case for case in cases if case.lang == args.lang]
    if args.validate_only:
        counts = Counter(case.lang for case in cases)
        print(
            f"{len(cases)} cases: "
            + ", ".join(f"{lang} {counts[lang]}" for lang in LANGUAGES),
            file=stdout,
        )
        return 0
    if not cases:
        print(
            _(MESSAGES["bad_corpus"]).format(reason="no cases for this language"),
            file=sys.stderr,
        )
        return 2
    try:
        routers = Routers(args.repo_root.resolve(), args.gloxi_src)
    except (OSError, ImportError) as exc:
        print(_(MESSAGES["bad_repo"]).format(path=exc), file=sys.stderr)
        return 2
    results = [routers.evaluate(case) for case in cases]
    data = summarise(results, routers)
    if args.format == "json":
        print(json.dumps(data, ensure_ascii=False, indent=2), file=stdout)
    else:
        print(markdown(data), file=stdout, end="")
    limit = args.max_false_picks
    if limit is not None and data["total"]["false_tool_pick"] > limit:
        print(
            _(MESSAGES["threshold"]).format(
                count=data["total"]["false_tool_pick"], limit=limit
            ),
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
