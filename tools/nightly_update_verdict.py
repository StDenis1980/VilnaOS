#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Verdict of a nightly QEMU run "install -> update -> rollback" (D188).

Why: on 11.12.2026 a broken `%pre` scriptlet of a package stopped the update
of a laptop. A nightly run in a VM should catch such a package, and a package
may move from the test channel to the stable one only after enough good runs
in a row.

The tool reads the records of one run and never starts QEMU, never writes a
file and never uses the network:

* the serial log of the guest (text, at most 50 MiB);
* optionally the JSON summary of the steps written by the host
  (`--summary`);
* for `promote-check`, several runs, oldest first.

It prints one line `<good|bad|unknown>: <reason>` and exits 0 (good),
1 (bad or unknown) or 2 (the input cannot be read, or the tool is switched
off). It is switched off unless `VILNA_NIGHTLY_UPDATE_VERDICT=1`.

Log format
----------

The serial log is hostile: packages, the kernel and the installer print into
it too. A marker therefore counts only when it is the whole start of a line.
After ANSI escape sequences and CR are removed, a marker line is::

    [   12.345678] VILNA-GATE <stage> PASS|FAIL|INFO <text>
    [   12.345678] VILNA-GATE-END PASS|FAIL <text>

The kernel time stamp `[   12.345678]` and blanks before the marker are
optional; nothing else may stand before it, and the marker, the stage and
the result are case-sensitive ASCII. A marker anywhere else in a line (for
example inside the output of a package scriptlet) is ignored. If such an
embedded marker claims PASS, the run cannot be good (unknown), because the
tool cannot tell who wrote it.

Two dialects are understood; a log must use one of them.

1. The update gate on main (`image/tools/update_gate.py`,
   `image/tests/gate-guest.sh`), marker `VILNA-GATE`::

       initial      first boot of the installed image
       update       transactional-update dup
       updated      boot into the new snapshot, health-checker
       rolledback   boot after the rollback
       autorollback optional: health-checker rolls back by itself
       VILNA-GATE-END PASS|FAIL

   The gate has no separate install step: it starts from the OEM image.

2. The nightly run of D188, marker `VILNA-NIGHTLY`, with the same shape::

       install, first_boot, refresh, dup, reboot, health, rollback,
       boot_after_rollback
       VILNA-NIGHTLY-END PASS|FAIL

The stages must PASS in this order. A stage may PASS again only right after
itself (a repeated boot). An INFO line changes nothing.

JSON summary (`--summary`), at most 1 MiB::

    {"format": "vilna-nightly-summary/1",
     "dialect": "gate",
     "steps": {"initial": "pass", "update": "pass", "updated": "pass",
               "rolledback": "pass"},
     "end": "pass",
     "run": "2026-12-17-nightly"}

`steps` may also be a list of `{"name": ..., "result": ...}`. Results
are `pass`, `fail` and `skip` (`skip` only for an optional stage).
Keys must not repeat, and unknown keys are an error. The summary is
optional; when it is given it must agree with the log.

Verdict
-------

* bad: a stage or the end says FAIL, the stages are out of order, the end
  says PASS but a stage is missing, the summary records a failure or
  disagrees with the log, the log mixes both dialects, or the log shows a
  failure sign: `scriptlet failed` (as in %pre/%post scriptlet failed),
  `dependency problem`, `emergency mode`, `kernel panic`, `dracut`
  with `timeout` on one line, or `health-checker` with `rollback` on
  one line. The health-checker sign is expected only when the optional
  `autorollback` stage passed.
* unknown: nothing shows a failure, but the run is not proven good: no end
  marker (a truncated log, a hang, a timeout), a missing stage, a NUL byte,
  invalid UTF-8, an embedded PASS marker, no markers at all, or the summary
  does not list every stage as passed.
* good: every required stage passed in order, the end says PASS, the summary
  (if given) agrees, and there is no failure sign.

Promotion: `promote-check` allows "test -> stable" only when the last N
runs (`--need N`, default 3) are all good. A run is one serial log, or a
log and its summary joined with `+`: `serial.log+summary.json`.

    nightly_update_verdict.py verdict serial.log [--summary summary.json] [--json]
    nightly_update_verdict.py promote-check --need 3 run1.log run2.log+sum2.json run3.log
