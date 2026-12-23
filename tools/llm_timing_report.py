#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Parse llama-server logs and report LLM timing metrics and before/after diffs (D211).

Extracts prompt evaluation speed (tok/s), generation speed (tok/s), time to first
token (TTFT, ms), and KV prompt cache reuse share (%) from synthetic or recorded
``llama-server`` logs in any of these formats:

1. Classic / verbose ``llama_perf_context_print`` / ``llama_print_timings`` blocks,
   optionally preceded by ``slot update_slots`` or ``slot launch_slot_`` cache lines.
2. Modern ``llama-server`` single-line ``slot print_timing`` / ``srv log_server_r``
   key-value timing lines.
3. JSON Lines (``llama-server --log-format json`` or JSONL captures containing
   top-level or nested ``timings`` objects).

TTFT formula:
    When a log entry provides an explicit ``ttft_ms`` field, it is used directly.
    Otherwise ``ttft_ms = prompt_ms + (predicted_ms / predicted_n)`` when
    ``predicted_n > 0``, or ``prompt_ms`` when ``predicted_n == 0``.

Stdlib only, Python 3.11+, no network, no root.
Switched off by default unless ``VILNA_LLM_TIMING_REPORT=1`` or ``--enable``.

Exit codes:
    0 - success (and no regression above threshold in ``compare`` mode)
    1 - regression above threshold in ``compare`` mode, or zero timing records
        when ``--require-records`` is set
    2 - usage error, feature flag off, or unreadable/invalid/oversized input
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
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True

DOMAIN = "llm_timing_report"
ENV_FLAG = "VILNA_LLM_TIMING_REPORT"

_ = gettext.translation(DOMAIN, fallback=True).gettext

DEFAULT_MAX_BYTES = 16 * 1024 * 1024  # 16 MiB
HARD_MAX_BYTES = 64 * 1024 * 1024  # 64 MiB
DEFAULT_MAX_LINES = 200_000
HARD_MAX_LINES = 1_000_000
MAX_LINE_BYTES = 64 * 1024  # 64 KiB per line
MAX_JSON_DEPTH = 16

DEFAULT_MAX_TOK_S_DROP_PCT = 5.0
DEFAULT_MAX_TTFT_INCREASE_PCT = 10.0
DEFAULT_MAX_CACHE_DROP_PP = 5.0

# Regexes are bounded to avoid catastrophic backtracking on hostile lines.
_SLOT_ID_RE = re.compile(r"\bid\s+(\d+)\b")
_TASK_ID_RE = re.compile(r"\btask\s+(\d+)\b")

_SLOT_CACHE_PROCESSED_RE = re.compile(
    r"\bn_past\s*=\s*(\d+).*?\bn_prompt_tokens\s*=\s*(\d+)"
    r".*?\bn_prompt_tokens_processed\s*=\s*(\d+)"
)
_SLOT_CACHE_EXPLICIT_RE = re.compile(
    r"\bn_prompt_tokens_cache\s*=\s*(\d+).*?\bn_prompt_tokens_processed\s*=\s*(\d+)"
)
_KV_RE = re.compile(
    r"\b(cache_n|prompt_n|prompt_ms|predicted_n|predicted_ms|ttft_ms)\s*=\s*([+-]?[0-9.eE+-]+)"
)

_PROMPT_EVAL_RE = re.compile(
    r"(?:llama_perf_context_print|llama_print_timings|slot\s+print_timing)?[:\s]*"
    r"prompt\s+eval\s+time\s*=\s*([+-]?[0-9.]+)\s*ms\s*/\s*(\d+)\s*(?:tokens|runs)"
)
_GEN_EVAL_RE = re.compile(
    r"(?:llama_perf_context_print|llama_print_timings)?[:\s]*"
    r"(?<!prompt\s)eval\s+time\s*=\s*([+-]?[0-9.]+)\s*ms\s*/\s*(\d+)\s*(?:runs|tokens)"
)
_TOTAL_TIME_RE = re.compile(
    r"(?:llama_perf_context_print|llama_print_timings)?[:\s]*"
    r"total\s+time\s*=\s*([+-]?[0-9.]+)\s*ms"
)


class InputError(Exception):
    """Raised when an input file cannot be safely read or validated."""


