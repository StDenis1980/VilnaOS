# SPDX-License-Identifier: Apache-2.0
"""Units, number format and local calendar days for a weather report (D127).

Temperature, wind and precipitation are converted and formatted here, and
"today", "tomorrow", "the day after tomorrow" and the weekday are worked
out in the place's time zone — not by the model, and not in UTC. The start
of a local day is midnight in that zone, including across a change of the
clocks and across the international date line.

People-facing phrases use English gettext keys. Translations for Vilna's
fifteen languages live in this module so a caller can label a day without
the network.

New behaviour that changes a forecast the model sees is off by default:
``[weather] units`` in Gloxi's config, or ``GLOXI_WEATHER_UNITS`` in the
environment (the environment wins). Conversion and labelling helpers always
work when called directly; ``maybe_annotate`` is the hook a forecast client
should call, and it leaves the payload alone until the flag is on.
"""

from __future__ import annotations

import math
import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# The fifteen languages of Vilna (interface and tests).
LANGUAGES: tuple[str, ...] = (
    "uk",
    "en",
    "es",
    "pl",
    "de",
    "fr",
    "it",
    "ro",
    "cs",
    "lt",
    "ca",
    "ca@valencia",
    "gl",
    "eu",
    "pt",
)

# English gettext keys for relative days and weekdays (Monday first).
TODAY = "today"
TOMORROW = "tomorrow"
DAY_AFTER_TOMORROW = "the day after tomorrow"
YESTERDAY = "yesterday"
RELATIVE_KEYS: tuple[str, ...] = (YESTERDAY, TODAY, TOMORROW, DAY_AFTER_TOMORROW)
WEEKDAYS: tuple[str, ...] = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)

# English gettext keys for unit symbols.
CELSIUS = "°C"
FAHRENHEIT = "°F"
KMH = "km/h"
MS = "m/s"
MPH = "mph"
MM = "mm"
TEMPERATURE_UNITS: tuple[str, ...] = (CELSIUS, FAHRENHEIT)
WIND_UNITS: tuple[str, ...] = (KMH, MS, MPH)
PRECIPITATION_UNITS: tuple[str, ...] = (MM,)

# An international mile is exactly 1.609344 km (SI).
KMH_PER_MPH = Decimal("1.609344")
# 1 m/s is exactly 3.6 km/h.
KMH_PER_MS = Decimal("3.6")

# US customary weather: °F and mph. Precipitation stays in millimetres
# (the brief lists mm only). Territories that follow the same custom.
IMPERIAL_COUNTRIES = frozenset(
    {"US", "BS", "BZ", "KY", "PR", "PW", "FM", "MH", "GU", "AS", "VI", "MP"}
)
# The United Kingdom commonly uses °C with mph.
UK_COUNTRIES = frozenset({"GB"})

# Decimal point, even when the language would otherwise use a comma.
POINT_COUNTRIES = frozenset(
    {
        "US",
        "GB",
        "IE",
        "AU",
        "NZ",
        "MX",
        "PH",
        "IN",
        "NG",
        "KE",
        "ZA",
        "SG",
        "MY",
        "TH",
        "TW",
        "JP",
        "KR",
        "CN",
        "HK",
        "CA",
        "PR",
        "GU",
        "AS",
        "VI",
        "MP",
    }
)

# Environment variable that turns annotation of a forecast on (off by default).
FLAG_ENV = "GLOXI_WEATHER_UNITS"
_TRUE = frozenset({"1", "true", "yes", "on"})

# Countries whose everyday Spanish (or similar) still uses a decimal point.
# Canada: the point or the comma follows the language (en / fr), not the country.


class UnitsError(ValueError):
    """Bad arguments (a zone, a language, or a number the caller passed)."""


@dataclass(frozen=True)
class UnitSet:
    """The temperature, wind and precipitation units for a language/country."""

    temperature: str
    wind: str
    precipitation: str = MM


@dataclass(frozen=True)
class NumberFormat:
    """Decimal and grouping marks for a language and optional country."""

    decimal: str
    group: str


@dataclass(frozen=True)
class DayLabel:
    """A calendar day in the place's zone, labelled for a person."""

    date: date
    offset_days: int
    relative_key: str | None
    relative_text: str | None
    weekday_key: str
    weekday_text: str