"""

from __future__ import annotations

import argparse
import gettext
import json
import os
import re
import stat
import sys
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

DOMAIN = "vilna-nightly-update-verdict"
ENV_FLAG = "VILNA_NIGHTLY_UPDATE_VERDICT"

MAX_LOG_BYTES = 50 * 1024 * 1024
MAX_SUMMARY_BYTES = 1024 * 1024
MAX_SUMMARY_DEPTH = 8
MAX_SUMMARY_STEPS = 64
MAX_RUNS = 1000
MAX_NEED = 100
DEFAULT_NEED = 3
MAX_SHOWN = 80
MAX_JSON_INT_DIGITS = 18

GOOD, BAD, UNKNOWN = "good", "bad", "unknown"


def N_(text: str) -> str:
    """Marks a sentence for gettext without translating it."""
    return text


M: dict[str, str] = {
    "good": N_("good"),
    "bad": N_("bad"),
    "unknown": N_("unknown"),
    "all_passed": N_("all stages passed in order and the run ended with PASS"),
    "stage_failed": N_("stage {stage} failed{text}"),
    "end_failed": N_("the run ended with FAIL{text}"),
    "out_of_order": N_("stage {stage} came out of order (expected {expected})"),
    "end_pass_missing": N_("the run ended with PASS, but {missing} did not pass"),
    "failure_sign": N_("the log shows a failure: {sign} (line {line})"),
    "summary_failed": N_("the summary records a failure in {stage}"),
    "summary_disagrees": N_("the summary and the log disagree about {stage}"),
    "dialect_disagrees": N_("the summary is for the {want} markers, the log has {got} markers"),
    "no_end": N_("no end marker: the log may be truncated or the run did not finish"),
    "nul": N_("the log contains NUL bytes, so it cannot be trusted"),
    "bad_utf8": N_("the log is not valid UTF-8, so it cannot be trusted"),
    "embedded_pass": N_("a PASS marker stands inside another line (line {line}), not at its start"),
    "no_markers": N_("no markers of a nightly run in the log"),
    "mixed_dialects": N_("the log mixes VILNA-GATE and VILNA-NIGHTLY markers"),
    "summary_incomplete": N_("the summary does not list {stage} as passed"),
    "lookalike": N_("a marker look-alike with other characters was ignored (line {line})"),
    "promote_ok": N_("promote allowed: the last {need} runs are good"),
    "promote_few": N_("promote refused: only {count} runs given, {need} good runs in a row needed"),
    "promote_not_good": N_("promote refused: run {index} ({name}) is {verdict}: {reason}"),
    "switched_off": N_(
        "The nightly update verdict is switched off. Set VILNA_NIGHTLY_UPDATE_VERDICT=1 to use it."
    ),
    "missing": N_("{path}: no such file."),
    "denied": N_("{path}: permission denied."),
    "not_regular": N_("{path}: not a regular file (a link, a folder or a device)."),
    "cannot_read": N_("{path}: cannot read ({why})."),
    "bad_stdin": N_("cannot read the standard input ({why})."),
    "too_big": N_("{path}: larger than the limit of {limit} bytes."),
    "stdin_twice": N_("the standard input can be read only once."),
    "bom": N_("{path}: starts with a byte order mark."),
    "summary_utf8": N_("{path}: the summary is not valid UTF-8."),
    "summary_nul": N_("{path}: the summary contains NUL bytes."),
    "summary_json": N_("{path}: the summary is not valid JSON ({why})."),
    "summary_depth": N_("{path}: the summary is nested deeper than {limit}."),
    "summary_duplicate": N_("{path}: the summary repeats the key {name}."),
    "summary_shape": N_("{path}: {why}."),
    "bad_need": N_("--need must be a whole number from 1 to {limit}."),
    "too_many_runs": N_("more than {limit} runs given."),
    "no_runs": N_("give at least one run."),
    "bad_lang": N_("--lang is not a language code."),
    "no_command": N_("give a command: verdict or promote-check."),
}


class Translator:
    """gettext of the domain; without a catalogue the English key is used."""

    def __init__(self, lang: str | None = None, localedir: str | None = None) -> None:
        try:
            self._t: gettext.NullTranslations = gettext.translation(
                DOMAIN, localedir=localedir, languages=[lang] if lang else None, fallback=True
            )
        except (OSError, ValueError):
            self._t = gettext.NullTranslations()

    def __call__(self, text: str) -> str:
        got = self._t.gettext(text)
        if not isinstance(got, str):
            return text
        if sorted(_PLACEHOLDER.findall(got)) != sorted(_PLACEHOLDER.findall(text)):
            return text
        return got


_PLACEHOLDER = re.compile(r"\{[a-z_]+\}")
ENGLISH = Translator()


class InputError(Exception):
    """The input cannot be read or parsed at all. Exit code 2."""

    def __init__(self, key: str, **params: Any) -> None:
        super().__init__(key)
        self.key = key
        self.params = params


_HIDDEN_CATEGORIES = ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp")


def shown(value: Any, limit: int = MAX_SHOWN) -> str:
    """A value from the input, safe to print: no control, hidden or bidi characters, short."""
    text = value if isinstance(value, str) else str(value)
    out = []
    for ch in text[: limit + 1]:
        if unicodedata.category(ch) in _HIDDEN_CATEGORIES:
            out.append(f"\\u{ord(ch):04x}" if ord(ch) <= 0xFFFF else f"\\U{ord(ch):08x}")
        else:
            out.append(ch)
    s = "".join(out)
    if len(text) > limit:
        s = s[:limit] + "..."
    return s


def one_line(text: str) -> str:
    return " ".join(text.split())


def fill(key: str, params: Mapping[str, Any], t: Translator) -> str:
    safe = {k: (shown(v) if isinstance(v, str) else v) for k, v in params.items()}
    try:
        return one_line(t(M.get(key, key)).format(**safe))
    except (KeyError, IndexError, ValueError):
        return M.get(key, key)


def flag_on(env: Mapping[str, str]) -> bool:
    return env.get(ENV_FLAG, "").strip().lower() in ("1", "true", "yes", "on")


# --- reading files -----------------------------------------------------------------------


def _open_regular(path: str) -> int:
    """Open a regular file without following a link and without blocking on a FIFO."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    flags |= getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        raise InputError("missing", path=path) from None
    except PermissionError:
        raise InputError("denied", path=path) from None
    except OSError as e:
        if getattr(e, "errno", None) in (40, 62):  # ELOOP: a symbolic link
            raise InputError("not_regular", path=path) from None
        raise InputError("cannot_read", path=path, why=type(e).__name__) from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise InputError("not_regular", path=path)
    except BaseException:
        os.close(fd)
        raise
    return fd