@dataclass(frozen=True)
class TimingRecord:
    """One completed inference timing entry extracted from a llama-server log."""

    prompt_n: int
    prompt_ms: float
    predicted_n: int
    predicted_ms: float
    cache_n: int | None = None
    explicit_ttft_ms: float | None = None
    slot_id: int | None = None
    task_id: int | None = None
    source_format: str = "classic"

    @property
    def prompt_tok_s(self) -> float | None:
        if self.prompt_n <= 0 or self.prompt_ms <= 0.0:
            return None
        return self.prompt_n / (self.prompt_ms / 1000.0)

    @property
    def gen_tok_s(self) -> float | None:
        if self.predicted_n <= 0 or self.predicted_ms <= 0.0:
            return None
        return self.predicted_n / (self.predicted_ms / 1000.0)

    @property
    def ttft_ms(self) -> float:
        if self.explicit_ttft_ms is not None:
            return self.explicit_ttft_ms
        if self.predicted_n > 0 and self.predicted_ms > 0.0:
            return self.prompt_ms + (self.predicted_ms / self.predicted_n)
        return self.prompt_ms

    @property
    def cache_share(self) -> float | None:
        if self.cache_n is None:
            return None
        total = self.cache_n + self.prompt_n
        if total <= 0:
            return None
        return self.cache_n / total


@dataclass(frozen=True)
class ParseStats:
    """Summary of raw log parsing."""

    lines_read: int
    malformed_lines: int
    oversized_lines: int
    formats_seen: tuple[str, ...]


@dataclass(frozen=True)
class LogSummary:
    """Aggregated timing metrics for one llama-server log."""

    requests: int
    total_prompt_tokens: int
    total_predicted_tokens: int
    total_cached_tokens: int
    cache_records: int
    gen_tok_s_weighted: float | None
    gen_tok_s_p50: float | None
    gen_tok_s_mean: float | None
    prompt_tok_s_weighted: float | None
    prompt_tok_s_p50: float | None
    ttft_ms_p50: float | None
    ttft_ms_p95: float | None
    ttft_ms_mean: float | None
    ttft_ms_min: float | None
    ttft_ms_max: float | None
    cache_share_weighted: float | None
    cache_share_mean: float | None
    parse_stats: ParseStats

    def to_dict(self) -> dict[str, Any]:
        return {
            "requests": self.requests,
            "total_prompt_tokens": self.total_prompt_tokens,
            "total_predicted_tokens": self.total_predicted_tokens,
            "total_cached_tokens": self.total_cached_tokens,
            "cache_records": self.cache_records,
            "gen_tok_s_weighted": _round_opt(self.gen_tok_s_weighted, 2),
            "gen_tok_s_p50": _round_opt(self.gen_tok_s_p50, 2),
            "gen_tok_s_mean": _round_opt(self.gen_tok_s_mean, 2),
            "prompt_tok_s_weighted": _round_opt(self.prompt_tok_s_weighted, 2),
            "prompt_tok_s_p50": _round_opt(self.prompt_tok_s_p50, 2),
            "ttft_ms_p50": _round_opt(self.ttft_ms_p50, 2),
            "ttft_ms_p95": _round_opt(self.ttft_ms_p95, 2),
            "ttft_ms_mean": _round_opt(self.ttft_ms_mean, 2),
            "ttft_ms_min": _round_opt(self.ttft_ms_min, 2),
            "ttft_ms_max": _round_opt(self.ttft_ms_max, 2),
            "cache_share_weighted_pct": _round_pct(self.cache_share_weighted),
            "cache_share_mean_pct": _round_pct(self.cache_share_mean),
            "parse_stats": {
                "lines_read": self.parse_stats.lines_read,
                "malformed_lines": self.parse_stats.malformed_lines,
                "oversized_lines": self.parse_stats.oversized_lines,
                "formats_seen": list(self.parse_stats.formats_seen),
            },
        }


@dataclass(frozen=True)
class MetricComparison:
    """Before/after comparison for one metric."""

    name: str
    unit: str
    before: float | None
    after: float | None
    delta: float | None
    pct_change: float | None
    higher_is_better: bool
    status: str  # "OK", "IMPROVED", "REGRESSION", "N/A"

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "unit": self.unit,
            "before": _round_opt(self.before, 2),
            "after": _round_opt(self.after, 2),
            "delta": _round_opt(self.delta, 2),
            "pct_change": _round_opt(self.pct_change, 2),
            "higher_is_better": self.higher_is_better,
            "status": self.status,
        }


@dataclass(frozen=True)
class ComparisonReport:
    """Full before/after comparison result."""

    before: LogSummary
    after: LogSummary
    metrics: tuple[MetricComparison, ...]
    regressions: tuple[str, ...]

    @property
    def has_regression(self) -> bool:
        return bool(self.regressions)

    def to_dict(self) -> dict[str, Any]:
        return {
            "before": self.before.to_dict(),
            "after": self.after.to_dict(),
            "metrics": [m.to_dict() for m in self.metrics],
            "regressions": list(self.regressions),
            "has_regression": self.has_regression,
        }


