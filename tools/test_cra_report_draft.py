#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests of tools/cra_report_draft.py (D282): drafts of the CRA Article 14 reports (early
warning, notification, final report) from the facts of one event, the deadlines taken from
tools/cra_clock.py, the marks for the lawyer, the output formats, the exit codes, the
switch that is off by default, safe writing of --output and a hostile corpus.

Every event is made up here, in a temporary folder. The clock is a fake one (--now).
Nothing uses the network or root, and nothing is submitted or sent.
"""

from __future__ import annotations

import contextlib
import datetime
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import cra_clock as cc  # noqa: E402
import cra_report_draft as rd  # noqa: E402

TOOL = HERE / "cra_report_draft.py"
UTC = datetime.UTC
BANNER = "LOCAL DRAFT ONLY - NOT SUBMITTED / NOTHING SENT"
MARK = "[LEGAL REVIEW REQUIRED]"

VULN = """version = 1
[event]
id = "example-vuln-1"
type = "actively_exploited_vulnerability"
aware = "2026-12-20T10:00:00Z"
fix_available = "2026-12-22T09:00:00Z"
[product]
name = "Example OS"
component = "example-part"
version = "1.0"
[details]
summary = "An example vulnerability is used."
cve = ["CVE-2026-0001"]
advisories = ["GHSA-xxxx-xxxx-xxxx"]
nature = "Example nature."
severity = "Example severity."
exploitation = "Example exploitation."
attacker = "Not known."
[impact]
member_states = ["ES", "PT"]
cross_border = "yes"
[suspicion]
malicious = true
unlawful = "unknown"
details = "Example suspicion."
[measures]
mitigation = "Example mitigation."
remediation_status = "Fix released."
user_actions = "Update."
update_details = "Example update."
[reporter]
contact = "Example contact placeholder"
[legal]
csirt = "Example CSIRT placeholder"
user_notification = "Example wording."
delay_justification = "None."
confidentiality = "None."
"""

INCIDENT = """version = 1
[event]
id = "example-incident-1"
type = "severe_incident"
aware = "2026-01-31T08:30:00+01:00"
notified = "2026-02-01T12:00:00Z"
[product]
name = "Example OS"
[details]
summary = "An example incident happened."
[impact]
member_states = ["ES"]
"""


def run(*args: str, env: dict[str, str] | None = None, stdin: bytes | None = None):
    e = dict(os.environ)
    e.pop("VILNA_CRA_REPORT_DRAFT", None)
    if env:
        e.update(env)
    return subprocess.run(
        [sys.executable, str(TOOL), *args],
        input=stdin,
        capture_output=True,
        env=e,
        timeout=60,
        check=False,
    )


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def facts(self, text: str | bytes, name: str = "facts.toml") -> str:
        path = self.dir / name
        if isinstance(text, str):
            path.write_text(text, encoding="utf-8")
        else:
            path.write_bytes(text)
        return str(path)

    def draft(self, text: str = VULN, *args: str, now: str = "2026-12-21T00:00:00Z"):
        return run("--enable", "--now", now, *args, self.facts(text))

    def draft_json(self, text: str = VULN, *args: str, now: str = "2026-12-21T00:00:00Z"):
        r = self.draft(text, "--format", "json", *args, now=now)
        return r, json.loads(r.stdout)


def clock_steps(kind: str, aware: str, now: str, fix: str | None = None,
                notified: str | None = None) -> dict[str, dict]:  # fmt: skip
    args = ["deadlines", "--kind", kind, "--aware", aware, "--now", now, "--json"]
    if fix:
        args += ["--fix", fix]
    if notified:
        args += ["--notified", notified]
    e = dict(os.environ)
    e["VILNA_CRA_CLOCK"] = "1"
    r = subprocess.run(
        [sys.executable, str(HERE / "cra_clock.py"), *args],
        capture_output=True, env=e, timeout=60, check=False,
    )  # fmt: skip
    doc = json.loads(r.stdout)
    return {s["step"]: s for s in doc["events"][0]["steps"]}


class SwitchAndUsage(Base):
    def test_off_by_default(self) -> None:
        r = run(self.facts(VULN))
        self.assertEqual(r.returncode, 2)
        self.assertIn(b"switched off", r.stderr)

    def test_env_flag_on(self) -> None:
        r = run(self.facts(VULN), env={"VILNA_CRA_REPORT_DRAFT": "1"})
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_env_flag_other_values_off(self) -> None:
        for value in ("0", "", "off", "no"):
            r = run(self.facts(VULN), env={"VILNA_CRA_REPORT_DRAFT": value})
            self.assertEqual(r.returncode, 2, value)

    def test_enable_option(self) -> None:
        r = run("--enable", self.facts(VULN))
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_help_works_when_off(self) -> None:
        r = run("--help")
        self.assertEqual(r.returncode, 0)
        self.assertIn(b"LOCAL DRAFT ONLY", r.stdout)

    def test_no_facts_file(self) -> None:
        r = run("--enable")
        self.assertEqual(r.returncode, 2)

    def test_unknown_option(self) -> None:
        self.assertEqual(run("--enable", "--bogus", self.facts(VULN)).returncode, 2)

    def test_bad_stage_or_format(self) -> None:
        f = self.facts(VULN)
        self.assertEqual(run("--enable", "--stage", "later", f).returncode, 2)
        self.assertEqual(run("--enable", "--format", "html", f).returncode, 2)

    def test_bad_now(self) -> None:
        r = run("--enable", "--now", "yesterday", self.facts(VULN))
        self.assertEqual(r.returncode, 2)

    def test_missing_facts_file(self) -> None:
        r = run("--enable", str(self.dir / "nope.toml"))
        self.assertEqual(r.returncode, 2)


class StagesAndFormats(Base):
    def test_banner_top_and_bottom(self) -> None:
        for fmt in ("markdown", "text"):
            out = self.draft(VULN, "--format", fmt).stdout.decode()
            lines = [line for line in out.splitlines() if line.strip()]
            self.assertIn(BANNER, lines[0], fmt)
            self.assertIn(BANNER, lines[-1], fmt)

    def test_json_says_nothing_sent(self) -> None:
        _, doc = self.draft_json()
        self.assertTrue(doc["draft_only"])
        self.assertFalse(doc["submitted"])
        self.assertFalse(doc["sent"])
        self.assertEqual(doc["notice"], BANNER)
        self.assertFalse(doc["legal_advice"])

    def test_stage_early(self) -> None:
        _, doc = self.draft_json(VULN, "--stage", "early")
        self.assertEqual([s["step"] for s in doc["sections"]], ["early_warning"])
        self.assertEqual([d["step"] for d in doc["deadlines"]], ["early_warning"])

    def test_stage_full_has_notification_and_final(self) -> None:
        _, doc = self.draft_json(VULN, "--stage", "full")
        self.assertEqual([s["step"] for s in doc["sections"]], ["notification", "final_report"])

    def test_stage_both_default(self) -> None:
        _, doc = self.draft_json()
        self.assertEqual(doc["stage"], "both")
        self.assertEqual(
            [s["step"] for s in doc["sections"]],
            ["early_warning", "notification", "final_report"],
        )

    def test_markdown_headings(self) -> None:
        out = self.draft().stdout.decode()
        self.assertIn("# Draft: early warning", out)
        self.assertIn("# Draft: vulnerability or incident notification", out)
        self.assertIn("# Draft: final report", out)
        self.assertIn("| Step | Due (UTC) | Time | State |", out)

    def test_text_has_no_markdown_headings(self) -> None:
        out = self.draft(VULN, "--format", "text").stdout.decode()
        self.assertNotIn("# ", out)
        self.assertIn("Draft: early warning", out)

    def test_incident_both_stages(self) -> None:
        for stage in ("early", "full", "both"):
            r, doc = self.draft_json(INCIDENT, "--stage", stage, now="2026-02-01T00:00:00Z")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(doc["event"]["kind"], "incident")

    def test_fields_from_facts_are_shown(self) -> None:
        out = self.draft(VULN, "--format", "text").stdout.decode()
        for value in ("Example OS", "example-part", "CVE-2026-0001", "GHSA-xxxx-xxxx-xxxx",
                      "Example mitigation.", "Example update.", "ES, PT"):  # fmt: skip
            self.assertIn(value, out)

    def test_missing_optional_fields_marked(self) -> None:
        out = self.draft(INCIDENT, "--format", "text", now="2026-02-01T00:00:00Z").stdout.decode()
        self.assertIn("Component: [MISSING]", out)
        self.assertIn("[TO BE FILLED IN]", out)

    def test_stdin(self) -> None:
        r = run("--enable", "--now", "2026-12-21T00:00:00Z", "-", stdin=VULN.encode())
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(BANNER.encode(), r.stdout)


class Deadlines(Base):
    def check_same(self, doc: dict, steps: dict[str, dict]) -> None:
        for d in doc["deadlines"]:
            c = steps[d["step"]]
            self.assertEqual(d["due_utc"], c["due_utc"], d["step"])
            self.assertEqual(d["state"], c["state"], d["step"])
            self.assertEqual(d["seconds_left"], c["seconds_left"], d["step"])

    def test_vulnerability_matches_cra_clock(self) -> None:
        for now in ("2026-12-20T12:00:00Z", "2026-12-21T10:00:00Z", "2026-12-21T10:00:01Z",
                    "2026-12-24T00:00:00Z", "2027-01-06T00:00:00Z"):  # fmt: skip
            _, doc = self.draft_json(now=now)
            self.check_same(
                doc,
                clock_steps(
                    "vulnerability", "2026-12-20T10:00:00Z", now, fix="2026-12-22T09:00:00Z"
                ),
            )

    def test_incident_matches_cra_clock(self) -> None:
        for now in ("2026-02-01T00:00:00Z", "2026-02-03T08:00:00Z", "2026-03-02T00:00:00Z"):
            _, doc = self.draft_json(INCIDENT, now=now)
            self.check_same(
                doc,
                clock_steps(
                    "incident", "2026-01-31T07:30:00Z", now, notified="2026-02-01T12:00:00Z"
                ),
            )

    def test_incident_without_notification_matches_cra_clock(self) -> None:
        text = INCIDENT.replace('notified = "2026-02-01T12:00:00Z"\n', "")
        now = "2026-02-02T00:00:00Z"
        _, doc = self.draft_json(text, now=now)
        self.check_same(doc, clock_steps("incident", "2026-01-31T07:30:00Z", now))

    def test_vulnerability_without_fix(self) -> None:
        text = VULN.replace('fix_available = "2026-12-22T09:00:00Z"\n', "")
        _, doc = self.draft_json(text)
        final = doc["deadlines"][2]
        self.assertIsNone(final["due_utc"])
        self.assertEqual(final["state"], "unknown")
        out = self.draft(text, "--format", "text").stdout.decode()
        self.assertIn("no fix is recorded", out)

    def test_exactly_at_deadline_is_open(self) -> None:
        _, doc = self.draft_json(now="2026-12-21T10:00:00Z")
        self.assertEqual(doc["deadlines"][0]["state"], "open")
        _, doc = self.draft_json(now="2026-12-21T10:00:01Z")
        self.assertEqual(doc["deadlines"][0]["state"], "overdue")

    def test_values_24h_72h_14d(self) -> None:
        _, doc = self.draft_json()
        due = {d["step"]: d["due_utc"] for d in doc["deadlines"]}
        self.assertEqual(due["early_warning"], "2026-12-21T10:00:00Z")
        self.assertEqual(due["notification"], "2026-12-23T10:00:00Z")
        self.assertEqual(due["final_report"], "2027-01-05T09:00:00Z")

    def test_incident_one_month_after_notification(self) -> None:
        _, doc = self.draft_json(INCIDENT, now="2026-02-01T00:00:00Z")
        due = {d["step"]: d["due_utc"] for d in doc["deadlines"]}
        self.assertEqual(due["final_report"], "2026-03-01T12:00:00Z")

    def test_changed_deadline_table_is_followed(self) -> None:
        cfg = self.dir / "clock.toml"
        cfg.write_text(
            'version = 1\napplies_from = "2026-09-11"\n[early_warning]\nhours = 12\n',
            encoding="utf-8",
        )
        _, doc = self.draft_json(VULN, "--config", str(cfg))
        self.assertEqual(doc["deadlines"][0]["due_utc"], "2026-12-20T22:00:00Z")

    def test_bad_deadline_table(self) -> None:
        cfg = self.dir / "clock.toml"
        cfg.write_text("version = 2\n", encoding="utf-8")
        r = self.draft(VULN, "--config", str(cfg))
        self.assertEqual(r.returncode, 1)
        cfg.write_text("version = [\n", encoding="utf-8")
        r = self.draft(VULN, "--config", str(cfg))
        self.assertEqual(r.returncode, 2)

    def test_sent_steps_are_shown_as_submitted(self) -> None:
        text = VULN.replace("[product]", 'sent = ["early_warning"]\n[product]')
        _, doc = self.draft_json(text, now="2026-12-25T00:00:00Z")
        self.assertEqual(doc["deadlines"][0]["state"], "sent")

    def test_timezone_for_times_without_offset(self) -> None:
        text = VULN.replace(
            'aware = "2026-12-20T10:00:00Z"',
            'aware = "2026-12-20T11:00:00"\ntimezone = "Europe/Madrid"',
        )
        _, doc = self.draft_json(text)
        self.assertEqual(doc["event"]["aware_utc"], "2026-12-20T10:00:00Z")

    def test_toml_native_offset_datetime(self) -> None:
        text = VULN.replace('aware = "2026-12-20T10:00:00Z"', "aware = 2026-12-20T11:00:00+01:00")
        _, doc = self.draft_json(text)
        self.assertEqual(doc["event"]["aware_utc"], "2026-12-20T10:00:00Z")


class StrictAndOverdue(Base):
    def test_overdue_without_strict_is_zero(self) -> None:
        r = self.draft(VULN, now="2026-12-25T00:00:00Z")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(b"overdue", r.stdout)

    def test_overdue_with_strict_is_one(self) -> None:
        r = self.draft(VULN, "--strict", now="2026-12-25T00:00:00Z")
        self.assertEqual(r.returncode, 1)
        self.assertIn(BANNER.encode(), r.stdout)

    def test_strict_only_looks_at_chosen_stage(self) -> None:
        # early warning overdue, notification still open
        now = "2026-12-22T00:00:00Z"
        self.assertEqual(self.draft(VULN, "--strict", "--stage", "early", now=now).returncode, 1)
        self.assertEqual(self.draft(VULN, "--strict", "--stage", "full", now=now).returncode, 0)

    def test_strict_warning_is_one(self) -> None:
        text = VULN.replace('aware = "2026-12-20T10:00:00Z"', 'aware = "2026-12-30T10:00:00Z"')
        text = text.replace('fix_available = "2026-12-22T09:00:00Z"\n', "")
        r = self.draft(text, now="2026-12-21T00:00:00Z")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(b"aware_in_future", r.stdout)
        r = self.draft(text, "--strict", now="2026-12-21T00:00:00Z")
        self.assertEqual(r.returncode, 1)

    def test_strict_clean_is_zero(self) -> None:
        self.assertEqual(self.draft(VULN, "--strict").returncode, 0)


class LegalReview(Base):
    LEGAL = {
        "type_decision", "legal.csirt", "impact.member_states", "impact.cross_border",
        "suspicion.malicious", "suspicion.unlawful", "suspicion.details",
        "legal.user_notification",
        "legal.delay_justification", "legal.confidentiality", "reporter.contact",
    }  # fmt: skip

    def test_every_legal_field_marked_in_json(self) -> None:
        _, doc = self.draft_json()
        seen = set()
        for section in doc["sections"]:
            for f in section["fields"]:
                if f["field"] in self.LEGAL:
                    self.assertTrue(f["legal_review"], f["field"])
                    self.assertEqual(f["marker"], MARK)
                    seen.add(f["field"])
                else:
                    self.assertFalse(f["legal_review"], f["field"])
        self.assertEqual(seen, self.LEGAL)

    def test_checklist_lists_all_legal_fields(self) -> None:
        _, doc = self.draft_json()
        self.assertEqual({c["field"] for c in doc["legal_review_checklist"]}, self.LEGAL)
        for c in doc["legal_review_checklist"]:
            self.assertTrue(c["legal_review"])

    def test_marks_in_text_and_markdown(self) -> None:
        for fmt in ("markdown", "text"):
            out = self.draft(VULN, "--format", fmt).stdout.decode()
            self.assertIn("## Checklist for the lawyer" if fmt == "markdown"
                          else "Checklist for the lawyer", out)  # fmt: skip
            for label in ("Member State CSIRT", "Cross-border significance",
                          "Suspected malicious nature", "Suspected unlawful nature",
                          "Wording of the notification to users", "Justification for a delay",
                          "Request for confidentiality"):  # fmt: skip
                marked = [line for line in out.splitlines() if label in line and MARK in line]
                self.assertTrue(marked, (fmt, label))

    def test_early_checklist_has_no_notification_only_items(self) -> None:
        _, doc = self.draft_json(VULN, "--stage", "early")
        fields = {c["field"] for c in doc["legal_review_checklist"]}
        self.assertNotIn("legal.csirt", fields)
        self.assertIn("impact.member_states", fields)


class SchemaErrors(Base):
    def assert_error(self, text: str, code: str) -> None:
        r = self.draft(text)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn(code.encode(), r.stderr)
        self.assertEqual(r.stdout, b"")

    def test_missing_required(self) -> None:
        self.assert_error(VULN.replace('summary = "An example vulnerability is used."\n', ""),
                          "missing_key")  # fmt: skip
        self.assert_error(VULN.replace('aware = "2026-12-20T10:00:00Z"\n', ""), "missing_key")
        self.assert_error(VULN.replace('name = "Example OS"\n', ""), "missing_key")
        self.assert_error(VULN.replace("[product]\n", "").replace('name = "Example OS"\n', ""),
                          "missing_table")  # fmt: skip

    def test_unknown_type(self) -> None:
        self.assert_error(VULN.replace("actively_exploited_vulnerability", "data_breach"),
                          "bad_type")  # fmt: skip
        self.assert_error(VULN.replace('type = "actively_exploited_vulnerability"', "type = 3"),
                          "bad_type")  # fmt: skip

    def test_unknown_key(self) -> None:
        self.assert_error(VULN + "\n[extra]\nx = 1\n", "unknown_key")
        self.assert_error(VULN.replace('version = "1.0"', 'version = "1.0"\ncolour = "red"'),
                          "unknown_key")  # fmt: skip

    def test_bad_version(self) -> None:
        self.assert_error(VULN.replace("version = 1\n", "version = 2\n", 1), "bad_version")
        self.assert_error(VULN.replace("version = 1\n", "", 1), "missing_version")

    def test_bad_id(self) -> None:
        self.assert_error(VULN.replace('id = "example-vuln-1"', 'id = "bad id!"'), "bad_id")

    def test_wrong_types(self) -> None:
        self.assert_error(VULN.replace('name = "Example OS"', "name = 5"), "not_string")
        self.assert_error(VULN.replace('cve = ["CVE-2026-0001"]', 'cve = "CVE-2026-0001"'),
                          "not_list")  # fmt: skip
        self.assert_error(VULN.replace('cross_border = "yes"', 'cross_border = "maybe"'),
                          "bad_choice")  # fmt: skip
        self.assert_error(VULN.replace("[product]", 'sent = ["later"]\n[product]'), "bad_sent")

    def test_empty_required(self) -> None:
        self.assert_error(VULN.replace('summary = "An example vulnerability is used."',
                                       'summary = "   "'), "empty")  # fmt: skip

    def test_too_long_text(self) -> None:
        self.assert_error(VULN.replace("An example vulnerability is used.", "a" * 4001),
                          "too_long")  # fmt: skip

    def test_naive_timestamps_refused(self) -> None:
        self.assert_error(VULN.replace('aware = "2026-12-20T10:00:00Z"',
                                       'aware = "2026-12-20T10:00:00"'), "no_offset")  # fmt: skip
        self.assert_error(VULN.replace('aware = "2026-12-20T10:00:00Z"',
                                       "aware = 2026-12-20T10:00:00"), "no_offset")  # fmt: skip
        self.assert_error(VULN.replace('aware = "2026-12-20T10:00:00Z"',
                                       "aware = 2026-12-20"), "no_offset")  # fmt: skip

    def test_bad_time(self) -> None:
        self.assert_error(VULN.replace('aware = "2026-12-20T10:00:00Z"',
                                       'aware = "2026-13-20T10:00:00Z"'), "bad_time")  # fmt: skip
        self.assert_error(VULN.replace('aware = "2026-12-20T10:00:00Z"',
                                       'aware = "soon"'), "no_offset")  # fmt: skip

    def test_json_errors(self) -> None:
        r = self.draft(VULN.replace("actively_exploited_vulnerability", "other"), "--format",
                       "json")  # fmt: skip
        self.assertEqual(r.returncode, 1)
        doc = json.loads(r.stdout)
        self.assertFalse(doc["ok"])
        self.assertEqual(doc["problems"][0]["code"], "bad_type")

    def test_warnings_for_fields_of_the_other_kind(self) -> None:
        text = INCIDENT.replace("[product]", 'fix_available = "2026-02-02T00:00:00Z"\n[product]')
        r = self.draft(text, now="2026-02-01T00:00:00Z")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(b"fix_for_incident", r.stderr)


class HostileInput(Base):
    def test_oversized_file(self) -> None:
        big = VULN + "#" + "a" * (rd.MAX_FACTS_BYTES + 10) + "\n"
        r = self.draft(big)
        self.assertEqual(r.returncode, 2)
        self.assertIn(b"larger than", r.stderr)

    def test_long_line(self) -> None:
        r = self.draft(VULN + "#" + "a" * 5000 + "\n")
        self.assertEqual(r.returncode, 2)

    def test_deeply_nested_arrays(self) -> None:
        r = self.draft(VULN + "\nextra = " + "[" * 40 + "]" * 40 + "\n")
        self.assertEqual(r.returncode, 2)
        self.assertIn(b"nested deeper", r.stderr)

    def test_deeply_nested_inline_tables(self) -> None:
        r = self.draft(VULN.replace('cve = ["CVE-2026-0001"]',
                                    "cve = " + "{a=" * 8 + "1" + "}" * 8))  # fmt: skip
        self.assertEqual(r.returncode, 2)

    def test_deeply_nested_tables(self) -> None:
        r = self.draft(VULN + "\n[a.b.c]\nx = 1\n")
        self.assertEqual(r.returncode, 2)
        self.assertIn(b"tables are nested deeper", r.stderr)

    def test_brackets_in_strings_are_not_nesting(self) -> None:
        text = VULN.replace("An example vulnerability is used.", "Use [a] and {b} [[[[[ here")
        r = self.draft(text, "--format", "text")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_bad_toml(self) -> None:
        r = self.draft("version = [\n")
        self.assertEqual(r.returncode, 2)

    def test_duplicate_key(self) -> None:
        r = self.draft(VULN.replace("version = 1\n", "version = 1\nversion = 1\n", 1))
        self.assertEqual(r.returncode, 2)

    def test_not_utf8(self) -> None:
        r = run("--enable", self.facts(b"version = 1\n# \xff\xfe\n"))
        self.assertEqual(r.returncode, 2)
        self.assertIn(b"UTF-8", r.stderr)

    def test_nul_and_bom(self) -> None:
        self.assertEqual(run("--enable", self.facts(b"version = 1\n\x00")).returncode, 2)
        self.assertEqual(run("--enable", self.facts(b"\xef\xbb\xbfversion = 1\n")).returncode, 2)

    def test_symlink_input_refused(self) -> None:
        real = self.facts(VULN)
        link = self.dir / "link.toml"
        link.symlink_to(real)
        self.assertEqual(run("--enable", str(link)).returncode, 2)

    def test_directory_input_refused(self) -> None:
        self.assertEqual(run("--enable", str(self.dir)).returncode, 2)

    def test_fifo_input_refused_without_blocking(self) -> None:
        fifo = self.dir / "fifo.toml"
        os.mkfifo(fifo)
        r = run("--enable", str(fifo))
        self.assertEqual(r.returncode, 2)

    @unittest.skipUnless(hasattr(socket, "AF_UNIX"), "needs Unix sockets")
    def test_socket_input_refused(self) -> None:
        path = self.dir / "sock"
        s = socket.socket(socket.AF_UNIX)
        try:
            s.bind(str(path))
            self.assertEqual(run("--enable", str(path)).returncode, 2)
        finally:
            s.close()

    def test_control_and_bidi_characters_replaced(self) -> None:
        text = VULN.replace("An example vulnerability is used.",
                            "Bad \\u001b[31m and \\u202e reversed")  # fmt: skip
        r = self.draft(text, "--format", "text")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn(b"\x1b", r.stdout)
        self.assertNotIn("\u202e".encode(), r.stdout)
        self.assertIn(b"\\u001b", r.stdout)
        self.assertIn(b"\\u202e", r.stdout)
        self.assertIn(b"control_chars", r.stderr)

    def test_markdown_injection_escaped(self) -> None:
        text = VULN.replace(
            'summary = "An example vulnerability is used."',
            'summary = "# Injected heading\\n[link](https://example.invalid) <b>x</b> | y"',
        )
        out = self.draft(text).stdout.decode()
        self.assertNotIn("\n# Injected", out)
        self.assertIn("\\# Injected heading", out)
        self.assertIn("\\[link\\]\\(https://example\\.invalid\\)", out)
        self.assertIn("\\<b\\>", out)
        heads = [line for line in out.splitlines() if line.startswith("#")]
        self.assertFalse(any("Injected" in h for h in heads))

    def test_huge_integer(self) -> None:
        r = self.draft(VULN.replace("version = 1\n", "version = " + "9" * 5000 + "\n", 1))
        self.assertEqual(r.returncode, 2)

    def test_many_list_items(self) -> None:
        items = ", ".join(f'"CVE-2026-{n:04d}"' for n in range(60))
        r = self.draft(VULN.replace('cve = ["CVE-2026-0001"]', f"cve = [{items}]"))
        self.assertEqual(r.returncode, 1)
        self.assertIn(b"too_many", r.stderr)


class OutputFile(Base):
    def test_write_output(self) -> None:
        out = self.dir / "draft.md"
        r = self.draft(VULN, "--output", str(out))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, b"")
        self.assertIn(BANNER, out.read_text(encoding="utf-8"))
        self.assertIn(b"Nothing was submitted or sent", r.stderr)

    def test_overwrite_regular_file(self) -> None:
        out = self.dir / "draft.md"
        out.write_text("old content that is longer than the draft " * 200, encoding="utf-8")
        r = self.draft(VULN, "--output", str(out))
        self.assertEqual(r.returncode, 0, r.stderr)
        text = out.read_text(encoding="utf-8")
        self.assertNotIn("old content", text)
        self.assertTrue(text.startswith("**" + BANNER))

    def test_symlink_output_not_followed(self) -> None:
        victim = self.dir / "victim.txt"
        victim.write_text("keep me", encoding="utf-8")
        link = self.dir / "draft.md"
        link.symlink_to(victim)
        r = self.draft(VULN, "--output", str(link))
        self.assertEqual(r.returncode, 2)
        self.assertEqual(victim.read_text(encoding="utf-8"), "keep me")
        self.assertTrue(link.is_symlink())

    def test_dangling_symlink_output_refused(self) -> None:
        link = self.dir / "draft.md"
        link.symlink_to(self.dir / "nowhere")
        r = self.draft(VULN, "--output", str(link))
        self.assertEqual(r.returncode, 2)
        self.assertFalse((self.dir / "nowhere").exists())

    def test_directory_and_fifo_output_refused(self) -> None:
        self.assertEqual(self.draft(VULN, "--output", str(self.dir)).returncode, 2)
        fifo = self.dir / "fifo"
        os.mkfifo(fifo)
        self.assertEqual(self.draft(VULN, "--output", str(fifo)).returncode, 2)

    def test_output_in_symlinked_folder_refused(self) -> None:
        real = self.dir / "real"
        real.mkdir()
        link = self.dir / "linked"
        link.symlink_to(real)
        r = self.draft(VULN, "--output", str(link / "draft.md"))
        self.assertEqual(r.returncode, 2)
        self.assertEqual(list(real.iterdir()), [])

    def test_output_does_not_overwrite_facts(self) -> None:
        f = self.facts(VULN)
        r = run("--enable", "--output", f, f)
        self.assertEqual(r.returncode, 2)
        self.assertEqual(Path(f).read_text(encoding="utf-8"), VULN)

    def test_output_missing_folder(self) -> None:
        r = self.draft(VULN, "--output", str(self.dir / "no" / "draft.md"))
        self.assertEqual(r.returncode, 2)

    def test_json_output_file(self) -> None:
        out = self.dir / "draft.json"
        r = self.draft(VULN, "--format", "json", "--output", str(out))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["notice"], BANNER)
        self.assertEqual(json.loads(r.stdout)["output"], str(out))


class Library(Base):
    def test_main_in_process(self) -> None:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
            code = rd.main(["--enable", self.facts(VULN)], env={},
                           now=datetime.datetime(2026, 12, 21, tzinfo=UTC))  # fmt: skip
        self.assertEqual(code, 0)
        self.assertIn(BANNER, buf.getvalue())

    def test_uses_cra_clock_compute(self) -> None:
        import tomllib

        probs = rd.Problems()
        facts = rd.check_facts(tomllib.loads(INCIDENT), probs)
        assert facts is not None
        config, _ = cc.load_config(str(cc.DEFAULT_CONFIG))
        now = datetime.datetime(2026, 2, 2, tzinfo=UTC)
        draft = rd.build_draft(facts, config, now, "both")
        direct = cc.compute(facts.event, config, now)
        self.assertEqual([s.due for s in draft.sections], [s.due for s in direct.steps])

    def test_no_network_modules(self) -> None:
        source = TOOL.read_text(encoding="utf-8")
        for name in ("socket", "urllib", "http.client", "smtplib", "requests"):
            self.assertNotIn(f"import {name}", source)

    def test_spdx_header(self) -> None:
        for path in (TOOL, Path(__file__)):
            head = path.read_text(encoding="utf-8").splitlines()[:3]
            self.assertTrue(any("SPDX-License-Identifier: GPL-3.0-or-later" in h for h in head))


if __name__ == "__main__":
    unittest.main()
