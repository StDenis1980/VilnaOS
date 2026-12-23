# SPDX-License-Identifier: Apache-2.0
"""Offline multilingual PII benchmark runner for privacy-gateway.

Evaluates ``privacy_gateway.detect`` and ``privacy_gateway.Masker`` on a
synthetic multilingual corpus (TOML) and prints a Markdown or JSON report with
precision, recall, F1, false-negative and false-positive breakdowns by PII
type, language, and tag.

Disabled by default: set ``VILNA_PII_BENCH=1`` or pass ``--enable`` to run.
Exit codes:
  0 — completed and passed all configured thresholds
  1 — completed, but one or more thresholds failed
  2 — disabled, invalid arguments, or invalid/unsafe input/output
"""

from __future__ import annotations

import argparse
import json
import os
import stat
import sys
import tomllib
import unicodedata
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Allow running directly as ``python privacy-gateway/bench/pii_bench.py``.
_BENCH_DIR = Path(__file__).resolve().parent
_SRC_DIR = _BENCH_DIR.parent / "src"
if str(_SRC_DIR) not in sys.path and _SRC_DIR.is_dir():
    sys.path.insert(0, str(_SRC_DIR))

from privacy_gateway import Finding, Kind, Masker, detect  # noqa: E402

ENV_FLAG = "VILNA_PII_BENCH"
DEFAULT_CORPUS = _BENCH_DIR / "pg_bench" / "data" / "pii_cases.toml"

MAX_CORPUS_BYTES = 2 * 1024 * 1024  # 2 MiB
MAX_CASES = 5_000
MAX_TEXT_CHARS = 16_384
MAX_EXPECTED_PER_CASE = 64
MAX_TAGS_PER_CASE = 16
MAX_TOML_DEPTH = 8