def enabled(env: Mapping[str, str] | None = None, cli_enable: bool = False) -> bool:
    """Return True when the tool is explicitly enabled via env flag or CLI switch."""
    if cli_enable:
        return True
    source = os.environ if env is None else env
    return source.get(ENV_FLAG) == "1"


def _round_opt(value: float | None, digits: int) -> float | None:
    if value is None or not math.isfinite(value):
        return None
    return round(value, digits)


def _round_pct(ratio: float | None) -> float | None:
    if ratio is None or not math.isfinite(ratio):
        return None
    return round(ratio * 100.0, 2)


def _finite_nonneg_float(raw: Any) -> float | None:
    if isinstance(raw, bool):
        return None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(val) or val < 0.0:
        return None
    return val


def _nonneg_int(raw: Any) -> int | None:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw if raw >= 0 else None
    if isinstance(raw, float):
        if math.isfinite(raw) and raw >= 0.0 and raw.is_integer():
            return int(raw)
        return None
    if isinstance(raw, str) and raw.isdigit():
        return int(raw)
    return None


def _percentile(values: Sequence[float], p: float) -> float | None:
    """Linear-interpolation percentile for a non-empty sequence of finite floats."""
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
    frac = pos - lo
    return ordered[lo] * (1.0 - frac) + ordered[hi] * frac


def _check_json_depth(text: str, max_depth: int = MAX_JSON_DEPTH) -> bool:
    """Return False if JSON nesting exceeds max_depth (before json.loads)."""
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
            continue
        if ch == '"':
            in_string = True
        elif ch in "{[":
            depth += 1
            if depth > max_depth:
                return False
        elif ch in "}]":
            depth -= 1
    return True


def read_log_safely(
    path: Path,
    *,
    max_bytes: int = DEFAULT_MAX_BYTES,
) -> str:
    """Open and read a regular non-symlink UTF-8 log file with strict safety limits."""
    if max_bytes <= 0 or max_bytes > HARD_MAX_BYTES:
        raise InputError(_("max-bytes limit out of range"))

    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise InputError(_("symbolic links are not allowed")) from exc
        if exc.errno == errno.ENOENT:
            raise InputError(_("file not found")) from exc
        raise InputError(_("cannot open input file")) from exc

    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise InputError(_("input path must be a regular file"))
        if st.st_size > max_bytes:
            raise InputError(_("input file exceeds size limit"))

        chunks: list[bytes] = []
        total = 0
        with os.fdopen(fd, "rb") as fh:
            fd = -1  # owned by fh now
            while True:
                block = fh.read(65536)
                if not block:
                    break
                total += len(block)
                if total > max_bytes:
                    raise InputError(_("input file exceeds size limit"))
                if b"\x00" in block:
                    raise InputError(_("binary or NUL-containing file rejected"))
                chunks.append(block)
    finally:
        if fd >= 0:
            os.close(fd)

    raw = b"".join(chunks)
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise InputError(_("input file is not valid UTF-8")) from exc


def _parse_json_timing(line: str) -> tuple[TimingRecord | None, bool]:
    """Parse one JSON log line. Returns (record_or_none, is_malformed)."""
    if not _check_json_depth(line):
        return None, True
    try:
        obj = json.loads(line)
    except (ValueError, RecursionError):
        return None, True
    if not isinstance(obj, dict):
        return None, True

    timings: dict[str, Any] = obj
    nested = obj.get("timings")
    if isinstance(nested, dict):
        timings = nested

    has_timing_keys = any(
        k in timings for k in ("prompt_ms", "predicted_ms", "prompt_n", "predicted_n")
    )
    if not has_timing_keys:
        return None, False

    prompt_n = _nonneg_int(timings.get("prompt_n"))
    prompt_ms = _finite_nonneg_float(timings.get("prompt_ms"))
    predicted_n = _nonneg_int(timings.get("predicted_n"))
    predicted_ms = _finite_nonneg_float(timings.get("predicted_ms"))

    if prompt_n is None or prompt_ms is None or predicted_n is None or predicted_ms is None:
        return None, True

    cache_n: int | None = None
    if "cache_n" in timings and timings["cache_n"] is not None:
        cache_n = _nonneg_int(timings["cache_n"])
        if cache_n is None:
            return None, True
    elif "cache_n" in obj and obj["cache_n"] is not None:
        cache_n = _nonneg_int(obj["cache_n"])
        if cache_n is None:
            return None, True

    explicit_ttft: float | None = None
    if "ttft_ms" in timings and timings["ttft_ms"] is not None:
        explicit_ttft = _finite_nonneg_float(timings["ttft_ms"])
        if explicit_ttft is None:
            return None, True
    elif "ttft_ms" in obj and obj["ttft_ms"] is not None:
        explicit_ttft = _finite_nonneg_float(obj["ttft_ms"])
        if explicit_ttft is None:
            return None, True

    slot_id = _nonneg_int(obj.get("id_slot"))
    task_id = _nonneg_int(obj.get("id_task"))

    return (
        TimingRecord(
            prompt_n=prompt_n,
            prompt_ms=prompt_ms,
            predicted_n=predicted_n,
            predicted_ms=predicted_ms,
            cache_n=cache_n,
            explicit_ttft_ms=explicit_ttft,
            slot_id=slot_id,
            task_id=task_id,
            source_format="jsonl",
        ),
        False,
    )