def read_bytes(path: str, limit: int) -> bytes:
    if path == "-":
        return _read_stdin(limit)
    fd = _open_regular(path)
    try:
        chunks = []
        total = 0
        while True:
            chunk = os.read(fd, 1 << 16)
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise InputError("too_big", path=path, limit=limit)
            chunks.append(chunk)
        return b"".join(chunks)
    except OSError as e:
        raise InputError("cannot_read", path=path, why=type(e).__name__) from None
    finally:
        os.close(fd)


def _read_stdin(limit: int) -> bytes:
    try:
        data = sys.stdin.buffer.read(limit + 1)
    except (OSError, ValueError, AttributeError) as e:
        raise InputError("bad_stdin", why=type(e).__name__) from None
    if len(data) > limit:
        raise InputError("too_big", path="-", limit=limit)
    return data


# --- the log -----------------------------------------------------------------------------

# CSI, OSC and single-character escapes. Bounded, so a hostile log cannot make it slow.
_ANSI = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b\n]{0,4096}(?:\x07|\x1b\\\\)?|[@-Z\\\\-_])"
)
_KERNEL_STAMP = re.compile(r"\[\s{0,12}[0-9]{1,10}\.[0-9]{1,9}\][ \t]{0,8}")
_MARKER = re.compile(
    r"VILNA-(?P<dialect>GATE|NIGHTLY)(?P<end>-END)?"
    r"(?:[ \t]+(?P<stage>[A-Za-z_]{1,40}))?"
    r"[ \t]+(?P<kind>PASS|FAIL|INFO)"
    r"(?:[ \t]+(?P<text>[^\n]*))?"
)
_ANY_MARKER = re.compile(r"VILNA-(?:GATE|NIGHTLY)")

