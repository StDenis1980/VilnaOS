#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests of tools/alpha_gonogo.py on small made-up criteria and states.

Every name, note and date here is made up. Run: python3 tools/test_alpha_gonogo.py
(or python3 -m pytest tools/test_alpha_gonogo.py).
"""

from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import alpha_gonogo as ag

TODAY = dt.date(2027, 11, 20)

SMALL = """\
version = 1

[[criterion]]
id = "boots"
title = "It boots"
owner = "installer"
check = "manual"
how = "Boot it"
threshold = "It shows the desktop"
threshold_source = "docs/boot.md"
issue = "#505"
sources = ["docs/boot.md"]

[[criterion]]
id = "guide"
title = "A guide exists"
owner = "docs"
check = "auto"
how = "Read it"
threshold = "set by Denys"
threshold_source = ""
issue = "#505"
sources = ["docs/guide.md"]
"""

LANGS = (
    "uk", "en", "es", "pl", "de", "fr", "it", "ro",
    "cs", "lt", "ca", "ca@valencia", "gl", "eu", "pt",
)  # fmt: skip
# Made-up notes a tester might type, one per language, each with something hostile in it.
NOTES = {
    "uk": "Оксана Вигаданенко: усе гаразд | <script>",
    "en": "Fine on the made-up laptop\u202eevil",
    "es": "Lucía Inventada: arranca bien \u0000 nul",
    "pl": "Zażółć gęślą jaźń \u0060rm -rf\u0060",
    "de": "Größe passt \\ backslash",
    "fr": "Élodie Fictive : ça marche\nnouvelle ligne",
    "it": "Città finta: funziona \u200b",
    "ro": "Ștefănia Imaginară: merge \u2028",
    "cs": "Příliš žluťoučký kůň | sloupec",
    "lt": "Ąžuolas Išgalvotas: veikia <b>",
    "ca": "Núria Inventada: funciona \u001b[31m",
    "ca@valencia": "Vicenta Inventada: funciona \u00ad",
    "gl": "Xoán Inventado: vai ben \ufeff",
    "eu": "Miren Asmatua: ondo dabil \u061c",
    "pt": "João Inventado: funciona \udcff",
}


def criteria(text: str = SMALL) -> list[ag.Criterion]:
    crits, problems = ag.parse_criteria(text)
    assert not problems, problems
    return crits


def run_main(*args: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = ag.main(list(args))
    return code, out.getvalue(), err.getvalue()


def status(report: ag.Report, cid: str) -> ag.Result:
    return next(r for r in report.results if r.criterion.id == cid)


class States(unittest.TestCase):
    def test_every_criterion_without_state_is_unknown_and_blocks(self):
        report = ag.judge(criteria(), {}, TODAY)
        self.assertFalse(report.go)
        for r in report.results:
            self.assertEqual(r.status, "unknown")
            self.assertEqual(r.group, ag.NOT_CHECKED)
            self.assertEqual(r.why, "no state")

    def test_every_real_criterion_without_state_is_unknown_and_blocks(self):
        code, out, err = run_main("--today", "2027-11-20")
        self.assertEqual(code, 1)
        crits, _problems = ag.parse_criteria((ag.ROOT / ag.CRITERIA).read_text(encoding="utf-8"))
        self.assertIn(f"NO-GO: 0 block, {len(crits)} not checked, 0 ready", out)
        self.assertIn("NO-GO", err)

    def test_all_pass_is_go(self):
        state = {c: {"status": "pass", "date": "2027-11-01"} for c in ("boots", "guide")}
        report = ag.judge(criteria(), state, TODAY)
        self.assertTrue(report.go)
        self.assertIn("GO: every criterion passed", ag.render_markdown(report))

    def test_fail_blocks_and_unknown_does_not_count(self):
        state = {
            "boots": {"status": "fail", "date": "2027-11-01", "note": "black screen"},
            "guide": {"status": "unknown"},
        }
        report = ag.judge(criteria(), state, TODAY)
        self.assertFalse(report.go)
        self.assertEqual(status(report, "boots").group, ag.BLOCKS)
        self.assertEqual(status(report, "guide").group, ag.NOT_CHECKED)
        self.assertEqual(report.problems, [])

    def test_one_missing_criterion_blocks_the_rest(self):
        report = ag.judge(criteria(), {"boots": {"status": "pass", "date": "2027-11-01"}}, TODAY)
        self.assertFalse(report.go)
        self.assertEqual(status(report, "guide").group, ag.NOT_CHECKED)

    def test_broken_entries_become_unknown_with_an_error(self):
        broken = [
            "pass",
            {"status": "pass"},
            {"status": "pass", "date": "20.11.2027"},
            {"status": "pass", "date": "2027-02-30"},
            {"status": "done", "date": "2027-11-01"},
            {"status": "fail", "date": 20271101},
            {"status": "pass", "date": "2027-11-01", "note": 5},
            {"status": "pass", "date": "2027-11-01", "approved_by": "user"},
            None,
        ]
        for entry in broken:
            with self.subTest(entry=entry):
                report = ag.judge(criteria(), {"boots": entry, "guide": entry}, TODAY)
                self.assertFalse(report.go)
                if entry is None:  # null is the same as no entry
                    self.assertEqual(report.problems, [])
                    continue
                self.assertEqual(status(report, "boots").status, "unknown")
                self.assertEqual(len([p for p in report.problems if not p.warning]), 2)

    def test_a_date_in_the_future_is_not_counted(self):
        state = {c: {"status": "pass", "date": "2027-11-21"} for c in ("boots", "guide")}
        report = ag.judge(criteria(), state, TODAY)
        self.assertFalse(report.go)
        self.assertTrue(all(p.warning for p in report.problems))
        self.assertEqual(status(report, "boots").group, ag.NOT_CHECKED)
        same_day = {c: {"status": "pass", "date": "2027-11-20"} for c in ("boots", "guide")}
        self.assertTrue(ag.judge(criteria(), same_day, TODAY).go)

    def test_an_unknown_id_is_a_warning(self):
        state = {c: {"status": "pass", "date": "2027-11-01"} for c in ("boots", "guide", "x")}
        report = ag.judge(criteria(), state, TODAY)
        self.assertTrue(report.go)
        self.assertEqual([p.warning for p in report.problems], [True])


class Criteria(unittest.TestCase):
    def test_broken_criteria(self):
        cases = {
            "version": SMALL.replace("version = 1", "version = 2"),
            "unknown top key": "shell = 'rm'\n" + SMALL,
            "unknown criterion key": SMALL.replace(
                'issue = "#505"', 'issue = "#505"\nrun = "x"', 1
            ),
            "check": SMALL.replace('check = "manual"', 'check = "sometimes"'),
            "owner": SMALL.replace('owner = "docs"', 'owner = "Oksana"'),
            "issue": SMALL.replace('issue = "#505"', 'issue = "505"', 1),
            "id": SMALL.replace('id = "boots"', 'id = "Boots Now"'),
            "duplicate": SMALL.replace('id = "guide"', 'id = "boots"'),
            "invented threshold": SMALL.replace('threshold = "set by Denys"', 'threshold = "90 %"'),
            "source outside": SMALL.replace('["docs/guide.md"]', '["../secret.md"]'),
            "threshold source": SMALL.replace(
                'threshold_source = "docs/boot.md"', 'threshold_source = "docs/other.md"'
            ),
            "empty": SMALL.replace('how = "Boot it"', 'how = " "'),
            "type": SMALL.replace('sources = ["docs/guide.md"]', 'sources = "docs/guide.md"'),
            "none": "version = 1\n",
        }
        for name, text in cases.items():
            with self.subTest(name):
                _crits, problems = ag.parse_criteria(text)
                self.assertTrue(problems)
        with self.assertRaises(ag.InputError):
            ag.parse_criteria("[[criterion]\n")

    def test_missing_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs").mkdir()
            (root / "docs" / "boot.md").write_text("x\n", encoding="utf-8")
            (root / "docs" / "guide.md").symlink_to("/etc/hostname")
            problems = ag.missing_sources(criteria(), root)
        self.assertEqual([p.where for p in problems], ["guide"])

    def test_broken_criteria_file_is_exit_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "c.toml"
            bad.write_text(SMALL.replace('check = "auto"', 'check = "x"'), encoding="utf-8")
            self.assertEqual(run_main("--criteria", str(bad))[0], 2)
            code, _out, err = run_main("--validate", "--criteria", str(bad))
            self.assertEqual(code, 1)
            self.assertIn("check must be auto or manual", err)


class RealCriteria(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.text = (ag.ROOT / ag.CRITERIA).read_text(encoding="utf-8")
        cls.crits, cls.problems = ag.parse_criteria(cls.text)

    def test_valid(self):
        self.assertEqual(self.problems, [])
        self.assertEqual(ag.missing_sources(self.crits, ag.ROOT), [])
        code, _out, err = run_main("--validate")
        self.assertEqual(code, 0, err)

    def test_the_eight_criteria_of_the_issue(self):
        ids = [c.id for c in self.crits]
        self.assertEqual(
            ids,
            [
                "installer-hardware",
                "update-rollback",
                "secure-boot",
                "tpm-recovery",
                "gloxi-8gb",
                "crash-channel",
                "tester-guide",
                "limits-page",
            ],
        )
        self.assertTrue(all(c.issue == "#505" for c in self.crits))

    def test_no_invented_thresholds(self):
        for c in self.crits:
            with self.subTest(c.id):
                if not c.threshold_source:
                    self.assertEqual(c.threshold, ag.NO_THRESHOLD)
                else:
                    self.assertIn(c.threshold_source, c.sources)

    def test_plain_toml(self):
        self.assertEqual(tomllib.loads(self.text)["version"], 1)


class Languages(unittest.TestCase):
    def test_notes_in_fifteen_languages_are_escaped(self):
        self.assertEqual(len(LANGS), 15)
        self.assertEqual(set(NOTES), set(LANGS))
        crits = []
        for i, lang in enumerate(LANGS):
            text = SMALL.split("[[criterion]]")[1].replace('"boots"', f'"c{i:02d}"')
            crits += criteria("version = 1\n[[criterion]]" + text)
        state = {
            f"c{i:02d}": {"status": "pass", "date": "2027-11-01", "note": NOTES[lang]}
            for i, lang in enumerate(LANGS)
        }
        report = ag.judge(crits, state, TODAY)
        self.assertTrue(report.go)
        md = ag.render_markdown(report)
        for bad in (
            "\u202e",
            "\u0000",
            "\u200b",
            "\u2028",
            "\u001b",
            "\u00ad",
            "\ufeff",
            "<script>",
        ):
            self.assertNotIn(bad, md)
        table = [line for line in md.splitlines() if line.startswith("| c")]
        self.assertEqual(len(table), 15)
        for line in table:
            self.assertEqual(line.count(" | "), 8, line)  # nine cells, no extra column
        self.assertIn("Оксана Вигаданенко", md)
        self.assertIn("João Inventado", md)
        data = json.loads(ag.render_json(report))
        self.assertEqual(data["verdict"], "go")
        self.assertEqual(len(data["criteria"]), 15)
        self.assertNotIn("\u202e", json.dumps(data, ensure_ascii=False))

    def test_dates_and_names_do_not_depend_on_the_language(self):
        for lang in LANGS:
            with self.subTest(lang):
                state = {"boots": {"status": "fail", "date": "2027-03-04", "note": NOTES[lang]}}
                report = ag.judge(criteria(), state, TODAY)
                self.assertEqual(status(report, "boots").date, "2027-03-04")
                self.assertEqual(status(report, "boots").group, ag.BLOCKS)


class Hostile(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.crit = self.dir / "c.toml"
        self.crit.write_text(SMALL, encoding="utf-8")

    def state(self, data: bytes | str) -> str:
        path = self.dir / "state.json"
        path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
        return str(path)

    def main(self, *args: str) -> tuple[int, str, str]:
        return run_main("--criteria", str(self.crit), "--today", "2027-11-20", *args)

    def test_unreadable_states_are_exit_2(self):
        cases = [
            b"\xff\xfe{\x00}",
            b"[1, 2]",
            b'{"boots": {"status": "pass", "date": "2027-11-01"}, "boots": {}}',
            b'{"boots": NaN}',
            b"{" * 100000,
            b"not json",
            b'{"x": "' + b"a" * (ag.MAX_BYTES + 1) + b'"}',
        ]
        for data in cases:
            with self.subTest(data=data[:30]):
                code, out, _err = self.main("--state", self.state(data))
                self.assertEqual(code, 2)
                self.assertEqual(out, "")
        self.assertEqual(self.main("--state", str(self.dir))[0], 2)
        self.assertEqual(self.main("--state", str(self.dir / "missing.json"))[0], 2)

    def test_a_state_link_to_a_device_is_refused(self):
        link = self.dir / "zero.json"
        link.symlink_to("/dev/zero")
        self.assertEqual(self.main("--state", str(link))[0], 2)

    def test_state_text_is_never_run(self):
        note = "$(touch PWNED); \u0060touch PWNED\u0060; {__import__('os').system('x')}"
        state = {"boots": {"status": "pass", "date": "2027-11-01", "note": note}}
        code, out, _err = self.main("--state", self.state(json.dumps(state)))
        self.assertEqual(code, 1)
        self.assertFalse((self.dir / "PWNED").exists())
        self.assertIn("\\\u0060touch PWNED\\\u0060", out)  # shown escaped, as text

    def test_wrong_calls(self):
        for args in (
            ["--format", "html"],
            ["--today", "tomorrow"],
            ["--today", "2027-13-01"],
            ["-x"],
        ):
            with self.subTest(args=args):
                self.assertEqual(self.main(*args)[0], 2)
        self.assertEqual(run_main("--help")[0], 0)

    def test_json_and_output_file(self):
        state = {c: {"status": "pass", "date": "2027-11-01"} for c in ("boots", "guide")}
        out_file = self.dir / "report.json"
        code, out, err = self.main(
            "--state", self.state(json.dumps(state)), "--format", "json", "--output", str(out_file)
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(out, "")
        data = json.loads(out_file.read_text(encoding="utf-8"))
        self.assertEqual(data["verdict"], "go")
        self.assertEqual(data["counts"], {"blocks": 0, "not-checked": 0, "ready": 2})
        self.assertEqual(self.main("--output", str(self.dir / "no" / "dir.md"))[0], 2)


if __name__ == "__main__":
    unittest.main()