def _parse_kv_timing(line: str) -> tuple[TimingRecord | None, bool]:
    """Parse a single-line llama-server KV timing entry (e.g. prompt_n=... predicted_ms=...)."""
    pairs = dict(_KV_RE.findall(line))
    if not pairs:
        return None, False
    required = ("prompt_n", "prompt_ms", "predicted_n", "predicted_ms")
    if not all(k in pairs for k in required):
        if len(pairs) >= 2:
            return None, True
        return None, False

    prompt_n = _nonneg_int(pairs["prompt_n"])
    prompt_ms = _finite_nonneg_float(pairs["prompt_ms"])
    predicted_n = _nonneg_int(pairs["predicted_n"])
    predicted_ms = _finite_nonneg_float(pairs["predicted_ms"])
    if prompt_n is None or prompt_ms is None or predicted_n is None or predicted_ms is None:
        return None, True

    cache_n: int | None = None
    if "cache_n" in pairs:
        cache_n = _nonneg_int(pairs["cache_n"])
        if cache_n is None:
            return None, True

    explicit_ttft: float | None = None
    if "ttft_ms" in pairs:
        explicit_ttft = _finite_nonneg_float(pairs["ttft_ms"])
        if explicit_ttft is None:
            return None, True

    slot_match = _SLOT_ID_RE.search(line)
    task_match = _TASK_ID_RE.search(line)
    return (
        TimingRecord(
            prompt_n=prompt_n,
            prompt_ms=prompt_ms,
            predicted_n=predicted_n,
            predicted_ms=predicted_ms,
            cache_n=cache_n,
            explicit_ttft_ms=explicit_ttft,
            slot_id=int(slot_match.group(1)) if slot_match else None,
            task_id=int(task_match.group(1)) if task_match else None,
            source_format="kv",
        ),
        False,
    )


