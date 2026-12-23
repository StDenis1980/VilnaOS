#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests of tools/cra_clock.py and tools/cra_clock.toml (D185): CRA Article 14 deadlines
(24 h, 72 h, 14 days after a fix, one month for an incident), time zones and clock changes,
month ends and leap years, the deadline table, the events file, the command line and a
hostile corpus.

Every event is made up here, in a temporary folder. The clock is a fake one (--now or the
`now` argument of main). Nothing uses the network or root.
"""

from __future__ import annotations

import datetime
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import cra_clock as cc  # noqa: E402

TOOL = HERE / "cra_clock.py"
SHIPPED = HERE / "cra_clock.toml"
ON = {"VILNA_CRA_CLOCK": "1"}
UTC = datetime.UTC


def utc(text: str) -> datetime.datetime:
    return cc.parse_time(text)[0]


def run(*args: str, env: dict[str, str] | None = None, stdin: bytes | None = None):
    e = dict(os.environ)
    e.pop("VILNA_CRA_CLOCK", None)
    e.update(ON if env is None else env)
    return subprocess.run(
        [sys.executable, str(TOOL), *args],
        input=stdin,
        capture_output=True,
        env=e,
        timeout=60,
    )


class Folder(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def file(self, name: str, data: str | bytes) -> str:
        p = self.dir / name
        p.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)
        return str(p)


def events(*bodies: str) -> str:
    return "version = 1\n" + "".join("\n[[events]]\n" + b for b in bodies)


V1 = (
    'id = "v1"\nkind = "vulnerability"\naware = "2026-10-20T10:00:00Z"\n'
    'fix_available = "2026-10-22T10:00:00Z"\n'
)
I1 = 'id = "i1"\nkind = "incident"\naware = "2026-10-20T10:00:00Z"\n'


# --- time parsing ------------------------------------------------------------------------


class Times(unittest.TestCase):
    def test_utc_z(self):
        self.assertEqual(
            utc("2026-10-20T10:00:00Z"), datetime.datetime(2026, 10, 20, 10, tzinfo=UTC)
        )

    def test_lower_z(self):
        self.assertEqual(utc("2026-10-20T10:00:00z"), utc("2026-10-20T10:00:00Z"))

    def test_offset_plus(self):
        self.assertEqual(utc("2026-10-20T12:00:00+02:00"), utc("2026-10-20T10:00:00Z"))

    def test_offset_minus(self):
        self.assertEqual(utc("2026-10-20T05:00:00-05:00"), utc("2026-10-20T10:00:00Z"))

    def test_space_separator(self):
        self.assertEqual(utc("2026-10-20 10:00"), utc("2026-10-20T10:00:00Z"))

    def test_no_seconds(self):
        self.assertEqual(utc("2026-10-20T10:30"), utc("2026-10-20T10:30:00Z"))

    def test_fraction(self):
        self.assertEqual(utc("2026-10-20T10:00:00.5Z").microsecond, 500000)

    def test_date_only_is_midnight(self):
        self.assertEqual(utc("2026-10-20"), utc("2026-10-20T00:00:00Z"))

    def test_naive_is_utc(self):
        self.assertEqual(utc("2026-10-20T10:00:00"), utc("2026-10-20T10:00:00Z"))

    def test_madrid_summer(self):
        self.assertEqual(
            cc.parse_time("2026-07-01T12:00", "Europe/Madrid")[0], utc("2026-07-01T10:00Z")
        )

    def test_madrid_winter(self):
        self.assertEqual(
            cc.parse_time("2026-12-01T12:00", "Europe/Madrid")[0], utc("2026-12-01T11:00Z")
        )

    def test_kyiv(self):
        self.assertEqual(
            cc.parse_time("2026-12-01T12:00", "Europe/Kyiv")[0], utc("2026-12-01T10:00Z")
        )

    def test_zone_utc_names(self):
        for z in ("UTC", "Etc/UTC", "GMT"):
            self.assertEqual(cc.parse_time("2026-12-01T12:00", z)[0], utc("2026-12-01T12:00Z"))

    def test_spring_gap_refused(self):
        with self.assertRaises(cc.InputError) as c:
            cc.parse_time("2026-03-29T02:30", "Europe/Madrid")
        self.assertEqual(c.exception.key, "nonexistent")

    def test_spring_gap_with_offset_ok(self):
        self.assertEqual(
            cc.parse_time("2026-03-29T03:30+02:00", "Europe/Madrid")[0], utc("2026-03-29T01:30Z")
        )

    def test_autumn_fold_refused(self):
        with self.assertRaises(cc.InputError) as c:
            cc.parse_time("2026-10-25T02:30", "Europe/Madrid")
        self.assertEqual(c.exception.key, "ambiguous")

    def test_autumn_fold_first_offset(self):
        self.assertEqual(
            cc.parse_time("2026-10-25T02:30+02:00", "Europe/Madrid")[0], utc("2026-10-25T00:30Z")
        )

    def test_autumn_fold_second_offset(self):
        self.assertEqual(
            cc.parse_time("2026-10-25T02:30+01:00", "Europe/Madrid")[0], utc("2026-10-25T01:30Z")
        )

    def test_offset_wins_over_zone(self):
        # An explicit offset is the truth; the zone is only for display.
        self.assertEqual(
            cc.parse_time("2026-10-25T02:30Z", "Europe/Madrid")[0], utc("2026-10-25T02:30Z")
        )

    def test_bad_dates(self):
        for bad in (
            "2026-02-30T10:00:00Z",
            "2025-02-29T00:00Z",
            "2026-13-01",
            "2026-00-10",
            "2026-04-31",
            "2026-10-20T24:00:00Z",
            "2026-10-20T10:60:00Z",
            "2026-10-20T10:00:60Z",
            "2026-10-20T10:00:00+24:00",
            "2026-10-20T10:00:00+02:60",
        ):
            with self.subTest(bad=bad), self.assertRaises(cc.InputError):
                cc.parse_time(bad)

    def test_leap_day_ok(self):
        self.assertEqual(utc("2028-02-29T10:00Z").day, 29)

    def test_garbled(self):
        for bad in (
            "",
            "yesterday",
            "20.10.2026",
            "2026/10/20",
            "2026-10-20T10",
            "2026-10-20T10:00:00+0200",
            "2026-10-20T10:00:00 UTC",
            " 2026-10-20",
            "2026-10-20T10:00:00.1234567Z",
        ):
            with self.subTest(bad=bad), self.assertRaises(cc.InputError) as c:
                cc.parse_time(bad)
            self.assertEqual(c.exception.key, "bad_time")

    def test_lookalike_digits(self):
        for bad in ("２０２６-10-20T10:00Z", "٢٠٢٦-10-20", "2026-1０-20"):
            with self.subTest(bad=bad), self.assertRaises(cc.InputError) as c:
                cc.parse_time(bad)
            self.assertEqual(c.exception.key, "bad_time")

    def test_far_past_and_future(self):
        for bad in ("1999-12-31T23:59Z", "2101-01-01", "0001-01-01"):
            with self.subTest(bad=bad), self.assertRaises(cc.InputError) as c:
                cc.parse_time(bad)
            self.assertEqual(c.exception.key, "year_range")

    def test_lookalike_digits_in_time_part(self):
        for bad in (
            "2026-10-20T\uff11\uff10:00Z",
            "2026-10-20T10:\u0660\u0660",
            "2026-10-20T10:00:\uff10\uff10",
        ):
            with self.subTest(bad=bad), self.assertRaises(cc.InputError) as c:
                cc.parse_time(bad)
            self.assertEqual(c.exception.key, "bad_time")

    def test_too_long(self):
        with self.assertRaises(cc.InputError):
            cc.parse_time("2026-10-20T10:00:00." + "0" * 100)

    def test_not_a_string(self):
        for bad in (5, 1.5, True, ["2026-10-20"], {"a": 1}):
            with self.subTest(bad=bad), self.assertRaises(cc.InputError):
                cc.parse_time(bad)

    def test_toml_datetime_values(self):
        self.assertEqual(
            cc.parse_time(datetime.datetime(2026, 10, 20, 10))[0], utc("2026-10-20T10:00Z")
        )
        self.assertEqual(
            cc.parse_time(
                datetime.datetime(
                    2026, 10, 20, 12, tzinfo=datetime.timezone(datetime.timedelta(hours=2))
                )
            )[0],
            utc("2026-10-20T10:00Z"),
        )
        self.assertEqual(cc.parse_time(datetime.date(2026, 10, 20))[0], utc("2026-10-20T00:00Z"))

    def test_unknown_zone(self):
        for z in ("Mars/Base", "../etc", "/etc/passwd", "", "Europe/Madrid/x/../../.."):
            with self.subTest(z=z), self.assertRaises(cc.InputError):
                cc.get_zone(z)

    def test_no_tzdata_fallback(self):
        orig_zone, orig_have = cc.ZoneInfo, cc._have_tzdata
        try:

            def missing(name):
                raise cc.ZoneInfoNotFoundError(name)

            cc.ZoneInfo = missing
            cc._have_tzdata = lambda: False
            with self.assertRaises(cc.InputError) as c:
                cc.get_zone("Europe/Madrid")
            self.assertEqual(c.exception.key, "no_tzdata")
            self.assertIs(cc.get_zone("UTC"), UTC)
        finally:
            cc.ZoneInfo, cc._have_tzdata = orig_zone, orig_have


class Months(unittest.TestCase):
    def test_plain(self):
        self.assertEqual(cc.add_months(utc("2026-10-20T10:00Z"), 1), utc("2026-11-20T10:00Z"))

    def test_month_end_31_to_30(self):
        self.assertEqual(cc.add_months(utc("2026-03-31T10:00Z"), 1), utc("2026-04-30T10:00Z"))

    def test_january_31_to_february(self):
        self.assertEqual(cc.add_months(utc("2027-01-31T10:00Z"), 1), utc("2027-02-28T10:00Z"))

    def test_january_31_leap(self):
        self.assertEqual(cc.add_months(utc("2028-01-31T10:00Z"), 1), utc("2028-02-29T10:00Z"))

    def test_leap_day_plus_month(self):
        self.assertEqual(cc.add_months(utc("2028-02-29T10:00Z"), 1), utc("2028-03-29T10:00Z"))

    def test_december_to_january(self):
        self.assertEqual(cc.add_months(utc("2026-12-15T10:00Z"), 1), utc("2027-01-15T10:00Z"))

    def test_december_31(self):
        self.assertEqual(cc.add_months(utc("2026-12-31T23:59Z"), 1), utc("2027-01-31T23:59Z"))

    def test_time_kept(self):
        self.assertEqual(
            cc.add_months(utc("2026-05-10T23:59:59Z"), 1).strftime("%H:%M:%S"), "23:59:59"
        )


# --- deadlines ---------------------------------------------------------------------------

CFG = cc.Config(applies_from=datetime.date(2026, 9, 11))


def ev(
    kind="vulnerability", aware="2026-10-20T10:00:00Z", fix=None, notified=None, sent=(), zone=None
):
    return cc.Event(
        "e",
        kind,
        utc(aware),
        zone,
        utc(fix) if fix else None,
        utc(notified) if notified else None,
        tuple(sent),
    )


def dues(result):
    return [cc.fmt(s.due) if s.due else None for s in result.steps]


def states(result):
    return [s.state for s in result.steps]


class Deadlines(unittest.TestCase):
    def test_vulnerability_basic(self):
        r = cc.compute(ev(fix="2026-10-22T10:00:00Z"), CFG, utc("2026-10-20T12:00Z"))
        self.assertEqual(
            dues(r), ["2026-10-21T10:00:00Z", "2026-10-23T10:00:00Z", "2026-11-05T10:00:00Z"]
        )

    def test_incident_month_from_notification_due(self):
        r = cc.compute(ev("incident"), CFG, utc("2026-10-20T12:00Z"))
        self.assertEqual(
            dues(r), ["2026-10-21T10:00:00Z", "2026-10-23T10:00:00Z", "2026-11-23T10:00:00Z"]
        )
        self.assertIn("month_from_due", [p.code for p in r.problems.items])

    def test_incident_month_from_notified(self):
        r = cc.compute(
            ev("incident", notified="2026-10-21T09:00:00Z"), CFG, utc("2026-10-21T10:00Z")
        )
        self.assertEqual(dues(r)[2], "2026-11-21T09:00:00Z")
        self.assertNotIn("month_from_due", [p.code for p in r.problems.items])

    def test_incident_notified_month_end(self):
        r = cc.compute(
            ev("incident", aware="2027-01-30T10:00Z", notified="2027-01-31T10:00Z"),
            CFG,
            utc("2027-02-01T00:00Z"),
        )
        self.assertEqual(dues(r)[2], "2027-02-28T10:00:00Z")

    def test_incident_leap(self):
        r = cc.compute(
            ev("incident", aware="2028-01-30T10:00Z", notified="2028-01-31T10:00Z"),
            CFG,
            utc("2028-02-01T00:00Z"),
        )
        self.assertEqual(dues(r)[2], "2028-02-29T10:00:00Z")

    def test_dst_spring_24_hours_utc(self):
        # 23:59 Madrid on 28 March; clocks jump at 02:00 on 29 March.
        r = cc.compute(ev(aware="2026-03-28T23:59:00+01:00"), CFG, utc("2026-03-29T00:00Z"))
        self.assertEqual(dues(r)[0], "2026-03-29T22:59:00Z")
        self.assertEqual(dues(r)[1], "2026-03-31T22:59:00Z")

    def test_dst_autumn(self):
        r = cc.compute(ev(aware="2026-10-24T23:59:00+02:00"), CFG, utc("2026-10-25T00:00Z"))
        self.assertEqual(dues(r)[0], "2026-10-25T21:59:00Z")

    def test_2359_crosses_midnight(self):
        r = cc.compute(ev(aware="2026-12-31T23:59:00Z"), CFG, utc("2027-01-01T00:00Z"))
        self.assertEqual(dues(r)[:2], ["2027-01-01T23:59:00Z", "2027-01-03T23:59:00Z"])

    def test_fix_leap_day(self):
        r = cc.compute(
            ev(aware="2028-02-20T00:00Z", fix="2028-02-28T12:00Z"), CFG, utc("2028-02-20T01:00Z")
        )
        self.assertEqual(dues(r)[2], "2028-03-13T12:00:00Z")

    def test_fix_over_leap_day(self):
        r = cc.compute(
            ev(aware="2028-02-10T00:00Z", fix="2028-02-20T12:00Z"), CFG, utc("2028-02-20T13:00Z")
        )
        self.assertEqual(dues(r)[2], "2028-03-05T12:00:00Z")

    def test_no_fix_unknown(self):
        r = cc.compute(ev(), CFG, utc("2026-10-20T12:00Z"))
        self.assertIsNone(r.steps[2].due)
        self.assertEqual(r.steps[2].state, "unknown")
        self.assertIn("no_fix", [p.code for p in r.problems.items])

    def test_fix_before_aware_is_error(self):
        r = cc.compute(ev(fix="2026-10-19T10:00:00Z"), CFG, utc("2026-10-20T12:00Z"))
        self.assertEqual(r.problems.errors, 1)

    def test_overdue(self):
        r = cc.compute(ev(), CFG, utc("2026-10-21T10:00:01Z"))
        self.assertEqual(states(r)[0], "overdue")
        self.assertTrue(r.overdue)

    def test_exactly_due_is_open(self):
        r = cc.compute(ev(), CFG, utc("2026-10-21T10:00:00Z"))
        self.assertEqual(states(r)[0], "open")
        self.assertFalse(r.overdue)

    def test_sent_not_overdue(self):
        r = cc.compute(ev(sent=("early_warning",)), CFG, utc("2026-10-22T10:00:00Z"))
        self.assertEqual(states(r)[0], "sent")
        self.assertEqual(states(r)[1], "open")
        self.assertFalse(r.overdue)
        self.assertEqual(r.next_step().name, "notification")

    def test_all_sent(self):
        r = cc.compute(ev(fix="2026-10-22T10:00Z", sent=cc.STEPS), CFG, utc("2027-10-22T10:00:00Z"))
        self.assertIsNone(r.next_step())
        self.assertFalse(r.overdue)

    def test_sent_out_of_order(self):
        r = cc.compute(ev(sent=("notification",)), CFG, utc("2026-10-20T11:00:00Z"))
        self.assertIn("sent_out_of_order", [p.code for p in r.problems.items])

    def test_before_applies(self):
        r = cc.compute(ev(aware="2026-09-10T10:00Z"), CFG, utc("2026-09-10T11:00Z"))
        self.assertIn("before_applies", [p.code for p in r.problems.items])

    def test_on_applies_day(self):
        r = cc.compute(ev(aware="2026-09-11T00:00Z"), CFG, utc("2026-09-11T01:00Z"))
        self.assertNotIn("before_applies", [p.code for p in r.problems.items])

    def test_aware_in_future(self):
        r = cc.compute(ev(aware="2026-10-25T10:00Z"), CFG, utc("2026-10-20T10:00Z"))
        self.assertIn("aware_in_future", [p.code for p in r.problems.items])

    def test_fix_for_incident_ignored(self):
        r = cc.compute(ev("incident", fix="2026-10-21T10:00Z"), CFG, utc("2026-10-20T11:00Z"))
        self.assertIn("fix_for_incident", [p.code for p in r.problems.items])
        self.assertEqual(dues(r)[2], "2026-11-23T10:00:00Z")

    def test_notified_for_vulnerability(self):
        r = cc.compute(ev(notified="2026-10-21T10:00Z"), CFG, utc("2026-10-20T11:00Z"))
        self.assertIn("notified_for_vuln", [p.code for p in r.problems.items])

    def test_notified_before_aware(self):
        r = cc.compute(ev("incident", notified="2026-10-19T10:00Z"), CFG, utc("2026-10-20T11:00Z"))
        self.assertGreaterEqual(r.problems.errors, 1)

    def test_custom_config(self):
        cfg = cc.Config(early_warning_hours=12, notification_hours=48, final_vulnerability_days=7)
        r = cc.compute(ev(fix="2026-10-22T10:00Z"), cfg, utc("2026-10-20T11:00Z"))
        self.assertEqual(
            dues(r), ["2026-10-20T22:00:00Z", "2026-10-22T10:00:00Z", "2026-10-29T10:00:00Z"]
        )

    def test_custom_months(self):
        cfg = cc.Config(final_incident_months=2)
        r = cc.compute(ev("incident", notified="2026-12-31T10:00Z"), cfg, utc("2026-12-31T11:00Z"))
        self.assertEqual(dues(r)[2], "2027-02-28T10:00:00Z")

    def test_render_has_notes(self):
        text = cc.render(
            cc.compute(ev(fix="2026-10-22T10:00Z"), CFG, utc("2026-10-20T12:00Z")), CFG
        )
        self.assertIn("check the date with a lawyer", text)
        self.assertIn("not legal advice", text)
        self.assertIn("Next to send: early warning", text)
        self.assertIn("0 d 22 h 0 min left", text)

    def test_render_overdue(self):
        text = cc.render(cc.compute(ev(), CFG, utc("2026-10-22T12:00Z")), CFG)
        self.assertIn("OVERDUE since 2026-10-21T10:00:00Z", text)
        self.assertIn("overdue by 1 d 2 h 0 min", text)

    def test_render_all_sent(self):
        text = cc.render(
            cc.compute(ev(fix="2026-10-22T10:00Z", sent=cc.STEPS), CFG, utc("2026-10-23T12:00Z")),
            CFG,
        )
        self.assertIn("All reports are marked as sent.", text)

    def test_render_next_unknown(self):
        text = cc.render(
            cc.compute(ev(sent=("early_warning", "notification")), CFG, utc("2026-10-20T12:00Z")),
            CFG,
        )
        self.assertIn("not known until a fix becomes available", text)

    def test_render_local_zone(self):
        text = cc.render(
            cc.compute(
                ev(aware="2026-10-20T10:00:00", zone="Europe/Madrid"), CFG, utc("2026-10-20T12:00Z")
            ),
            CFG,
        )
        self.assertIn("(2026-10-20T12:00:00+02:00 Europe/Madrid)", text)

    def test_render_negative_zone(self):
        e = cc.Event("e", "incident", utc("2026-10-20T10:00Z"), "America/New_York")
        text = cc.render(cc.compute(e, CFG, utc("2026-10-20T12:00Z")), CFG)
        self.assertIn("(2026-10-20T06:00:00-04:00 America/New_York)", text)

    def test_json_fields(self):
        d = cc.result_json(
            cc.compute(ev(fix="2026-10-22T10:00Z"), CFG, utc("2026-10-20T12:00Z")), CFG
        )
        self.assertEqual(d["next"], "early_warning")
        self.assertEqual(d["steps"][0]["seconds_left"], 22 * 3600)
        self.assertIs(d["legal_advice"], False)
        self.assertEqual(d["applies_from"], "2026-09-11")


# --- config and events files -------------------------------------------------------------


class ConfigFile(Folder):
    def cfg(self, text):
        return cc.load_config(self.file("c.toml", text))

    def test_shipped(self):
        c, p = cc.load_config(str(SHIPPED))
        self.assertEqual(p.errors, 0)
        self.assertEqual(
            (
                c.early_warning_hours,
                c.notification_hours,
                c.final_vulnerability_days,
                c.final_incident_months,
            ),
            (24, 72, 14, 1),
        )
        self.assertEqual(c.applies_from, datetime.date(2026, 9, 11))

    def test_date_not_in_code(self):
        src = TOOL.read_text(encoding="utf-8")
        self.assertNotIn("2026-09-11", src)
        self.assertNotIn("11.09.2026", src)

    def test_changed_values(self):
        c, p = self.cfg('version = 1\napplies_from = "2027-01-01"\n[early_warning]\nhours = 12\n')
        self.assertEqual(p.errors, 0)
        self.assertEqual(c.early_warning_hours, 12)
        self.assertEqual(c.notification_hours, 72)
        self.assertEqual(c.applies_from, datetime.date(2027, 1, 1))

    def test_no_applies(self):
        c, p = self.cfg("version = 1\n")
        self.assertEqual(p.errors, 0)
        self.assertIsNone(c.applies_from)

    def test_bad_values(self):
        cases = {
            "version = 2\n": "bad_version",
            "": "missing_version",
            'version = "1"\n': "bad_version",
            "version = true\n": "bad_version",
            "version = 1\nextra = 1\n": "unknown_key",
            "version = 1\n[early_warning]\nhours = 0\n": "out_of_range",
            "version = 1\n[early_warning]\nhours = -24\n": "out_of_range",
            "version = 1\n[early_warning]\nhours = 100000\n": "out_of_range",
            "version = 1\n[early_warning]\nhours = 24.0\n": "not_int",
            "version = 1\n[early_warning]\nhours = true\n": "not_int",
            'version = 1\n[early_warning]\nhours = "24"\n': "not_int",
            "version = 1\n[early_warning]\ndays = 1\n": "unknown_key",
            "version = 1\n[early_warning]\n": "missing_key",
            "version = 1\nearly_warning = 5\n": "not_table",
            "version = 1\n[final_incident]\nmonths = 0\n": "out_of_range",
            'version = 1\napplies_from = "2026-02-30"\n': "bad_date",
            'version = 1\napplies_from = "11.09.2026"\n': "bad_date",
            "version = 1\napplies_from = 5\n": "bad_date",
            'version = 1\napplies_from = "1999-01-01"\n': "bad_date",
            (
                "version = 1\n[early_warning]\nhours = 100\n[notification]\nhours = 50\n"
            ): "out_of_range",
        }
        for text, code in cases.items():
            with self.subTest(text=text):
                _, p = self.cfg(text)
                self.assertIn(code, [x.code for x in p.items])
                self.assertGreater(p.errors, 0)

    def test_applies_as_toml_date(self):
        c, p = self.cfg("version = 1\napplies_from = 2026-09-11\n")
        self.assertEqual(p.errors, 0)
        self.assertEqual(c.applies_from, datetime.date(2026, 9, 11))


class EventsFile(Folder):
    def ev(self, text):
        return cc.load_events(self.file("e.toml", text))

    def test_ok(self):
        evs, p = self.ev(events(V1, I1))
        self.assertEqual(p.errors, 0)
        self.assertEqual([e.id for e in evs], ["v1", "i1"])

    def test_zone(self):
        evs, p = self.ev(
            events(
                'id = "z"\nkind = "incident"\naware = "2026-10-20T10:00:00"\n'
                'timezone = "Europe/Madrid"\n'
            )
        )
        self.assertEqual(p.errors, 0)
        self.assertEqual(evs[0].aware, utc("2026-10-20T08:00Z"))
        self.assertEqual(evs[0].zone, "Europe/Madrid")

    def test_toml_datetime(self):
        evs, p = self.ev(events('id = "t"\nkind = "incident"\naware = 2026-10-20T10:00:00Z\n'))
        self.assertEqual(p.errors, 0)
        self.assertEqual(evs[0].aware, utc("2026-10-20T10:00Z"))

    def test_sent(self):
        evs, p = self.ev(events(V1 + 'sent = ["early_warning", "early_warning"]\n'))
        self.assertEqual(p.errors, 0)
        self.assertEqual(evs[0].sent, ("early_warning",))

    def test_empty(self):
        evs, p = self.ev("version = 1\n")
        self.assertEqual((evs, p.errors), ([], 0))

    def test_bad(self):
        cases = {
            events(V1, V1): "duplicate_id",
            events('id = "a b"\nkind = "incident"\naware = "2026-10-20T10:00Z"\n'): "bad_id",
            events(
                'id = "' + "x" * 65 + '"\nkind = "incident"\naware = "2026-10-20T10:00Z"\n'
            ): "bad_id",
            events('id = 5\nkind = "incident"\naware = "2026-10-20T10:00Z"\n'): "bad_id",
            events('id = "a"\nkind = "Incident"\naware = "2026-10-20T10:00Z"\n'): "lookalike_kind",
            events('id = "a"\nkind = "іncident"\naware = "2026-10-20T10:00Z"\n'): "bad_kind",
            events(
                'id = "a"\nkind = "ｉｎｃｉｄｅｎｔ"\naware = "2026-10-20T10:00Z"\n'
            ): "lookalike_kind",
            events(
                'id = "a"\nkind = "incident\u200b"\naware = "2026-10-20T10:00Z"\n'
            ): "lookalike_kind",
            events('id = "a"\nkind = 3\naware = "2026-10-20T10:00Z"\n'): "bad_kind",
            events('id = "a"\nkind = "incident"\n'): "missing_key",
            events('id = "a"\nkind = "incident"\naware = "2026-02-30T10:00Z"\n'): "event_bad_time",
            events(
                'id = "a"\nkind = "incident"\naware = "２０２６-10-20T10:00Z"\n'
            ): "event_bad_time",
            events('id = "a"\nkind = "incident"\naware = "1800-10-20T10:00Z"\n'): "event_bad_time",
            events('id = "a"\nkind = "incident"\naware = "2200-10-20T10:00Z"\n'): "event_bad_time",
            events(
                'id = "a"\nkind = "incident"\naware = "2026-10-20T10:00Z"\ntimezone = "Mars/Base"\n'
            ): "event_bad_time",
            events(
                'id = "a"\nkind = "incident"\naware = "2026-10-20T10:00Z"\ntimezone = 3\n'
            ): "not_string",
            events(
                'id = "a"\nkind = "incident"\naware = "2026-03-29T02:30"\n'
                'timezone = "Europe/Madrid"\n'
            ): "event_bad_time",
            events(
                'id = "a"\nkind = "incident"\naware = "2026-10-25T02:30"\n'
                'timezone = "Europe/Madrid"\n'
            ): "event_bad_time",
            events(
                V1.replace(
                    'fix_available = "2026-10-22T10:00:00Z"',
                    'fix_available = "2026-10-01T10:00:00Z"',
                )
            ): "fix_before_aware",
            events(I1 + 'notified = "2026-10-01T10:00:00Z"\n'): "notified_before_aware",
            events(I1 + 'sent = ["done"]\n'): "bad_sent",
            events(I1 + 'sent = "early_warning"\n'): "bad_sent",
            events(I1 + "colour = 1\n"): "unknown_key",
            "version = 1\nevents = 3\n": "events_not_array",
            "version = 1\nfoo = 1\n": "unknown_key",
            "version = 3\n": "bad_version",
            events(
                *[
                    f'id = "e{i}"\nkind = "incident"\naware = "2026-10-20T10:00Z"\n'
                    for i in range(1001)
                ]
            ): "too_many_events",
        }
        for text, code in cases.items():
            with self.subTest(code=code):
                _, p = self.ev(text)
                self.assertIn(code, [x.code for x in p.items])
                self.assertGreater(p.errors, 0)


# --- command line ------------------------------------------------------------------------


class CommandLine(Folder):
    def test_help_without_flag(self):
        r = run("--help", env={})
        self.assertEqual(r.returncode, 0)
        self.assertIn(b"not legal advice", r.stdout)
        self.assertIn(b"sends nothing", r.stdout)

    def test_switched_off(self):
        r = run("deadlines", "--kind", "incident", "--aware", "2026-10-20T10:00Z", env={})
        self.assertEqual(r.returncode, 2)
        self.assertIn(b"VILNA_CRA_CLOCK=1", r.stderr)

    def test_flag_values(self):
        for v in ("1", "true", "YES", "on"):
            with self.subTest(v=v):
                r = run(
                    "deadlines",
                    "--kind",
                    "incident",
                    "--aware",
                    "2026-10-20T10:00Z",
                    "--now",
                    "2026-10-20T11:00Z",
                    env={"VILNA_CRA_CLOCK": v},
                )
                self.assertEqual(r.returncode, 0, r.stderr)
        for v in ("0", "", "off", "maybe"):
            with self.subTest(v=v):
                r = run(
                    "deadlines",
                    "--kind",
                    "incident",
                    "--aware",
                    "2026-10-20T10:00Z",
                    env={"VILNA_CRA_CLOCK": v},
                )
                self.assertEqual(r.returncode, 2)

    def test_no_command(self):
        self.assertEqual(run().returncode, 2)

    def test_unknown_command(self):
        self.assertEqual(run("send").returncode, 2)

    def test_missing_kind_or_aware(self):
        self.assertEqual(run("deadlines", "--aware", "2026-10-20T10:00Z").returncode, 2)
        self.assertEqual(run("deadlines", "--kind", "incident").returncode, 2)

    def test_bad_kind(self):
        r = run("deadlines", "--kind", "bug", "--aware", "2026-10-20T10:00Z")
        self.assertEqual(r.returncode, 2)

    def test_bad_aware(self):
        for bad in ("2026-02-30", "soon", "1990-01-01", "\uff12\uff10\uff12\uff16-10-20"):
            with self.subTest(bad=bad):
                r = run("deadlines", "--kind", "incident", "--aware", bad)
                self.assertEqual(r.returncode, 2, r.stderr)

    def test_bad_now(self):
        r = run("deadlines", "--kind", "incident", "--aware", "2026-10-20T10:00Z", "--now", "later")
        self.assertEqual(r.returncode, 2)
        self.assertIn(b"--now", r.stderr)

    def test_bad_lang(self):
        r = run("deadlines", "--kind", "incident", "--aware", "2026-10-20T10:00Z", "--lang", "xx")
        self.assertEqual(r.returncode, 2)

    def test_deadlines_ok(self):
        r = run(
            "deadlines",
            "--kind",
            "vulnerability",
            "--aware",
            "2026-10-20T10:00Z",
            "--fix",
            "2026-10-22T10:00Z",
            "--now",
            "2026-10-20T11:00Z",
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(b"2026-11-05T10:00:00Z", r.stdout)
        self.assertIn(b"check the date with a lawyer", r.stdout)

    def test_json(self):
        r = run(
            "deadlines",
            "--kind",
            "vulnerability",
            "--aware",
            "2026-10-20T10:00Z",
            "--fix",
            "2026-10-22T10:00Z",
            "--now",
            "2026-10-20T11:00Z",
            "--json",
        )
        self.assertEqual(r.returncode, 0, r.stdout)
        d = json.loads(r.stdout)
        self.assertEqual(d["events"][0]["steps"][2]["due_utc"], "2026-11-05T10:00:00Z")
        self.assertEqual(d["exit"], 0)

    def test_overdue_exit_1(self):
        r = run(
            "deadlines",
            "--kind",
            "incident",
            "--aware",
            "2026-10-20T10:00Z",
            "--now",
            "2026-10-22T11:00Z",
        )
        self.assertEqual(r.returncode, 1)
        self.assertIn(b"OVERDUE", r.stdout)

    def test_overdue_but_sent(self):
        r = run(
            "deadlines",
            "--kind",
            "incident",
            "--aware",
            "2026-10-20T10:00Z",
            "--sent",
            "early_warning",
            "--now",
            "2026-10-22T11:00Z",
        )
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_negative_interval_exit_1(self):
        r = run(
            "deadlines",
            "--kind",
            "vulnerability",
            "--aware",
            "2026-10-20T10:00Z",
            "--fix",
            "2026-10-10T10:00Z",
            "--now",
            "2026-10-20T11:00Z",
        )
        self.assertEqual(r.returncode, 1)
        self.assertIn(b"fix_before_aware", r.stderr)

    def test_strict_warnings(self):
        args = (
            "deadlines",
            "--kind",
            "vulnerability",
            "--aware",
            "2026-10-20T10:00Z",
            "--now",
            "2026-10-20T11:00Z",
        )
        self.assertEqual(run(*args).returncode, 0)
        self.assertEqual(run(*args, "--strict").returncode, 1)

    def test_tz(self):
        r = run(
            "deadlines",
            "--kind",
            "incident",
            "--aware",
            "2026-10-24T23:59",
            "--tz",
            "Europe/Madrid",
            "--now",
            "2026-10-25T00:00Z",
            "--json",
        )
        d = json.loads(r.stdout)
        self.assertEqual(d["events"][0]["aware_utc"], "2026-10-24T21:59:00Z")
        self.assertEqual(d["events"][0]["steps"][0]["due_utc"], "2026-10-25T21:59:00Z")

    def test_tz_gap_exit_2(self):
        r = run(
            "deadlines",
            "--kind",
            "incident",
            "--aware",
            "2026-03-29T02:30",
            "--tz",
            "Europe/Madrid",
        )
        self.assertEqual(r.returncode, 2)
        r = run(
            "deadlines",
            "--kind",
            "incident",
            "--aware",
            "2026-10-25T02:30",
            "--tz",
            "Europe/Madrid",
        )
        self.assertEqual(r.returncode, 2)

    def test_unknown_tz_exit_2(self):
        r = run(
            "deadlines", "--kind", "incident", "--aware", "2026-10-25T02:30", "--tz", "Mars/Base"
        )
        self.assertEqual(r.returncode, 2)

    def test_next(self):
        f = self.file("ev.toml", events(V1, I1))
        r = run("next", "v1", "--events", f, "--now", "2026-10-20T11:00Z")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(b"Event: v1", r.stdout)
        self.assertNotIn(b"Event: i1", r.stdout)

    def test_next_unknown_event(self):
        f = self.file("ev.toml", events(V1))
        for name in ("nope", "../../etc/passwd", "x" * 100, "-x"):
            with self.subTest(name=name):
                r = run("next", name, "--events", f)
                self.assertEqual(r.returncode, 2)

    def test_next_without_events_file(self):
        r = run("next", "v1")
        self.assertIn(r.returncode, (1, 2))

    def test_next_stdin(self):
        r = run(
            "next", "i1", "--events", "-", "--now", "2026-10-20T11:00Z", stdin=events(I1).encode()
        )
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_list(self):
        f = self.file("ev.toml", events(V1, I1))
        r = run("list", "--events", f, "--now", "2026-10-20T11:00Z")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(b"Event: v1", r.stdout)
        self.assertIn(b"Event: i1", r.stdout)

    def test_list_empty(self):
        f = self.file("ev.toml", "version = 1\n")
        r = run("list", "--events", f)
        self.assertEqual(r.returncode, 0)
        self.assertIn(b"Events: 0", r.stdout)

    def test_events_errors_exit_1(self):
        f = self.file("ev.toml", events(V1, V1))
        r = run("list", "--events", f)
        self.assertEqual(r.returncode, 1)
        self.assertIn(b"duplicate_id", r.stderr)

    def test_events_errors_json(self):
        f = self.file("ev.toml", events(V1, V1))
        r = run("list", "--events", f, "--json")
        self.assertEqual(r.returncode, 1)
        self.assertFalse(json.loads(r.stdout)["ok"])

    def test_config_option(self):
        c = self.file("c.toml", "version = 1\n[early_warning]\nhours = 12\n")
        r = run(
            "deadlines",
            "--kind",
            "incident",
            "--aware",
            "2026-10-20T10:00Z",
            "--now",
            "2026-10-20T11:00Z",
            "--config",
            c,
            "--json",
        )
        self.assertEqual(
            json.loads(r.stdout)["events"][0]["steps"][0]["due_utc"], "2026-10-20T22:00:00Z"
        )
        self.assertIsNone(json.loads(r.stdout)["events"][0]["applies_from"])

    def test_config_errors_exit_1(self):
        c = self.file("c.toml", "version = 1\n[early_warning]\nhours = 0\n")
        r = run("deadlines", "--kind", "incident", "--aware", "2026-10-20T10:00Z", "--config", c)
        self.assertEqual(r.returncode, 1)
        self.assertIn(b"no deadline is computed", r.stderr)

    def test_config_missing_exit_2(self):
        r = run(
            "deadlines",
            "--kind",
            "incident",
            "--aware",
            "2026-10-20T10:00Z",
            "--config",
            str(self.dir / "none.toml"),
        )
        self.assertEqual(r.returncode, 2)

    def test_main_with_fake_clock(self):
        import contextlib
        import io

        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = cc.main(
                ["deadlines", "--kind", "incident", "--aware", "2026-10-20T10:00Z"],
                env=ON,
                now=datetime.datetime(2026, 10, 20, 11, tzinfo=UTC),
            )
        self.assertEqual(code, 0)
        self.assertIn("Now:   2026-10-20T11:00:00Z", out.getvalue())

    def test_unittest_style_runs_as_script(self):
        r = subprocess.run([sys.executable, str(TOOL), "--help"], capture_output=True, timeout=60)
        self.assertEqual(r.returncode, 0)


class Languages(Folder):
    def catalogue(self, lang: str, mapping: dict[str, str]) -> str:
        import struct

        keys = sorted(mapping)
        ids = b"\x00".join(k.encode() for k in keys) + b"\x00"
        strs = b"\x00".join(mapping[k].encode() for k in keys) + b"\x00"
        n = len(keys)
        start = 7 * 4
        orig = b""
        trans = b""
        o = start + n * 16
        for k in keys:
            b = k.encode()
            orig += struct.pack("II", len(b), o)
            o += len(b) + 1
        for k in keys:
            b = mapping[k].encode()
            trans += struct.pack("II", len(b), o)
            o += len(b) + 1
        data = (
            struct.pack("Iiiiiii", 0x950412DE, 0, n, start, start + n * 8, 0, 0)
            + orig
            + trans
            + ids
            + strs
        )
        d = self.dir / lang / "LC_MESSAGES"
        d.mkdir(parents=True)
        (d / "vilna-cra-clock.mo").write_bytes(data)
        return str(self.dir)

    def test_translated(self):
        loc = self.catalogue("uk", {"CRA Article 14 reporting deadlines (UTC)": "UK TITLE"})
        r = run(
            "deadlines",
            "--kind",
            "incident",
            "--aware",
            "2026-10-20T10:00Z",
            "--now",
            "2026-10-20T11:00Z",
            "--lang",
            "uk",
            "--localedir",
            loc,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(b"UK TITLE", r.stdout)

    def test_translation_with_wrong_placeholders_ignored(self):
        loc = self.catalogue("es", {"Event: {id} ({kind})": "Evento: {idd}"})
        r = run(
            "deadlines",
            "--kind",
            "incident",
            "--aware",
            "2026-10-20T10:00Z",
            "--now",
            "2026-10-20T11:00Z",
            "--lang",
            "es",
            "--localedir",
            loc,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(b"Event: event", r.stdout)

    def test_all_15_accepted(self):
        for lang in cc.LANGUAGES:
            with self.subTest(lang=lang):
                r = run(
                    "deadlines",
                    "--kind",
                    "incident",
                    "--aware",
                    "2026-10-20T10:00Z",
                    "--now",
                    "2026-10-20T11:00Z",
                    "--lang",
                    lang,
                )
                self.assertEqual(r.returncode, 0, r.stderr)

    def test_messages_are_english_keys(self):
        for key, text in cc.M.items():
            with self.subTest(key=key):
                self.assertTrue(text.isascii(), text)


# --- hostile corpus ----------------------------------------------------------------------


class Hostile(Folder):
    def attempt(self, data, command=("list",)):
        f = self.file("h.toml", data)
        r = run(*command, "--events", f, "--now", "2026-10-20T11:00Z", "--json")
        self.assertIn(r.returncode, (0, 1, 2), r.stderr)
        self.assertNotIn(b"Traceback", r.stderr)
        self.assertNotIn(b"Traceback", r.stdout)
        return r

    def test_nul(self):
        r = self.attempt(events(I1).encode() + b"\x00")
        self.assertEqual(r.returncode, 2)
        self.assertIn("NUL", json.loads(r.stdout)["message"])

    def test_bom(self):
        r = self.attempt(b"\xef\xbb\xbf" + events(I1).encode())
        self.assertEqual(r.returncode, 2)
        self.assertIn("byte order mark", json.loads(r.stdout)["message"])

    def test_not_utf8(self):
        self.assertEqual(self.attempt(b"version = 1\n# \xff\xfe\n").returncode, 2)

    def test_long_line(self):
        r = self.attempt("version = 1\n# " + "a" * 10000 + "\n")
        self.assertEqual(r.returncode, 2)
        self.assertIn("longer than", json.loads(r.stdout)["message"])

    def test_huge_file(self):
        r = self.attempt(b"version = 1\n" + b"# padding\n" * 200000)
        self.assertEqual(r.returncode, 2)
        self.assertIn("larger than", json.loads(r.stdout)["message"])

    def test_nesting(self):
        r = self.attempt("version = 1\nx = " + "[" * 50 + "]" * 50 + "\n")
        self.assertEqual(r.returncode, 2)

    def test_brackets_in_strings_are_not_nesting(self):
        r = self.attempt(events(I1) + "# " + "[" * 50 + "\n")
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_repeated_keys(self):
        r = self.attempt(events(I1 + 'aware = "2026-10-21T10:00Z"\n'))
        self.assertEqual(r.returncode, 2)
        self.assertIn("twice", json.loads(r.stdout)["message"])

    def test_repeated_table(self):
        r = self.attempt("version = 1\nversion = 1\n")
        self.assertEqual(r.returncode, 2)
        self.assertIn("twice", json.loads(r.stdout)["message"])

    def test_stdin_too_big(self):
        data = b"version = 1\n" + b"# padding\n" * 200000
        r = run("list", "--events", "-", "--json", stdin=data)
        self.assertEqual(r.returncode, 2)
        self.assertIn("larger than", json.loads(r.stdout)["message"])

    def test_huge_integer(self):
        self.assertEqual(self.attempt("version = " + "9" * 5000 + "\n").returncode, 2)

    def test_broken_toml(self):
        for bad in ("version = \n", "[[events]\n", "version = 1\n[[events]]\nid = 'x", "= 1\n"):
            with self.subTest(bad=bad):
                self.assertEqual(self.attempt(bad).returncode, 2)

    def test_directory(self):
        r = run("list", "--events", str(self.dir))
        self.assertEqual(r.returncode, 2)
        self.assertNotIn(b"Traceback", r.stderr)

    def test_symlink(self):
        target = self.file("real.toml", events(I1))
        link = self.dir / "link.toml"
        link.symlink_to(target)
        r = run("list", "--events", str(link))
        self.assertEqual(r.returncode, 2)

    def test_fifo_does_not_block(self):
        fifo = self.dir / "fifo"
        os.mkfifo(fifo)
        r = run("list", "--events", str(fifo))
        self.assertEqual(r.returncode, 2)

    def test_missing(self):
        r = run("list", "--events", str(self.dir / "nope.toml"))
        self.assertEqual(r.returncode, 2)

    def test_escape_sequences_in_id(self):
        r = self.attempt(
            events('id = "a\\u001b[31m\\u202e"\nkind = "incident"\naware = "2026-10-20T10:00Z"\n')
        )
        self.assertEqual(r.returncode, 1)
        self.assertNotIn(b"\x1b", r.stdout)
        self.assertNotIn("\u202e".encode(), r.stdout)

    def test_control_chars_in_kind(self):
        r = self.attempt(
            events('id = "a"\nkind = "inci\\u0007dent"\naware = "2026-10-20T10:00Z"\n')
        )
        self.assertEqual(r.returncode, 1)
        self.assertNotIn(b"\x07", r.stderr)

    def test_lookalike_digits_in_time(self):
        r = self.attempt(
            events('id = "a"\nkind = "incident"\naware = "\u0662\u0660\u0662\u0666-10-20T10:00Z"\n')
        )
        self.assertEqual(r.returncode, 1)

    def test_far_dates(self):
        for d in (
            "0001-01-01T00:00Z",
            "9999-12-31T23:59Z",
            "2100-12-31T23:59:59-23:59",
            "2000-01-01T00:00+23:59",
        ):
            with self.subTest(d=d):
                r = self.attempt(events(f'id = "a"\nkind = "incident"\naware = "{d}"\n'))
                self.assertIn(r.returncode, (0, 1))

    def test_edge_years_do_not_overflow(self):
        r = self.attempt(events('id = "a"\nkind = "incident"\naware = "2100-12-31T23:59Z"\n'))
        self.assertIn(r.returncode, (0, 1))
        r = self.attempt(
            events(
                'id = "a"\nkind = "vulnerability"\naware = "2100-12-31T00:00Z"\n'
                'fix_available = "2100-12-31T23:00Z"\n'
            )
        )
        self.assertIn(r.returncode, (0, 1))

    def test_many_problems_capped(self):
        body = "".join(
            f'id = "e{i}"\nkind = "bad"\naware = "x"\n\n[[events]]\n' for i in range(700)
        )
        r = self.attempt("version = 1\n[[events]]\n" + body + 'id = "z"\n')
        self.assertEqual(r.returncode, 1)
        self.assertLessEqual(len(json.loads(r.stdout)["problems"]), cc.MAX_PROBLEMS)

    def test_random_bytes(self):
        import random

        rnd = random.Random(185)
        alphabet = b"[]{}=\"'#\n abcXYZ0123456789-:.+TZ_\\"
        for i in range(60):
            data = bytes(rnd.choice(alphabet) for _ in range(rnd.randint(0, 300)))
            with self.subTest(i=i):
                self.attempt(data)

    def test_random_events(self):
        import random

        rnd = random.Random(7)
        pieces = [
            "2026-10-20T10:00Z",
            "2026-02-30",
            "",
            "x",
            "2100-12-31T23:59-23:59",
            "2026-03-29T02:30",
        ]
        for i in range(40):
            body = (
                f'id = "r{i}"\nkind = "{rnd.choice(["incident", "vulnerability", "x"])}"\n'
                f'aware = "{rnd.choice(pieces)}"\n'
                f'timezone = "{rnd.choice(["Europe/Madrid", "UTC", "bad"])}"\n'
            )
            if rnd.random() < 0.5:
                body += f'fix_available = "{rnd.choice(pieces)}"\n'
            with self.subTest(i=i):
                self.attempt(events(body))

    def test_long_argument(self):
        r = run("deadlines", "--kind", "incident", "--aware", "2" * 100000)
        self.assertEqual(r.returncode, 2)
        self.assertNotIn(b"Traceback", r.stderr)

    def test_config_hostile(self):
        for data in (
            b"\x00",
            b"version = [[[[]]]]\n",
            "version = 1\n[early_warning]\nhours = " + "1" * 30 + "\n",
        ):
            with self.subTest(data=data[:20]):
                c = self.file("c.toml", data)
                r = run(
                    "deadlines", "--kind", "incident", "--aware", "2026-10-20T10:00Z", "--config", c
                )
                self.assertIn(r.returncode, (1, 2))
                self.assertNotIn(b"Traceback", r.stderr)

    def test_stdin_closed(self):
        r = subprocess.run(
            [sys.executable, str(TOOL), "list", "--events", "-"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            env={**os.environ, **ON},
            timeout=60,
        )
        self.assertIn(r.returncode, (0, 1, 2))
        self.assertNotIn(b"Traceback", r.stderr)

    def test_no_network_or_writes(self):
        src = TOOL.read_text(encoding="utf-8")
        for word in ("socket", "urllib", "http.client", "smtplib", "subprocess"):
            self.assertNotIn(word, src)
        before = sorted(os.listdir(self.dir))
        f = self.file("ev.toml", events(I1))
        run("list", "--events", f)
        self.assertEqual(sorted(os.listdir(self.dir)), sorted([*before, "ev.toml"]))


class MutationGaps(Folder):
    def test_escape_in_unknown_key_is_escaped_on_stderr(self):
        f = self.file("h.toml", events(I1 + '"\\u001bx\\u202e" = 1\n'))
        r = run("list", "--events", f, "--now", "2026-10-20T11:00Z")
        self.assertEqual(r.returncode, 1)
        self.assertIn(b"unknown_key", r.stderr)
        self.assertNotIn(b"\x1b", r.stderr)
        self.assertNotIn("\u202e".encode(), r.stderr)
        self.assertIn(b"\\u001b", r.stderr)

    def test_long_unknown_key_is_cut(self):
        f = self.file("h.toml", events(I1 + "k" * 300 + " = 1\n"))
        r = run("list", "--events", f, "--now", "2026-10-20T11:00Z")
        self.assertEqual(r.returncode, 1)
        self.assertIn(b"unknown_key", r.stderr)
        self.assertNotIn(b"k" * 100, r.stderr)
        self.assertIn(b"...", r.stderr)

    def test_naive_fake_clock_is_utc(self):
        import contextlib
        import io

        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = cc.main(
                ["deadlines", "--kind", "incident", "--aware", "2026-10-20T10:00Z"],
                env=ON,
                now=datetime.datetime(2026, 10, 20, 11),
            )
        self.assertEqual(code, 0)
        self.assertIn("Now:   2026-10-20T11:00:00Z", out.getvalue())
        # The same through the command line is not possible, so check with a non-UTC TZ:
        # a naive clock value is UTC, not local time.
        r = subprocess.run(
            [
                sys.executable,
                "-c",
                "import datetime, sys; sys.path.insert(0, sys.argv[1]); import cra_clock as cc; "
                "sys.exit(cc.main("
                "['deadlines', '--kind', 'incident', '--aware', '2026-10-20T10:00Z'], "
                "env={'VILNA_CRA_CLOCK': '1'}, now=datetime.datetime(2026, 10, 20, 11)))",
                str(HERE),
            ],
            capture_output=True,
            env={**os.environ, "TZ": "America/New_York"},
            timeout=60,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(b"Now:   2026-10-20T11:00:00Z", r.stdout)

    def test_bad_events_are_not_returned(self):
        f = self.file(
            "e.toml", events(V1, 'id = "bad"\nkind = "nope"\naware = "2026-10-20T10:00Z"\n', I1)
        )
        evs, p = cc.load_events(f)
        self.assertEqual(p.errors, 1)
        self.assertEqual([e.id for e in evs], ["v1", "i1"])

    def test_duplicate_id_event_not_returned_twice(self):
        evs, p = cc.load_events(self.file("e.toml", events(V1, V1)))
        self.assertEqual(p.errors, 1)
        self.assertEqual([e.id for e in evs], ["v1"])

    def test_applies_from_wrong_type(self):
        for raw in ("applies_from = 5\n", "applies_from = true\n", "applies_from = [1]\n"):
            with self.subTest(raw=raw):
                c, p = cc.load_config(self.file("c.toml", "version = 1\n" + raw))
                self.assertIsNone(c.applies_from)
                self.assertIn("bad_date", [x.code for x in p.items])

    def test_shown_unit(self):
        self.assertEqual(cc.shown("a\x1bb\u202ec"), "a\\u001bb\\u202ec")
        self.assertEqual(cc.shown("x" * 70), "x" * 60 + "...")

    def test_zone_names_with_paths(self):
        for z in (
            "../Europe/Madrid",
            "Europe/../Europe/Madrid",
            "/usr/share/zoneinfo/Europe/Madrid",
        ):
            with self.subTest(z=z), self.assertRaises(cc.InputError):
                cc.get_zone(z)

    def test_overlong_time_refused_even_if_valid_shape(self):
        with self.assertRaises(cc.InputError):
            cc.parse_time("2026-10-20T10:00:00." + "1" * 60)


if __name__ == "__main__":
    unittest.main()