DIALECTS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    # dialect: (required stages in order, optional stages after them)
    "gate": (("initial", "update", "updated", "rolledback"), ("autorollback",)),
    "nightly": (
        (
            "install",
            "first_boot",
            "refresh",
            "dup",
            "reboot",
            "health",
            "rollback",
            "boot_after_rollback",
        ),
        (),
    ),
}
_MARKER_DIALECT = {"GATE": "gate", "NIGHTLY": "nightly"}

FAILURE_SIGNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("scriptlet failed", re.compile(r"scriptlet(?:[ \t]+%[a-z]+){0,2}[ \t]+failed", re.IGNORECASE)),
    ("dependency problem", re.compile(r"dependency[ \t]+problem", re.IGNORECASE)),
    ("emergency mode", re.compile(r"emergency[ \t]+mode", re.IGNORECASE)),
    ("kernel panic", re.compile(r"kernel[ \t]+panic", re.IGNORECASE)),
    (
        "dracut timeout",
        re.compile(
            r"dracut[^\n]{0,200}time(?:d)?[ -]?out|time(?:d)?[ -]?out[^\n]{0,200}dracut",
            re.IGNORECASE,
        ),
    ),
)
HEALTH_ROLLBACK = re.compile(
    r"health-checker[^\n]{0,200}roll(?:ed|ing)?[ -]?back"
    r"|roll(?:ed|ing)?[ -]?back[^\n]{0,200}health-checker",
    re.IGNORECASE,
)


@dataclass
class Marker:
    dialect: str
    stage: str  # "" for the end marker
    kind: str
    text: str
    end: bool
    line: int


@dataclass
class LogScan:
    markers: list[Marker] = field(default_factory=list)
    embedded_pass: list[int] = field(default_factory=list)
    lookalikes: list[int] = field(default_factory=list)
    signs: list[tuple[str, int]] = field(default_factory=list)
    health_rollback: list[int] = field(default_factory=list)


# Letters that look like the ASCII letters of the markers (Cyrillic, Greek).
_CONFUSABLES = str.maketrans(
    {
        "\u0410": "A",
        "\u0430": "a",
        "\u0391": "A",
        "\u03b1": "a",
        "\u0415": "E",
        "\u0435": "e",
        "\u0395": "E",
        "\u0406": "I",
        "\u0456": "i",
        "\u0399": "I",
        "\u03b9": "i",
        "\u04c0": "I",
        "\u041b": "L",
        "\u043b": "l",
        "\u039b": "L",
        "\u041d": "N",
        "\u043d": "n",
        "\u0397": "N",
        "\u03b7": "n",
        "\u0413": "G",
        "\u0433": "g",
        "\u0393": "G",
        "\u0422": "T",
        "\u0442": "t",
        "\u03a4": "T",
        "\u03c4": "t",
        "\u041c": "M",
        "\u043c": "m",
        "\u039c": "M",
        "\u0423": "Y",
        "\u0443": "y",
        "\u03a5": "Y",
        "\u0412": "B",
        "\u0392": "B",
        "\u041e": "O",
        "\u043e": "o",
        "\u039f": "O",
        "\u03bf": "o",
        "\u0405": "S",
        "\u0455": "s",
        "\u2010": "-",
        "\u2011": "-",
        "\u2012": "-",
        "\u2013": "-",
        "\u2212": "-",
        "\u2014": "-",
    }
)


def fold_lookalikes(text: str) -> str:
    """Compatibility folding plus common look-alike letters, upper case."""
    return unicodedata.normalize("NFKC", text).translate(_CONFUSABLES).upper()


def split_lines(text: str) -> list[str]:
    """Lines of a serial log: CRLF, LF and a lone CR (console overwrite) all end a line."""
    return text.replace("\r\n", "\n").replace("\r", "\n").split("\n")


