# SPDX-License-Identifier: Apache-2.0
"""D338: the place check in the weather server, through tools/call. No network.

The geocoder and the forecast get fake transports. Every place is invented or a
public city name.
"""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from test_client import FakeTransport, current_payload

from vilna_mcp_weather import request_place
from vilna_mcp_weather.client import Client
from vilna_mcp_weather.geocode import ALLOWED_HOST, Geocoder
from vilna_mcp_weather.server import Server


def _row(name: str, lat: float, lon: float, cc: str, country: str, pop: int, region: str = ""):
    return {
        "name": name,
        "latitude": lat,
        "longitude": lon,
        "country_code": cc,
        "country": country,
        "population": pop,
        "admin1": region,
    }


GEO: dict[str, list[dict[str, Any]]] = {
    "львів": [_row("Львів", 49.84, 24.03, "UA", "Ukraine", 717273)],
    "lviv": [_row("Lviv", 49.84, 24.03, "UA", "Ukraine", 717273)],
    "l'viv": [_row("Lviv", 49.84, 24.03, "UA", "Ukraine", 717273)],
    "сагунто": [_row("Sagunto", 39.68, -0.27, "ES", "Spain", 66070)],
    "sagunto": [_row("Sagunto", 39.68, -0.27, "ES", "Spain", 66070)],
    "кривий ріг": [_row("Кривий Ріг", 47.91, 33.39, "UA", "Ukraine", 612750)],
    "bukovel": [_row("Bukovel", 48.36, 24.40, "UA", "Ukraine", 0)],
    "буковель": [_row("Буковель", 48.36, 24.40, "UA", "Ukraine", 0)],
    # A fuzzy answer: another town for a name the service does not know.
    "zorbania": [_row("Zaragoza", 41.65, -0.88, "ES", "Spain", 674997)],
    "springfield": [
        _row("Springfield", 39.80, -89.64, "US", "United States", 114394, "Illinois"),
        _row("Springfield", 37.22, -93.29, "US", "United States", 169176, "Missouri"),
    ],
    "paris": [
        _row("Paris", 48.85, 2.35, "FR", "France", 2138551, "Ile-de-France"),
        _row("Paris", 33.66, -95.56, "US", "United States", 24782, "Texas"),
    ],
}


class GeoTransport:
    def __init__(self) -> None:
        self.asked: list[str] = []

    def get(self, url: str, *, timeout: float, max_bytes: int) -> bytes:
        parts = urlsplit(url)
        assert parts.hostname == ALLOWED_HOST
        query = parse_qs(parts.query)
        name = query["name"][0]
        self.asked.append(name)
        rows = GEO.get(name.casefold(), [])
        country = query.get("countryCode", [None])[0]
        if country:
            rows = [r for r in rows if r["country_code"] == country.upper()]
        return json.dumps({"results": rows}).encode() if rows else b"{}"


def _server(geo: GeoTransport) -> tuple[Server, FakeTransport]:
    forecast = FakeTransport(current_payload())
    geocoder = Geocoder(geo, enabled=True, lang="uk", zone="Europe/Madrid")
    return Server(Client(forecast, resolver=geocoder)), forecast


def _call(server: Server, place: str, tool: str = "weather_now") -> dict[str, Any]:
    msg = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": tool, "arguments": {"place": place}},
    }
    return server.handle(msg)["result"]["structuredContent"]


@pytest.fixture
def flag_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(request_place.FLAG_ENV, "1")


@pytest.fixture
def flag_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(request_place.FLAG_ENV, raising=False)


LISTED = ["Львів", "Львові", "Lviv", "Сагунто", "Кривому Розі"]


@pytest.mark.parametrize("place", LISTED)
def test_listed_places_resolve_as_before(place: str, flag_on: None) -> None:
    geo_on = GeoTransport()
    server_on, forecast_on = _server(geo_on)
    on = _call(server_on, place)
    assert on["available"] is True, (place, on)
    assert forecast_on.calls


@pytest.mark.parametrize("place", LISTED)
def test_flag_on_gives_the_same_forecast_request_as_flag_off(
    place: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(request_place.FLAG_ENV, raising=False)
    geo_off = GeoTransport()
    server_off, forecast_off = _server(geo_off)
    off = _call(server_off, place)
    monkeypatch.setenv(request_place.FLAG_ENV, "1")
    geo_on = GeoTransport()
    server_on, forecast_on = _server(geo_on)
    on = _call(server_on, place)
    assert on == off
    assert [c[0] for c in forecast_on.calls] == [c[0] for c in forecast_off.calls]
    assert geo_on.asked == geo_off.asked  # no extra geocoder calls for a listed name


def test_unlisted_small_town_is_found(flag_on: None) -> None:
    geo = GeoTransport()
    server, _ = _server(geo)
    out = _call(server, "Bukovel")
    assert out["available"] is True
    assert geo.asked == ["Bukovel"]


def test_unlisted_small_town_in_a_case_is_found(flag_on: None) -> None:
    geo = GeoTransport()
    server, _ = _server(geo)
    out = _call(server, "Буковелі")
    assert out["available"] is True, out
    assert "Буковель" in geo.asked
    assert (
        len(geo.asked) <= 2 * request_place.MAX_UNLISTED_LOOKUPS
    )  # each lookup may add a transliteration


def test_mismatched_answer_is_a_distinct_error(flag_on: None) -> None:
    geo = GeoTransport()
    server, forecast = _server(geo)
    out = _call(server, "Zorbania")
    assert out["available"] is False
    assert out["reason"] == "place_unknown"
    assert "Zorbania" in out["message"]
    assert forecast.calls == []  # no forecast for another city


def test_mismatched_answer_with_flag_off_is_unchanged(flag_off: None) -> None:
    geo = GeoTransport()
    server, _ = _server(geo)
    out = _call(server, "Zorbania")
    assert out["available"] is True  # main takes the fuzzy answer


def test_unknown_place_with_flag_off_is_unchanged(flag_off: None) -> None:
    geo = GeoTransport()
    server, _ = _server(geo)
    out = _call(server, "Qorbania")
    assert out["available"] is False
    assert out["reason"] == "place_unresolved"


def test_unknown_place_with_flag_on_is_distinct(flag_on: None) -> None:
    geo = GeoTransport()
    server, forecast = _server(geo)
    out = _call(server, "Qorbania")
    assert out["reason"] == "place_unknown"
    assert forecast.calls == []
    assert len(geo.asked) <= request_place.MAX_UNLISTED_LOOKUPS * 3


def test_namesakes_without_a_clear_one_are_ambiguous(flag_on: None) -> None:
    geo = GeoTransport()
    server, forecast = _server(geo)
    out = _call(server, "Springfield")
    assert out["available"] is False
    assert out["reason"] == "place_ambiguous"
    assert forecast.calls == []


def test_country_after_comma_picks_the_namesake(flag_on: None) -> None:
    geo = GeoTransport()
    server, _ = _server(geo)
    out = _call(server, "Paris, Texas")
    assert out["available"] is True, out


def test_coordinates_are_not_checked(flag_on: None) -> None:
    geo = GeoTransport()
    server, _ = _server(geo)
    msg = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "weather_now", "arguments": {"latitude": 49.8, "longitude": 24.0}},
    }
    out = server.handle(msg)["result"]["structuredContent"]
    assert out["available"] is True
    assert geo.asked == []


def test_no_directory_keeps_the_old_behaviour(flag_on: None, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(request_place, "directory", lambda: None)
    geo = GeoTransport()
    server, _ = _server(geo)
    out = _call(server, "Zorbania")
    assert out["available"] is True