# English key -> phrase in each language (relative days, weekdays, units).
_TEXT: dict[str, dict[str, str]] = {
    "uk": {
        TODAY: "сьогодні",
        TOMORROW: "завтра",
        DAY_AFTER_TOMORROW: "післязавтра",
        YESTERDAY: "вчора",
        "Monday": "понеділок",
        "Tuesday": "вівторок",
        "Wednesday": "середа",
        "Thursday": "четвер",
        "Friday": "п'ятниця",
        "Saturday": "субота",
        "Sunday": "неділя",
        CELSIUS: "°C",
        FAHRENHEIT: "°F",
        KMH: "км/год",
        MS: "м/с",
        MPH: "mph",
        MM: "мм",
    },
    "en": {
        TODAY: TODAY,
        TOMORROW: TOMORROW,
        DAY_AFTER_TOMORROW: DAY_AFTER_TOMORROW,
        YESTERDAY: YESTERDAY,
        "Monday": "Monday",
        "Tuesday": "Tuesday",
        "Wednesday": "Wednesday",
        "Thursday": "Thursday",
        "Friday": "Friday",
        "Saturday": "Saturday",
        "Sunday": "Sunday",
        CELSIUS: CELSIUS,
        FAHRENHEIT: FAHRENHEIT,
        KMH: KMH,
        MS: MS,
        MPH: MPH,
        MM: MM,
    },
    "es": {
        TODAY: "hoy",
        TOMORROW: "mañana",
        DAY_AFTER_TOMORROW: "pasado mañana",
        YESTERDAY: "ayer",
        "Monday": "lunes",
        "Tuesday": "martes",
        "Wednesday": "miércoles",
        "Thursday": "jueves",
        "Friday": "viernes",
        "Saturday": "sábado",
        "Sunday": "domingo",
        CELSIUS: CELSIUS,
        FAHRENHEIT: FAHRENHEIT,
        KMH: KMH,
        MS: MS,
        MPH: MPH,
        MM: MM,
    },
    "pl": {
        TODAY: "dzisiaj",
        TOMORROW: "jutro",
        DAY_AFTER_TOMORROW: "pojutrze",
        YESTERDAY: "wczoraj",
        "Monday": "poniedziałek",
        "Tuesday": "wtorek",
        "Wednesday": "środa",
        "Thursday": "czwartek",
        "Friday": "piątek",
        "Saturday": "sobota",
        "Sunday": "niedziela",
        CELSIUS: CELSIUS,
        FAHRENHEIT: FAHRENHEIT,
        KMH: KMH,
        MS: MS,
        MPH: MPH,
        MM: MM,
    },
    "de": {
        TODAY: "heute",
        TOMORROW: "morgen",
        DAY_AFTER_TOMORROW: "übermorgen",
        YESTERDAY: "gestern",
        "Monday": "Montag",
        "Tuesday": "Dienstag",
        "Wednesday": "Mittwoch",
        "Thursday": "Donnerstag",
        "Friday": "Freitag",
        "Saturday": "Samstag",
        "Sunday": "Sonntag",
        CELSIUS: CELSIUS,
        FAHRENHEIT: FAHRENHEIT,
        KMH: KMH,
        MS: MS,
        MPH: MPH,
        MM: MM,
    },
    "fr": {
        TODAY: "aujourd'hui",
        TOMORROW: "demain",
        DAY_AFTER_TOMORROW: "après-demain",
        YESTERDAY: "hier",
        "Monday": "lundi",
        "Tuesday": "mardi",
        "Wednesday": "mercredi",
        "Thursday": "jeudi",
        "Friday": "vendredi",
        "Saturday": "samedi",
        "Sunday": "dimanche",
        CELSIUS: CELSIUS,
        FAHRENHEIT: FAHRENHEIT,
        KMH: KMH,
        MS: MS,
        MPH: MPH,
        MM: MM,
    },
    "it": {
        TODAY: "oggi",
        TOMORROW: "domani",
        DAY_AFTER_TOMORROW: "dopodomani",
        YESTERDAY: "ieri",
        "Monday": "lunedì",
        "Tuesday": "martedì",
        "Wednesday": "mercoledì",
        "Thursday": "giovedì",
        "Friday": "venerdì",
        "Saturday": "sabato",
        "Sunday": "domenica",
        CELSIUS: CELSIUS,
        FAHRENHEIT: FAHRENHEIT,
        KMH: KMH,
        MS: MS,
        MPH: MPH,
        MM: MM,
    },
    "ro": {
        TODAY: "astăzi",
        TOMORROW: "mâine",
        DAY_AFTER_TOMORROW: "poimâine",
        YESTERDAY: "ieri",
        "Monday": "luni",
        "Tuesday": "marți",
        "Wednesday": "miercuri",
        "Thursday": "joi",
        "Friday": "vineri",
        "Saturday": "sâmbătă",
        "Sunday": "duminică",
        CELSIUS: CELSIUS,
        FAHRENHEIT: FAHRENHEIT,
        KMH: KMH,
        MS: MS,
        MPH: MPH,
        MM: MM,
    },
    "cs": {
        TODAY: "dnes",
        TOMORROW: "zítra",
        DAY_AFTER_TOMORROW: "pozítří",
        YESTERDAY: "včera",
        "Monday": "pondělí",
        "Tuesday": "úterý",
        "Wednesday": "středa",
        "Thursday": "čtvrtek",
        "Friday": "pátek",
        "Saturday": "sobota",
        "Sunday": "neděle",
        CELSIUS: CELSIUS,
        FAHRENHEIT: FAHRENHEIT,
        KMH: KMH,
        MS: MS,
        MPH: MPH,
        MM: MM,
    },
    "lt": {
        TODAY: "šiandien",
        TOMORROW: "rytoj",
        DAY_AFTER_TOMORROW: "poryt",
        YESTERDAY: "vakar",
        "Monday": "pirmadienis",
        "Tuesday": "antradienis",
        "Wednesday": "trečiadienis",
        "Thursday": "ketvirtadienis",
        "Friday": "penktadienis",
        "Saturday": "šeštadienis",
        "Sunday": "sekmadienis",
        CELSIUS: CELSIUS,
        FAHRENHEIT: FAHRENHEIT,
        KMH: KMH,
        MS: MS,
        MPH: MPH,
        MM: MM,
    },
    "ca": {
        TODAY: "avui",
        TOMORROW: "demà",
        DAY_AFTER_TOMORROW: "demà passat",
        YESTERDAY: "ahir",
        "Monday": "dilluns",
        "Tuesday": "dimarts",
        "Wednesday": "dimecres",
        "Thursday": "dijous",
        "Friday": "divendres",
        "Saturday": "dissabte",
        "Sunday": "diumenge",
        CELSIUS: CELSIUS,
        FAHRENHEIT: FAHRENHEIT,
        KMH: KMH,
        MS: MS,
        MPH: MPH,
        MM: MM,
    },
    "ca@valencia": {
        TODAY: "hui",
        TOMORROW: "demà",
        DAY_AFTER_TOMORROW: "demà passat",
        YESTERDAY: "ahir",
        "Monday": "dilluns",
        "Tuesday": "dimarts",
        "Wednesday": "dimecres",
        "Thursday": "dijous",
        "Friday": "divendres",
        "Saturday": "dissabte",
        "Sunday": "diumenge",
        CELSIUS: CELSIUS,
        FAHRENHEIT: FAHRENHEIT,
        KMH: KMH,
        MS: MS,
        MPH: MPH,
        MM: MM,
    },
    "gl": {
        TODAY: "hoxe",
        TOMORROW: "mañá",
        DAY_AFTER_TOMORROW: "pasado mañá",
        YESTERDAY: "onte",
        "Monday": "luns",
        "Tuesday": "martes",
        "Wednesday": "mércores",
        "Thursday": "xoves",
        "Friday": "venres",
        "Saturday": "sábado",
        "Sunday": "domingo",
        CELSIUS: CELSIUS,
        FAHRENHEIT: FAHRENHEIT,
        KMH: KMH,
        MS: MS,
        MPH: MPH,
        MM: MM,
    },
    "eu": {
        TODAY: "gaur",
        TOMORROW: "bihar",
        DAY_AFTER_TOMORROW: "etzi",
        YESTERDAY: "atzo",
        "Monday": "astelehena",
        "Tuesday": "asteartea",
        "Wednesday": "asteazkena",
        "Thursday": "osteguna",
        "Friday": "ostirala",
        "Saturday": "larunbata",
        "Sunday": "igandea",
        CELSIUS: CELSIUS,
        FAHRENHEIT: FAHRENHEIT,
        KMH: KMH,
        MS: MS,
        MPH: MPH,
        MM: MM,
    },
    "pt": {
        TODAY: "hoje",
        TOMORROW: "amanhã",
        DAY_AFTER_TOMORROW: "depois de amanhã",
        YESTERDAY: "ontem",
        "Monday": "segunda-feira",
        "Tuesday": "terça-feira",
        "Wednesday": "quarta-feira",
        "Thursday": "quinta-feira",
        "Friday": "sexta-feira",
        "Saturday": "sábado",
        "Sunday": "domingo",
        CELSIUS: CELSIUS,
        FAHRENHEIT: FAHRENHEIT,
        KMH: KMH,
        MS: MS,
        MPH: MPH,
        MM: MM,
    },
}


