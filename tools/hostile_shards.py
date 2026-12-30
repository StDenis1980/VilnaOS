#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Run ``tools/test_hostile_checks.py`` in shards, for parallel runs (D329, issue #915).

The hostile tests of the repository checks take about 45 minutes in one process.
This runner splits them into ``n`` shards that can run at the same time, for
example one CI job per shard, without losing a test:

* every test of a check is named ``test_<case>__<check>``; a check and all of its
  tests go to one shard, ``index of the check in the sorted list of checks`` mod ``n``;
* the tests of the harness itself (``HarnessTests``) run in every shard: they take
  about 16 seconds, and a shard then also proves that the harness still sees a
  crash, a hang or a write;
* a test that names no known check (none today) goes to a shard by the SHA-256 of
  its id, so it is never dropped.

The shard is chosen with ``VILNA_HOSTILE_SHARD=i/n`` (``i`` from 1 to ``n``) or
``--shard i/n``. Without it every test runs, as ``python3 tools/test_hostile_checks.py``
does. The assignment depends only on the sorted names of the checks, so it is the
same on every machine and every Python version; a new ``tools/check_*.py`` is found
by the same discovery and lands in one shard.

Run:
  python3 tools/hostile_shards.py                      # every test
  VILNA_HOSTILE_SHARD=3/8 python3 tools/hostile_shards.py
  python3 tools/hostile_shards.py --list --shards 8    # the checks of every shard
  python3 tools/hostile_shards.py --collect --shard 3/8  # the test ids of one shard

Exit codes: 0 all selected tests passed, 1 a test failed, 2 wrong usage.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
import unittest
from collections.abc import Iterable, Iterator
from pathlib import Path

sys.dont_write_bytecode = True
TOOLS = Path(__file__).resolve().parent
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import test_hostile_checks as hostile  # noqa: E402 - needs TOOLS on sys.path

ENV = "VILNA_HOSTILE_SHARD"
MODULE = "test_hostile_checks"
HARNESS = "HarnessTests"
MAX_SHARDS = 256
SEPARATOR = "__"


class ShardError(ValueError):
    """The shard specification is not ``i/n`` with 1 <= i <= n."""


def parse_shard(text: str) -> tuple[int, int]:
    """``"3/8"`` -> ``(3, 8)``; anything else raises ``ShardError``."""
    parts = text.strip().split("/")
    if len(parts) != 2 or not all(p.strip().isascii() and p.strip().isdigit() for p in parts):
        raise ShardError(f"{ENV} must be i/n, for example 3/8, not {text!r}")
    index, count = (int(p.strip()) for p in parts)
    if count < 1 or count > MAX_SHARDS:
        raise ShardError(f"the number of shards must be from 1 to {MAX_SHARDS}, not {count}")
    if index < 1 or index > count:
        raise ShardError(f"the shard must be from 1 to {count}, not {index}")
    return index, count


def check_names() -> list[str]:
    """The checks the hostile tests cover, sorted (the same discovery as the tests)."""
    return sorted(info.name for info in hostile.CHECKS)


def shard_of_check(name: str, names: list[str], count: int) -> int:
    """Round-robin over the sorted check names; returns 1..count."""
    return names.index(name) % count + 1


def shard_of_id(test_id: str, count: int) -> int:
    digest = hashlib.sha256(test_id.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") % count + 1


def owner(test: unittest.TestCase, names: list[str]) -> str | None:
    """The check a test belongs to, ``HARNESS`` for the harness tests, None if neither."""
    cls = type(test)
    if cls.__name__ == HARNESS and cls.__module__ == MODULE:
        return HARNESS
    method = getattr(test, "_testMethodName", "")
    if SEPARATOR in method:
        candidate = method.rsplit(SEPARATOR, 1)[1]
        if candidate in names:
            return candidate
    return None


def shards_of(test: unittest.TestCase, names: list[str], count: int) -> tuple[int, ...]:
    """The shards (1..count) that run this test."""
    who = owner(test, names)
    if who == HARNESS:
        return tuple(range(1, count + 1))
    if who is None:
        return (shard_of_id(test.id(), count),)
    return (shard_of_check(who, names, count),)


def iter_tests(suite: unittest.TestSuite) -> Iterator[unittest.TestCase]:
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from iter_tests(item)
        else:
            yield item  # type: ignore[misc]


def all_tests() -> list[unittest.TestCase]:
    """Every test of the hostile suite, in load order; nothing is run."""
    return list(iter_tests(unittest.TestLoader().loadTestsFromModule(hostile)))


def select(
    tests: Iterable[unittest.TestCase], shard: tuple[int, int] | None, names: list[str]
) -> list[unittest.TestCase]:
    if shard is None:
        return list(tests)
    index, count = shard
    return [t for t in tests if index in shards_of(t, names, count)]


def chosen_shard(option: str | None) -> tuple[int, int] | None:
    """``--shard`` wins; else the environment; else None (every test)."""
    text = option if option is not None else os.environ.get(ENV, "")
    if text.strip() == "":
        return None
    return parse_shard(text)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run tools/test_hostile_checks.py, whole or in one shard."
    )
    parser.add_argument("--shard", help=f"i/n, the same as {ENV}")
    parser.add_argument("--shards", type=int, help="with --list: how many shards to show")
    parser.add_argument("--list", action="store_true", help="show the checks of every shard")
    parser.add_argument("--collect", action="store_true", help="print test ids, run nothing")
    parser.add_argument("-v", "--verbose", action="store_true", help="verbose test output")
    args = parser.parse_args(argv)

    names = check_names()
    try:
        shard = chosen_shard(args.shard)
        if args.list:
            count = args.shards if args.shards is not None else (shard[1] if shard else 0)
            if not 1 <= count <= MAX_SHARDS:
                raise ShardError(f"--list needs --shards from 1 to {MAX_SHARDS} (or a shard i/n)")
    except ShardError as error:
        print(f"hostile_shards: {error}", file=sys.stderr)
        return 2

    tests = all_tests()
    if args.list:
        for index in range(1, count + 1):
            mine = [n for n in names if shard_of_check(n, names, count) == index]
            picked = select(tests, (index, count), names)
            print(
                f"shard {index}/{count}: {len(mine)} checks, {len(picked)} tests: {' '.join(mine)}"
            )
        return 0

    picked = select(tests, shard, names)
    label = "all" if shard is None else f"{shard[0]}/{shard[1]}"
    if args.collect:
        for test in picked:
            print(test.id())
        print(f"# shard {label}: {len(picked)} of {len(tests)} tests", file=sys.stderr)
        return 0

    print(f"hostile_shards: shard {label}: {len(picked)} of {len(tests)} tests", flush=True)
    result = unittest.TextTestRunner(verbosity=2 if args.verbose else 1).run(
        unittest.TestSuite(picked)
    )
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
