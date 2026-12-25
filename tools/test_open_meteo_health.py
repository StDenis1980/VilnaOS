#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/open_meteo_health.py (saved Open-Meteo responses against fixtures).

Every fixture is built in a temporary directory. The payloads follow the
shapes in mcp/weather/tests/test_client.py: an invented town "Neriva" and
invented figures, not a real place or a real reading. No network, no root.

Run: python3 tools/test_open_meteo_health.py
"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import os
import socket
import sys
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import open_meteo_health as omh  # noqa: E402  (after sys.path.insert above)

ZONE = "Europe/Madrid"
NOW_TIME = "2027-03-10T15:00"
DATES = [f"2027-03-{d:02d}" for d in range(10, 17)]
# 15:30 local time (UTC+1) on the day of the reading.
CHECK_NOW = "2027-03-10T15:30:00+01:00"


def forecast(**over):
    data = {
        "latitude": 41.25,
        "longitude": 2.08,
        "generationtime_ms": 0.42,
        "utc_offset_seconds": 3600,
        "timezone": ZONE,
        "timezone_abbreviation": "CET",
        "elevation": 12.0,
        "current_units": {
            "time": "iso8601",
            "interval": "seconds",
            "temperature_2m": "°C",
            "apparent_temperature": "°C",
            "relative_humidity_2m": "%",
            "precipitation": "mm",
            "weather_code": "wmo code",
            "wind_speed_10m": "km/h",
        },
        "current": {
            "time": NOW_TIME,
            "interval": 900,
            "temperature_2m": 18.4,
            "apparent_temperature": 17.1,
            "relative_humidity_2m": 60,
            "precipitation": 0.2,
            "weather_code": 2,
            "wind_speed_10m": 12.5,
        },
        "daily_units": {
            "time": "iso8601",
            "temperature_2m_min": "°C",
            "temperature_2m_max": "°C",
            "precipitation_sum": "mm",
            "wind_speed_10m_max": "km/h",
        },
        "daily": {
            "time": list(DATES),
            "temperature_2m_min": [11.0 + i * 0.1 for i in range(7)],
            "temperature_2m_max": [19.2 + i * 0.1 for i in range(7)],
            "apparent_temperature_min": [10.1 + i * 0.1 for i in range(7)],
            "apparent_temperature_max": [18.0 + i * 0.1 for i in range(7)],
            "precipitation_sum": [0.0, 1.2, 0.4, 0.0, 3.5, 0.0, 0.1],
            "weather_code": [2, 61, 3, 0, 63, 1, 2],
            "wind_speed_10m_max": [12.0 + i for i in range(7)],
            "precipitation_probability_max": [10, 60, 20, 0, 70, 5, 10],
        },
    }
    data.update(over)
    return data


def with_hourly(data):
    data = copy.deepcopy(data)
    hours = [f"2027-03-10T{h:02d}:00" for h in range(24)]
    data["hourly"] = {
        "time": hours,
        "temperature_2m": [10.0 + h * 0.3 for h in range(24)],
        "wind_speed_10m": [8.0 + h * 0.1 for h in range(24)],
        "surface_pressure": [1013.0] * 24,
        "wind_direction_10m": [350] * 24,
        "weather_code": [1] * 24,
    }
    data["hourly_units"] = {"temperature_2m": "°C", "surface_pressure": "hPa"}
    return data


def geocoding(rows=None):
    if rows is None:
        rows = [
            {
                "id": 1,
                "name": "Neriva",
                "latitude": 41.3,
                "longitude": 2.1,
                "country": "Spain",
                "country_code": "ES",
                "admin1": "Neriva Coast",
                "population": 12000,
                "timezone": ZONE,
            },
            {
                "id": 2,
                "name": "Neriva",
                "latitude": 10.0,
                "longitude": 20.0,
                "country_code": "XX",
                "population": 300,
            },
        ]
    return {"results": rows, "generationtime_ms": 0.3}


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self._env = os.environ.pop(omh.ENV_FLAG, None)

    def tearDown(self) -> None:
        if self._env is not None:
            os.environ[omh.ENV_FLAG] = self._env
        else:
            os.environ.pop(omh.ENV_FLAG, None)
        self._tmp.cleanup()

    def write(self, name: str, data, raw: bytes | None = None) -> Path:
        path = self.tmp / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if raw is not None:
            path.write_bytes(raw)
        else:
            path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return path

    def run_tool(self, *args: str, enable: bool = True):
        out, err = io.StringIO(), io.StringIO()
        argv = (["--enable"] if enable else []) + [str(a) for a in args]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = omh.main(argv)
            except SystemExit as exc:
                code = int(exc.code or 0)
        return code, out.getvalue(), err.getvalue()

    def check(
        self, cand, ref, *extra: str, cand_raw: bytes | None = None, ref_raw: bytes | None = None
    ):
        c = self.write("cand/x.json", cand, cand_raw)
        r = self.write("ref/x.json", ref, ref_raw)
        code, out, err = self.run_tool(c, r, "--format", "json", *extra)
        data = json.loads(out) if out.strip() else None
        return code, data, err

    def issues(self, data, level=None, check=None):
        found = []
        for res in data["results"]:
            for issue in res["issues"]:
                if (level is None or issue["level"] == level) and (
                    check is None or issue["check"] == check
                ):
                    found.append(issue)
        return found

    def wheres(self, data, level=None, check=None):
        return [i["where"] for i in self.issues(data, level, check)]


