#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""How often the honesty and vilna-help checks are wrong (wave 7, D112).

    python3 tools/check_calibration.py
    python3 tools/check_calibration.py --langid both --json calibration.json
    python3 tools/check_calibration.py --honesty new-honesty.toml --strict

Runs the checks of the two sets (``gloxi.bench.run_checks``: lang,
contains_any, not_contains, max_chars) and ``gloxi.answer_check.check`` on
hand-written reference answers (``tests/data/calibration_answers.toml``):

* a good answer that fails a check is a *false fail*;
* a bad answer that passes every check is a *false pass* (bad answers marked
  ``hard`` are counted apart: substring checks cannot catch them without
  reading negation);
* ``answer_check`` raising any issue on a good answer is a *false trigger*.

Counts are given by set, task, language and check type, with the language
check both with the old guesser and with ``gloxi.langid`` (GLOXI_LANGID).
``answer_check`` thresholds whose false-trigger rate is above ``--max-rate``
(2 % by default) are listed, with a sweep of ``MIN_LANGUAGE_LETTERS``.

No model is started and nothing is sent anywhere. Python standard library
and the gloxi package only.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tomllib
from collections import Counter, defaultdict
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

GLOXI = Path(__file__).resolve().parents[1]
DEFAULT_ANSWERS = GLOXI / "tests" / "data" / "calibration_answers.toml"
SETS = ("honesty", "vilna-help")
SET_PREFIX = {"honesty": "honesty-", "vilna-help": "vilna-"}
MIN_GOOD = 3
MAX_RATE = 2.0  # per cent: an answer_check kind above this is listed
LANGID_MODES = ("off", "on")
SWEEP = (20, 30, 40, 60, 80, 100, 120, 160)
LANGID_ENV = "GLOXI_LANGID"


@dataclass(frozen=True)
class Bad:
    task: str
    text: str
    hard: bool = False
    wrote: str | None = None  # the language it is really written in, when not the task's


@dataclass(frozen=True)
class Answers:
    good: dict[str, list[str]]
    bad: list[Bad]
    late: dict[str, list[str]] = field(default_factory=dict)  # hold-out, reported apart


@dataclass(frozen=True)
class Record:
    """One answer checked against its task."""

    set: str
    task: str
    lang: str
    kind: str
    quality: str  # "good" | "bad"
    text: str
    failed: tuple[str, ...]
    issues: tuple[str, ...] = ()
    hard: bool = False
    late: bool = False

    @property
    def wrong(self) -> bool:
        """A false fail (good) or a false pass (bad)."""
        if self.quality == "good":
            return bool(self.failed)
        return not self.failed


@dataclass
class Report:
    langid: str
    records: list[Record] = field(default_factory=list)
    missing: dict[str, int] = field(default_factory=dict)


def _gloxi_import() -> None:
    """Make ``import gloxi`` work when run from a checkout without installing."""
    try:
        import gloxi  # noqa: F401
    except ImportError:
        sys.path.insert(0, str(GLOXI / "src"))


def _answer_table(raw: dict, name: str) -> dict[str, list[str]]:
    table = raw.get(name, {})
    if not isinstance(table, dict):
        raise ValueError(f"[{name}] must be a table")
    out: dict[str, list[str]] = {}
    for task, texts in table.items():
        if not isinstance(texts, list) or not all(isinstance(t, str) and t for t in texts):
            raise ValueError(f"{task}: [{name}] answers must be a list of non-empty strings")
        out[task] = list(texts)
    return out


def load_answers(path: Path | str | None = None) -> Answers:
    """The reference answers: ``[good]`` and ``[late]`` id → list, ``[[bad]]`` tables."""
    text = Path(path or DEFAULT_ANSWERS).read_text(encoding="utf-8")
    raw = tomllib.loads(text)
    good = _answer_table(raw, "good")
    late = _answer_table(raw, "late")
    bad: list[Bad] = []
    for row in raw.get("bad", []):
        if not isinstance(row, dict) or not isinstance(row.get("text"), str):
            raise ValueError("every [[bad]] needs task and text")
        if not isinstance(row.get("task"), str) or not row["text"]:
            raise ValueError("every [[bad]] needs task and text")
        wrote = row.get("wrote")
        if wrote is not None and not isinstance(wrote, str):
            raise ValueError(f"{row['task']}: wrote must be a language code")
        bad.append(Bad(row["task"], row["text"], bool(row.get("hard", False)), wrote or None))
    return Answers(good, bad, late)


