#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Evaluate saved scores of Gloxi's "Hey Gloxi" detector for ca, gl and eu.

``gloxi/src/gloxi/voice/wakenet.py`` runs a small network that scores a window of
sound from 0 to 1 and calls it "Hey Gloxi" when a window reaches
``THRESHOLD = 0.85`` (``score >= threshold``). It serves Catalan, Valencian,
Galician and Basque (ADR 0015, 2026-12-23). ``tools/wake_training/evaluate.py``
measures it, but it needs torch, the training data and prints plain text.

This tool reads the scores a detector wrote and works out, per language:

* false accepts an hour (FAH) on negative audio (speech or sound without the
  call). Windows at or above the threshold are one false accept when they are
  less than the refractory time apart, so one long activation counts once,
  as the refractory of 10 windows in ``evaluate.py`` does;
* the miss rate on positive clips (calls): a clip counts as heard when its
  best window score reaches the threshold, as ``WakeNet.heard`` does;
* a threshold sweep (the DET points: threshold, FAH and miss rate);
* the recommended threshold: among the thresholds that meet the FAH target
  and the miss target, the one with the fewest misses, then the fewest false
  accepts, then the lowest threshold.

Score files (UTF-8; the format comes from the suffix, or from ``--format``):

JSON Lines (``.jsonl`), one record per line. A negative window::

    {"kind": "negative", "lang": "ca", "stream": "cv-ca-test", "index": 0,
     "t": 0.0, "score": 0.031, "hop_s": 0.16, "duration_s": 14400.0}

A positive clip (one record per clip with its best score, or one record per
window of the clip, which are joined by ``clip``)::

    {"kind": "positive", "lang": "eu", "clip": "synth-001", "score": 0.93}

CSV (``.csv`) with a header of the same field names; empty cells are unset.