def parse_log_text(
    text: str,
    *,
    max_lines: int = DEFAULT_MAX_LINES,
) -> tuple[list[TimingRecord], ParseStats]:
    """Parse llama-server log text into TimingRecords and ParseStats."""
    if max_lines <= 0 or max_lines > HARD_MAX_LINES:
        raise InputError(_("max-lines limit out of range"))

    records: list[TimingRecord] = []
    formats_seen: set[str] = set()
    malformed = 0
    oversized = 0
    lines_read = 0

    pending_cache_n: int | None = None
    pending_slot_id: int | None = None
    pending_task_id: int | None = None
    pending_prompt_ms: float | None = None
    pending_prompt_n: int | None = None

    for raw_line in text.splitlines():
        lines_read += 1
        if lines_read > max_lines:
            raise InputError(_("input file exceeds line limit"))
        if len(raw_line.encode("utf-8")) > MAX_LINE_BYTES:
            oversized += 1
            continue

        line = raw_line.strip()
        if not line:
            continue

        # 1. JSON Lines format
        if line.startswith("{"):
            rec, bad = _parse_json_timing(line)
            if bad:
                malformed += 1
            elif rec is not None:
                records.append(rec)
                formats_seen.add(rec.source_format)
            continue

        # 2. Single-line KV timing format
        if "prompt_ms=" in line or "predicted_ms=" in line or "prompt_ms =" in line:
            rec, bad = _parse_kv_timing(line)
            if bad:
                malformed += 1
            elif rec is not None:
                records.append(rec)
                formats_seen.add(rec.source_format)
            continue

        # 3. Classic slot cache metadata lines
        m_explicit = _SLOT_CACHE_EXPLICIT_RE.search(line)
        if m_explicit:
            pending_cache_n = int(m_explicit.group(1))
            s_m = _SLOT_ID_RE.search(line)
            t_m = _TASK_ID_RE.search(line)
            pending_slot_id = int(s_m.group(1)) if s_m else pending_slot_id
            pending_task_id = int(t_m.group(1)) if t_m else pending_task_id
            continue

        m_proc = _SLOT_CACHE_PROCESSED_RE.search(line)
        if m_proc:
            n_prompt_total = int(m_proc.group(2))
            n_processed = int(m_proc.group(3))
            if n_prompt_total >= n_processed:
                pending_cache_n = n_prompt_total - n_processed
            else:
                malformed += 1
                pending_cache_n = None
            s_m = _SLOT_ID_RE.search(line)
            t_m = _TASK_ID_RE.search(line)
            pending_slot_id = int(s_m.group(1)) if s_m else pending_slot_id
            pending_task_id = int(t_m.group(1)) if t_m else pending_task_id
            continue

        if "print_timing" in line:
            s_m = _SLOT_ID_RE.search(line)
            t_m = _TASK_ID_RE.search(line)
            if s_m:
                pending_slot_id = int(s_m.group(1))
            if t_m:
                pending_task_id = int(t_m.group(1))

        # 4. Classic prompt eval line
        m_prompt = _PROMPT_EVAL_RE.search(line)
        if m_prompt:
            p_ms = _finite_nonneg_float(m_prompt.group(1))
            p_n = _nonneg_int(m_prompt.group(2))
            if p_ms is None or p_n is None:
                malformed += 1
                pending_prompt_ms = None
                pending_prompt_n = None
            else:
                pending_prompt_ms = p_ms
                pending_prompt_n = p_n
            continue

        # 5. Classic generation eval line (completes a classic block)
        m_gen = _GEN_EVAL_RE.search(line)
        if m_gen:
            g_ms = _finite_nonneg_float(m_gen.group(1))
            g_n = _nonneg_int(m_gen.group(2))
            if g_ms is None or g_n is None:
                malformed += 1
            elif pending_prompt_ms is not None and pending_prompt_n is not None:
                records.append(
                    TimingRecord(
                        prompt_n=pending_prompt_n,
                        prompt_ms=pending_prompt_ms,
                        predicted_n=g_n,
                        predicted_ms=g_ms,
                        cache_n=pending_cache_n,
                        slot_id=pending_slot_id,
                        task_id=pending_task_id,
                        source_format="classic",
                    )
                )
                formats_seen.add("classic")
            else:
                malformed += 1
            pending_prompt_ms = None
            pending_prompt_n = None
            pending_cache_n = None
            pending_slot_id = None
            pending_task_id = None
            continue

        # 6. Total time line flushes an incomplete prompt-only block
        if _TOTAL_TIME_RE.search(line) and pending_prompt_ms is not None:
            pending_prompt_ms = None
            pending_prompt_n = None
            pending_cache_n = None
            pending_slot_id = None
            pending_task_id = None

    stats = ParseStats(
        lines_read=lines_read,
        malformed_lines=malformed,
        oversized_lines=oversized,
        formats_seen=tuple(sorted(formats_seen)),
    )
    return records, stats


def summarize(records: Sequence[TimingRecord], stats: ParseStats) -> LogSummary:
    """Aggregate TimingRecords into a LogSummary."""
    total_prompt = sum(r.prompt_n for r in records)
    total_prompt_ms = sum(r.prompt_ms for r in records)
    total_pred = sum(r.predicted_n for r in records)
    total_pred_ms = sum(r.predicted_ms for r in records)

    gen_speeds = [v for r in records if (v := r.gen_tok_s) is not None]
    prompt_speeds = [v for r in records if (v := r.prompt_tok_s) is not None]
    ttfts = [r.ttft_ms for r in records]

    cache_recs = [r for r in records if r.cache_n is not None]
    total_cached = sum(r.cache_n for r in cache_recs if r.cache_n is not None)
    total_cache_denom = sum((r.cache_n or 0) + r.prompt_n for r in cache_recs)
    cache_shares = [v for r in cache_recs if (v := r.cache_share) is not None]

    gen_weighted = (
        total_pred / (total_pred_ms / 1000.0) if total_pred > 0 and total_pred_ms > 0.0 else None
    )
    prompt_weighted = (
        total_prompt / (total_prompt_ms / 1000.0)
        if total_prompt > 0 and total_prompt_ms > 0.0
        else None
    )
    cache_weighted = total_cached / total_cache_denom if total_cache_denom > 0 else None

    return LogSummary(
        requests=len(records),
        total_prompt_tokens=total_prompt,
        total_predicted_tokens=total_pred,
        total_cached_tokens=total_cached,
        cache_records=len(cache_recs),
        gen_tok_s_weighted=gen_weighted,
        gen_tok_s_p50=_percentile(gen_speeds, 50.0),
        gen_tok_s_mean=(sum(gen_speeds) / len(gen_speeds)) if gen_speeds else None,
        prompt_tok_s_weighted=prompt_weighted,
        prompt_tok_s_p50=_percentile(prompt_speeds, 50.0),
        ttft_ms_p50=_percentile(ttfts, 50.0),
        ttft_ms_p95=_percentile(ttfts, 95.0),
        ttft_ms_mean=(sum(ttfts) / len(ttfts)) if ttfts else None,
        ttft_ms_min=min(ttfts) if ttfts else None,
        ttft_ms_max=max(ttfts) if ttfts else None,
        cache_share_weighted=cache_weighted,
        cache_share_mean=(sum(cache_shares) / len(cache_shares)) if cache_shares else None,
        parse_stats=stats,
    )


