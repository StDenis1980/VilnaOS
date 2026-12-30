# SPDX-License-Identifier: Apache-2.0
"""Open-Meteo forecast client (D124).

``weather_now`` and ``weather_forecast`` ask only ``https://api.open-meteo.com``,
and only with latitude and longitude rounded to 0.1°. The place name never
goes in the request (geocoding is a later task). A transport can be injected
so tests never touch the network. Missing or unreadable data becomes an
honest ``available: false`` result; numbers are never invented.

Network bodies are untrusted: only finite numbers and short checked strings
are kept.
"""

from __future__ import annotations

import http.client
import json
import math
import os
import re
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from gettext import gettext as _
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import parse_qsl, urlencode, urlsplit

ALLOWED_HOST = "api.open-meteo.com"
# Own Open-Meteo server (docs/open-meteo-self-host): the one extra host that may be
# named, by the person's settings only, in this environment variable.
HOST_ENV = "VILNA_WEATHER_HOST"
_HOSTNAME = re.compile(r"^(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
FORECAST_PATH = "/v1/forecast"
SCHEME = "https"
MAX_BYTES = 256 * 1024
DEFAULT_TIMEOUT = 10.0
COORD_PLACES = 1
MIN_DAYS = 1
MAX_DAYS = 16  # what Open-Meteo forecasts
DEFAULT_DAYS = 7
MAX_PLACE = 200
# Open-Meteo current / daily fields this client reads.
CURRENT_FIELDS = (
    "temperature_2m",
    "apparent_temperature",
    "precipitation",
    "weather_code",
    "wind_speed_10m",
)
DAILY_FIELDS = (
    "temperature_2m_min",
    "temperature_2m_max",
    "apparent_temperature_min",
    "apparent_temperature_max",
    "precipitation_sum",
    "weather_code",
    "wind_speed_10m_max",
)
# Asked for with a forecast and passed on when they come: a forecast without
# them is still a forecast. The answer's name for each.
EXTRA_CURRENT = {
    "relative_humidity_2m": "humidity_percent",
    "wind_gusts_10m": "gusts_kmh",
    "wind_direction_10m": "wind_direction",
    "is_day": "is_day",
}
EXTRA_DAILY = {
    "relative_humidity_2m_mean": "humidity_percent",
    "wind_gusts_10m_max": "gusts_kmh",
    "wind_direction_10m_dominant": "wind_direction",
    "precipitation_probability_max": "rain_chance_percent",
}

NO_DATA = _("No weather data.")
# Physical bounds for values from the network. Outside them the answer is refused
# (required fields) or the optional extra is left out.
TEMP_MIN_C = -273.15  # absolute zero
TEMP_MAX_C = 100.0
WIND_MAX_KMH = 500.0
PRECIP_MAX_MM = 3000.0
# WMO weather interpretation codes that Open-Meteo returns (same list as wmo.py).
WMO_CODES = frozenset(
    {0, 1, 2, 3, 45, 48, 51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 71, 73, 75, 77}
    | {80, 81, 82, 85, 86, 95, 96, 97, 99}
)
PLACE_UNRESOLVED = _("No weather data.")  # same honest sentence; reason is machine-readable

_TZ = re.compile(r"^[A-Za-z0-9_+\-/]+$")
_TIME = re.compile(r"^\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}(?::\d{2})?)?$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class WeatherError(Exception):
    """Bad arguments from the caller, not a missing forecast."""


class TransportError(Exception):
    """The transport could not return a body (network, size, host, timeout)."""

    def __init__(self, reason: str, detail: str = "") -> None:
        self.reason = reason
        super().__init__(detail or reason)


class Transport(Protocol):
    def get(self, url: str, *, timeout: float, max_bytes: int) -> bytes:
        """Return the response body, or raise ``TransportError``."""


class PlaceResolver(Protocol):
    """Turn a place name into coordinates. D125 will implement this; D124 stubs it."""

    def resolve(self, place: str) -> tuple[float, float] | None:
        """Latitude and longitude, or ``None`` when the place cannot be resolved."""


class UnresolvedPlace:
    """The D124 stub: a place name is not turned into coordinates."""

    def resolve(self, place: str) -> tuple[float, float] | None:
        return None


@dataclass(frozen=True)
class Coords:
    latitude: float
    longitude: float


def round_coord(value: float | int) -> float:
    """Round a coordinate to 0.1° (half away from zero)."""
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise WeatherError("latitude and longitude must be finite numbers")
    sign = 1 if value >= 0 else -1
    quantized = Decimal(str(abs(value))).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    return sign * float(quantized)


def check_coords(latitude: float | int, longitude: float | int) -> Coords:
    lat = round_coord(latitude)
    lon = round_coord(longitude)
    if not -90.0 <= lat <= 90.0:
        raise WeatherError("latitude must be between -90 and 90")
    if not -180.0 <= lon <= 180.0:
        raise WeatherError("longitude must be between -180 and 180")
    return Coords(lat, lon)


def check_days(days: Any) -> int:
    if isinstance(days, bool) or not isinstance(days, int):
        raise WeatherError("days must be a whole number from 1 to 16")
    if not MIN_DAYS <= days <= MAX_DAYS:
        raise WeatherError("days must be a whole number from 1 to 16")
    return days


def configured_host() -> str:
    """The forecast host: ``api.open-meteo.com`` or a valid name from ``VILNA_WEATHER_HOST``."""
    raw = os.environ.get(HOST_ENV, "").strip().lower()
    if raw and _HOSTNAME.fullmatch(raw) and not raw.endswith(".local"):
        return raw
    return ALLOWED_HOST


def check_url(url: str) -> str:
    """Accept only ``https://<forecast host>/v1/forecast`` with no userinfo and no odd port."""
    if not isinstance(url, str) or not url or len(url) > 2048:
        raise TransportError("forbidden_host", "not a URL")
    parts = urlsplit(url, allow_fragments=False)
    if parts.scheme != SCHEME:
        raise TransportError("forbidden_host", "only https is allowed")
    if parts.username is not None or parts.password is not None:
        raise TransportError("forbidden_host", "userinfo is not allowed")
    host = (parts.hostname or "").casefold()
    if host not in (ALLOWED_HOST, configured_host()):
        raise TransportError("forbidden_host", f"host {host!r} is not allowed")
    if parts.port not in (None, 443):
        raise TransportError("forbidden_host", "only the default https port is allowed")
    if parts.path != FORECAST_PATH:
        raise TransportError("forbidden_host", "only the forecast path is allowed")
    return url


def forecast_url(coords: Coords, *, kind: str, days: int) -> str:
    """Build the Open-Meteo forecast URL. Only rounded coordinates go in the query."""
    query: list[tuple[str, str]] = [
        ("latitude", f"{coords.latitude:.{COORD_PLACES}f}"),
        ("longitude", f"{coords.longitude:.{COORD_PLACES}f}"),
        ("timezone", "auto"),
        ("forecast_days", str(days)),
    ]
    if kind == "now":
        query.append(("current", ",".join(CURRENT_FIELDS)))
    elif kind == "forecast":
        query.append(("daily", ",".join((*DAILY_FIELDS, *EXTRA_DAILY))))
        query.append(("current", ",".join((*CURRENT_FIELDS, *EXTRA_CURRENT))))
    else:
        raise WeatherError(f"unknown request kind {kind}")
    url = f"{SCHEME}://{configured_host()}{FORECAST_PATH}?{urlencode(query)}"
    return check_url(url)


def url_has_place(url: str, place: str) -> bool:
    """Whether a place name leaked into the query or path (tests)."""
    if not place:
        return False
    raw = place.casefold()
    parts = urlsplit(url)
    if raw in parts.path.casefold() or raw in (parts.query or "").casefold():
        return True
    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        if key.casefold() in {"name", "place", "q", "city", "locality"}:
            return True
        if raw in value.casefold():
            return True
    return False


def read_limited(read: Callable[[int], bytes], max_bytes: int) -> bytes:
    """Read at most ``max_bytes``; more is ``oversize``."""
    if max_bytes <= 0:
        raise TransportError("oversize", "the size limit is not positive")
    chunks: list[bytes] = []
    total = 0
    while True:
        piece = read(min(65536, max_bytes + 1 - total))
        if not piece:
            break
        total += len(piece)
        if total > max_bytes:
            raise TransportError("oversize", f"response is larger than {max_bytes} bytes")
        chunks.append(piece)
    return b"".join(chunks)


class _RefuseRedirects(urllib.request.HTTPRedirectHandler):
    """Open-Meteo is called at one URL; a redirect would leave the allowed host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        raise TransportError("forbidden_host", "redirects are not followed")


class UrllibTransport:
    """The real HTTPS client. Tests inject a fake transport instead of this."""

    def __init__(self, opener: urllib.request.OpenerDirector | None = None) -> None:
        self._opener = opener or urllib.request.build_opener(_RefuseRedirects())

    def get(self, url: str, *, timeout: float, max_bytes: int) -> bytes:
        check_url(url)
        request = urllib.request.Request(
            url,
            method="GET",
            headers={"User-Agent": "VilnaOS-vilna-mcp-weather/0.1", "Accept": "application/json"},
        )
        try:
            with self._opener.open(request, timeout=timeout) as response:
                # Belt and braces: the opener should have refused a redirect.
                final = getattr(response, "url", url) or url
                check_url(final)
                return read_limited(response.read, max_bytes)
        except TransportError:
            raise
        except TimeoutError as exc:
            raise TransportError("timeout", "the request timed out") from exc
        except urllib.error.HTTPError as exc:
            raise TransportError("http_error", f"HTTP {exc.code}") from exc
        except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException) as exc:
            raise TransportError("no_network", str(exc) or "the request failed") from exc


def unavailable(reason: str, message: str | None = None) -> dict[str, Any]:
    """Honest 'no data': never a made-up temperature."""
    return {"available": False, "reason": reason, "message": message or NO_DATA}


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        return None
    return float(value)


def _code(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        return None
    if float(value) != int(value):
        return None
    code = int(value)
    return code if code in WMO_CODES else None


def _in_range(value: float | None, low: float, high: float) -> float | None:
    if value is None or not low <= value <= high:
        return None
    return value


def _temperature(value: Any) -> float | None:
    return _in_range(_number(value), TEMP_MIN_C, TEMP_MAX_C)


def _wind(value: Any) -> float | None:
    return _in_range(_number(value), 0.0, WIND_MAX_KMH)


def _precipitation(value: Any) -> float | None:
    return _in_range(_number(value), 0.0, PRECIP_MAX_MM)


def _percent(value: Any) -> float | None:
    return _in_range(_number(value), 0.0, 100.0)


def _direction(value: Any) -> float | None:
    return _in_range(_number(value), 0.0, 360.0)


def _is_day(value: Any) -> float | None:
    number = _number(value)
    return number if number in (0.0, 1.0) else None


# How each optional extra is checked.
EXTRA_CHECKS = {
    "humidity_percent": _percent,
    "gusts_kmh": _wind,
    "wind_direction": _direction,
    "rain_chance_percent": _percent,
    "is_day": _is_day,
}


def _moment(value: Any) -> str | None:
    """A current time that is a real calendar date and clock time."""
    text = _text(value, _TIME)
    if text is None:
        return None
    pattern = "%Y-%m-%d" if len(text) == 10 else "%Y-%m-%dT%H:%M"
    if len(text) == 19:
        pattern = "%Y-%m-%dT%H:%M:%S"
    try:
        datetime.strptime(text, pattern)
    except ValueError:
        return None
    return text


def _day(value: Any) -> date | None:
    """A daily date that is a real calendar date."""
    text = _text(value, _DATE, max_len=16)
    if text is None:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _text(value: Any, pattern: re.Pattern[str], *, max_len: int = 64) -> str | None:
    if not isinstance(value, str) or not 1 <= len(value) <= max_len:
        return None
    if not pattern.fullmatch(value):
        return None
    return value


def _object(value: Any) -> dict[str, Any] | None:
    return value if isinstance(value, dict) else None


def parse_body(raw: bytes) -> dict[str, Any] | None:
    """A JSON object, or ``None`` when the body is not usable."""
    if not raw or len(raw) > MAX_BYTES:
        return None
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    try:
        data = json.loads(text)
    except (ValueError, RecursionError, MemoryError):
        return None
    return _object(data)


def _now_from(data: dict[str, Any], coords: Coords) -> dict[str, Any]:
    current = _object(data.get("current"))
    if current is None:
        return unavailable("missing_fields")
    temperature = _temperature(current.get("temperature_2m"))
    feels = _temperature(current.get("apparent_temperature"))
    wind = _wind(current.get("wind_speed_10m"))
    precipitation = _precipitation(current.get("precipitation"))
    code = _code(current.get("weather_code"))
    zone = _text(data.get("timezone"), _TZ)
    time = _moment(current.get("time"))
    if None in (temperature, feels, wind, precipitation, code, zone, time):
        return unavailable("missing_fields")
    return {
        "available": True,
        "latitude": coords.latitude,
        "longitude": coords.longitude,
        "timezone": zone,
        "time": time,
        "temperature_c": temperature,
        "feels_like_c": feels,
        "wind_kmh": wind,
        "precipitation_mm": precipitation,
        "weather_code": code,
    }


def _forecast_from(data: dict[str, Any], coords: Coords, days: int) -> dict[str, Any]:
    daily = _object(data.get("daily"))
    if daily is None:
        return unavailable("missing_fields")
    times = daily.get("time")
    if not isinstance(times, list) or len(times) < days:
        return unavailable("missing_fields")
    columns = {name: daily.get(name) for name in DAILY_FIELDS}
    if any(
        not isinstance(columns[name], list) or len(columns[name]) < days for name in DAILY_FIELDS
    ):
        return unavailable("missing_fields")
    zone = _text(data.get("timezone"), _TZ)
    if zone is None:
        return unavailable("missing_fields")
    out_days: list[dict[str, Any]] = []
    previous: date | None = None
    for i in range(days):
        day = _day(times[i])
        tmin = _temperature(columns["temperature_2m_min"][i])
        tmax = _temperature(columns["temperature_2m_max"][i])
        fmin = _temperature(columns["apparent_temperature_min"][i])
        fmax = _temperature(columns["apparent_temperature_max"][i])
        wind = _wind(columns["wind_speed_10m_max"][i])
        precip = _precipitation(columns["precipitation_sum"][i])
        code = _code(columns["weather_code"][i])
        if None in (day, tmin, tmax, fmin, fmax, wind, precip, code):
            return unavailable("missing_fields")
        if day is None or tmin is None or tmax is None or fmin is None or fmax is None:
            return unavailable("missing_fields")
        # Days must follow each other, one calendar day apart.
        if previous is not None and (day - previous).days != 1:
            return unavailable("missing_fields")
        if tmin > tmax or fmin > fmax:
            return unavailable("missing_fields")
        previous = day
        extra = {
            name: checked
            for field, name in EXTRA_DAILY.items()
            if (checked := EXTRA_CHECKS[name](_raw_at(daily.get(field), i))) is not None
        }
        out_days.append(
            {
                **extra,
                "date": day.isoformat(),
                "temperature_min_c": tmin,
                "temperature_max_c": tmax,
                "feels_like_min_c": fmin,
                "feels_like_max_c": fmax,
                "wind_kmh": wind,
                "precipitation_mm": precip,
                "weather_code": code,
            }
        )
    out = {
        "available": True,
        "latitude": coords.latitude,
        "longitude": coords.longitude,
        "timezone": zone,
        "days": out_days,
    }
    # The conditions now, for a card that shows them next to the days.
    now = _now_from(data, coords)
    if now.get("available"):
        current = _object(data.get("current")) or {}
        extra = {
            name: checked
            for field, name in EXTRA_CURRENT.items()
            if (checked := EXTRA_CHECKS[name](current.get(field))) is not None
        }
        kept = ("temperature_c", "feels_like_c", "wind_kmh", "precipitation_mm", "weather_code")
        out["current"] = {**{k: now[k] for k in kept}, **extra}
    return out


def _raw_at(column: Any, i: int) -> Any:
    return column[i] if isinstance(column, list) and i < len(column) else None


class Client:
    """Forecasts through a transport (real HTTPS, or a fake one in tests)."""

    def __init__(
        self,
        transport: Transport | None = None,
        *,
        timeout: float = DEFAULT_TIMEOUT,
        max_bytes: int = MAX_BYTES,
        resolver: PlaceResolver | None = None,
        cache: Any = None,
        use_cache: bool | None = None,
        permission: bool | Callable[[], bool] = True,
        network_ok: bool | Callable[[], bool] = True,
        cache_dir: str | Path | None = None,
    ) -> None:
        if not math.isfinite(timeout) or timeout <= 0 or timeout > 120:
            raise WeatherError("timeout must be a positive number of seconds, at most 120")
        if not isinstance(max_bytes, int) or isinstance(max_bytes, bool) or max_bytes <= 0:
            raise WeatherError("max_bytes must be a positive whole number")
        self.transport = transport or UrllibTransport()
        self.timeout = float(timeout)
        self.max_bytes = min(max_bytes, MAX_BYTES)
        self.resolver: PlaceResolver = resolver if resolver is not None else UnresolvedPlace()
        # D128: the cache is off until the flag is on. Tests inject a cache and a clock.
        self._maybe_attach_cache(
            cache=cache,
            use_cache=use_cache,
            permission=permission,
            network_ok=network_ok,
            cache_dir=cache_dir,
        )

    def _maybe_attach_cache(
        self,
        *,
        cache: Any,
        use_cache: bool | None,
        permission: bool | Callable[[], bool],
        network_ok: bool | Callable[[], bool],
        cache_dir: str | Path | None,
    ) -> None:
        if use_cache is False:
            return
        try:
            from vilna_mcp_weather import cache as cache_mod
        except ImportError:
            return
        enabled = True if use_cache is True else cache_mod.cache_enabled()
        if not enabled:
            return
        if cache is None:
            directory = cache_dir if cache_dir is not None else cache_mod.default_cache_dir()
            cache = cache_mod.WeatherCache(
                directory,
                daily_limit=cache_mod.daily_limit_from_sources(),
            )
        cache_mod.attach_cache(
            self,
            cache,
            permission=permission,
            network_ok=network_ok,
            host=configured_host(),
            enabled=True,
        )

    def resolve(
        self, place: Any = None, latitude: Any = None, longitude: Any = None
    ) -> Coords | dict[str, Any]:
        """Coordinates for the request, or an ``available: false`` result."""
        have_coords = latitude is not None or longitude is not None
        if have_coords:
            if latitude is None or longitude is None:
                raise WeatherError("latitude and longitude must be given together")
            return check_coords(latitude, longitude)
        if place is None:
            mine = getattr(self.resolver, "resolve_mine", None)
            found = mine() if mine else None
            if found is None:
                return unavailable("place_unresolved", PLACE_UNRESOLVED)
            return check_coords(found[0], found[1])
        if not isinstance(place, str) or not place.strip() or len(place) > MAX_PLACE:
            raise WeatherError("place must be a short text")
        checked = self._checked_place(place.strip())
        if checked is not None:
            return checked
        found = self.resolver.resolve(place.strip())
        if found is None:
            return unavailable("place_unresolved", PLACE_UNRESOLVED)
        if not (isinstance(found, tuple) and len(found) == 2):
            return unavailable("place_unresolved", PLACE_UNRESOLVED)
        return check_coords(found[0], found[1])

    def _checked_place(self, place: str) -> Coords | dict[str, Any] | None:
        """With GLOXI_WEATHER_PLACE_CHECK on: the checked place, or a distinct error.

        None means the check does not apply (flag off, or no geocoder), and the
        place is resolved as before.
        """
        from vilna_mcp_weather import request_place

        if not request_place.enabled():
            return None
        lookup = getattr(self.resolver, "lookup", None)
        if not callable(lookup) or not callable(getattr(self.resolver, "resolve", None)):
            return None
        checked = request_place.resolve_server_place(self.resolver, place)
        if checked.unchanged:
            return None
        if checked.coords is not None:
            return check_coords(checked.coords[0], checked.coords[1])
        return unavailable(checked.reason or "place_unknown", checked.message)

    def weather_now(
        self,
        place: Any = None,
        latitude: Any = None,
        longitude: Any = None,
    ) -> dict[str, Any]:
        coords = self.resolve(place, latitude, longitude)
        if isinstance(coords, dict):
            return coords
        out = self._get(forecast_url(coords, kind="now", days=1), "now", coords, days=1)
        return self._named(out, place, latitude)

    def weather_forecast(
        self,
        place: Any = None,
        latitude: Any = None,
        longitude: Any = None,
        days: Any = DEFAULT_DAYS,
    ) -> dict[str, Any]:
        wanted = check_days(DEFAULT_DAYS if days is None else days)
        coords = self.resolve(place, latitude, longitude)
        if isinstance(coords, dict):
            return coords
        url = forecast_url(coords, kind="forecast", days=wanted)
        out = self._get(url, "forecast", coords, days=wanted)
        return self._named(out, place, latitude)

    def _named(self, out: dict[str, Any], place: Any, latitude: Any) -> dict[str, Any]:
        """The town taken for "where the person is", or for a name written in a case."""
        if isinstance(place, str) and out.get("available"):
            read_as = getattr(self.resolver, "read_as", None)
            town = read_as(place.strip()) if read_as else None
            if town:
                return {**out, "place_name": town}
        if place is None and latitude is None and out.get("available"):
            mine = getattr(self.resolver, "resolve_mine", None)
            found = mine() if mine else None
            if found:
                return {**out, "place_name": found[2]}
        return out

    def _get(self, url: str, kind: str, coords: Coords, *, days: int) -> dict[str, Any]:
        # A second check so a future change cannot send a name or another host.
        check_url(url)
        try:
            raw = self.transport.get(url, timeout=self.timeout, max_bytes=self.max_bytes)
        except TransportError as exc:
            reason = (
                exc.reason
                if exc.reason
                in {"no_network", "timeout", "oversize", "http_error", "forbidden_host"}
                else "no_network"
            )
            return unavailable(reason)
        data = parse_body(raw)
        if data is None:
            return unavailable("bad_response")
        if kind == "now":
            return _now_from(data, coords)
        return _forecast_from(data, coords, days)