class Healthy(Base):
    def test_identical_forecast_is_healthy(self) -> None:
        code, data, _ = self.check(forecast(), forecast())
        self.assertEqual(code, 0)
        self.assertTrue(data["healthy"])
        self.assertEqual(data["errors"], 0)
        self.assertGreater(data["results"][0]["compared_values"], 40)

    def test_small_differences_within_thresholds(self) -> None:
        cand = forecast()
        cand["current"]["temperature_2m"] = 20.0
        cand["daily"]["wind_speed_10m_max"][3] += 10
        code, data, _ = self.check(cand, forecast())
        self.assertEqual(code, 0)
        self.assertAlmostEqual(data["results"][0]["max_differences"]["temperature"], 1.6)

    def test_hourly_and_current_only_payloads(self) -> None:
        code, _, _ = self.check(with_hourly(forecast()), with_hourly(forecast()))
        self.assertEqual(code, 0)
        now_only = forecast()
        del now_only["daily"]
        code, data, _ = self.check(now_only, copy.deepcopy(now_only))
        self.assertEqual(code, 0, data)

    def test_identical_geocoding_is_healthy(self) -> None:
        code, data, _ = self.check(geocoding(), geocoding())
        self.assertEqual(code, 0)
        self.assertEqual(data["results"][0]["kind"], "geocoding")

    def test_both_geocoding_without_results(self) -> None:
        code, _, _ = self.check({"generationtime_ms": 0.2}, {"generationtime_ms": 0.3})
        self.assertEqual(code, 0)


class FlagsAndCli(Base):
    def test_off_by_default(self) -> None:
        c = self.write("c.json", forecast())
        code, out, err = self.run_tool(c, c, enable=False)
        self.assertEqual(code, 2)
        self.assertIn("off", err)
        self.assertEqual(out, "")

    def test_env_flag_turns_it_on(self) -> None:
        c = self.write("c.json", forecast())
        os.environ[omh.ENV_FLAG] = "1"
        code, _, _ = self.run_tool(c, c, enable=False)
        self.assertEqual(code, 0)
        os.environ[omh.ENV_FLAG] = "true"
        code, _, _ = self.run_tool(c, c, enable=False)
        self.assertEqual(code, 2)

    def test_missing_arguments(self) -> None:
        code, _, err = self.run_tool()
        self.assertEqual(code, 2)
        self.assertIn("candidate", err)

    def test_unknown_option(self) -> None:
        code, _, _ = self.run_tool("--no-such-option")
        self.assertEqual(code, 2)

    def test_bad_format(self) -> None:
        c = self.write("c.json", forecast())
        code, _, _ = self.run_tool(c, c, "--format", "xml")
        self.assertEqual(code, 2)

    def test_missing_file(self) -> None:
        c = self.write("c.json", forecast())
        code, _, err = self.run_tool(c, self.tmp / "absent.json")
        self.assertEqual(code, 2)
        self.assertIn("does not exist", err)

    def test_bad_limits(self) -> None:
        c = self.write("c.json", forecast())
        for args in (
            ["--temperature", "-1"],
            ["--temperature", "nan"],
            ["--wind", "inf"],
            ["--days", "17"],
            ["--days", "-2"],
            ["--now", "2027-03-10T15:30:00"],
            ["--now", "yesterday"],
        ):
            with self.subTest(args=args):
                code, _, _ = self.run_tool(c, c, *args)
                self.assertEqual(code, 2)

    def test_help_exits_zero(self) -> None:
        code, out, _ = self.run_tool("--help", enable=False)
        self.assertEqual(code, 0)
        self.assertIn("--enable", out)

    def test_text_and_markdown_reports(self) -> None:
        cand = forecast()
        cand["current"]["temperature_2m"] = 30.0
        c = self.write("c.json", cand)
        r = self.write("r.json", forecast())
        code, out, _ = self.run_tool(c, r)
        self.assertEqual(code, 1)
        self.assertIn("error: [discrepancy] current.temperature_2m", out)
        self.assertIn("not healthy", out)
        code, out, _ = self.run_tool(c, r, "--format", "markdown")
        self.assertEqual(code, 1)
        self.assertTrue(out.startswith("# Open-Meteo health report"))
        self.assertIn("| error | discrepancy | current.temperature_2m |", out)

    def test_strict_makes_warnings_fail(self) -> None:
        cand = forecast()
        del cand["current"]["relative_humidity_2m"]
        code, data, _ = self.check(cand, forecast())
        self.assertEqual(code, 0)
        self.assertEqual(data["warnings"], 1)
        code, data, _ = self.check(cand, forecast(), "--strict")
        self.assertEqual(code, 1)
        self.assertFalse(data["healthy"])