def _truthy(value: object) -> bool:
    if isinstance(value, bool):
        return value
    return isinstance(value, str) and value.strip().casefold() in _TRUE


def config_path(env: Mapping[str, str] | None = None) -> Path:
    """Gloxi's config file (the same path ``gloxi.config`` uses)."""
    environ = os.environ if env is None else env
    base = environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "gloxi" / "config.toml"


def _config_flag(env: Mapping[str, str]) -> bool:
    """``[weather] units`` in the config file; missing or unreadable is off."""
    path = config_path(env)
    try:
        if not path.is_file():
            return False
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError, MemoryError):
        return False
    weather = data.get("weather") if isinstance(data, dict) else None
    if not isinstance(weather, dict) or "units" not in weather:
        return False
    return _truthy(weather.get("units"))


def units_enabled(env: Mapping[str, str] | None = None) -> bool:
    """Whether a forecast should be annotated with local units and day names.

    Off by default. ``GLOXI_WEATHER_UNITS`` wins when it is set and not empty
    (``1`` / ``true`` / ``yes`` / ``on``, any case, with surrounding spaces).
    Any other non-empty value turns the flag off. An empty value defers to
    ``[weather] units`` in the config file, which is also off when missing
    or unreadable.
    """
    environ = os.environ if env is None else env
    raw = environ.get(FLAG_ENV)
    if raw is not None and str(raw).strip() != "":
        return str(raw).strip().casefold() in _TRUE
    return _config_flag(environ)