def _compare_metric(
    name: str,
    unit: str,
    before: float | None,
    after: float | None,
    *,
    higher_is_better: bool,
    regression_pct: float | None = None,
    regression_abs_drop: float | None = None,
) -> MetricComparison:
    if before is None or after is None:
        return MetricComparison(
            name=name,
            unit=unit,
            before=before,
            after=after,
            delta=None,
            pct_change=None,
            higher_is_better=higher_is_better,
            status="N/A",
        )
    delta = after - before
    pct_change = (delta / before * 100.0) if before > 0.0 else None

    status = "OK"
    if regression_abs_drop is not None:
        if higher_is_better and delta < -regression_abs_drop:
            status = "REGRESSION"
        elif higher_is_better and delta > regression_abs_drop:
            status = "IMPROVED"
    elif regression_pct is not None and pct_change is not None:
        if higher_is_better:
            if pct_change < -regression_pct:
                status = "REGRESSION"
            elif pct_change > regression_pct:
                status = "IMPROVED"
        else:
            if pct_change > regression_pct:
                status = "REGRESSION"
            elif pct_change < -regression_pct:
                status = "IMPROVED"

    return MetricComparison(
        name=name,
        unit=unit,
        before=before,
        after=after,
        delta=delta,
        pct_change=pct_change,
        higher_is_better=higher_is_better,
        status=status,
    )


def compare_summaries(
    before: LogSummary,
    after: LogSummary,
    *,
    max_tok_s_drop_pct: float = DEFAULT_MAX_TOK_S_DROP_PCT,
    max_ttft_increase_pct: float = DEFAULT_MAX_TTFT_INCREASE_PCT,
    max_cache_drop_pp: float = DEFAULT_MAX_CACHE_DROP_PP,
) -> ComparisonReport:
    """Compare before and after LogSummaries and flag regressions above thresholds."""
    before_cache_pct = (
        before.cache_share_weighted * 100.0 if before.cache_share_weighted is not None else None
    )
    after_cache_pct = (
        after.cache_share_weighted * 100.0 if after.cache_share_weighted is not None else None
    )

    metrics = (
        _compare_metric(
            "gen_tok_s_weighted",
            "tok/s",
            before.gen_tok_s_weighted,
            after.gen_tok_s_weighted,
            higher_is_better=True,
            regression_pct=max_tok_s_drop_pct,
        ),
        _compare_metric(
            "gen_tok_s_p50",
            "tok/s",
            before.gen_tok_s_p50,
            after.gen_tok_s_p50,
            higher_is_better=True,
            regression_pct=None,
        ),
        _compare_metric(
            "prompt_tok_s_weighted",
            "tok/s",
            before.prompt_tok_s_weighted,
            after.prompt_tok_s_weighted,
            higher_is_better=True,
            regression_pct=None,
        ),
        _compare_metric(
            "ttft_ms_p50",
            "ms",
            before.ttft_ms_p50,
            after.ttft_ms_p50,
            higher_is_better=False,
            regression_pct=max_ttft_increase_pct,
        ),
        _compare_metric(
            "ttft_ms_p95",
            "ms",
            before.ttft_ms_p95,
            after.ttft_ms_p95,
            higher_is_better=False,
            regression_pct=None,
        ),
        _compare_metric(
            "cache_share_weighted",
            "%",
            before_cache_pct,
            after_cache_pct,
            higher_is_better=True,
            regression_abs_drop=max_cache_drop_pp,
        ),
    )

    regressions = tuple(m.name for m in metrics if m.status == "REGRESSION")
    return ComparisonReport(
        before=before,
        after=after,
        metrics=metrics,
        regressions=regressions,
    )


def _fmt_num(val: float | None, unit: str = "") -> str:
    if val is None or not math.isfinite(val):
        return "N/A"
    suffix = f" {unit}" if unit else ""
    return f"{val:.2f}{suffix}"


