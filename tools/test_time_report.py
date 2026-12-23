#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Report the slowest and the unstable (flaky) tests from unittest and pytest output (D257).

Each input file is the saved output of one test run (or several runs written one
after another). From two or more runs the tool shows which tests are slowest
(mean, median, p95, max, total over the runs) and which tests are unstable: their
outcome differs between runs (passed in one run, failed or errored in another),
they are sometimes skipped, or their time varies a lot.

Recognised input formats (detected automatically):

1. pytest text output: ``-v``/``-vv`` progress lines (``path::test PASSED [ 12%]``,
   also ``console_output_style=classic`` and ``count``), the ``-rA`` short summary
   (``PASSED path::test``, ``FAILED path::test - reason``, ``SKIPPED [1] path:3: why``),
   ``--durations=N`` (``1.23s call path::test``, phases setup/call/teardown are
   summed per test), ``XFAIL``/``XPASS`` and xdist prefixes (``[gw0] [ 12%]``).
2. pytest/unittest JUnit XML (``--junitxml``), including a ``<testsuites>`` root
   with several ``<testsuite>`` elements (one run each).
3. unittest text output: ``-v`` lines (``test_x (mod.Class.test_x) ... ok``, with an
   optional ``(0.123s)`` time, docstrings on the next line, subtests), the
   ``FAIL:``/``ERROR:`` headers of the traceback blocks (the only names in
   non-verbose output) and ``--durations N`` (``0.123s     test_x (mod.Class.test_x)``).

Stdlib only, Python 3.11+, offline, no root. Input files are read-only.
Switched off by default unless ``VILNA_TEST_TIME_REPORT=1`` or ``--enable``.

Exit codes:
    0 - report written, no finding (or ``--fail-on never``)
    1 - finding: an unstable test (``--fail-on unstable``, the default), a test
        slower than ``--slow-threshold`` or no recognised test (with
        ``--fail-on any``)
    2 - usage error, switched off, missing/unreadable/oversized/non-regular
        input, too many files, limits exceeded, JUnit XML with a DTD
