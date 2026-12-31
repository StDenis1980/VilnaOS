# SPDX-License-Identifier: Apache-2.0
"""D341 (#967): with ProtectHome=yes the chosen weather place is not seen.

The person picks a place for the Vilna weather widget; it is stored in their
GSettings (weather-location under ~/.config). Here a fake gi
reads an invented settings file in a throwaway home. Hiding the home is
simulated by moving that folder away, as ProtectHome=yes makes it
inaccessible, so the tests need neither PyGObject nor bubblewrap and run in CI.
No network and no root.
"""

from __future__ import annotations

import io
import json
import sys
import types
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from test_client import current_payload, daily_payload

from vilna_mcp_weather import geocode
from vilna_mcp_weather import server as server_mod

ROOT = Path(__file__).resolve().parents[3]
WEATHER_UNIT = ROOT / "sandro" / "systemd" / "vilna-mcp-weather@.service"

# Invented place, not the capital used below.
PLACE = "Neriva"
LAT, LON = 41.3, 2.1
ZONE = "Europe/Madrid"
ZONE_TAB = "ES\t+4024-00341\tEurope/Madrid"
CAPITAL = (40.4, -3.7)


class Homes:
    """The person's settings as the fake GSettings sees them."""

    def __init__(self, base: Path) -> None:
        self.home = base / "person-home"
        self.file = self.home / ".config" / "dconf" / "user"
        self.file.parent.mkdir(parents=True)
        self.file.write_text(json.dumps([PLACE, LAT, LON]), encoding="utf-8")
        self.urls: list[str] = []

    def hide(self) -> None:
        self.home.rename(self.home.with_name("person-home-hidden"))

    def read(self) -> tuple:
        try:
            return tuple(json.loads(self.file.read_text(encoding="utf-8")))
        except FileNotFoundError:
            return ("", 0.0, 0.0)  # the schema default

    def get(self, url: str, *, timeout: float, max_bytes: int) -> bytes:
        self.urls.append(url)
        query = parse_qs(urlsplit(url).query)
        if "daily" not in query:
            payload = current_payload()
        else:
            payload = daily_payload(int(query.get("forecast_days", ["7"])[0]))
        return json.dumps(payload).encode()

    def asked(self) -> list[tuple[float, float]]:
        return [
            (float(q["latitude"][0]), float(q["longitude"][0]))
            for q in (parse_qs(urlsplit(u).query) for u in self.urls)
        ]


@pytest.fixture
def homes(tmp_path, monkeypatch):
    state = Homes(tmp_path)
    schema = types.SimpleNamespace(has_key=lambda key: key == geocode.LOCATION_KEY)
    settings = types.SimpleNamespace(get_value=lambda key: types.SimpleNamespace(unpack=state.read))
    gio = types.SimpleNamespace(
        SettingsSchemaSource=types.SimpleNamespace(
            get_default=lambda: types.SimpleNamespace(lookup=lambda sid, recursive: schema)
        ),
        Settings=types.SimpleNamespace(new=lambda sid: settings),
    )
    gi = types.ModuleType("gi")
    gi.require_version = lambda name, version: None  # type: ignore[attr-defined]
    repository = types.ModuleType("gi.repository")
    repository.Gio = gio  # type: ignore[attr-defined]
    gi.repository = repository  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "gi", gi)
    monkeypatch.setitem(sys.modules, "gi.repository", repository)
    monkeypatch.setenv("HOME", str(state.home))
    monkeypatch.delenv(geocode.FLAG_ENV, raising=False)
    monkeypatch.delenv("VILNA_WEATHER_HOST", raising=False)
    monkeypatch.setattr(
        server_mod,
        "system_location",
        lambda: {"zone": ZONE, "zone_tab": ZONE_TAB, "region": "es_ES.UTF-8"},
    )
    real_client = server_mod.Client
    monkeypatch.setattr(
        server_mod,
        "Client",
        lambda **kw: real_client(state, cache_dir=tmp_path / "cache", **kw),
    )
    return state


def ask(monkeypatch, name: str, arguments: dict) -> dict:
    """Run the real server.main on one request."""
    request = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    }
    out = io.StringIO()
    with monkeypatch.context() as m:
        m.setattr(sys, "stdin", io.StringIO(json.dumps(request) + "\n"))
        m.setattr(sys, "stdout", out)
        code = server_mod.main([])
    assert code == 0, out.getvalue()
    return json.loads(out.getvalue())["result"]


def test_the_weather_unit_hides_the_home():
    if not WEATHER_UNIT.is_file():
        pytest.skip("the package build has no Sandro units")
    unit = WEATHER_UNIT.read_text(encoding="utf-8")
    assert "\nProtectHome=yes\n" in unit
    for line in unit.splitlines():
        assert not line.startswith(("BindPaths=", "BindReadOnlyPaths=", "ReadWritePaths="))


def test_with_the_home_visible_gsettings_gives_the_picked_place(homes):
    assert geocode.GSettingsLocation().weather_location() == (PLACE, LAT, LON)
    geo = geocode.Geocoder(
        enabled=True, settings=geocode.GSettingsLocation(), zone=ZONE, zone_tab=ZONE_TAB
    )
    assert geo.resolve_mine() == (LAT, LON, PLACE)


def test_with_the_home_hidden_gsettings_gives_the_capital(homes):
    homes.hide()
    assert geocode.GSettingsLocation().weather_location() == ("", 0.0, 0.0)
    capital = geocode.capital_place("ES")
    geo = geocode.Geocoder(
        enabled=True, settings=geocode.GSettingsLocation(), zone=ZONE, zone_tab=ZONE_TAB
    )
    assert geo.resolve_mine() == (capital.latitude, capital.longitude, capital.name)


@pytest.mark.parametrize("name", ["weather_now", "weather_forecast"])
@pytest.mark.parametrize("hidden", [False, True], ids=["home-visible", "home-hidden"])
def test_the_server_main_asks_for_the_capital_when_no_place_is_given(
    homes, monkeypatch, name, hidden
):
    if hidden:
        homes.hide()
    result = ask(monkeypatch, name, {})
    assert result["isError"] is False, result
    assert result["structuredContent"]["available"] is True, result
    assert homes.asked() == [CAPITAL]
    assert result["structuredContent"]["place_name"] == geocode.capital_place("ES").name


@pytest.mark.parametrize("name", ["weather_now", "weather_forecast"])
def test_coordinates_passed_with_the_request_reach_the_hidden_server(homes, monkeypatch, name):
    homes.hide()
    result = ask(monkeypatch, name, {"latitude": LAT, "longitude": LON})
    assert result["isError"] is False, result
    assert result["structuredContent"]["available"] is True, result
    assert homes.asked() == [(LAT, LON)]
    assert PLACE not in homes.urls[0]