class MissingFields(Base):
    def test_each_required_current_field_missing(self) -> None:
        for name in ("time",) + omh.CURRENT_REQUIRED:
            with self.subTest(name=name):
                cand = forecast()
                del cand["current"][name]
                code, data, _ = self.check(cand, forecast())
                self.assertEqual(code, 1)
                self.assertIn(f"candidate.current.{name}", self.wheres(data, "error"))

    def test_each_required_daily_field_missing(self) -> None:
        for name in ("time",) + omh.DAILY_REQUIRED:
            with self.subTest(name=name):
                cand = forecast()
                del cand["daily"][name]
                code, data, _ = self.check(cand, forecast())
                self.assertEqual(code, 1)
                self.assertIn(f"candidate.daily.{name}", self.wheres(data, "error"))

    def test_null_string_bool_values(self) -> None:
        for value in (None, "18.4", True, [18.4]):
            with self.subTest(value=value):
                cand = forecast()
                cand["current"]["temperature_2m"] = value
                code, _, _ = self.check(cand, forecast())
                self.assertEqual(code, 1)

    def test_null_inside_daily_column(self) -> None:
        cand = forecast()
        cand["daily"]["precipitation_sum"][2] = None
        code, data, _ = self.check(cand, forecast())
        self.assertEqual(code, 1)
        self.assertIn("is null", self.issues(data, "error")[0]["message"])

    def test_timezone_missing_or_wrong(self) -> None:
        for value in (None, "", 5):
            with self.subTest(value=value):
                cand = forecast(timezone=value)
                code, data, _ = self.check(cand, forecast())
                self.assertEqual(code, 1)
                self.assertIn("timezone", self.wheres(data, "error"))

    def test_blocks_missing(self) -> None:
        cand = forecast()
        del cand["current"]
        code, data, _ = self.check(cand, forecast())
        self.assertEqual(code, 1)
        self.assertIn("current", self.wheres(data, "error"))
        cand = forecast()
        del cand["daily"]
        code, data, _ = self.check(cand, forecast())
        self.assertEqual(code, 1)
        self.assertIn("daily", self.wheres(data, "error"))

    def test_blocks_of_wrong_type_and_empty(self) -> None:
        for block, value in (("current", []), ("daily", "x"), ("daily", {"time": []})):
            with self.subTest(block=block, value=value):
                cand = forecast()
                cand[block] = value
                code, _, _ = self.check(cand, forecast())
                self.assertEqual(code, 1)

    def test_array_length_mismatch(self) -> None:
        cand = forecast()
        cand["daily"]["temperature_2m_max"] = cand["daily"]["temperature_2m_max"][:-1]
        code, data, _ = self.check(cand, forecast())
        self.assertEqual(code, 1)
        self.assertIn("6 values for 7 times", json.dumps(data))

    def test_days_option(self) -> None:
        code, _, _ = self.check(forecast(), forecast(), "--days", "7")
        self.assertEqual(code, 0)
        cand = forecast()
        for key, value in cand["daily"].items():
            cand["daily"][key] = value[:5]
        ref = copy.deepcopy(cand)
        code, data, _ = self.check(cand, ref, "--days", "7")
        self.assertEqual(code, 1)
        self.assertIn("5 days, 7 asked for", json.dumps(data))

    def test_daily_dates_out_of_order_or_gapped(self) -> None:
        cand = forecast()
        cand["daily"]["time"][3] = "2027-03-20"
        code, data, _ = self.check(cand, forecast())
        self.assertEqual(code, 1)
        self.assertIn("not evenly spaced", json.dumps(data))
        cand = forecast()
        cand["daily"]["time"][1] = "15.03.2027"
        code, _, _ = self.check(cand, forecast())
        self.assertEqual(code, 1)

    def test_out_of_range_and_unknown_code(self) -> None:
        cand = forecast()
        cand["current"]["temperature_2m"] = 250.0
        code, data, _ = self.check(cand, forecast())
        self.assertEqual(code, 1)
        self.assertIn("outside", json.dumps(data))
        cand = forecast()
        cand["current"]["weather_code"] = 42
        code, _, _ = self.check(cand, forecast())
        self.assertEqual(code, 1)
        cand = forecast()
        cand["current"]["weather_code"] = 2.5
        code, _, _ = self.check(cand, forecast())
        self.assertEqual(code, 1)
        cand = forecast()
        cand["daily"]["wind_speed_10m_max"][0] = -3
        code, _, _ = self.check(cand, forecast())
        self.assertEqual(code, 1)

    def test_optional_fields_lost_are_warnings(self) -> None:
        cand = forecast()
        del cand["daily"]["precipitation_probability_max"]
        code, data, _ = self.check(cand, forecast())
        self.assertEqual(code, 0)
        self.assertIn("candidate.daily.precipitation_probability_max", self.wheres(data, "warning"))
        cand = forecast()
        cand["daily"]["precipitation_probability_max"] = [None] * 7
        code, data, _ = self.check(cand, forecast())
        self.assertEqual(code, 0)
        self.assertIn("all null", json.dumps(data))

    def test_optional_bad_value_is_warning(self) -> None:
        cand = forecast()
        cand["current"]["relative_humidity_2m"] = "sixty"
        code, data, _ = self.check(cand, forecast())
        self.assertEqual(code, 0)
        self.assertIn("candidate.current.relative_humidity_2m", self.wheres(data, "warning"))

    def test_reference_problems_are_warnings(self) -> None:
        ref = forecast()
        del ref["current"]["temperature_2m"]
        code, data, _ = self.check(forecast(), ref)
        self.assertEqual(code, 0)
        self.assertIn("reference.current.temperature_2m", self.wheres(data, "warning"))

    def test_utc_offset_invalid(self) -> None:
        cand = forecast(utc_offset_seconds="3600")
        code, data, _ = self.check(cand, forecast())
        self.assertEqual(code, 1)
        self.assertIn("utc_offset_seconds", self.wheres(data, "error"))

    def test_hourly_problems_are_warnings(self) -> None:
        ref = with_hourly(forecast())
        cand = with_hourly(forecast())
        cand["hourly"]["temperature_2m"][5] = None
        code, data, _ = self.check(cand, ref)
        self.assertEqual(code, 0)
        self.assertIn("candidate.hourly.temperature_2m", self.wheres(data, "warning"))
        cand = forecast()
        code, data, _ = self.check(cand, ref)
        self.assertEqual(code, 0)
        self.assertIn("hourly", self.wheres(data, "warning"))