def normalize_language(language: str | None) -> str:
    """One of ``LANGUAGES``, or ``en`` when the tag is missing or unknown."""
    if not isinstance(language, str) or not language.strip():
        return "en"
    text = language.strip().replace("-", "_")
    lower = text.casefold()
    if "valencia" in lower:
        return "ca@valencia"
    primary = lower.split("@", 1)[0].split("_", 1)[0]
    if primary in LANGUAGES:
        return primary
    return "en"


def normalize_country(country: str | None) -> str | None:
    """An ISO 3166-1 alpha-2 code, or ``None`` when it is missing or unusable.

    ``UK`` is accepted as ``GB``.
    """
    if not isinstance(country, str) or not country.strip():
        return None
    code = country.strip().upper()
    if code == "UK":
        code = "GB"
    if len(code) == 2 and code.isalpha():
        return code
    return None


def phrase(key: str, language: str | None) -> str:
    """The phrase for an English gettext key in ``language`` (else the key)."""
    lang = normalize_language(language)
    table = _TEXT.get(lang) or _TEXT["en"]
    if key in table:
        return table[key]
    return key


def number_format(language: str | None, country: str | None = None) -> NumberFormat:
    """Decimal comma or point, and the thousands separator, by language/country.

    The language picks the default (English: a point; the other fourteen: a
    comma). A country in ``POINT_COUNTRIES`` forces a point, except Canada,
    where English uses a point and French uses a comma.
    """
    lang = normalize_language(language)
    code = normalize_country(country)
    use_point = lang == "en"
    if code in POINT_COUNTRIES and not (code == "CA" and lang == "fr"):
        use_point = True
    if code == "CA" and lang == "fr":
        use_point = False
    if use_point:
        return NumberFormat(".", ",")
    # Space grouping for most comma locales; a point for de/es/it/pt and
    # neighbouring typographic traditions.
    if lang in {"de", "es", "it", "pt", "ca", "ca@valencia", "gl", "ro"}:
        return NumberFormat(",", ".")
    return NumberFormat(",", "\u00a0")


