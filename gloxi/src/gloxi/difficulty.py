# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether a message is probably too hard for the local model.

This module only *suggests* asking a cloud model. It never sends a
message anywhere: the router still waits for the person to choose
(``/cloud``, mode = cloud, or a button that does the same). The
suggestion is off until the project turns it on
(``DEFAULT_ENABLED`` / ``[difficulty] enabled``), and it is never
offered when the cloud itself is off (``cloud_allowed = false``).

The signs are heuristics without a model: length, several separate
requests, code, a long text to translate or summarise, words such as
"analyse", "compare", "write an essay", "plan for…" in Gloxi's 15
languages, and the size of embedded text.
"""

from __future__ import annotations

import argparse
import re
import sys
import tomllib
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Literal

Verdict = Literal["local", "suggest_cloud"]
Suggestion = Literal["suggest_cloud"]
Kind = Literal["simple", "complex"]

# Off until the project decides. Wiring in the router must keep this default.
DEFAULT_ENABLED = False
DEFAULT_LONG_CHARS = 1500
ATTACHED_CHARS = 400
CODE_CHARS = 300
MIN_CODE_LINES = 8
MIN_REQUESTS = 3
# Analyse/compare need a bit of substance so "compare 3 and 5" stays local.
COMPLEX_MIN_CHARS = 100
# Stems and fences are read only from the start of a huge paste.
MAX_SCAN_CHARS = 32_000

LANGUAGES = (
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

# English gettext keys: wrap with _() when the interface shows them.
REASON_CLOUD_OFF = "cloud is off"
REASON_SIMPLE = "simple message"
REASON_LONG = "message is long"
REASON_MANY_REQUESTS = "several separate requests"
REASON_CODE = "contains code"
REASON_LONG_TRANSLATE = "long text to translate or summarise"
REASON_COMPLEX_TASK = "asks to analyse, compare, write an essay or a plan"

REASONS = (
    REASON_CLOUD_OFF,
    REASON_SIMPLE,
    REASON_LONG,
    REASON_MANY_REQUESTS,
    REASON_CODE,
    REASON_LONG_TRANSLATE,
    REASON_COMPLEX_TASK,
)

_FENCE = re.compile(r"```.*?```", re.DOTALL)
_QUOTE = re.compile(
    r"«([^»]{20,})»"
    r'|"([^"]{20,})"'
    r"|“([^”]{20,})”"
    r"|„([^”]{20,})”"
)
_AFTER_COLON = re.compile(r":[ \t]*\n(?:[ \t]*\n)?(.{400,})", re.DOTALL)
_NUMBERED = re.compile(r"(?:(?<=^)|(?<=[\s;]))\d+[\.\)\:]\s+\S")
_CODE_LINE = re.compile(
    r"(?m)^\s{0,4}(?:def |class |function |import |from |#include |package |"
    r"fn |let |const |var |public |private |if\s*\(|for\s*\(|while\s*\()"
)
_WORD = re.compile(r"\w+", re.UNICODE)


@dataclass(frozen=True)
class Assessment:
    """A local-only hint: ``verdict`` is never an instruction to send data."""

    verdict: Verdict
    reason: str

    @property
    def suggestion(self) -> Suggestion | None:
        return "suggest_cloud" if self.verdict == "suggest_cloud" else None


@dataclass(frozen=True)
class Case:
    id: str
    lang: str
    expect: Verdict
    kind: Kind
    text: str


@dataclass(frozen=True)
class Report:
    total: int
    correct: int
    simple: int
    false_cloud_on_simple: int
    by_lang: Mapping[str, tuple[int, int]]
    missed: tuple[tuple[str, Verdict, Verdict, str], ...]

    @property
    def accuracy(self) -> float:
        return self.correct / self.total if self.total else 1.0

    @property
    def false_cloud_rate(self) -> float:
        return self.false_cloud_on_simple / self.simple if self.simple else 0.0


def assess(
    text: str,
    *,
    cloud_allowed: bool,
    long_message_chars: int = DEFAULT_LONG_CHARS,
) -> Assessment:
    """Classify ``text`` without calling a model or any network.

    When the cloud is off, the verdict is always ``local`` and no reason
    about difficulty is returned, so the interface can hide the button.
    """
    if not isinstance(text, str):
        raise TypeError("text must be a string")
    if long_message_chars < 1:
        raise ValueError("long_message_chars must be at least 1")
    if not cloud_allowed:
        return Assessment("local", REASON_CLOUD_OFF)
    return _signs(text, long_message_chars=long_message_chars)


def suggestion_for(
    text: str,
    *,
    cloud_allowed: bool,
    enabled: bool = DEFAULT_ENABLED,
    target: Literal["local", "cloud"] = "local",
    long_message_chars: int = DEFAULT_LONG_CHARS,
) -> Assessment | None:
    """What the router may put on ``Route.suggestion``.

    ``None`` means no button: the feature is off, the cloud is off, the
    message already goes to the cloud, or the local model should be enough.
    Nothing is sent.
    """
    if not enabled or not cloud_allowed or target != "local":
        return None
    found = assess(text, cloud_allowed=True, long_message_chars=long_message_chars)
    return found if found.verdict == "suggest_cloud" else None


def load_cases(path: Path | None = None) -> list[Case]:
    """The 150 labelled messages in ``bench/difficulty_cases.toml``."""
    path = path or (Path(__file__).resolve().parent / "bench" / "difficulty_cases.toml")
    try:
        raw = path.read_text(encoding="utf-8")
        data = tomllib.loads(raw)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"cannot read difficulty cases {path}: {exc}") from exc
    rows = data.get("case")
    if not isinstance(rows, list):
        raise ValueError(f"{path} has no [[case]] list")
    cases = [_case(row, path, n) for n, row in enumerate(rows, 1)]
    ids = [c.id for c in cases]
    if len(ids) != len(set(ids)):
        raise ValueError(f"{path} has duplicate case ids")
    return cases


def evaluate_cases(
    cases: Sequence[Case] | None = None,
    *,
    long_message_chars: int = DEFAULT_LONG_CHARS,
) -> Report:
    """Accuracy of the heuristic, with the cloud treated as allowed.

    The cloud-off switch is measured separately: this report is about
    whether the signs themselves match the labels.
    """
    cases = list(cases if cases is not None else load_cases())
    correct = 0
    simple = 0
    false_cloud = 0
    by_lang: dict[str, list[int]] = {}
    missed: list[tuple[str, Verdict, Verdict, str]] = []
    for case in cases:
        got = assess(case.text, cloud_allowed=True, long_message_chars=long_message_chars)
        ok = got.verdict == case.expect
        bucket = by_lang.setdefault(case.lang, [0, 0])
        bucket[1] += 1
        if ok:
            correct += 1
            bucket[0] += 1
        else:
            missed.append((case.id, case.expect, got.verdict, got.reason))
        if case.kind == "simple":
            simple += 1
            if got.verdict == "suggest_cloud":
                false_cloud += 1
    return Report(
        total=len(cases),
        correct=correct,
        simple=simple,
        false_cloud_on_simple=false_cloud,
        by_lang={lang: (n[0], n[1]) for lang, n in by_lang.items()},
        missed=tuple(missed),
    )


def format_report(report: Report) -> str:
    """A short accuracy report for the command line."""
    lines = [
        f"cases: {report.total}",
        f"accuracy: {report.correct}/{report.total} ({100 * report.accuracy:.1f}%)",
        f"false suggest_cloud on simple: {report.false_cloud_on_simple}/"
        f"{report.simple} ({100 * report.false_cloud_rate:.1f}%)",
    ]
    for lang in LANGUAGES:
        if lang in report.by_lang:
            ok, total = report.by_lang[lang]
            lines.append(f"  {lang}: {ok}/{total}")
    if report.missed:
        lines.append("missed:")
        for case_id, expect, got, reason in report.missed:
            lines.append(f"  {case_id}: expected {expect}, got {got} ({reason})")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """``python -m gloxi.difficulty``: report on the labelled cases, or one text."""
    parser = argparse.ArgumentParser(
        prog="python -m gloxi.difficulty",
        description=(
            "Measure the local-or-suggest-cloud heuristic. "
            "This command never sends a message to a cloud."
        ),
    )
    parser.add_argument("--cases", type=Path, help="labelled TOML (default: the built-in set)")
    parser.add_argument(
        "--assess",
        metavar="TEXT",
        help="classify one message and print the verdict (nothing is sent)",
    )
    parser.add_argument(
        "--cloud-allowed",
        action="store_true",
        help="with --assess: pretend the person has turned the cloud on",
    )
    parser.add_argument(
        "--long-message-chars",
        type=int,
        default=DEFAULT_LONG_CHARS,
        help="length threshold (default: %(default)s)",
    )
    args = parser.parse_args(argv)
    if args.long_message_chars < 1:
        print("long-message-chars must be at least 1", file=sys.stderr)
        return 2
    if args.assess is not None:
        found = assess(
            args.assess,
            cloud_allowed=args.cloud_allowed,
            long_message_chars=args.long_message_chars,
        )
        print(f"{found.verdict}\t{found.reason}")
        return 0
    try:
        cases = load_cases(args.cases) if args.cases else load_cases()
        report = evaluate_cases(cases, long_message_chars=args.long_message_chars)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(format_report(report))
    return 0 if report.correct == report.total else 1


def _signs(text: str, *, long_message_chars: int) -> Assessment:
    scan = text if len(text) <= MAX_SCAN_CHARS else text[:MAX_SCAN_CHARS]
    words = _folded_words(scan)
    stems = _stems()
    if _long_translate_or_summary(scan, words, stems):
        return Assessment("suggest_cloud", REASON_LONG_TRANSLATE)
    if _has_code(scan):
        return Assessment("suggest_cloud", REASON_CODE)
    if _complex_task(scan, words, stems):
        return Assessment("suggest_cloud", REASON_COMPLEX_TASK)
    if _request_count(scan) >= MIN_REQUESTS:
        return Assessment("suggest_cloud", REASON_MANY_REQUESTS)
    if len(text) > long_message_chars:
        return Assessment("suggest_cloud", REASON_LONG)
    return Assessment("local", REASON_SIMPLE)


def _long_translate_or_summary(
    text: str, words: Sequence[str], stems: Mapping[str, tuple[str, ...]]
) -> bool:
    verbs = stems.get("translate", ()) + stems.get("summarize", ())
    split_de = "zusammen" in words and any(w.startswith("fass") for w in words)
    if not _has_any(words, verbs) and not split_de:
        return False
    if _attached_chars(text) >= ATTACHED_CHARS:
        return True
    if _has_any(words, verbs) and _rest_after_stem(text, verbs) >= ATTACHED_CHARS:
        return True
    # "Fasse … zusammen:" — the long text may follow "zusammen".
    return split_de and _rest_after_stem(text, ("zusammen$",)) >= ATTACHED_CHARS


def _complex_task(text: str, words: Sequence[str], stems: Mapping[str, tuple[str, ...]]) -> bool:
    folded = _fold(text if len(text) <= MAX_SCAN_CHARS else text[:MAX_SCAN_CHARS])
    phrases = stems.get("essay_phrases", ()) + stems.get("plan_phrases", ())
    if any(_has_phrase(folded, phrase) for phrase in phrases):
        return True
    if _has_any(words, stems.get("essay", ())):
        return True
    if _has_any(words, stems.get("analyze", ()) + stems.get("compare", ())):
        return len(text) >= COMPLEX_MIN_CHARS
    return False


def _has_code(text: str) -> bool:
    fenced = 0
    for block in _FENCE.findall(text):
        fenced += len(block)
    if fenced >= CODE_CHARS:
        return True
    lines = _CODE_LINE.findall(text)
    return len(lines) >= MIN_CODE_LINES


def _request_count(text: str) -> int:
    # Numbered steps (1. 2. 3. or 1) 2) 3)), including several on one line.
    return len(_NUMBERED.findall(text))


def _attached_chars(text: str) -> int:
    total = 0
    for block in _FENCE.findall(text):
        total += len(block)
    for match in _QUOTE.finditer(text):
        total += len(next(g for g in match.groups() if g is not None))
    for match in _AFTER_COLON.finditer(text):
        total += len(match.group(1))
    return total


def _rest_after_stem(text: str, stems: Sequence[str]) -> int:
    folded = _fold(text)
    for match in _WORD.finditer(folded):
        if _has_stem(match.group(0), stems):
            return len(folded[match.end() :].strip())
    return 0


def _has_phrase(folded: str, phrase: str) -> bool:
    parts = [p for p in phrase.split() if p]
    if not parts:
        return False
    gap = r"(?:\W+\w+){0,2}\W+"
    pattern = r"(?<!\w)" + gap.join(re.escape(p) for p in parts) + r"(?!\w)"
    return re.search(pattern, folded) is not None


def _has_any(words: Sequence[str], stems: Sequence[str]) -> bool:
    return any(_has_stem(word, stems) for word in words)


def _has_stem(word: str, stems: Sequence[str]) -> bool:
    for stem in stems:
        if stem.endswith("$"):
            if word == stem[:-1]:
                return True
        elif word.startswith(stem):
            return True
    return False


def _fold(text: str) -> str:
    """Lower case without accents, same rule as ``program_words.toml``."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _folded_words(text: str) -> list[str]:
    return _WORD.findall(_fold(text))