class InputProblems(Base):
    def test_error_payload(self) -> None:
        code, data, _ = self.check(
            {"error": True, "reason": "Latitude must be in range"}, forecast()
        )
        self.assertEqual(code, 1)
        self.assertIn("Open-Meteo error: Latitude must be in range", json.dumps(data))
        code, _, _ = self.check(forecast(), {"error": True, "reason": "x"})
        self.assertEqual(code, 1)

    def test_not_json_and_top_level_array(self) -> None:
        code, data, _ = self.check(None, forecast(), cand_raw=b"{not json")
        self.assertEqual(code, 1)
        self.assertIn("not valid JSON", json.dumps(data))
        code, data, _ = self.check(None, forecast(), cand_raw=b"[1, 2]")
        self.assertEqual(code, 1)
        self.assertIn("not a JSON object", json.dumps(data))
        code, data, _ = self.check(None, forecast(), cand_raw=b"")
        self.assertEqual(code, 1)

    def test_non_utf8(self) -> None:
        code, data, _ = self.check(None, forecast(), cand_raw=b'{"timezone": "\xff\xfe"}')
        self.assertEqual(code, 1)
        self.assertIn("not UTF-8", json.dumps(data))

    def test_nan_and_infinity(self) -> None:
        for literal in (b"NaN", b"Infinity", b"-Infinity"):
            with self.subTest(literal=literal):
                raw = json.dumps(forecast()).encode().replace(b"18.4", literal, 1)
                code, data, _ = self.check(None, forecast(), cand_raw=raw)
                self.assertEqual(code, 1)
                self.assertIn("non-finite", json.dumps(data))

    def test_duplicate_keys(self) -> None:
        raw = b'{"timezone": "Europe/Madrid", "timezone": "UTC", "current": {}}'
        code, data, _ = self.check(None, forecast(), cand_raw=raw)
        self.assertEqual(code, 1)
        self.assertIn("duplicate key", json.dumps(data))
        raw = (
            json.dumps(forecast())
            .replace('"temperature_2m": 18.4', '"temperature_2m": 18.4, "temperature_2m": 40')
            .encode()
        )
        code, data, _ = self.check(None, forecast(), cand_raw=raw)
        self.assertEqual(code, 1)

    def test_bom_is_accepted(self) -> None:
        raw = b"\xef\xbb\xbf" + json.dumps(forecast()).encode()
        code, _, _ = self.check(None, forecast(), cand_raw=raw)
        self.assertEqual(code, 0)

    def test_deep_nesting(self) -> None:
        raw = b'{"current": ' + b"[" * 40 + b"]" * 40 + b"}"
        code, data, _ = self.check(None, forecast(), cand_raw=raw)
        self.assertEqual(code, 1)
        self.assertIn("nested", json.dumps(data))
        raw = b'{"a": ' + b"[" * 200000 + b"]" * 200000 + b"}"
        code, data, _ = self.check(None, forecast(), cand_raw=raw)
        self.assertEqual(code, 1)

    def test_oversized_file(self) -> None:
        raw = json.dumps(forecast()).encode() + b" " * omh.MAX_BYTES
        c = self.write("big.json", None, raw)
        r = self.write("r.json", forecast())
        code, _, err = self.run_tool(c, r)
        self.assertEqual(code, 2)
        self.assertIn("larger than", err)

    def test_symlink_is_refused(self) -> None:
        r = self.write("r.json", forecast())
        link = self.tmp / "link.json"
        link.symlink_to(r)
        code, _, err = self.run_tool(link, r)
        self.assertEqual(code, 2)
        self.assertIn("symbolic link", err)

    def test_fifo_and_directory_are_refused(self) -> None:
        r = self.write("r.json", forecast())
        fifo = self.tmp / "pipe.json"
        os.mkfifo(fifo)
        code, _, err = self.run_tool(fifo, r)
        self.assertEqual(code, 2)
        self.assertIn("not a regular file", err)
        folder = self.tmp / "dir.json"
        folder.mkdir()
        code, _, _ = self.run_tool(folder, r)
        self.assertEqual(code, 2)

    @unittest.skipUnless(hasattr(socket, "AF_UNIX"), "no unix sockets")
    def test_socket_is_refused(self) -> None:
        r = self.write("r.json", forecast())
        sock_path = self.tmp / "s.json"
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            srv.bind(str(sock_path))
            code, _, _ = self.run_tool(sock_path, r)
            self.assertEqual(code, 2)
        finally:
            srv.close()

    def test_forecast_against_geocoding(self) -> None:
        code, data, _ = self.check(forecast(), geocoding())
        self.assertEqual(code, 1)
        self.assertIn("kind", self.wheres(data, "error"))

    def test_empty_object(self) -> None:
        code, data, _ = self.check({}, {})
        self.assertEqual(code, 1)
        self.assertIn("neither current, daily nor hourly", json.dumps(data))