_TRUTHY = frozenset({"1", "true", "yes", "on"})
_BIDI_CHARS = frozenset(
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
_MD_ESCAPE = str.maketrans(
    {
        "\\": "\\\\",
        "|": "\\|",
        "`": "\\`",
        "[": "\\[",
        "]": "\\]",
        "<": "\\<",
        ">": "\\>",
    }
)
_VALID_KINDS = {k.value: k for k in Kind}


class CorpusError(ValueError):
    """Raised when the corpus file is unsafe, malformed, or exceeds limits."""


@dataclass(frozen=True)
class ExpectedEntity:
    kind: Kind
    value: str


@dataclass(frozen=True)
class BenchCase:
    id: str
    lang: str
    category: str
    text: str
    expected: tuple[ExpectedEntity, ...]
    tags: tuple[str, ...] = ()

    @property
    def is_negative(self) -> bool:
        return len(self.expected) == 0


@dataclass(frozen=True)
class MissRecord:
    case_id: str
    lang: str
    kind: str
    value: str
    leaked: bool
    detected_as: str | None = None


@dataclass(frozen=True)
class FalsePositiveRecord:
    case_id: str
    lang: str
    kind: str
    value: str
    is_negative_case: bool


@dataclass
class Metrics:
    tp: int = 0
    fp: int = 0
    fn: int = 0
    kind_mismatches: int = 0
    masked_leaks: int = 0

    @property
    def precision(self) -> float:
        denom = self.tp + self.fp
        return 1.0 if denom == 0 else self.tp / denom

    @property
    def recall(self) -> float:
        denom = self.tp + self.fn
        return 1.0 if denom == 0 else self.tp / denom

    @property
    def f1(self) -> float:
        p = self.precision
        r = self.recall
        return 0.0 if (p + r) == 0 else (2.0 * p * r) / (p + r)

    def to_dict(self) -> dict[str, Any]:
        return {
            "tp": self.tp,
            "fp": self.fp,
            "fn": self.fn,
            "kind_mismatches": self.kind_mismatches,
            "masked_leaks": self.masked_leaks,
            "precision": round(self.precision, 4),
            "recall": round(self.recall, 4),
            "f1": round(self.f1, 4),
        }


@dataclass(frozen=True)
class CaseOutcome:
    case: BenchCase
    tp: int
    fp: int
    fn: int
    kind_mismatches: int
    masked_leaks: int
    misses: tuple[MissRecord, ...]
    false_positives: tuple[FalsePositiveRecord, ...]


@dataclass(frozen=True)
class BenchReport:
    strict: bool
    total_cases: int
    positive_cases: int
    negative_cases: int
    negative_with_fp: int
    overall: Metrics
    by_kind: dict[str, Metrics]
    by_lang: dict[str, Metrics]
    by_tag: dict[str, Metrics]
    misses: tuple[MissRecord, ...]
    false_positives: tuple[FalsePositiveRecord, ...]
    outcomes: tuple[CaseOutcome, ...]

    @property
    def negative_fp_rate(self) -> float:
        return 0.0 if self.negative_cases == 0 else self.negative_with_fp / self.negative_cases


def is_enabled(cli_enable: bool = False, environ: dict[str, str] | None = None) -> bool:
    """Return True when enabled via CLI ``--enable`` or ``VILNA_PII_BENCH``."""
    if cli_enable:
        return True
    env = os.environ if environ is None else environ
    raw = env.get(ENV_FLAG, "").strip().lower()
    return raw in _TRUTHY


def sanitize_markdown(text: str, max_len: int = 120) -> str:
    """Sanitize arbitrary text for safe embedding inside Markdown tables."""
    out: list[str] = []
    for ch in text:
        if ch in "\r\n\t":
            out.append(" ")
        elif ch in _BIDI_CHARS or unicodedata.category(ch) in ("Cc", "Cf"):
            out.append(f"\\u{ord(ch):04x}")
        else:
            out.append(ch)
    cleaned = "".join(out).translate(_MD_ESCAPE)
    if len(cleaned) > max_len:
        cleaned = cleaned[: max_len - 3] + "..."
    return cleaned


def _read_regular_file(path: Path, max_bytes: int = MAX_CORPUS_BYTES) -> bytes:
    """Open ``path`` safely without following symlinks and enforce a byte cap."""
    try:
        st = os.lstat(path)
    except OSError as exc:
        raise CorpusError(f"cannot access corpus {path}: {exc}") from exc
    if stat.S_ISLNK(st.st_mode):
        raise CorpusError(f"refusing symlink corpus path: {path}")
    if not stat.S_ISREG(st.st_mode):
        raise CorpusError(f"corpus path is not a regular file: {path}")

    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise CorpusError(f"cannot open corpus {path}: {exc}") from exc

    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode):
            raise CorpusError(f"opened corpus is not a regular file: {path}")
        if fst.st_size > max_bytes:
            raise CorpusError(f"corpus exceeds {max_bytes} bytes limit ({fst.st_size} bytes)")
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 65_536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise CorpusError(f"corpus exceeds {max_bytes} bytes limit")
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def _write_regular_file(path: Path, content: str) -> None:
    """Write UTF-8 text to ``path`` without following symlinks."""
    if path.exists() or path.is_symlink():
        st = os.lstat(path)
        if stat.S_ISLNK(st.st_mode):
            raise CorpusError(f"refusing to write through symlink: {path}")
        if not stat.S_ISREG(st.st_mode):
            raise CorpusError(f"output path is not a regular file: {path}")
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags, 0o644)
    except OSError as exc:
        raise CorpusError(f"cannot open output {path}: {exc}") from exc
    try:
        data = content.encode("utf-8")
        view = memoryview(data)
        written = 0
        while written < len(data):
            n = os.write(fd, view[written:])
            if n <= 0:
                raise CorpusError(f"short write to {path}")
            written += n
    finally:
        os.close(fd)


def _check_depth(obj: Any, depth: int = 0) -> None:
    if depth > MAX_TOML_DEPTH:
        raise CorpusError(f"corpus nesting depth exceeds limit of {MAX_TOML_DEPTH}")
    if isinstance(obj, dict):
        for val in obj.values():
            _check_depth(val, depth + 1)
    elif isinstance(obj, list):
        for item in obj:
            _check_depth(item, depth + 1)