"""

from __future__ import annotations

import argparse
import errno
import gettext
import json
import math
import os
import re
import stat
import sys
import unicodedata
import xml.etree.ElementTree as ET
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

sys.dont_write_bytecode = True

DOMAIN = "test_time_report"
ENV_FLAG = "VILNA_TEST_TIME_REPORT"

_ = gettext.translation(DOMAIN, fallback=True).gettext

DEFAULT_MAX_BYTES = 16 * 1024 * 1024  # per input file
HARD_MAX_BYTES = 64 * 1024 * 1024
DEFAULT_MAX_FILES = 100  # input files (= runs, unless a log holds several runs)
HARD_MAX_FILES = 1000
MAX_RUNS = 1000  # runs in total, counting runs inside concatenated logs
DEFAULT_MAX_LINES = 500_000  # per input file
HARD_MAX_LINES = 5_000_000
MAX_LINE_CHARS = 64 * 1024
MAX_NAME_CHARS = 512
MAX_TESTS = 200_000  # distinct tests over all runs
MAX_XML_DEPTH = 64
MAX_SECONDS = 7 * 24 * 3600.0  # a single test longer than a week is not believed
DEFAULT_TOP = 10
HARD_MAX_TOP = 1000
DEFAULT_CV_THRESHOLD = 0.5
DEFAULT_UNSTABLE_RATIO = 3.0

PASS_LIKE = frozenset({"passed", "xfail"})
FAIL_LIKE = frozenset({"failed", "error"})

# Regexes use only bounded, non-nested quantifiers to stay linear on hostile lines.
_NUM = r"[+-]?(?:\d{1,12}(?:\.\d{1,12})?|\.\d{1,12})(?:[eE][+-]?\d{1,4})?"
_SPECIAL = r"(?i:nan|inf|infinity)"
_SECS = rf"(?:{_NUM}|{_SPECIAL})"

_ANSI_RE = re.compile(
    r"\x1b\][^\x07\x1b]{0,4096}(?:\x07|\x1b\\)"  # OSC
    r"|\x1b\[[0-?]*[ -/]*[@-~]"  # CSI
    r"|\x1b[@-Z\\-_]"  # two-byte escapes
)
_PYTEST_SESSION_RE = re.compile(r"^=+ test session starts =+$")
_PYTEST_PROGRESS_RE = re.compile(
    r"^(?:\[[^\]\n]{1,40}\] )*(.{1,4096}?)\s+"
    r"(PASSED|FAILED|ERROR|SKIPPED|XFAIL|XPASS)\b"
    r"(?: \((XPASS|XFAIL)\))?.*$"
)
_PYTEST_SUMMARY_RE = re.compile(
    r"^(?:\[[^\]\n]{1,40}\] )*(PASSED|FAILED|ERROR|XFAIL|XPASS) "
    r"(\S(?:.{0,4095}?\S)?)(?: - .*)?$"
)
_PYTEST_SKIPPED_SUMMARY_RE = re.compile(
    r"^SKIPPED \[(\d{1,9})\] (\S+?):(\d{1,9})(?::.*)?$"
)
_PYTEST_DURATION_RE = re.compile(
    rf"^({_SECS})\s?s\s+(setup|call|teardown)\s+(\S.*?)\s*$"
)
_UNITTEST_STATUS = r"(ok|FAIL|ERROR|skipped\b.*|expected failure|unexpected success)"
_UNITTEST_TIME = rf"(?: \(({_SECS})\s?s\))?"
_UNITTEST_ID = r"\S+ \([^()\n]{1,4096}\)(?: \(.*\))?"
_UNITTEST_LINE_RE = re.compile(
    rf"^(\s*)({_UNITTEST_ID}) \.\.\.(?: {_UNITTEST_STATUS})?{_UNITTEST_TIME}\s*$"
)
_UNITTEST_DOC_RE = re.compile(rf"^(.*?) \.\.\. {_UNITTEST_STATUS}{_UNITTEST_TIME}\s*$")
_UNITTEST_HEADER_RE = re.compile(rf"^(FAIL|ERROR): ({_UNITTEST_ID})\s*$")
_UNITTEST_PENDING_RE = re.compile(rf"^({_UNITTEST_ID})\s*$")
_UNITTEST_DURATION_RE = re.compile(rf"^({_SECS})s\s+(\S+ \(.*\))\s*$")
_UNITTEST_RAN_RE = re.compile(r"^Ran (\d{1,12}) tests? in ")
_FINAL_PYTEST_RE = re.compile(
    r"^=+ .*(?:passed|failed|errors?|skipped|xfailed|xpassed|no tests ran).* in \S+"
)
_XML_START_RE = re.compile(r"^\s*<")
_DTD_RE = re.compile(r"<!(?:DOCTYPE|ENTITY)", re.IGNORECASE)


class InputError(Exception):
    """Raised when an input cannot be read or exceeds a limit (exit code 2)."""


@dataclass
class TestResult:
    """Outcome and time of one test in one run."""

    outcome: str | None = None  # passed/failed/error/skipped/xfail/xpass
    phases: dict[str, float] = field(default_factory=dict)
    inline_seconds: float | None = None
    subtest_failed: bool = False

    @property
    def seconds(self) -> float | None:
        if self.phases:
            return sum(self.phases.values())
        return self.inline_seconds

    @property
    def final_outcome(self) -> str | None:
        if self.subtest_failed and self.outcome in (None, "passed"):
            return "failed"
        return self.outcome


@dataclass
class Run:
    """One test run parsed from a log."""

    source: str
    fmt: str = "unknown"
    tests: dict[str, TestResult] = field(default_factory=dict)
    skipped_summary: dict[str, int] = field(default_factory=dict)  # file -> count
    bad_durations: int = 0
    total_seconds: float | None = None

    def test(self, name: str) -> TestResult:
        res = self.tests.get(name)
        if res is None:
            res = TestResult()
            self.tests[name] = res
        return res


@dataclass
class ParseStats:
    files: int = 0
    lines: int = 0
    ignored_long_lines: int = 0
    control_chars_removed: int = 0
    replacement_chars: int = 0
    names_truncated: int = 0


# --------------------------------------------------------------------- reading


def read_input_safely(path: Path, max_bytes: int) -> tuple[str, int]:
    """Read a regular non-symlink file. Returns (text, replacement char count).

    Invalid UTF-8 is replaced (a log can be cut inside a character); NUL bytes and
    non-regular files are rejected.
    """
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise InputError(
                _("symbolic links are not allowed: {p}").format(p=path.name)
            ) from exc
        if exc.errno == errno.ENOENT:
            raise InputError(_("file not found: {p}").format(p=path.name)) from exc
        raise InputError(_("cannot open input file: {p}").format(p=path.name)) from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise InputError(
                _("input path must be a regular file: {p}").format(p=path.name)
            )
        if st.st_size > max_bytes:
            raise InputError(
                _("input file exceeds size limit: {p}").format(p=path.name)
            )
        chunks: list[bytes] = []
        total = 0
        while True:
            block = os.read(fd, 65536)
            if not block:
                break
            total += len(block)
            if total > max_bytes:
                raise InputError(
                    _("input file exceeds size limit: {p}").format(p=path.name)
                )
            if b"\x00" in block:
                raise InputError(
                    _("binary or NUL-containing file rejected: {p}").format(p=path.name)
                )
            chunks.append(block)
    except OSError as exc:
        raise InputError(_("cannot read input file: {p}").format(p=path.name)) from exc
    finally:
        os.close(fd)
    text = b"".join(chunks).decode("utf-8", errors="replace")
    return text, text.count("\ufffd")


def clean_line(line: str) -> tuple[str, int]:
    """Strip ANSI escapes and control/format characters (BiDi overrides included)."""
    line = _ANSI_RE.sub("", line)
    removed = 0
    kept: list[str] = []
    for ch in line:
        if ch != "\t" and unicodedata.category(ch)[0] == "C":
            removed += 1
            continue
        kept.append(ch)
    return "".join(kept).replace("\t", " "), removed


def _norm_name(name: str, stats: ParseStats) -> str:
    name = " ".join(name.split())
    if len(name) > MAX_NAME_CHARS:
        stats.names_truncated += 1
        name = name[: MAX_NAME_CHARS - 3] + "..."
    return name


def parse_seconds(raw: str) -> float | None:
    """Parse a duration; None for NaN, infinities, negatives and absurd values."""
    try:
        value = float(raw)
    except ValueError:
        return None
    if not math.isfinite(value) or value < 0.0 or value > MAX_SECONDS:
        return None
    return value


_OUTCOME_MAP = {
    "PASSED": "passed",
    "FAILED": "failed",
    "ERROR": "error",
    "SKIPPED": "skipped",
    "XFAIL": "xfail",
    "XPASS": "xpass",
    "ok": "passed",
    "FAIL": "failed",
    "expected failure": "xfail",
    "unexpected success": "xpass",
}


def _unittest_outcome(word: str) -> str:
    if word.startswith("skipped"):
        return "skipped"
    return _OUTCOME_MAP[word]


def _split_subtest(raw_id: str) -> tuple[str, bool]:
    """'test_a (m.C.test_a) (i=1)' -> ('test_a (m.C.test_a)', True)."""
    raw_id = raw_id.strip()
    m = re.match(r"^(.*?\([^()]*\))\s+\(.*\)$", raw_id)
    if m:
        return m.group(1), True
    return raw_id, False


# --------------------------------------------------------------------- parsing


class _TextParser:
    """Line-by-line parser of pytest and unittest text output."""

    def __init__(self, source: str, stats: ParseStats) -> None:
        self.source = source
        self.stats = stats
        self.runs: list[Run] = []
        self.current = Run(source)
        self.ended = False  # current run saw its final summary line
        self.pending: str | None = None  # unittest id whose status is on the next line
        self.in_unittest_durations = False

    def _new_run(self) -> None:
        if self.current.tests or self.current.skipped_summary:
            self.runs.append(self.current)
        self.current = Run(self.source)
        self.ended = False
        self.pending = None
        self.in_unittest_durations = False

    def _touch(self) -> None:
        if self.ended:
            self._new_run()

    def _set_outcome(self, name: str, outcome: str) -> TestResult:
        res = self.current.test(_norm_name(name, self.stats))
        # Within one run a failure is not overwritten by a later "passed" of the same name.
        if res.outcome is None or outcome in FAIL_LIKE or res.outcome not in FAIL_LIKE:
            res.outcome = outcome
        return res

    def _time(self, res: TestResult, raw: str | None, phase: str) -> None:
        if raw is None:
            return
        value = parse_seconds(raw)
        if value is None:
            self.current.bad_durations += 1
        elif phase == "inline":
            res.inline_seconds = value
        else:
            res.phases[phase] = value

    def feed(self, line: str) -> None:
        stripped = line.strip()
        if not stripped:
            return  # a blank line does not end a pending unittest id

        if _PYTEST_SESSION_RE.match(stripped):
            self._new_run()
            self.current.fmt = "pytest"
            return

        m = _PYTEST_DURATION_RE.match(stripped)
        if m:
            self._touch()
            if self.current.fmt == "unknown":
                self.current.fmt = "pytest"
            res = self.current.test(_norm_name(m.group(3), self.stats))
            self._time(res, m.group(1), m.group(2))
            return

        if stripped == "Slowest test durations":
            self.in_unittest_durations = True
            if self.current.fmt == "unknown":
                self.current.fmt = "unittest"
            return
        if self.in_unittest_durations:
            if set(stripped) <= {"-"}:
                return
            m = _UNITTEST_DURATION_RE.match(stripped)
            if m:
                res = self.current.test(_norm_name(m.group(2), self.stats))
                self._time(res, m.group(1), "call")
                return
            self.in_unittest_durations = False

        if _UNITTEST_RAN_RE.match(stripped):
            self.ended = True
            if self.current.fmt == "unknown":
                self.current.fmt = "unittest"
            m = re.search(rf" in ({_NUM})s", stripped)
            if m:
                self.current.total_seconds = parse_seconds(m.group(1))
            return
        if self.current.fmt == "unittest" and (
            stripped.startswith("OK") or stripped.startswith("FAILED (")
        ):
            self.ended = True
            return
        if _FINAL_PYTEST_RE.match(stripped):
            self.ended = True
            m = re.search(rf" in ({_NUM})s", stripped)
            if m:
                self.current.total_seconds = parse_seconds(m.group(1))
            return

        m = _UNITTEST_HEADER_RE.match(stripped)
        if m:
            self._touch()
            if self.current.fmt == "unknown":
                self.current.fmt = "unittest"
            name, is_sub = _split_subtest(m.group(2))
            res = self._set_outcome(name, "failed" if m.group(1) == "FAIL" else "error")
            if is_sub:
                res.subtest_failed = True
            self.pending = None
            return

        if "..." in stripped:
            m = _UNITTEST_LINE_RE.match(line.rstrip())
            if m:
                self._touch()
                indent, raw_id, status, secs = m.groups()
                if self.current.fmt == "unknown":
                    self.current.fmt = "unittest"
                name, is_sub = _split_subtest(raw_id)
                self.pending = None
                if is_sub or indent:
                    res = self.current.test(_norm_name(name, self.stats))
                    if status is not None and _unittest_outcome(status) in FAIL_LIKE:
                        res.subtest_failed = True
                    return
                if status is None:
                    self.pending = (
                        name  # docstring on the next line, or subtests follow
                    )
                    self.current.test(_norm_name(name, self.stats))
                    return
                res = self._set_outcome(name, _unittest_outcome(status))
                self._time(res, secs, "inline")
                return
            if self.pending is not None:
                m = _UNITTEST_DOC_RE.match(stripped)
                pending, self.pending = self.pending, None
                if m:
                    res = self._set_outcome(pending, _unittest_outcome(m.group(2)))
                    self._time(res, m.group(3), "inline")
                    return

        m = _PYTEST_SUMMARY_RE.match(stripped)
        if m:
            self._touch()
            if self.current.fmt == "unknown":
                self.current.fmt = "pytest"
            self._set_outcome(m.group(2), _OUTCOME_MAP[m.group(1)])
            self.pending = None
            return

        m = _PYTEST_SKIPPED_SUMMARY_RE.match(stripped)
        if m:
            key = _norm_name(m.group(2), self.stats)
            count = int(m.group(1))
            self.current.skipped_summary[key] = max(
                count, self.current.skipped_summary.get(key, 0)
            )
            return

        m = _PYTEST_PROGRESS_RE.match(stripped)
        if m and "::" in m.group(1):
            self._touch()
            if self.current.fmt == "unknown":
                self.current.fmt = "pytest"
            self._set_outcome(m.group(1), _OUTCOME_MAP[m.group(2)])
            self.pending = None
            return

        m = _UNITTEST_PENDING_RE.match(stripped)
        if m:
            self._touch()
            self.pending = _split_subtest(m.group(1))[0]
            return
        self.pending = None

    def finish(self) -> list[Run]:
        if self.pending is not None:
            self.current.test(_norm_name(self.pending, self.stats))
            self.pending = None
        if self.current.tests or self.current.skipped_summary or not self.runs:
            self.runs.append(self.current)
        for run in self.runs:
            _resolve_skipped(run)
        return self.runs


def _resolve_skipped(run: Run) -> None:
    """Map pytest '-rA' skipped entries (file:line only) to test ids when unambiguous."""
    for file, count in run.skipped_summary.items():
        module = file[:-3].replace("/", ".") if file.endswith(".py") else file
        candidates = [
            n
            for n, r in run.tests.items()
            if r.outcome is None
            and (
                n.startswith(file + "::")
                or n == module
                or n.startswith(module + ".")
                or n.startswith(module + " ")
                or f"({module}." in n
            )
        ]
        if len(candidates) == count:
            for n in candidates:
                run.tests[n].outcome = "skipped"


def parse_text(text: str, source: str, stats: ParseStats, max_lines: int) -> list[Run]:
    parser = _TextParser(source, stats)
    count = 0
    for raw_line in text.split("\n"):
        count += 1
        if count > max_lines:
            raise InputError(_("input file exceeds line limit: {p}").format(p=source))
        stats.lines += 1
        if len(raw_line) > MAX_LINE_CHARS:
            stats.ignored_long_lines += 1
            parser.pending = None
            continue
        line, removed = clean_line(raw_line)
        stats.control_chars_removed += removed
        parser.feed(line)
    return parser.finish()


def _xml_depth_ok(text: str) -> bool:
    depth = 0
    for m in re.finditer(r"<(/?)[^<>]*?(/?)>", text):
        if m.group(1):
            depth -= 1
        elif not m.group(2) and not m.group(0).startswith(("<?", "<!")):
            depth += 1
            if depth > MAX_XML_DEPTH:
                return False
    return True


def parse_junit(text: str, source: str, stats: ParseStats) -> list[Run]:
    """Parse JUnit XML. A DTD is refused; each <testsuite> holding cases is one run."""
    if _DTD_RE.search(text):
        raise InputError(
            _("JUnit XML with a DTD or entities is rejected: {p}").format(p=source)
        )
    if not _xml_depth_ok(text):
        raise InputError(_("JUnit XML is nested too deeply: {p}").format(p=source))
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise InputError(
            _("JUnit XML is malformed or truncated: {p}").format(p=source)
        ) from exc
    except RecursionError as exc:
        raise InputError(
            _("JUnit XML is nested too deeply: {p}").format(p=source)
        ) from exc
    if root.tag == "testsuites":
        suites = [s for s in root.iter("testsuite") if s.find("testcase") is not None]
    elif root.tag == "testsuite":
        suites = [root]
    else:
        raise InputError(_("not a JUnit XML file: {p}").format(p=source))
    runs: list[Run] = []
    for suite in suites:
        run = Run(source, fmt="junit")
        t = suite.get("time")
        if t is not None:
            run.total_seconds = parse_seconds(t)
        for case in suite.iter("testcase"):
            classname = case.get("classname", "")
            name = case.get("name", "")
            full = f"{classname}::{name}" if classname else name
            res = run.test(_norm_name(full, stats))
            outcome = "passed"
            for child in case:
                if child.tag == "failure":
                    outcome = "failed"
                elif child.tag == "error":
                    outcome = "error"
                elif child.tag == "skipped":
                    outcome = (
                        "xfail" if child.get("type") == "pytest.xfail" else "skipped"
                    )
            if (
                res.outcome is None
                or outcome in FAIL_LIKE
                or res.outcome not in FAIL_LIKE
            ):
                res.outcome = outcome
            raw_time = case.get("time")
            if raw_time is not None:
                value = parse_seconds(raw_time)
                if value is None:
                    run.bad_durations += 1
                else:
                    res.phases["call"] = value
        runs.append(run)
    return runs or [Run(source, fmt="junit")]


def looks_like_xml(text: str) -> bool:
    return bool(_XML_START_RE.match(text.lstrip("\ufeff")[:200]))


# ------------------------------------------------------------------- analysis


@dataclass
class TestStats:
    name: str
    runs_seen: int
    outcomes: list[str | None]
    durations: list[float]
    mean: float | None
    median: float | None
    p95: float | None
    max: float | None
    min: float | None
    total: float | None
    cv: float | None
    spread: float | None
    flaky: bool
    intermittent_skip: bool
    missing_runs: int
    unstable_time: bool

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "runs_seen": self.runs_seen,
            "outcomes": [o if o is not None else "unknown" for o in self.outcomes],
            "timed_runs": len(self.durations),
            "mean_s": _r(self.mean),
            "median_s": _r(self.median),
            "p95_s": _r(self.p95),
            "max_s": _r(self.max),
            "min_s": _r(self.min),
            "total_s": _r(self.total),
            "cv": _r(self.cv, 3),
            "max_over_min": _r(self.spread, 2),
            "flaky": self.flaky,
            "intermittent_skip": self.intermittent_skip,
            "missing_runs": self.missing_runs,
            "unstable_time": self.unstable_time,
        }


def _r(value: float | None, digits: int = 3) -> float | None:
    if value is None or not math.isfinite(value):
        return None
    return round(value, digits)


def percentile(values: Sequence[float], p: float) -> float | None:
    """Linear-interpolation percentile (the inclusive method of statistics)."""
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    pos = (len(ordered) - 1) * (p / 100.0)
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return ordered[lo]
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)


def median(values: Sequence[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2.0


def analyse(
    runs: Sequence[Run], *, cv_threshold: float, unstable_ratio: float
) -> list[TestStats]:
    names: dict[str, None] = {}
    for run in runs:
        for name in run.tests:
            names.setdefault(name, None)
    if len(names) > MAX_TESTS:
        raise InputError(_("too many distinct tests (limit {n})").format(n=MAX_TESTS))
    multi = len(runs) >= 2
    result: list[TestStats] = []
    for name in names:
        outcomes: list[str | None] = []
        durations: list[float] = []
        seen = 0
        for run in runs:
            res = run.tests.get(name)
            if res is None:
                outcomes.append(None)
                continue
            seen += 1
            outcomes.append(res.final_outcome)
            secs = res.seconds
            if secs is not None:
                durations.append(secs)
        present = [o for o in outcomes if o is not None]
        kinds: set[str] = set()
        for o in present:
            if o in PASS_LIKE:
                kinds.add("pass")
            elif o in FAIL_LIKE:
                kinds.add("fail")
        flaky = multi and kinds == {"pass", "fail"}
        skipped = sum(1 for o in present if o == "skipped")
        intermittent = multi and 0 < skipped < len(present)
        mean = sum(durations) / len(durations) if durations else None
        cv: float | None = None
        spread: float | None = None
        if len(durations) >= 2 and mean is not None:
            var = sum((d - mean) ** 2 for d in durations) / (len(durations) - 1)
            sd = math.sqrt(var)
            cv = sd / mean if mean > 0 else 0.0
            lo = min(durations)
            spread = (
                max(durations) / lo
                if lo > 0
                else (math.inf if max(durations) > 0 else 1.0)
            )
        unstable_time = (
            cv is not None
            and cv >= cv_threshold
            and spread is not None
            and spread >= unstable_ratio
        )
        result.append(
            TestStats(
                name=name,
                runs_seen=seen,
                outcomes=outcomes,
                durations=durations,
                mean=mean,
                median=median(durations),
                p95=percentile(durations, 95.0),
                max=max(durations) if durations else None,
                min=min(durations) if durations else None,
                total=sum(durations) if durations else None,
                cv=cv,
                spread=spread,
                flaky=flaky,
                intermittent_skip=intermittent,
                missing_runs=len(runs) - seen,
                unstable_time=unstable_time,
            )
        )
    return result


def rank_slowest(stats: Sequence[TestStats], top: int) -> list[TestStats]:
    timed = [s for s in stats if s.mean is not None]
    timed.sort(key=lambda s: (-(s.mean or 0.0), -(s.max or 0.0), s.name))
    return timed[:top]


# -------------------------------------------------------------------- reports


def _fmt(value: float | None, digits: int = 3) -> str:
    if value is None:
        return "-"
    if math.isinf(value):
        return "inf"
    return f"{value:.{digits}f}"


def _cell(name: str) -> str:
    return name.replace("|", "\\|").replace("`", "'")


def _outcome_letters(outcomes: Sequence[object]) -> str:
    table = {
        "passed": "P",
        "failed": "F",
        "error": "E",
        "skipped": "S",
        "xfail": "x",
        "xpass": "X",
        "unknown": ".",
    }
    return "".join(table.get(str(o), "?") for o in outcomes)


def build_report(
    runs: Sequence[Run],
    stats: Sequence[TestStats],
    parse_stats: ParseStats,
    *,
    top: int,
    slow_threshold: float | None,
    fail_on: str,
) -> dict[str, object]:
    slowest = rank_slowest(stats, top)
    flaky = sorted((s for s in stats if s.flaky), key=lambda s: s.name)
    skips = sorted((s for s in stats if s.intermittent_skip), key=lambda s: s.name)
    timing = sorted(
        (s for s in stats if s.unstable_time), key=lambda s: (-(s.cv or 0.0), s.name)
    )
    over = (
        sorted(
            (s for s in stats if s.max is not None and s.max >= slow_threshold),
            key=lambda s: (-(s.max or 0.0), s.name),
        )
        if slow_threshold is not None
        else []
    )
    findings: list[str] = []
    if flaky:
        findings.append("flaky")
    if skips:
        findings.append("intermittent_skip")
    if over:
        findings.append("slow_threshold")
    if not stats:
        findings.append("no_tests")
    if fail_on == "never":
        exit_code = 0
    elif fail_on == "any":
        exit_code = 1 if findings else 0
    else:
        exit_code = 1 if (flaky or skips) else 0
    total_time = sum(s.total or 0.0 for s in stats)
    slow_share: float | None = None
    if total_time > 0 and slowest:
        slow_share = sum(s.total or 0.0 for s in slowest) / total_time
    return {
        "tool": DOMAIN,
        "runs": [
            {
                "source": run.source,
                "format": run.fmt,
                "tests": len(run.tests),
                "timed_tests": sum(
                    1 for t in run.tests.values() if t.seconds is not None
                ),
                "bad_durations": run.bad_durations,
            }
            for run in runs
        ],
        "run_count": len(runs),
        "test_count": len(stats),
        "timed_test_count": sum(1 for s in stats if s.mean is not None),
        "total_test_seconds": _r(total_time),
        "top": top,
        "top_share_of_time": _r(slow_share, 4),
        "slowest": [s.to_dict() for s in slowest],
        "flaky": [s.to_dict() for s in flaky],
        "intermittent_skips": [s.to_dict() for s in skips],
        "unstable_timing": [s.to_dict() for s in timing],
        "slow_threshold_s": slow_threshold,
        "over_slow_threshold": [s.to_dict() for s in over],
        "always_failing": sorted(
            s.name
            for s in stats
            if any(o in FAIL_LIKE for o in s.outcomes if o)
            and not any(o in PASS_LIKE for o in s.outcomes if o)
        ),
        "parse": {
            "files": parse_stats.files,
            "lines": parse_stats.lines,
            "ignored_long_lines": parse_stats.ignored_long_lines,
            "control_chars_removed": parse_stats.control_chars_removed,
            "replacement_chars": parse_stats.replacement_chars,
            "names_truncated": parse_stats.names_truncated,
            "bad_durations": sum(r.bad_durations for r in runs),
        },
        "findings": findings,
        "fail_on": fail_on,
        "exit_code": exit_code,
    }


def render_markdown(report: Mapping[str, object]) -> str:
    runs = report["runs"]
    assert isinstance(runs, list)
    lines = [
        _("# Test time report"),
        "",
        _("Runs: {runs}; distinct tests: {tests}; tests with a time: {timed}").format(
            runs=report["run_count"],
            tests=report["test_count"],
            timed=report["timed_test_count"],
        ),
        "",
        "| # | "
        + _("Run source")
        + " | "
        + _("Format")
        + " | "
        + _("Tests")
        + " | "
        + _("Timed")
        + " |",
        "| ---: | --- | --- | ---: | ---: |",
    ]
    for i, run in enumerate(runs, 1):
        lines.append(
            f"| {i} | {_cell(str(run['source']))} | {run['format']} | {run['tests']} | "
            f"{run['timed_tests']} |"
        )
    lines += [
        "",
        _("## Slowest tests (top {n}, by mean time)").format(n=report["top"]),
        "",
    ]
    slowest = report["slowest"]
    assert isinstance(slowest, list)
    if slowest:
        lines += [
            "| # | "
            + _("Test")
            + " | "
            + _("Runs")
            + " | "
            + _("Mean s")
            + " | "
            + _("Median s")
            + " | p95 s | "
            + _("Max s")
            + " | "
            + _("Total s")
            + " |",
            "| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        for i, s in enumerate(slowest, 1):
            lines.append(
                f"| {i} | {_cell(s['name'])} | {s['timed_runs']} | {_fmt(s['mean_s'])} | "
                f"{_fmt(s['median_s'])} | {_fmt(s['p95_s'])} | {_fmt(s['max_s'])} | "
                f"{_fmt(s['total_s'])} |"
            )
        share = report["top_share_of_time"]
        if isinstance(share, float):
            lines += [
                "",
                _("These tests take {pct}% of the summed test time.").format(
                    pct=round(share * 100.0, 1)
                ),
            ]
    else:
        lines.append(
            _("No test times found (run pytest with --durations=0 or use JUnit XML).")
        )

    def section(title: str, key: str) -> None:
        items = report[key]
        assert isinstance(items, list)
        lines.extend(["", title, ""])
        if not items:
            lines.append(_("None found."))
            return
        lines.extend(
            [
                "| "
                + _("Test")
                + " | "
                + _("Outcomes per run")
                + " | "
                + _("Mean s")
                + " | "
                + _("CV")
                + " | "
                + _("Max/min")
                + " |",
                "| --- | --- | ---: | ---: | ---: |",
            ]
        )
        for s in items:
            lines.append(
                f"| {_cell(s['name'])} | {_outcome_letters(s['outcomes'])} | "
                f"{_fmt(s['mean_s'])} | {_fmt(s['cv'], 2)} | {_fmt(s['max_over_min'], 1)} |"
            )

    section(_("## Unstable tests: outcome differs between runs"), "flaky")
    section(_("## Sometimes skipped"), "intermittent_skips")
    section(_("## Unstable timing"), "unstable_timing")
    if report["slow_threshold_s"] is not None:
        section(
            _("## Slower than {t} s").format(t=report["slow_threshold_s"]),
            "over_slow_threshold",
        )
    run_count = report["run_count"]
    if isinstance(run_count, int) and run_count < 2:
        lines += [
            "",
            _("Only one run: unstable tests can be found with two or more runs."),
        ]
    always = report["always_failing"]
    assert isinstance(always, list)
    if always:
        lines += ["", _("## Failing in every run where seen"), ""]
        lines += [f"- {_cell(str(n))}" for n in always]
    parse = report["parse"]
    assert isinstance(parse, dict)
    lines += [
        "",
        _(
            "Parsing: files {files}, lines {lines}, long lines ignored {long}, control "
            "characters removed {ctrl}, replacement characters {repl}, bad durations {bad}"
        ).format(
            files=parse["files"],
            lines=parse["lines"],
            long=parse["ignored_long_lines"],
            ctrl=parse["control_chars_removed"],
            repl=parse["replacement_chars"],
            bad=parse["bad_durations"],
        ),
        _(
            "Legend: P passed, F failed, E error, S skipped, x xfail, X xpass, . not seen."
        ),
    ]
    findings = report["findings"]
    assert isinstance(findings, list)
    if findings:
        lines.append(_("Result: findings: {f}").format(f=", ".join(findings)))
    else:
        lines.append(_("Result: OK (no findings)"))
    return "\n".join(lines)


# ------------------------------------------------------------------------ CLI


def enabled(env: Mapping[str, str] | None = None, cli_enable: bool = False) -> bool:
    if cli_enable:
        return True
    source = os.environ if env is None else env
    return source.get(ENV_FLAG) == "1"


class _StrictParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        print(f"{DOMAIN}: {message}", file=sys.stderr)
        raise SystemExit(2)


def _bounded_int(lo: int, hi: int):
    def convert(raw: str) -> int:
        if not re.fullmatch(r"\d{1,12}", raw):
            raise argparse.ArgumentTypeError("expected a non-negative integer")
        val = int(raw)
        if not (lo <= val <= hi):
            raise argparse.ArgumentTypeError(f"must be between {lo} and {hi}")
        return val

    return convert


def _bounded_float(lo: float, hi: float, lo_open: bool = False):
    def convert(raw: str) -> float:
        if len(raw) > 32:
            raise argparse.ArgumentTypeError("number too long")
        try:
            val = float(raw)
        except ValueError as exc:
            raise argparse.ArgumentTypeError("expected a number") from exc
        if not math.isfinite(val) or val > hi or val < lo or (lo_open and val == lo):
            raise argparse.ArgumentTypeError(f"must be between {lo} and {hi}")
        return val

    return convert


def build_parser() -> argparse.ArgumentParser:
    parser = _StrictParser(
        prog="test_time_report.py",
        description=_(
            "Show the slowest and the unstable tests from saved unittest/pytest output "
            "of one or more runs."
        ),
        allow_abbrev=False,
    )
    parser.add_argument(
        "logs", nargs="*", metavar="LOG", help=_("Output of one test run.")
    )
    parser.add_argument(
        "--enable",
        action="store_true",
        help=_("Enable the tool without setting {flag}=1.").format(flag=ENV_FLAG),
    )
    parser.add_argument(
        "--json", action="store_true", help=_("Print the report as JSON.")
    )
    parser.add_argument(
        "--top",
        type=_bounded_int(1, HARD_MAX_TOP),
        default=DEFAULT_TOP,
        help=_("How many slowest tests to list (default: 10)."),
    )
    parser.add_argument(
        "--slow-threshold",
        type=_bounded_float(0.0, MAX_SECONDS, lo_open=True),
        default=None,
        metavar="SECONDS",
        help=_("List tests whose slowest run took at least SECONDS."),
    )
    parser.add_argument(
        "--cv-threshold",
        type=_bounded_float(0.0, 1000.0),
        default=DEFAULT_CV_THRESHOLD,
        help=_(
            "Coefficient of variation from which timing is unstable (default: 0.5)."
        ),
    )
    parser.add_argument(
        "--unstable-ratio",
        type=_bounded_float(1.0, 1e6),
        default=DEFAULT_UNSTABLE_RATIO,
        help=_("Max/min time ratio from which timing is unstable (default: 3.0)."),
    )
    parser.add_argument(
        "--fail-on",
        choices=("unstable", "any", "never"),
        default="unstable",
        help=_(
            "When to exit 1: unstable (flaky or sometimes skipped; default), "
            "any (also slow threshold and no tests), never."
        ),
    )
    parser.add_argument(
        "--format",
        choices=("auto", "pytest", "unittest", "junit"),
        default="auto",
        help=_("Input format (default: auto-detect)."),
    )
    parser.add_argument(
        "--max-bytes",
        type=_bounded_int(1, HARD_MAX_BYTES),
        default=DEFAULT_MAX_BYTES,
        help=_("Maximum bytes per input file."),
    )
    parser.add_argument(
        "--max-lines",
        type=_bounded_int(1, HARD_MAX_LINES),
        default=DEFAULT_MAX_LINES,
        help=_("Maximum lines per input file."),
    )
    parser.add_argument(
        "--max-files",
        type=_bounded_int(1, HARD_MAX_FILES),
        default=DEFAULT_MAX_FILES,
        help=_("Maximum number of input files."),
    )
    return parser


def load_runs(
    paths: Sequence[str], *, max_bytes: int, max_lines: int, fmt: str
) -> tuple[list[Run], ParseStats]:
    stats = ParseStats()
    runs: list[Run] = []
    seen_files: set[tuple[int, int]] = set()
    for raw in paths:
        path = Path(raw)
        text, repl = read_input_safely(path, max_bytes)
        st = os.stat(path)
        key = (st.st_dev, st.st_ino)
        if key in seen_files:
            raise InputError(_("the same file is given twice: {p}").format(p=path.name))
        seen_files.add(key)
        stats.files += 1
        stats.replacement_chars += repl
        kind = fmt
        if kind == "auto":
            kind = "junit" if looks_like_xml(text) else "text"
        elif kind == "junit" and not looks_like_xml(text):
            raise InputError(_("not a JUnit XML file: {p}").format(p=path.name))
        if kind == "junit":
            runs.extend(parse_junit(text, path.name, stats))
        else:
            parsed = parse_text(text, path.name, stats, max_lines)
            if kind in ("pytest", "unittest"):
                for run in parsed:
                    if run.fmt == "unknown":
                        run.fmt = kind
            runs.extend(parsed)
        if len(runs) > MAX_RUNS:
            raise InputError(_("too many runs (limit {n})").format(n=MAX_RUNS))
    return runs, stats


def main(
    argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None
) -> int:
    given = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    if any(a in ("-h", "--help") for a in given):
        try:
            parser.parse_args(given)
        except SystemExit as exc:
            return int(exc.code) if isinstance(exc.code, int) else 0
    try:
        args = parser.parse_args(given)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2

    if not enabled(env, cli_enable=args.enable):
        print(
            _("{d}: switched off. Set {flag}=1 or pass --enable to run.").format(
                d=DOMAIN, flag=ENV_FLAG
            ),
            file=sys.stderr,
        )
        return 2
    if not args.logs:
        print(f"{DOMAIN}: " + _("no input files given"), file=sys.stderr)
        return 2
    if len(args.logs) > args.max_files:
        print(
            f"{DOMAIN}: "
            + _("too many input files (limit {n})").format(n=args.max_files),
            file=sys.stderr,
        )
        return 2
    try:
        runs, parse_stats = load_runs(
            args.logs,
            max_bytes=args.max_bytes,
            max_lines=args.max_lines,
            fmt=args.format,
        )
        stats = analyse(
            runs, cv_threshold=args.cv_threshold, unstable_ratio=args.unstable_ratio
        )
    except InputError as exc:
        print(f"{DOMAIN}: {exc}", file=sys.stderr)
        return 2
    except RecursionError:
        print(f"{DOMAIN}: " + _("input is nested too deeply"), file=sys.stderr)
        return 2

    report = build_report(
        runs,
        stats,
        parse_stats,
        top=args.top,
        slow_threshold=args.slow_threshold,
        fail_on=args.fail_on,
    )
    try:
        if args.json:
            print(
                json.dumps(
                    report, indent=2, sort_keys=True, ensure_ascii=True, allow_nan=False
                )
            )
        else:
            print(render_markdown(report))
    except BrokenPipeError:
        return 0
    code = report["exit_code"]
    return code if isinstance(code, int) else 0


if __name__ == "__main__":
    raise SystemExit(main())