class Freshness(Base):
    def test_fresh_with_now(self) -> None:
        code, _, _ = self.check(forecast(), forecast(), "--now", CHECK_NOW)
        self.assertEqual(code, 0)

    def test_stale_with_now(self) -> None:
        code, data, _ = self.check(forecast(), forecast(), "--now", "2027-03-10T20:00:00+01:00")
        self.assertEqual(code, 1)
        self.assertIn("h old by current.time", json.dumps(data))

    def test_max_age_option(self) -> None:
        code, _, _ = self.check(
            forecast(), forecast(), "--now", "2027-03-10T20:00:00+01:00", "--max-age-hours", "6"
        )
        self.assertEqual(code, 0)

    def test_now_in_utc_uses_offset(self) -> None:
        code, _, _ = self.check(forecast(), forecast(), "--now", "2027-03-10T14:30:00Z")
        self.assertEqual(code, 0)
        code, _, _ = self.check(forecast(), forecast(), "--now", "2027-03-10T18:30:00Z")
        self.assertEqual(code, 1)

    def test_future_skew(self) -> None:
        code, data, _ = self.check(forecast(), forecast(), "--now", "2027-03-10T12:00:00+01:00")
        self.assertEqual(code, 1)
        self.assertIn("in the future", json.dumps(data))
        code, _, _ = self.check(forecast(), forecast(), "--now", "2027-03-10T14:00:00+01:00")
        self.assertEqual(code, 0)

    def test_without_offset_uses_file_time(self) -> None:
        cand = forecast()
        del cand["utc_offset_seconds"]
        ref = copy.deepcopy(cand)
        c = self.write("c.json", cand)
        r = self.write("r.json", ref)
        stamp = datetime(2027, 3, 10, 14, 10, tzinfo=UTC).timestamp()
        os.utime(c, (stamp, stamp))
        code, _, _ = self.run_tool(c, r, "--now", CHECK_NOW)
        self.assertEqual(code, 0)
        later = datetime(2027, 3, 11, 14, 10, tzinfo=UTC).isoformat()
        code, out, _ = self.run_tool(c, r, "--now", later)
        self.assertEqual(code, 1)
        self.assertIn("file modification time", out)

    def test_candidate_behind_reference(self) -> None:
        cand = forecast()
        cand["current"]["time"] = "2027-03-10T12:00"
        code, data, _ = self.check(cand, forecast())
        self.assertEqual(code, 1)
        self.assertIn("180 min behind", json.dumps(data))
        code, _, _ = self.check(cand, forecast(), "--max-lag-minutes", "200")
        self.assertEqual(code, 0)

    def test_candidate_ahead_of_reference_is_warning(self) -> None:
        cand = forecast()
        cand["current"]["time"] = "2027-03-10T17:00"
        code, data, _ = self.check(cand, forecast())
        self.assertEqual(code, 0)
        self.assertIn("ahead of the reference", json.dumps(data))

    def test_lag_across_offsets(self) -> None:
        ref = forecast()
        cand = forecast(utc_offset_seconds=0, timezone=ZONE)
        cand["current"]["time"] = "2027-03-10T14:00"  # the same moment in UTC
        code, data, _ = self.check(cand, ref)
        self.assertNotIn("behind", json.dumps(data))

    def test_daily_range_shifted(self) -> None:
        cand = forecast()
        cand["daily"]["time"] = [f"2027-03-{d:02d}" for d in range(9, 16)]
        code, data, _ = self.check(cand, forecast())
        self.assertEqual(code, 1)
        self.assertIn("starts on 2027-03-09", json.dumps(data))
        cand["daily"]["time"] = [f"2027-03-{d:02d}" for d in range(1, 8)]
        code, data, _ = self.check(cand, forecast())
        self.assertEqual(code, 1)
        self.assertIn("do not overlap", json.dumps(data))

    def test_slow_server_warning(self) -> None:
        cand = forecast(generationtime_ms=9000.0)
        code, data, _ = self.check(cand, forecast())
        self.assertEqual(code, 0)
        self.assertIn("generationtime_ms", self.wheres(data, "warning"))


