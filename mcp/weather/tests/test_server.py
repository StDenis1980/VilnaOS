# SPDX-License-Identifier: Apache-2.0
"""MCP server over stdio, with a fake transport. No real network."""

from __future__ import annotations

import io
import json

import pytest
from test_client import (
    LAT,
    LON,
    NOW_TIME,
    PLACE,
    ZONE,
    FakeTransport,
    current_payload,
    daily_payload,
)

from vilna_mcp_weather.client import WeatherError
from vilna_mcp_weather.server import Server, check_arguments, dump, server_with


def handle(server: Server, method: str, params=None, id_=1):
    msg = {"jsonrpc": "2.0", "id": id_, "method": method}
    if params is not None:
        msg["params"] = params
    return server.handle(msg)


def call(server: Server, name: str, arguments=None):
    return handle(server, "tools/call", {"name": name, "arguments": arguments or {}})


def test_initialize_and_list_tools():
    server = server_with(FakeTransport(current_payload()))
    init = handle(server, "initialize", {"protocolVersion": "2025-06-18"})
    assert init["result"]["serverInfo"]["name"] == "vilna-mcp-weather"
    listed = handle(server, "tools/list")["result"]["tools"]
    names = [t["name"] for t in listed]
    assert names == ["weather_now", "weather_forecast"]
    now, forecast = listed
    assert now["annotations"]["readOnlyHint"] is True
    assert now["annotations"]["openWorldHint"] is True
    assert "latitude" in now["inputSchema"]["properties"]
    assert "place" in now["inputSchema"]["properties"]
    assert "days" in forecast["inputSchema"]["properties"]
    assert forecast["inputSchema"]["properties"]["days"]["maximum"] == 16


def test_weather_now_returns_compact_json():
    server = server_with(FakeTransport(current_payload()))
    result = call(server, "weather_now", {"latitude": LAT, "longitude": LON})["result"]
    assert result["isError"] is False
    out = result["structuredContent"]
    assert out["available"] is True
    assert out["temperature_c"] == 18.4
    assert out["feels_like_c"] == 17.1
    assert out["time"] == NOW_TIME
    assert out["timezone"] == ZONE
    assert json.loads(result["content"][0]["text"]) == out


def test_weather_forecast_returns_daily_compact_json():
    server = server_with(FakeTransport(daily_payload(3)))
    result = call(server, "weather_forecast", {"latitude": LAT, "longitude": LON, "days": 3})[
        "result"
    ]
    out = result["structuredContent"]
    assert result["isError"] is False
    assert out["available"] is True
    assert len(out["days"]) == 3
    assert out["days"][0]["date"] == "2027-03-10"


def test_place_alone_is_honest_no_data_not_a_tool_error():
    transport = FakeTransport(current_payload())
    server = server_with(transport)
    result = call(server, "weather_now", {"place": PLACE})["result"]
    assert result["isError"] is False
    assert result["structuredContent"]["available"] is False
    assert result["structuredContent"]["reason"] == "place_unresolved"
    assert transport.calls == []


def test_garbage_body_is_honest_no_data():
    server = server_with(FakeTransport(b"definitely not json"))
    result = call(server, "weather_now", {"latitude": LAT, "longitude": LON})["result"]
    assert result["isError"] is False
    assert result["structuredContent"]["reason"] == "bad_response"


def test_unknown_tool_and_bad_arguments_are_tool_errors():
    server = server_with(FakeTransport(current_payload()))
    assert call(server, "weather_alerts")["result"]["isError"] is True
    missing = call(server, "weather_now")["result"]
    # Neither place nor coordinates: where the person is, which this server cannot know.
    assert missing["structuredContent"]["available"] is False
    bad_days = call(server, "weather_forecast", {"latitude": LAT, "longitude": LON, "days": 17})
    assert bad_days["result"]["isError"] is True
    unknown = call(server, "weather_now", {"latitude": LAT, "longitude": LON, "unit": "K"})
    assert unknown["result"]["isError"] is True


def test_stdio_round_trip():
    server = server_with(FakeTransport(current_payload()))
    request = {
        "jsonrpc": "2.0",
        "id": 7,
        "method": "tools/call",
        "params": {"name": "weather_now", "arguments": {"latitude": LAT, "longitude": LON}},
    }
    stdin = io.StringIO(dump(request) + "\n")
    stdout = io.StringIO()
    server.serve(stdin, stdout)
    reply = json.loads(stdout.getvalue().splitlines()[0])
    assert reply["id"] == 7
    assert reply["result"]["structuredContent"]["temperature_c"] == 18.4


def test_bad_json_line_does_not_stop_the_server():
    server = server_with(FakeTransport(current_payload()))
    stdin = io.StringIO("not json\n" + dump({"jsonrpc": "2.0", "id": 1, "method": "ping"}) + "\n")
    stdout = io.StringIO()
    server.serve(stdin, stdout)
    lines = [json.loads(line) for line in stdout.getvalue().splitlines()]
    assert lines[0]["error"]["code"] == -32700
    assert lines[1]["result"] == {}


def test_check_arguments_rejects_a_bool_as_a_number():
    with pytest.raises(WeatherError):
        check_arguments("weather_now", {"latitude": True, "longitude": 2.1})


def test_the_server_turns_a_place_name_into_coordinates_unless_geocoding_is_off(monkeypatch):
    from vilna_mcp_weather import server as server_module
    from vilna_mcp_weather.geocode import Geocoder

    built = {}

    class Stop(Exception):
        pass

    class Spy:
        def __init__(self, client):
            built["client"] = client

        def serve(self, *_):
            raise Stop

    monkeypatch.setattr(server_module, "Server", Spy)
    monkeypatch.delenv("GLOXI_WEATHER_GEOCODE", raising=False)
    for flag, expected in ((None, True), ("on", True), ("off", False), ("0", False)):
        if flag is not None:
            monkeypatch.setenv("GLOXI_WEATHER_GEOCODE", flag)
        with pytest.raises(Stop):
            server_module.main([])
        resolver = built["client"].resolver
        assert isinstance(resolver, Geocoder)
        assert resolver.enabled is expected
