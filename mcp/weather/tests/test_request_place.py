# SPDX-License-Identifier: Apache-2.0
"""D338: the place of a weather request, read from the request and checked in the city directory.

The directory is the existing list of mcp/weather (vilna_mcp_weather.cities, GeoNames).
The geocoder gets a fake transport, so nothing touches the network, and every request
is an invented phrase in Ukrainian, English or Spanish.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from vilna_mcp_weather import cities, geocode
from vilna_mcp_weather import request_place as wp

ROOT = Path(__file__).resolve().parents[2]
SRC = Path(__file__).resolve().parents[1] / "src"

ON = {wp.FLAG_ENV: "1"}


def _row(
    name: str, lat: float, lon: float, cc: str, country: str, pop: int, region: str = ""
) -> dict[str, Any]:
    return {
        "name": name,
        "latitude": lat,
        "longitude": lon,
        "country_code": cc,
        "country": country,
        "population": pop,
        "admin1": region,
    }


FAKE_GEO: dict[str, list[dict[str, Any]]] = {
    "львів": [_row("Львів", 49.84, 24.03, "UA", "Ukraine", 717273)],
    "lviv": [_row("Lviv", 49.84, 24.03, "UA", "Ukraine", 717273)],
    "кривий ріг": [_row("Кривий Ріг", 47.91, 33.39, "UA", "Ukraine", 612750)],
    "одеса": [_row("Одеса", 46.48, 30.73, "UA", "Ukraine", 1015826)],
    "київ": [_row("Київ", 50.45, 30.52, "UA", "Ukraine", 2797553)],
    "valencia": [
        _row("Valencia", 39.47, -0.38, "ES", "Spain", 794288, "Valencian Community"),
        _row("Valencia", 10.16, -68.01, "VE", "Venezuela", 1385083, "Carabobo"),
    ],
    "valència": [_row("València", 39.47, -0.38, "ES", "Spain", 794288)],
    "bilbao": [_row("Bilbao", 43.26, -2.93, "ES", "Spain", 346405)],
    "sevilla": [_row("Sevilla", 37.39, -5.98, "ES", "Spain", 684234)],
    "madrid": [_row("Madrid", 40.42, -3.70, "ES", "Spain", 3255944)],
    "sagunto": [_row("Sagunto", 39.68, -0.27, "ES", "Spain", 66070)],
    "girona": [_row("Girona", 41.98, 2.82, "ES", "Spain", 100266)],
    "new york": [_row("New York", 40.71, -74.01, "US", "United States", 8804190)],
    "springfield": [
        _row("Springfield", 39.80, -89.64, "US", "United States", 114394, "Illinois"),
        _row("Springfield", 37.22, -93.29, "US", "United States", 169176, "Missouri"),
    ],
    "paris": [
        _row("Paris", 48.85, 2.35, "FR", "France", 2138551, "Ile-de-France"),
        _row("Paris", 33.66, -95.56, "US", "United States", 24782, "Texas"),
    ],
    # A fuzzy answer: the service returns another town for a name it does not know.
    "zorbania": [_row("Zaragoza", 41.65, -0.88, "ES", "Spain", 674997)],
}


class FakeTransport:
    """Answers by the name query and records every request. No network."""

    def __init__(self) -> None:
        self.asked: list[str] = []

    def get(self, url: str, *, timeout: float, max_bytes: int) -> bytes:
        parts = urlsplit(url)
        assert parts.scheme == "https" and parts.hostname == geocode.ALLOWED_HOST
        query = parse_qs(parts.query)
        name = query["name"][0]
        self.asked.append(name)
        rows = FAKE_GEO.get(name.casefold(), [])
        country = query.get("countryCode", [None])[0]
        if country:
            rows = [r for r in rows if r["country_code"] == country.upper()]
        return json.dumps({"results": rows}).encode() if rows else b"{}"


class BrokenTransport:
    def get(self, url: str, *, timeout: float, max_bytes: int) -> bytes:
        raise geocode.TransportError("no_network")


@pytest.fixture
def transport() -> FakeTransport:
    return FakeTransport()


def _geocoder(transport: Any, lang: str = "uk") -> geocode.Geocoder:
    return geocode.Geocoder(transport, enabled=True, lang=lang)


# -- the flag -------------------------------------------------------------------------


def test_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(wp.FLAG_ENV, raising=False)
    assert wp.enabled() is False
    assert wp.check("яка погода у Львові?").status == wp.OFF
    assert wp.locate("яка погода у Львові?").status == wp.OFF


@pytest.mark.parametrize("value", ["1", "true", "YES", "on"])
def test_flag_on(value: str) -> None:
    assert wp.enabled({wp.FLAG_ENV: value}) is True


@pytest.mark.parametrize("value", ["", "0", "false", "off", "maybe"])
def test_flag_off_values(value: str) -> None:
    assert wp.enabled({wp.FLAG_ENV: value}) is False


# -- known places ---------------------------------------------------------------------

KNOWN = [
    ("яка погода у Львові?", "Львів", "uk"),
    ("яка погода у львові", "львів", "uk"),
    ("прогноз погоди в Одесі на завтра", "Одеса", "uk"),
    ("яка погода у Кривому Розі?", "Кривий Ріг", "uk"),
    ("яка погода завтра у Львові?", "Львів", "uk"),
    ("чи буде дощ у Львові?", "Львів", "uk"),
    ("погода в місті Львів", "Львів", "uk"),
    ("погода Львів", "Львів", "uk"),
    ("прогноз для Києва", "Київ", "uk"),
    ("яка погода у Львові, будь ласка?", "Львів", "uk"),
    ("How is the weather in Lviv?", "Lviv", "en"),
    ("What's the weather in Lviv?", "Lviv", "en"),
    ("weather in New York tomorrow", "New York", "en"),
    ("weather in the city of Lviv", "Lviv", "en"),
    ("weather Lviv", "Lviv", "en"),
    ("weather for Lviv", "Lviv", "en"),
    ("Tell me the weather in Madrid please", "Madrid", "en"),
    ("is it going to rain in Girona tomorrow?", "Girona", "en"),
    ("¿Qué tiempo hace en Valencia?", "Valencia", "es"),
    ("¿Qué clima hace en Bilbao?", "Bilbao", "es"),
    ("¿Lloverá mañana en Sevilla?", "Sevilla", "es"),
    ("el tiempo en Sevilla", "Sevilla", "es"),
    ("¿Qué tiempo hará mañana en Madrid?", "Madrid", "es"),
    ("Dime el tiempo en Madrid, por favor", "Madrid", "es"),
    ("¿Qué tiempo hace en Sagunto?", "Sagunto", "es"),
]


@pytest.mark.parametrize(("text", "query", "lang"), KNOWN)
def test_known_place_is_found(text: str, query: str, lang: str) -> None:
    result = wp.check(text, env=ON)
    assert result.status == wp.FOUND, (text, result)
    assert result.query == query
    assert result.lang == lang
    assert result.may_use_here is False


COORDS = [
    ("яка погода у Львові?", 49.84, 24.03),
    ("яка погода у Кривому Розі?", 47.91, 33.39),
    ("прогноз погоди в Одесі на завтра", 46.48, 30.73),
    ("How is the weather in Lviv?", 49.84, 24.03),
    ("weather in New York tomorrow", 40.71, -74.01),
    ("¿Qué tiempo hace en Bilbao?", 43.26, -2.93),
    ("¿Lloverá mañana en Sevilla?", 37.39, -5.98),
    ("¿Qué tiempo hace en Sagunto?", 39.68, -0.27),
]


@pytest.mark.parametrize(("text", "lat", "lon"), COORDS)
def test_known_place_gets_coordinates(
    text: str, lat: float, lon: float, transport: FakeTransport
) -> None:
    result = wp.locate(text, _geocoder(transport).lookup, env=ON)
    assert result.status == wp.FOUND, (text, result)
    assert (result.latitude, result.longitude) == (lat, lon)


def test_lookup_gets_the_nominative(transport: FakeTransport) -> None:
    wp.locate("яка погода у Львові?", _geocoder(transport).lookup, env=ON)
    assert transport.asked and transport.asked[0] == "Львів"


# -- names the directory does not list ------------------------------------------------

UNLISTED = [
    ("яка погода у Зурбаганії?", "Зурбаганії", "uk"),
    ("а в Зурбаганії?", "Зурбаганії", "uk"),
    ("яка погода в селі Зурбаганівка?", "Зурбаганівка", "uk"),
    ("яка погода в Україні?", "Україні", "uk"),
    ("what is the weather in Zorbania?", "Zorbania", "en"),
    ("weather in Spain", "Spain", "en"),
    ("weather in zorbania city", "zorbania", "en"),
    ("qué tiempo hace en Zorbania?", "Zorbania", "es"),
    ("¿Qué tiempo hace en Zorbania?", "Zorbania", "es"),
]


@pytest.mark.parametrize(("text", "written", "lang"), UNLISTED)
def test_unlisted_place_is_not_rejected_before_the_geocoder(
    text: str, written: str, lang: str
) -> None:
    result = wp.check(text, env=ON)
    assert result.status == wp.UNLISTED, (text, result)
    assert result.written == written
    assert result.query == written
    assert result.lang == lang
    assert result.may_use_here is False


def test_small_town_missing_from_the_directory_is_found_by_the_geocoder() -> None:
    assert not cities.is_city("Буковель")
    asked: list[str] = []

    def lookup(query: str) -> Any:
        asked.append(query)
        return geocode.ok_result(
            [
                geocode.Place(
                    name="Буковель",
                    latitude=48.36,
                    longitude=24.40,
                    country="Ukraine",
                    country_code="UA",
                    region="Ivano-Frankivsk",
                )
            ],
            source="network",
            attempt="as_written",
        )

    result = wp.locate("яка погода в Буковелі?", lookup, env=ON)
    # The directory cannot undo this case, so the ending rules offer the base forms.
    assert asked[0] == "Буковелі" and "Буковель" in asked
    assert result.status == wp.FOUND
    assert (result.latitude, result.longitude) == (48.36, 24.40)


def test_small_town_written_in_its_base_form_gets_coordinates() -> None:
    def lookup(query: str) -> Any:
        return geocode.ok_result(
            [
                geocode.Place(
                    name="Bukovel",
                    latitude=48.36,
                    longitude=24.40,
                    country="Ukraine",
                    country_code="UA",
                    region="",
                )
            ],
            source="network",
            attempt="as_written",
        )

    result = wp.locate("weather in Bukovel", lookup, env=ON)
    assert result.status == wp.FOUND
    assert (result.latitude, result.longitude) == (48.36, 24.40)


def test_unlisted_name_with_a_different_answer_is_unknown() -> None:
    def lookup(query: str) -> Any:
        return geocode.ok_result(
            [
                geocode.Place(
                    name="Zaragoza",
                    latitude=41.65,
                    longitude=-0.88,
                    country="Spain",
                    country_code="ES",
                    region="",
                )
            ],
            source="network",
            attempt="as_written",
        )

    result = wp.locate("what is the weather in Zorbania?", lookup, env=ON)
    assert result.status == wp.UNKNOWN
    assert "Zorbania" in result.message
    assert result.latitude is None


def test_unlisted_name_with_a_longer_answer_is_unknown() -> None:
    def lookup(query: str) -> Any:
        return geocode.ok_result(
            [
                geocode.Place(
                    name="Zorbania Beach",
                    latitude=1.0,
                    longitude=1.0,
                    country="Nowhere",
                    country_code="XX",
                    region="",
                )
            ],
            source="network",
            attempt="as_written",
        )

    assert wp.locate("weather in Zorbania", lookup, env=ON).status == wp.UNKNOWN


def test_without_a_directory_the_geocoder_still_decides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(wp, "directory", lambda: None)
    assert wp.check("яка погода у Львові?", env=ON).status == wp.UNLISTED

    def lookup(query: str) -> Any:
        return geocode.ok_result(
            [
                geocode.Place(
                    name="Львові",
                    latitude=49.84,
                    longitude=24.03,
                    country="Ukraine",
                    country_code="UA",
                    region="",
                )
            ],
            source="network",
            attempt="as_written",
        )

    result = wp.locate("яка погода у Львові?", lookup, env=ON)
    assert result.status == wp.FOUND
    assert result.latitude == 49.84


# -- unknown places -------------------------------------------------------------------

UNKNOWN = [
    ("яка погода у Зурбаганії?", "Зурбаганії", "uk"),
    ("а в Зурбаганії?", "Зурбаганії", "uk"),
    ("яка погода в селі Зурбаганівка?", "Зурбаганівка", "uk"),
    ("яка погода в Україні?", "Україні", "uk"),
    ("what is the weather in Zorbania?", "Zorbania", "en"),
    ("weather in Spain", "Spain", "en"),
    ("weather in zorbania city", "zorbania", "en"),
    ("qué tiempo hace en Zorbania?", "Zorbania", "es"),
    ("¿Qué tiempo hace en Zorbania?", "Zorbania", "es"),
]


@pytest.mark.parametrize(("text", "written", "lang"), UNKNOWN)
def test_unknown_place_is_honest(
    text: str, written: str, lang: str, transport: FakeTransport
) -> None:
    result = wp.locate(text, _geocoder(transport).lookup, env=ON)
    assert result.status == wp.UNKNOWN, (text, result)
    assert result.written == written
    assert result.lang == lang
    assert written in result.message
    assert result.query == written
    assert result.latitude is None and result.longitude is None
    assert result.may_use_here is False


@pytest.mark.parametrize(("text", "written", "lang"), UNKNOWN)
def test_unknown_place_never_gets_coordinates_or_another_city(
    text: str, written: str, lang: str, transport: FakeTransport
) -> None:
    result = wp.locate(text, _geocoder(transport).lookup, home="ES", env=ON)
    assert result.status == wp.UNKNOWN
    assert result.latitude is None
    assert transport.asked  # the geocoder is asked, and its answer decides


def test_fuzzy_answer_of_another_town_is_not_taken(transport: FakeTransport) -> None:
    # "Zorbania" is not in the directory, so the lookup is never asked; check the guard
    # itself on a directory name whose lookup answers with a different town.
    geo = _geocoder(transport)
    result = wp.locate("weather in Girona", lambda q: geo.lookup("Zorbania"), env=ON)
    assert result.status == wp.UNKNOWN
    assert result.latitude is None


def test_lookup_failure_is_not_another_place() -> None:
    geo = _geocoder(BrokenTransport())
    result = wp.locate("weather in Lviv", geo.lookup, env=ON)
    assert result.status == wp.UNKNOWN
    assert result.latitude is None


def test_lookup_exception_is_not_another_place() -> None:
    def boom(query: str) -> Any:
        raise RuntimeError("broken")

    result = wp.locate("weather in Lviv", boom, env=ON)
    assert result.status == wp.UNKNOWN


# -- ambiguous ------------------------------------------------------------------------


def test_two_places_are_ambiguous() -> None:
    result = wp.check("погода у Львові та Києві", env=ON)
    assert result.status == wp.AMBIGUOUS
    assert result.choices == ("Львові", "Києві")
    assert result.may_use_here is False


def test_namesakes_without_a_clear_one_are_ambiguous(transport: FakeTransport) -> None:
    result = wp.locate("weather in Springfield", _geocoder(transport).lookup, env=ON)
    assert result.status == wp.AMBIGUOUS
    assert len(result.choices) == 2
    assert "Illinois" in result.message and "Missouri" in result.message
    assert result.latitude is None


def test_namesakes_with_one_at_home_are_resolved(transport: FakeTransport) -> None:
    result = wp.locate(
        "¿Qué tiempo hace en Valencia?", _geocoder(transport).lookup, home="ES", env=ON
    )
    assert result.status == wp.FOUND
    assert (result.latitude, result.longitude) == (39.47, -0.38)


def test_country_after_comma_is_kept(transport: FakeTransport) -> None:
    result = wp.locate("what is the weather in Paris, Texas?", _geocoder(transport).lookup, env=ON)
    assert result.written == "Paris, Texas"
    assert result.country == "Texas"
    assert result.status == wp.FOUND
    assert (result.latitude, result.longitude) == (33.66, -95.56)


# -- no place named -------------------------------------------------------------------

HERE = [
    "яка погода?",
    "яка погода тут?",
    "яка погода у п'ятницю?",
    "Чи буде дощ завтра?",
    "What's the weather?",
    "what's the weather here?",
    "weather on friday",
    "Will it rain tomorrow?",
    "Gloxi, яка погода?",
    "¿Qué tiempo hace aquí?",
    "¿Lloverá mañana?",
    "",
]


@pytest.mark.parametrize("text", HERE)
def test_no_place_named_is_here(text: str) -> None:
    result = wp.check(text, env=ON)
    assert result.status == wp.HERE, (text, result)
    assert result.may_use_here is True


# -- input limits and the command line ------------------------------------------------


def test_long_text_is_cut() -> None:
    result = wp.check("погода у " + "А" * 5000, env=ON)
    assert result.status == wp.UNLISTED
    assert len(result.written) <= wp.MAX_NAME


def test_control_and_bidi_characters_are_ignored() -> None:
    result = wp.check("яка погода у Львові\u202e?", env=ON)
    assert result.status == wp.FOUND
    assert result.query == "Львів"


def test_non_text_is_rejected() -> None:
    with pytest.raises(TypeError):
        wp.check(None, env=ON)


def _cli(*args: str, stdin: bytes = b"", on: bool = True) -> subprocess.CompletedProcess[bytes]:
    env = {"PYTHONPATH": str(SRC), "PATH": "/usr/bin:/bin"}
    if on:
        env[wp.FLAG_ENV] = "1"
    return subprocess.run(
        [sys.executable, "-m", "vilna_mcp_weather.request_place", *args],
        input=stdin,
        capture_output=True,
        env=env,
        timeout=60,
        check=False,
    )


def test_cli_exit_codes() -> None:
    done = _cli("яка погода у Львові?")
    assert done.returncode == 0
    assert json.loads(done.stdout)["query"] == "Львів"
    assert _cli("яка погода?").returncode == 0
    unlisted = _cli("what is the weather in Zorbania?")
    assert unlisted.returncode == 0
    assert json.loads(unlisted.stdout)["status"] == "unlisted"
    assert _cli("погода у Львові та Києві").returncode == 1
    assert _cli("x" * (wp.MAX_TEXT + 1)).returncode == 2
    assert _cli(stdin=b"\xff\xfe").returncode == 2
    assert _cli(stdin=b"a" * (wp.MAX_STDIN_BYTES + 1)).returncode == 2
    off = _cli("яка погода у Львові?", on=False)
    assert off.returncode == 2
    assert json.loads(off.stdout)["status"] == "off"


def test_cli_reads_stdin() -> None:
    done = _cli(stdin="¿Qué tiempo hace en Bilbao?".encode())
    assert done.returncode == 0
    assert json.loads(done.stdout)["lang"] == "es"