class Discrepancies(Base):
    def test_temperature_delta(self) -> None:
        cand = forecast()
        cand["current"]["temperature_2m"] = 23.0
        code, data, _ = self.check(cand, forecast())
        self.assertEqual(code, 1)
        self.assertIn("current.temperature_2m", self.wheres(data, "error"))
        code, _, _ = self.check(cand, forecast(), "--temperature", "5")
        self.assertEqual(code, 0)

    def test_daily_deltas(self) -> None:
        for name, value in (
            ("temperature_2m_min", 2.0),
            ("apparent_temperature_max", 30.0),
            ("wind_speed_10m_max", 60.0),
            ("precipitation_sum", 40.0),
            ("precipitation_probability_max", 100),
        ):
            with self.subTest(name=name):
                cand = forecast()
                cand["daily"][name][0 if name != "precipitation_sum" else 1] = value
                if name == "precipitation_probability_max":
                    cand["daily"][name][3] = 100  # reference 0 there
                code, data, _ = self.check(cand, forecast())
                self.assertEqual(code, 1)
                self.assertTrue(any(w.startswith(f"daily.{name}") for w in self.wheres(data)))

    def test_only_overlapping_times_compared(self) -> None:
        cand = forecast()
        cand["daily"]["time"] = [f"2027-03-{d:02d}" for d in range(11, 18)]
        cand["daily"]["temperature_2m_max"] = [0.0] + cand["daily"]["temperature_2m_max"][:-1]
        code, data, _ = self.check(cand, forecast())
        # the shifted range is a freshness error; 2027-03-17 has no reference value
        self.assertEqual(code, 1)
        self.assertFalse(any("2027-03-17" in w for w in self.wheres(data, "error", "discrepancy")))

    def test_current_different_time_not_compared(self) -> None:
        cand = forecast()
        cand["current"]["time"] = "2027-03-10T15:30"
        cand["current"]["temperature_2m"] = 30.0
        code, data, _ = self.check(cand, forecast())
        self.assertEqual(code, 0)
        self.assertIn("not compared", json.dumps(data))

    def test_weather_code_kind(self) -> None:
        cand = forecast()
        cand["current"]["weather_code"] = 3  # cloud vs cloud
        code, data, _ = self.check(cand, forecast())
        self.assertEqual(code, 0)
        self.assertEqual(data["warnings"], 0)
        cand["current"]["weather_code"] = 65  # rain vs cloud
        code, data, _ = self.check(cand, forecast())
        self.assertEqual(code, 0)
        self.assertIn("differs in kind", json.dumps(data))
        cand = forecast()
        cand["daily"]["weather_code"] = [71, 73, 75, 3, 0, 1, 2]
        code, data, _ = self.check(cand, forecast())
        self.assertEqual(code, 1)
        self.assertIn("daily.weather_code", self.wheres(data, "error"))

    def test_units_mismatch(self) -> None:
        cand = forecast()
        cand["current_units"]["temperature_2m"] = "°F"
        code, data, _ = self.check(cand, forecast())
        self.assertEqual(code, 1)
        self.assertIn("is in °F, expected °C", json.dumps(data, ensure_ascii=False))
        cand = forecast()
        cand["daily_units"]["wind_speed_10m_max"] = "mph"
        code, _, _ = self.check(cand, forecast())
        self.assertEqual(code, 1)

    def test_units_against_defaults_without_reference_units(self) -> None:
        ref = forecast()
        del ref["current_units"]
        cand = forecast()
        cand["current_units"]["wind_speed_10m"] = "mp/h"
        code, _, _ = self.check(cand, ref)
        self.assertEqual(code, 1)

    def test_units_block_wrong_type(self) -> None:
        cand = forecast(current_units="°C")
        code, _, _ = self.check(cand, forecast())
        self.assertEqual(code, 1)

    def test_timezone_and_offset_differ(self) -> None:
        code, data, _ = self.check(forecast(timezone="UTC"), forecast())
        self.assertEqual(code, 1)
        self.assertIn("timezone", self.wheres(data, "error", "discrepancy"))
        code, data, _ = self.check(forecast(utc_offset_seconds=7200), forecast())
        self.assertEqual(code, 1)

    def test_coordinate_and_elevation_drift(self) -> None:
        code, data, _ = self.check(forecast(latitude=42.0), forecast())
        self.assertEqual(code, 1)
        self.assertIn("latitude", self.wheres(data, "error"))
        code, _, _ = self.check(forecast(latitude=42.0), forecast(), "--coordinate", "1")
        self.assertEqual(code, 0)
        code, data, _ = self.check(forecast(longitude="2.08"), forecast())
        self.assertEqual(code, 1)
        code, data, _ = self.check(forecast(elevation=900.0), forecast())
        self.assertEqual(code, 0)
        self.assertIn("elevation", self.wheres(data, "warning"))

    def test_hourly_deltas_and_circular_direction(self) -> None:
        ref = with_hourly(forecast())
        cand = with_hourly(forecast())
        cand["hourly"]["wind_direction_10m"] = [5] * 24  # 350 -> 5 is 15 degrees
        code, data, _ = self.check(cand, ref)
        self.assertEqual(code, 0, data)
        cand["hourly"]["surface_pressure"][3] = 990.0
        code, data, _ = self.check(cand, ref)
        self.assertEqual(code, 1)
        self.assertIn("hourly.surface_pressure[2027-03-10T03:00]", self.wheres(data, "error"))