def parse_corpus(raw: bytes) -> list[BenchCase]:
    """Parse and strictly validate TOML corpus bytes."""
    if len(raw) > MAX_CORPUS_BYTES:
        raise CorpusError(f"corpus exceeds {MAX_CORPUS_BYTES} bytes limit")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CorpusError(f"corpus is not valid UTF-8: {exc}") from exc
    try:
        doc = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise CorpusError(f"invalid TOML corpus: {exc}") from exc

    _check_depth(doc)
    raw_cases = doc.get("case")
    if not isinstance(raw_cases, list) or not raw_cases:
        raise CorpusError("corpus must contain a non-empty [[case]] array")
    if len(raw_cases) > MAX_CASES:
        raise CorpusError(f"corpus has {len(raw_cases)} cases; limit is {MAX_CASES}")

    seen_ids: set[str] = set()
    cases: list[BenchCase] = []
    for idx, entry in enumerate(raw_cases):
        if not isinstance(entry, dict):
            raise CorpusError(f"case #{idx} is not a table")
        cid = entry.get("id")
        lang = entry.get("lang")
        category = entry.get("category")
        body = entry.get("text")
        if not isinstance(cid, str) or not cid.strip():
            raise CorpusError(f"case #{idx} missing non-empty string 'id'")
        if cid in seen_ids:
            raise CorpusError(f"duplicate case id: {cid!r}")
        seen_ids.add(cid)
        if not isinstance(lang, str) or not lang.strip():
            raise CorpusError(f"case {cid!r} missing non-empty string 'lang'")
        if not isinstance(category, str) or not category.strip():
            raise CorpusError(f"case {cid!r} missing non-empty string 'category'")
        if not isinstance(body, str) or not body:
            raise CorpusError(f"case {cid!r} missing non-empty string 'text'")
        if len(body) > MAX_TEXT_CHARS:
            raise CorpusError(f"case {cid!r} text exceeds {MAX_TEXT_CHARS} characters")

        raw_tags = entry.get("tags", [])
        if not isinstance(raw_tags, list) or len(raw_tags) > MAX_TAGS_PER_CASE:
            raise CorpusError(
                f"case {cid!r} 'tags' must be a list of <= {MAX_TAGS_PER_CASE} strings"
            )
        tags: list[str] = []
        for t in raw_tags:
            if not isinstance(t, str) or not t.strip():
                raise CorpusError(f"case {cid!r} has invalid tag {t!r}")
            tags.append(t)

        raw_expected = entry.get("expected")
        if not isinstance(raw_expected, list):
            raise CorpusError(f"case {cid!r} missing list 'expected'")
        if len(raw_expected) > MAX_EXPECTED_PER_CASE:
            raise CorpusError(f"case {cid!r} exceeds {MAX_EXPECTED_PER_CASE} expected items")
        expected: list[ExpectedEntity] = []
        for j, item in enumerate(raw_expected):
            if not isinstance(item, dict):
                raise CorpusError(f"case {cid!r} expected[{j}] is not a table")
            k_raw = item.get("kind")
            val = item.get("value")
            if not isinstance(k_raw, str) or k_raw not in _VALID_KINDS:
                raise CorpusError(f"case {cid!r} expected[{j}] has unknown kind {k_raw!r}")
            if not isinstance(val, str) or not val:
                raise CorpusError(f"case {cid!r} expected[{j}] missing non-empty 'value'")
            if val not in body:
                raise CorpusError(f"case {cid!r} expected value {val!r} not found in text")
            expected.append(ExpectedEntity(kind=_VALID_KINDS[k_raw], value=val))

        cases.append(
            BenchCase(
                id=cid,
                lang=lang,
                category=category,
                text=body,
                expected=tuple(expected),
                tags=tuple(tags),
            )
        )
    return cases


def load_corpus(
    path: Path = DEFAULT_CORPUS,
    *,
    langs: Iterable[str] | None = None,
    kinds: Iterable[str] | None = None,
) -> list[BenchCase]:
    """Load, validate, and optionally filter a TOML PII benchmark corpus."""
    raw = _read_regular_file(path)
    cases = parse_corpus(raw)
    if langs is not None:
        want_langs = {x.strip().lower() for x in langs if x.strip()}
        cases = [c for c in cases if c.lang.lower() in want_langs]
    if kinds is not None:
        want_kinds = {x.strip().upper() for x in kinds if x.strip()}
        cases = [
            c
            for c in cases
            if c.category.upper() in want_kinds
            or any(e.kind.value in want_kinds for e in c.expected)
        ]
    return cases


def _match_finding(
    exp: ExpectedEntity, findings: Sequence[Finding], used: set[int]
) -> tuple[int | None, bool]:
    """Find best unused finding matching ``exp``.

    Returns ``(index, exact_kind_match)`` or ``(None, False)`` when missed.
    """
    for i, f in enumerate(findings):
        if i not in used and f.kind is exp.kind and f.value == exp.value:
            return i, True
    for i, f in enumerate(findings):
        if i not in used and f.kind is exp.kind and (exp.value in f.value or f.value in exp.value):
            return i, True
    for i, f in enumerate(findings):
        if i not in used and (f.value == exp.value or exp.value in f.value):
            return i, False
    return None, False


