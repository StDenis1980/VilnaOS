# SPDX-License-Identifier: Apache-2.0
"""Units, decimal marks, and local calendar days for a weather report (D127).

Every name, street and measured figure here is invented. Time zones are
public IANA names (Madrid, Kyiv, Vilnius, Lisbon, and a pair of places on
either side of the international date line). No test opens a network
connection or calls Open-Meteo.
"""

from __future__ import annotations

import math
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from vilna_mcp_weather import units

# Invented figures for a made-up street in each city; the zone is the IANA one.
MADRID = ZoneInfo("Europe/Madrid")
KYIV = ZoneInfo("Europe/Kyiv")
VILNIUS = ZoneInfo("Europe/Vilnius")
LISBON = ZoneInfo("Europe/Lisbon")
# Line Islands (UTC+14) and Tutuila (UTC−11): 25 hours apart, so their
# calendar dates differ for most of the day, and can differ by two days.
KIRITIMATI = ZoneInfo("Pacific/Kiritimati")
PAGO_PAGO = ZoneInfo("Pacific/Pago_Pago")

# Wednesday 10 March 2027, 09:30 in Madrid (invented "now" for ordinary days).
NOW_MADRID = datetime(2027, 3, 10, 9, 30, tzinfo=MADRID)

# EU spring-forward Sunday in 2026: 01:00 UTC, so 02:00 → 03:00 in Madrid,
# 01:00 → 02:00 in Lisbon, 03:00 → 04:00 in Vilnius.
SPRING = date(2026, 3, 29)
# EU fall-back Sunday in 2026: 01:00 UTC, 03:00 → 02:00 in Madrid.
FALL = date(2026, 10, 25)

LANGUAGES = units.LANGUAGES

# Expected weekday / relative phrases (English keys and the 15 translations).
RELATIVE = {
    "uk": {
        units.TODAY: "сьогодні",
        units.TOMORROW: "завтра",
        units.DAY_AFTER_TOMORROW: "післязавтра",
        units.YESTERDAY: "вчора",
    },
    "en": {
        units.TODAY: "today",
        units.TOMORROW: "tomorrow",
        units.DAY_AFTER_TOMORROW: "the day after tomorrow",
        units.YESTERDAY: "yesterday",
    },
    "es": {
        units.TODAY: "hoy",
        units.TOMORROW: "mañana",
        units.DAY_AFTER_TOMORROW: "pasado mañana",
        units.YESTERDAY: "ayer",
    },
    "pl": {
        units.TODAY: "dzisiaj",
        units.TOMORROW: "jutro",
        units.DAY_AFTER_TOMORROW: "pojutrze",
        units.YESTERDAY: "wczoraj",
    },
    "de": {
        units.TODAY: "heute",
        units.TOMORROW: "morgen",
        units.DAY_AFTER_TOMORROW: "übermorgen",
        units.YESTERDAY: "gestern",
    },
    "fr": {
        units.TODAY: "aujourd'hui",
        units.TOMORROW: "demain",
        units.DAY_AFTER_TOMORROW: "après-demain",
        units.YESTERDAY: "hier",
    },
    "it": {
        units.TODAY: "oggi",
        units.TOMORROW: "domani",
        units.DAY_AFTER_TOMORROW: "dopodomani",
        units.YESTERDAY: "ieri",
    },
    "ro": {
        units.TODAY: "astăzi",
        units.TOMORROW: "mâine",
        units.DAY_AFTER_TOMORROW: "poimâine",
        units.YESTERDAY: "ieri",
    },
    "cs": {
        units.TODAY: "dnes",
        units.TOMORROW: "zítra",
        units.DAY_AFTER_TOMORROW: "pozítří",
        units.YESTERDAY: "včera",
    },
    "lt": {
        units.TODAY: "šiandien",
        units.TOMORROW: "rytoj",
        units.DAY_AFTER_TOMORROW: "poryt",
        units.YESTERDAY: "vakar",
    },
    "ca": {
        units.TODAY: "avui",
        units.TOMORROW: "demà",
        units.DAY_AFTER_TOMORROW: "demà passat",
        units.YESTERDAY: "ahir",
    },
    "ca@valencia": {
        units.TODAY: "hui",
        units.TOMORROW: "demà",
        units.DAY_AFTER_TOMORROW: "demà passat",
        units.YESTERDAY: "ahir",
    },
    "gl": {
        units.TODAY: "hoxe",
        units.TOMORROW: "mañá",
        units.DAY_AFTER_TOMORROW: "pasado mañá",
        units.YESTERDAY: "onte",
    },
    "eu": {
        units.TODAY: "gaur",
        units.TOMORROW: "bihar",
        units.DAY_AFTER_TOMORROW: "etzi",
        units.YESTERDAY: "atzo",
    },
    "pt": {
        units.TODAY: "hoje",
        units.TOMORROW: "amanhã",
        units.DAY_AFTER_TOMORROW: "depois de amanhã",
        units.YESTERDAY: "ontem",
    },
}

