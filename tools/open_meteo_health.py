#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check saved responses of Vilna's own Open-Meteo server against reference fixtures.

The weather client of Vilna OS (mcp/weather/src/vilna_mcp_weather/client.py)
asks ``https://api.open-meteo.com/v1/forecast`` with ``timezone=auto`` and,
for a person's own Open-Meteo server, the host named in
``VILNA_WEATHER_HOST``. It reads:

* ``timezone``;
* from ``current``: ``time``, ``temperature_2m``, ``apparent_temperature``,
  ``precipitation``, ``weather_code``, ``wind_speed_10m`` (required), and
  ``relative_humidity_2m``, ``wind_gusts_10m``, ``wind_direction_10m``,
  ``is_day`` (passed on when they come);
* from ``daily``: ``time``, ``temperature_2m_min``, ``temperature_2m_max``,
  ``apparent_temperature_min``, ``apparent_temperature_max``,
  ``precipitation_sum``, ``weather_code``, ``wind_speed_10m_max`` (required),
  and ``relative_humidity_2m_mean``, ``wind_gusts_10m_max``,
  ``wind_direction_10m_dominant``, ``precipitation_probability_max`` (passed
  on when they come).

The geocoder (geocode.py) reads ``results`` with ``name``, ``latitude`` and
``longitude`` (required) and ``country``, ``country_code``, ``admin1``,
``population`` and ``timezone`` (optional).

This tool never asks the network. It reads a saved response of the own
server (the *candidate*) and a saved reference response for the same place
and the same request (the *fixture*), or two folders of such files paired by
file name, and reports:

* **input**: an Open-Meteo error payload (``{"error": true, "reason": ...}``),
  a body that is not a JSON object, a forecast mixed with geocoding results;
* **missing fields**: every required field above that is absent, ``null``,
  not a finite number, of the wrong type or out of its range, arrays of
  unequal length, days or hours that are not evenly spaced or in order, and
  optional fields that the reference has and the candidate lost;
* **freshness**: with ``--now``, how old ``current.time`` is (local time with
  ``utc_offset_seconds``, else the file's modification time) and whether it
  is in the future; without ``--now``, whether ``current.time`` of the
  candidate is behind or ahead of the reference; daily ranges that do not
  overlap or do not start on the same day; ``generationtime_ms`` that is
  suspiciously large (the server was slow);
* **discrepancies**: units of the candidate that differ from the reference
  (``°F`` instead of ``°C``, ``mph`` instead of ``km/h``), a different
  ``timezone`` or ``utc_offset_seconds``, drifted ``latitude``, ``longitude``
  or ``elevation``, and, for every overlapping time, differences of
  temperature, apparent temperature, wind speed, gusts, precipitation,
  humidity, precipitation probability, pressure and wind direction, and
  weather codes of a different kind of weather (clear, cloud, fog, rain,
  snow, thunderstorm);
* **geocoding**: lost or added places, changed coordinates, country or time
  zone, and a changed order of the results.

Errors make the exit code 1. Warnings are listed but do not fail unless
``--strict`` is given. The tool is off unless ``VILNA_OPEN_METEO_HEALTH=1``
or ``--enable`` is given.

Exit codes: 0 healthy (within the thresholds); 1 the check failed; 2 the
tool is off, the call is wrong, or a file cannot be read safely.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import stat
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone
from gettext import gettext as _
from pathlib import Path
from typing import Any

ENV_FLAG = "VILNA_OPEN_METEO_HEALTH"
MAX_BYTES = 1024 * 1024  # the client accepts at most 256 KiB; saved files may be indented
MAX_DEPTH = 32
MAX_FILES = 1000
MAX_ISSUES_SHOWN = 500

CURRENT_REQUIRED = (
    "temperature_2m",
    "apparent_temperature",
    "precipitation",
    "weather_code",
    "wind_speed_10m",
)
CURRENT_OPTIONAL = ("relative_humidity_2m", "wind_gusts_10m", "wind_direction_10m", "is_day")
DAILY_REQUIRED = (
    "temperature_2m_min",
    "temperature_2m_max",
    "apparent_temperature_min",
    "apparent_temperature_max",
    "precipitation_sum",
    "weather_code",
    "wind_speed_10m_max",
)
DAILY_OPTIONAL = (
    "relative_humidity_2m_mean",
    "wind_gusts_10m_max",
    "wind_direction_10m_dominant",
    "precipitation_probability_max",
)
HOURLY_KNOWN = (
    "temperature_2m",
    "apparent_temperature",
    "relative_humidity_2m",
    "precipitation",
    "precipitation_probability",
    "weather_code",
    "wind_speed_10m",
    "wind_gusts_10m",
    "wind_direction_10m",
    "surface_pressure",
    "pressure_msl",
    "cloud_cover",
)

# The units the client assumes (it never asks for other units and does not
# read *_units, so a server answering in °F would be shown as °C).
DEFAULT_UNITS = {
    "temperature": "°C",
    "apparent_temperature": "°C",
    "wind_speed": "km/h",
    "wind_gusts": "km/h",
    "precipitation": "mm",
    "relative_humidity": "%",
    "precipitation_probability": "%",
    "wind_direction": "°",
    "surface_pressure": "hPa",
    "pressure_msl": "hPa",
    "cloud_cover": "%",
}

# Ranges that a value on Earth cannot leave (generous, to catch unit mix-ups
# and broken model output rather than unusual weather).
RANGES: dict[str, tuple[float, float]] = {
    "temperature": (-95.0, 65.0),
    "apparent_temperature": (-110.0, 80.0),
    "wind_speed": (0.0, 500.0),
    "wind_gusts": (0.0, 600.0),
    "precipitation": (0.0, 2000.0),
    "relative_humidity": (0.0, 100.0),
    "precipitation_probability": (0.0, 100.0),
    "wind_direction": (0.0, 360.0),
    "surface_pressure": (300.0, 1100.0),
    "pressure_msl": (800.0, 1100.0),
    "cloud_cover": (0.0, 100.0),
}

# WMO weather codes, grouped by the kind of weather a person would name
# (the codes of mcp/weather/src/vilna_mcp_weather/wmo.py).
WEATHER_KINDS: dict[int, str] = {
    0: "clear",
    1: "clear",
    2: "cloud",
    3: "cloud",
    45: "fog",
    48: "fog",
    51: "drizzle",
    53: "drizzle",
    55: "drizzle",
    56: "freezing rain",
    57: "freezing rain",
    61: "rain",
    63: "rain",
    65: "rain",
    66: "freezing rain",
    67: "freezing rain",
    71: "snow",
    73: "snow",
    75: "snow",
    77: "snow",
    80: "rain",
    81: "rain",
    82: "rain",
    85: "snow",
    86: "snow",
    95: "thunderstorm",
    96: "thunderstorm",
    97: "thunderstorm",
    99: "thunderstorm",
}


class InputError(Exception):
    """The call or a file cannot be used (exit code 2)."""


@dataclass
class Limits:
    max_age_hours: float = 3.0
    max_future_minutes: float = 90.0
    max_lag_minutes: float = 60.0
    temperature: float = 3.0
    wind: float = 15.0
    precipitation: float = 5.0
    humidity: float = 20.0
    probability: float = 40.0
    direction: float = 90.0
    pressure: float = 10.0
    coordinate: float = 0.25
    elevation: float = 100.0
    generation_ms: float = 5000.0
    days: int = 0  # 0: no minimum number of days


@dataclass
class Issue:
    level: str  # "error" or "warning"
    check: str  # "input", "missing", "freshness", "discrepancy", "geocoding"
    where: str
    message: str

    def as_dict(self) -> dict[str, str]:
        return {
            "level": self.level,
            "check": self.check,
            "where": self.where,
            "message": self.message,
        }


# ------------------------------------------------------------------ reading


class _Duplicate(ValueError):
    pass


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise _Duplicate(key)
        out[key] = value
    return out


def _bad_constant(name: str) -> Any:
    raise ValueError(f"non-finite number {name}")


def depth_of(value: Any, limit: int = MAX_DEPTH) -> int:
    """Nesting depth of parsed JSON (a scalar is 0), stopping past ``limit``."""
    best = 0
    stack: list[tuple[Any, int]] = [(value, 0)]
    while stack:
        item, depth = stack.pop()
        best = max(best, depth)
        if best > limit:
            return best
        if isinstance(item, dict):
            stack.extend((v, depth + 1) for v in item.values())
        elif isinstance(item, list):
            stack.extend((v, depth + 1) for v in item)
    return best


def read_regular(path: Path, max_bytes: int = MAX_BYTES) -> tuple[bytes, float]:
    """Bytes and modification time of a regular file; refuses links and special files."""
    try:
        info = os.lstat(path)
    except OSError as exc:
        raise InputError(
            _("{path}: cannot be read ({why})").format(path=path, why=exc.strerror)
        ) from exc
    if stat.S_ISLNK(info.st_mode):
        raise InputError(_("{path}: is a symbolic link, not read").format(path=path))
    if not stat.S_ISREG(info.st_mode):
        raise InputError(_("{path}: is not a regular file").format(path=path))
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise InputError(
            _("{path}: cannot be opened ({why})").format(path=path, why=exc.strerror)
        ) from exc
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode):
            raise InputError(_("{path}: is not a regular file").format(path=path))
        if opened.st_size > max_bytes:
            raise InputError(
                _("{path}: larger than {limit} bytes").format(path=path, limit=max_bytes)
            )
        chunks: list[bytes] = []
        total = 0
        while True:
            piece = os.read(fd, min(65536, max_bytes + 1 - total))
            if not piece:
                break
            total += len(piece)
            if total > max_bytes:
                raise InputError(
                    _("{path}: larger than {limit} bytes").format(path=path, limit=max_bytes)
                )
            chunks.append(piece)
        return b"".join(chunks), opened.st_mtime
    except OSError as exc:
        raise InputError(
            _("{path}: cannot be read ({why})").format(path=path, why=exc.strerror)
        ) from exc
    finally:
        os.close(fd)


