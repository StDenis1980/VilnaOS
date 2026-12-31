#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Metered connections and the automatic update (tools/metered_update.py, #873, #881)."""

import importlib.machinery
import importlib.util
import itertools
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
INSTALLED = ROOT / "obs/packages/vilna-branding"
NOT_METERED = INSTALLED / "vilna-not-metered"
NOTICE_LOADER = importlib.machinery.SourceFileLoader(
    "vilna_update_notice_d352", str(INSTALLED / "vilna-update-notice")
)
notice = importlib.util.module_from_spec(
    importlib.util.spec_from_loader(NOTICE_LOADER.name, NOTICE_LOADER)
)
NOTICE_LOADER.exec_module(notice)
TOOL = ROOT / "tools/metered_update.py"
FIXTURES = ROOT / "tools/fixtures/metered_update"
SPEC = importlib.util.spec_from_file_location("metered_update", TOOL)

metered = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = metered
SPEC.loader.exec_module(metered)

DAY = metered.DAY
NOW = 1798000000

# fixture -> (exit code, connection, defer, notify)
EXPECTED = {
    "yes.json": (1, "yes", True, False),
    "guess_yes_waiting_3_days.json": (1, "guess-yes", True, False),
    "guess_yes_waiting_14_days.json": (1, "guess-yes", True, True),
    "yes_said_2_days_ago.json": (1, "yes", True, False),
    "yes_said_7_days_ago.json": (1, "yes", True, True),
    "no.json": (0, "no", False, False),
    "guess_no.json": (0, "guess-no", False, False),
    "unknown_waiting_20_days.json": (0, "unknown", False, False),
    "no_answer.json": (0, "unknown", False, False),
    "malformed_answer.json": (0, "unknown", False, False),
    "malformed_mark.json": (1, "yes", True, False),
    "clock_back_after_notice.json": (1, "yes", True, True),
    "clock_back_before_mark.json": (1, "yes", True, False),
}