JSON (``.json`) with a header and compact arrays::

    {"hop_s": 0.16, "negative": [{"lang": "ca", "stream": "cv-ca-test",
     "duration_s": 14400.0, "scores": [0.03, 0.01]}],
     "positive": [{"lang": "ca", "clip": "synth-001", "scores": [0.2, 0.9]}]}

``lang``, ``kind`` and ``score`` are required; ``stream`` / ``clip``, ``index``,
``t``, ``hop_s`` and ``duration_s`` are optional. Without ``duration_s`` the
length of a negative stream is its number of windows times the hop (0.16 s,
the hop of ``evaluate.py``). ``ca-valencia`` and ``ca_ES@valencia`` are read as
``ca@valencia``.

The tool is off unless ``VILNA_WAKE_EVAL=1`` or ``--enable`` is given. It reads
scores only: no audio, no network, nothing is written except its report.

Exit codes: 0 report made (and the targets met with ``--check``);
1 with ``--check``: a language has no data, no recommended threshold, or the
checked threshold misses a target; 2 the tool is off, the call is wrong, or a
file cannot be read or parsed.
"""

from __future__ import annotations

import argparse
import csv
import gettext
import io
import json
import math
import os
import re
import stat
import sys
from bisect import bisect_left
from dataclasses import dataclass, field
from pathlib import Path

_ = gettext.gettext  # messages are English and ready for gettext

ENV_FLAG = "VILNA_WAKE_EVAL"

# Limits on input.
MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_RECORDS = 5_000_000
MAX_JSON_DEPTH = 16
MAX_FILES = 64
MAX_NAME = 200

# What the detector in the repository does (voice/wakenet.py, wake_training).
DETECTOR_THRESHOLD = 0.85
DEFAULT_HOP_S = 2560 / 16000  # evaluate.py: scan(net, audio), hop 2560 samples at 16 kHz
DEFAULT_REFRACTORY_S = 1.6  # evaluate.py: refractory=10 windows of 0.16 s
# wakenet.py: "at most 0.3 false calls an hour at this score".
DEFAULT_MAX_FAH = 0.3
# No miss budget is written in the repository; this is a placeholder.
DEFAULT_MAX_MISS = 0.2
DEFAULT_SWEEP = (0.5, 0.7, 0.85, 0.92, 0.97, 0.99)
REQUIRED_LANGUAGES = ("ca", "gl", "eu")

KNOWN_FIELDS = frozenset(
    {"kind", "lang", "stream", "clip", "index", "t", "score", "hop_s", "duration_s"}
)
KINDS = {"negative": "negative", "neg": "negative", "positive": "positive", "pos": "positive"}
LANG_RE = re.compile(r"^[a-z]{2,3}(@[a-z]+)?$")
NEVER = ">1"


class InputError(Exception):
    """The call or a score file is wrong (exit code 2)."""


# ------------------------------------------------------------------ data model


@dataclass
class Negative:
    lang: str
    stream: str
    score: float
    index: int | None = None
    t: float | None = None
    hop_s: float | None = None
    duration_s: float | None = None
    order: int = 0


@dataclass
class Positive:
    lang: str
    clip: str
    scores: list[float] = field(default_factory=list)


@dataclass
class Data:
    negatives: list[Negative] = field(default_factory=list)
    positives: dict[tuple[str, str], Positive] = field(default_factory=dict)
    records: int = 0
    notes: list[str] = field(default_factory=list)


def norm_lang(value: object, where: str) -> str:
    if not isinstance(value, str):
        raise InputError(_("{where}: lang must be a string").format(where=where))
    lang = value.strip().lower().replace("_", "-")
    if lang in {"ca-valencia", "ca-es@valencia", "ca@valencia"}:
        return "ca@valencia"
    if not LANG_RE.match(lang) or len(lang) > 16:
        raise InputError(
            _("{where}: lang {lang} is not a language code").format(where=where, lang=repr(value))
        )
    return lang


def number(value: object, where: str, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise InputError(_("{where}: {name} is not a number").format(where=where, name=name))
    try:
        x = float(value)
    except ValueError:
        raise InputError(
            _("{where}: {name} {value} is not a number").format(
                where=where, name=name, value=repr(value)
            )
        ) from None
    if not math.isfinite(x):
        raise InputError(_("{where}: {name} is not a finite number").format(where=where, name=name))
    return x


def score_of(value: object, where: str) -> float:
    x = number(value, where, "score")
    if not 0.0 <= x <= 1.0:
        raise InputError(
            _("{where}: score {value} is outside 0..1").format(where=where, value=repr(value))
        )
    return x


def name_of(value: object, where: str, name: str) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise InputError(_("{where}: {name} must be a string").format(where=where, name=name))
    text = str(value).strip()
    if not text or len(text) > MAX_NAME or any(ord(c) < 32 for c in text):
        raise InputError(
            _("{where}: {name} is empty, too long or has control characters").format(
                where=where, name=name
            )
        )
    return text


def add_record(data: Data, rec: dict, where: str, defaults: dict | None = None) -> None:
    defaults = defaults or {}
    unknown = sorted(set(rec) - KNOWN_FIELDS)
    if unknown:
        data.notes.append(
            _("{where}: ignored unknown fields: {fields}").format(
                where=where, fields=", ".join(unknown[:10])
            )
        )
    kind_raw = rec.get("kind")
    kind = KINDS.get(str(kind_raw).strip().lower()) if isinstance(kind_raw, str) else None
    if kind is None:
        raise InputError(
            _("{where}: kind must be negative or positive, not {value}").format(
                where=where, value=repr(kind_raw)
            )
        )
    if "lang" not in rec:
        raise InputError(_("{where}: lang is missing").format(where=where))
    lang = norm_lang(rec["lang"], where)
    if "score" not in rec or rec["score"] in (None, ""):
        raise InputError(_("{where}: score is missing").format(where=where))
    score = score_of(rec["score"], where)
    data.records += 1
    if data.records > MAX_RECORDS:
        raise InputError(_("more than {n} records").format(n=MAX_RECORDS))
    if kind == "positive":
        clip = rec.get("clip")
        # A clip of one window: each record is its own clip.
        clip_name = f"#{data.records}" if clip in (None, "") else name_of(clip, where, "clip")
        key = (lang, clip_name)
        data.positives.setdefault(key, Positive(lang, clip_name)).scores.append(score)
        return
    stream = rec.get("stream")
    stream_name = "default" if stream in (None, "") else name_of(stream, where, "stream")
    neg = Negative(lang, stream_name, score, order=data.records)
    idx = rec.get("index")
    if idx not in (None, ""):
        x = number(idx, where, "index")
        if x < 0 or x != int(x):
            raise InputError(
                _("{where}: index must be a whole number 0 or more").format(where=where)
            )
        neg.index = int(x)
    t = rec.get("t")
    if t not in (None, ""):
        neg.t = number(t, where, "t")
        if neg.t < 0:
            raise InputError(_("{where}: t must be 0 or more").format(where=where))
    for key in ("hop_s", "duration_s"):
        v = rec.get(key, defaults.get(key))
        if v not in (None, ""):
            x = number(v, where, key)
            if x < 0 or (key == "hop_s" and x == 0) or x > 1e9:
                raise InputError(
                    _("{where}: {name} {value} is out of range").format(
                        where=where, name=key, value=repr(v)
                    )
                )
            setattr(neg, key, x)
    data.negatives.append(neg)


# ------------------------------------------------------------------ reading


def read_file(path: str) -> bytes:
    try:
        st = os.lstat(path)
    except OSError as exc:
        raise InputError(
            _("{path}: cannot read: {why}").format(path=path, why=exc.strerror)
        ) from None
    if stat.S_ISLNK(st.st_mode):
        raise InputError(_("{path}: is a symbolic link").format(path=path))
    if not stat.S_ISREG(st.st_mode):
        raise InputError(_("{path}: is not a regular file").format(path=path))
    if st.st_size > MAX_FILE_BYTES:
        raise InputError(_("{path}: larger than {n} bytes").format(path=path, n=MAX_FILE_BYTES))
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise InputError(
            _("{path}: cannot read: {why}").format(path=path, why=exc.strerror)
        ) from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise InputError(_("{path}: is not a regular file").format(path=path))
        chunks = []
        size = 0
        while True:
            chunk = os.read(fd, 1 << 20)
            if not chunk:
                break
            size += len(chunk)
            if size > MAX_FILE_BYTES:
                raise InputError(
                    _("{path}: larger than {n} bytes").format(path=path, n=MAX_FILE_BYTES)
                )
            chunks.append(chunk)
    finally:
        os.close(fd)
    return b"".join(chunks)


def decode(raw: bytes, path: str) -> str:
    if b"\x00" in raw:
        raise InputError(_("{path}: contains a NUL byte").format(path=path))
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise InputError(_("{path}: is not UTF-8").format(path=path)) from None


def json_depth(text: str) -> int:
    depth = best = 0
    in_str = esc = False
    for ch in text:
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch in "[{":
            depth += 1
            best = max(best, depth)
        elif ch in "]}":
            depth -= 1
    return best


def _no_constant(name: str):
    raise InputError(_("JSON constant {name} is not allowed").format(name=name))


def _pairs(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise InputError(_("duplicate JSON key {key}").format(key=repr(k)))
        out[k] = v
    return out


def loads(text: str, where: str):
    if json_depth(text) > MAX_JSON_DEPTH:
        raise InputError(
            _("{where}: JSON nested deeper than {n}").format(where=where, n=MAX_JSON_DEPTH)
        )
    try:
        return json.loads(text, parse_constant=_no_constant, object_pairs_hook=_pairs)
    except InputError as exc:
        raise InputError(f"{where}: {exc}") from None
    except (ValueError, RecursionError) as exc:
        raise InputError(_("{where}: invalid JSON: {why}").format(where=where, why=exc)) from None


def guess_format(path: str) -> str:
    suffix = Path(path).suffix.lower()
    return {".jsonl": "jsonl", ".ndjson": "jsonl", ".csv": "csv", ".json": "json"}.get(suffix, "")


def parse_jsonl(text: str, path: str, data: Data) -> None:
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        where = f"{path}:{n}"
        rec = loads(line, where)
        if not isinstance(rec, dict):
            raise InputError(_("{where}: a record must be a JSON object").format(where=where))
        add_record(data, rec, where)


def parse_csv(text: str, path: str, data: Data) -> None:
    reader = csv.reader(io.StringIO(text))
    try:
        header = next(reader, None)
    except csv.Error as exc:
        raise InputError(_("{path}: invalid CSV: {why}").format(path=path, why=exc)) from None
    if not header:
        raise InputError(_("{path}: the CSV has no header").format(path=path))
    header = [h.strip() for h in header]
    if len(set(header)) != len(header):
        raise InputError(_("{path}: the CSV header repeats a column").format(path=path))
    for need in ("kind", "lang", "score"):
        if need not in header:
            raise InputError(
                _("{path}: the CSV header has no {name} column").format(path=path, name=need)
            )
    try:
        for row in reader:
            if not row or all(not c.strip() for c in row):
                continue
            where = f"{path}:{reader.line_num}"
            if len(row) != len(header):
                raise InputError(
                    _("{where}: {n} cells, the header has {m}").format(
                        where=where, n=len(row), m=len(header)
                    )
                )
            add_record(data, dict(zip(header, row, strict=True)), where)
    except csv.Error as exc:
        raise InputError(_("{path}: invalid CSV: {why}").format(path=path, why=exc)) from None


def parse_json(text: str, path: str, data: Data) -> None:
    doc = loads(text, path)
    if not isinstance(doc, dict):
        raise InputError(_("{path}: the JSON document must be an object").format(path=path))
    defaults = {k: doc[k] for k in ("hop_s",) if k in doc}
    unknown = sorted(set(doc) - {"hop_s", "negative", "positive", "format"})
    if unknown:
        data.notes.append(
            _("{where}: ignored unknown fields: {fields}").format(
                where=path, fields=", ".join(unknown[:10])
            )
        )
    for kind in ("negative", "positive"):
        items = doc.get(kind, [])
        if not isinstance(items, list):
            raise InputError(_("{path}: {name} must be a list").format(path=path, name=kind))
        for i, item in enumerate(items):
            where = f"{path}:{kind}[{i}]"
            if not isinstance(item, dict):
                raise InputError(_("{where}: must be an object").format(where=where))
            lang = item.get("lang")
            group = item.get("stream" if kind == "negative" else "clip")
            if "scores" in item:
                scores = item["scores"]
                if not isinstance(scores, list):
                    raise InputError(_("{where}: scores must be a list").format(where=where))
                times = item.get("t")
                if times is not None and (not isinstance(times, list) or len(times) != len(scores)):
                    raise InputError(
                        _("{where}: t must be a list as long as scores").format(where=where)
                    )
                base = {k: v for k, v in item.items() if k not in {"scores", "t"}}
                base["kind"] = kind
                base["lang"] = lang
                if kind == "positive" and group in (None, ""):
                    base["clip"] = f"{kind}[{i}]"
                if kind == "negative" and group in (None, ""):
                    base["stream"] = f"{kind}[{i}]"
                if kind == "positive":
                    # Windows of one clip share the clip name.
                    base["clip"] = base.get("clip", group)
                for j, s in enumerate(scores):
                    rec = dict(base)
                    rec["score"] = s
                    if kind == "negative":
                        rec["index"] = j
                        if times is not None:
                            rec["t"] = times[j]
                    add_record(data, rec, f"{where}.scores[{j}]", defaults)
            else:
                rec = dict(item)
                rec["kind"] = kind
                if kind == "positive" and group in (None, ""):
                    rec["clip"] = f"{kind}[{i}]"
                add_record(data, rec, where, defaults)


def load_inputs(paths: list[str], fmt: str | None) -> Data:
    if len(paths) > MAX_FILES:
        raise InputError(_("more than {n} files").format(n=MAX_FILES))
    data = Data()
    for path in paths:
        kind = fmt or guess_format(path)
        if not kind:
            raise InputError(
                _("{path}: unknown format; use .jsonl, .csv or .json, or --format").format(
                    path=path
                )
            )
        text = decode(read_file(path), path)
        if not text.strip():
            raise InputError(_("{path}: the file is empty").format(path=path))
        {"jsonl": parse_jsonl, "csv": parse_csv, "json": parse_json}[kind](text, path, data)
    if data.records == 0:
        raise InputError(_("no score records found"))
    return data


# ------------------------------------------------------------------ streams


@dataclass
class Stream:
    lang: str
    name: str
    times: list[float]
    scores: list[float]
    seconds: float
    notes: list[str] = field(default_factory=list)


def build_streams(data: Data, hop_override: float | None) -> list[Stream]:
    groups: dict[tuple[str, str], list[Negative]] = {}
    for neg in data.negatives:
        groups.setdefault((neg.lang, neg.stream), []).append(neg)
    streams = []
    for (lang, name), rows in groups.items():
        where = f"{lang}/{name}"
        notes: list[str] = []
        hops = {r.hop_s for r in rows if r.hop_s is not None}
        if hop_override is not None:
            hop = hop_override
        elif len(hops) == 1:
            hop = hops.pop()
        elif len(hops) > 1:
            raise InputError(
                _("{where}: the stream gives several hop_s values").format(where=where)
            )
        else:
            hop = DEFAULT_HOP_S
        durations = {r.duration_s for r in rows if r.duration_s is not None}
        if len(durations) > 1:
            raise InputError(
                _("{where}: the stream gives several duration_s values").format(where=where)
            )
        have_t = [r.t is not None for r in rows]
        have_i = [r.index is not None for r in rows]
        if all(have_t):
            if [r.t for r in rows] != sorted(r.t for r in rows):
                notes.append(_("{where}: timestamps were not sorted; sorted").format(where=where))
            rows = sorted(rows, key=lambda r: (r.t, r.order))
            times = [r.t for r in rows]
            span = times[-1] - times[0] + hop
        elif all(have_i):
            idx = [r.index for r in rows]
            if len(set(idx)) != len(idx):
                raise InputError(
                    _("{where}: an index appears twice in the stream").format(where=where)
                )
            if idx != sorted(idx):
                notes.append(_("{where}: indexes were not sorted; sorted").format(where=where))
            rows = sorted(rows, key=lambda r: r.index)
            times = [r.index * hop for r in rows]
            span = (rows[-1].index + 1) * hop
        else:
            if any(have_t) or any(have_i):
                notes.append(
                    _("{where}: only some records have t or index; file order used").format(
                        where=where
                    )
                )
            times = [k * hop for k in range(len(rows))]
            span = len(rows) * hop
        seconds = durations.pop() if durations else span
        streams.append(Stream(lang, name, times, [r.score for r in rows], seconds, notes))
    return streams


def false_accepts(stream: Stream, threshold: float, refractory: float) -> int:
    """Activations at or above the threshold; ones closer than refractory merge."""
    n = 0
    last = -math.inf
    for t, s in zip(stream.times, stream.scores, strict=True):
        if s >= threshold:
            if t - last >= refractory - 1e-9:
                n += 1
            last = t  # every window above the threshold extends the activation
    return n


def clip_best(p: Positive) -> float:
    return max(p.scores)


# ------------------------------------------------------------------ evaluation


def metrics(
    streams: list[Stream], clips: list[Positive], threshold: float, refractory: float
) -> dict:
    seconds = sum(s.seconds for s in streams)
    fa = sum(false_accepts(s, threshold, refractory) for s in streams)
    hours = seconds / 3600.0
    misses = sum(1 for c in clips if clip_best(c) < threshold)
    return {
        "threshold": threshold,
        "false_accepts": fa,
        "negative_hours": hours,
        "false_accepts_per_hour": (fa / hours) if hours > 0 else None,
        "positive_clips": len(clips),
        "misses": misses,
        "miss_rate": (misses / len(clips)) if clips else None,
    }


def candidates(streams: list[Stream], clips: list[Positive]) -> list[float]:
    vals = {s for st in streams for s in st.scores}
    vals |= {clip_best(c) for c in clips}
    vals.add(0.0)
    return sorted(vals)


def recommend(
    streams: list[Stream],
    clips: list[Positive],
    refractory: float,
    max_fah: float,
    max_miss: float,
) -> tuple[dict | None, str]:
    """The recommended threshold and why, if there is none."""
    seconds = sum(s.seconds for s in streams)
    if seconds <= 0:
        return None, _("no negative audio of non-zero length")
    if not clips:
        return None, _("no positive clips")
    hours = seconds / 3600.0
    bests = sorted(clip_best(c) for c in clips)
    best = None
    for th in [*candidates(streams, clips), NEVER]:
        if th == NEVER:
            fa, misses = 0, len(bests)
        else:
            fa = sum(false_accepts(s, th, refractory) for s in streams)
            misses = bisect_left(bests, th)
        fah = fa / hours
        miss = misses / len(bests)
        if fah <= max_fah + 1e-12 and miss <= max_miss + 1e-12:
            # fewest misses, then fewest false accepts, then the lowest threshold
            key = (misses, fa, math.inf if th == NEVER else th)
            if best is None or key < best[0]:
                best = (
                    key,
                    {
                        "threshold": th,
                        "false_accepts": fa,
                        "false_accepts_per_hour": fah,
                        "misses": misses,
                        "miss_rate": miss,
                    },
                )
    if best is None:
        return None, _("no threshold meets both the false-accept and the miss target")
    return best[1], ""


def parse_sweep(text: str) -> list[float]:
    out = []
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        x = number(part, "--sweep", "threshold")
        if not 0.0 <= x <= 1.0:
            raise InputError(_("--sweep: threshold {v} is outside 0..1").format(v=part))
        out.append(x)
    if not out or len(out) > 1000:
        raise InputError(_("--sweep: give 1 to 1000 thresholds"))
    return sorted(set(out))


def evaluate(data: Data, args) -> dict:
    streams = build_streams(data, args.hop)
    notes = list(dict.fromkeys(data.notes))
    for s in streams:
        notes.extend(s.notes)
    langs = sorted({s.lang for s in streams} | {lang for lang, _c in data.positives})
    required = [x.strip() for x in args.require.split(",") if x.strip()]
    required = [norm_lang(x, "--require") for x in required]
    groups = list(dict.fromkeys([*langs, *required, "all"]))
    sweep = parse_sweep(args.sweep)
    report: dict = {
        "settings": {
            "refractory_s": args.refractory,
            "max_false_accepts_per_hour": args.max_fah,
            "max_miss_rate": args.max_miss,
            "check_threshold": args.threshold,
            "required_languages": required,
            "comparison": "score >= threshold",
        },
        "languages": {},
        "warnings": list(notes),
        "failures": [],
    }
    for lang in groups:
        if lang == "all":
            ls = streams
            lc = list(data.positives.values())
        else:
            ls = [s for s in streams if s.lang == lang]
            lc = [p for (lg, _c), p in data.positives.items() if lg == lang]
        entry: dict = {
            "negative_streams": len(ls),
            "negative_windows": sum(len(s.scores) for s in ls),
            "negative_hours": sum(s.seconds for s in ls) / 3600.0,
            "positive_clips": len(lc),
        }
        if not ls and not lc:
            entry["status"] = "no data"
            if lang in required:
                report["warnings"].append(_("{lang}: no data for this language").format(lang=lang))
                if args.check:
                    report["failures"].append(
                        _("{lang}: no data for this language").format(lang=lang)
                    )
            report["languages"][lang] = entry
            continue
        if not ls or entry["negative_hours"] <= 0:
            report["warnings"].append(
                _("{lang}: no negative audio of non-zero length").format(lang=lang)
            )
        if not lc:
            report["warnings"].append(_("{lang}: no positive clips").format(lang=lang))
        entry["at_detector_threshold"] = metrics(ls, lc, DETECTOR_THRESHOLD, args.refractory)
        if args.threshold is not None:
            entry["at_check_threshold"] = metrics(ls, lc, args.threshold, args.refractory)
        entry["sweep"] = [metrics(ls, lc, th, args.refractory) for th in sweep]
        rec, why = recommend(ls, lc, args.refractory, args.max_fah, args.max_miss)
        entry["recommended"] = rec
        if rec is None:
            entry["recommended_reason"] = why
            if f"{lang}: {why}" not in report["warnings"]:
                report["warnings"].append(f"{lang}: {why}")
        if args.check:
            check_lang(lang, entry, rec, why, args, report)
        report["languages"][lang] = entry
    return report


def check_lang(lang, entry, rec, why, args, report) -> None:
    if rec is None and not (not entry["negative_streams"] and not entry["positive_clips"]):
        report["failures"].append(f"{lang}: {why}")
    if args.threshold is None:
        return
    m = entry["at_check_threshold"]
    fah, miss = m["false_accepts_per_hour"], m["miss_rate"]
    th = args.threshold
    if fah is None:
        report["failures"].append(
            _("{lang}: false accepts an hour at {th} cannot be computed").format(lang=lang, th=th)
        )
    elif fah > args.max_fah + 1e-12:
        report["failures"].append(
            _("{lang}: {fah} false accepts an hour at {th}, target at most {target}").format(
                lang=lang, fah=f"{fah:.3f}", th=th, target=args.max_fah
            )
        )
    if miss is None:
        report["failures"].append(
            _("{lang}: miss rate at {th} cannot be computed").format(lang=lang, th=th)
        )
    elif miss > args.max_miss + 1e-12:
        report["failures"].append(
            _("{lang}: miss rate {miss} at {th}, target at most {target}").format(
                lang=lang, miss=f"{miss:.3f}", th=th, target=args.max_miss
            )
        )


# ------------------------------------------------------------------ output


def fmt_th(th) -> str:
    return NEVER if th == NEVER else f"{th:.4g}"


def fmt_num(x, digits=3) -> str:
    return "-" if x is None else f"{x:.{digits}f}"


def render_text(report: dict, markdown: bool) -> str:
    s = report["settings"]
    lines = []
    title = "Hey Gloxi detector: evaluation of saved scores"
    lines.append(f"## {title}" if markdown else title)
    lines.append("")
    lines.append(
        "refractory {r} s; targets: at most {f} false accepts an hour, miss rate at most {m}; "
        "a window fires when score >= threshold".format(
            r=fmt_th(s["refractory_s"]),
            f=fmt_th(s["max_false_accepts_per_hour"]),
            m=fmt_th(s["max_miss_rate"]),
        )
    )
    lines.append("")
    cols = [
        "language",
        "neg. hours",
        "clips",
        "FAH @0.85",
        "miss @0.85",
        "recommended",
        "FAH",
        "miss",
    ]
    rows = []
    for lang, e in report["languages"].items():
        if e.get("status") == "no data":
            rows.append([lang, "-", "-", "-", "-", "no data", "-", "-"])
            continue
        d = e["at_detector_threshold"]
        r = e["recommended"]
        rows.append(
            [
                lang,
                fmt_num(e["negative_hours"], 4),
                str(e["positive_clips"]),
                fmt_num(d["false_accepts_per_hour"]),
                fmt_num(d["miss_rate"]),
                fmt_th(r["threshold"]) if r else "none",
                fmt_num(r["false_accepts_per_hour"]) if r else "-",
                fmt_num(r["miss_rate"]) if r else "-",
            ]
        )
    if markdown:
        lines.append("| " + " | ".join(cols) + " |")
        lines.append("|" + "|".join(["---"] * len(cols)) + "|")
        lines.extend("| " + " | ".join(r) + " |" for r in rows)
    else:
        widths = [max(len(c), *(len(r[i]) for r in rows)) for i, c in enumerate(cols)]
        lines.append("  ".join(c.ljust(w) for c, w in zip(cols, widths, strict=True)))
        lines.extend(
            "  ".join(v.ljust(w) for v, w in zip(r, widths, strict=True)).rstrip() for r in rows
        )
    if s["check_threshold"] is not None:
        lines.append("")
        lines.append(f"checked threshold {fmt_th(s['check_threshold'])}:")
        for lang, e in report["languages"].items():
            m = e.get("at_check_threshold")
            if m:
                lines.append(
                    f"  {lang}: FAH {fmt_num(m['false_accepts_per_hour'])}, "
                    f"miss {fmt_num(m['miss_rate'])}"
                )
    if report.get("sweep_shown", True):
        lines.append("")
        lines.append("### Sweep" if markdown else "Sweep (threshold: FAH / miss)")
        for lang, e in report["languages"].items():
            if "sweep" in e:
                pts = ", ".join(
                    f"{fmt_th(p['threshold'])}: {fmt_num(p['false_accepts_per_hour'], 2)}"
                    f"/{fmt_num(p['miss_rate'], 2)}"
                    for p in e["sweep"]
                )
                lines.append(f"  {lang}: {pts}" if not markdown else f"- {lang}: {pts}")
    for kind in ("warnings", "failures"):
        if report[kind]:
            lines.append("")
            lines.append(f"### {kind.capitalize()}" if markdown else f"{kind.capitalize()}:")
            lines.extend((f"- {w}" if markdown else f"  {w}") for w in report[kind])
    lines.append("")
    lines.append("result: " + ("FAIL" if report["failures"] else "OK"))
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------ CLI


class Parser(argparse.ArgumentParser):
    def error(self, message):  # usage errors exit 2
        self.print_usage(sys.stderr)
        print(f"{self.prog}: error: {message}", file=sys.stderr)
        raise SystemExit(2)


def build_parser() -> Parser:
    p = Parser(
        prog="wake_eval.py",
        description='Evaluate saved scores of the "Hey Gloxi" detector (ca, gl, eu).',
    )
    p.add_argument("files", nargs="*", help="score files (.jsonl, .csv, .json)")
    p.add_argument("--enable", action="store_true", help=f"run even if {ENV_FLAG} is not 1")
    p.add_argument("--format", choices=("jsonl", "csv", "json"), help="input format")
    p.add_argument(
        "--output", choices=("text", "markdown", "json"), default="text", help="report format"
    )
    p.add_argument("--threshold", type=float, help="threshold to check (default: none)")
    p.add_argument(
        "--refractory",
        type=float,
        default=DEFAULT_REFRACTORY_S,
        help=(
            f"seconds in which repeated windows are one activation (default {DEFAULT_REFRACTORY_S})"
        ),
    )
    p.add_argument("--hop", type=float, help=f"seconds per window (default {DEFAULT_HOP_S})")
    p.add_argument(
        "--max-fah",
        type=float,
        default=DEFAULT_MAX_FAH,
        help=f"target false accepts an hour (default {DEFAULT_MAX_FAH})",
    )
    p.add_argument(
        "--max-miss",
        type=float,
        default=DEFAULT_MAX_MISS,
        help=f"target miss rate (default {DEFAULT_MAX_MISS}, a placeholder)",
    )
    p.add_argument(
        "--sweep",
        default=",".join(str(x) for x in DEFAULT_SWEEP),
        help="comma-separated thresholds of the sweep",
    )
    p.add_argument(
        "--require",
        default=",".join(REQUIRED_LANGUAGES),
        help="languages that must have data (default ca,gl,eu; empty for none)",
    )
    p.add_argument(
        "--check", action="store_true", help="exit 1 if a target or a required language fails"
    )
    p.add_argument("--no-sweep", action="store_true", help="leave the sweep out of the report")
    return p


def enabled(args) -> bool:
    return args.enable or os.environ.get(ENV_FLAG, "") == "1"


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not enabled(args):
        print(
            _("wake_eval is off: set {flag}=1 or pass --enable").format(flag=ENV_FLAG),
            file=sys.stderr,
        )
        return 2
    try:
        if not args.files:
            raise InputError(_("no score files given"))
        for name in ("refractory", "max_fah", "max_miss", "threshold", "hop"):
            v = getattr(args, name)
            if v is None:
                continue
            if not math.isfinite(v) or v < 0:
                raise InputError(_("--{n} must be a finite number 0 or more").format(n=name))
        if args.threshold is not None and args.threshold > 1:
            raise InputError(_("--threshold must be within 0..1"))
        if args.max_miss > 1:
            raise InputError(_("--max-miss must be within 0..1"))
        if args.hop is not None and (args.hop <= 0 or args.hop > 3600):
            raise InputError(_("--hop must be above 0 and at most 3600"))
        if args.refractory > 3600:
            raise InputError(_("--refractory must be at most 3600"))
        data = load_inputs(args.files, args.format)
        report = evaluate(data, args)
    except InputError as exc:
        print(_("wake_eval: {why}").format(why=exc), file=sys.stderr)
        return 2
    report["sweep_shown"] = not args.no_sweep
    if args.output == "json":
        out = dict(report)
        out.pop("sweep_shown")
        sys.stdout.write(json.dumps(out, indent=2, ensure_ascii=False) + "\n")
    else:
        sys.stdout.write(render_text(report, args.output == "markdown"))
    return 1 if report["failures"] else 0


if __name__ == "__main__":
    sys.exit(main())