@dataclass
class Loaded:
    path: Path
    data: dict[str, Any] | None
    mtime: float
    problem: str | None = None  # a health problem of the content, not an input error


def load_json(path: Path) -> Loaded:
    """Read and parse one saved response. Content problems are kept for the report."""
    raw, mtime = read_regular(path)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return Loaded(path, None, mtime, _("not UTF-8"))
    if text.startswith("\ufeff"):
        text = text[1:]
    try:
        data = json.loads(text, object_pairs_hook=_no_duplicates, parse_constant=_bad_constant)
    except _Duplicate as exc:
        key = json.dumps(exc.args[0], ensure_ascii=False)[:80]
        return Loaded(path, None, mtime, _("duplicate key {key}").format(key=key))
    except RecursionError:
        return Loaded(path, None, mtime, _("JSON nested too deeply"))
    except ValueError as exc:
        return Loaded(path, None, mtime, _("not valid JSON ({why})").format(why=str(exc)[:120]))
    if depth_of(data) > MAX_DEPTH:
        limit = MAX_DEPTH
        return Loaded(path, None, mtime, _("JSON nested deeper than {limit}").format(limit=limit))
    if not isinstance(data, dict):
        return Loaded(path, None, mtime, _("the top level is not a JSON object"))
    return Loaded(path, data, mtime)


# ------------------------------------------------------------------ helpers


def is_number(value: Any) -> bool:
    return (
        isinstance(value, int | float)
        and not isinstance(value, bool)
        and (not isinstance(value, float) or math.isfinite(value))
    )


def unit_family(name: str) -> str | None:
    """The unit family of an Open-Meteo variable name, or None."""
    base = name
    for suffix in ("_min", "_max", "_mean", "_dominant", "_sum"):
        if base.endswith(suffix):
            base = base[: -len(suffix)]
    if base.startswith("apparent_temperature"):
        return "apparent_temperature"
    if base.startswith("temperature"):
        return "temperature"
    if base.startswith("wind_speed"):
        return "wind_speed"
    if base.startswith("wind_gusts"):
        return "wind_gusts"
    if base.startswith("wind_direction"):
        return "wind_direction"
    if base == "precipitation":
        return "precipitation"
    if base.startswith("precipitation_probability"):
        return "precipitation_probability"
    if base.startswith("relative_humidity"):
        return "relative_humidity"
    if base in ("surface_pressure", "pressure_msl", "cloud_cover"):
        return base
    return None


