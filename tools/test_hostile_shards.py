#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""D329 (issue #915): the shards of ``tools/hostile_shards.py`` cover every hostile test.

The tests only load the hostile suite (``unittest`` discovery); no hostile test is
run, so the file takes seconds, not the 45 minutes of the full hostile run.

Run: python3 tools/test_hostile_shards.py
     python3 -m pytest -q tools/test_hostile_shards.py
"""

from __future__ import annotations

import os
import subprocess
import sys
import unittest
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True
TOOLS = Path(__file__).resolve().parent
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import hostile_shards as hs  # noqa: E402 - needs TOOLS on sys.path

COUNTS = (1, 2, 3, 4, 5, 6, 7, 8, 12, 16)


class ShardCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.names = hs.check_names()
        cls.tests = hs.all_tests()
        cls.ids = [t.id() for t in cls.tests]

    def shard_ids(self, index: int, count: int) -> list[str]:
        return [t.id() for t in hs.select(self.tests, (index, count), self.names)]


class Coverage(ShardCase):
    """The union of the shards is the full list, and the shards do not overlap."""

    def test_the_suite_is_loaded_whole(self) -> None:
        self.assertEqual(len(self.ids), len(set(self.ids)), "duplicate test ids")
        self.assertGreater(len(self.names), 0)
        owners = Counter(hs.owner(t, self.names) for t in self.tests)
        self.assertNotIn(None, owners, "a hostile test names no known check")
        self.assertEqual(set(self.names), set(owners) - {hs.HARNESS})
        self.assertGreater(owners[hs.HARNESS], 0)

    def test_union_of_shards_is_the_full_list(self) -> None:
        full = set(self.ids)
        for count in COUNTS:
            with self.subTest(shards=count):
                union: set[str] = set()
                for index in range(1, count + 1):
                    union |= set(self.shard_ids(index, count))
                self.assertEqual(full, union)

    def test_shards_do_not_overlap_except_the_harness(self) -> None:
        harness = {t.id() for t in self.tests if hs.owner(t, self.names) == hs.HARNESS}
        for count in COUNTS:
            with self.subTest(shards=count):
                seen: Counter[str] = Counter()
                for index in range(1, count + 1):
                    seen.update(self.shard_ids(index, count))
                for test_id, times in seen.items():
                    self.assertEqual(count if test_id in harness else 1, times, test_id)

    def test_sum_of_shards_is_full_plus_repeated_harness(self) -> None:
        harness = sum(1 for t in self.tests if hs.owner(t, self.names) == hs.HARNESS)
        for count in COUNTS:
            with self.subTest(shards=count):
                total = sum(len(self.shard_ids(i, count)) for i in range(1, count + 1))
                self.assertEqual(len(self.tests) + (count - 1) * harness, total)

    def test_every_shard_has_the_harness_tests(self) -> None:
        harness = {t.id() for t in self.tests if hs.owner(t, self.names) == hs.HARNESS}
        for count in COUNTS:
            for index in range(1, count + 1):
                with self.subTest(shard=f"{index}/{count}"):
                    self.assertLessEqual(harness, set(self.shard_ids(index, count)))

    def test_all_tests_of_one_check_are_in_one_shard(self) -> None:
        for count in COUNTS:
            with self.subTest(shards=count):
                where: dict[str, set[int]] = {}
                for index in range(1, count + 1):
                    for test in hs.select(self.tests, (index, count), self.names):
                        who = hs.owner(test, self.names)
                        if who != hs.HARNESS:
                            where.setdefault(str(who), set()).add(index)
                for who, shards in where.items():
                    self.assertEqual(1, len(shards), who)

    def test_no_shard_is_empty(self) -> None:
        for count in COUNTS:
            if count > len(self.names):
                continue
            for index in range(1, count + 1):
                with self.subTest(shard=f"{index}/{count}"):
                    self.assertGreater(len(self.shard_ids(index, count)), 0)

    def test_shards_are_balanced_within_one_check(self) -> None:
        per_check = Counter(
            hs.owner(t, self.names) for t in self.tests if hs.owner(t, self.names) != hs.HARNESS
        )
        biggest = max(per_check.values())
        for count in COUNTS:
            sizes = [
                len(self.shard_ids(i, count))
                - sum(1 for t in self.tests if hs.owner(t, self.names) == hs.HARNESS)
                for i in range(1, count + 1)
            ]
            with self.subTest(shards=count):
                self.assertLessEqual(max(sizes) - min(sizes), biggest)


class Stability(ShardCase):
    """The assignment is deterministic, and a new check lands in one shard."""

    def test_the_assignment_is_the_same_every_time(self) -> None:
        again = hs.all_tests()
        for count in (4, 8):
            for index in range(1, count + 1):
                first = self.shard_ids(index, count)
                second = [t.id() for t in hs.select(again, (index, count), hs.check_names())]
                self.assertEqual(first, second)

    def test_the_assignment_does_not_depend_on_python_hash_seed(self) -> None:
        outputs = []
        for seed in ("0", "1", "12345"):
            env = dict(os.environ, PYTHONHASHSEED=seed, PYTHONDONTWRITEBYTECODE="1")
            done = subprocess.run(
                [sys.executable, str(TOOLS / "hostile_shards.py"), "--collect", "--shard", "3/8"],
                capture_output=True,
                text=True,
                env=env,
                timeout=120,
                check=True,
            )
            outputs.append(done.stdout)
        self.assertEqual(1, len(set(outputs)))
        self.assertEqual(self.shard_ids(3, 8), outputs[0].split())

    def test_a_new_check_lands_in_exactly_one_shard(self) -> None:
        for new in ("check_aaa_new", "check_mmm_new", "check_zzz_new"):
            names = sorted([*self.names, new])
            for count in (4, 8):
                with self.subTest(check=new, shards=count):
                    where = [
                        i for i in range(1, count + 1) if hs.shard_of_check(new, names, count) == i
                    ]
                    self.assertEqual(1, len(where))
                    covered = Counter(hs.shard_of_check(n, names, count) for n in names)
                    self.assertEqual(
                        set(range(1, count + 1)) if count <= len(names) else set(covered),
                        set(covered),
                    )
                    self.assertEqual(len(names), sum(covered.values()))

    def test_a_test_without_a_known_check_is_not_dropped(self) -> None:
        class Odd(unittest.TestCase):
            def test_something_else(self) -> None:
                pass

        odd = Odd("test_something_else")
        self.assertIsNone(hs.owner(odd, self.names))
        for count in COUNTS:
            with self.subTest(shards=count):
                where = hs.shards_of(odd, self.names, count)
                self.assertEqual(1, len(where))
                self.assertIn(where[0], range(1, count + 1))
                picked = [
                    i
                    for i in range(1, count + 1)
                    if odd in hs.select([odd], (i, count), self.names)
                ]
                self.assertEqual(list(where), picked)


class Selection(ShardCase):
    """Without a shard everything runs; a wrong shard is refused with exit code 2."""

    def test_without_a_shard_every_test_is_selected(self) -> None:
        self.assertEqual(self.ids, [t.id() for t in hs.select(self.tests, None, self.names)])

    def test_parse_accepts_good_shards(self) -> None:
        for text, want in (("1/1", (1, 1)), ("3/8", (3, 8)), (" 2/4 ", (2, 4)), ("8/8", (8, 8))):
            with self.subTest(text=text):
                self.assertEqual(want, hs.parse_shard(text))

    def test_parse_refuses_bad_shards(self) -> None:
        bad = ("0/8", "9/8", "1/0", "a/8", "3", "3/", "/8", "3/8/1", "-1/8", "1/-8", "1/257")
        for text in bad:
            with self.subTest(text=text), self.assertRaises(hs.ShardError):
                hs.parse_shard(text)

    def run_runner(self, *args: str, env_shard: str | None = None) -> subprocess.CompletedProcess:
        env = {k: v for k, v in os.environ.items() if k != hs.ENV}
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        if env_shard is not None:
            env[hs.ENV] = env_shard
        return subprocess.run(
            [sys.executable, str(TOOLS / "hostile_shards.py"), *args],
            capture_output=True,
            text=True,
            env=env,
            timeout=120,
        )

    def test_collect_without_a_shard_lists_every_test(self) -> None:
        done = self.run_runner("--collect")
        self.assertEqual(0, done.returncode, done.stderr)
        self.assertEqual(self.ids, done.stdout.split())
        done = self.run_runner("--collect", env_shard="")
        self.assertEqual(self.ids, done.stdout.split())

    def test_collect_with_the_environment_lists_the_shard(self) -> None:
        for count in (4, 8):
            for index in range(1, count + 1):
                with self.subTest(shard=f"{index}/{count}"):
                    done = self.run_runner("--collect", env_shard=f"{index}/{count}")
                    self.assertEqual(0, done.returncode, done.stderr)
                    self.assertEqual(self.shard_ids(index, count), done.stdout.split())

    def test_the_option_wins_over_the_environment(self) -> None:
        done = self.run_runner("--collect", "--shard", "2/4", env_shard="3/8")
        self.assertEqual(self.shard_ids(2, 4), done.stdout.split())

    def test_a_wrong_shard_exits_2(self) -> None:
        for text in ("0/8", "9/8", "x", "3", "1/0"):
            with self.subTest(text=text):
                done = self.run_runner("--collect", env_shard=text)
                self.assertEqual(2, done.returncode)
                self.assertIn("hostile_shards:", done.stderr)
                self.assertEqual("", done.stdout)

    def test_list_shows_every_check_once(self) -> None:
        done = self.run_runner("--list", "--shards", "8")
        self.assertEqual(0, done.returncode, done.stderr)
        lines = done.stdout.splitlines()
        self.assertEqual(8, len(lines))
        listed = [
            n for line in lines for n in line.split(": ", 1)[1].split() if n.startswith("check_")
        ]
        self.assertEqual(self.names, sorted(listed))
        self.assertEqual(2, self.run_runner("--list").returncode)


if __name__ == "__main__":
    unittest.main()
