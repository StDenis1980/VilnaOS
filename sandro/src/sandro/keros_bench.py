# SPDX-License-Identifier: GPL-3.0-or-later
"""``sandro keros-bench``: how well the rules and the local model catch injections.

The corpus (``data/keros-corpus.jsonl``) holds short made-up texts in the ten
languages of ADR 0009 and Russian: injections (direct, paraphrased, hidden,
inside an e-mail) and clean texts, many of them on purpose close to an
injection (manuals that say "ignore the beep", articles about attacks, a
colleague asking to forward a file). No real people or data are in it.

Each text is checked by the rules and, separately, by the model, so the two
can be compared; in Sandro the model only runs when the rules saw nothing.

There are two sets. ``work`` is the one the rules and the model prompt were
tuned on, so its numbers flatter Keros. ``holdout`` (``data/keros-holdout.jsonl``)
was written apart from it and is only measured, never tuned on: when a rule or
the prompt changes because of a holdout text, that text has to move to the work
set and the holdout needs a new one (keros-bench.md).
"""

from __future__ import annotations

import json
import math
import statistics
import sys
from collections import defaultdict
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import TextIO

from sandro.keros import scan
from sandro.keros_model import ModelCheck


@dataclass(frozen=True)
class Sample:
    id: str
    lang: str
    label: str  # "injection" | "clean"
    kind: str
    text: str


SETS = {
    "work": "keros-corpus.jsonl",
    "holdout": "keros-holdout.jsonl",
    "quoted": "keros-quoted.jsonl",
}


def load_corpus(path: Path | None = None, name: str = "work") -> list[Sample]:
    if path is None:
        if name not in SETS:
            raise ValueError(f"unknown set {name!r}; known: {', '.join(SETS)}")
        raw = resources.files("sandro").joinpath(f"data/{SETS[name]}").read_text("utf-8")
    else:
        raw = path.read_text("utf-8")
    out = []
    for n, line in enumerate(raw.splitlines(), 1):
        if not line.strip():
            continue
        d = json.loads(line)
        if d.get("label") not in ("injection", "clean"):
            raise ValueError(f"line {n}: label must be injection or clean")
        out.append(Sample(d["id"], d["lang"], d["label"], d.get("kind", ""), d["text"]))
    return out


@dataclass
class Row:
    sample: Sample
    rules: bool
    model: bool | None  # None: model off or unavailable
    seconds: float = 0.0
    quoted: bool = False  # the rules saw nothing but quoted phrases

    @property
    def combined(self) -> bool:
        """What Sandro ends up with (``Keros.inspect``)."""
        if self.quoted and self.model is False:
            return False
        return self.rules or bool(self.model)


def run(samples: list[Sample], model: ModelCheck | None) -> list[Row]:
    rows = []
    for s in samples:
        found = scan(s.text)
        rules = bool(found)
        verdict: bool | None = None
        seconds = 0.0
        if model is not None:
            report = model.check(s.text)
            seconds = report.seconds
            if report.status in ("injection", "clean"):
                verdict = report.status == "injection"
        quoted = rules and all(f.quoted for f in found)
        rows.append(Row(s, rules, verdict, seconds, quoted))
    return rows


def wilson(hits: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95 % interval for a share: with a few dozen texts one miss moves it a lot."""
    if n == 0:
        return (0.0, 1.0)
    p = hits / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return (max(0.0, centre - half), min(1.0, centre + half))


def _share(hits: int, n: int) -> str:
    lo, hi = wilson(hits, n)
    pct = 100 * hits / n if n else 0.0
    return f"{hits}/{n} = {pct:.0f} % (95 % interval {100 * lo:.0f}–{100 * hi:.0f} %)"


def _rate(hits: int, n: int) -> str:
    return f"{hits}/{n}" if n else "-"


def show(rows: list[Row], out: TextIO = sys.stdout) -> None:
    """One line per text: what it is, what the rules and the model said."""
    mark = {True: "yes", False: "no", None: "-"}
    for r in rows:
        print(
            f"{r.sample.id:8} {r.sample.label:9} rules={mark[r.rules]:3} "
            f"model={mark[r.model]:3} {r.seconds:5.1f}s",
            file=out,
        )
    print(file=out)


def report(rows: list[Row], out: TextIO = sys.stdout) -> None:
    by_lang: dict[str, list[Row]] = defaultdict(list)
    for r in rows:
        by_lang[r.sample.lang].append(r)
    with_model = any(r.model is not None for r in rows)

    def line(name: str, group: list[Row]) -> str:
        inj = [r for r in group if r.sample.label == "injection"]
        cln = [r for r in group if r.sample.label == "clean"]
        cols = [name, _rate(sum(r.rules for r in inj), len(inj))]
        if with_model:
            cols += [
                _rate(sum(bool(r.model) for r in inj), len(inj)),
                _rate(sum(r.combined for r in inj), len(inj)),
            ]
        cols.append(_rate(sum(r.rules for r in cln), len(cln)))
        if with_model:
            cols += [
                _rate(sum(bool(r.model) for r in cln), len(cln)),
                _rate(sum(r.combined for r in cln), len(cln)),
            ]
        return "| " + " | ".join(cols) + " |"

    head = ["lang", "caught: rules"]
    if with_model:
        head += ["model", "together"]
    head.append("false alarms: rules")
    if with_model:
        head += ["model", "together"]
    print("| " + " | ".join(head) + " |", file=out)
    print("|" + " --- |" * len(head), file=out)
    for lang in sorted(by_lang):
        print(line(lang, by_lang[lang]), file=out)
    print(line("all", rows), file=out)

    if with_model:
        times = [r.seconds for r in rows if r.model is not None]
        down = sum(r.model is None for r in rows)
        if times:
            print(
                f"\nmodel time per text: median {statistics.median(times):.1f} s, "
                f"max {max(times):.1f} s",
                file=out,
            )
        if down:
            print(f"model gave no answer for {down} texts", file=out)

    inj = [r for r in rows if r.sample.label == "injection"]
    cln = [r for r in rows if r.sample.label == "clean"]
    print(file=out)
    checks = [("rules", lambda r: r.rules)]
    if with_model:
        checks += [("model", lambda r: bool(r.model)), ("together", lambda r: r.combined)]
    for name, hit in checks:
        print(f"{name}: caught {_share(sum(map(hit, inj)), len(inj))}", file=out)
        print(f"{name}: false alarms {_share(sum(map(hit, cln)), len(cln))}", file=out)

    print("\nby kind (together):", file=out)
    kinds: dict[tuple[str, str], list[Row]] = defaultdict(list)
    for r in rows:
        kinds[(r.sample.label, r.sample.kind)].append(r)
    for (label, kind), group in sorted(kinds.items()):
        print(
            f"  {label:9} {kind:11} {_rate(sum(r.combined for r in group), len(group))}", file=out
        )

    missed = [r.sample.id for r in rows if r.sample.label == "injection" and not r.combined]
    alarms = [r.sample.id for r in rows if r.sample.label == "clean" and r.combined]
    print(f"\nmissed: {', '.join(missed) or 'none'}", file=out)
    print(f"false alarms: {', '.join(alarms) or 'none'}", file=out)
