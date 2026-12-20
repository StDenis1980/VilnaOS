# SPDX-License-Identifier: GPL-3.0-or-later
"""The calc bench set: its numbers are exact, and gloxi.own.calc agrees with them."""

from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

from gloxi.bench import load_tasks, run_checks
from gloxi.own.calc import calculate

ROOT = Path(__file__).resolve().parents[1]
GENERATOR = ROOT / "tools" / "make_calc_cases.py"
TOML = ROOT / "src" / "gloxi" / "bench" / "calc_cases.toml"


def _generator():
    spec = importlib.util.spec_from_file_location("make_calc_cases", GENERATOR)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_committed_sets_are_what_the_generator_writes():
    for which, toml in (
        ("calc", TOML),
        ("fn", TOML.with_name("calc_fn_cases.toml")),
        ("pct", TOML.with_name("calc_pct_cases.toml")),
        ("words", TOML.with_name("calc_words_cases.toml")),
    ):
        out = subprocess.run(
            [sys.executable, str(GENERATOR), which], capture_output=True, text=True, check=True
        ).stdout
        assert out == toml.read_text(encoding="utf-8"), which


def test_calculate_gives_the_exact_number_for_every_case():
    gen = _generator()
    for _kind, expr, _texts in [*gen.CASES, *gen.FN_CASES, *gen.PCT_CASES, *gen.WORDS_CASES]:
        exact = gen.exact(expr)
        assert Decimal(exact.numerator) / Decimal(exact.denominator) == calculate(expr), expr


def test_check_accepts_separators_and_refuses_wrong_digits():
    task = next(t for t in load_tasks("calc") if t.id == "calc-en-mul")
    for right in ("44839917", "44 839 917", "44,839,917", "= 44.839.917."):
        assert not run_checks(right, task.checks)
    for wrong in ("44839971", "144839917", "448399170"):
        assert run_checks(wrong, task.checks)
    assert len(re.findall(r"\[\[task\]\]", TOML.read_text(encoding="utf-8"))) == 60