def choose_units(
    language: str | None = None,
    country: str | None = None,
    *,
    preference: str | None = None,
) -> UnitSet:
    """Units for a language and country, or an explicit preference.

    ``preference``: ``metric`` (°C, km/h, mm), ``imperial`` (°F, mph, mm),
    ``uk`` (°C, mph, mm), or a wind override ``m/s`` (with °C and mm).
    Without a preference, US-style countries get imperial, GB gets the UK
    mix, and everyone else gets metric — including English with no country,
    because Vilna's default audience is European.
    """
    del language  # units follow the country (or the preference), not the language
    if preference is not None:
        wanted = preference.strip().casefold() if isinstance(preference, str) else ""
        if wanted in {"metric", "si"}:
            return UnitSet(CELSIUS, KMH, MM)
        if wanted in {"imperial", "us"}:
            return UnitSet(FAHRENHEIT, MPH, MM)
        if wanted in {"uk", "gb"}:
            return UnitSet(CELSIUS, MPH, MM)
        if wanted in {"m/s", "ms", "si_ms"}:
            return UnitSet(CELSIUS, MS, MM)
        raise UnitsError("preference must be metric, imperial, uk, or m/s")
    code = normalize_country(country)
    if code in IMPERIAL_COUNTRIES:
        return UnitSet(FAHRENHEIT, MPH, MM)
    if code in UK_COUNTRIES:
        return UnitSet(CELSIUS, MPH, MM)
    return UnitSet(CELSIUS, KMH, MM)


def _finite(value: object, what: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, int | float | Decimal):
        raise UnitsError(f"{what} must be a finite number")
    if isinstance(value, float) and not math.isfinite(value):
        raise UnitsError(f"{what} must be a finite number")
    try:
        number = Decimal(str(value))
    except (ValueError, ArithmeticError) as exc:
        raise UnitsError(f"{what} must be a finite number") from exc
    if not number.is_finite():
        raise UnitsError(f"{what} must be a finite number")
    return number


def celsius_to_fahrenheit(celsius: float | int | Decimal) -> float:
    """°F = °C × 9/5 + 32."""
    c = _finite(celsius, "temperature")
    return float(c * Decimal(9) / Decimal(5) + Decimal(32))


def fahrenheit_to_celsius(fahrenheit: float | int | Decimal) -> float:
    """°C = (°F − 32) × 5/9."""
    f = _finite(fahrenheit, "temperature")
    return float((f - Decimal(32)) * Decimal(5) / Decimal(9))


def convert_temperature(value: float | int | Decimal, from_unit: str, to_unit: str) -> float:
    """Convert a temperature between °C and °F. Same unit is a no-op."""
    if from_unit not in TEMPERATURE_UNITS or to_unit not in TEMPERATURE_UNITS:
        raise UnitsError("temperature unit must be °C or °F")
    amount = float(_finite(value, "temperature"))
    if from_unit == to_unit:
        return amount
    if from_unit == CELSIUS:
        return celsius_to_fahrenheit(amount)
    return fahrenheit_to_celsius(amount)


def convert_wind(value: float | int | Decimal, from_unit: str, to_unit: str) -> float:
    """Convert a wind speed between km/h, m/s and mph."""
    if from_unit not in WIND_UNITS or to_unit not in WIND_UNITS:
        raise UnitsError("wind unit must be km/h, m/s or mph")
    amount = _finite(value, "wind")
    if from_unit == to_unit:
        return float(amount)
    kmh = _to_kmh(amount, from_unit)
    return float(_from_kmh(kmh, to_unit))


def _to_kmh(amount: Decimal, unit: str) -> Decimal:
    if unit == KMH:
        return amount
    if unit == MS:
        return amount * KMH_PER_MS
    return amount * KMH_PER_MPH


def _from_kmh(kmh: Decimal, unit: str) -> Decimal:
    if unit == KMH:
        return kmh
    if unit == MS:
        return kmh / KMH_PER_MS
    return kmh / KMH_PER_MPH


