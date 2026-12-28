# SPDX-License-Identifier: GPL-3.0-or-later
"""D288: unit conversion without the model (gloxi.own.units), uk/en/es, behind a flag.

All phrases are invented for this test. Nothing here uses the network.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from gloxi.own import units

FLAG_ENVS = ("GLOXI_OWN_UNITS", "VILNA_OWN_UNITS")


OFF_VALUES = ("", "0", "false", "off", "no", "2", "maybe")
ON_VALUES = ("1", "true", "yes", "on", " ON ", "True")

LENGTH = [
    ("10 km to miles", "10 km = 6.213712 mi"),
    ("1 m to ft", "1 m = 3.28084 ft"),
    ("3 ft in m", "3 ft = 0.9144 m"),
    ("2 yd to m", "2 yd = 1.8288 m"),
    ("12 in to cm", "12 in = 30.48 cm"),
    ("5 in in cm", "5 in = 12.7 cm"),
    ("10 cm to in", "10 cm = 3.937008 in"),
    ("250 mm to cm", "250 mm = 25 cm"),
    ("1 nmi to km", "1 nmi = 1.852 km"),
    ("1 nautical mile in km", "1 nmi = 1.852 km"),
    ("how many miles is 10 km", "10 km = 6.213712 mi"),
    ("how many miles are in 10 km", "10 km = 6.213712 mi"),
    ("convert 5 miles to km", "5 mi = 8.04672 km"),
    ("what is 2 km in m?", "2 km = 2000 m"),
    ("10 km to miles please", "10 km = 6.213712 mi"),
    ("скільки миль у 10 км", "10 км = 6,213712 милі"),
    ("10 км у милях", "10 км = 6,213712 милі"),
    ("скільки це 10 км у милях", "10 км = 6,213712 милі"),
    ("переведи 5 миль у кілометри", "5 милі = 8,04672 км"),
    ("12 дюймів у см", "12 дюйма = 30,48 см"),
    ("1 морська миля у км", "1 мор. милі = 1,852 км"),
    ("3 фути в метрах", "3 фута = 0,9144 м"),
    ("cuántas millas son 10 km", "10 km = 6,213712 mi"),
    ("10 km a millas", "10 km = 6,213712 mi"),
    ("convierte 10 km a millas", "10 km = 6,213712 mi"),
    ("cuántos kilómetros son 5 millas", "5 mi = 8,04672 km"),
    ("2 pulgadas a cm", "2 in = 5,08 cm"),
    ("1 milla nautica a km", "1 nmi = 1,852 km"),
    ("¿cuántas millas son 10 km?", "10 km = 6,213712 mi"),
    ("10 км в милях", "10 км = 6,213712 милі"),
    ("How many km is 5 miles", "5 mi = 8.04672 km"),
]

MASS = [
    ("500 mg to g", "500 mg = 0.5 g"),
    ("2 kg in lb", "2 kg = 4.409245 lb"),
    ("1 t to kg", "1 t = 1000 kg"),
    ("1 tonne in kg", "1 t = 1000 kg"),
    ("3 oz to g", "3 oz = 85.048569 g"),
    ("8 oz to lb", "8 oz = 0.5 lb"),
    ("1 pound to ounces", "1 lb = 16 oz"),
    ("2 фунти у кг", "2 фунта = 0,907185 кг"),
    ("1 кг у грамах", "1 кг = 1000 г"),
    ("1 унція у грамах", "1 унції = 28,349523 г"),
    ("2 toneladas a kg", "2 t = 2000 kg"),
    ("cuántos gramos son 2 libras", "2 lb = 907,18474 g"),
]

VOLUME = [
    ("1 l to ml", "1 l = 1000 ml"),
    ("1 L to mL", "1 l = 1000 ml"),
    ("50 cl to ml", "50 cl = 500 ml"),
    ("1 m3 to l", "1 m³ = 1000 l"),
    ("2 cubic meters in l", "2 m³ = 2000 l"),
    ("2 l to gal", "2 l = 0.528344 gal (US)"),
    ("1 gal to l", "1 gal (US) = 3.785412 l"),
    ("1 imperial gallon in l", "1 gal (imperial) = 4.54609 l"),
    ("1 cup in ml", "1 cup (US) = 236.588237 ml"),
    ("3 tbsp to ml", "3 tbsp (US) = 44.360294 ml"),
    ("1 teaspoon to ml", "1 tsp (US) = 4.928922 ml"),
    ("1 pt to ml", "1 pt (US) = 473.176473 ml"),
    ("1 qt to l", "1 qt (US) = 0.946353 l"),
    ("3 oz to ml", "3 fl oz (US) = 88.720589 ml"),
    ("1 fluid ounce to ml", "1 fl oz (US) = 29.57353 ml"),
    ("1 літр у мілілітрах", "1 л = 1000 мл"),
    ("2 l в мл", "2 л = 2000 мл"),
    ("1 чашка у мл", "1 чашки (США) = 236,588237 мл"),
    ("1 столова ложка у мл", "1 ст. л. (США) = 14,786765 мл"),
    ("1 taza a ml", "1 taza (EE. UU.) = 236,588237 ml"),
    ("cuántos litros son 2 galones", "2 gal (EE. UU.) = 7,570824 l"),
    ("1 galon imperial a litros", "1 gal (imperial) = 4,54609 l"),
]

TEMPERATURE = [
    ("100 C to F", "100 °C = 212 °F"),
    ("72 °F to °C", "72 °F = 22.222222 °C"),
    ("-40 C to F", "-40 °C = -40 °F"),
    ("−40 °C to °F", "-40 °C = -40 °F"),
    ("0 K to C", "0 K = -273.15 °C"),
    ("0 °C to K", "0 °C = 273.15 K"),
    ("-273.15 C to K", "-273.15 °C = 0 K"),
    ("-459.67 F to K", "-459.67 °F = 0 K"),
    ("20 c to f", "20 °C = 68 °F"),
    ("20 °c to °f", "20 °C = 68 °F"),
    ("300 k to c", "300 K = 26.85 °C"),
    ("100 degrees Celsius to Fahrenheit", "100 °C = 212 °F"),
    ("100 градусів Цельсія у Фаренгейти", "100 °C = 212 °F"),
    ("37 градусів за Цельсієм у Фаренгейтах", "37 °C = 98,6 °F"),
    ("300 кельвінів у градусах Цельсія", "300 K = 26,85 °C"),
    ("0 °C у K", "0 °C = 273,15 K"),
    ("30 grados Celsius a Fahrenheit", "30 °C = 86 °F"),
    ("cuántos grados Fahrenheit son 0 grados Celsius", "0 °C = 32 °F"),
]

DATA = [
    ("1 MB to KB", "1 MB = 1000 KB"),
    ("1 Mb to KB", "1 Mbit = 125 KB"),
    ("8 Mb to MB", "8 Mbit = 1 MB"),
    ("1 GB in GiB", "1 GB = 0.931323 GiB"),
    ("1 byte to bits", "1 B = 8 bit"),
    ("1 kB to KiB", "1 KB = 0.976563 KiB"),
    ("1 KB to kb", "1 KB = 8 kbit"),
    ("1 Gb to GB", "1 Gbit = 0.125 GB"),
    ("1 TB to GB", "1 TB = 1000 GB"),
    ("2 TiB to GB", "2 TiB = 2199.023256 GB"),
    ("1 PB to TB", "1 PB = 1000 TB"),
    ("1 megabyte to kibibytes", "1 MB = 976.5625 KiB"),
    ("1 gigabit to megabytes", "1 Gbit = 125 MB"),
    ("1 ГБ у МіБ", "1 ГБ = 953,674316 МіБ"),
    ("500 МБ у ГБ", "500 МБ = 0,5 ГБ"),
    ("1 байт у бітах", "1 Б = 8 біт"),
    ("1 гігабайт у гібібайтах", "1 ГБ = 0,931323 ГіБ"),
    ("2 терабайти у гігабайтах", "2 ТБ = 2000 ГБ"),
    ("1 KiB to bytes", "1 KiB = 1024 B"),
    ("cuántos MB son 1 GB", "1 GB = 1000 MB"),
]

NUMBERS = [
    ("1,5 km to m", "1.5 km = 1500 m"),
    ("1.5 km to m", "1.5 km = 1500 m"),
    ("1 500 m to km", "1500 m = 1.5 km"),
    ("1,500 m to km", "1500 m = 1.5 km"),
    ("1,000,000 B to MB", "1000000 B = 1 MB"),
    ("1,5 км у м", "1,5 км = 1500 м"),
    ("1 500 м у км", "1500 м = 1,5 км"),
    ("1,5 km a m", "1,5 km = 1500 m"),
    ("1.000.000 B a MB", "1000000 B = 1 MB"),
    ("0.5 l to ml", "0.5 l = 500 ml"),
    (",5 l to ml", "0.5 l = 500 ml"),
]

BELOW_ZERO = [
    ("-300 C to F", "That is below absolute zero (-273.15 °C), so there is no such temperature."),
    ("-1 K to C", "That is below absolute zero (0 K), so there is no such temperature."),
    ("-500 F to C", "That is below absolute zero (-459.67 °F), so there is no such temperature."),
    (
        "-300 °C у °F",
        "Це нижче за абсолютний нуль (−273,15 °C), тож такої температури не буває.",
    ),
    (
        "-280 grados Celsius a Fahrenheit",
        "Eso está por debajo del cero absoluto (−273,15 °C), así que esa temperatura no existe.",
    ),
]

# Ordinary messages and unclear conversions: all must stay with the model.
LEAVE_TO_MODEL = [
    # weather, reminders, time, chat
    "what is the weather today",
    "weather in Kyiv tomorrow",
    "яка погода завтра",
    "яка погода у Львові",
    "qué tiempo hace hoy",
    "remind me at 5",
    "нагадай мені о 5",
    "recuérdame a las 5",
    "what time is it",
    "котра година",
    "qué hora es",
    "hello",
    "привіт",
    "hola",
    "how are you",
    "tell me a joke",
    "розкажи анекдот",
    "thank you",
    "дякую",
    "gracias",
    # currency
    "100 USD to EUR",
    "100 dollars to euros",
    "100 доларів у євро",
    "100 dólares a euros",
    "50 € to USD",
    # recipes and ingredients
    "200 g flour to cups",
    "200 г борошна у склянках",
    "200 g de harina a tazas",
    "100 g sugar to tbsp",
    # narrative and word problems
    "I walked 5 km in 30 minutes",
    "я пройшов 5 км за 30 хвилин",
    "caminé 5 km en 30 minutos",
    "a car drives 100 km in 2 hours, how many miles is that",
    "10 km to mi and back",
    "if 1 kg is 2.2 lb, how many lb is 3 kg",
    # incompatible or unknown
    "5 kg to km",
    "convert 5 kg to km",
    "1 C to km",
    "5 °C to liters",
    "1 MB to kg",
    "5 kg у км",
    "5 kg a km",
    "5 m to minutes",
    "100 km/h to mph",
    "1 ton to kg",
    "1 stone to kg",
    "1 acre to m2",
    "1 light year to km",
    "10 km",
    "km to mi",
    "10 km = ? mi",
    "convert units",
    "2+2",
    "15% of 240",
    # unclear numbers
    "1e3 km to m",
    "nan km to m",
    "inf km to m",
    "1,000.5 km to m",
    "1.2.3 km to m",
    "12,34,567 m to km",
    "1.500 m a km",
    "1234567890123456 m to km",
    "1000000000000000000 km to mm",
    # ambiguous symbols
    "5 C to kg",
    "1 K to m",
    "3 oz to bits",
    "100 degrees to F",
    "100 градусів у Фаренгейти",
    # other languages
    "ile mil to 10 km",
    "10 km w milach",
    # words that only look like units
    "5 мила у милях",
    "2 мила в км",
    "скільки мила у 5 кг",
    "-5 km to m",
    "-2 kg to lb",
    "1/2 km to m",
    "10km to miles",
    "2 cups of milk to ml",
    "1 pint of beer to ml",
    "translate 10 km to miles to Ukrainian",
    "переклади 10 km to miles",
    "10 km to m to cm",
    "5 km to m and 3 kg to lb",
    "1 MB/s to KB/s",
    "100 mbps to MB",
    "1 mb to kb",
    "<b>10 km to miles</b>",
]


def _clear_flags(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in FLAG_ENVS:
        monkeypatch.delenv(name, raising=False)


def _flag_on(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_flags(monkeypatch)
    monkeypatch.setenv("GLOXI_OWN_UNITS", "1")


def test_flag_is_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_flags(monkeypatch)
    assert units.enabled() is False
    assert units.quick_answer("10 km to miles") is None


@pytest.mark.parametrize("value", OFF_VALUES)
def test_flag_off_values_keep_it_off(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    _clear_flags(monkeypatch)
    monkeypatch.setenv("GLOXI_OWN_UNITS", value)
    assert units.quick_answer("10 km to miles") is None


@pytest.mark.parametrize("value", ON_VALUES)
def test_flag_on_values(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    _clear_flags(monkeypatch)
    monkeypatch.setenv("GLOXI_OWN_UNITS", value)
    assert units.quick_answer("10 km to miles") == "10 km = 6.213712 mi"


def test_vilna_alias_turns_it_on(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_flags(monkeypatch)
    monkeypatch.setenv("VILNA_OWN_UNITS", "1")
    assert units.quick_answer("10 km to miles") == "10 km = 6.213712 mi"


@pytest.mark.parametrize("text", [t for t, _ in LENGTH + MASS + VOLUME + TEMPERATURE + DATA])
def test_flag_off_returns_none_for_every_known_conversion(
    monkeypatch: pytest.MonkeyPatch, text: str
) -> None:
    _clear_flags(monkeypatch)
    assert units.quick_answer(text) is None


@pytest.mark.parametrize(("text", "expected"), LENGTH)
def test_length(monkeypatch: pytest.MonkeyPatch, text: str, expected: str) -> None:
    _flag_on(monkeypatch)
    assert units.quick_answer(text) == expected


@pytest.mark.parametrize(("text", "expected"), MASS)
def test_mass(monkeypatch: pytest.MonkeyPatch, text: str, expected: str) -> None:
    _flag_on(monkeypatch)
    assert units.quick_answer(text) == expected


@pytest.mark.parametrize(("text", "expected"), VOLUME)
def test_volume(monkeypatch: pytest.MonkeyPatch, text: str, expected: str) -> None:
    _flag_on(monkeypatch)
    assert units.quick_answer(text) == expected


@pytest.mark.parametrize(("text", "expected"), TEMPERATURE)
def test_temperature(monkeypatch: pytest.MonkeyPatch, text: str, expected: str) -> None:
    _flag_on(monkeypatch)
    assert units.quick_answer(text) == expected


@pytest.mark.parametrize(("text", "expected"), DATA)
def test_data(monkeypatch: pytest.MonkeyPatch, text: str, expected: str) -> None:
    _flag_on(monkeypatch)
    assert units.quick_answer(text) == expected


@pytest.mark.parametrize(("text", "expected"), NUMBERS)
def test_number_formats(monkeypatch: pytest.MonkeyPatch, text: str, expected: str) -> None:
    _flag_on(monkeypatch)
    assert units.quick_answer(text) == expected


@pytest.mark.parametrize(("text", "expected"), BELOW_ZERO)
def test_below_absolute_zero_is_refused_honestly(
    monkeypatch: pytest.MonkeyPatch, text: str, expected: str
) -> None:
    _flag_on(monkeypatch)
    assert units.quick_answer(text) == expected


@pytest.mark.parametrize("text", LEAVE_TO_MODEL)
def test_unclear_messages_are_left_to_the_model(monkeypatch: pytest.MonkeyPatch, text: str) -> None:
    _flag_on(monkeypatch)
    assert units.quick_answer(text) is None


def test_other_language_argument_is_left_to_the_model(monkeypatch: pytest.MonkeyPatch) -> None:
    _flag_on(monkeypatch)
    assert units.quick_answer("10 km to miles", "pl") is None
    assert units.quick_answer("10 km to miles", "de") is None


def test_explicit_language_sets_the_reply_language(monkeypatch: pytest.MonkeyPatch) -> None:
    _flag_on(monkeypatch)
    assert units.quick_answer("10 km to miles", "uk") == "10 км = 6,213712 милі"
    assert units.quick_answer("10 km to miles", "es") == "10 km = 6,213712 mi"


def test_decimal_is_exact_without_binary_float_artifacts() -> None:
    assert units.convert(Decimal("0.1"), "km", "m") == Decimal("100")
    assert units.convert(Decimal(1), "in", "cm") == Decimal("2.54")
    assert units.convert(Decimal(1), "lb", "oz") == Decimal("16")
    assert units.convert(Decimal(1), "gal", "floz") == Decimal("128")
    assert units.convert(Decimal(1), "GiB", "MiB") == Decimal("1024")
    assert units.convert(Decimal(1), "GB", "MB") == Decimal("1000")
    assert units.convert(Decimal("-40"), "C", "F") == Decimal("-40")


def test_input_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    _flag_on(monkeypatch)
    assert units.quick_answer("10 km to miles" + " " * 300) is None
    assert units.quick_answer("") is None
    assert units.quick_answer(None) is None  # type: ignore[arg-type]
    assert units.quick_answer("10 km to miles\u202e") is None
    assert units.quick_answer("10 km to mi\x00les") is None


def test_small_results_are_not_shown_as_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    _flag_on(monkeypatch)
    answer = units.quick_answer("1 mm to mi")
    assert answer is not None
    assert not answer.endswith("= 0 mi")


def test_parse_reports_units(monkeypatch: pytest.MonkeyPatch) -> None:
    _flag_on(monkeypatch)
    found = units.parse("3 oz to ml")
    assert found is not None
    assert (found.source, found.target, found.lang) == ("floz", "ml", "en")
    found = units.parse("3 oz to g")
    assert found is not None
    assert (found.source, found.target) == ("oz", "g")