WEEKDAYS = {
    "uk": (
        "понеділок",
        "вівторок",
        "середа",
        "четвер",
        "п'ятниця",
        "субота",
        "неділя",
    ),
    "en": (
        "Monday",
        "Tuesday",
        "Wednesday",
        "Thursday",
        "Friday",
        "Saturday",
        "Sunday",
    ),
    "es": ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"),
    "pl": (
        "poniedziałek",
        "wtorek",
        "środa",
        "czwartek",
        "piątek",
        "sobota",
        "niedziela",
    ),
    "de": (
        "Montag",
        "Dienstag",
        "Mittwoch",
        "Donnerstag",
        "Freitag",
        "Samstag",
        "Sonntag",
    ),
    "fr": ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"),
    "it": (
        "lunedì",
        "martedì",
        "mercoledì",
        "giovedì",
        "venerdì",
        "sabato",
        "domenica",
    ),
    "ro": ("luni", "marți", "miercuri", "joi", "vineri", "sâmbătă", "duminică"),
    "cs": ("pondělí", "úterý", "středa", "čtvrtek", "pátek", "sobota", "neděle"),
    "lt": (
        "pirmadienis",
        "antradienis",
        "trečiadienis",
        "ketvirtadienis",
        "penktadienis",
        "šeštadienis",
        "sekmadienis",
    ),
    "ca": (
        "dilluns",
        "dimarts",
        "dimecres",
        "dijous",
        "divendres",
        "dissabte",
        "diumenge",
    ),
    "ca@valencia": (
        "dilluns",
        "dimarts",
        "dimecres",
        "dijous",
        "divendres",
        "dissabte",
        "diumenge",
    ),
    "gl": ("luns", "martes", "mércores", "xoves", "venres", "sábado", "domingo"),
    "eu": (
        "astelehena",
        "asteartea",
        "asteazkena",
        "osteguna",
        "ostirala",
        "larunbata",
        "igandea",
    ),
    "pt": (
        "segunda-feira",
        "terça-feira",
        "quarta-feira",
        "quinta-feira",
        "sexta-feira",
        "sábado",
        "domingo",
    ),
}

# A Monday..Sunday in March 2027 (the 8th is a Monday).
WEEK = tuple(date(2027, 3, 8 + i) for i in range(7))


def real_length(start: datetime, end: datetime) -> timedelta:
    """Elapsed time between two aware instants (wall-clock subtraction is wrong)."""
    return end.astimezone(UTC) - start.astimezone(UTC)


# -- language, country, phrases ------------------------------------------------