def parse_local(text: Any) -> datetime | None:
    """An Open-Meteo local time ``YYYY-MM-DDTHH:MM`` or a date, as a naive datetime."""
    if not isinstance(text, str) or not 10 <= len(text) <= 19:
        return None
    for fmt_ in ("%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt_)
        except ValueError:
            continue
    return None


def offset_of(data: dict[str, Any]) -> timezone | None:
    value = data.get("utc_offset_seconds")
    if isinstance(value, int) and not isinstance(value, bool) and abs(value) <= 18 * 3600:
        return timezone(timedelta(seconds=value))
    return None


def kind_of(data: dict[str, Any]) -> str:
    if "results" in data and not ({"current", "daily", "hourly"} & data.keys()):
        return "geocoding"
    if (
        not ({"current", "daily", "hourly"} & data.keys())
        and set(data) <= {"generationtime_ms"}
        and "generationtime_ms" in data
    ):
        return "geocoding"  # a geocoding answer with no match has no "results"
    return "forecast"


def circular_delta(a: float, b: float) -> float:
    d = abs(a - b) % 360.0
    return min(d, 360.0 - d)


def fmt(value: Any) -> str:
    if isinstance(value, float):
        return f"{value:.2f}".rstrip("0").rstrip(".")
    return str(value)


# ------------------------------------------------------------------ one pair


@dataclass
class PairReport:
    name: str
    candidate: str
    reference: str
    kind: str = "forecast"
    issues: list[Issue] = field(default_factory=list)
    compared_values: int = 0
    max_deltas: dict[str, float] = field(default_factory=dict)

    def add(self, level: str, check: str, where: str, message: str) -> None:
        self.issues.append(Issue(level, check, where, message))

    def errors(self) -> int:
        return sum(1 for i in self.issues if i.level == "error")

    def warnings(self) -> int:
        return sum(1 for i in self.issues if i.level == "warning")


class Checker:
    def __init__(self, limits: Limits, now: datetime | None, strict: bool = False) -> None:
        self.limits = limits
        self.now = now
        self.strict = strict

    # -- entry point --------------------------------------------------------

    def check_pair(self, name: str, cand: Loaded, ref: Loaded) -> PairReport:
        rep = PairReport(name, str(cand.path), str(ref.path))
        for side, loaded in (("candidate", cand), ("reference", ref)):
            if loaded.problem is not None:
                rep.add(
                    "error",
                    "input",
                    side,
                    _("{side} cannot be used: {why}").format(side=side, why=loaded.problem),
                )
            elif loaded.data is not None and loaded.data.get("error") is True:
                reason = loaded.data.get("reason")
                reason = reason[:200] if isinstance(reason, str) else "?"
                rep.add(
                    "error",
                    "input",
                    side,
                    _("{side} is an Open-Meteo error: {reason}").format(side=side, reason=reason),
                )
                loaded.problem = "error payload"
        if cand.problem is not None or ref.problem is not None:
            return rep
        assert cand.data is not None and ref.data is not None
        ck, rk = kind_of(cand.data), kind_of(ref.data)
        if ck != rk:
            rep.add(
                "error",
                "input",
                "kind",
                _("candidate is a {cand} response, reference is a {ref} response").format(
                    cand=ck, ref=rk
                ),
            )
            return rep
        rep.kind = ck
        if ck == "geocoding":
            self.check_geocoding(rep, cand.data, ref.data)
        else:
            self.check_forecast(rep, cand, ref)
        return rep

    # -- forecast -----------------------------------------------------------

    def check_forecast(self, rep: PairReport, cand: Loaded, ref: Loaded) -> None:
        c, r = cand.data or {}, ref.data or {}
        if not ({"current", "daily", "hourly"} & (c.keys() | r.keys())):
            rep.add(
                "error", "missing", "forecast", _("neither current, daily nor hourly is present")
            )
            return
        self.check_meta(rep, c, r)
        self.check_units(rep, c, r)
        c_cur = self.check_current(rep, "candidate", c)
        r_cur = self.check_current(rep, "reference", r)
        if "current" in r and "current" not in c:
            rep.add("error", "missing", "current", _("candidate has no current block"))
        c_daily = self.check_series(rep, "candidate", c, "daily")
        r_daily = self.check_series(rep, "reference", r, "daily")
        if "daily" in r and "daily" not in c:
            rep.add("error", "missing", "daily", _("candidate has no daily block"))
        c_hourly = self.check_series(rep, "candidate", c, "hourly")
        r_hourly = self.check_series(rep, "reference", r, "hourly")
        if "hourly" in r and "hourly" not in c:
            rep.add("warning", "missing", "hourly", _("candidate has no hourly block"))
        self.optional_lost(rep, c, r)
        self.freshness(rep, cand, ref, c_cur, r_cur, c_daily, r_daily)
        if c_cur is not None and r_cur is not None:
            self.compare_point(rep, c_cur, r_cur)
        if c_daily is not None and r_daily is not None:
            self.compare_series(rep, "daily", c_daily, r_daily)
        if c_hourly is not None and r_hourly is not None:
            self.compare_series(rep, "hourly", c_hourly, r_hourly)

    def check_meta(self, rep: PairReport, c: dict[str, Any], r: dict[str, Any]) -> None:
        zone = c.get("timezone")
        if not isinstance(zone, str) or not zone or len(zone) > 64:
            rep.add("error", "missing", "timezone", _("candidate has no valid timezone"))
        rzone = r.get("timezone")
        if not isinstance(rzone, str) or not rzone:
            rep.add("warning", "input", "reference.timezone", _("reference has no valid timezone"))
        elif isinstance(zone, str) and zone and zone != rzone:
            rep.add(
                "error",
                "discrepancy",
                "timezone",
                _("timezone {cand} differs from the reference {ref}").format(cand=zone, ref=rzone),
            )
        for key in ("latitude", "longitude"):
            cv, rv = c.get(key), r.get(key)
            limit = 90.0 if key == "latitude" else 180.0
            if cv is not None and not (is_number(cv) and abs(cv) <= limit):
                rep.add("error", "missing", key, _("candidate {key} is not valid").format(key=key))
                continue
            if is_number(cv) and is_number(rv) and abs(cv - rv) > self.limits.coordinate:
                rep.add(
                    "error",
                    "discrepancy",
                    key,
                    _("{key} {cand} differs from the reference {ref} by more than {limit}").format(
                        key=key, cand=fmt(cv), ref=fmt(rv), limit=fmt(self.limits.coordinate)
                    ),
                )
        cv, rv = c.get("elevation"), r.get("elevation")
        if is_number(cv) and is_number(rv) and abs(cv - rv) > self.limits.elevation:
            rep.add(
                "warning",
                "discrepancy",
                "elevation",
                _("elevation {cand} m differs from the reference {ref} m").format(
                    cand=fmt(cv), ref=fmt(rv)
                ),
            )
        co, ro = c.get("utc_offset_seconds"), r.get("utc_offset_seconds")
        if co is not None and offset_of(c) is None:
            rep.add(
                "error",
                "missing",
                "utc_offset_seconds",
                _("candidate utc_offset_seconds is not valid"),
            )
        elif offset_of(c) is not None and offset_of(r) is not None and co != ro:
            rep.add(
                "error",
                "discrepancy",
                "utc_offset_seconds",
                _("utc_offset_seconds {cand} differs from the reference {ref}").format(
                    cand=co, ref=ro
                ),
            )
        gen = c.get("generationtime_ms")
        if is_number(gen) and gen > self.limits.generation_ms:
            rep.add(
                "warning",
                "freshness",
                "generationtime_ms",
                _("the server took {ms} ms to answer").format(ms=fmt(float(gen))),
            )

    def check_units(self, rep: PairReport, c: dict[str, Any], r: dict[str, Any]) -> None:
        for block in ("current_units", "daily_units", "hourly_units"):
            cu, ru = c.get(block), r.get(block)
            if cu is not None and not isinstance(cu, dict):
                rep.add(
                    "error",
                    "missing",
                    block,
                    _("candidate {block} is not an object").format(block=block),
                )
                continue
            ru = ru if isinstance(ru, dict) else {}
            for name in sorted(set(cu or {}) | set(ru)):
                if name in ("time", "interval"):
                    continue
                family = unit_family(name)
                cand_unit = (cu or {}).get(name)
                ref_unit = ru.get(name)
                expected = (
                    ref_unit if isinstance(ref_unit, str) else DEFAULT_UNITS.get(family or "")
                )
                where = f"{block}.{name}"
                if cand_unit is None:
                    if isinstance(ref_unit, str) and isinstance(cu, dict):
                        rep.add(
                            "warning",
                            "missing",
                            where,
                            _("candidate has no unit for {name}").format(name=name),
                        )
                    continue
                if not isinstance(cand_unit, str):
                    rep.add(
                        "error", "missing", where, _("unit of {name} is not text").format(name=name)
                    )
                    continue
                if expected is not None and cand_unit != expected:
                    rep.add(
                        "error",
                        "discrepancy",
                        where,
                        _("{name} is in {cand}, expected {ref}").format(
                            name=name, cand=cand_unit[:20], ref=expected[:20]
                        ),
                    )

    def value_problem(self, name: str, value: Any) -> str | None:
        """Why a single value of variable ``name`` is unusable, or None."""
        if value is None:
            return _("is null")
        if name == "is_day":
            if isinstance(value, bool) or (isinstance(value, int) and value in (0, 1)):
                return None
            return _("is not 0 or 1")
        if not is_number(value):
            return _("is not a finite number")
        if name == "weather_code":
            if float(value) != int(value) or int(value) not in WEATHER_KINDS:
                return _("is not a known weather code")
            return None
        family = unit_family(name)
        if family in RANGES:
            low, high = RANGES[family]
            if not low <= value <= high:
                return _("is outside {low}..{high}").format(low=fmt(low), high=fmt(high))
        return None

    def check_current(
        self, rep: PairReport, side: str, data: dict[str, Any]
    ) -> dict[str, Any] | None:
        if "current" not in data:
            return None
        cur = data.get("current")
        level = "error" if side == "candidate" else "warning"
        if not isinstance(cur, dict):
            rep.add(
                level,
                "missing",
                f"{side}.current",
                _("{side} current is not an object").format(side=side),
            )
            return None
        ok = True
        t = cur.get("time")
        if parse_local(t) is None or "T" not in str(t):
            rep.add(
                level,
                "missing",
                f"{side}.current.time",
                _("{side} current.time is missing or not a time").format(side=side),
            )
            ok = False
        for name in CURRENT_REQUIRED:
            if name not in cur:
                rep.add(
                    level,
                    "missing",
                    f"{side}.current.{name}",
                    _("{side} current.{name} is missing").format(side=side, name=name),
                )
                ok = False
                continue
            why = self.value_problem(name, cur[name])
            if why:
                rep.add(
                    level,
                    "missing",
                    f"{side}.current.{name}",
                    _("{side} current.{name} {why}").format(side=side, name=name, why=why),
                )
                ok = False
        for name in CURRENT_OPTIONAL:
            if name in cur and cur[name] is not None:
                why = self.value_problem(name, cur[name])
                if why:
                    rep.add(
                        "warning",
                        "missing",
                        f"{side}.current.{name}",
                        _("{side} current.{name} {why}").format(side=side, name=name, why=why),
                    )
        return cur if ok else None

    def check_series(
        self, rep: PairReport, side: str, data: dict[str, Any], block: str
    ) -> dict[str, Any] | None:
        if block not in data:
            return None
        series = data.get(block)
        level = "error" if side == "candidate" else "warning"
        if not isinstance(series, dict):
            rep.add(
                level,
                "missing",
                f"{side}.{block}",
                _("{side} {block} is not an object").format(side=side, block=block),
            )
            return None
        times = series.get("time")
        if not isinstance(times, list) or not times:
            rep.add(
                level,
                "missing",
                f"{side}.{block}.time",
                _("{side} {block}.time is missing or empty").format(side=side, block=block),
            )
            return None
        ok = True
        parsed = [parse_local(t) for t in times]
        if any(p is None for p in parsed):
            rep.add(
                level,
                "missing",
                f"{side}.{block}.time",
                _("{side} {block}.time has a value that is not a time").format(
                    side=side, block=block
                ),
            )
            ok = False
        else:
            step = timedelta(days=1) if block == "daily" else timedelta(hours=1)
            for a, b in zip(parsed, parsed[1:], strict=False):
                assert a is not None and b is not None
                if b - a != step:
                    rep.add(
                        level,
                        "missing",
                        f"{side}.{block}.time",
                        _("{side} {block}.time is not evenly spaced or in order at {at}").format(
                            side=side, block=block, at=b.isoformat(sep="T")
                        ),
                    )
                    ok = False
                    break
        if block == "daily":
            names = list(DAILY_REQUIRED) + [n for n in DAILY_OPTIONAL if n in series]
            required = set(DAILY_REQUIRED)
        else:
            names = [n for n in HOURLY_KNOWN if n in series]
            required = set()
        for name in names:
            column = series.get(name)
            where = f"{side}.{block}.{name}"
            lvl = level if name in required else "warning"
            if not isinstance(column, list):
                rep.add(
                    lvl,
                    "missing",
                    where,
                    _("{side} {block}.{name} is missing or not an array").format(
                        side=side, block=block, name=name
                    ),
                )
                if name in required:
                    ok = False
                continue
            if len(column) != len(times):
                rep.add(
                    lvl,
                    "missing",
                    where,
                    _("{side} {block}.{name} has {n} values for {m} times").format(
                        side=side, block=block, name=name, n=len(column), m=len(times)
                    ),
                )
                if name in required:
                    ok = False
            bad = 0
            first_why = ""
            for value in column[: len(times)]:
                why = self.value_problem(name, value)
                if why:
                    bad += 1
                    first_why = first_why or why
            if bad:
                rep.add(
                    lvl,
                    "missing",
                    where,
                    _("{side} {block}.{name} has {n} unusable values (first {why})").format(
                        side=side, block=block, name=name, n=bad, why=first_why
                    ),
                )
                if name in required:
                    ok = False
        if (
            block == "daily"
            and self.limits.days
            and side == "candidate"
            and len(times) < self.limits.days
        ):
            rep.add(
                "error",
                "missing",
                "candidate.daily.time",
                _("candidate has {n} days, {m} asked for").format(n=len(times), m=self.limits.days),
            )
        return series if ok else None

    def optional_lost(self, rep: PairReport, c: dict[str, Any], r: dict[str, Any]) -> None:
        for block, names in (("current", CURRENT_OPTIONAL), ("daily", DAILY_OPTIONAL)):
            cb, rb = c.get(block), r.get(block)
            if not isinstance(rb, dict) or not isinstance(cb, dict):
                continue
            for name in names:
                rv = rb.get(name)
                if rv is None or name not in rb:
                    continue
                where = f"candidate.{block}.{name}"
                if name not in cb:
                    rep.add(
                        "warning",
                        "missing",
                        where,
                        _("candidate lost optional {block}.{name}, which the reference has").format(
                            block=block, name=name
                        ),
                    )
                elif (
                    isinstance(rv, list)
                    and isinstance(cb[name], list)
                    and any(v is not None for v in rv)
                    and all(v is None for v in cb[name])
                ):
                    rep.add(
                        "warning",
                        "missing",
                        where,
                        _("candidate {block}.{name} is all null, the reference is not").format(
                            block=block, name=name
                        ),
                    )

    # -- freshness ----------------------------------------------------------

    def freshness(
        self,
        rep: PairReport,
        cand: Loaded,
        ref: Loaded,
        c_cur: dict[str, Any] | None,
        r_cur: dict[str, Any] | None,
        c_daily: dict[str, Any] | None,
        r_daily: dict[str, Any] | None,
    ) -> None:
        c, r = cand.data or {}, ref.data or {}
        c_time = parse_local(c_cur.get("time")) if c_cur else None
        r_time = parse_local(r_cur.get("time")) if r_cur else None
        if self.now is not None:
            moment: datetime | None = None
            source = ""
            tz = offset_of(c)
            if c_time is not None and tz is not None:
                moment = c_time.replace(tzinfo=tz)
                source = "current.time"
            elif "current" in c or c_daily is not None or "hourly" in c:
                moment = datetime.fromtimestamp(cand.mtime, UTC)
                source = "file modification time"
            if moment is not None:
                age_h = (self.now - moment).total_seconds() / 3600.0
                if age_h > self.limits.max_age_hours:
                    rep.add(
                        "error",
                        "freshness",
                        "candidate",
                        _("candidate is {age} h old by {source}, limit {limit} h").format(
                            age=fmt(round(age_h, 2)),
                            source=source,
                            limit=fmt(self.limits.max_age_hours),
                        ),
                    )
                elif -age_h * 60.0 > self.limits.max_future_minutes:
                    rep.add(
                        "error",
                        "freshness",
                        "candidate",
                        _("candidate is {ahead} min in the future by {source}").format(
                            ahead=fmt(round(-age_h * 60.0, 1)), source=source
                        ),
                    )
        if c_time is not None and r_time is not None:
            co, ro = offset_of(c), offset_of(r)
            c_utc, r_utc = c_time, r_time
            if co is not None and ro is not None:
                c_utc = c_time - co.utcoffset(c_time)  # type: ignore[operator]
                r_utc = r_time - ro.utcoffset(r_time)  # type: ignore[operator]
            lag_min = (r_utc - c_utc).total_seconds() / 60.0
            if lag_min > self.limits.max_lag_minutes:
                rep.add(
                    "error",
                    "freshness",
                    "current.time",
                    _("candidate current.time is {lag} min behind the reference").format(
                        lag=fmt(round(lag_min, 1))
                    ),
                )
            elif -lag_min > self.limits.max_lag_minutes:
                rep.add(
                    "warning",
                    "freshness",
                    "current.time",
                    _("candidate current.time is {ahead} min ahead of the reference").format(
                        ahead=fmt(round(-lag_min, 1))
                    ),
                )
        if c_daily is not None and r_daily is not None:
            cd = [parse_local(t) for t in c_daily["time"]]
            rd = [parse_local(t) for t in r_daily["time"]]
            if all(x is not None for x in cd + rd) and cd and rd:
                overlap = {x.date() for x in cd if x} & {x.date() for x in rd if x}
                first_c, first_r = cd[0], rd[0]
                assert first_c is not None and first_r is not None
                if not overlap:
                    rep.add(
                        "error",
                        "freshness",
                        "daily.time",
                        _("candidate and reference daily ranges do not overlap"),
                    )
                elif first_c != first_r:
                    rep.add(
                        "error" if first_c < first_r else "warning",
                        "freshness",
                        "daily.time",
                        _("candidate daily range starts on {cand}, reference on {ref}").format(
                            cand=first_c.date().isoformat(), ref=first_r.date().isoformat()
                        ),
                    )

    # -- discrepancies ------------------------------------------------------

    def threshold(self, name: str) -> float | None:
        family = unit_family(name)
        return {
            "temperature": self.limits.temperature,
            "apparent_temperature": self.limits.temperature,
            "wind_speed": self.limits.wind,
            "wind_gusts": self.limits.wind,
            "precipitation": self.limits.precipitation,
            "relative_humidity": self.limits.humidity,
            "precipitation_probability": self.limits.probability,
            "wind_direction": self.limits.direction,
            "surface_pressure": self.limits.pressure,
            "pressure_msl": self.limits.pressure,
        }.get(family or "")

    def compare_value(self, rep: PairReport, where: str, name: str, cv: Any, rv: Any) -> bool:
        """Compare one value; return True when a weather-code kind differs."""
        if name == "is_day" or not is_number(cv) or not is_number(rv):
            return False
        if name == "weather_code":
            ck, rk = WEATHER_KINDS.get(int(cv)), WEATHER_KINDS.get(int(rv))
            rep.compared_values += 1
            if ck != rk:
                rep.add(
                    "warning",
                    "discrepancy",
                    where,
                    _(
                        "weather code {cand} ({ck}) differs in kind from the reference {ref} ({rk})"
                    ).format(cand=int(cv), ck=ck, ref=int(rv), rk=rk),
                )
                return True
            return False
        limit = self.threshold(name)
        if limit is None:
            return False
        family = unit_family(name) or name
        delta = circular_delta(cv, rv) if family == "wind_direction" else abs(cv - rv)
        rep.compared_values += 1
        rep.max_deltas[family] = max(rep.max_deltas.get(family, 0.0), round(delta, 3))
        if delta > limit:
            rep.add(
                "error",
                "discrepancy",
                where,
                _(
                    "{name}: candidate {cand}, reference {ref}, difference {delta} above {limit}"
                ).format(
                    name=name,
                    cand=fmt(float(cv)),
                    ref=fmt(float(rv)),
                    delta=fmt(round(delta, 2)),
                    limit=fmt(limit),
                ),
            )
        return False

    def compare_point(self, rep: PairReport, c: dict[str, Any], r: dict[str, Any]) -> None:
        if c.get("time") != r.get("time"):
            rep.add(
                "warning",
                "discrepancy",
                "current",
                _("current values are for different times and are not compared"),
            )
            return
        for name in CURRENT_REQUIRED + CURRENT_OPTIONAL:
            if name in c and name in r:
                self.compare_value(rep, f"current.{name}", name, c[name], r[name])

    def compare_series(
        self, rep: PairReport, block: str, c: dict[str, Any], r: dict[str, Any]
    ) -> None:
        ct = [parse_local(t) for t in c["time"]]
        rt = {parse_local(t): i for i, t in enumerate(r["time"])}
        names = DAILY_REQUIRED + DAILY_OPTIONAL if block == "daily" else HOURLY_KNOWN
        shared = 0
        kind_mismatch = 0
        for i, t in enumerate(ct):
            j = rt.get(t)
            if j is None:
                continue
            shared += 1
            for name in names:
                cc, rc = c.get(name), r.get(name)
                if not isinstance(cc, list) or not isinstance(rc, list):
                    continue
                if i >= len(cc) or j >= len(rc):
                    continue
                if self.compare_value(rep, f"{block}.{name}[{c['time'][i]}]", name, cc[i], rc[j]):
                    kind_mismatch += 1
        if shared == 0 and block == "hourly":
            rep.add(
                "warning",
                "freshness",
                "hourly.time",
                _("candidate and reference hourly ranges do not overlap"),
            )
        if kind_mismatch and shared and kind_mismatch / shared > 0.5:
            rep.add(
                "error",
                "discrepancy",
                f"{block}.weather_code",
                _("{n} of {m} {block} weather codes differ in kind from the reference").format(
                    n=kind_mismatch, m=shared, block=block
                ),
            )

    # -- geocoding ----------------------------------------------------------

    def geo_rows(self, rep: PairReport, side: str, data: dict[str, Any]) -> list[dict[str, Any]]:
        rows = data.get("results")
        level = "error" if side == "candidate" else "warning"
        if rows is None:
            return []
        if not isinstance(rows, list):
            rep.add(
                level,
                "missing",
                f"{side}.results",
                _("{side} results is not an array").format(side=side),
            )
            return []
        out: list[dict[str, Any]] = []
        for i, row in enumerate(rows):
            where = f"{side}.results[{i}]"
            if not isinstance(row, dict):
                rep.add(level, "missing", where, _("a result is not an object"))
                continue
            bad = False
            name = row.get("name")
            if not isinstance(name, str) or not name.strip():
                rep.add(level, "missing", where, _("a result has no name"))
                bad = True
            for key, limit in (("latitude", 90.0), ("longitude", 180.0)):
                v = row.get(key)
                if not is_number(v) or abs(v) > limit:
                    rep.add(
                        level,
                        "missing",
                        f"{where}.{key}",
                        _("a result has no valid {key}").format(key=key),
                    )
                    bad = True
            if not bad:
                out.append(row)
        return out

    def check_geocoding(self, rep: PairReport, c: dict[str, Any], r: dict[str, Any]) -> None:
        crows = self.geo_rows(rep, "candidate", c)
        rrows = self.geo_rows(rep, "reference", r)
        if rrows and not crows:
            rep.add(
                "error", "geocoding", "results", _("candidate finds no place, the reference does")
            )
            return
        if crows and not rrows:
            rep.add(
                "warning", "geocoding", "results", _("reference finds no place, the candidate does")
            )
            return

        def key(row: dict[str, Any]) -> tuple[str, str]:
            code = row.get("country_code")
            return (str(row["name"]).casefold(), code.upper() if isinstance(code, str) else "")

        cmap = {key(row): row for row in crows}
        rmap = {key(row): row for row in rrows}
        for k, rrow in rmap.items():
            crow = cmap.get(k)
            label = f"{rrow['name']}" + (f" ({k[1]})" if k[1] else "")
            if crow is None:
                rep.add(
                    "error",
                    "geocoding",
                    "results",
                    _("candidate lost the place {place}").format(place=label),
                )
                continue
            rep.compared_values += 1
            for coord in ("latitude", "longitude"):
                if abs(crow[coord] - rrow[coord]) > self.limits.coordinate:
                    rep.add(
                        "error",
                        "geocoding",
                        f"{label}.{coord}",
                        _("{place}: {coord} {cand} differs from the reference {ref}").format(
                            place=label, coord=coord, cand=fmt(crow[coord]), ref=fmt(rrow[coord])
                        ),
                    )
            for opt in ("timezone", "admin1"):
                if isinstance(rrow.get(opt), str) and crow.get(opt) != rrow.get(opt):
                    rep.add(
                        "warning",
                        "geocoding",
                        f"{label}.{opt}",
                        _("{place}: {field} differs from the reference").format(
                            place=label, field=opt
                        ),
                    )
        for k, crow in cmap.items():
            if k not in rmap:
                rep.add(
                    "warning",
                    "geocoding",
                    "results",
                    _("candidate adds the place {place}").format(place=crow["name"]),
                )
        if crows and rrows and key(crows[0]) != key(rrows[0]):
            rep.add(
                "warning",
                "geocoding",
                "results[0]",
                _("the first result is {cand}, the reference has {ref}").format(
                    cand=crows[0]["name"], ref=rrows[0]["name"]
                ),
            )


# ------------------------------------------------------------------ pairing


def json_files(folder: Path) -> dict[str, Path]:
    try:
        info = os.lstat(folder)
    except OSError as exc:
        raise InputError(
            _("{path}: cannot be read ({why})").format(path=folder, why=exc.strerror)
        ) from exc
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise InputError(_("{path}: is not a folder").format(path=folder))
    out: dict[str, Path] = {}
    for entry in sorted(os.listdir(folder)):
        if entry.startswith(".") or not entry.endswith(".json"):
            continue
        out[entry] = folder / entry
        if len(out) > MAX_FILES:
            raise InputError(
                _("{path}: more than {limit} JSON files").format(path=folder, limit=MAX_FILES)
            )
    return out


# ------------------------------------------------------------------ reports


def report_dict(
    pairs: list[PairReport], limits: Limits, now: datetime | None, strict: bool
) -> dict[str, Any]:
    errors = sum(p.errors() for p in pairs)
    warnings = sum(p.warnings() for p in pairs)
    return {
        "healthy": errors == 0 and not (strict and warnings),
        "pairs": len(pairs),
        "errors": errors,
        "warnings": warnings,
        "strict": strict,
        "now": now.isoformat() if now else None,
        "limits": dict(vars(limits)),
        "results": [
            {
                "name": p.name,
                "kind": p.kind,
                "candidate": p.candidate,
                "reference": p.reference,
                "errors": p.errors(),
                "warnings": p.warnings(),
                "compared_values": p.compared_values,
                "max_differences": p.max_deltas,
                "issues": [i.as_dict() for i in p.issues],
            }
            for p in pairs
        ],
    }


def summary_line(data: dict[str, Any]) -> str:
    state = _("healthy") if data["healthy"] else _("not healthy")
    return _("{pairs} pairs checked: {errors} errors, {warnings} warnings, {state}").format(
        pairs=data["pairs"], errors=data["errors"], warnings=data["warnings"], state=state
    )


def render_text(data: dict[str, Any]) -> str:
    lines: list[str] = []
    for res in data["results"]:
        lines.append(
            _("{name} ({kind}): {errors} errors, {warnings} warnings, {n} values compared").format(
                name=res["name"],
                kind=res["kind"],
                errors=res["errors"],
                warnings=res["warnings"],
                n=res["compared_values"],
            )
        )
        for issue in res["issues"][:MAX_ISSUES_SHOWN]:
            lines.append(
                f"  {issue['level']}: [{issue['check']}] {issue['where']}: {issue['message']}"
            )
        if len(res["issues"]) > MAX_ISSUES_SHOWN:
            lines.append(_("  ... {n} more issues").format(n=len(res["issues"]) - MAX_ISSUES_SHOWN))
        if res["max_differences"]:
            diffs = ", ".join(f"{k} {fmt(v)}" for k, v in sorted(res["max_differences"].items()))
            lines.append(_("  largest differences: {diffs}").format(diffs=diffs))
    lines.append(summary_line(data))
    return "\n".join(lines) + "\n"


def md_escape(text: str) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def render_markdown(data: dict[str, Any]) -> str:
    lines = ["# " + _("Open-Meteo health report"), ""]
    head = [_("pair"), _("kind"), _("errors"), _("warnings"), _("values")]
    lines.append("| " + " | ".join(head) + " |")
    lines.append("| --- | --- | ---: | ---: | ---: |")
    for res in data["results"]:
        lines.append(
            f"| {md_escape(res['name'])} | {res['kind']} | {res['errors']} | "
            f"{res['warnings']} | {res['compared_values']} |"
        )
    lines.append("")
    for res in data["results"]:
        if not res["issues"]:
            continue
        lines.append(f"## {md_escape(res['name'])}")
        lines.append("")
        lines.append("| " + " | ".join([_("level"), _("check"), _("where"), _("message")]) + " |")
        lines.append("| --- | --- | --- | --- |")
        for issue in res["issues"][:MAX_ISSUES_SHOWN]:
            lines.append(
                f"| {issue['level']} | {issue['check']} | {md_escape(issue['where'])} | "
                f"{md_escape(issue['message'])} |"
            )
        lines.append("")
    lines.append(summary_line(data))
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------ CLI


def parse_now(text: str) -> datetime:
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise InputError(_("--now must be an ISO 8601 time with a zone")) from exc
    if moment.tzinfo is None:
        raise InputError(_("--now must be an ISO 8601 time with a zone"))
    return moment


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Any:
        self.print_usage(sys.stderr)
        print(f"{self.prog}: error: {message}", file=sys.stderr)
        raise SystemExit(2)


def build_parser() -> argparse.ArgumentParser:
    p = _Parser(
        prog="open_meteo_health.py",
        description=_(
            "Compare saved responses of Vilna's own Open-Meteo server with reference fixtures."
        ),
    )
    p.add_argument("candidate", nargs="?", help=_("saved response of the own server, or a folder"))
    p.add_argument("reference", nargs="?", help=_("reference fixture, or a folder"))
    p.add_argument(
        "--enable",
        action="store_true",
        help=_("run even if {flag} is not 1").format(flag=ENV_FLAG),
    )
    p.add_argument("--format", choices=("text", "json", "markdown"), default="text")
    p.add_argument("--strict", action="store_true", help=_("warnings also fail the check"))
    p.add_argument("--now", help=_("time of the check, ISO 8601 with a zone, for freshness"))
    p.add_argument("--days", type=int, default=0, help=_("days the candidate must have"))
    options = (
        ("max-age-hours", 3.0, "largest age of the candidate in hours"),
        ("max-future-minutes", 90.0, "how far the candidate may be in the future"),
        ("max-lag-minutes", 60.0, "how far current.time may be behind the reference"),
        ("temperature", 3.0, "largest temperature difference in °C"),
        ("wind", 15.0, "largest wind speed or gust difference in km/h"),
        ("precipitation", 5.0, "largest precipitation difference in mm"),
        ("humidity", 20.0, "largest humidity difference in percent"),
        ("probability", 40.0, "largest precipitation probability difference in percent"),
        ("direction", 90.0, "largest wind direction difference in degrees"),
        ("pressure", 10.0, "largest pressure difference in hPa"),
        ("coordinate", 0.25, "largest latitude or longitude drift in degrees"),
        ("elevation", 100.0, "largest elevation drift in metres"),
        ("generation-ms", 5000.0, "generationtime_ms above which a warning is given"),
    )
    for name, default, text in options:
        p.add_argument("--" + name, type=float, default=default, help=_(text))
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not (args.enable or os.environ.get(ENV_FLAG, "") == "1"):
        print(
            _("open_meteo_health is off; set {flag}=1 or pass --enable").format(flag=ENV_FLAG),
            file=sys.stderr,
        )
        return 2
    try:
        if not args.candidate or not args.reference:
            raise InputError(_("give a candidate and a reference (files or folders)"))
        limits = Limits(
            max_age_hours=args.max_age_hours,
            max_future_minutes=args.max_future_minutes,
            max_lag_minutes=args.max_lag_minutes,
            temperature=args.temperature,
            wind=args.wind,
            precipitation=args.precipitation,
            humidity=args.humidity,
            probability=args.probability,
            direction=args.direction,
            pressure=args.pressure,
            coordinate=args.coordinate,
            elevation=args.elevation,
            generation_ms=args.generation_ms,
            days=args.days,
        )
        for key, value in vars(limits).items():
            if isinstance(value, float) and (not math.isfinite(value) or value < 0):
                raise InputError(_("limits must be finite numbers that are not negative"))
            if key == "days" and not 0 <= value <= 16:
                raise InputError(_("--days must be from 0 to 16"))
        now = parse_now(args.now) if args.now else None
        cand_path, ref_path = Path(args.candidate), Path(args.reference)
        for path in (cand_path, ref_path):
            if not os.path.lexists(path):
                raise InputError(_("{path}: does not exist").format(path=path))
        cand_dir = cand_path.is_dir() and not cand_path.is_symlink()
        ref_dir = ref_path.is_dir() and not ref_path.is_symlink()
        if cand_dir != ref_dir:
            raise InputError(_("candidate and reference must both be files or both be folders"))
        checker = Checker(limits, now, args.strict)
        pairs: list[PairReport] = []
        if cand_dir:
            cfiles, rfiles = json_files(cand_path), json_files(ref_path)
            if not cfiles and not rfiles:
                raise InputError(_("no JSON files in the folders"))
            for name in sorted(set(cfiles) | set(rfiles)):
                if name not in cfiles:
                    rep = PairReport(name, "", str(rfiles[name]))
                    rep.add(
                        "error", "input", "candidate", _("no candidate file for this reference")
                    )
                    pairs.append(rep)
                elif name not in rfiles:
                    rep = PairReport(name, str(cfiles[name]), "")
                    rep.add(
                        "error", "input", "reference", _("no reference file for this candidate")
                    )
                    pairs.append(rep)
                else:
                    pairs.append(
                        checker.check_pair(name, load_json(cfiles[name]), load_json(rfiles[name]))
                    )
        else:
            pairs.append(
                checker.check_pair(cand_path.name, load_json(cand_path), load_json(ref_path))
            )
    except InputError as exc:
        print(f"open_meteo_health: {exc}", file=sys.stderr)
        return 2
    data = report_dict(pairs, limits, now, args.strict)
    if args.format == "json":
        sys.stdout.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    elif args.format == "markdown":
        sys.stdout.write(render_markdown(data))
    else:
        sys.stdout.write(render_text(data))
    return 0 if data["healthy"] else 1


if __name__ == "__main__":
    sys.exit(main())