class Geocoding(Base):
    def test_lost_place(self) -> None:
        cand = geocoding(geocoding()["results"][:1])
        code, data, _ = self.check(cand, geocoding())
        self.assertEqual(code, 1)
        self.assertIn("lost the place Neriva (XX)", json.dumps(data))

    def test_no_results_at_all(self) -> None:
        code, data, _ = self.check({"generationtime_ms": 0.1}, geocoding())
        self.assertEqual(code, 1)
        self.assertIn("finds no place", json.dumps(data))
        code, data, _ = self.check(geocoding(), {"generationtime_ms": 0.1})
        self.assertEqual(code, 0)

    def test_coordinate_change(self) -> None:
        cand = geocoding()
        cand["results"][0]["latitude"] = 41.9
        code, data, _ = self.check(cand, geocoding())
        self.assertEqual(code, 1)
        self.assertIn("latitude", json.dumps(data))

    def test_bad_rows(self) -> None:
        for row in (
            {"name": "", "latitude": 1, "longitude": 1},
            {"name": "Neriva", "latitude": None, "longitude": 1},
            {"name": "Neriva", "latitude": 95, "longitude": 1},
            "Neriva",
        ):
            with self.subTest(row=row):
                code, _, _ = self.check(geocoding([row]), geocoding())
                self.assertEqual(code, 1)

    def test_results_not_array(self) -> None:
        code, _, _ = self.check({"results": {}}, geocoding())
        self.assertEqual(code, 1)

    def test_added_place_timezone_and_order(self) -> None:
        cand = geocoding()
        cand["results"].append({"name": "Nerivo", "latitude": 1.0, "longitude": 1.0})
        code, data, _ = self.check(cand, geocoding())
        self.assertEqual(code, 0)
        self.assertIn("adds the place Nerivo", json.dumps(data))
        cand = geocoding()
        cand["results"][0]["timezone"] = "UTC"
        code, data, _ = self.check(cand, geocoding())
        self.assertEqual(code, 0)
        self.assertIn("timezone differs", json.dumps(data))
        cand = geocoding()
        cand["results"].reverse()
        code, data, _ = self.check(cand, geocoding())
        self.assertEqual(code, 0)
        self.assertIn("first result", json.dumps(data))