def scan_log(text: str) -> LogScan:
    scan = LogScan()
    for number, raw in enumerate(split_lines(text), 1):
        line = _ANSI.sub("", raw) if "\x1b" in raw else raw
        for name, pattern in FAILURE_SIGNS:
            if pattern.search(line):
                scan.signs.append((name, number))
        if HEALTH_ROLLBACK.search(line):
            scan.health_rollback.append(number)
        folded = ""
        if "VILNA" not in line or not line.isascii():
            folded = fold_lookalikes(line)
            if "VILNA" not in folded:
                continue
        start = len(line) - len(line.lstrip(" \t"))
        stamp = _KERNEL_STAMP.match(line, start)
        if stamp:
            start = stamp.end()
        m = _MARKER.match(line, start)
        if m:
            scan.markers.append(
                Marker(
                    _MARKER_DIALECT[m.group("dialect")],
                    "" if m.group("end") else (m.group("stage") or ""),
                    m.group("kind"),
                    (m.group("text") or "").strip(),
                    bool(m.group("end")),
                    number,
                )
            )
            rest = line[m.end() :]
            if _ANY_MARKER.search(rest) and "PASS" in rest:
                scan.embedded_pass.append(number)
            continue
        embedded = False
        for found in _ANY_MARKER.finditer(line):
            tail = line[found.end() : found.end() + 200]
            if re.search(r"\bPASS\b", tail):
                embedded = True
        if embedded:
            scan.embedded_pass.append(number)
        elif (
            not _ANY_MARKER.search(line)
            and folded
            and ("VILNA-GATE" in folded or "VILNA-NIGHTLY" in folded)
        ):
            scan.lookalikes.append(number)
    return scan


@dataclass
class Verdict:
    verdict: str
    reason_key: str
    params: dict[str, Any] = field(default_factory=dict)
    dialect: str | None = None
    passed: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def exit_code(self) -> int:
        return 0 if self.verdict == GOOD else 1

    def reason(self, t: Translator = ENGLISH) -> str:
        return fill(self.reason_key, self.params, t)

    def line(self, t: Translator = ENGLISH) -> str:
        return f"{t(M[self.verdict])}: {self.reason(t)}"


def _stage_text(text: str) -> str:
    return f": {shown(text, 120)}" if text else ""


def judge_markers(scan: LogScan) -> Verdict:
    markers = scan.markers
    dialects = {m.dialect for m in markers}
    if not markers:
        if scan.embedded_pass:
            return Verdict(UNKNOWN, "embedded_pass", {"line": scan.embedded_pass[0]})
        return Verdict(UNKNOWN, "no_markers")
    if len(dialects) > 1:
        return Verdict(BAD, "mixed_dialects")
    dialect = dialects.pop()
    required, optional = DIALECTS[dialect]
    order = required + optional
    passed: list[str] = []
    ends: list[Marker] = []
    for m in markers:
        if m.end:
            if m.kind == "INFO":
                continue
            ends.append(m)
            if m.kind == "FAIL":
                return Verdict(
                    BAD, "end_failed", {"text": _stage_text(m.text)}, dialect, list(passed)
                )
            continue
        if not m.stage:
            continue
        if m.kind == "FAIL":
            return Verdict(
                BAD,
                "stage_failed",
                {"stage": m.stage, "text": _stage_text(m.text)},
                dialect,
                list(passed),
            )
        if m.kind != "PASS":
            continue
        if m.stage not in order:
            return Verdict(
                BAD,
                "out_of_order",
                {"stage": m.stage, "expected": "a known stage"},
                dialect,
                list(passed),
            )
        if passed and m.stage == passed[-1]:
            continue  # the same stage again after a repeated boot
        if m.stage in passed or len(passed) >= len(order) or m.stage != order[len(passed)]:
            expected = order[len(passed)] if len(passed) < len(order) else "nothing more"
            return Verdict(
                BAD,
                "out_of_order",
                {"stage": m.stage, "expected": expected},
                dialect,
                list(passed),
            )
        passed.append(m.stage)
    if ends and ends[-1].kind == "PASS":
        missing = [s for s in required if s not in passed]
        if missing:
            return Verdict(
                BAD, "end_pass_missing", {"missing": ", ".join(missing)}, dialect, passed
            )
    if not ends:
        return Verdict(UNKNOWN, "no_end", {}, dialect, passed)
    return Verdict(GOOD, "all_passed", {}, dialect, passed)


# --- the JSON summary --------------------------------------------------------------------


def _depth(value: Any, level: int = 0) -> int:
    if level > MAX_SUMMARY_DEPTH:
        return level
    if isinstance(value, dict):
        return max((_depth(v, level + 1) for v in value.values()), default=level)
    if isinstance(value, list):
        return max((_depth(v, level + 1) for v in value), default=level)
    return level