def evaluate_case(case: BenchCase, *, strict: bool = False) -> CaseOutcome:
    """Evaluate ``privacy_gateway.detect`` and ``Masker`` on a single case."""
    findings = detect(case.text, strict=strict)
    masked = Masker(strict=strict).mask(case.text)
    used: set[int] = set()
    tp = 0
    fn = 0
    kind_mismatches = 0
    masked_leaks = 0
    misses: list[MissRecord] = []

    for exp in case.expected:
        idx, exact_kind = _match_finding(exp, findings, used)
        leaked = exp.value in masked
        if idx is not None and exact_kind:
            used.add(idx)
            tp += 1
        elif idx is not None:
            used.add(idx)
            fn += 1
            kind_mismatches += 1
            if leaked:
                masked_leaks += 1
            misses.append(
                MissRecord(
                    case_id=case.id,
                    lang=case.lang,
                    kind=exp.kind.value,
                    value=exp.value,
                    leaked=leaked,
                    detected_as=findings[idx].kind.value,
                )
            )
        else:
            fn += 1
            if leaked:
                masked_leaks += 1
            misses.append(
                MissRecord(
                    case_id=case.id,
                    lang=case.lang,
                    kind=exp.kind.value,
                    value=exp.value,
                    leaked=leaked,
                    detected_as=None,
                )
            )

    fps: list[FalsePositiveRecord] = []
    for i, f in enumerate(findings):
        if i not in used:
            fps.append(
                FalsePositiveRecord(
                    case_id=case.id,
                    lang=case.lang,
                    kind=f.kind.value,
                    value=f.value,
                    is_negative_case=case.is_negative,
                )
            )

    return CaseOutcome(
        case=case,
        tp=tp,
        fp=len(fps),
        fn=fn,
        kind_mismatches=kind_mismatches,
        masked_leaks=masked_leaks,
        misses=tuple(misses),
        false_positives=tuple(fps),
    )


def evaluate_corpus(cases: Sequence[BenchCase], *, strict: bool = False) -> BenchReport:
    """Run the benchmark across ``cases`` and aggregate metrics by kind, lang, and tag."""
    overall = Metrics()
    by_kind: dict[str, Metrics] = defaultdict(Metrics)
    by_lang: dict[str, Metrics] = defaultdict(Metrics)
    by_tag: dict[str, Metrics] = defaultdict(Metrics)
    all_misses: list[MissRecord] = []
    all_fps: list[FalsePositiveRecord] = []
    outcomes: list[CaseOutcome] = []
    pos_cases = 0
    neg_cases = 0
    neg_with_fp = 0

    for case in cases:
        outcome = evaluate_case(case, strict=strict)
        outcomes.append(outcome)
        if case.is_negative:
            neg_cases += 1
            if outcome.fp > 0:
                neg_with_fp += 1
        else:
            pos_cases += 1

        overall.tp += outcome.tp
        overall.fp += outcome.fp
        overall.fn += outcome.fn
        overall.kind_mismatches += outcome.kind_mismatches
        overall.masked_leaks += outcome.masked_leaks

        lm = by_lang[case.lang]
        lm.tp += outcome.tp
        lm.fp += outcome.fp
        lm.fn += outcome.fn
        lm.kind_mismatches += outcome.kind_mismatches
        lm.masked_leaks += outcome.masked_leaks

        for tag in case.tags:
            tm = by_tag[tag]
            tm.tp += outcome.tp
            tm.fp += outcome.fp
            tm.fn += outcome.fn
            tm.kind_mismatches += outcome.kind_mismatches
            tm.masked_leaks += outcome.masked_leaks

        missed_counter: dict[tuple[str, str], int] = defaultdict(int)
        for m in outcome.misses:
            missed_counter[(m.kind, m.value)] += 1
            km = by_kind[m.kind]
            km.fn += 1
            if m.detected_as is not None:
                km.kind_mismatches += 1
            if m.leaked:
                km.masked_leaks += 1
        for exp in case.expected:
            key = (exp.kind.value, exp.value)
            if missed_counter[key] > 0:
                missed_counter[key] -= 1
            else:
                by_kind[exp.kind.value].tp += 1

        for fp in outcome.false_positives:
            by_kind[fp.kind].fp += 1

        all_misses.extend(outcome.misses)
        all_fps.extend(outcome.false_positives)

    return BenchReport(
        strict=strict,
        total_cases=len(cases),
        positive_cases=pos_cases,
        negative_cases=neg_cases,
        negative_with_fp=neg_with_fp,
        overall=overall,
        by_kind=dict(sorted(by_kind.items())),
        by_lang=dict(sorted(by_lang.items())),
        by_tag=dict(sorted(by_tag.items())),
        misses=tuple(all_misses),
        false_positives=tuple(all_fps),
        outcomes=tuple(outcomes),
    )