def run(*args: str, enabled: bool = True, lang: str = "en") -> subprocess.CompletedProcess:
    environment = dict(os.environ, LANG=f"{lang}.UTF-8", LC_ALL=f"{lang}.UTF-8")
    environment.pop("VILNA_METERED_UPDATE", None)
    if enabled:
        environment["VILNA_METERED_UPDATE"] = "1"
    return subprocess.run(
        [sys.executable, str(TOOL), *args],
        env=environment,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def record(state="u 1", since=None, shown=None, now=NOW) -> dict:
    return {"metered": state, "deferred_since": since, "last_said": shown, "now": now}


class FixtureTest(unittest.TestCase):
    def test_every_fixture_has_an_expected_answer(self):
        names = sorted(p.name for p in FIXTURES.glob("*.json"))
        self.assertEqual(names, sorted(EXPECTED))

    def test_fixtures(self):
        for name, (code, connection, defer, notify) in EXPECTED.items():
            with self.subTest(fixture=name):
                done = run(str(FIXTURES / name), "--json")
                self.assertEqual(done.returncode, code, done.stderr)
                answer = json.loads(done.stdout)
                self.assertEqual(answer["connection"], connection)
                self.assertEqual(answer["defer"], defer)
                self.assertEqual(answer["notify"], notify)

    def test_the_module_is_loaded_from_this_tree(self):
        self.assertTrue(Path(metered.__file__).resolve().is_relative_to(ROOT))


class MeteredValueTest(unittest.TestCase):
    def test_busctl_answers(self):
        for value, name in (
            ("u 0", "unknown"),
            ("u 1", "yes"),
            ("u 2", "no"),
            ("u 3", "guess-yes"),
            ("u 4", "guess-no"),
            (3, "guess-yes"),
        ):
            self.assertEqual(metered.decide(record(value)).metered, name, value)

    def test_only_yes_and_guessed_yes_defer(self):
        for value in range(5):
            self.assertEqual(metered.decide(record(f"u {value}")).defer, value in (1, 3))

    def test_unreadable_answers_run_as_before(self):
        for value in (
            None,
            "",
            "u 5",
            "u -1",
            "s 1",
            "1",
            "yes",
            "u 1 extra",
            7,
            True,
            ["u 1"],
            {"v": 1},
            "u " + "1" * 100,
        ):
            with self.subTest(value=value):
                decision = metered.decide(record(value, since=NOW - 30 * DAY))
                self.assertFalse(decision.defer)
                self.assertFalse(decision.notify)
                self.assertEqual(decision.metered, "unknown")
                # Unknown keeps the wait, as vilna-not-metered keeps the mark.
                self.assertEqual(decision.deferred_since, NOW - 30 * DAY)

    def test_an_unmetered_run_clears_the_wait(self):
        for value in ("u 2", "u 4"):
            self.assertIsNone(metered.decide(record(value, since=NOW - 30 * DAY)).deferred_since)


class WaitTest(unittest.TestCase):
    def test_the_first_skip_starts_the_wait(self):
        self.assertEqual(metered.decide(record("u 3")).deferred_since, NOW)

    def test_the_notice_comes_after_14_days(self):
        self.assertEqual(metered.NOTICE_AFTER, 14 * DAY)
        self.assertFalse(metered.decide(record(since=NOW - 14 * DAY + 1)).notify)
        self.assertTrue(metered.decide(record(since=NOW - 14 * DAY)).notify)

    def test_the_notice_is_repeated_after_a_week_at_most(self):
        old = NOW - 30 * DAY
        self.assertFalse(metered.decide(record(since=old, shown=NOW - 7 * DAY + 1)).notify)
        self.assertTrue(metered.decide(record(since=old, shown=NOW - 7 * DAY)).notify)

    def test_no_notice_unless_metered_now(self):
        for value in ("u 0", "u 2", "u 4", None):
            self.assertFalse(metered.decide(record(value, since=NOW - 30 * DAY)).notify)

    def test_a_broken_mark_starts_the_wait_again(self):
        for since in ("yesterday", "", "nan", "inf", -5, 0, True, [1], "9" * 80):
            with self.subTest(since=since):
                decision = metered.decide(record(since=since))
                self.assertTrue(decision.defer)
                self.assertFalse(decision.notify)
                self.assertEqual(decision.deferred_since, NOW)

    def test_a_broken_last_notice_counts_as_never_shown(self):
        decision = metered.decide(record(since=NOW - 30 * DAY, shown="soon"))
        self.assertTrue(decision.notify)


class ClockTest(unittest.TestCase):
    def test_a_notice_shown_in_the_future_does_not_block_the_next_one(self):
        # As in vilna-update-notice.deferred_due: a notice recorded while the
        # clock was far ahead must not silence the person until that time.
        for ahead in (1, 2 * DAY, 365 * DAY):
            with self.subTest(ahead=ahead):
                decision = metered.decide(record(since=NOW - 30 * DAY, shown=NOW + ahead))
                self.assertTrue(decision.notify)
        # The wait itself must still be long enough.
        self.assertFalse(metered.decide(record(since=NOW - DAY, shown=NOW + 365 * DAY)).notify)

    def test_a_mark_from_the_future_does_not_count_as_a_long_wait(self):
        decision = metered.decide(record(since=NOW + 400 * DAY))
        self.assertFalse(decision.notify)
        self.assertEqual(decision.deferred_since, NOW + 400 * DAY)

    def test_a_huge_number_is_not_a_time(self):
        self.assertIsNone(metered.parse_time(10**400))

    def test_missing_now_is_an_input_error(self):
        for now in (None, "today", -1, 0, True):
            with self.subTest(now=now):
                bad = record()
                bad["now"] = now
                with self.assertRaises(metered.InputError):
                    metered.decide(bad)
        with self.assertRaises(metered.InputError):
            metered.decide(["u 1"])


class LanguageTest(unittest.TestCase):
    def test_three_languages_say_the_same_things(self):
        self.assertEqual(sorted(metered.TEXT), ["en", "es", "uk"])
        for texts in metered.TEXT.values():
            self.assertEqual(sorted(texts), sorted(metered.TEXT["en"]))
            self.assertTrue(all(text.strip() for text in texts.values()))

    def test_the_notice_in_uk_en_es(self):
        fixture = str(FIXTURES / "guess_yes_waiting_14_days.json")
        for lang, words in (
            ("uk", "Оновлення чекають"),
            ("en", "Updates are waiting"),
            ("es", "Hay actualizaciones pendientes"),
        ):
            done = run(fixture, "--lang", lang)
            self.assertEqual(done.returncode, 1)
            self.assertIn(words, done.stdout)
            self.assertIn("notify: yes", done.stdout)

    def test_the_locale_chooses_the_language(self):
        fixture = str(FIXTURES / "yes.json")
        self.assertIn("З’єднання лімітне", run(fixture, lang="uk").stdout)
        self.assertIn("uso medido", run(fixture, lang="es").stdout)
        self.assertIn("metered", run(fixture, lang="de").stdout)


class CommandLineTest(unittest.TestCase):
    def test_switched_off_by_default(self):
        done = run(str(FIXTURES / "yes.json"), enabled=False)
        self.assertEqual(done.returncode, 2)
        self.assertEqual(done.stdout, "")

    def test_bad_input_exits_2(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            cases = {
                "broken.json": b"{not json",
                "nan.json": b'{"metered": "u 1", "now": NaN}',
                "list.json": b"[1, 2]",
                "big.json": b" " * (metered.MAX_BYTES + 1),
                "deep.json": b"[" * 100000 + b"]" * 100000,
                "latin.json": b"\xff\xfe",
            }
            for name, data in cases.items():
                (folder / name).write_bytes(data)
            paths = [folder / name for name in cases] + [folder / "missing.json", folder]
            for path in paths:
                with self.subTest(path=path.name):
                    done = run(str(path))
                    self.assertEqual(done.returncode, 2, done.stderr)
                    self.assertNotIn("Traceback", done.stderr)
        self.assertEqual(run().returncode, 2)
        self.assertEqual(run(str(FIXTURES / "yes.json"), "--lang", "pl").returncode, 2)


class _BusError(Exception):
    message = "no answer"


def _file_text(value) -> str | None:
    """A fixture value as the contents of the file the installed scripts read."""
    return None if value is None else str(value)


class _FakeBus:
    """A system bus that answers the notifier with the number busctl printed."""

    def __init__(self, answer):
        self.answer = answer

    def call_sync(self, *args):
        # Independent of the new module: only the answers busctl really gives.
        known = {f"u {n}": n for n in range(5)}
        text = self.answer.rstrip("\n") if isinstance(self.answer, str) else None
        if text not in known:
            raise _BusError()
        return SimpleNamespace(unpack=lambda: (known[text],))


@unittest.skipUnless(os.name == "posix", "needs /bin/sh")
class ParityWithInstalledScriptsTest(unittest.TestCase):
    """The new module must give the answers of the scripts that ship in the system.

    The recorded check is modelled in two steps: vilna-not-metered runs, then
    vilna-update-notice decides whether to tell the person.
    """

    ANSWERS = ("u 0", "u 1", "u 2", "u 3", "u 4", None)
    MARKS = (
        None,
        "",
        str(NOW),
        str(NOW - 14 * DAY + 1),
        str(NOW - 14 * DAY),
        f"{NOW - 30 * DAY}\n",
        str(NOW + 1),
        str(NOW + 365 * DAY),
    )
    SHOWN = (
        None,
        str(NOW),
        str(NOW - DAY),
        str(NOW - 7 * DAY + 1),
        str(NOW - 7 * DAY),
        str(NOW + 1),
        str(NOW + 2 * DAY),
        str(NOW + 365 * DAY),
        "soon",
    )

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.mark = self.folder / "deferred"
        self.said = self.folder / "said"
        for name, body in (
            ("nm-online", "exit 1"),
            ("busctl", '[ -f "$D352_ANSWER" ] || exit 1\ncat "$D352_ANSWER"'),
            ("date", f"echo {NOW}"),
        ):
            fake = self.folder / name
            fake.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
            fake.chmod(0o755)

    @staticmethod
    def _put(path: Path, value) -> None:
        path.unlink(missing_ok=True)
        if value is not None:
            path.write_text(_file_text(value), encoding="ascii")

    def installed(self, data: dict) -> tuple[bool, str | None, bool]:
        """(defer, contents of the mark afterwards or None, notify) of the real scripts."""
        self._put(self.mark, data.get("deferred_since"))
        self._put(self.said, data.get("last_said"))
        answer = data.get("metered")
        self._put(self.folder / "answer", None if answer is None else f"{answer}\n")
        environment = dict(
            os.environ,
            PATH=f"{self.folder}{os.pathsep}{os.environ['PATH']}",
            VILNA_METERED_MARK=str(self.mark),
            D352_ANSWER=str(self.folder / "answer"),
        )
        # The fake clock is used for the fixtures; all of them use NOW.
        self.assertEqual(data["now"], NOW)
        done = subprocess.run(
            ["/bin/sh", str(NOT_METERED)],
            env=environment,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertIn(done.returncode, (0, 1), done.stderr)
        after = self.mark.read_text(encoding="ascii") if self.mark.exists() else None
        since = notice.stored_time(self.mark)
        shown = notice.stored_time(self.said)
        gio = SimpleNamespace(DBusCallFlags=SimpleNamespace(NONE=0))
        glib = SimpleNamespace(
            Error=_BusError, Variant=lambda *a: None, VariantType=lambda *a: None
        )
        notify = bool(
            since
            and notice.deferred_due(since, shown, data["now"])
            and notice.metered(_FakeBus(answer), gio, glib)
        )
        return done.returncode == 1, after, notify

    def assert_same(self, data: dict) -> None:
        defer, after, notify = self.installed(data)
        decision = metered.decide(data)
        self.assertEqual(decision.defer, defer)
        self.assertEqual(decision.notify, notify)
        # The real script leaves an empty file as it is when the connection is unknown;
        # the module reports no time for it.
        expected = float(after) if after else None
        self.assertEqual(decision.deferred_since, expected)

    def test_the_thresholds_are_the_same(self):
        self.assertEqual(metered.DAY, notice.DAY)
        self.assertEqual(metered.NOTICE_AFTER, notice.DEFERRED_AFTER)
        self.assertEqual(metered.NOTICE_REPEAT, notice.DEFERRED_REPEAT)

    def test_the_notice_has_the_same_words(self):
        for lang in metered.LANGUAGES:
            title, body = notice.DEFERRED[lang][:2]
            self.assertEqual(metered.TEXT[lang]["notice"], f"{title}. {body}", lang)

    def test_every_fixture_matches_the_installed_scripts(self):
        # malformed_mark.json is covered by the test of intended differences below.
        for path in sorted(FIXTURES.glob("*.json")):
            if path.name == "malformed_mark.json":
                continue
            with self.subTest(fixture=path.name):
                self.assert_same(json.loads(path.read_text(encoding="utf-8")))

    def test_all_metered_values_and_marks_match(self):
        for answer, mark in itertools.product(self.ANSWERS, self.MARKS):
            with self.subTest(answer=answer, mark=mark):
                self.assert_same(record(answer, since=mark))

    def test_unreadable_answers_match(self):
        for answer in (
            "",
            "u 5",
            "u -1",
            "s 1",
            "1",
            "yes",
            "u 1 extra",
            "u  1",
            " u 1",
            "u 1 ",
            "u\t1",
            "u 01",
        ):
            with self.subTest(answer=answer):
                self.assert_same(record(answer, since=NOW - 30 * DAY))

    def test_deferred_due_matches_including_a_future_notice(self):
        for mark, shown in itertools.product(self.MARKS, self.SHOWN):
            self._put(self.mark, mark)
            self._put(self.said, shown)
            since = notice.stored_time(self.mark)
            last = notice.stored_time(self.said)
            expected = bool(since and notice.deferred_due(since, last, NOW))
            for answer in ("u 1", "u 3"):
                with self.subTest(answer=answer, mark=mark, shown=shown):
                    decision = metered.decide(record(answer, since=mark, shown=shown))
                    self.assertEqual(decision.notify, expected)

    def test_recent_and_future_notices_match_end_to_end(self):
        for shown in self.SHOWN:
            with self.subTest(shown=shown):
                self.assert_same(record("u 3", since=NOW - 30 * DAY, shown=shown))

    def test_intended_difference_for_an_unreadable_mark(self):
        """Intentional difference: the installed script keeps any non-empty mark
        and only replaces a missing or empty one. The new module starts the wait
        again on a metered connection when the mark is not a positive time, and
        reports no readable time (None) when the connection is unknown.
        Both still agree on whether to defer."""
        # mark -> whether the installed notice is shown; the new module shows none.
        cases = {
            "yesterday": False,
            "0": False,
            "nan": False,
            "inf": False,
            "-5": True,
            "1e12": False,
        }
        for mark, installed_notify in cases.items():
            with self.subTest(mark=mark):
                data = record("u 1", since=mark)
                self.assertEqual(self.installed(data), (True, mark, installed_notify))
                decision = metered.decide(data)
                self.assertEqual(
                    (decision.defer, decision.deferred_since, decision.notify), (True, NOW, False)
                )

                data = record("u 0", since=mark)
                self.assertEqual(self.installed(data), (False, mark, False))
                decision = metered.decide(data)
                self.assertEqual(
                    (decision.defer, decision.deferred_since, decision.notify), (False, None, False)
                )

                self.assert_same(record("u 2", since=mark))

    def test_intended_difference_for_an_empty_mark_on_an_unknown_connection(self):
        """Intentional difference only in representation: the real script leaves
        the empty file, the module reports no time. The next metered run starts
        the wait in both."""
        data = record("u 0", since="")
        self.assertEqual(self.installed(data), (False, "", False))
        self.assertIsNone(metered.decide(data).deferred_since)

    def test_intended_difference_for_a_numeric_metered_value(self):
        """Intentional extra input: the module also accepts the NMMetered number
        itself (1), while the shell script only understands the text of busctl."""
        self.assertTrue(metered.decide(record(1)).defer)
        self.assertFalse(self.installed(record("1"))[0])


if __name__ == "__main__":
    unittest.main()