def test_languages_are_the_fifteen_of_vilna():
    assert units.LANGUAGES == (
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


@pytest.mark.parametrize(
    ("raw", "want"),
    [
        ("uk", "uk"),
        ("UK", "uk"),
        ("uk_UA", "uk"),
        ("uk-UA", "uk"),
        ("en", "en"),
        ("en_US", "en"),
        ("ca", "ca"),
        ("ca_ES", "ca"),
        ("ca@valencia", "ca@valencia"),
        ("ca-ES@valencia", "ca@valencia"),
        ("ca_ES@valencia", "ca@valencia"),
        ("CA-valencia", "ca@valencia"),
        ("pt_BR", "pt"),
        ("", "en"),
        (None, "en"),
        ("zz", "en"),
        ("  es  ", "es"),
    ],
)
def test_normalize_language(raw, want):
    assert units.normalize_language(raw) == want


@pytest.mark.parametrize(
    ("raw", "want"),
    [
        ("es", "ES"),
        ("US", "US"),
        ("us", "US"),
        ("UK", "GB"),
        ("uk", "GB"),
        ("GB", "GB"),
        ("", None),
        (None, None),
        ("USA", None),
        ("E", None),
        ("12", None),
        ("  pt  ", "PT"),
    ],
)
def test_normalize_country(raw, want):
    assert units.normalize_country(raw) == want


@pytest.mark.parametrize("lang", LANGUAGES)
def test_relative_phrases_in_every_language(lang):
    for key, text in RELATIVE[lang].items():
        assert units.phrase(key, lang) == text


@pytest.mark.parametrize("lang", LANGUAGES)
def test_weekday_names_in_every_language(lang):
    for i, day in enumerate(WEEK):
        assert units.weekday_name(day, lang) == WEEKDAYS[lang][i]
        assert units.weekday_key(day) == units.WEEKDAYS[i]


def test_valencian_today_is_hui_not_avui():
    assert units.phrase(units.TODAY, "ca") == "avui"
    assert units.phrase(units.TODAY, "ca@valencia") == "hui"
    assert units.phrase(units.TODAY, "ca_ES@valencia") == "hui"


def test_unknown_phrase_key_is_returned_as_is():
    assert units.phrase("not a key", "uk") == "not a key"


# -- units and conversion ------------------------------------------------------


def test_metric_is_the_default_including_english_without_a_country():
    for lang in LANGUAGES:
        got = units.choose_units(lang)
        assert got.temperature == units.CELSIUS
        assert got.wind == units.KMH
        assert got.precipitation == units.MM


def test_us_and_similar_countries_use_fahrenheit_and_mph():
    got = units.choose_units("en", "US")
    assert got == units.UnitSet(units.FAHRENHEIT, units.MPH, units.MM)
    assert units.choose_units("es", "PR").temperature == units.FAHRENHEIT


def test_united_kingdom_uses_celsius_and_mph():
    got = units.choose_units("en", "GB")
    assert got == units.UnitSet(units.CELSIUS, units.MPH, units.MM)
    assert units.choose_units("en", "UK") == got


def test_spain_portugal_ukraine_lithuania_stay_metric():
    for country in ("ES", "PT", "UA", "LT"):
        got = units.choose_units("en", country)
        assert got == units.UnitSet(units.CELSIUS, units.KMH, units.MM)


@pytest.mark.parametrize(
    ("pref", "temp", "wind"),
    [
        ("metric", units.CELSIUS, units.KMH),
        ("SI", units.CELSIUS, units.KMH),
        ("imperial", units.FAHRENHEIT, units.MPH),
        ("US", units.FAHRENHEIT, units.MPH),
        ("uk", units.CELSIUS, units.MPH),
        ("gb", units.CELSIUS, units.MPH),
        ("m/s", units.CELSIUS, units.MS),
        ("ms", units.CELSIUS, units.MS),
    ],
)
def test_preference_overrides_the_country(pref, temp, wind):
    got = units.choose_units("en", "US", preference=pref)
    assert got.temperature == temp
    assert got.wind == wind
    assert got.precipitation == units.MM


def test_unknown_preference_is_rejected():
    with pytest.raises(units.UnitsError, match="preference"):
        units.choose_units("en", preference="stone")


def test_celsius_fahrenheit_known_values():
    assert units.celsius_to_fahrenheit(0) == 32
    assert units.celsius_to_fahrenheit(100) == 212
    assert units.celsius_to_fahrenheit(-40) == -40
    assert units.celsius_to_fahrenheit(10) == 50
    assert units.celsius_to_fahrenheit(36.5) == pytest.approx(97.7)
    assert units.fahrenheit_to_celsius(32) == 0
    assert units.fahrenheit_to_celsius(212) == 100
    assert units.fahrenheit_to_celsius(-40) == -40
    assert units.fahrenheit_to_celsius(50) == 10


def test_convert_temperature_round_trip_and_same_unit():
    assert units.convert_temperature(12.5, units.CELSIUS, units.CELSIUS) == 12.5
    assert units.convert_temperature(50, units.FAHRENHEIT, units.FAHRENHEIT) == 50
    back = units.convert_temperature(
        units.convert_temperature(7, units.CELSIUS, units.FAHRENHEIT),
        units.FAHRENHEIT,
        units.CELSIUS,
    )
    assert back == pytest.approx(7)


def test_wind_known_values():
    # 1 m/s is exactly 3.6 km/h; 1 mph is exactly 1.609344 km/h.
    assert units.convert_wind(3.6, units.KMH, units.MS) == pytest.approx(1)
    assert units.convert_wind(1, units.MS, units.KMH) == pytest.approx(3.6)
    assert units.convert_wind(1.609344, units.KMH, units.MPH) == pytest.approx(1)
    assert units.convert_wind(1, units.MPH, units.KMH) == pytest.approx(1.609344)
    assert units.convert_wind(36, units.KMH, units.MS) == pytest.approx(10)
    assert units.convert_wind(16.09344, units.KMH, units.MPH) == pytest.approx(10)
    assert units.convert_wind(10, units.MS, units.MPH) == pytest.approx(10 * 3.6 / 1.609344)
    assert units.convert_wind(20, units.KMH, units.KMH) == 20


def test_precipitation_stays_in_millimetres():
    assert units.convert_precipitation(3.25) == 3.25
    assert units.convert_precipitation(0, units.MM, units.MM) == 0
    with pytest.raises(units.UnitsError, match="mm"):
        units.convert_precipitation(1, "in", units.MM)


def test_non_finite_and_bool_values_are_rejected():
    for bad in (True, False, math.inf, -math.inf, math.nan, "12", None, object()):
        with pytest.raises(units.UnitsError):
            units.celsius_to_fahrenheit(bad)
        with pytest.raises(units.UnitsError):
            units.convert_wind(bad, units.KMH, units.MS)


def test_unknown_temperature_or_wind_unit_is_rejected():
    with pytest.raises(units.UnitsError, match="temperature unit"):
        units.convert_temperature(1, units.CELSIUS, "K")
    with pytest.raises(units.UnitsError, match="wind unit"):
        units.convert_wind(1, units.KMH, "kn")


# -- number format -------------------------------------------------------------


def test_decimal_comma_for_the_european_languages():
    comma_langs = [lang for lang in LANGUAGES if lang != "en"]
    for lang in comma_langs:
        assert units.format_number(12.5, lang) == "12,5"
        assert units.format_number(-2.25, lang, decimals=2) == "-2,25"


def test_decimal_point_for_english():
    assert units.format_number(12.5, "en") == "12.5"
    assert units.format_number(-2.25, "en", decimals=2) == "-2.25"


def test_country_can_force_a_decimal_point():
    # Mexican Spanish uses a point; Spanish in Spain keeps the comma.
    assert units.format_number(12.5, "es", "MX") == "12.5"
    assert units.format_number(12.5, "es", "ES") == "12,5"
    assert units.format_number(12.5, "es", "US") == "12.5"
    # English in Spain still uses a point (the language wins on the mark
    # unless the country is not a point-country — ES is not, but en is).
    assert units.format_number(12.5, "en", "ES") == "12.5"


def test_canada_follows_the_language_for_the_decimal_mark():
    assert units.format_number(12.5, "en", "CA") == "12.5"
    assert units.format_number(12.5, "fr", "CA") == "12,5"


def test_trailing_zeros_are_dropped_and_minus_zero_is_zero():
    assert units.format_number(12.0, "uk") == "12"
    assert units.format_number(0.0, "uk") == "0"
    assert units.format_number(-0.0, "en") == "0"
    assert units.format_number(12.50, "uk", decimals=2) == "12,5"
    assert units.format_number(1.234, "uk", decimals=1) == "1,2"
    # Half away from zero (not banker's rounding): 1.25 → 1.3.
    assert units.format_number(1.25, "en", decimals=1) == "1.3"
    assert units.format_number(-1.25, "en", decimals=1) == "-1.3"


def test_thousands_are_grouped():
    # Ukrainian and French: a narrow no-break space.
    assert units.format_number(1234.5, "uk") == "1\u00a0234,5"
    assert units.format_number(1234.5, "fr") == "1\u00a0234,5"
    assert units.format_number(1234.5, "de") == "1.234,5"
    assert units.format_number(1234.5, "es") == "1.234,5"
    assert units.format_number(1234.5, "en") == "1,234.5"
    assert units.format_number(1_000_000, "en", decimals=0) == "1,000,000"


def test_format_temperature_wind_precip_in_ukrainian_and_us_english():
    assert units.format_temperature(12.5, "uk") == "12,5 °C"
    assert units.format_temperature(0, "en", "US") == "32 °F"
    assert units.format_wind(3.6, "uk", preference="m/s") == "1 м/с"
    assert units.format_wind(1.609344, "en", "US") == "1 mph"
    assert units.format_precipitation(2.5, "uk") == "2,5 мм"
    assert units.format_precipitation(2.5, "en") == "2.5 mm"
    assert units.phrase(units.KMH, "uk") == "км/год"
    assert units.phrase(units.KMH, "en") == "km/h"


def test_bad_decimals_rejected():
    with pytest.raises(units.UnitsError, match="decimals"):
        units.format_number(1, "en", decimals=-1)
    with pytest.raises(units.UnitsError, match="decimals"):
        units.format_number(1, "en", decimals=True)
    with pytest.raises(units.UnitsError, match="decimals"):
        units.format_number(1, "en", decimals=9)


# -- time zones: Madrid, Kyiv, Vilnius, Lisbon ---------------------------------


@pytest.mark.parametrize(
    ("zone", "name", "winter_offset"),
    [
        (MADRID, "Europe/Madrid", timedelta(hours=1)),
        (KYIV, "Europe/Kyiv", timedelta(hours=2)),
        (VILNIUS, "Europe/Vilnius", timedelta(hours=2)),
        (LISBON, "Europe/Lisbon", timedelta(hours=0)),
    ],
)
def test_winter_offset_and_place_zone(zone, name, winter_offset):
    assert units.place_zone(name) is not None
    noon_utc = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
    local = units.as_local(noon_utc, name)
    assert local.utcoffset() == winter_offset
    assert local.tzinfo.key == zone.key


def test_today_in_madrid_is_not_the_utc_date_late_at_night():
    # 00:30 in Madrid on 11 March 2027 is still 23:30 UTC on the 10th.
    now = datetime(2027, 3, 11, 0, 30, tzinfo=MADRID)
    assert units.local_date(now, MADRID) == date(2027, 3, 11)
    assert now.astimezone(UTC).date() == date(2027, 3, 10)
    assert units.offset_days(date(2027, 3, 11), now=now, zone=MADRID) == 0
    assert units.offset_days(date(2027, 3, 10), now=now, zone="Europe/Madrid") == -1


def test_today_tomorrow_day_after_in_the_four_cities():
    # The same UTC instant: 2027-03-10 23:30Z.
    instant = datetime(2027, 3, 10, 23, 30, tzinfo=UTC)
    # Madrid 00:30 on the 11th, Kyiv and Vilnius 01:30 on the 11th,
    # Lisbon 23:30 on the 10th.
    assert units.local_date(instant, MADRID) == date(2027, 3, 11)
    assert units.local_date(instant, KYIV) == date(2027, 3, 11)
    assert units.local_date(instant, VILNIUS) == date(2027, 3, 11)
    assert units.local_date(instant, LISBON) == date(2027, 3, 10)
    mad = units.label_day(date(2027, 3, 11), now=instant, zone=MADRID, language="es")
    assert mad.relative_key == units.TODAY
    assert mad.relative_text == "hoy"
    lis = units.label_day(date(2027, 3, 11), now=instant, zone=LISBON, language="pt")
    assert lis.relative_key == units.TOMORROW
    assert lis.relative_text == "amanhã"
    # The day after tomorrow in Lisbon, at this instant, is the 12th.
    after = units.label_day(date(2027, 3, 12), now=instant, zone=LISBON, language="pt")
    assert after.relative_key == units.DAY_AFTER_TOMORROW


def test_kyiv_and_vilnius_share_the_winter_clock_on_this_instant():
    instant = datetime(2027, 1, 20, 21, 15, tzinfo=UTC)
    assert units.local_date(instant, KYIV) == date(2027, 1, 20)
    assert units.local_date(instant, VILNIUS) == date(2027, 1, 20)
    later = datetime(2027, 1, 20, 22, 30, tzinfo=UTC)
    # 00:30 on the 21st in both (UTC+2 in January in this tzdata).
    assert units.local_date(later, "Europe/Kyiv") == date(2027, 1, 21)
    assert units.local_date(later, "Europe/Vilnius") == date(2027, 1, 21)
    assert later.astimezone(UTC).date() == date(2027, 1, 20)


def test_day_boundary_is_local_midnight():
    start, end = units.day_bounds(date(2027, 3, 10), MADRID)
    assert start == datetime(2027, 3, 10, 0, 0, tzinfo=MADRID)
    assert end == datetime(2027, 3, 11, 0, 0, tzinfo=MADRID)
    just_before = start - timedelta(seconds=1)
    just_after = start
    assert units.local_date(just_before, MADRID) == date(2027, 3, 9)
    assert units.local_date(just_after, MADRID) == date(2027, 3, 10)
    # 23:59:59 is still "today"; the next midnight is "tomorrow".
    last = datetime(2027, 3, 10, 23, 59, 59, tzinfo=MADRID)
    assert units.label_day(date(2027, 3, 10), now=last, zone=MADRID).relative_key == units.TODAY
    assert units.label_day(date(2027, 3, 11), now=last, zone=MADRID).relative_key == units.TOMORROW
    assert units.label_day(date(2027, 3, 10), now=end, zone=MADRID).relative_key == units.YESTERDAY


def test_tomorrow_is_the_next_calendar_day_not_plus_twenty_four_hours():
    now = datetime(2027, 3, 10, 18, 0, tzinfo=MADRID)
    tomorrow = units.day_start(date(2027, 3, 11), MADRID)
    assert (tomorrow - now) < timedelta(hours=24)
    assert units.offset_days(date(2027, 3, 11), now=now, zone=MADRID) == 1
    # 24 hours later is 18:00 on the 11th, still "tomorrow" from the 10th
    # at 18:00, and would be the wrong answer if someone counted hours
    # from a morning clock.
    morning = datetime(2027, 3, 10, 8, 0, tzinfo=MADRID)
    twenty_four = morning + timedelta(hours=24)
    assert units.local_date(twenty_four, MADRID) == date(2027, 3, 11)
    assert units.offset_days(twenty_four.date(), now=morning, zone=MADRID) == 1


# -- daylight-saving transitions ----------------------------------------------


def test_madrid_spring_forward_skips_two_oclock_and_keeps_the_calendar_day():
    # 02:00 does not exist on 29 March 2026 in Madrid; 01:30 is CET, 03:30 is CEST.
    before = datetime(2026, 3, 29, 1, 30, tzinfo=MADRID)
    after = datetime(2026, 3, 29, 3, 30, tzinfo=MADRID)
    assert before.dst() == timedelta(0)
    assert after.dst() == timedelta(hours=1)
    assert real_length(before, after) == timedelta(hours=1)
    assert units.local_date(before, MADRID) == SPRING
    assert units.local_date(after, MADRID) == SPRING
    start, end = units.day_bounds(SPRING, MADRID)
    assert real_length(start, end) == timedelta(hours=23)
    assert units.offset_days(date(2026, 3, 30), now=before, zone=MADRID) == 1
    assert units.offset_days(date(2026, 3, 30), now=after, zone=MADRID) == 1
    # From 23:30 on the Saturday, tomorrow is the short Sunday, not Monday.
    saturday = datetime(2026, 3, 28, 23, 30, tzinfo=MADRID)
    label = units.label_day(SPRING, now=saturday, zone=MADRID, language="es")
    assert label.relative_key == units.TOMORROW
    assert label.offset_days == 1


def test_lisbon_spring_forward_at_one_oclock():
    before = datetime(2026, 3, 29, 0, 30, tzinfo=LISBON)
    after = datetime(2026, 3, 29, 2, 30, tzinfo=LISBON)
    assert before.utcoffset() == timedelta(0)
    assert after.utcoffset() == timedelta(hours=1)
    start, end = units.day_bounds(SPRING, LISBON)
    assert real_length(start, end) == timedelta(hours=23)
    assert units.local_date(before, LISBON) == SPRING
    assert units.local_date(after, LISBON) == SPRING


def test_vilnius_spring_forward_at_three_oclock():
    before = datetime(2026, 3, 29, 2, 30, tzinfo=VILNIUS)
    after = datetime(2026, 3, 29, 4, 30, tzinfo=VILNIUS)
    assert before.utcoffset() == timedelta(hours=2)
    assert after.utcoffset() == timedelta(hours=3)
    start, end = units.day_bounds(SPRING, VILNIUS)
    assert real_length(start, end) == timedelta(hours=23)
    assert units.offset_days(date(2026, 3, 30), now=after, zone=VILNIUS) == 1


def test_madrid_fall_back_repeats_two_oclock_on_the_same_date():
    first = datetime(2026, 10, 25, 2, 30, tzinfo=MADRID, fold=0)
    second = datetime(2026, 10, 25, 2, 30, tzinfo=MADRID, fold=1)
    assert first.dst() == timedelta(hours=1)
    assert second.dst() == timedelta(0)
    assert first.utcoffset() != second.utcoffset()
    assert units.local_date(first, MADRID) == FALL
    assert units.local_date(second, MADRID) == FALL
    start, end = units.day_bounds(FALL, MADRID)
    assert real_length(start, end) == timedelta(hours=25)
    # Tomorrow is still the 26th from either occurrence of 02:30.
    assert units.offset_days(date(2026, 10, 26), now=first, zone=MADRID) == 1
    assert units.offset_days(date(2026, 10, 26), now=second, zone=MADRID) == 1
    # 24 hours after 02:30 CEST is 01:30 CET the same calendar morning? No:
    # 24 hours later is 02:30 CET (the second occurrence) plus... actually
    # first (02:30 CEST = 00:30 UTC) + 24h = 00:30 UTC next day = 01:30 CET
    # on the 26th. The calendar day advanced by one, not by a full 24h clock
    # staying on the 25th.
    later = first.astimezone(UTC) + timedelta(hours=24)
    assert units.local_date(later, MADRID) == date(2026, 10, 26)


def test_kyiv_labels_follow_europe_kyiv_not_utc():
    # A winter evening in UTC that has already turned into the next date in Kyiv.
    instant = datetime(2026, 12, 5, 22, 30, tzinfo=UTC)
    assert instant.date() == date(2026, 12, 5)
    local_day = units.local_date(instant, KYIV)
    assert local_day != instant.date()
    label = units.label_day(local_day, now=instant, zone="Europe/Kyiv", language="uk")
    assert label.relative_key == units.TODAY
    assert label.relative_text == "сьогодні"
    assert units.label_day(instant.date(), now=instant, zone=KYIV).relative_key == units.YESTERDAY


# -- international date line ---------------------------------------------------


def test_date_line_same_instant_can_be_two_calendar_days_apart():
    # 10:30 UTC on 5 December 2026: 00:30 on the 6th on Kiritimati (UTC+14)
    # and 23:30 on the 4th on Tutuila (UTC−11).
    instant = datetime(2026, 12, 5, 10, 30, tzinfo=UTC)
    east = units.local_date(instant, KIRITIMATI)
    west = units.local_date(instant, PAGO_PAGO)
    assert east == date(2026, 12, 6)
    assert west == date(2026, 12, 4)
    assert (east - west).days == 2
    assert instant.date() == date(2026, 12, 5)
    assert east != instant.date() != west
    east_label = units.label_day(east, now=instant, zone=KIRITIMATI, language="en")
    west_label = units.label_day(west, now=instant, zone=PAGO_PAGO, language="en")
    assert east_label.relative_key == units.TODAY
    assert west_label.relative_key == units.TODAY
    # "Today" on Tutuila is already "the day after tomorrow" on Kiritimati,
    # and is yesterday in UTC.
    assert units.label_day(west, now=instant, zone=KIRITIMATI).relative_key is None
    assert units.offset_days(west, now=instant, zone=KIRITIMATI) == -2
    assert units.offset_days(east, now=instant, zone=PAGO_PAGO) == 2
    assert (
        units.label_day(date(2026, 12, 5), now=instant, zone=PAGO_PAGO).relative_key
        == units.TOMORROW
    )
    assert (
        units.label_day(date(2026, 12, 6), now=instant, zone=PAGO_PAGO).relative_key
        == units.DAY_AFTER_TOMORROW
    )


def test_date_line_midnight_is_local():
    start, end = units.day_bounds(date(2026, 12, 6), KIRITIMATI)
    assert start.utcoffset() == timedelta(hours=14)
    assert units.local_date(start, KIRITIMATI) == date(2026, 12, 6)
    assert units.local_date(start - timedelta(seconds=1), KIRITIMATI) == date(2026, 12, 5)
    # At that Kiritimati midnight, Tutuila is still on the 4th (23:00).
    assert units.local_date(start, PAGO_PAGO) == date(2026, 12, 4)


# -- labels further away, weekdays, parse --------------------------------------


def test_days_beyond_the_day_after_tomorrow_use_the_weekday_only():
    now = NOW_MADRID  # Wednesday 10 March 2027
    later = units.label_day(date(2027, 3, 13), now=now, zone=MADRID, language="en")
    assert later.relative_key is None
    assert later.relative_text is None
    assert later.offset_days == 3
    assert later.weekday_key == "Saturday"
    assert later.weekday_text == "Saturday"
    uk = units.label_day(date(2027, 3, 13), now=now, zone=MADRID, language="uk")
    assert uk.weekday_text == "субота"


def test_label_accepts_an_aware_datetime_as_the_target():
    now = NOW_MADRID
    target = datetime(2027, 3, 11, 18, 0, tzinfo=UTC)  # 19:00 in Madrid, still the 11th
    label = units.label_day(target, now=now, zone=MADRID, language="uk")
    assert label.date == date(2027, 3, 11)
    assert label.relative_key == units.TOMORROW
    assert label.relative_text == "завтра"


def test_parse_open_meteo_local_clock():
    noon = units.parse_local_clock("2027-03-10T12:00", MADRID)
    assert noon == datetime(2027, 3, 10, 12, 0, tzinfo=MADRID)
    day = units.parse_local_clock("2027-03-10", "Europe/Madrid")
    assert day == units.day_start(date(2027, 3, 10), MADRID)
    with_seconds = units.parse_local_clock("2027-03-10T12:00:05", MADRID)
    assert with_seconds.second == 5
    # A stamp that already has an offset is converted into the place zone.
    converted = units.parse_local_clock("2027-03-10T11:00:00+00:00", MADRID)
    assert converted == datetime(2027, 3, 10, 12, 0, tzinfo=MADRID)


def test_parse_and_zone_errors():
    with pytest.raises(units.UnitsError, match="IANA"):
        units.place_zone("")
    with pytest.raises(units.UnitsError, match="unknown timezone"):
        units.place_zone("Not/A_Zone")
    with pytest.raises(units.UnitsError, match="IANA"):
        units.place_zone("../etc/passwd")
    with pytest.raises(units.UnitsError, match="IANA"):
        units.place_zone("/Europe/Madrid")
    with pytest.raises(units.UnitsError, match="naive"):
        units.as_local(datetime(2027, 3, 10, 12, 0), MADRID)
    with pytest.raises(units.UnitsError, match="local date"):
        units.parse_local_clock("last Tuesday", MADRID)
    with pytest.raises(units.UnitsError, match="local date"):
        units.parse_local_clock("", MADRID)
    with pytest.raises(units.UnitsError, match="calendar date"):
        units.day_start(datetime(2027, 3, 10, tzinfo=MADRID), MADRID)
    with pytest.raises(units.UnitsError, match="whole number"):
        units.relative_key_for(True)


# -- annotate / maybe_annotate / the flag --------------------------------------


def _forecast(*, available=True, zone="Europe/Madrid", days=None, **extra):
    payload = {"available": available, "timezone": zone}
    if days is not None:
        payload["days"] = days
    payload.update(extra)
    return payload


def test_annotate_forecast_days_in_the_place_zone():
    # Invented figures for a made-up courtyard in Madrid.
    now = NOW_MADRID
    raw = _forecast(
        days=[
            {
                "date": "2027-03-10",
                "temperature_min_c": 8.0,
                "temperature_max_c": 16.5,
                "wind_kmh": 15,
                "precipitation_mm": 0.0,
            },
            {
                "date": "2027-03-11",
                "temperature_min_c": 7.25,
                "temperature_max_c": 17,
                "wind_kmh": 3.6,
                "precipitation_mm": 2.5,
            },
            {
                "date": "2027-03-12",
                "temperature_min_c": 6,
                "temperature_max_c": 14,
                "wind_kmh": 10,
                "precipitation_mm": 0,
            },
        ]
    )
    out = units.annotate(raw, now=now, language="uk")
    assert raw["days"][0].get("day") is None  # input is not mutated
    first, second, third = out["days"]
    assert first["day"] == units.TODAY
    assert first["day_text"] == "сьогодні"
    assert first["weekday"] == "Wednesday"
    assert first["weekday_text"] == "середа"
    assert first["offset_days"] == 0
    assert first["temperature_min"] == "8 °C"
    assert first["temperature_max"] == "16,5 °C"
    assert first["temperature_min_c"] == 8.0
    assert second["day"] == units.TOMORROW
    assert second["day_text"] == "завтра"
    assert second["precipitation"] == "2,5 мм"
    assert third["day"] == units.DAY_AFTER_TOMORROW
    assert third["day_text"] == "післязавтра"
    us = units.annotate(raw, now=now, language="en", country="US")
    assert us["days"][0]["temperature_min"] == "46.4 °F"
    assert "mph" in us["days"][0]["wind"]


def test_annotate_weather_now_uses_the_local_clock():
    raw = _forecast(
        time="2027-03-10T23:30",
        temperature_c=11,
        feels_like_c=9.5,
        wind_kmh=12,
        precipitation_mm=0,
        zone="Europe/Lisbon",
    )
    # 23:30 in Lisbon is already 00:30 on the 11th in Madrid; the tool must
    # use Lisbon's zone, not UTC and not the caller's zone.
    now = datetime(2027, 3, 10, 23, 45, tzinfo=LISBON)
    out = units.annotate(raw, now=now, language="pt")
    assert out["day"] == units.TODAY
    assert out["day_text"] == "hoje"
    assert out["weekday_text"] == "quarta-feira"
    assert out["temperature"] == "11 °C"
    madrid_now = datetime(2027, 3, 11, 0, 45, tzinfo=MADRID)
    # A caller who passes "now" in Madrid still labels the *place's* date
    # (Lisbon, still the 10th) against that instant: it is yesterday there.
    labelled = units.annotate(raw, now=madrid_now, language="pt")
    assert labelled["day"] == units.TODAY  # the observation time is 23:30 local
    # The observation's own clock is in Lisbon, so the date is the 10th;
    # at 00:45 in Madrid (23:45 UTC, 23:45 in Lisbon in winter) it is still
    # the 10th in Lisbon too. Use a later instant: 00:45 UTC on the 11th
    # is 00:45 in Lisbon, after the observation.
    later = datetime(2027, 3, 11, 0, 45, tzinfo=LISBON)
    past = units.annotate(raw, now=later, language="pt")
    assert past["day"] == units.YESTERDAY
    assert past["day_text"] == "ontem"


def test_unavailable_forecast_is_not_filled_in():
    raw = {"available": False, "reason": "no_network", "message": "No weather data."}
    out = units.annotate(raw, now=NOW_MADRID, language="uk")
    assert out["available"] is False
    assert "day" not in out
    assert "temperature" not in out
    assert out["reason"] == "no_network"


def test_annotate_without_a_usable_timezone_leaves_the_payload():
    raw = _forecast(zone="Not/A_Zone", time="2027-03-10T12:00", temperature_c=10)
    out = units.annotate(raw, now=NOW_MADRID)
    assert "day" not in out
    assert "temperature" not in out


def test_flag_is_off_by_default():
    assert units.FLAG_ENV == "GLOXI_WEATHER_UNITS"
    assert units.units_enabled({}) is False
    assert units.units_enabled({units.FLAG_ENV: ""}) is False


@pytest.mark.parametrize("value", ["1", "true", "TRUE", "Yes", " on ", "ON"])
def test_flag_on_values(value):
    assert units.units_enabled({units.FLAG_ENV: value}) is True


@pytest.mark.parametrize("value", ["0", "false", "no", "off", "maybe", "2", "TRUEISH"])
def test_flag_off_values(value):
    assert units.units_enabled({units.FLAG_ENV: value}) is False


def test_empty_environment_variable_defers_to_config(tmp_path):
    cfg = tmp_path / "gloxi" / "config.toml"
    cfg.parent.mkdir()
    cfg.write_text("[weather]\nunits = true\n", encoding="utf-8")
    env = {units.FLAG_ENV: "", "XDG_CONFIG_HOME": str(tmp_path)}
    assert units.units_enabled(env) is True
    cfg.write_text("[weather]\nunits = false\n", encoding="utf-8")
    assert units.units_enabled(env) is False
    cfg.write_text('[chat]\nhelp = "off"\n', encoding="utf-8")
    assert units.units_enabled(env) is False
    # Environment wins over the file.
    env_on = {units.FLAG_ENV: "0", "XDG_CONFIG_HOME": str(tmp_path)}
    cfg.write_text("[weather]\nunits = true\n", encoding="utf-8")
    assert units.units_enabled(env_on) is False
    env_yes = {units.FLAG_ENV: "yes", "XDG_CONFIG_HOME": str(tmp_path)}
    cfg.write_text("[weather]\nunits = false\n", encoding="utf-8")
    assert units.units_enabled(env_yes) is True


def test_broken_or_missing_config_leaves_the_flag_off(tmp_path):
    env = {"XDG_CONFIG_HOME": str(tmp_path)}
    assert units.units_enabled(env) is False
    cfg = tmp_path / "gloxi" / "config.toml"
    cfg.parent.mkdir()
    cfg.write_text("this is not toml = [", encoding="utf-8")
    assert units.units_enabled(env) is False
    # A directory where the file should be: unreadable as a file.
    cfg.unlink()
    cfg.mkdir()
    assert units.units_enabled(env) is False


def test_boolean_units_in_config(tmp_path):
    cfg = tmp_path / "gloxi" / "config.toml"
    cfg.parent.mkdir()
    cfg.write_text("[weather]\nunits = true\n", encoding="utf-8")
    assert units.units_enabled({"XDG_CONFIG_HOME": str(tmp_path)}) is True


def test_maybe_annotate_is_a_no_op_when_the_flag_is_off():
    raw = _forecast(time="2027-03-10T09:30", temperature_c=11)
    out = units.maybe_annotate(raw, now=NOW_MADRID, language="uk", env={})
    assert out is raw
    assert "day" not in raw
    on = units.maybe_annotate(raw, now=NOW_MADRID, language="uk", env={units.FLAG_ENV: "1"})
    assert on is not raw
    assert on["day"] == units.TODAY
    assert on["temperature"] == "11 °C"
    assert raw.get("temperature") is None


def test_annotate_does_not_invent_on_a_bad_row():
    raw = _forecast(days=[{"date": "not-a-date", "temperature_min_c": "hot", "wind_kmh": 1}])
    out = units.annotate(raw, now=NOW_MADRID, language="uk")
    assert "day" not in out["days"][0]
    assert "temperature_min" not in out["days"][0]
    assert out["days"][0]["wind"] == "1 км/год"


def test_config_path_matches_gloxi_layout(tmp_path):
    env = {"XDG_CONFIG_HOME": str(tmp_path)}
    assert units.config_path(env) == tmp_path / "gloxi" / "config.toml"


def test_module_is_stdlib_only():
    """The new module must not import anything outside the standard library."""
    src = Path(units.__file__).read_text(encoding="utf-8")
    forbidden = ("requests", "httpx", "urllib3", "zoneinfo_tzdata", "dateutil", "pytz")
    for name in forbidden:
        assert f"import {name}" not in src
        assert f"from {name}" not in src