@dataclass
class Summary:
    dialect: str | None
    steps: dict[str, str]
    end: str | None
    run: str | None


def parse_summary(data: bytes, path: str) -> Summary:
    if data.startswith(b"\xef\xbb\xbf"):
        raise InputError("bom", path=path)
    if b"\x00" in data:
        raise InputError("summary_nul", path=path)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise InputError("summary_utf8", path=path) from None

    duplicates: list[str] = []

    def pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
        seen: dict[str, Any] = {}
        for k, v in items:
            if k in seen:
                duplicates.append(k)
            seen[k] = v
        return seen

    def big_int(digits: str) -> int:
        if len(digits) > MAX_JSON_INT_DIGITS:
            raise ValueError("integer too long")
        return int(digits)

    def no_constant(name: str) -> Any:
        raise ValueError(f"{name} is not allowed")

    try:
        obj = json.loads(
            text, object_pairs_hook=pairs, parse_int=big_int, parse_constant=no_constant
        )
    except RecursionError:
        raise InputError("summary_depth", path=path, limit=MAX_SUMMARY_DEPTH) from None
    except ValueError as e:
        raise InputError("summary_json", path=path, why=str(e)[:80]) from None
    if duplicates:
        raise InputError("summary_duplicate", path=path, name=duplicates[0])
    if _depth(obj) > MAX_SUMMARY_DEPTH:
        raise InputError("summary_depth", path=path, limit=MAX_SUMMARY_DEPTH)
    if not isinstance(obj, dict):
        raise InputError("summary_shape", path=path, why="the summary must be a JSON object")
    allowed = {"format", "dialect", "steps", "end", "run"}
    extra = sorted(set(obj) - allowed)
    if extra:
        raise InputError("summary_shape", path=path, why=f"unknown key {shown(extra[0])}")
    if obj.get("format", "vilna-nightly-summary/1") != "vilna-nightly-summary/1":
        raise InputError("summary_shape", path=path, why="unknown format")
    dialect = obj.get("dialect")
    if dialect is not None and dialect not in DIALECTS:
        raise InputError("summary_shape", path=path, why="dialect must be gate or nightly")
    raw_steps = obj.get("steps")
    steps: dict[str, str] = {}
    if isinstance(raw_steps, dict):
        items: list[tuple[str, Any]] = list(raw_steps.items())
    elif isinstance(raw_steps, list):
        items = []
        for entry in raw_steps:
            if (
                not isinstance(entry, dict)
                or set(entry) - {"name", "result"}
                or not isinstance(entry.get("name"), str)
            ):
                raise InputError("summary_shape", path=path, why="each step is {name, result}")
            items.append((entry["name"], entry.get("result")))
    else:
        raise InputError("summary_shape", path=path, why="steps must be an object or a list")
    if len(items) > MAX_SUMMARY_STEPS:
        raise InputError("summary_shape", path=path, why="too many steps")
    known: set[str] = set()
    for d in DIALECTS.values():
        known |= set(d[0]) | set(d[1])
    for name, result in items:
        if name in steps:
            raise InputError("summary_duplicate", path=path, name=name)
        if name not in known:
            raise InputError("summary_shape", path=path, why=f"unknown step {shown(name)}")
        if result not in ("pass", "fail", "skip"):
            raise InputError(
                "summary_shape",
                path=path,
                why=f"step {shown(name)}: result must be pass, fail or skip",
            )
        steps[name] = result
    end = obj.get("end")
    if end is not None and end not in ("pass", "fail"):
        raise InputError("summary_shape", path=path, why="end must be pass or fail")
    run = obj.get("run")
    if run is not None and (not isinstance(run, str) or len(run) > 200):
        raise InputError("summary_shape", path=path, why="run must be a short string")
    return Summary(dialect, steps, end, run)


# --- the verdict of one run --------------------------------------------------------------