def _fmt_signed(val: float | None, unit: str = "") -> str:
    if val is None or not math.isfinite(val):
        return "N/A"
    sign = "+" if val > 0 else ""
    suffix = f" {unit}" if unit else ""
    return f"{sign}{val:.2f}{suffix}"


def render_summary_markdown(summary: LogSummary, *, label: str = "log") -> str:
    """Render one LogSummary as a Markdown report."""
    cache_pct = (
        summary.cache_share_weighted * 100.0 if summary.cache_share_weighted is not None else None
    )
    cache_mean_pct = (
        summary.cache_share_mean * 100.0 if summary.cache_share_mean is not None else None
    )
    lines = [
        _("# LLM timing report ({label})").format(label=label),
        "",
        "| " + _("Metric") + " | " + _("Value") + " |",
        "| --- | ---: |",
        f"| {_('Requests parsed')} | {summary.requests} |",
        f"| {_('Generation speed (weighted)')} | {_fmt_num(summary.gen_tok_s_weighted, 'tok/s')} |",
        f"| {_('Generation speed (p50)')} | {_fmt_num(summary.gen_tok_s_p50, 'tok/s')} |",
        f"| {_('Prompt eval speed (weighted)')} | "
        f"{_fmt_num(summary.prompt_tok_s_weighted, 'tok/s')} |",
        f"| {_('TTFT p50')} | {_fmt_num(summary.ttft_ms_p50, 'ms')} |",
        f"| {_('TTFT p95')} | {_fmt_num(summary.ttft_ms_p95, 'ms')} |",
        f"| {_('TTFT mean')} | {_fmt_num(summary.ttft_ms_mean, 'ms')} |",
        f"| {_('Prompt cache share (weighted)')} | {_fmt_num(cache_pct, '%')} |",
        f"| {_('Prompt cache share (mean)')} | {_fmt_num(cache_mean_pct, '%')} |",
        f"| {_('Prompt tokens evaluated')} | {summary.total_prompt_tokens} |",
        f"| {_('Prompt tokens from cache')} | {summary.total_cached_tokens} |",
        f"| {_('Generated tokens')} | {summary.total_predicted_tokens} |",
        "",
        _(
            "Lines read: {lines}, malformed: {bad}, oversized skipped: {big}, formats: {fmts}"
        ).format(
            lines=summary.parse_stats.lines_read,
            bad=summary.parse_stats.malformed_lines,
            big=summary.parse_stats.oversized_lines,
            fmts=", ".join(summary.parse_stats.formats_seen) or "none",
        ),
    ]
    return "\n".join(lines)


def render_comparison_markdown(
    report: ComparisonReport,
    *,
    before_label: str = "before",
    after_label: str = "after",
) -> str:
    """Render a before/after ComparisonReport as a Markdown table."""
    lines = [
        _("# LLM timing comparison ({before} vs {after})").format(
            before=before_label, after=after_label
        ),
        "",
        _("Requests: {b_req} ({before}) -> {a_req} ({after})").format(
            b_req=report.before.requests,
            before=before_label,
            a_req=report.after.requests,
            after=after_label,
        ),
        "",
        "| "
        + _("Metric")
        + " | "
        + _("Before")
        + " | "
        + _("After")
        + " | "
        + _("Delta")
        + " | "
        + _("Change")
        + " | "
        + _("Status")
        + " |",
        "| --- | ---: | ---: | ---: | ---: | --- |",
    ]
    for m in report.metrics:
        delta_unit = "pp" if m.unit == "%" else m.unit
        pct_str = _fmt_signed(m.pct_change, "%") if m.unit != "%" else "—"
        lines.append(
            f"| `{m.name}` "
            f"| {_fmt_num(m.before, m.unit)} "
            f"| {_fmt_num(m.after, m.unit)} "
            f"| {_fmt_signed(m.delta, delta_unit)} "
            f"| {pct_str} "
            f"| {m.status} |"
        )
    lines.append("")
    if report.has_regression:
        lines.append(
            _("Result: REGRESSION in {metrics}").format(metrics=", ".join(report.regressions))
        )
    else:
        lines.append(_("Result: OK (no regressions above threshold)"))
    return "\n".join(lines)


class _StrictParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        print(f"{DOMAIN}: {message}", file=sys.stderr)
        raise SystemExit(2)