def _case(row: object, path: Path, number: int) -> Case:
    if not isinstance(row, dict):
        raise ValueError(f"{path}: case {number} must be a table")
    ident = row.get("id")
    lang = row.get("lang")
    expect = row.get("expect")
    kind = row.get("kind")
    text = row.get("text")
    if not isinstance(ident, str) or not ident:
        raise ValueError(f"{path}: case {number} needs an id")
    if lang not in LANGUAGES:
        raise ValueError(f"{path}: {ident} has unknown lang {lang!r}")
    if expect not in ("local", "suggest_cloud"):
        raise ValueError(f"{path}: {ident} has unknown expect {expect!r}")
    if kind not in ("simple", "complex"):
        raise ValueError(f"{path}: {ident} has unknown kind {kind!r}")
    if (kind == "simple") != (expect == "local"):
        raise ValueError(f"{path}: {ident} kind {kind!r} does not match expect {expect!r}")
    if not isinstance(text, str) or not text.strip():
        raise ValueError(f"{path}: {ident} needs a text")
    return Case(id=ident, lang=lang, expect=expect, kind=kind, text=text)


@cache
def _stems() -> dict[str, tuple[str, ...]]:
    path = Path(__file__).resolve().parent / "data" / "difficulty_words.toml"
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return {}
    out: dict[str, tuple[str, ...]] = {}
    for key, value in data.items():
        if key.startswith("_") or not isinstance(value, list):
            continue
        out[key] = tuple(dict.fromkeys(_fold(w) for w in value if isinstance(w, str) and w))
    return out


if __name__ == "__main__":
    raise SystemExit(main())
