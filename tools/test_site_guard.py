#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/site_guard.py: when the site moves, when it returns, when it stops.

Run: python3 tools/test_site_guard.py
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import site_guard as sg  # after sys.path.insert above

LIM = dict(sg.DEFAULTS)
T0 = 1_800_000_000.0


class Rules(unittest.TestCase):
    def step(self, state, main_ok, spare_ok, now):
        want, note = sg.decide(state, main_ok, spare_ok, now, LIM)
        if want:
            sg.apply_move(state, want, now)
        return want, note

    def test_one_failure_is_not_enough_but_a_run_of_them_moves_the_site(self):
        st = sg.new_state()
        for i in range(LIM["FAILS"] - 1):
            self.assertEqual(self.step(st, False, True, T0 + 60 * i)[0], None)
        self.assertEqual(self.step(st, False, True, T0 + 600)[0], sg.SPARE)
        self.assertEqual(st["active"], sg.SPARE)

    def test_a_blip_resets_the_count(self):
        st = sg.new_state()
        for i in range(LIM["FAILS"] - 1):
            self.step(st, False, True, T0 + i)
        self.step(st, True, True, T0 + 100)
        for i in range(LIM["FAILS"] - 1):
            self.assertIsNone(self.step(st, False, True, T0 + 200 + i)[0])

    def test_nowhere_better_to_go_when_both_fail(self):
        st = sg.new_state()
        notes = []
        for i in range(LIM["FAILS"] + 5):
            want, note = self.step(st, False, False, T0 + 60 * i)
            self.assertIsNone(want)
            if note:
                notes.append(note)
        self.assertEqual(len(notes), 1)  # told once, not every minute
        self.assertEqual(st["active"], sg.MAIN)

    def moved(self):
        st = sg.new_state()
        for i in range(LIM["FAILS"]):
            self.step(st, False, True, T0 + 60 * i)
        self.assertEqual(st["active"], sg.SPARE)
        return st, st["moved_at"]

    def test_it_returns_only_after_a_long_calm_and_the_dwell(self):
        st, t = self.moved()
        # main is fine again, but not for long enough
        for i in range(LIM["RETURN_OKS"] - 1):
            self.assertIsNone(self.step(st, True, True, t + 60 * (i + 1))[0])
        # enough fine runs but the dwell time has not passed: stay
        self.assertIsNone(self.step(st, True, True, t + 60 * LIM["RETURN_OKS"])[0])
        # after the dwell: back
        want = self.step(st, True, True, t + LIM["MIN_DWELL"] * 60 + 60)[0]
        self.assertEqual(want, sg.MAIN)
        self.assertEqual(st["active"], sg.MAIN)

    def test_a_flapping_main_host_never_gets_the_site_back(self):
        st, t = self.moved()
        for i in range(200):
            self.step(st, i % 5 != 0, True, t + 60 * (i + 1))  # fine four runs of five
        self.assertEqual(st["active"], sg.SPARE)

    def test_a_manual_move_is_left_alone(self):
        st = sg.new_state()
        st["active"] = sg.SPARE  # moved by hand (by_guard stays False)
        for i in range(LIM["RETURN_OKS"] + 100):
            self.assertIsNone(self.step(st, True, True, T0 + 60 * i)[0])
        self.assertEqual(st["active"], sg.SPARE)

    def test_moves_per_day_are_capped_and_then_it_stops_for_good(self):
        st = sg.new_state()
        now = T0
        moves = 0
        for _ in range(60):
            for _ in range(LIM["FAILS"]):
                now += 60
                if self.step(st, False, True, now)[0]:
                    moves += 1
            now += LIM["MIN_DWELL"] * 60
            for _ in range(LIM["RETURN_OKS"]):
                now += 1
                if self.step(st, True, True, now)[0]:
                    moves += 1
            if st["frozen"]:
                break
        self.assertTrue(st["frozen"])
        self.assertLessEqual(moves, LIM["MAX_MOVES"])
        # frozen means frozen
        for i in range(10):
            self.assertIsNone(self.step(st, False, True, now + 10_000 + i)[0])


class Run(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.state, self.hold = self.dir / "s.json", self.dir / "pause"
        self.moves, self.told = [], []

    def tearDown(self):
        self.tmp.cleanup()

    def go(self, main_ok, spare_ok, now, detect=lambda z: sg.MAIN, mover=None):
        return sg.run(
            {},
            self.state,
            self.hold,
            zone=None,
            probe=lambda z: (main_ok, spare_ok),
            mover=mover or (lambda z, h: self.moves.append(h) or 1),
            teller=lambda c, ok, m: self.told.append((ok, m)),
            now=now,
            detect=detect,
        )

    def test_the_state_survives_between_runs_and_the_move_is_told_once(self):
        for i in range(sg.DEFAULTS["FAILS"] + 3):
            self.go(False, True, T0 + 60 * i)
        self.assertEqual(self.moves, [sg.SPARE])
        self.assertEqual(len(self.told), 1)

    def test_a_pause_stops_moves(self):
        self.hold.touch()
        for i in range(sg.DEFAULTS["FAILS"] + 3):
            self.go(False, True, T0 + 60 * i)
        self.assertEqual(self.moves, [])
        self.hold.unlink()
        self.go(False, True, T0 + 1000)
        self.assertEqual(self.moves, [sg.SPARE])  # the count went on during the pause

    def test_a_failed_move_is_retried_and_not_recorded(self):
        def boom(z, h):
            raise RuntimeError("API down")

        for i in range(sg.DEFAULTS["FAILS"]):
            self.go(False, True, T0 + 60 * i, mover=boom)
        self.assertEqual(sg.load_state(self.state)["active"], sg.MAIN)
        self.go(False, True, T0 + 1000)
        self.assertEqual(self.moves, [sg.SPARE])

    def test_the_first_run_reads_where_the_site_is(self):
        # someone already moved the site by hand: a calm main host must not drag it back
        for i in range(sg.DEFAULTS["RETURN_OKS"] + 5):
            self.go(True, True, T0 + 60 * i, detect=lambda z: sg.SPARE)
        self.assertEqual(self.moves, [])
        self.assertEqual(sg.load_state(self.state)["active"], sg.SPARE)

    def test_a_manual_return_to_the_main_host_is_noticed(self):
        self.go(True, True, T0, detect=lambda z: sg.SPARE)
        self.assertEqual(sg.load_state(self.state)["active"], sg.SPARE)
        # Denys moves the site back by hand; within ten minutes the script reads DNS again
        self.go(True, True, T0 + 700, detect=lambda z: sg.MAIN)
        self.assertEqual(sg.load_state(self.state)["active"], sg.MAIN)
        # and the main host failing now moves it, which a stale "spare" belief would miss
        for i in range(sg.DEFAULTS["FAILS"]):
            self.go(False, True, T0 + 800 + 60 * i, detect=lambda z: sg.MAIN)
        self.assertEqual(self.moves, [sg.SPARE])


if __name__ == "__main__":
    unittest.main()