def _positive_int(raw: str, hard_max: int) -> int:
    try:
        val = int(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("expected integer") from exc
    if not (0 < val <= hard_max):
        raise argparse.ArgumentTypeError(f"must be between 1 and {hard_max}")
    return val


def _nonneg_float(raw: str, hard_max: float = 1000.0) -> float:
    try:
        val = float(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("expected number") from exc
    if not math.isfinite(val) or not (0.0 <= val <= hard_max):
        raise argparse.ArgumentTypeError(f"must be between 0 and {hard_max}")
    return val


def build_parser() -> argparse.ArgumentParser:
    parser = _StrictParser(
        prog="llm_timing_report.py",
        description=_(
            "Parse llama-server logs for tok/s, TTFT and prompt cache share, "
            "and compare before/after runs."
        ),
    )
    parser.add_argument(
        "--enable",
        action="store_true",
        help=_("Enable the tool without setting {flag}=1.").format(flag=ENV_FLAG),
    )
    parser.add_argument(
        "--format",
        choices=("markdown", "json"),
        default="markdown",
        help=_("Output format (default: markdown)."),
    )
    parser.add_argument(
        "--max-bytes",
        type=lambda v: _positive_int(v, HARD_MAX_BYTES),
        default=DEFAULT_MAX_BYTES,
        help=_("Maximum bytes to read per log file."),
    )
    parser.add_argument(
        "--max-lines",
        type=lambda v: _positive_int(v, HARD_MAX_LINES),
        default=DEFAULT_MAX_LINES,
        help=_("Maximum lines to read per log file."),
    )

    sub = parser.add_subparsers(dest="command", required=True)

    p_rep = sub.add_parser("report", help=_("Summarize one llama-server log file."))
    p_rep.add_argument("log", metavar="LOG_FILE", help=_("Path to llama-server log file."))
    p_rep.add_argument(
        "--require-records",
        action="store_true",
        help=_("Exit with code 1 if zero timing records are found."),
    )

    p_cmp = sub.add_parser("compare", help=_("Compare before and after llama-server logs."))
    p_cmp.add_argument("before", metavar="BEFORE_LOG", help=_("Baseline log file."))
    p_cmp.add_argument("after", metavar="AFTER_LOG", help=_("Candidate log file."))
    p_cmp.add_argument(
        "--max-tok-s-drop-pct",
        type=_nonneg_float,
        default=DEFAULT_MAX_TOK_S_DROP_PCT,
        help=_("Allowed weighted generation tok/s drop in percent (default: 5.0)."),
    )
    p_cmp.add_argument(
        "--max-ttft-increase-pct",
        type=_nonneg_float,
        default=DEFAULT_MAX_TTFT_INCREASE_PCT,
        help=_("Allowed p50 TTFT increase in percent (default: 10.0)."),
    )
    p_cmp.add_argument(
        "--max-cache-drop-pp",
        type=_nonneg_float,
        default=DEFAULT_MAX_CACHE_DROP_PP,
        help=_("Allowed weighted prompt cache share drop in percentage points (default: 5.0)."),
    )
    return parser


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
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

    if args.command == "report":
        log_path = Path(args.log)
        try:
            text = read_log_safely(log_path, max_bytes=args.max_bytes)
            records, stats = parse_log_text(text, max_lines=args.max_lines)
        except InputError as exc:
            print(f"{DOMAIN}: {exc}", file=sys.stderr)
            return 2

        summary = summarize(records, stats)
        if args.format == "json":
            print(json.dumps(summary.to_dict(), indent=2, sort_keys=True))
        else:
            print(render_summary_markdown(summary, label=log_path.name))
        if args.require_records and summary.requests == 0:
            return 1
        return 0

    before_path = Path(args.before)
    after_path = Path(args.after)
    try:
        before_text = read_log_safely(before_path, max_bytes=args.max_bytes)
        after_text = read_log_safely(after_path, max_bytes=args.max_bytes)
        before_records, before_stats = parse_log_text(before_text, max_lines=args.max_lines)
        after_records, after_stats = parse_log_text(after_text, max_lines=args.max_lines)
    except InputError as exc:
        print(f"{DOMAIN}: {exc}", file=sys.stderr)
        return 2

    before_summary = summarize(before_records, before_stats)
    after_summary = summarize(after_records, after_stats)
    report = compare_summaries(
        before_summary,
        after_summary,
        max_tok_s_drop_pct=args.max_tok_s_drop_pct,
        max_ttft_increase_pct=args.max_ttft_increase_pct,
        max_cache_drop_pp=args.max_cache_drop_pp,
    )
    if args.format == "json":
        print(json.dumps(report.to_dict(), indent=2, sort_keys=True))
    else:
        print(
            render_comparison_markdown(
                report,
                before_label=before_path.name,
                after_label=after_path.name,
            )
        )
    return 1 if report.has_regression else 0


if __name__ == "__main__":
    raise SystemExit(main())
