#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Compare two sets of gloxi-bench result files and gate on regressions (D212).

The input is the JSON that gloxi/src/gloxi/bench/results.py writes
({"format": "gloxi-bench-results", "version": 1, "meta", "summary",
"results": [{"set", "id", "lang", "passed", "seconds", ...}]}). Each side
(baseline and candidate) is one file or several files of the same set run
again (repeats). A case is known by its set, id and language.

For every case the tool shows how often it passed on each side, and then:

* broke    - passed in most baseline runs, failed in most candidate runs;
* fixed    - the other way round;
* added    - only in the candidate; removed - only in the baseline;
* flaky    - passed in some runs and failed in others on one side;
* unchanged.

Spread between repeats: the pass rate, its standard deviation and the
lowest, highest and median time in seconds per case.

The embedded "summary" is ignored; everything is counted from the rows.
tools/smart_report.py makes the human report of a comparison and
gloxi/tools/compare_repeats.py reads D106 repeat folders; this tool is the
gate for CI: exit 1 when more cases broke than --max-regressions (default
0) or the pass rate of the common cases fell by more than --max-drop-pct
percentage points (default 5.0).

The command line works only with VILNA_BENCH_COMPARE=1 (switched off by
default); --help works always. Exit code: 0 no regression over the limit,
1 regression over the limit, 2 wrong call, unreadable or invalid input,
over a limit, or switched off. Symbolic links are not followed. Nothing is
read from the network and nothing is written except to standard output.

Run: python3 tools/bench_compare.py --base A.json [--base A2.json]
         --candidate B.json [--candidate B2.json] [--json]
