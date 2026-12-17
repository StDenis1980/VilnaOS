#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/grants_calendar.py (D191). All grants are invented, except the
checks on the shipped grants_calendar.toml, which lists public programmes only."""

from __future__ import annotations

import datetime as dt
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from zoneinfo import ZoneInfo

sys.dont_write_bytecode = True
TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))

import grants_calendar as gc  # noqa: E402

TOOL = TOOLS / "grants_calendar.py"
SHIPPED = TOOLS / "grants_calendar.toml"
ON = {**os.environ, "VILNA_GRANTS_CALENDAR": "1"}
OFF = {k: v for k, v in os.environ.items() if k != "VILNA_GRANTS_CALENDAR"}
MAD = ZoneInfo("Europe/Madrid")
RLO = "\u202e"


def grant(
    gid="g1",
    date="2027-03-10",
    time='"12:00"',
    tz='"CET"',
    kind='"application"',
    status='"draft"',
    extra="",
):
    return (
        f'[[grant]]\nid = "{gid}"\nprogram = "Example fund {gid}"\n'
        f'url = "https://example.invalid/{gid}"\ndate = {date}\ntime = {time}\n'
        f'timezone = {tz}\nkind = {kind}\nstatus = {status}\nnote = "made up"\n{extra}\n'
    )


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, text, name="cal.toml"):
        p = self.dir / name
        if isinstance(text, bytes):
            p.write_bytes(text)
        else:
            p.write_text(text, encoding="utf-8")
        return p

    def run_tool(self, path, *args, env=None, cwd=None):
        proc = subprocess.run(
            [sys.executable, str(TOOL), str(path), *args],
            capture_output=True,
            text=True,
            env=ON if env is None else env,
            timeout=60,
            cwd=cwd or self.dir,
        )
        return proc.returncode, proc.stdout, proc.stderr

    def ics(self, text, *args):
        code, out, err = self.run_tool(self.write(text), "--stdout", "--today", "2026-12-01", *args)
        return code, out.replace("\r\n", "\n"), err

    def triggers(self, ics):
        out = []
        for line in ics.splitlines():
            if line.startswith("TRIGGER;VALUE=DATE-TIME:"):
                stamp = line.split(":", 1)[1]
                moment = dt.datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").replace(tzinfo=dt.UTC)
                out.append(moment.astimezone(MAD))
        return out


class Sunset(Base):
    def test_valencia_winter_sunset(self):
        s = gc.sunset_local(dt.date(2026, 12, 18), gc.Place())
        self.assertEqual(s.strftime("%H:%M"), "17:39")

    def test_valencia_summer_sunset(self):
        s = gc.sunset_local(dt.date(2026, 6, 19), gc.Place())
        self.assertEqual(s.strftime("%H:%M"), "21:31")

    def test_london_equinox(self):
        p = gc.Place("London", 51.5074, -0.1278, "Europe/London")
        s = gc.sunset_local(dt.date(2026, 3, 20), p)
        self.assertTrue("18:05" <= s.strftime("%H:%M") <= "18:20", s)

    def test_polar_night_has_no_sunset(self):
        p = gc.Place("North", 80.0, 15.0, "UTC")
        self.assertIsNone(gc.sunset_local(dt.date(2026, 12, 21), p))
        moment = dt.datetime(2026, 12, 18, 20, 0, tzinfo=MAD)
        self.assertIsNone(gc.in_shabbat(moment, p, 30))

    def test_window_has_margin(self):
        start, end = gc.shabbat_window(dt.date(2026, 12, 18), gc.Place(), 30)
        self.assertEqual(start.strftime("%H:%M"), "17:09")
        self.assertEqual(end.strftime("%H:%M"), "18:09")
        start0, _ = gc.shabbat_window(dt.date(2026, 12, 18), gc.Place(), 0)
        self.assertEqual(start0.strftime("%H:%M"), "17:39")

    def test_inside_and_outside(self):
        p = gc.Place()
        cases = [
            (dt.datetime(2026, 12, 18, 17, 0, tzinfo=MAD), False),
            (dt.datetime(2026, 12, 18, 17, 10, tzinfo=MAD), True),
            (dt.datetime(2026, 12, 19, 18, 0, tzinfo=MAD), True),
            (dt.datetime(2026, 12, 19, 18, 20, tzinfo=MAD), False),
            (dt.datetime(2026, 12, 17, 20, 0, tzinfo=MAD), False),
            (dt.datetime(2026, 12, 20, 10, 0, tzinfo=MAD), False),
        ]
        for moment, inside in cases:
            with self.subTest(moment=moment):
                self.assertEqual(gc.in_shabbat(moment, p, 30) is not None, inside)

    def test_other_zone_input(self):
        # Saturday 18:00 in New York is Sunday in Valencia.
        ny = dt.datetime(2026, 12, 19, 18, 0, tzinfo=ZoneInfo("America/New_York"))
        self.assertIsNone(gc.in_shabbat(ny, gc.Place(), 30))
        ny = dt.datetime(2026, 12, 19, 11, 0, tzinfo=ZoneInfo("America/New_York"))
        self.assertIsNotNone(gc.in_shabbat(ny, gc.Place(), 30))

    def test_move_before(self):
        p = gc.Place()
        moment = dt.datetime(2026, 12, 19, 12, 0, tzinfo=MAD)
        moved, flag = gc.move_before_shabbat(moment, p, 30)
        self.assertTrue(flag)
        self.assertEqual(moved.strftime("%Y-%m-%d %H:%M"), "2026-12-18 17:08")
        same, flag = gc.move_before_shabbat(dt.datetime(2026, 12, 17, 12, 0, tzinfo=MAD), p, 30)
        self.assertFalse(flag)
        self.assertEqual(same.hour, 12)


class Reminders(Base):
    def test_no_reminder_in_shabbat_over_a_year(self):
        rows = []
        day = dt.date(2027, 1, 1)
        for i in range(365):
            for hour in ("09:00", "18:30", "23:59"):
                rows.append(grant(f"d{i}-{hour[:2]}", str(day + dt.timedelta(days=i)), f'"{hour}"'))
        code, ics, err = self.ics("".join(rows), "--remind", "7,3,1,0")
        self.assertIn(code, (0, 1), err)
        trig = self.triggers(ics)
        self.assertEqual(len(trig), 365 * 3 * 4)
        bad = [t for t in trig if gc.in_shabbat(t, gc.Place(), 30) is not None]
        self.assertEqual(bad, [])

    def test_reminder_moved_earlier(self):
        # deadline Sunday 2027-01-03 12:00 CET; 1 day before is Saturday.
        code, ics, err = self.ics(grant(date="2027-01-03"), "--remind", "1")
        trig = self.triggers(ics)
        self.assertEqual(trig[0].strftime("%Y-%m-%d %H:%M"), "2027-01-01 17:16")
        self.assertIn("moved before Shabbat", ics)

    def test_reminder_not_moved(self):
        code, ics, err = self.ics(grant(date="2027-01-06"), "--remind", "1")
        self.assertEqual(self.triggers(ics)[0].strftime("%Y-%m-%d %H:%M"), "2027-01-05 12:00")
        self.assertNotIn("moved before Shabbat", ics)

    def test_location_changes_window(self):
        text = (
            '[calendar]\nplace = "Jerusalem"\nlatitude = 31.77\nlongitude = 35.21\n'
            'timezone = "Asia/Jerusalem"\n' + grant(date="2027-01-03")
        )
        code, ics, err = self.ics(text, "--remind", "1")
        trig = self.triggers(ics)
        self.assertEqual(len(trig), 1)
        jer = gc.Place("Jerusalem", 31.77, 35.21, "Asia/Jerusalem")
        self.assertIsNone(gc.in_shabbat(trig[0], jer, 30))

    def test_cli_location(self):
        code, ics, err = self.ics(
            grant(date="2027-01-06"),
            "--lat",
            "40.7",
            "--lon",
            "-74.0",
            "--tz",
            "America/New_York",
            "--place",
            "New York",
        )
        self.assertEqual(code, 0, err)

    def test_margin_option(self):
        code, out, err = self.run_tool(self.write(grant()), "--check", "--margin", "0")
        self.assertIn("margin 0 min", out)
        for bad in ("-1", "241"):
            code, _, err = self.run_tool(self.write(grant()), "--check", "--margin", bad)
            self.assertEqual(code, 2)

    def test_remind_option_bad(self):
        for bad in ("a", "-1", "400", ",", "1,2,3,4,5,6,7,8,9,10,11"):
            with self.subTest(bad=bad):
                code, _, err = self.run_tool(self.write(grant()), "--check", "--remind", bad)
                self.assertEqual(code, 2)

    def test_deadline_on_shabbat_marked_not_moved(self):
        code, ics, err = self.ics(grant(date="2027-01-02", time='"12:00"'))
        self.assertEqual(code, 1)
        self.assertIn("(attention: Shabbat)", ics)
        self.assertIn("DTSTART:20270102T110000Z", ics)


class Checks(Base):
    def test_past_draft_warning(self):
        code, out, _ = self.run_tool(
            self.write(grant(date="2026-11-01")), "--check", "--today", "2026-12-01"
        )
        self.assertEqual(code, 1)
        self.assertIn("in the past", out)

    def test_past_submitted_no_warning(self):
        code, out, _ = self.run_tool(
            self.write(grant(date="2026-11-01", status='"подано"')),
            "--check",
            "--today",
            "2026-12-01",
        )
        self.assertEqual(code, 0, out)

    def test_same_day(self):
        code, out, _ = self.run_tool(
            self.write(grant("a") + grant("b", time='"15:00"')), "--check", "--today", "2026-12-01"
        )
        self.assertEqual(code, 1)
        self.assertIn("2 deadlines on the same day: a, b", out)

    def test_pt_and_cet_both(self):
        code, out, _ = self.run_tool(
            self.write(grant(date="2027-03-12", time='"23:59"', tz='"PT"')),
            "--check",
            "--today",
            "2026-12-01",
        )
        self.assertIn("2027-03-12 23:59 PT (2027-03-13 08:59 CET, Valencia)", out)

    def test_unknown_time_all_day(self):
        code, ics, err = self.ics(grant(time='"unknown"'))
        self.assertIn("DTSTART;VALUE=DATE:20270310", ics)
        self.assertIn("DTEND;VALUE=DATE:20270311", ics)

    def test_unknown_date_skipped(self):
        code, out, _ = self.run_tool(
            self.write(grant() + grant("u", date='"unknown"')), "--check", "--today", "2026-12-01"
        )
        self.assertIn("skipped\tu: date unknown", out)
        self.assertIn("1 deadlines", out)

    def test_languages_of_kind_and_status(self):
        for kind, status in (
            ('"заявка"', '"чернетка"'),
            ('"solicitud"', '"borrador"'),
            ('"рішення"', '"чекаємо"'),
            ('"informe"', '"rechazada"'),
            ('"LOI"', '"submitted"'),
            ('"report"', '"rejected"'),
        ):
            with self.subTest(kind=kind):
                code, out, err = self.run_tool(
                    self.write(grant(kind=kind, status=status)), "--check", "--today", "2026-12-01"
                )
                self.assertIn(code, (0, 1), err)

    def test_empty_calendar(self):
        code, ics, err = self.ics("")
        self.assertEqual(code, 0, err)
        self.assertIn("BEGIN:VCALENDAR", ics)
        self.assertNotIn("BEGIN:VEVENT", ics)

    def test_shipped_toml(self):
        code, out, err = self.run_tool(SHIPPED, "--check", "--today", "2026-12-01")
        self.assertIn(code, (0, 1), err)
        self.assertIn("NLnet CodeSupply", out)
        text = SHIPPED.read_text(encoding="utf-8")
        for word in ("€", "$", "budget"):
            self.assertNotIn(word, text)


class IcsFormat(Base):
    def test_structure_and_crlf(self):
        p = self.write(grant())
        code, out, err = self.run_tool(p, "--stdout", "--today", "2026-12-01")
        self.assertEqual(code, 0, err)
        self.assertTrue(out.startswith("BEGIN:VCALENDAR\n"))
        self.assertTrue(out.endswith("END:VCALENDAR\n"))
        self.assertEqual(out.count("BEGIN:VALARM"), 2)
        self.assertNotIn("\r", out)
        self.assertIn("UID:g1.grants-calendar", out)

    def test_folding_75_octets(self):
        text = grant().replace('program = "Example fund g1"', 'program = "' + "я" * 120 + '"')
        p = self.write(text)
        code, out, _ = self.run_tool(p, "--stdout", "--today", "2026-12-01")
        for line in out.splitlines():
            self.assertLessEqual(len(line.encode("utf-8")), 75)
        unfolded = out.replace("\n ", "")
        self.assertIn("я" * 120, unfolded)

    def test_escaping(self):
        text = grant().replace('note = "made up"', 'note = "a, b; c \\\\ d"')
        code, ics, _ = self.ics(text)
        self.assertIn("a\\, b\\; c \\\\ d", ics)

    def test_description_lines(self):
        code, ics, _ = self.ics(grant())
        self.assertIn("\\nStatus: draft\\n", ics)

    def test_output_file(self):
        p = self.write(grant())
        code, out, err = self.run_tool(p, "-o", str(self.dir / "x.ics"), "--today", "2026-12-01")
        self.assertEqual(code, 0, err)
        self.assertTrue((self.dir / "x.ics").read_bytes().startswith(b"BEGIN:VCALENDAR\r\n"))
        code, out, err = self.run_tool(p, "--today", "2026-12-01")
        self.assertTrue((self.dir / "grants.ics").exists())

    def test_cannot_write(self):
        code, _, err = self.run_tool(self.write(grant()), "-o", str(self.dir / "nodir" / "x.ics"))
        self.assertEqual(code, 2)
        self.assertIn("cannot write", err)


class Hostile(Base):
    def bad(self, text, word=None):
        code, out, err = self.run_tool(self.write(text), "--check")
        self.assertEqual(code, 2, err)
        if word:
            self.assertIn(word, err)

    def test_bad_toml(self):
        self.bad("[[grant]\n", "TOML")
        self.bad("a = 1\na = 2\n", "TOML")

    def test_nul_and_not_utf8(self):
        code, _, err = self.run_tool(self.write(b"a = '\x00'\n"))
        self.assertEqual(code, 2)
        self.assertIn("NUL", err)
        code, _, err = self.run_tool(self.write(b"\xff\xfe"))
        self.assertEqual(code, 2)
        self.assertIn("UTF-8", err)

    def test_too_big(self):
        code, _, err = self.run_tool(self.write(b"#" + b"x" * (gc.MAX_BYTES + 5)))
        self.assertEqual(code, 2)
        self.assertIn("larger", err)

    def test_symlink_folder_fifo_missing(self):
        target = self.write(grant())
        link = self.dir / "link.toml"
        link.symlink_to(target)
        self.assertEqual(self.run_tool(link)[0], 2)
        self.assertEqual(self.run_tool(self.dir)[0], 2)
        fifo = self.dir / "fifo"
        os.mkfifo(fifo)
        self.assertEqual(self.run_tool(fifo)[0], 2)
        code, _, err = self.run_tool(self.dir / "none.toml")
        self.assertEqual(code, 2)
        self.assertIn("no such file", err)

    def test_bad_entries(self):
        cases = {
            grant(extra="budget = 1"): "unknown field",
            grant(gid="bad id"): "id must",
            grant(date="2027-02-30"): "TOML",
            grant(date='"2027-13-01"'): "real date",
            grant(date='"yesterday"'): "YYYY-MM-DD",
            grant(date="2027-03-10T10:00:00"): "without a time",
            grant(time='"25:00"'): "real time",
            grant(time='"noon"'): "HH:MM",
            grant(tz='"Mars/Base"'): "time zone",
            grant(kind='"party"'): "kind",
            grant(status='"maybe"'): "status",
            grant() + grant(): "twice",
            "grant = 3\n": "list of tables",
            "other = 1\n": "top-level",
            "[calendar]\nlatitude = 80\n": "out of range",
            '[calendar]\nlatitude = "x"\n': "out of range",
            '[calendar]\ntimezone = "Nowhere/Land"\n': "time zone",
            "[calendar]\nmargin_minutes = 999\n": "margin",
            "[calendar]\nremind_days = [true]\n": "remind_days",
            "[calendar]\nfoo = 1\n": "unknown field",
            "calendar = 3\n": "not a table",
            grant().replace(
                'url = "https://example.invalid/g1"', 'url = "http://example.invalid"'
            ): "https",
            grant().replace('program = "Example fund g1"', "program = 4"): "not text",
            grant().replace('program = "Example fund g1"\n', ""): "no program",
            grant().replace('id = "g1"\n', ""): "no id",
        }
        for text, word in cases.items():
            with self.subTest(word=word):
                self.bad(text, word)

    def test_long_text(self):
        self.bad(grant().replace('note = "made up"', 'note = "' + "x" * 501 + '"'), "longer")

    def test_too_many(self):
        self.bad("".join(grant(f"g{i}") for i in range(gc.MAX_ENTRIES + 1)), "more than")

    def test_bidi_and_controls_in_output(self):
        text = grant().replace('program = "Example fund g1"', f'program = "Fund{RLO}exe"')
        bell = grant().replace('program = "Example fund g1"', 'program = "Fund\x07"')
        code, _, err = self.run_tool(self.write(bell), "--check")
        self.assertEqual(code, 2)
        code, ics, err = self.ics(text)
        self.assertNotIn(RLO, ics)
        self.assertNotIn("\x07", ics)
        p = self.write(text)
        code, out, err = self.run_tool(p, "--check", "--today", "2026-12-01")
        self.assertNotIn(RLO, out)
        self.assertIn("\\u202e", out)

    def test_bidi_in_error(self):
        code, _, err = self.run_tool(self.write(grant(tz=f'"x{RLO}y"')), "--check")
        self.assertEqual(code, 2)
        self.assertNotIn(RLO, err)

    def test_deep_nesting(self):
        self.bad("a = " + "[" * 2000 + "]" * 2000 + "\n")

    def test_bom(self):
        code, out, err = self.run_tool(
            self.write("\ufeff" + grant()), "--check", "--today", "2026-12-01"
        )
        self.assertEqual(code, 0, err)

    def test_missing_date_message(self):
        self.bad(grant().replace("date = 2027-03-10\n", ""), "no date")

    def test_time_not_text(self):
        self.bad(grant(time="12"), "time must be HH:MM")

    def test_latitude_bool(self):
        self.bad("[calendar]\nlatitude = true\n", "out of range")

    def test_margin_in_file_range(self):
        self.bad("[calendar]\nmargin_minutes = 300\n", "margin")
        self.bad("[calendar]\nmargin_minutes = -1\n", "margin")

    def test_unknown_time_reminder_at_end_of_day(self):
        code, ics, err = self.ics(grant(date="2027-01-06", time='"unknown"'), "--remind", "1")
        self.assertEqual(self.triggers(ics)[0].strftime("%Y-%m-%d %H:%M"), "2027-01-05 23:59")


class CommandLine(Base):
    def test_flag_off(self):
        code, out, err = self.run_tool(self.write(grant()), env=OFF)
        self.assertEqual(code, 2)
        self.assertIn("switched off", err)
        code, _, _ = self.run_tool(self.write(grant()), env={**OFF, "VILNA_GRANTS_CALENDAR": "0"})
        self.assertEqual(code, 2)

    def test_flag_values(self):
        for v, on in (("1", True), ("true", True), ("YES", True), ("on", True), ("no", False)):
            self.assertEqual(gc.enabled({"VILNA_GRANTS_CALENDAR": v}), on)
        self.assertFalse(gc.enabled({}))

    def test_help(self):
        proc = subprocess.run(
            [sys.executable, str(TOOL), "--help"],
            capture_output=True,
            text=True,
            env=OFF,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0)

    def test_wrong_calls(self):
        p = self.write(grant())
        for args in (
            ["--bogus"],
            ["--check", "--stdout"],
            ["--today", "1.2.2027"],
            ["--today", "2027-02-30"],
            ["--lat", "90"],
            ["--lon", "200"],
            ["--tz", "Nowhere/Land"],
            ["x", "y"],
        ):
            with self.subTest(args=args):
                code, _, _ = self.run_tool(p, *args)
                self.assertEqual(code, 2)

    def test_default_file(self):
        proc = subprocess.run(
            [sys.executable, str(TOOL), "--check", "--today", "2026-12-01"],
            capture_output=True,
            text=True,
            env=ON,
            timeout=30,
            cwd=self.dir,
        )
        self.assertIn(proc.returncode, (0, 1))
        self.assertIn("Grants calendar", proc.stdout)

    def test_translator(self):
        self.assertEqual(gc.Translator("uk", str(self.dir))("abc"), "abc")

    def test_no_network(self):
        src = TOOL.read_text(encoding="utf-8")
        for word in ("subprocess", "urllib", "socket", "http.client", "import requests"):
            self.assertNotIn(word, src)


if __name__ == "__main__":
    unittest.main()