def judge_run(log: bytes, summary: Summary | None = None) -> Verdict:
    if b"\x00" in log:
        return Verdict(UNKNOWN, "nul")
    try:
        text = log.decode("utf-8")
    except UnicodeDecodeError:
        return Verdict(UNKNOWN, "bad_utf8")
    scan = scan_log(text)
    v = judge_markers(scan)
    notes = v.notes
    if scan.lookalikes:
        notes.append(fill("lookalike", {"line": scan.lookalikes[0]}, ENGLISH))

    auto_ok = "autorollback" in v.passed
    signs = list(scan.signs)
    if scan.health_rollback and not auto_ok:
        signs.append(("health-checker rollback", scan.health_rollback[0]))
    if signs and v.verdict != BAD:
        name, line = min(signs, key=lambda s: s[1])
        v = Verdict(BAD, "failure_sign", {"sign": name, "line": line}, v.dialect, v.passed, notes)
    if v.verdict != BAD and scan.embedded_pass:
        v = Verdict(
            UNKNOWN, "embedded_pass", {"line": scan.embedded_pass[0]}, v.dialect, v.passed, notes
        )

    if summary is not None:
        v = _cross_check(v, summary)
    return v


def _cross_check(v: Verdict, s: Summary) -> Verdict:
    if (
        s.dialect is not None
        and v.dialect is not None
        and s.dialect != v.dialect
        and v.verdict != BAD
    ):
        return Verdict(
            BAD,
            "dialect_disagrees",
            {"want": s.dialect, "got": v.dialect},
            v.dialect,
            v.passed,
            v.notes,
        )
    dialect = v.dialect or s.dialect
    if v.verdict != BAD and s.end == "fail":
        return Verdict(BAD, "summary_failed", {"stage": "end"}, dialect, v.passed, v.notes)
    failed = sorted(name for name, result in s.steps.items() if result == "fail")
    if failed and v.verdict != BAD:
        return Verdict(BAD, "summary_failed", {"stage": failed[0]}, dialect, v.passed, v.notes)
    if v.verdict == BAD:
        return v
    for name, result in sorted(s.steps.items()):
        if result == "pass" and v.verdict == GOOD and name not in v.passed:
            return Verdict(BAD, "summary_disagrees", {"stage": name}, dialect, v.passed, v.notes)
        if result != "pass" and name in v.passed:
            return Verdict(BAD, "summary_disagrees", {"stage": name}, dialect, v.passed, v.notes)
    if v.verdict != GOOD:
        return v
    if dialect is None:
        return v
    required, _optional = DIALECTS[dialect]
    for name in required:
        if s.steps.get(name) != "pass":
            return Verdict(
                UNKNOWN, "summary_incomplete", {"stage": name}, dialect, v.passed, v.notes
            )
    if s.end is None:
        return Verdict(UNKNOWN, "summary_incomplete", {"stage": "end"}, dialect, v.passed, v.notes)
    return v


# --- command line ------------------------------------------------------------------------


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Any:
        self.print_usage(sys.stderr)
        print(f"{self.prog}: error: {shown(message, 300)}", file=sys.stderr)
        raise SystemExit(2)


def build_parser() -> argparse.ArgumentParser:
    p = _Parser(
        prog="nightly_update_verdict.py",
        description=(
            "Verdict (good, bad or unknown) of a nightly QEMU run install -> update -> rollback, "
            "from its serial log and optional JSON summary. "
            "Switched off unless VILNA_NIGHTLY_UPDATE_VERDICT=1."
        ),
    )
    sub = p.add_subparsers(dest="command", metavar="{verdict,promote-check}")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="machine-readable output")
    common.add_argument("--lang", help="language of the messages")
    common.add_argument("--localedir", help="where the gettext catalogues are")
    v = sub.add_parser("verdict", parents=[common], help="verdict of one run")
    v.add_argument("log", nargs="?", default="-", help="serial log, or - for stdin")
    v.add_argument("--summary", help="JSON summary of the steps")
    pc = sub.add_parser(
        "promote-check",
        parents=[common],
        help="is 'test -> stable' allowed: the last N runs must be good",
    )
    pc.add_argument(
        "runs",
        nargs="*",
        help="runs oldest first: serial.log or serial.log+summary.json",
    )
    pc.add_argument(
        "--need", default=str(DEFAULT_NEED), help=f"good runs in a row (default {DEFAULT_NEED})"
    )
    return p


def _verdict_json(v: Verdict, t: Translator) -> dict[str, Any]:
    return {
        "verdict": v.verdict,
        "reason": v.reason(t),
        "dialect": v.dialect,
        "stages_passed": v.passed,
        "notes": v.notes,
        "exit": v.exit_code,
    }


