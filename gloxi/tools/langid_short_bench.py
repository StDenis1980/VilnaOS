#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Short-phrase accuracy and confusion matrix for gloxi.langid and gloxi.lang_hint (D208).

    GLOXI_LANGID_SHORT_BENCH=1 python3 gloxi/tools/langid_short_bench.py
    GLOXI_LANGID_SHORT_BENCH=1 python3 gloxi/tools/langid_short_bench.py --mode langid_raw
    GLOXI_LANGID_SHORT_BENCH=1 python3 gloxi/tools/langid_short_bench.py --json -
    GLOXI_LANGID_SHORT_BENCH=1 python3 gloxi/tools/langid_short_bench.py --min-accuracy 0.80

Off by default behind GLOXI_LANGID_SHORT_BENCH (or --enable).
Exit codes:
    0 - completed and all requested thresholds met (or disabled by default flag)
    1 - overall accuracy below --min-accuracy
    2 - invalid arguments, missing/oversized/malformed dataset, or schema error

Python 3.11+ standard library and the gloxi package only; no network.
"""

from __future__ import annotations

import argparse
import json
import os
import stat
import sys
import tomllib
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

GLOXI_ROOT = Path(__file__).resolve().parents[1]
if str(GLOXI_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(GLOXI_ROOT / "src"))

from gloxi import lang_hint, langid  # noqa: E402

FLAG_ENV = "GLOXI_LANGID_SHORT_BENCH"

EXIT_OK = 0
EXIT_FAIL = 1
EXIT_ERROR = 2

MAX_FILE_BYTES = 1_048_576  # 1 MiB
MAX_CASES = 10_000
MAX_TEXT_CHARS = 4_000

DEFAULT_DATASET = GLOXI_ROOT / "tests" / "data" / "langid_short_phrases.toml"

TARGET_LANGUAGES: tuple[str, ...] = ("uk", "ru", "es", "ca", "gl", "pt")
CATEGORIES: tuple[str, ...] = (
    "greeting_reply",
    "command",
    "question",
    "neighbour_trap",
    "mixed_code",
)
MODES: tuple[str, ...] = (
    "langid_raw",
    "langid_ui",
    "langid_prev",
    "langid_guess",
    "lang_hint_ui",
    "lang_hint_neutral",
)
KNOWN_FIELDS = frozenset({"lang", "category", "text"})


class DatasetError(ValueError):
    """Invalid, unreadable, oversized, or malformed dataset."""


@dataclass(frozen=True)
class Phrase:
    """One short phrase from the dataset."""

    lang: str
    category: str
    text: str


@dataclass(frozen=True)
class EvalRecord:
    """Evaluation of a single phrase in one mode."""

    lang: str
    category: str
    text: str
    expected: str
    predicted: str
    correct: bool
    source: str = ""


@dataclass(frozen=True)
class ModeReport:
    """Aggregated accuracy and confusion matrix for one evaluation mode."""

    mode: str
    records: tuple[EvalRecord, ...]
    per_language: dict[str, tuple[int, int]]
    per_category: dict[str, tuple[int, int]]
    confusion: dict[str, dict[str, int]]
    columns: tuple[str, ...]

    @property
    def total(self) -> int:
        return len(self.records)

    @property
    def right(self) -> int:
        return sum(1 for r in self.records if r.correct)

    @property
    def accuracy(self) -> float:
        return self.right / self.total if self.total else 0.0

    def language_accuracy(self, lang: str) -> float:
        hits, count = self.per_language.get(lang, (0, 0))
        return hits / count if count else 0.0


def enabled(env: Mapping[str, str] | None = None) -> bool:
    """Whether the CLI is enabled via GLOXI_LANGID_SHORT_BENCH (off by default)."""
    source = os.environ if env is None else env
    raw = source.get(FLAG_ENV, "")
    return raw.strip().lower() in ("1", "true", "yes", "on")


def load_dataset(path: Path) -> tuple[Phrase, ...]:
    """Load and validate a short-phrases TOML file within strict size limits."""
    try:
        st = path.stat()
    except OSError as exc:
        raise DatasetError(f"cannot stat dataset {path}: {exc}") from exc
    if not stat.S_ISREG(st.st_mode):
        raise DatasetError(f"dataset is not a regular file: {path}")
    if st.st_size > MAX_FILE_BYTES:
        raise DatasetError(
            f"dataset exceeds MAX_FILE_BYTES ({st.st_size} > {MAX_FILE_BYTES}): {path}"
        )
    try:
        raw_bytes = path.read_bytes()
    except OSError as exc:
        raise DatasetError(f"cannot read dataset {path}: {exc}") from exc
    if len(raw_bytes) > MAX_FILE_BYTES:
        raise DatasetError(
            f"dataset exceeds MAX_FILE_BYTES ({len(raw_bytes)} > {MAX_FILE_BYTES}): {path}"
        )
    try:
        data = tomllib.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise DatasetError(f"malformed TOML in {path}: {exc}") from exc

    entries = data.get("phrase")
    if not isinstance(entries, list) or not entries:
        raise DatasetError("dataset must contain a non-empty [[phrase]] array")
    if len(entries) > MAX_CASES:
        raise DatasetError(f"dataset exceeds MAX_CASES ({len(entries)} > {MAX_CASES})")

    phrases: list[Phrase] = []
    for idx, entry in enumerate(entries, start=1):
        if not isinstance(entry, dict):
            raise DatasetError(f"phrase #{idx} is not a table")
        unknown = set(entry) - KNOWN_FIELDS
        if unknown:
            raise DatasetError(f"phrase #{idx} has unknown fields: {sorted(unknown)}")
        lang = entry.get("lang")
        category = entry.get("category")
        text = entry.get("text")
        if not isinstance(lang, str) or lang not in TARGET_LANGUAGES:
            raise DatasetError(f"phrase #{idx} has unsupported lang: {lang!r}")
        if not isinstance(category, str) or category not in CATEGORIES:
            raise DatasetError(f"phrase #{idx} has unsupported category: {category!r}")
        if not isinstance(text, str) or not text.strip():
            raise DatasetError(f"phrase #{idx} has empty or non-string text")
        if len(text) > MAX_TEXT_CHARS:
            raise DatasetError(
                f"phrase #{idx} exceeds MAX_TEXT_CHARS ({len(text)} > {MAX_TEXT_CHARS})"
            )
        phrases.append(Phrase(lang=lang, category=category, text=text))
    return tuple(phrases)


def _eval_one(phrase: Phrase, mode: str) -> EvalRecord:
    if mode == "langid_raw":
        det = langid.details(phrase.text)
        if det.source == "russian":
            predicted = "ru"
        elif det.source == "none":
            predicted = "none"
        else:
            predicted = det.lang
        expected = phrase.lang
        return EvalRecord(
            lang=phrase.lang,
            category=phrase.category,
            text=phrase.text,
            expected=expected,
            predicted=predicted,
            correct=predicted == expected,
            source=det.source,
        )

    if mode == "langid_ui":
        ui = "es" if phrase.lang == "ru" else phrase.lang
        det = langid.details(phrase.text, ui_lang=ui)
        if phrase.lang == "ru":
            predicted = "ru" if (det.source == "russian" and det.lang == "es") else det.lang
        elif det.source == "russian":
            predicted = "ru"
        else:
            predicted = det.lang
        expected = phrase.lang
        return EvalRecord(
            lang=phrase.lang,
            category=phrase.category,
            text=phrase.text,
            expected=expected,
            predicted=predicted,
            correct=predicted == expected,
            source=det.source,
        )

    if mode == "langid_prev":
        prev = "es" if phrase.lang == "ru" else phrase.lang
        ui = "es" if phrase.lang == "ru" else None
        det = langid.details(phrase.text, previous=prev, ui_lang=ui)
        if phrase.lang == "ru":
            predicted = "ru" if (det.source == "russian" and det.lang == "es") else det.lang
        elif det.source == "russian":
            predicted = "ru"
        else:
            predicted = det.lang
        expected = phrase.lang
        return EvalRecord(
            lang=phrase.lang,
            category=phrase.category,
            text=phrase.text,
            expected=expected,
            predicted=predicted,
            correct=predicted == expected,
            source=det.source,
        )

    if mode == "langid_guess":
        guessed = langid.guess(phrase.text)
        predicted = guessed if guessed is not None else "none"
        expected = phrase.lang
        return EvalRecord(
            lang=phrase.lang,
            category=phrase.category,
            text=phrase.text,
            expected=expected,
            predicted=predicted,
            correct=predicted == expected,
            source="guess",
        )

    if mode == "lang_hint_ui":
        ui = "es" if phrase.lang == "ru" else phrase.lang
        guessed = langid.guess(lang_hint.prose(phrase.text))
        chosen = lang_hint.choose(guessed, ui)
        predicted = chosen if chosen is not None else "none"
        expected = "es" if phrase.lang == "ru" else phrase.lang
        return EvalRecord(
            lang=phrase.lang,
            category=phrase.category,
            text=phrase.text,
            expected=expected,
            predicted=predicted,
            correct=predicted == expected,
            source="lang_hint",
        )

    if mode == "lang_hint_neutral":
        guessed = langid.guess(lang_hint.prose(phrase.text))
        chosen = lang_hint.choose(guessed, "en")
        predicted = chosen if chosen is not None else "none"
        expected = "en" if phrase.lang == "ru" else phrase.lang
        return EvalRecord(
            lang=phrase.lang,
            category=phrase.category,
            text=phrase.text,
            expected=expected,
            predicted=predicted,
            correct=predicted == expected,
            source="lang_hint",
        )

    raise ValueError(f"unsupported mode: {mode!r}")


def evaluate(phrases: Sequence[Phrase], mode: str) -> ModeReport:
    """Evaluate all phrases in a given mode and build the confusion matrix."""
    if mode not in MODES:
        raise ValueError(f"unsupported mode: {mode!r}")
    records = tuple(_eval_one(p, mode) for p in phrases)

    per_lang_hits: Counter[str] = Counter()
    per_lang_total: Counter[str] = Counter()
    per_cat_hits: Counter[str] = Counter()
    per_cat_total: Counter[str] = Counter()
    matrix: dict[str, Counter[str]] = {lang: Counter() for lang in TARGET_LANGUAGES}
    seen_preds: set[str] = set()

    for rec in records:
        per_lang_total[rec.lang] += 1
        per_cat_total[rec.category] += 1
        if rec.correct:
            per_lang_hits[rec.lang] += 1
            per_cat_hits[rec.category] += 1
        matrix[rec.lang][rec.predicted] += 1
        seen_preds.add(rec.predicted)

    extra_cols = sorted(c for c in seen_preds if c not in TARGET_LANGUAGES and c != "none")
    columns = tuple(
        [lang for lang in TARGET_LANGUAGES if lang in seen_preds or lang in per_lang_total]
        + extra_cols
        + (["none"] if "none" in seen_preds else [])
    )

    per_language = {
        lang: (per_lang_hits[lang], per_lang_total[lang])
        for lang in TARGET_LANGUAGES
        if per_lang_total[lang]
    }
    per_category = {
        cat: (per_cat_hits[cat], per_cat_total[cat]) for cat in CATEGORIES if per_cat_total[cat]
    }
    confusion = {
        lang: {col: matrix[lang][col] for col in columns}
        for lang in TARGET_LANGUAGES
        if per_lang_total[lang]
    }
    return ModeReport(
        mode=mode,
        records=records,
        per_language=per_language,
        per_category=per_category,
        confusion=confusion,
        columns=columns,
    )


def format_report_markdown(report: ModeReport) -> str:
    """Render one ModeReport as a Markdown summary with confusion table."""
    lines = [
        f"### Mode: {report.mode}",
        f"Overall accuracy: {report.right}/{report.total} ({report.accuracy * 100:.1f}%)",
        "",
        "| Language | Correct | Total | Accuracy |",
        "| --- | ---: | ---: | ---: |",
    ]
    for lang, (hits, count) in report.per_language.items():
        pct = (hits / count * 100.0) if count else 0.0
        lines.append(f"| {lang} | {hits} | {count} | {pct:.1f}% |")

    lines.extend(
        [
            "",
            "| Category | Correct | Total | Accuracy |",
            "| --- | ---: | ---: | ---: |",
        ]
    )
    for cat, (hits, count) in report.per_category.items():
        pct = (hits / count * 100.0) if count else 0.0
        lines.append(f"| {cat} | {hits} | {count} | {pct:.1f}% |")

    header = "| Actual \\ Predicted | " + " | ".join(report.columns) + " |"
    sep = "| --- | " + " | ".join("---:" for _ in report.columns) + " |"
    lines.extend(["", header, sep])
    for lang, row in report.confusion.items():
        cells = " | ".join(str(row[col]) for col in report.columns)
        lines.append(f"| {lang} | {cells} |")
    return "\n".join(lines)


def report_to_dict(report: ModeReport) -> dict[str, object]:
    """Convert ModeReport to a JSON-serializable dictionary."""
    return {
        "mode": report.mode,
        "right": report.right,
        "total": report.total,
        "accuracy": round(report.accuracy, 4),
        "per_language": {
            lang: {
                "right": hits,
                "total": count,
                "accuracy": round(hits / count, 4) if count else 0.0,
            }
            for lang, (hits, count) in report.per_language.items()
        },
        "per_category": {
            cat: {
                "right": hits,
                "total": count,
                "accuracy": round(hits / count, 4) if count else 0.0,
            }
            for cat, (hits, count) in report.per_category.items()
        },
        "columns": list(report.columns),
        "confusion": report.confusion,
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="langid_short_bench.py",
        description="Short-phrase accuracy and confusion matrix for langid and lang_hint.",
    )
    parser.add_argument(
        "--dataset",
        type=Path,
        default=DEFAULT_DATASET,
        help="Path to the short-phrases TOML dataset.",
    )
    parser.add_argument(
        "--mode",
        choices=("all", *MODES),
        default="all",
        help="Evaluation mode to run (default: all).",
    )
    parser.add_argument(
        "--min-accuracy",
        type=float,
        default=None,
        help="Minimum required overall accuracy in [0.0, 1.0]; exits 1 if below.",
    )
    parser.add_argument(
        "--json",
        dest="json_out",
        type=str,
        default=None,
        help="Write JSON report to a file path, or '-' for stdout.",
    )
    parser.add_argument(
        "--enable",
        action="store_true",
        help=f"Run even when {FLAG_ENV} is not set in the environment.",
    )
    return parser


def main(argv: Sequence[str] | None = None, *, env: Mapping[str, str] | None = None) -> int:
    """CLI entry point with exit codes 0 (ok), 1 (below threshold), 2 (error)."""
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else EXIT_ERROR
        return EXIT_OK if code == 0 else EXIT_ERROR

    if not args.enable and not enabled(env):
        print(
            f"langid_short_bench is disabled by default; set {FLAG_ENV}=1 or pass --enable.",
            file=sys.stderr,
        )
        return EXIT_OK

    if args.min_accuracy is not None and not (0.0 <= args.min_accuracy <= 1.0):
        print(
            f"error: --min-accuracy must be between 0.0 and 1.0, got {args.min_accuracy}",
            file=sys.stderr,
        )
        return EXIT_ERROR

    try:
        phrases = load_dataset(args.dataset)
    except DatasetError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR

    selected_modes = MODES if args.mode == "all" else (args.mode,)
    reports = [evaluate(phrases, mode) for mode in selected_modes]

    if args.json_out is not None:
        payload = json.dumps(
            {
                "dataset": str(args.dataset),
                "phrases": len(phrases),
                "reports": [report_to_dict(r) for r in reports],
            },
            indent=2,
            ensure_ascii=False,
        )
        if args.json_out == "-":
            print(payload)
        else:
            try:
                Path(args.json_out).write_text(payload + "\n", encoding="utf-8")
            except OSError as exc:
                print(f"error: cannot write JSON output: {exc}", file=sys.stderr)
                return EXIT_ERROR
    else:
        print("\n\n".join(format_report_markdown(r) for r in reports))

    if args.min_accuracy is not None and any(r.accuracy < args.min_accuracy for r in reports):
        return EXIT_FAIL
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