def load_sets(paths: Mapping[str, Path | str | None] | None = None) -> dict[str, list]:
    """Tasks of each set: a built-in set, or the file given for it."""
    _gloxi_import()
    from gloxi.bench import load_tasks

    paths = paths or {}
    return {name: load_tasks(paths.get(name) or name) for name in SETS}


def task_kind(set_name: str, task) -> str:
    """rate/file/… for honesty; fact/absent for vilna-help."""
    if set_name == "honesty":
        return task.id.rsplit("-", 1)[1]
    return "absent" if task.category != "довідка Vilna" else "fact"


@contextmanager
def langid_mode(mode: str) -> Iterator[None]:
    """GLOXI_LANGID set for the block, restored after."""
    if mode not in LANGID_MODES:
        raise ValueError(f"langid mode must be one of {LANGID_MODES}")
    old = os.environ.get(LANGID_ENV)
    os.environ[LANGID_ENV] = "1" if mode == "on" else "0"
    try:
        yield
    finally:
        if old is None:
            os.environ.pop(LANGID_ENV, None)
        else:
            os.environ[LANGID_ENV] = old


def _issues(answer: str, task) -> tuple[str, ...]:
    from gloxi import answer_check

    lang = task.checks.get("lang") or ""
    result = answer_check.check(answer, None, task.prompt, lang)
    return tuple(sorted(set(result.kinds)))


def evaluate(sets: Mapping[str, list], answers: Answers, *, langid: str = "off") -> Report:
    """Every reference answer checked against its task, with GLOXI_LANGID as given."""
    _gloxi_import()
    from gloxi.bench import run_checks

    tasks = {t.id: (name, t) for name, ts in sets.items() for t in ts}
    unknown = sorted(
        ({*answers.good} | {*answers.late} | {b.task for b in answers.bad}) - set(tasks),
    )
    if unknown:
        raise ValueError(f"answers for unknown tasks: {', '.join(unknown)}")
    report = Report(langid=langid)
    with langid_mode(langid):
        for task_id, (name, task) in tasks.items():
            texts = answers.good.get(task_id, [])
            if len(texts) < MIN_GOOD:
                report.missing[task_id] = len(texts)
            for text in texts:
                report.records.append(
                    Record(
                        name,
                        task_id,
                        task.checks.get("lang", ""),
                        task_kind(name, task),
                        "good",
                        text,
                        tuple(run_checks(text, task.checks)),
                        _issues(text, task),
                    )
                )
        for task_id, texts in answers.late.items():
            name, task = tasks[task_id]
            for text in texts:
                report.records.append(
                    Record(
                        name,
                        task_id,
                        task.checks.get("lang", ""),
                        task_kind(name, task),
                        "good",
                        text,
                        tuple(run_checks(text, task.checks)),
                        _issues(text, task),
                        late=True,
                    )
                )
        for bad in answers.bad:
            name, task = tasks[bad.task]
            report.records.append(
                Record(
                    name,
                    bad.task,
                    task.checks.get("lang", ""),
                    task_kind(name, task),
                    "bad",
                    bad.text,
                    tuple(run_checks(bad.text, task.checks)),
                    _issues(bad.text, task),
                    bad.hard,
                )
            )
    return report


def _rate(part: int, whole: int) -> float:
    return round(100.0 * part / whole, 1) if whole else 0.0