class Directories(Base):
    def fill(self) -> tuple[Path, Path]:
        for folder in ("cand", "ref"):
            self.write(f"{folder}/neriva.json", forecast())
            self.write(f"{folder}/geo-neriva.json", geocoding())
        return self.tmp / "cand", self.tmp / "ref"

    def test_paired_folders(self) -> None:
        c, r = self.fill()
        (c / "notes.txt").write_text("ignored", encoding="utf-8")
        code, out, _ = self.run_tool(c, r, "--format", "json")
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual([x["name"] for x in data["results"]], ["geo-neriva.json", "neriva.json"])

    def test_one_bad_city_fails(self) -> None:
        c, r = self.fill()
        bad = forecast()
        bad["daily"]["weather_code"][2] = None
        self.write("cand/neriva.json", bad)
        code, out, _ = self.run_tool(c, r)
        self.assertEqual(code, 1)
        self.assertIn("2 pairs checked: 1 errors", out)

    def test_unpaired_files(self) -> None:
        c, r = self.fill()
        self.write("ref/other.json", forecast())
        self.write("cand/extra.json", forecast())
        code, out, _ = self.run_tool(c, r)
        self.assertEqual(code, 1)
        self.assertIn("no candidate file", out)
        self.assertIn("no reference file", out)

    def test_folder_and_file_mixed(self) -> None:
        c, r = self.fill()
        code, _, err = self.run_tool(c, r / "neriva.json")
        self.assertEqual(code, 2)
        self.assertIn("both be files or both be folders", err)

    def test_empty_folders(self) -> None:
        (self.tmp / "a").mkdir()
        (self.tmp / "b").mkdir()
        code, _, err = self.run_tool(self.tmp / "a", self.tmp / "b")
        self.assertEqual(code, 2)
        self.assertIn("no JSON files", err)

    def test_symlink_inside_folder(self) -> None:
        c, r = self.fill()
        (c / "neriva.json").unlink()
        (c / "neriva.json").symlink_to(r / "neriva.json")
        code, _, err = self.run_tool(c, r)
        self.assertEqual(code, 2)
        self.assertIn("symbolic link", err)


class Helpers(unittest.TestCase):
    def test_unit_family(self) -> None:
        self.assertEqual(omh.unit_family("temperature_2m_max"), "temperature")
        self.assertEqual(omh.unit_family("apparent_temperature_min"), "apparent_temperature")
        self.assertEqual(omh.unit_family("precipitation_sum"), "precipitation")
        self.assertEqual(
            omh.unit_family("precipitation_probability_max"), "precipitation_probability"
        )
        self.assertEqual(omh.unit_family("wind_direction_10m_dominant"), "wind_direction")
        self.assertIsNone(omh.unit_family("weather_code"))

    def test_parse_local(self) -> None:
        self.assertEqual(omh.parse_local("2027-03-10T15:00"), datetime(2027, 3, 10, 15, 0))
        self.assertEqual(omh.parse_local("2027-03-10"), datetime(2027, 3, 10))
        self.assertIsNone(omh.parse_local("2027-02-30"))
        self.assertIsNone(omh.parse_local(5))

    def test_circular_delta(self) -> None:
        self.assertEqual(omh.circular_delta(350, 10), 20)
        self.assertEqual(omh.circular_delta(10, 190), 180)

    def test_depth(self) -> None:
        self.assertEqual(omh.depth_of({"a": [{"b": 1}]}), 3)

    def test_no_network_imports(self) -> None:
        source = (ROOT / "tools" / "open_meteo_health.py").read_text(encoding="utf-8")
        for word in ("urllib", "http.client", "socket", "requests"):
            self.assertNotIn("import " + word, source)

    def test_spdx_headers(self) -> None:
        for name in ("open_meteo_health.py", "test_open_meteo_health.py"):
            head = (ROOT / "tools" / name).read_text(encoding="utf-8").splitlines()[:2]
            self.assertIn("SPDX-License-Identifier: GPL-3.0-or-later", "\n".join(head))


if __name__ == "__main__":
    unittest.main()
