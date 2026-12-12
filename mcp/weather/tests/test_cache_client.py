# SPDX-License-Identifier: Apache-2.0
"""Hook into the D124 forecast client, if that package is present. No real network."""

from __future__ import annotations

import json

import pytest

from vilna_mcp_weather.cache import FakeClock, WeatherCache, cache_enabled

client_mod = pytest.importorskip("vilna_mcp_weather.client")
Client = client_mod.Client
TransportError = client_mod.TransportError

LAT, LON = 41.34, 2.08
NOW = "2027-03-10T15:00"
ZONE = "Europe/Madrid"


def current_payload(temperature=18.4):
    return {
        "timezone": ZONE,
        "current": {
            "time": NOW,
            "temperature_2m": temperature,
            "apparent_temperature": 17.1,
            "precipitation": 0.2,
            "weather_code": 2,
            "wind_speed_10m": 12.5,
        },
    }


class FakeTransport:
    def __init__(self, body: dict):
        self.body = body
        self.calls = 0

    def get(self, url: str, *, timeout: float, max_bytes: int) -> bytes:
        self.calls += 1
        return json.dumps(self.body).encode()


def test_flag_off_does_not_use_the_cache(tmp_path, monkeypatch):
    monkeypatch.delenv("GLOXI_WEATHER_CACHE", raising=False)
    monkeypatch.delenv("VILNA_WEATHER_CACHE", raising=False)
    assert cache_enabled(env={}) is False
    transport = FakeTransport(current_payload())
    client = Client(transport, cache_dir=tmp_path / "cache")
    first = client.weather_now(latitude=LAT, longitude=LON)
    second = client.weather_now(latitude=LAT, longitude=LON)
    assert first["available"] is True
    assert second["available"] is True
    assert "fresh" not in first
    assert transport.calls == 2


def test_flag_on_serves_the_second_call_from_the_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("GLOXI_WEATHER_CACHE", "1")
    clock = FakeClock()
    cache = WeatherCache(tmp_path / "cache", clock=clock)
    transport = FakeTransport(current_payload(18.4))
    client = Client(transport, cache=cache, use_cache=True)
    first = client.weather_now(latitude=LAT, longitude=LON)
    second = client.weather_now(latitude=LAT, longitude=LON)
    assert first["available"] is True
    assert first["fresh"] is True
    assert first["temperature_c"] == 18.4
    assert second["temperature_c"] == 18.4
    assert second["fresh"] is True
    assert transport.calls == 1


def test_client_without_network_returns_stale_age_not_a_fresh_reading(tmp_path):
    clock = FakeClock()
    cache = WeatherCache(tmp_path / "cache", clock=clock, min_interval=0)
    transport = FakeTransport(current_payload(18.4))
    client = Client(transport, cache=cache, use_cache=True)
    client.weather_now(latitude=LAT, longitude=LON)
    clock.advance(40 * 60)
    # A later client that may not reach the network.
    offline = Client(
        transport,
        cache=cache,
        use_cache=True,
        network_ok=False,
    )
    result = offline.weather_now(latitude=LAT, longitude=LON)
    assert result["available"] is False
    assert result["fresh"] is False
    assert result["reason"] == "no_network"
    assert result["age_message"] == "Data from 40 min ago."
    assert result["last"]["temperature_c"] == 18.4
    assert "temperature_c" not in result
    assert transport.calls == 1