def _pct(val: float) -> str:
    return f"{val * 100:.1f}%"


def render_markdown(report: BenchReport) -> str:
    """Render a sanitized Markdown summary report."""
    o = report.overall
    mode = "strict" if report.strict else "default"
    lines: list[str] = [
        "# Privacy Gateway Multilingual PII Benchmark",
        "",
        "## Summary",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        f"| Mode | `{mode}` |",
        f"| Total cases | {report.total_cases} ({report.positive_cases} positive, "
        f"{report.negative_cases} negative) |",
        f"| True positives (TP) | {o.tp} |",
        f"| False negatives (FN) | {o.fn} (kind mismatches: {o.kind_mismatches}, "
        f"unmasked leaks: {o.masked_leaks}) |",
        f"| False positives (FP) | {o.fp} |",
        f"| Precision | {_pct(o.precision)} |",
        f"| Recall | {_pct(o.recall)} |",
        f"| F1 | {_pct(o.f1)} |",
        f"| Negative-control FP rate | {_pct(report.negative_fp_rate)} "
        f"({report.negative_with_fp}/{report.negative_cases}) |",
        "",
        "## By PII Type",
        "",
        "| Type | TP | FN | FP | Leaks | Precision | Recall | F1 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for kind, m in report.by_kind.items():
        lines.append(
            f"| {sanitize_markdown(kind)} | {m.tp} | {m.fn} | {m.fp} | {m.masked_leaks} "
            f"| {_pct(m.precision)} | {_pct(m.recall)} | {_pct(m.f1)} |"
        )

    lines.extend(
        [
            "",
            "## By Language",
            "",
            "| Lang | TP | FN | FP | Leaks | Precision | Recall | F1 |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for lang, m in report.by_lang.items():
        lines.append(
            f"| {sanitize_markdown(lang)} | {m.tp} | {m.fn} | {m.fp} | {m.masked_leaks} "
            f"| {_pct(m.precision)} | {_pct(m.recall)} | {_pct(m.f1)} |"
        )

    if report.by_tag:
        lines.extend(
            [
                "",
                "## By Tag",
                "",
                "| Tag | TP | FN | FP | Leaks | Precision | Recall | F1 |",
                "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for tag, m in report.by_tag.items():
            lines.append(
                f"| {sanitize_markdown(tag)} | {m.tp} | {m.fn} | {m.fp} | {m.masked_leaks} "
                f"| {_pct(m.precision)} | {_pct(m.recall)} | {_pct(m.f1)} |"
            )

    if report.misses:
        lines.extend(
            [
                "",
                "## False Negatives (Misses)",
                "",
                "| Case | Lang | Expected Kind | Detected As | Leaked | Value |",
                "| --- | --- | --- | --- | --- | --- |",
            ]
        )
        for miss in report.misses:
            det = sanitize_markdown(miss.detected_as) if miss.detected_as else "-"
            lines.append(
                f"| {sanitize_markdown(miss.case_id)} | {sanitize_markdown(miss.lang)} "
                f"| {sanitize_markdown(miss.kind)} | {det} | {'yes' if miss.leaked else 'no'} "
                f"| `{sanitize_markdown(miss.value)}` |"
            )

    if report.false_positives:
        lines.extend(
            [
                "",
                "## False Positives",
                "",
                "| Case | Lang | Detected Kind | Negative Case | Value |",
                "| --- | --- | --- | --- | --- |",
            ]
        )
        for fp in report.false_positives:
            lines.append(
                f"| {sanitize_markdown(fp.case_id)} | {sanitize_markdown(fp.lang)} "
                f"| {sanitize_markdown(fp.kind)} | {'yes' if fp.is_negative_case else 'no'} "
                f"| `{sanitize_markdown(fp.value)}` |"
            )

    lines.append("")
    return "\n".join(lines)


def report_to_dict(report: BenchReport) -> dict[str, Any]:
    """Convert a ``BenchReport`` to a JSON-serializable dict."""
    return {
        "strict": report.strict,
        "total_cases": report.total_cases,
        "positive_cases": report.positive_cases,
        "negative_cases": report.negative_cases,
        "negative_with_fp": report.negative_with_fp,
        "negative_fp_rate": round(report.negative_fp_rate, 4),
        "overall": report.overall.to_dict(),
        "by_kind": {k: m.to_dict() for k, m in report.by_kind.items()},
        "by_lang": {k: m.to_dict() for k, m in report.by_lang.items()},
        "by_tag": {k: m.to_dict() for k, m in report.by_tag.items()},
        "misses": [
            {
                "case_id": m.case_id,
                "lang": m.lang,
                "kind": m.kind,
                "value": m.value,
                "leaked": m.leaked,
                "detected_as": m.detected_as,
            }
            for m in report.misses
        ],
        "false_positives": [
            {
                "case_id": fp.case_id,
                "lang": fp.lang,
                "kind": fp.kind,
                "value": fp.value,
                "is_negative_case": fp.is_negative_case,
            }
            for fp in report.false_positives
        ],
    }


def render_json(report: BenchReport) -> str:
    """Render a UTF-8 JSON report."""
    return json.dumps(report_to_dict(report), ensure_ascii=False, indent=2) + "\n"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pii_bench",
        description="Offline multilingual PII benchmark for privacy-gateway.",
    )
    parser.add_argument(
        "--enable",
        action="store_true",
        help=f"Enable the benchmark CLI (or set {ENV_FLAG}=1).",
    )
    parser.add_argument(
        "--corpus",
        type=Path,
        default=DEFAULT_CORPUS,
        help="Path to a TOML corpus file (default: built-in synthetic corpus).",
    )
    parser.add_argument(
        "--format",
        choices=("markdown", "json"),
        default="markdown",
        help="Output format (default: markdown).",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Optional output file path (symlinks refused).",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Run privacy_gateway.detect/Masker in strict mode.",
    )
    parser.add_argument(
        "--lang",
        default=None,
        help="Comma-separated language codes to filter (e.g. uk,es,pl).",
    )
    parser.add_argument(
        "--kind",
        default=None,
        help="Comma-separated PII kinds/categories to filter (e.g. IBAN,PHONE).",
    )
    parser.add_argument(
        "--min-recall",
        type=float,
        default=None,
        help="Fail with exit code 1 if overall recall is below this threshold (0.0-1.0).",
    )
    parser.add_argument(
        "--min-precision",
        type=float,
        default=None,
        help="Fail with exit code 1 if overall precision is below this threshold (0.0-1.0).",
    )
    parser.add_argument(
        "--max-fp",
        type=int,
        default=None,
        help="Fail with exit code 1 if total false positives exceed this count.",
    )
    parser.add_argument(
        "--max-leaks",
        type=int,
        default=None,
        help="Fail with exit code 1 if unmasked leaks exceed this count.",
    )
    return parser


def _validate_thresholds(args: argparse.Namespace) -> str | None:
    if args.min_recall is not None and not (0.0 <= args.min_recall <= 1.0):
        return "--min-recall must be between 0.0 and 1.0"
    if args.min_precision is not None and not (0.0 <= args.min_precision <= 1.0):
        return "--min-precision must be between 0.0 and 1.0"
    if args.max_fp is not None and args.max_fp < 0:
        return "--max-fp must be >= 0"
    if args.max_leaks is not None and args.max_leaks < 0:
        return "--max-leaks must be >= 0"
    return None


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 2
        return 0 if code == 0 else 2

    if not is_enabled(cli_enable=args.enable):
        print(
            f"pii_bench is disabled by default. Set {ENV_FLAG}=1 or pass --enable to run.",
            file=sys.stderr,
        )
        return 2

    bad = _validate_thresholds(args)
    if bad is not None:
        print(f"error: {bad}", file=sys.stderr)
        return 2

    langs = args.lang.split(",") if args.lang else None
    kinds = args.kind.split(",") if args.kind else None

    try:
        cases = load_corpus(args.corpus, langs=langs, kinds=kinds)
    except CorpusError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if not cases:
        print("error: no benchmark cases matched the requested filters", file=sys.stderr)
        return 2

    report = evaluate_corpus(cases, strict=args.strict)
    rendered = render_json(report) if args.format == "json" else render_markdown(report)

    if args.out is not None:
        try:
            _write_regular_file(args.out, rendered)
        except CorpusError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
    else:
        sys.stdout.write(rendered)

    failed = False
    if args.min_recall is not None and report.overall.recall < args.min_recall:
        failed = True
    if args.min_precision is not None and report.overall.precision < args.min_precision:
        failed = True
    if args.max_fp is not None and report.overall.fp > args.max_fp:
        failed = True
    if args.max_leaks is not None and report.overall.masked_leaks > args.max_leaks:
        failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