"""

from __future__ import annotations

import argparse
import gettext
import json
import math
import os
import re
import stat
import statistics
import sys
import unicodedata
from dataclasses import dataclass, field

sys.dont_write_bytecode = True
DOMAIN = "bench_compare"
ENV_FLAG = "VILNA_BENCH_COMPARE"
FORMAT = "gloxi-bench-results"
VERSION = 1

MAX_BYTES = 50 * 1024 * 1024
MAX_DEPTH = 64
MAX_RESULTS = 200_000
MAX_FILES = 64
MAX_ID_CHARS = 200
MAX_SHOWN = 200
DEFAULT_MAX_REGRESSIONS = 0
DEFAULT_MAX_DROP_PCT = 5.0


def N_(text: str) -> str:
    """Marks a sentence for gettext without translating it."""
    return text


M: dict[str, str] = {
    "switched_off": N_(
        "The bench comparison is switched off. Set VILNA_BENCH_COMPARE=1 to use it."
    ),
    "missing": N_("{path}: no such file."),
    "not_regular": N_("{path}: not a regular file (a link, a folder or a device)."),
    "cannot_read": N_("{path}: cannot read ({why})."),
    "too_big": N_("{path}: larger than the limit of {limit} bytes."),
    "not_utf8": N_("{path}: not valid UTF-8."),
    "nul": N_("{path}: contains NUL bytes."),
    "bad_json": N_("{path}: not valid JSON ({why})."),
    "duplicate_key": N_("{path}: the JSON repeats a key."),
    "not_finite": N_("{path}: NaN or Infinity is not allowed."),
    "too_deep": N_("{path}: nested deeper than {limit}."),
    "not_results": N_("{path}: not a gloxi-bench-results file."),
    "bad_version": N_("{path}: version {value} is not supported."),
    "no_results": N_("{path}: no results list."),
    "too_many": N_("{path}: more than {limit} results."),
    "bad_row": N_("{path}: result {index}: {why}."),
    "duplicate_case": N_("{path}: case {case} appears twice in one file."),
    "too_many_files": N_("More than {limit} files on one side."),
    "bad_threshold": N_("{name} must be a finite number not below 0."),
    "title": N_("Bench comparison"),
    "verdict_ok": N_("Result: no regression over the limit."),
    "verdict_fail": N_("Result: regression over the limit."),
    "runs": N_("Runs: baseline {base}, candidate {cand}."),
    "rate": N_("Pass rate of common cases: baseline {base}%, candidate {cand}% ({delta} points)."),
    "limits": N_("Limits: at most {regs} broken cases, at most {drop} points drop."),
    "section_broke": N_("Broke"),
    "section_fixed": N_("Fixed"),
    "section_added": N_("Added"),
    "section_removed": N_("Removed"),
    "section_flaky": N_("Flaky (spread between repeats)"),
    "counts": N_(
        "Cases: {broke} broke, {fixed} fixed, {added} added, {removed} removed, "
        "{flaky} flaky, {unchanged} unchanged."
    ),
    "more": N_("... and {count} more."),
    "none": N_("none"),
}

_PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")


class Translator:
    """gettext of the domain; without a catalogue the English key is used."""

    def __init__(self) -> None:
        self._t = gettext.translation(DOMAIN, fallback=True)

    def __call__(self, key: str, **values: object) -> str:
        text = self._t.gettext(M[key])
        return _PLACEHOLDER.sub(lambda m: str(values.get(m.group(1), m.group(0))), text)


_ = Translator()


class InputError(Exception):
    """An input that cannot be used: exit 2."""


def safe_text(value: str, limit: int = MAX_ID_CHARS) -> str:
    """Control, format (bidi, zero-width) and separator characters become \\uXXXX."""
    out = []
    for ch in value[:limit]:
        cat = unicodedata.category(ch)
        if cat[0] in "CZ" and ch != " ":
            out.append(f"\\u{ord(ch):04x}" if ord(ch) <= 0xFFFF else f"\\U{ord(ch):08x}")
        else:
            out.append(ch)
    if len(value) > limit:
        out.append("...")
    return "".join(out)


def _reject_constant(name: str) -> object:
    raise ValueError("not_finite")


def _no_duplicates(pairs: list[tuple[str, object]]) -> dict[str, object]:
    data: dict[str, object] = {}
    for key, value in pairs:
        if key in data:
            raise ValueError("duplicate_key")
        data[key] = value
    return data


def _depth_ok(text: str, limit: int) -> bool:
    """Counts brackets outside strings before json.loads can recurse."""
    depth = 0
    in_string = False
    escape = False
    for ch in text:
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
        elif ch in "[{":
            depth += 1
            if depth > limit:
                return False
        elif ch in "]}":
            depth -= 1
    return True


def read_json(path: str) -> object:
    name = safe_text(path)
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        raise InputError(_("missing", path=name)) from None
    except OSError as exc:
        raise InputError(_("cannot_read", path=name, why=exc.strerror or "error")) from None
    if not stat.S_ISREG(info.st_mode):
        raise InputError(_("not_regular", path=name))
    if info.st_size > MAX_BYTES:
        raise InputError(_("too_big", path=name, limit=MAX_BYTES))
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "rb") as handle:
            raw = handle.read(MAX_BYTES + 1)
    except OSError as exc:
        raise InputError(_("cannot_read", path=name, why=exc.strerror or "error")) from None
    if len(raw) > MAX_BYTES:
        raise InputError(_("too_big", path=name, limit=MAX_BYTES))
    if b"\x00" in raw:
        raise InputError(_("nul", path=name))
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise InputError(_("not_utf8", path=name)) from None
    if not _depth_ok(text, MAX_DEPTH):
        raise InputError(_("too_deep", path=name, limit=MAX_DEPTH))
    try:
        return json.loads(text, object_pairs_hook=_no_duplicates, parse_constant=_reject_constant)
    except ValueError as exc:
        if str(exc) in ("duplicate_key", "not_finite"):
            raise InputError(_(str(exc), path=name)) from None
        raise InputError(_("bad_json", path=name, why=safe_text(str(exc), 120))) from None
    except RecursionError:
        raise InputError(_("too_deep", path=name, limit=MAX_DEPTH)) from None


@dataclass(frozen=True)
class Row:
    passed: bool
    seconds: float | None


Key = tuple[str, str, str]


def _text_field(row: dict[str, object], name: str, default: str | None) -> str:
    value = row.get(name, default)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be non-empty text")
    if len(value) > MAX_ID_CHARS:
        raise ValueError(f"{name} is longer than {MAX_ID_CHARS} characters")
    return value


def parse_document(data: object, path: str) -> dict[Key, Row]:
    name = safe_text(path)
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise InputError(_("not_results", path=name))
    version = data.get("version")
    if type(version) is not int or version < 1 or version > VERSION:
        raise InputError(_("bad_version", path=name, value=safe_text(repr(version), 40)))
    results = data.get("results")
    if not isinstance(results, list):
        raise InputError(_("no_results", path=name))
    if len(results) > MAX_RESULTS:
        raise InputError(_("too_many", path=name, limit=MAX_RESULTS))
    meta = data.get("meta")
    meta_set = meta.get("set") if isinstance(meta, dict) else None
    default_set = meta_set if isinstance(meta_set, str) and meta_set.strip() else "-"
    rows: dict[Key, Row] = {}
    for index, row in enumerate(results):
        try:
            if not isinstance(row, dict):
                raise ValueError("not an object")
            key = (
                _text_field(row, "set", default_set),
                _text_field(row, "id", None),
                _text_field(row, "lang", "-"),
            )
            passed = row.get("passed")
            if type(passed) is not bool:
                raise ValueError("passed must be true or false")
            seconds = row.get("seconds")
            if seconds is not None:
                if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds < 0:
                    raise ValueError("seconds must be a number not below 0")
                seconds = float(seconds)
        except ValueError as exc:
            raise InputError(_("bad_row", path=name, index=index, why=str(exc))) from None
        if key in rows:
            raise InputError(_("duplicate_case", path=name, case=case_label(key)))
        rows[key] = Row(passed, seconds)
    return rows


def case_label(key: Key) -> str:
    return "/".join(safe_text(part) for part in key)


@dataclass
class Spread:
    runs: int = 0
    passes: int = 0
    seconds: list[float] = field(default_factory=list)

    @property
    def rate(self) -> float:
        return self.passes / self.runs if self.runs else 0.0

    @property
    def stdev(self) -> float:
        if self.runs < 2:
            return 0.0
        return statistics.pstdev([1.0] * self.passes + [0.0] * (self.runs - self.passes))

    @property
    def flaky(self) -> bool:
        return 0 < self.passes < self.runs

    def as_dict(self) -> dict[str, object]:
        secs = self.seconds
        return {
            "runs": self.runs,
            "passes": self.passes,
            "pass_rate": round(self.rate, 4),
            "stdev": round(self.stdev, 4),
            "flaky": self.flaky,
            "seconds_min": round(min(secs), 3) if secs else None,
            "seconds_max": round(max(secs), 3) if secs else None,
            "seconds_median": round(statistics.median(secs), 3) if secs else None,
        }


def gather(docs: list[dict[Key, Row]]) -> dict[Key, Spread]:
    out: dict[Key, Spread] = {}
    for doc in docs:
        for key, row in doc.items():
            spread = out.setdefault(key, Spread())
            spread.runs += 1
            spread.passes += row.passed
            if row.seconds is not None:
                spread.seconds.append(row.seconds)
    return out


def classify(base: Spread | None, cand: Spread | None) -> str:
    if base is None:
        return "added"
    if cand is None:
        return "removed"
    base_ok = base.rate > 0.5
    cand_ok = cand.rate > 0.5
    if base_ok and not cand_ok:
        return "broke"
    if cand_ok and not base_ok:
        return "fixed"
    if base.flaky or cand.flaky:
        return "flaky"
    return "unchanged"


def compare(
    base_docs: list[dict[Key, Row]],
    cand_docs: list[dict[Key, Row]],
    max_regressions: int = DEFAULT_MAX_REGRESSIONS,
    max_drop_pct: float = DEFAULT_MAX_DROP_PCT,
) -> dict[str, object]:
    base = gather(base_docs)
    cand = gather(cand_docs)
    cases = []
    counts = dict.fromkeys(("broke", "fixed", "added", "removed", "flaky", "unchanged"), 0)
    common_base = common_cand = 0.0
    common = 0
    for key in sorted(set(base) | set(cand)):
        b = base.get(key)
        c = cand.get(key)
        status = classify(b, c)
        counts[status] += 1
        if b is not None and c is not None:
            common += 1
            common_base += b.rate
            common_cand += c.rate
        cases.append(
            {
                "set": key[0],
                "id": key[1],
                "lang": key[2],
                "status": status,
                "base": b.as_dict() if b else None,
                "candidate": c.as_dict() if c else None,
            }
        )
    base_pct = round(100.0 * common_base / common, 2) if common else 0.0
    cand_pct = round(100.0 * common_cand / common, 2) if common else 0.0
    drop = round(base_pct - cand_pct, 2)
    regression = counts["broke"] > max_regressions or drop > max_drop_pct
    return {
        "format": "vilna-bench-compare",
        "version": 1,
        "regression": regression,
        "runs": {"base": len(base_docs), "candidate": len(cand_docs)},
        "limits": {"max_regressions": max_regressions, "max_drop_pct": max_drop_pct},
        "common_cases": common,
        "pass_rate_pct": {"base": base_pct, "candidate": cand_pct, "drop": drop},
        "counts": counts,
        "cases": cases,
    }


def _spread_text(spread: dict[str, object] | None) -> str:
    if spread is None:
        return "-"
    text = f"{spread['passes']}/{spread['runs']}"
    if spread["runs"] > 1:
        text += f" sd {spread['stdev']}"
    if spread["seconds_min"] is not None:
        text += f" {spread['seconds_min']}-{spread['seconds_max']}s"
    return text


def render_markdown(report: dict[str, object]) -> str:
    rate = report["pass_rate_pct"]
    limits = report["limits"]
    counts = report["counts"]
    lines = [
        f"# {_('title')}",
        "",
        _("verdict_fail") if report["regression"] else _("verdict_ok"),
        "",
        "- " + _("runs", base=report["runs"]["base"], cand=report["runs"]["candidate"]),
        "- "
        + _(
            "rate",
            base=rate["base"],
            cand=rate["candidate"],
            delta=round(rate["candidate"] - rate["base"], 2),
        ),
        "- " + _("limits", regs=limits["max_regressions"], drop=limits["max_drop_pct"]),
        "- " + _("counts", **counts),
    ]
    for status in ("broke", "fixed", "added", "removed", "flaky"):
        chosen = [c for c in report["cases"] if c["status"] == status]
        lines += ["", f"## {_('section_' + status)}", ""]
        if not chosen:
            lines.append(_("none"))
            continue
        for case in chosen[:MAX_SHOWN]:
            label = case_label((case["set"], case["id"], case["lang"]))
            lines.append(
                f"- {label}: {_spread_text(case['base'])} -> {_spread_text(case['candidate'])}"
            )
        if len(chosen) > MAX_SHOWN:
            lines.append(_("more", count=len(chosen) - MAX_SHOWN))
    return "\n".join(lines) + "\n"


def _threshold(value: str, name: str, integer: bool) -> float:
    try:
        number = int(value) if integer else float(value)
    except ValueError:
        raise InputError(_("bad_threshold", name=name)) from None
    if not math.isfinite(number) or number < 0:
        raise InputError(_("bad_threshold", name=name))
    return number


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bench_compare", description="Compare gloxi-bench result files."
    )
    parser.add_argument("--base", action="append", required=True, metavar="FILE")
    parser.add_argument("--candidate", action="append", required=True, metavar="FILE")
    parser.add_argument("--max-regressions", default=str(DEFAULT_MAX_REGRESSIONS))
    parser.add_argument("--max-drop-pct", default=str(DEFAULT_MAX_DROP_PCT))
    parser.add_argument("--json", action="store_true", help="JSON instead of Markdown")
    return parser


def main(argv: list[str] | None = None) -> int:
    args_list = sys.argv[1:] if argv is None else argv
    wants_help = "-h" in args_list or "--help" in args_list
    if not wants_help and os.environ.get(ENV_FLAG) != "1":
        print(_("switched_off"), file=sys.stderr)
        return 2
    try:
        args = build_parser().parse_args(args_list)
    except SystemExit as exc:
        return 0 if exc.code == 0 else 2
    try:
        max_regs = int(_threshold(args.max_regressions, "--max-regressions", True))
        max_drop = _threshold(args.max_drop_pct, "--max-drop-pct", False)
        if len(args.base) > MAX_FILES or len(args.candidate) > MAX_FILES:
            raise InputError(_("too_many_files", limit=MAX_FILES))
        base = [parse_document(read_json(p), p) for p in args.base]
        cand = [parse_document(read_json(p), p) for p in args.candidate]
    except InputError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    report = compare(base, cand, max_regs, max_drop)
    if args.json:
        print(json.dumps(report, ensure_ascii=True, indent=2, sort_keys=True))
    else:
        sys.stdout.write(render_markdown(report))
    return 1 if report["regression"] else 0


if __name__ == "__main__":
    sys.exit(main())
