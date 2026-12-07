# SPDX-License-Identifier: Apache-2.0
"""Forecast cache, per-host spacing and a daily request cap (D128).

A response is kept for 15 minutes under a key of coordinates rounded to 0.1°
(plus the request kind and the number of days, so "now" and a 7-day forecast
do not overwrite each other). The place name is never part of the key.

This module does not open the network. The caller passes a ``fetch`` callable
and whether the network and the person's permission are available. When a
live request cannot be made, the result is ``available: false`` with
``no_network``, ``no_permission`` or ``rate_limited``, and the age of the
last reading if one is stored. Stale figures stay under ``last`` and
``fresh`` is false, so they must not be shown as a current reading.

New behaviour is behind a flag that is off by default
(``GLOXI_WEATHER_CACHE`` / ``VILNA_WEATHER_CACHE``, or ``[weather] cache``).
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import math
import os
import re
import tempfile
import threading
import time
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal
from gettext import gettext as _
from pathlib import Path
from typing import Any, Protocol

TTL_SECONDS = 15 * 60
MIN_INTERVAL_SECONDS = 1.0
DEFAULT_DAILY_LIMIT = 1000
COORD_PLACES = 1
MAX_CACHE_BYTES = 1_048_576
MAX_PAYLOAD_BYTES = 256 * 1024
MAX_STRING = 4096
MAX_DEPTH = 20
KIND_NOW = "now"
KIND_FORECAST = "forecast"
KINDS = frozenset({KIND_NOW, KIND_FORECAST})
DEFAULT_HOST = "api.open-meteo.com"
CACHE_FILE = "forecast-cache.json"
LOCK_FILE = "forecast-cache.lock"
SCHEMA_VERSION = 1
FLAG_ENV = ("GLOXI_WEATHER_CACHE", "VILNA_WEATHER_CACHE")
LIMIT_ENV = ("GLOXI_WEATHER_DAILY_LIMIT", "VILNA_WEATHER_DAILY_LIMIT")
TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
FALSE_VALUES = frozenset({"0", "false", "no", "off"})
UNAVAILABLE_REASONS = frozenset({"no_network", "no_permission", "rate_limited"})

NO_DATA = _("No weather data.")
AGE_LT_ONE = _("Data from less than 1 min ago.")
# Translators: {minutes} is a whole number of minutes, for example 40.
AGE_MINUTES = _("Data from {minutes} min ago.")

_HOST = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.-]{0,253}$")


class FetchError(Exception):
    """``fetch`` could not return a usable reading."""

    def __init__(self, reason: str, detail: str = "") -> None:
        self.reason = reason if reason in UNAVAILABLE_REASONS else "no_network"
        super().__init__(detail or reason)


class Clock(Protocol):
    def monotonic(self) -> float:
        """Steady seconds; used for the 15-minute TTL and the 1 request/s gap."""

    def wall(self) -> float:
        """Unix time; used for the UTC day cap and for age after a restart."""

    def sleep(self, seconds: float) -> None:
        """Wait, advancing the same clocks this object returns."""


class SystemClock:
    """The real clocks. Tests pass a fake clock instead of this."""

    def monotonic(self) -> float:
        return time.monotonic()

    def wall(self) -> float:
        return time.time()

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            time.sleep(seconds)


@dataclass(frozen=True)
class _Entry:
    payload: dict[str, Any]
    wall: float
    mono: float | None
    host: str


class FakeClock:
    """A controllable clock for tests. ``sleep`` advances both timelines."""

    def __init__(self, *, monotonic: float = 1_000.0, wall: float = 1_800_000_000.0) -> None:
        self._mono = float(monotonic)
        self._wall = float(wall)
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self._mono

    def wall(self) -> float:
        return self._wall

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(float(seconds))
        if seconds > 0:
            self._mono += float(seconds)
            self._wall += float(seconds)

    def advance(self, seconds: float, *, wall: bool = True) -> None:
        self._mono += float(seconds)
        if wall:
            self._wall += float(seconds)

    def jump_wall(self, seconds: float) -> None:
        """Move only the wall clock (NTP step). TTL must still follow monotonic."""
        self._wall += float(seconds)


def round_coord(value: float | int) -> float:
    """Round a coordinate to 0.1° (half away from zero), same rule as the client."""
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise ValueError("latitude and longitude must be finite numbers")
    sign = 1 if value >= 0 else -1
    quantized = Decimal(str(abs(value))).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    return sign * float(quantized)


def check_coords(latitude: float | int, longitude: float | int) -> tuple[float, float]:
    lat = round_coord(latitude)
    lon = round_coord(longitude)
    if not -90.0 <= lat <= 90.0:
        raise ValueError("latitude must be between -90 and 90")
    if not -180.0 <= lon <= 180.0:
        raise ValueError("longitude must be between -180 and 180")
    return lat, lon


def check_kind(kind: str) -> str:
    if not isinstance(kind, str) or kind not in KINDS:
        raise ValueError("kind must be 'now' or 'forecast'")
    return kind


def check_days(days: int) -> int:
    if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 7:
        raise ValueError("days must be a whole number from 1 to 7")
    return days


def check_host(host: str) -> str:
    if not isinstance(host, str) or not _HOST.fullmatch(host) or ".." in host:
        raise ValueError("host is not a simple hostname")
    return host.casefold()


def cache_key(
    latitude: float | int,
    longitude: float | int,
    *,
    kind: str = KIND_NOW,
    days: int = 1,
) -> str:
    """Key for one cached reading: rounded coordinates, kind and days. No name."""
    lat, lon = check_coords(latitude, longitude)
    return f"{lat:.{COORD_PLACES}f},{lon:.{COORD_PLACES}f}:{check_kind(kind)}:{check_days(days)}"


def age_message(age_seconds: float) -> str:
    """English gettext key describing how old the last reading is."""
    if not math.isfinite(age_seconds) or age_seconds < 0:
        return NO_DATA
    minutes = int(age_seconds // 60)
    if minutes < 1:
        return AGE_LT_ONE
    return AGE_MINUTES.format(minutes=minutes)


def _env_flag(env: Mapping[str, str], names: tuple[str, ...]) -> bool | None:
    for name in names:
        if name not in env:
            continue
        raw = env[name].strip().casefold()
        # An unknown or empty value is treated as off (safe default).
        return raw in TRUE_VALUES
    return None


def _parse_weather_table(config_text: str | None) -> dict[str, Any]:
    if not config_text or not isinstance(config_text, str):
        return {}
    try:
        data = tomllib.loads(config_text)
    except (tomllib.TOMLDecodeError, ValueError, RecursionError, MemoryError):
        return {}
    if not isinstance(data, dict):
        return {}
    table = data.get("weather")
    return table if isinstance(table, dict) else {}


def cache_enabled(
    env: Mapping[str, str] | None = None,
    *,
    config_value: bool | None = None,
    config_text: str | None = None,
) -> bool:
    """Whether the cache and the caps are used. Off when unset or broken."""
    found = _env_flag(os.environ if env is None else env, FLAG_ENV)
    if found is not None:
        return found
    if isinstance(config_value, bool):
        return config_value
    table = _parse_weather_table(config_text)
    raw = table.get("cache")
    if isinstance(raw, bool):
        return raw
    return isinstance(raw, str) and raw.strip().casefold() in TRUE_VALUES


def daily_limit_from_sources(
    env: Mapping[str, str] | None = None,
    *,
    config_text: str | None = None,
    raw: Any = None,
    default: int = DEFAULT_DAILY_LIMIT,
) -> int:
    """Daily request cap from the environment, a TOML snippet, or a passed value."""
    mapping = os.environ if env is None else env
    for name in LIMIT_ENV:
        if name in mapping and str(mapping[name]).strip() != "":
            parsed = _as_limit(mapping[name], default)
            return parsed
    if raw is not None:
        return _as_limit(raw, default)
    table = _parse_weather_table(config_text)
    if "daily_limit" in table:
        return _as_limit(table.get("daily_limit"), default)
    return default


def _as_limit(value: Any, default: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return default
    if isinstance(value, str):
        text = value.strip()
        if not text or not re.fullmatch(r"-?\d+", text):
            return default
        value = int(text)
    if isinstance(value, float):
        if not math.isfinite(value) or value != int(value):
            return default
        value = int(value)
    if not isinstance(value, int) or value < 0 or value > 1_000_000:
        return default
    return value


def default_cache_dir(env: Mapping[str, str] | None = None) -> Path:
    mapping = os.environ if env is None else env
    base = mapping.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "vilna-mcp-weather"


def _utc_day(wall: float) -> str:
    return datetime.fromtimestamp(wall, tz=UTC).date().isoformat()


def _sanitize(payload: Any) -> dict[str, Any] | None:
    """Keep a JSON object that came from the network; drop anything odd."""
    try:
        dumped = json.dumps(payload, allow_nan=False, ensure_ascii=False)
    except (TypeError, ValueError, RecursionError, MemoryError):
        return None
    if len(dumped.encode("utf-8")) > MAX_PAYLOAD_BYTES:
        return None
    try:
        data = json.loads(dumped)
    except (ValueError, RecursionError, MemoryError):
        return None
    if not isinstance(data, dict) or not _bounded(data, depth=0):
        return None
    return data


def _bounded(value: Any, *, depth: int) -> bool:
    if depth > MAX_DEPTH:
        return False
    if value is None or isinstance(value, bool | int):
        return True
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, str):
        return len(value) <= MAX_STRING
    if isinstance(value, list):
        return all(_bounded(item, depth=depth + 1) for item in value)
    if isinstance(value, dict):
        return all(
            isinstance(key, str) and len(key) <= 128 and _bounded(item, depth=depth + 1)
            for key, item in value.items()
        )
    return False


def _copy_payload(payload: dict[str, Any]) -> dict[str, Any]:
    return json.loads(json.dumps(payload, allow_nan=False))


def _fresh_result(payload: dict[str, Any], age_seconds: float) -> dict[str, Any]:
    result = _copy_payload(payload)
    result["available"] = True
    result["fresh"] = True
    result["age_seconds"] = age_seconds
    result["age_message"] = age_message(age_seconds)
    result.pop("last", None)
    result.pop("reason", None)
    return result


def _unavailable(
    reason: str, last: dict[str, Any] | None, age_seconds: float | None
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "available": False,
        "fresh": False,
        "reason": reason if reason in UNAVAILABLE_REASONS else "no_network",
        "message": NO_DATA,
    }
    if last is not None:
        stored = _copy_payload(last)
        stored.pop("fresh", None)
        stored.pop("age_seconds", None)
        stored.pop("age_message", None)
        stored.pop("last", None)
        result["last"] = stored
        if age_seconds is not None and math.isfinite(age_seconds) and age_seconds >= 0:
            result["age_seconds"] = age_seconds
            result["age_message"] = age_message(age_seconds)
    return result


class WeatherCache:
    """On-disk cache and request caps for one weather client."""

    def __init__(
        self,
        directory: str | Path,
        *,
        clock: Clock | None = None,
        daily_limit: int = DEFAULT_DAILY_LIMIT,
        ttl: float = TTL_SECONDS,
        min_interval: float = MIN_INTERVAL_SECONDS,
        wait_for_interval: bool = True,
    ) -> None:
        if isinstance(daily_limit, bool) or not isinstance(daily_limit, int) or daily_limit < 0:
            raise ValueError("daily_limit must be a whole number of 0 or more")
        if not math.isfinite(ttl) or ttl <= 0:
            raise ValueError("ttl must be a positive number of seconds")
        if not math.isfinite(min_interval) or min_interval < 0:
            raise ValueError("min_interval must be a number of seconds, 0 or more")
        self.directory = Path(directory)
        self.clock: Clock = clock if clock is not None else SystemClock()
        self.daily_limit = daily_limit
        self.ttl = float(ttl)
        self.min_interval = float(min_interval)
        self.wait_for_interval = wait_for_interval
        self._thread_lock = threading.Lock()
        self._entries: dict[str, _Entry] = {}
        self._last_mono: dict[str, float] = {}
        self._last_wall: dict[str, float] = {}
        self._counts: dict[str, dict[str, int]] = {}
        self._max_day: str | None = None
        self._loaded = False
        self._dirty = False

    def lookup(
        self,
        latitude: float | int,
        longitude: float | int,
        *,
        kind: str = KIND_NOW,
        days: int = 1,
        host: str = DEFAULT_HOST,
        fetch: Callable[[], dict[str, Any]],
        permission: bool = True,
        network_ok: bool = True,
    ) -> dict[str, Any]:
        """Return a fresh or cached reading, or an honest ``available: false``."""
        key = cache_key(latitude, longitude, kind=kind, days=days)
        host_id = check_host(host)
        with self._locked():
            return self._lookup_locked(
                key,
                host=host_id,
                fetch=fetch,
                permission=bool(permission),
                network_ok=bool(network_ok),
            )

    def peek(
        self,
        latitude: float | int,
        longitude: float | int,
        *,
        kind: str = KIND_NOW,
        days: int = 1,
    ) -> dict[str, Any] | None:
        """The stored payload, or ``None``. Does not count as a request."""
        key = cache_key(latitude, longitude, kind=kind, days=days)
        with self._locked():
            entry = self._entries.get(key)
            return None if entry is None else _copy_payload(entry.payload)

    def _lookup_locked(
        self,
        key: str,
        *,
        host: str,
        fetch: Callable[[], dict[str, Any]],
        permission: bool,
        network_ok: bool,
    ) -> dict[str, Any]:
        entry = self._entries.get(key)
        age = self._age(entry) if entry is not None else None
        if entry is not None and age is not None and age < self.ttl:
            return _fresh_result(entry.payload, age)

        last = entry.payload if entry is not None else None
        last_age = age

        if not permission:
            return _unavailable("no_permission", last, last_age)
        if not network_ok:
            return _unavailable("no_network", last, last_age)
        if not self._daily_ok(host):
            return _unavailable("rate_limited", last, last_age)

        wait = self._seconds_to_wait(host)
        if wait > 0:
            if not self.wait_for_interval:
                return _unavailable("rate_limited", last, last_age)
            self.clock.sleep(wait)
            if not self._daily_ok(host):
                return _unavailable("rate_limited", last, last_age)
            leftover = self._seconds_to_wait(host)
            if leftover > 0:
                return _unavailable("rate_limited", last, last_age)

        self._record_request(host)
        try:
            payload = fetch()
        except FetchError as exc:
            return _unavailable(exc.reason, last, last_age)
        except (OSError, TimeoutError, ValueError, TypeError, RecursionError, MemoryError):
            return _unavailable("no_network", last, last_age)

        stored = _sanitize(payload)
        if stored is None or stored.get("available") is not True:
            reason = "no_network"
            if isinstance(payload, dict) and payload.get("reason") in UNAVAILABLE_REASONS:
                reason = str(payload["reason"])
            return _unavailable(reason, last, last_age)

        now_mono = self.clock.monotonic()
        now_wall = self.clock.wall()
        self._entries[key] = _Entry(payload=stored, wall=now_wall, mono=now_mono, host=host)
        self._dirty = True
        return _fresh_result(stored, 0.0)

    def _age(self, entry: _Entry) -> float:
        if entry.mono is not None:
            age = self.clock.monotonic() - entry.mono
            return age if math.isfinite(age) and age >= 0 else math.inf
        age = self.clock.wall() - entry.wall
        # A wall-clock step backwards must not make a stale reading look fresh.
        if not math.isfinite(age) or age < 0:
            return math.inf
        return age

    def _today(self) -> str:
        today = _utc_day(self.clock.wall())
        if self._max_day is None or today >= self._max_day:
            self._max_day = today
            return today
        # Wall clock went back a day: keep spending the later day's budget.
        return self._max_day

    def _daily_ok(self, host: str) -> bool:
        if self.daily_limit == 0:
            return False
        used = self._counts.get(self._today(), {}).get(host, 0)
        return used < self.daily_limit

    def _seconds_to_wait(self, host: str) -> float:
        if self.min_interval <= 0:
            return 0.0
        last = self._last_mono.get(host)
        if last is None:
            wall_last = self._last_wall.get(host)
            if wall_last is None:
                return 0.0
            elapsed = self.clock.wall() - wall_last
            if not math.isfinite(elapsed) or elapsed < 0:
                return self.min_interval
            return max(0.0, self.min_interval - elapsed)
        elapsed = self.clock.monotonic() - last
        if not math.isfinite(elapsed) or elapsed < 0:
            return self.min_interval
        return max(0.0, self.min_interval - elapsed)

    def _record_request(self, host: str) -> None:
        today = self._today()
        day = self._counts.setdefault(today, {})
        day[host] = day.get(host, 0) + 1
        self._last_mono[host] = self.clock.monotonic()
        self._last_wall[host] = self.clock.wall()
        self._dirty = True
        # Drop counters for days other than today so a broken clock cannot
        # grow the file without bound, and so yesterday's cap does not linger.
        stale = [day_key for day_key in self._counts if day_key != today]
        for day_key in stale:
            del self._counts[day_key]

    def _locked(self):
        return _FileLock(self)

    def _path(self) -> Path:
        return self.directory / CACHE_FILE

    def _lock_path(self) -> Path:
        return self.directory / LOCK_FILE

    def _load(self) -> None:
        # Monotonic stamps live only in this process. Reloading the file must
        # not forget them, or a wall-clock jump would make stale data look
        # fresh (or the other way around).
        kept_mono = {
            key: entry.mono for key, entry in self._entries.items() if entry.mono is not None
        }
        kept_walls = {key: entry.wall for key, entry in self._entries.items()}
        kept_last_mono = dict(self._last_mono)
        self._entries = {}
        self._last_wall = {}
        self._counts = {}
        self._max_day = None
        self._dirty = False
        path = self._path()
        try:
            if not path.is_file() or path.is_symlink():
                self._last_mono = kept_last_mono
                return
            size = path.stat().st_size
            if size <= 0 or size > MAX_CACHE_BYTES:
                self._last_mono = kept_last_mono
                return
            raw = path.read_bytes()
        except OSError:
            self._last_mono = kept_last_mono
            return
        data = _parse_cache_file(raw)
        if data is None:
            self._last_mono = kept_last_mono
            return
        self._ingest(data)
        self._last_mono = kept_last_mono
        for key, entry in list(self._entries.items()):
            mono = kept_mono.get(key)
            if mono is not None and kept_walls.get(key) == entry.wall:
                self._entries[key] = _Entry(
                    payload=entry.payload, wall=entry.wall, mono=mono, host=entry.host
                )

    def _ingest(self, data: dict[str, Any]) -> None:
        entries = data.get("entries")
        if isinstance(entries, dict):
            for key, item in entries.items():
                parsed = _parse_entry(key, item)
                if parsed is not None:
                    self._entries[key] = parsed
        hosts = data.get("hosts")
        if isinstance(hosts, dict):
            for host, item in hosts.items():
                if not isinstance(host, str):
                    continue
                try:
                    host_id = check_host(host)
                except ValueError:
                    continue
                if not isinstance(item, dict):
                    continue
                wall = item.get("last_wall")
                if (
                    isinstance(wall, int | float)
                    and not isinstance(wall, bool)
                    and math.isfinite(wall)
                ):
                    self._last_wall[host_id] = float(wall)
        counts = data.get("days")
        if isinstance(counts, dict):
            for day_key, hosts_used in counts.items():
                if not _valid_day(day_key) or not isinstance(hosts_used, dict):
                    continue
                clean: dict[str, int] = {}
                for host, used in hosts_used.items():
                    if not isinstance(host, str):
                        continue
                    try:
                        host_id = check_host(host)
                    except ValueError:
                        continue
                    if isinstance(used, int) and not isinstance(used, bool) and used >= 0:
                        clean[host_id] = used
                if clean:
                    self._counts[day_key] = clean
                    if self._max_day is None or day_key > self._max_day:
                        self._max_day = day_key

    def _save(self) -> None:
        if not self._dirty:
            return
        payload = {
            "version": SCHEMA_VERSION,
            "entries": {
                key: {
                    "fetched_at": entry.wall,
                    "host": entry.host,
                    "payload": entry.payload,
                }
                for key, entry in self._entries.items()
            },
            "hosts": {host: {"last_wall": wall} for host, wall in self._last_wall.items()},
            "days": self._counts,
        }
        try:
            dumped = json.dumps(payload, allow_nan=False, ensure_ascii=False, indent=2)
            data = dumped.encode("utf-8")
            if len(data) > MAX_CACHE_BYTES:
                return
            self.directory.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(prefix="forecast-cache.", dir=self.directory)
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(data)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.chmod(tmp_name, 0o600)
                os.replace(tmp_name, self._path())
            except OSError:
                with contextlib.suppress(OSError):
                    os.unlink(tmp_name)
                return
        except (OSError, TypeError, ValueError, RecursionError, MemoryError):
            return
        self._dirty = False


def _valid_day(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _parse_entry(key: Any, item: Any) -> _Entry | None:
    if not isinstance(key, str) or not _valid_key(key) or not isinstance(item, dict):
        return None
    wall = item.get("fetched_at")
    if isinstance(wall, bool) or not isinstance(wall, int | float) or not math.isfinite(wall):
        return None
    host_raw = item.get("host", DEFAULT_HOST)
    try:
        host = check_host(host_raw) if isinstance(host_raw, str) else DEFAULT_HOST
    except ValueError:
        return None
    payload = _sanitize(item.get("payload"))
    if payload is None or payload.get("available") is not True:
        return None
    # Loaded from disk: no monotonic stamp (that clock restarts with the process).
    return _Entry(payload=payload, wall=float(wall), mono=None, host=host)


def _valid_key(key: str) -> bool:
    # "41.3,2.1:now:1" or "-0.5,-179.9:forecast:7"
    parts = key.split(":")
    if len(parts) != 3:
        return False
    coords, kind, days = parts
    if kind not in KINDS:
        return False
    try:
        day_n = int(days)
    except ValueError:
        return False
    if day_n < 1 or day_n > 7:
        return False
    if "," not in coords:
        return False
    lat_s, lon_s = coords.split(",", 1)
    try:
        lat = float(lat_s)
        lon = float(lon_s)
    except ValueError:
        return False
    try:
        return cache_key(lat, lon, kind=kind, days=day_n) == key
    except ValueError:
        return False


def _parse_cache_file(raw: bytes) -> dict[str, Any] | None:
    if not raw or len(raw) > MAX_CACHE_BYTES:
        return None
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    try:
        data = json.loads(text)
    except (ValueError, RecursionError, MemoryError):
        return None
    if not isinstance(data, dict):
        return None
    version = data.get("version")
    if version != SCHEMA_VERSION:
        return None
    return data


class _FileLock:
    def __init__(self, cache: WeatherCache) -> None:
        self._cache = cache
        self._handle: Any = None

    def __enter__(self) -> WeatherCache:
        self._cache._thread_lock.acquire()
        try:
            self._cache.directory.mkdir(parents=True, exist_ok=True)
            with contextlib.suppress(OSError):
                os.chmod(self._cache.directory, 0o700)
            self._handle = open(self._cache._lock_path(), "a+b")  # noqa: SIM115
            with contextlib.suppress(OSError):
                fcntl.flock(self._handle.fileno(), fcntl.LOCK_EX)
            self._cache._load()
        except OSError:
            if self._handle is not None:
                with contextlib.suppress(OSError):
                    self._handle.close()
                self._handle = None
            # The directory could not be prepared; still work in memory.
            if not self._cache._loaded:
                self._cache._entries = {}
                self._cache._dirty = False
        self._cache._loaded = True
        return self._cache

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        try:
            if exc_type is None:
                self._cache._save()
        finally:
            if self._handle is not None:
                with contextlib.suppress(OSError):
                    fcntl.flock(self._handle.fileno(), fcntl.LOCK_UN)
                with contextlib.suppress(OSError):
                    self._handle.close()
                self._handle = None
            self._cache._thread_lock.release()


def attach_cache(
    client: Any,
    cache: WeatherCache,
    *,
    permission: bool | Callable[[], bool] = True,
    network_ok: bool | Callable[[], bool] = True,
    host: str = DEFAULT_HOST,
    enabled: bool | None = None,
    env: Mapping[str, str] | None = None,
) -> bool:
    """Wrap ``client._get`` so lookups go through the cache.

    This is the hook for the D124 forecast client (its ``_get(url, kind,
    coords, *, days)``). It also works with any object that has the same
    method. When the flag is off, this function does nothing and returns
    False. The wrap is only useful once that client exists; it is not
    required for the cache module itself.
    """
    if enabled is None:
        enabled = cache_enabled(env)
    if not enabled:
        return False
    if not hasattr(client, "_get") or not callable(client._get):
        raise TypeError("client must have a callable _get")
    original = client._get

    def _flag(value: bool | Callable[[], bool]) -> bool:
        return bool(value() if callable(value) else value)

    def wrapped(url: Any, kind: Any, coords: Any, *, days: Any) -> dict[str, Any]:
        lat = getattr(coords, "latitude", None)
        lon = getattr(coords, "longitude", None)

        def fetch() -> dict[str, Any]:
            result = original(url, kind, coords, days=days)
            if not isinstance(result, dict):
                raise FetchError("no_network", "the client did not return an object")
            if result.get("available") is True:
                return result
            reason = result.get("reason")
            raise FetchError(str(reason) if isinstance(reason, str) else "no_network")

        return cache.lookup(
            lat,
            lon,
            kind=str(kind),
            days=int(days),
            host=host,
            fetch=fetch,
            permission=_flag(permission),
            network_ok=_flag(network_ok),
        )

    client._get = wrapped
    return True