def _error(e: InputError, t: Translator, as_json: bool) -> int:
    message = fill(e.key, e.params, t)
    if as_json:
        print(json.dumps({"ok": False, "exit": 2, "error": e.key, "message": message}))
    else:
        print(f"nightly_update_verdict: {message}", file=sys.stderr)
    return 2


def _load_run(spec: str, stdin_used: list[bool]) -> tuple[bytes, Summary | None]:
    log_path, plus, summary_path = spec.partition("+")
    for p in (log_path, summary_path):
        if p == "-":
            if stdin_used[0]:
                raise InputError("stdin_twice")
            stdin_used[0] = True
    if not log_path or (plus and not summary_path):
        raise InputError("missing", path=spec)
    log = read_bytes(log_path, MAX_LOG_BYTES)
    summary = None
    if plus:
        summary = parse_summary(read_bytes(summary_path, MAX_SUMMARY_BYTES), summary_path)
    return log, summary


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    env = os.environ if env is None else env
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    try:
        args = parser.parse_args(raw_argv)
    except SystemExit as e:
        return 0 if e.code == 0 else 2
    lang = getattr(args, "lang", None)
    if lang is not None and not re.fullmatch(
        r"[A-Za-z]{2,3}(?:_[A-Za-z]{2})?(?:@[A-Za-z]+)?", lang
    ):
        print(f"nightly_update_verdict: {M['bad_lang']}", file=sys.stderr)
        return 2
    t = Translator(lang, getattr(args, "localedir", None))
    as_json = bool(getattr(args, "json", False))
    if args.command is None:
        print(f"nightly_update_verdict: {t(M['no_command'])}", file=sys.stderr)
        return 2
    if not flag_on(env):
        return _error(InputError("switched_off"), t, as_json)

    try:
        if args.command == "verdict":
            stdin_used = [False]
            log, _ = _load_run(args.log, stdin_used)
            summary = None
            if args.summary:
                if args.summary == "-" and args.log == "-":
                    raise InputError("stdin_twice")
                summary = parse_summary(read_bytes(args.summary, MAX_SUMMARY_BYTES), args.summary)
            v = judge_run(log, summary)
            if as_json:
                print(json.dumps(_verdict_json(v, t), ensure_ascii=False))
            else:
                print(v.line(t))
                for note in v.notes:
                    print(f"note: {note}", file=sys.stderr)
            return v.exit_code

        need_text = args.need
        if not re.fullmatch(r"[0-9]{1,3}", need_text) or not 1 <= int(need_text) <= MAX_NEED:
            raise InputError("bad_need", limit=MAX_NEED)
        need = int(need_text)
        runs = args.runs
        if not runs:
            raise InputError("no_runs")
        if len(runs) > MAX_RUNS:
            raise InputError("too_many_runs", limit=MAX_RUNS)
        stdin_used = [False]
        results: list[tuple[str, Verdict]] = []
        for spec in runs:
            log, summary = _load_run(spec, stdin_used)
            results.append((spec, judge_run(log, summary)))
    except InputError as e:
        return _error(e, t, as_json)

    tail = results[-need:]
    allowed = len(results) >= need and all(v.verdict == GOOD for _, v in tail)
    if allowed:
        message = fill("promote_ok", {"need": need}, t)
        code = 0
    elif len(results) < need:
        message = fill("promote_few", {"count": len(results), "need": need}, t)
        code = 1
    else:
        bad_index = next(i for i, item in enumerate(tail) if item[1].verdict != GOOD)
        name, v = tail[bad_index]
        message = fill(
            "promote_not_good",
            {
                "index": len(results) - len(tail) + bad_index + 1,
                "name": name,
                "verdict": v.verdict,
                "reason": v.reason(t),
            },
            t,
        )
        code = 1
    if as_json:
        print(
            json.dumps(
                {
                    "allowed": allowed,
                    "need": need,
                    "message": message,
                    "runs": [
                        {"run": shown(name, 200), "verdict": v.verdict, "reason": v.reason(t)}
                        for name, v in results
                    ],
                    "exit": code,
                },
                ensure_ascii=False,
            )
        )
    else:
        print(("ok: " if allowed else "refused: ") + message)
    return code


if __name__ == "__main__":
    sys.exit(main())