def convert_precipitation(
    value: float | int | Decimal, from_unit: str = MM, to_unit: str = MM
) -> float:
    """Precipitation stays in millimetres (the only unit this module uses)."""
    if from_unit not in PRECIPITATION_UNITS or to_unit not in PRECIPITATION_UNITS:
        raise UnitsError("precipitation unit must be mm")
    return float(_finite(value, "precipitation"))


def _rounded(value: Decimal, decimals: int) -> Decimal:
    if decimals < 0 or decimals > 8:
        raise UnitsError("decimals must be a whole number from 0 to 8")
    quant = Decimal("1") if decimals == 0 else Decimal("0." + "0" * (decimals - 1) + "1")
    return value.quantize(quant, rounding=ROUND_HALF_UP)


def format_number(
    value: float | int | Decimal,
    language: str | None,
    country: str | None = None,
    *,
    decimals: int = 1,
) -> str:
    """A number with the decimal mark of the language/country.

    Trailing zeros after the decimal mark are dropped, so 12.0 with one
    decimal becomes ``12``, not ``12,0``. Thousands are grouped from the
    right of the integer part.
    """
    if isinstance(decimals, bool) or not isinstance(decimals, int):
        raise UnitsError("decimals must be a whole number from 0 to 8")
    amount = _rounded(_finite(value, "number"), decimals)
    if amount == 0:
        amount = Decimal(0)
    sign = "-" if amount < 0 else ""
    amount = abs(amount)
    raw = format(amount, "f")
    if "." in raw:
        whole, frac = raw.split(".", 1)
        frac = frac.rstrip("0")
    else:
        whole, frac = raw, ""
    marks = number_format(language, country)
    grouped = _group(whole, marks.group)
    if frac:
        return f"{sign}{grouped}{marks.decimal}{frac}"
    return f"{sign}{grouped}"


def _group(digits: str, separator: str) -> str:
    if len(digits) <= 3 or not separator:
        return digits
    parts: list[str] = []
    rest = digits
    while len(rest) > 3:
        parts.append(rest[-3:])
        rest = rest[:-3]
    parts.append(rest)
    return separator.join(reversed(parts))


def format_measure(
    value: float | int | Decimal,
    unit_key: str,
    language: str | None,
    country: str | None = None,
    *,
    decimals: int = 1,
) -> str:
    """A formatted number, a space, and the unit symbol in ``language``."""
    number = format_number(value, language, country, decimals=decimals)
    return f"{number} {phrase(unit_key, language)}"


def format_temperature(
    celsius: float | int | Decimal,
    language: str | None,
    country: str | None = None,
    *,
    preference: str | None = None,
    decimals: int = 1,
) -> str:
    """Format a Celsius value in the units that language/country prefers."""
    units = choose_units(language, country, preference=preference)
    amount = convert_temperature(celsius, CELSIUS, units.temperature)
    return format_measure(amount, units.temperature, language, country, decimals=decimals)


def format_wind(
    kmh: float | int | Decimal,
    language: str | None,
    country: str | None = None,
    *,
    preference: str | None = None,
    decimals: int = 1,
) -> str:
    """Format a km/h wind speed in the units that language/country prefers."""
    units = choose_units(language, country, preference=preference)
    amount = convert_wind(kmh, KMH, units.wind)
    return format_measure(amount, units.wind, language, country, decimals=decimals)


def format_precipitation(
    mm: float | int | Decimal,
    language: str | None,
    country: str | None = None,
    *,
    preference: str | None = None,
    decimals: int = 1,
) -> str:
    """Format a precipitation total in millimetres."""
    units = choose_units(language, country, preference=preference)
    amount = convert_precipitation(mm, MM, units.precipitation)
    return format_measure(amount, units.precipitation, language, country, decimals=decimals)


def place_zone(name: str) -> ZoneInfo:
    """The IANA time zone of a place. Unknown or unsafe names are rejected."""
    if not isinstance(name, str) or not name or len(name) > 64:
        raise UnitsError("timezone must be an IANA name")
    if ".." in name or name.startswith("/") or "\\" in name or "\x00" in name:
        raise UnitsError("timezone must be an IANA name")
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, KeyError, ValueError, OSError) as exc:
        raise UnitsError(f"unknown timezone {name!r}") from exc


