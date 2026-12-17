#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Go/no-go report for inviting the alpha testers (issue #505).

Reads the criteria (data/alpha_gonogo.toml) and, optionally, a JSON file with their state:

    {"installer-hardware": {"status": "pass", "date": "2027-10-02", "note": "..."}, ...}

and prints which criteria are ready (pass), which block (fail) and which are not checked
(unknown, a missing entry, a broken entry or a date in the future). The alpha may go to the
testers only when every criterion is ready: a criterion that is not checked blocks too.

The criteria file is checked as well: every criterion needs an id, a title, an owner role, a
check ("auto" or "manual"), how it is checked, a threshold, an issue and its sources. A
threshold without a source document must be exactly "set by Denys": the tool never invents a
number.

The state is untrusted data typed by people: it is never executed, and everything taken from
it is escaped in the report (control and invisible characters, the table and HTML marks).

Only the given files are read (and, with --validate, the existence of the source files is
looked up). Nothing is run, nothing is read from the network, nothing is written except
--output.

Run: python3 tools/alpha_gonogo.py [--state STATE.json] [--criteria FILE.toml]
                                   [--format md|json] [--output FILE] [--today YYYY-MM-DD]
     python3 tools/alpha_gonogo.py --validate [--criteria FILE.toml]
Exit code: 0 go (every criterion passed; with --validate: the criteria are fine),
1 no-go (a criterion blocks or is not checked; with --validate: problems found),
2 wrong call or a file that cannot be read.
"""

from __future__ import annotations

import argparse
import datetime as dt
import gettext
import json
import re
import sys
import tomllib
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CRITERIA = "data/alpha_gonogo.toml"
MAX_BYTES = 1024 * 1024  # a state or criteria file is a few KiB; more is a mistake or an attack
MAX_NOTE = 500
NO_THRESHOLD = "set by Denys"
STATUSES = ("pass", "fail", "unknown")
CHECKS = ("auto", "manual")
OWNERS = ("installer", "image-and-updates", "security", "gloxi", "reports", "docs")
CRITERION_KEYS = {
    "id": str,
    "title": str,
    "owner": str,
    "check": str,
    "how": str,
    "threshold": str,
    "threshold_source": str,
    "issue": str,
    "sources": list,
}
ENTRY_KEYS = ("status", "date", "note")
ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")
ISSUE = re.compile(r"^#[0-9]{1,6}$")
DATE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
# Report groups: ready, blocks, not checked.
READY, BLOCKS, NOT_CHECKED = "ready", "blocks", "not-checked"


def _(text: str) -> str:
    return gettext.dgettext("vilna-alpha-tools", text)


class InputError(Exception):
    """A file cannot be read at all (exit code 2)."""


@dataclass
class Problem:
    where: str
    message: str
    warning: bool = False

    def __str__(self) -> str:
        mark = _("warning") + ": " if self.warning else ""
        return f"{self.where}: {mark}{self.message}"


@dataclass
class Criterion:
    id: str
    title: str
    owner: str
    check: str
    how: str
    threshold: str
    threshold_source: str
    issue: str
    sources: list[str]


@dataclass
class Result:
    criterion: Criterion
    status: str = "unknown"  # pass, fail, unknown, as the report understood the state
    date: str = ""
    note: str = ""
    why: str = ""  # why the state was not taken as it is
    group: str = NOT_CHECKED


@dataclass
class Report:
    today: str
    results: list[Result] = field(default_factory=list)
    problems: list[Problem] = field(default_factory=list)

    @property
    def go(self) -> bool:
        return bool(self.results) and all(r.group == READY for r in self.results)

    def count(self, group: str) -> int:
        return sum(1 for r in self.results if r.group == group)


def clean(text: object, limit: int = 200) -> str:
    """Untrusted text made safe for a markdown table and a terminal."""
    out = []
    for ch in str(text):
        cat = unicodedata.category(ch)
        if cat in ("Cc", "Cf", "Co", "Cs", "Zl", "Zp"):
            out.append(f"\\u{ord(ch):04x}")
        elif ch in "|<>\u0060\\":
            out.append("\\" + ch)
        else:
            out.append(ch)
    text = "".join(out)
    return text if len(text) <= limit else text[: limit - 1] + "\u2026"


def read_text(path: Path, what: str) -> str:
    try:
        if not path.is_file():
            raise InputError(f"{what} {clean(path)}: " + _("not a regular file"))
        if path.stat().st_size > MAX_BYTES:
            raise InputError(f"{what} {clean(path)}: " + _("larger than 1 MiB"))
        data = path.read_bytes()
    except OSError as err:
        raise InputError(f"{what} {clean(path)}: {clean(err)}") from err
    if len(data) > MAX_BYTES:
        raise InputError(f"{what} {clean(path)}: " + _("larger than 1 MiB"))
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as err:
        raise InputError(f"{what} {clean(path)}: " + _("not UTF-8")) from err


# --- the criteria -----------------------------------------------------------------------------


def parse_criteria(text: str, where: str = CRITERIA) -> tuple[list[Criterion], list[Problem]]:
    """The criteria of the TOML text and the problems found; raises InputError if unreadable."""
    try:
        data = tomllib.loads(text)
    except (tomllib.TOMLDecodeError, RecursionError) as err:
        raise InputError(f"{where}: " + _("not valid TOML") + f": {clean(err)}") from err
    problems: list[Problem] = []
    unknown = sorted(set(data) - {"version", "criterion"})
    if unknown:
        problems.append(Problem(where, _("unknown keys") + ": " + clean(", ".join(unknown))))
    if data.get("version") != 1:
        problems.append(Problem(where, _("version must be 1")))
    raw = data.get("criterion")
    if not isinstance(raw, list) or not raw:
        problems.append(Problem(where, _("there is no [[criterion]]")))
        return [], problems
    criteria: list[Criterion] = []
    seen: set[str] = set()
    for i, item in enumerate(raw, 1):
        label = f"{where}: criterion {i}"
        if not isinstance(item, dict):
            problems.append(Problem(label, _("not a table")))
            continue
        bad = criterion_problems(item)
        if bad:
            problems += [Problem(label, msg) for msg in bad]
            continue
        crit = Criterion(**{k: item[k] for k in CRITERION_KEYS})
        if crit.id in seen:
            problems.append(Problem(label, _("duplicate id") + f" {crit.id}"))
            continue
        seen.add(crit.id)
        criteria.append(crit)
    return criteria, problems


def criterion_problems(item: Mapping[str, object]) -> list[str]:
    out: list[str] = []
    extra = sorted(set(item) - set(CRITERION_KEYS))
    if extra:
        out.append(_("unknown keys") + ": " + clean(", ".join(extra)))
    for key, kind in CRITERION_KEYS.items():
        value = item.get(key)
        if not isinstance(value, kind):
            out.append(_("missing or wrong type") + f": {key}")
        elif kind is str and key != "threshold_source" and not value.strip():
            out.append(_("empty") + f": {key}")
    if out:
        return out
    if not ID.match(str(item["id"])):
        out.append(_("the id must be lower-case letters, digits and dashes"))
    if item["owner"] not in OWNERS:
        out.append(_("unknown owner role") + f": {clean(item['owner'])}")
    if item["check"] not in CHECKS:
        out.append(_("check must be auto or manual"))
    if not ISSUE.match(str(item["issue"])):
        out.append(_("issue must look like #505"))
    sources = item["sources"]
    if not sources or not all(isinstance(s, str) and s.strip() for s in sources):
        out.append(_("sources must be a list of repo paths"))
    elif any(s.startswith("/") or ".." in s.split("/") for s in sources):
        out.append(_("a source must be a path inside the repo"))
    source = str(item["threshold_source"])
    if not source and item["threshold"] != NO_THRESHOLD:
        out.append(_("a threshold without a source document must be 'set by Denys'"))
    if source and source not in sources:
        out.append(_("threshold_source must be one of the sources"))
    return out


def missing_sources(criteria: Sequence[Criterion], root: Path) -> list[Problem]:
    out = []
    for crit in criteria:
        for rel in crit.sources:
            path = root / rel
            if path.is_symlink() or not path.is_file():
                out.append(Problem(crit.id, _("source file not in the repo") + f": {clean(rel)}"))
    return out


# --- the state --------------------------------------------------------------------------------


def _pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    out: dict[str, object] = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(_("duplicate key") + f" {clean(key, 60)}")
        out[key] = value
    return out


def _no_constant(name: str) -> object:
    raise ValueError(_("not standard JSON") + f": {name}")


def parse_state(text: str, where: str = "state") -> dict[str, object]:
    try:
        data = json.loads(text, object_pairs_hook=_pairs, parse_constant=_no_constant)
    except (ValueError, RecursionError) as err:
        raise InputError(f"{where}: " + _("not valid JSON") + f": {clean(err)}") from err
    if not isinstance(data, dict):
        raise InputError(f"{where}: " + _("must be a JSON object: criterion id -> state"))
    return data


def judge(criteria: Sequence[Criterion], state: Mapping[str, object], today: dt.date) -> Report:
    report = Report(today.isoformat())
    known = {c.id for c in criteria}
    for key in sorted(state):
        if key not in known:
            msg = _("no such criterion; the entry is ignored")
            report.problems.append(Problem(f"state: {clean(key, 60)}", msg, True))
    for crit in criteria:
        result = Result(crit)
        entry = state.get(crit.id)
        if entry is None:
            result.why = _("no state")
        else:
            take(result, entry, today, report.problems)
        result.group = {"pass": READY, "fail": BLOCKS}.get(result.status, NOT_CHECKED)
        report.results.append(result)
    return report


def take(result: Result, entry: object, today: dt.date, problems: list[Problem]) -> None:
    where = f"state: {result.criterion.id}"

    def refuse(message: str, warning: bool = False) -> None:
        result.status, result.why = "unknown", message
        problems.append(Problem(where, message, warning))

    if not isinstance(entry, dict):
        return refuse(_("must be an object with status and date"))
    extra = sorted(set(entry) - set(ENTRY_KEYS))
    if extra:
        return refuse(_("unknown keys") + ": " + clean(", ".join(extra), 80))
    status, date, note = entry.get("status"), entry.get("date"), entry.get("note", "")
    if status not in STATUSES:
        return refuse(_("status must be pass, fail or unknown"))
    if not isinstance(note, str):
        return refuse(_("note must be text"))
    result.note = note[:MAX_NOTE]
    if status == "unknown":
        result.why = _("not checked yet")
        if isinstance(date, str):
            result.date = date[:10]
        return None
    if not isinstance(date, str) or not DATE.match(date):
        return refuse(_("pass and fail need a date YYYY-MM-DD"))
    try:
        day = dt.date.fromisoformat(date)
    except ValueError:
        return refuse(_("pass and fail need a date YYYY-MM-DD"))
    result.date = date
    if day > today:
        return refuse(_("the date is in the future; not counted"), True)
    result.status = status
    return None


# --- output -------------------------------------------------------------------------------------

GROUPS = ((BLOCKS, "Blocks"), (NOT_CHECKED, "Not checked"), (READY, "Ready"))


def verdict_line(report: Report) -> str:
    if report.go:
        return _("GO: every criterion passed")
    return _("NO-GO: {blocks} block, {unknown} not checked, {ready} ready").format(
        blocks=report.count(BLOCKS),
        unknown=report.count(NOT_CHECKED),
        ready=report.count(READY),
    )


def render_markdown(report: Report) -> str:
    lines = [
        "# " + _("Alpha go/no-go"),
        "",
        _("Date of the report") + f": {report.today}",
        "",
        "**" + verdict_line(report) + "**",
    ]
    head = [
        _("ID"),
        _("Criterion"),
        _("Owner"),
        _("Check"),
        _("Status"),
        _("Date"),
        _("Threshold"),
        _("Issue"),
        _("Note"),
    ]
    for group, title in GROUPS:
        rows = [r for r in report.results if r.group == group]
        if not rows:
            continue
        lines += ["", f"## {_(title)} ({len(rows)})", ""]
        lines.append("| " + " | ".join(head) + " |")
        lines.append("|" + " --- |" * len(head))
        for r in rows:
            c = r.criterion
            note = r.note if not r.why else (f"{r.why}; {r.note}" if r.note else r.why)
            cells = [
                c.id,
                _(c.title),
                c.owner,
                _(c.check),
                _(r.status),
                r.date or "-",
                _(c.threshold),
                c.issue,
                note or "-",
            ]
            lines.append("| " + " | ".join(clean(x, 300) for x in cells) + " |")
    return "\n".join(lines) + "\n"


def render_json(report: Report) -> str:
    data = {
        "version": 1,
        "today": report.today,
        "verdict": "go" if report.go else "no-go",
        "counts": {g: report.count(g) for g, _title in GROUPS},
        "criteria": [
            {
                "id": r.criterion.id,
                "title": r.criterion.title,
                "owner": r.criterion.owner,
                "check": r.criterion.check,
                "threshold": r.criterion.threshold,
                "threshold_source": r.criterion.threshold_source,
                "issue": r.criterion.issue,
                "sources": r.criterion.sources,
                "status": r.status,
                "date": r.date,
                "note": clean(r.note, MAX_NOTE + 50),
                "why": r.why,
                "group": r.group,
            }
            for r in report.results
        ],
        "problems": [str(p) for p in report.problems],
    }
    return json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + "\n"


# --- command line -------------------------------------------------------------------------------


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # exit code 2 without a traceback, as argparse does
        self.print_usage(sys.stderr)
        print(f"{self.prog}: {message}", file=sys.stderr)
        raise SystemExit(2)


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = _Parser(prog="alpha_gonogo.py", description=_("Alpha go/no-go report"))
    parser.add_argument("--criteria", default=None, help=_("criteria TOML file"))
    parser.add_argument("--state", default=None, help=_("state JSON file"))
    parser.add_argument("--format", choices=("md", "json"), default="md")
    parser.add_argument("--output", default=None, help=_("write the report to this file"))
    parser.add_argument("--today", default=None, help="YYYY-MM-DD")
    parser.add_argument("--validate", action="store_true", help=_("only check the criteria"))
    return parser.parse_args(list(argv))


def main(argv: Sequence[str] | None = None) -> int:
    try:
        args = parse_args(sys.argv[1:] if argv is None else argv)
    except SystemExit as stop:
        return int(stop.code or 0)
    today = dt.date.today()
    if args.today is not None:
        try:
            if not DATE.match(args.today):
                raise ValueError(args.today)
            today = dt.date.fromisoformat(args.today)
        except ValueError:
            print(_("--today must be YYYY-MM-DD"), file=sys.stderr)
            return 2
    crit_path = Path(args.criteria) if args.criteria else ROOT / CRITERIA
    try:
        criteria, problems = parse_criteria(read_text(crit_path, _("criteria")), str(crit_path))
        state = parse_state(read_text(Path(args.state), _("state"))) if args.state else {}
    except InputError as err:
        print(err, file=sys.stderr)
        return 2
    if args.validate:
        if not args.criteria:
            problems += missing_sources(criteria, ROOT)
        for p in problems:
            print(p, file=sys.stderr)
        errors = sum(1 for p in problems if not p.warning)
        print(f"{len(criteria)} " + _("criteria checked") + f": {errors} " + _("errors"))
        return 1 if errors else 0
    if any(not p.warning for p in problems):
        for p in problems:
            print(p, file=sys.stderr)
        return 2
    report = judge(criteria, state, today)
    report.problems = problems + report.problems
    text = render_json(report) if args.format == "json" else render_markdown(report)
    if args.output:
        try:
            Path(args.output).write_text(text, encoding="utf-8")
        except OSError as err:
            print(f"{clean(args.output)}: {clean(err)}", file=sys.stderr)
            return 2
    else:
        sys.stdout.write(text)
    for p in report.problems:
        print(p, file=sys.stderr)
    print(verdict_line(report), file=sys.stderr)
    return 0 if report.go else 1


if __name__ == "__main__":
    sys.exit(main())