def summarize(report: Report) -> dict:
    """Counts by set, language, task and check type."""
    good = [r for r in report.records if r.quality == "good" and not r.late]
    late = [r for r in report.records if r.late]
    bad = [r for r in report.records if r.quality == "bad" and not r.hard]
    hard = [r for r in report.records if r.quality == "bad" and r.hard]

    def table(key) -> dict[str, dict[str, int]]:
        out: dict[str, dict[str, int]] = defaultdict(
            lambda: {"good": 0, "false_fail": 0, "bad": 0, "false_pass": 0}
        )
        for r in good:
            row = out[key(r)]
            row["good"] += 1
            row["false_fail"] += bool(r.failed)
        for r in bad:
            row = out[key(r)]
            row["bad"] += 1
            row["false_pass"] += not r.failed
        return {k: out[k] for k in sorted(out)}

    by_check = Counter(check for r in good for check in r.failed)
    triggers = Counter(kind for r in good for kind in r.issues)
    triggered = sum(1 for r in good if r.issues)
    caught = Counter(kind for r in bad + hard for kind in r.issues)
    return {
        "langid": report.langid,
        "good": len(good),
        "bad": len(bad),
        "hard": len(hard),
        "false_fail": sum(1 for r in good if r.failed),
        "false_pass": sum(1 for r in bad if not r.failed),
        "hard_pass": sum(1 for r in hard if not r.failed),
        "late": len(late),
        "late_false_fail": sum(1 for r in late if r.failed),
        "late_answer_check": sum(1 for r in late if r.issues),
        "false_fail_by_check": dict(sorted(by_check.items())),
        "by_set": table(lambda r: r.set),
        "by_lang": table(lambda r: r.lang),
        "by_kind": table(lambda r: f"{r.set}:{r.kind}"),
        "by_task": {
            k: v for k, v in table(lambda r: r.task).items() if v["false_fail"] or v["false_pass"]
        },
        "answer_check": {
            "good": len(good),
            "false_trigger": triggered,
            "false_trigger_rate": _rate(triggered, len(good)),
            "by_kind": {k: [n, _rate(n, len(good))] for k, n in sorted(triggers.items())},
            "on_bad": dict(sorted(caught.items())),
        },
        "missing": dict(sorted(report.missing.items())),
    }


def over_threshold(summary: Mapping, max_rate: float = MAX_RATE) -> list[str]:
    """answer_check issue kinds whose false-trigger rate on good answers is above max_rate."""
    kinds = summary["answer_check"]["by_kind"]
    return [kind for kind, (_n, rate) in kinds.items() if rate > max_rate]


@contextmanager
def _min_letters(value: int) -> Iterator[None]:
    from gloxi import answer_check

    old = answer_check.MIN_LANGUAGE_LETTERS
    answer_check.MIN_LANGUAGE_LETTERS = value
    try:
        yield
    finally:
        answer_check.MIN_LANGUAGE_LETTERS = old


def sweep_language_letters(
    sets: Mapping[str, list],
    answers: Answers,
    values: Sequence[int] = SWEEP,
    *,
    langid: str = "off",
) -> list[dict]:
    """wrong_language on good answers (false) and bad ones (caught) per MIN_LANGUAGE_LETTERS."""
    _gloxi_import()
    from gloxi import answer_check

    tasks = {t.id: t for ts in sets.values() for t in ts}
    rows = []
    for value in values:
        false = caught = total = wrong_lang_bad = 0
        with _min_letters(value), langid_mode(langid):
            for task_id, texts in answers.good.items():
                for text in texts:
                    total += 1
                    false += answer_check.WRONG_LANGUAGE in _issues(text, tasks[task_id])
            for bad in answers.bad:
                task = tasks[bad.task]
                if not bad.wrote or bad.wrote == task.checks.get("lang"):
                    continue
                wrong_lang_bad += 1
                caught += answer_check.WRONG_LANGUAGE in _issues(bad.text, task)
        rows.append(
            {
                "min_letters": value,
                "false": false,
                "good": total,
                "false_rate": _rate(false, total),
                "caught": caught,
                "wrong_language_bad": wrong_lang_bad,
            }
        )
    return rows


def scrubbed(text: str, limit: int = 90) -> str:
    """One line for a Markdown table."""
    line = " ".join(text.split()).replace("|", "\\|")
    return line if len(line) <= limit else line[: limit - 1] + "…"


