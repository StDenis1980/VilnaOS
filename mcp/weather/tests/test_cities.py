# SPDX-License-Identifier: Apache-2.0
"""City names in a grammatical case (#836). No network: the list is in the package."""

from __future__ import annotations

import json
from urllib.parse import parse_qs, urlsplit

import pytest

from vilna_mcp_weather.cities import is_city, nominative
from vilna_mcp_weather.client import Client
from vilna_mcp_weather.geocode import Geocoder

CASES = {
    "uk": {
        "Львові": "Львів",
        "Києва": "Київ",
        "Харкові": "Харків",
        "Одесі": "Одеса",
        "Умані": "Умань",
        "Тернополі": "Тернопіль",
        "Чернівцях": "Чернівці",
        "Сумах": "Суми",
        "Кривому Розі": "Кривий Ріг",
        "Білій Церкві": "Біла Церква",
        "Івано-Франківську": "Івано-Франківськ",
        "Кам'янці-Подільському": "Кам'янець-Подільський",
        "Кам’янському": "Кам'янське",
        "Коломиї": "Коломия",
        "Празі": "Прага",
        "Кракові": "Краків",
        "Берліні": "Берлін",
        "Валенсії": "Валенсія",
    },
    "pl": {
        "Wrocławiu": "Wrocław",
        "Krakowie": "Kraków",
        "Łodzi": "Łódź",
        "Warszawie": "Warszawa",
        "Warszawy": "Warszawa",
        "Białymstoku": "Białystok",
        "Zielonej Górze": "Zielona Góra",
        "Katowicach": "Katowice",
        "Pradze": "Praga",
        "Gdyni": "Gdynia",
    },
    "cs": {
        "Praze": "Praha",
        "Brně": "Brno",
        "Plzni": "Plzeň",
        "Hradci Králové": "Hradec Králové",
        "Českých Budějovicích": "České Budějovice",
        "Karlových Varech": "Karlovy Vary",
        "Vídni": "Vídeň",
        "Ostravě": "Ostrava",
    },
    "lt": {
        "Vilniuje": "Vilnius",
        "Kaune": "Kaunas",
        "Klaipėdoje": "Klaipėda",
        "Šiauliuose": "Šiauliai",
        "Panevėžyje": "Panevėžys",
        "Trakuose": "Trakai",
    },
    "eu": {
        "Bilbon": "Bilbo",
        "Donostian": "Donostia",
        "Gasteizen": "Gasteiz",
        "Bilboko": "Bilbo",
        "Iruñean": "Iruñea",
    },
}


@pytest.mark.parametrize(
    ("language", "written", "town"),
    [(lang, w, t) for lang, pairs in CASES.items() for w, t in pairs.items()],
)
def test_a_name_in_a_case_is_read_in_its_nominative(language, written, town):
    found = nominative(written, language)
    assert found is not None and found[0] == town


@pytest.mark.parametrize("name", ["Львів", "Суми", "London", "Kraków", "l'Hospitalet de Llobregat"])
def test_a_city_name_is_left_as_written(name):
    assert is_city(name)
    assert nominative(name) is None


@pytest.mark.parametrize(
    "text",
    [
        "",
        " ",
        "Lumenport",
        "стіл",
        "a\nb",
        "x" * 500,
        "-" * 90,
        "і " * 40,
        "аааааа-" * 6,
        "\ud800а",
    ],
)
def test_what_is_not_a_city_is_not_turned_into_one(text):
    assert nominative(text) is None


def test_the_small_letters_of_the_message_stay():
    assert nominative("львові") == ("львів", "uk")


class Geo:
    """Knows the given names; records what was asked."""

    def __init__(self, *known: str) -> None:
        self.known = known
        self.asked: list[tuple[str, str]] = []

    def get(self, url: str, *, timeout: float, max_bytes: int) -> bytes:
        query = parse_qs(urlsplit(url).query)
        name, language = query["name"][0], query["language"][0]
        self.asked.append((name, language))
        if name not in self.known:
            return b"{}"
        row = {"name": name, "latitude": 49.8, "longitude": 24.0, "country_code": "UA"}
        return json.dumps({"results": [row]}).encode()


class Forecast:
    def get(self, url: str, *, timeout: float, max_bytes: int) -> bytes:
        now = {
            "time": "2026-12-24T10:00",
            "temperature_2m": 1.0,
            "apparent_temperature": -2.0,
            "wind_speed_10m": 5.0,
            "precipitation": 0.0,
            "weather_code": 1,
        }
        return json.dumps({"current": now, "timezone": "Europe/Kyiv"}).encode()


def test_ukrainian_case_is_looked_up_first_and_the_town_is_named():
    geo = Geo("Львів")
    client = Client(Forecast(), resolver=Geocoder(geo, enabled=True), use_cache=False)
    out = client.weather_now(place="Львові")
    assert geo.asked[0] == ("Львів", "uk")
    assert out["available"] and out["place_name"] == "Львів"
    assert "place_name" not in client.weather_now(place="Львів")


def test_the_language_of_the_computer_goes_first_and_is_asked_in():
    geo = Geo("Londyn")
    coder = Geocoder(geo, enabled=True, region="pl_PL.UTF-8")
    assert coder.resolve("Londynie") is not None
    assert geo.asked[0] == ("Londyn", "pl")


def test_another_language_is_tried_only_after_the_name_as_written():
    geo = Geo("Vilnius")
    coder = Geocoder(geo, enabled=True, region="en_GB.UTF-8")
    assert coder.resolve("Vilniuje") is not None
    assert geo.asked[0][0] == "Vilniuje"
    assert coder.read_as("Vilniuje") == "Vilnius"


def test_a_village_the_list_does_not_have_is_still_found_as_written():
    geo = Geo("Львова")  # asked after «Львів» is not found
    coder = Geocoder(geo, enabled=True)
    assert coder.resolve("Львова") is not None
    assert coder.read_as("Львова") is None


class Namesakes(Geo):
    """A large city and a hamlet of unknown population under one name."""

    def get(self, url: str, *, timeout: float, max_bytes: int) -> bytes:
        if parse_qs(urlsplit(url).query)["name"][0] != "Wrocław":
            return b"{}"
        rows = [
            {"name": "Wroclaw", "latitude": 51.1, "longitude": 17.0, "population": 672545},
            {"name": "Wrocławki", "latitude": 53.3, "longitude": 18.6},
        ]
        return json.dumps({"results": rows}).encode()


def test_a_city_read_from_a_case_beats_a_namesake_of_unknown_size():
    coder = Geocoder(Namesakes(), enabled=True, region="pl_PL.UTF-8")
    assert coder.resolve("Wrocławiu") == pytest.approx((51.1, 17.0))
    assert coder.resolve("Wrocław") is None  # as written: still a choice, as before