def as_local(moment: datetime, zone: str | ZoneInfo) -> datetime:
    """``moment`` in the place's zone. A naive datetime is rejected."""
    tz = zone if isinstance(zone, ZoneInfo) else place_zone(zone)
    if moment.tzinfo is None:
        raise UnitsError("datetime must be timezone-aware, not a naive clock")
    return moment.astimezone(tz)


def local_date(moment: datetime, zone: str | ZoneInfo) -> date:
    """The calendar date of ``moment`` in the place's zone, not in UTC."""
    return as_local(moment, zone).date()


def day_start(day: date, zone: str | ZoneInfo) -> datetime:
    """Midnight at the beginning of ``day`` in the place's zone."""
    tz = zone if isinstance(zone, ZoneInfo) else place_zone(zone)
    if not isinstance(day, date) or isinstance(day, datetime):
        raise UnitsError("day must be a calendar date")
    return datetime.combine(day, time.min, tz)


def day_bounds(day: date, zone: str | ZoneInfo) -> tuple[datetime, datetime]:
    """The half-open ``[start, next_start)`` of a local calendar day.

    The length is 23, 24 or 25 hours on a daylight-saving transition, but
    the next calendar day still starts at the following midnight, not
    twenty-four hours later.
    """
    tz = zone if isinstance(zone, ZoneInfo) else place_zone(zone)
    start = day_start(day, tz)
    nxt = day + timedelta(days=1)
    return start, day_start(nxt, tz)


def offset_days(target: date, *, now: datetime, zone: str | ZoneInfo) -> int:
    """How many local midnights from the place's today to ``target``.

    This is a difference of calendar dates in the place's zone, not a
    count of 24-hour periods and not a UTC date.
    """
    if not isinstance(target, date) or isinstance(target, datetime):
        raise UnitsError("target must be a calendar date")
    return (target - local_date(now, zone)).days


def weekday_key(day: date) -> str:
    """English weekday gettext key (Monday … Sunday)."""
    if not isinstance(day, date) or isinstance(day, datetime):
        raise UnitsError("day must be a calendar date")
    return WEEKDAYS[day.weekday()]


def weekday_name(day: date, language: str | None) -> str:
    """The weekday in ``language``."""
    return phrase(weekday_key(day), language)


def relative_key_for(offset: int) -> str | None:
    """The English relative-day key for −1, 0, 1 or 2; otherwise ``None``."""
    if isinstance(offset, bool) or not isinstance(offset, int):
        raise UnitsError("offset must be a whole number of days")
    return {
        -1: YESTERDAY,
        0: TODAY,
        1: TOMORROW,
        2: DAY_AFTER_TOMORROW,
    }.get(offset)


def label_day(
    target: date | datetime,
    *,
    now: datetime,
    zone: str | ZoneInfo,
    language: str | None = "en",
) -> DayLabel:
    """Today / tomorrow / the day after tomorrow / yesterday, plus the weekday.

    ``target`` may be a calendar date (already in the place's zone, as
    Open-Meteo daily dates are) or an aware instant. The relative word and
    the weekday are computed in ``zone`` against ``now``.
    """
    tz = zone if isinstance(zone, ZoneInfo) else place_zone(zone)
    if isinstance(target, datetime):
        day = local_date(target, tz)
    elif isinstance(target, date):
        day = target
    else:
        raise UnitsError("target must be a calendar date or an aware datetime")
    offset = offset_days(day, now=now, zone=tz)
    rel = relative_key_for(offset)
    wkey = weekday_key(day)
    return DayLabel(
        date=day,
        offset_days=offset,
        relative_key=rel,
        relative_text=phrase(rel, language) if rel is not None else None,
        weekday_key=wkey,
        weekday_text=phrase(wkey, language),
    )


def parse_local_clock(text: str, zone: str | ZoneInfo) -> datetime:
    """An Open-Meteo local clock (``YYYY-MM-DD`` or ``YYYY-MM-DDTHH:MM[:SS]``).

    A string without an offset is the wall clock in ``zone``. A string with
    an offset is converted into that zone. Naive and aware results are
    always timezone-aware.
    """
    tz = zone if isinstance(zone, ZoneInfo) else place_zone(zone)
    if not isinstance(text, str) or not text or len(text) > 40:
        raise UnitsError("not a local date or time")
    try:
        if len(text) == 10:
            return day_start(date.fromisoformat(text), tz)
        moment = datetime.fromisoformat(text)
    except (ValueError, OverflowError) as exc:
        raise UnitsError("not a local date or time") from exc
    if moment.tzinfo is None:
        return moment.replace(tzinfo=tz)
    return moment.astimezone(tz)