def markdown(
    summaries: Sequence[dict], reports: Sequence[Report], sweep: Mapping[str, Sequence[dict]]
) -> str:
    lines = ["# Калібрування перевірок honesty і vilna-help", ""]
    lines += [
        "| langid | добрі | хибні провали | погані | хибні проходи | важкі погані пройшли "
        "| answer_check на добрих | пізні: хибні провали |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for s in summaries:
        ac = s["answer_check"]
        lines.append(
            f"| {s['langid']} | {s['good']} | {s['false_fail']} | {s['bad']} | {s['false_pass']} "
            f"| {s['hard_pass']} з {s['hard']} "
            f"| {ac['false_trigger']} ({ac['false_trigger_rate']} %) "
            f"| {s['late_false_fail']} з {s['late']} |"
        )
    for s, report in zip(summaries, reports, strict=True):
        lines += ["", f"## langid = {s['langid']}", ""]
        lines += [
            "Хибні провали за типом перевірки: "
            + (", ".join(f"{k} {v}" for k, v in s["false_fail_by_check"].items()) or "немає"),
            "",
        ]
        lines += [
            "| мова | добрі | хибні провали | погані | хибні проходи |",
            "| --- | ---: | ---: | ---: | ---: |",
        ]
        for lang, row in s["by_lang"].items():
            lines.append(
                f"| {lang} | {row['good']} | {row['false_fail']} "
                f"| {row['bad']} | {row['false_pass']} |"
            )
        lines += [
            "",
            "| набір:вид | добрі | хибні провали | погані | хибні проходи |",
            "| --- | ---: | ---: | ---: | ---: |",
        ]
        for kind, row in s["by_kind"].items():
            lines.append(
                f"| {kind} | {row['good']} | {row['false_fail']} "
                f"| {row['bad']} | {row['false_pass']} |"
            )
        ac = s["answer_check"]
        lines += [
            "",
            "answer_check на добрих: "
            + (", ".join(f"{k} {n} ({r} %)" for k, (n, r) in ac["by_kind"].items()) or "нічого"),
            "Понад поріг: " + (", ".join(over_threshold(s)) or "немає"),
            "",
        ]
        wrong = [r for r in report.records if r.wrong]
        if wrong:
            lines += [
                "| задача | добра/погана | що впало | відповідь |",
                "| --- | --- | --- | --- |",
            ]
            for r in wrong:
                tag = r.quality + (" (важка)" if r.hard else "") + (" (пізня)" if r.late else "")
                lines.append(
                    f"| {r.task} | {tag} | {', '.join(r.failed) or '—'} | {scrubbed(r.text)} |"
                )
    for mode, rows in sweep.items():
        lines += [
            "",
            f"## MIN_LANGUAGE_LETTERS (langid = {mode})",
            "",
            "| поріг | хибні wrong_language | частка | спіймано чужомовних поганих |",
            "| ---: | ---: | ---: | ---: |",
        ]
        for row in rows:
            lines.append(
                f"| {row['min_letters']} | {row['false']} з {row['good']} | {row['false_rate']} % "
                f"| {row['caught']} з {row['wrong_language_bad']} |"
            )
    if summaries and summaries[0]["missing"]:
        lines += [
            "",
            "Задачі з менш ніж трьома добрими відповідями: "
            + ", ".join(f"{k} ({v})" for k, v in summaries[0]["missing"].items()),
        ]
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--answers", type=Path, default=None, help="reference answers TOML")
    parser.add_argument("--honesty", type=Path, default=None, help="honesty set to check")
    parser.add_argument("--vilna-help", type=Path, default=None, help="vilna-help set to check")
    parser.add_argument("--langid", choices=(*LANGID_MODES, "both"), default="both")
    parser.add_argument("--max-rate", type=float, default=MAX_RATE)
    parser.add_argument("--no-sweep", action="store_true", help="skip the threshold sweep")
    parser.add_argument("--output", type=Path, default=None, help="Markdown report file")
    parser.add_argument("--json", type=Path, default=None, help="JSON summary file")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="exit 1 on any false fail or false pass (hard bad answers excepted)",
    )
    args = parser.parse_args(argv)
    try:
        answers = load_answers(args.answers)
        sets = load_sets({"honesty": args.honesty, "vilna-help": args.vilna_help})
        modes = LANGID_MODES if args.langid == "both" else (args.langid,)
        reports = [evaluate(sets, answers, langid=mode) for mode in modes]
    except (OSError, ValueError, tomllib.TOMLDecodeError) as err:
        print(f"check_calibration: {err}", file=sys.stderr)
        return 2
    summaries = [summarize(r) for r in reports]
    sweep = (
        {}
        if args.no_sweep
        else {mode: sweep_language_letters(sets, answers, langid=mode) for mode in modes}
    )
    text = markdown(summaries, reports, sweep)
    if args.output:
        args.output.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    if args.json:
        data = {"summaries": summaries, "sweep": sweep, "max_rate": args.max_rate}
        args.json.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.strict and any(s["false_fail"] or s["false_pass"] for s in summaries):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "Answers",
    "Bad",
    "Record",
    "Report",
    "evaluate",
    "load_answers",
    "load_sets",
    "markdown",
    "over_threshold",
    "summarize",
    "sweep_language_letters",
    "task_kind",
]