def _copy_leaf(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _copy_leaf(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_copy_leaf(v) for v in value]
    return value


def _annotate_day(
    row: dict[str, Any],
    *,
    now: datetime,
    zone: str | ZoneInfo,
    language: str | None,
    country: str | None,
    preference: str | None,
) -> dict[str, Any]:
    out = _copy_leaf(row)
    raw_date = row.get("date")
    if isinstance(raw_date, str):
        try:
            label = label_day(date.fromisoformat(raw_date), now=now, zone=zone, language=language)
        except (ValueError, UnitsError):
            label = None
        if label is not None:
            out["day"] = label.relative_key
            out["day_text"] = label.relative_text
            out["weekday"] = label.weekday_key
            out["weekday_text"] = label.weekday_text
            out["offset_days"] = label.offset_days
    _format_fields(out, row, language, country, preference)
    return out


def _format_fields(
    out: dict[str, Any],
    source: Mapping[str, Any],
    language: str | None,
    country: str | None,
    preference: str | None,
) -> None:
    mapping = (
        ("temperature_c", "temperature", format_temperature),
        ("feels_like_c", "feels_like", format_temperature),
        ("temperature_min_c", "temperature_min", format_temperature),
        ("temperature_max_c", "temperature_max", format_temperature),
        ("feels_like_min_c", "feels_like_min", format_temperature),
        ("feels_like_max_c", "feels_like_max", format_temperature),
        ("wind_kmh", "wind", format_wind),
        ("precipitation_mm", "precipitation", format_precipitation),
    )
    for src, dest, formatter in mapping:
        raw = source.get(src)
        if raw is None:
            continue
        try:
            out[dest] = formatter(raw, language, country, preference=preference)
        except UnitsError:
            continue


def annotate(
    data: Mapping[str, Any],
    *,
    now: datetime,
    language: str | None = "en",
    country: str | None = None,
    preference: str | None = None,
    zone: str | ZoneInfo | None = None,
) -> dict[str, Any]:
    """Add local day labels and formatted measures to a compact forecast.

    The original SI numbers (``temperature_c``, ``wind_kmh``,
    ``precipitation_mm``, …) are kept. When ``available`` is false, the
    payload is copied and no numbers or days are invented. The zone comes
    from ``zone`` or from ``data['timezone']``.
    """
    if not isinstance(data, Mapping):
        raise UnitsError("forecast must be a mapping")
    out = _copy_leaf(dict(data))
    if out.get("available") is False:
        return out
    try:
        tz = zone if zone is not None else place_zone(str(data.get("timezone") or ""))
    except UnitsError:
        return out
    if "date" in data or "time" in data:
        raw_time = data.get("time") or data.get("date")
        if isinstance(raw_time, str):
            try:
                instant = parse_local_clock(raw_time, tz)
                label = label_day(instant, now=now, zone=tz, language=language)
            except UnitsError:
                label = None
            if label is not None:
                out["day"] = label.relative_key
                out["day_text"] = label.relative_text
                out["weekday"] = label.weekday_key
                out["weekday_text"] = label.weekday_text
                out["offset_days"] = label.offset_days
        _format_fields(out, data, language, country, preference)
    days = data.get("days")
    if isinstance(days, list):
        labelled: list[Any] = []
        for row in days:
            if isinstance(row, dict):
                labelled.append(
                    _annotate_day(
                        row,
                        now=now,
                        zone=tz,
                        language=language,
                        country=country,
                        preference=preference,
                    )
                )
            else:
                labelled.append(_copy_leaf(row))
        out["days"] = labelled
    return out


def maybe_annotate(
    data: Mapping[str, Any],
    *,
    now: datetime,
    language: str | None = "en",
    country: str | None = None,
    preference: str | None = None,
    zone: str | ZoneInfo | None = None,
    env: Mapping[str, str] | None = None,
) -> Mapping[str, Any]:
    """``annotate`` when the flag is on; otherwise the payload unchanged."""
    if not units_enabled(env):
        return data
    return annotate(
        data,
        now=now,
        language=language,
        country=country,
        preference=preference,
        zone=zone,
    )
