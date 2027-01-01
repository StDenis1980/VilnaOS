# SPDX-License-Identifier: Apache-2.0
"""MCP server over stdio (newline-delimited JSON-RPC 2.0).

    vilna-mcp-weather

Started by Sandro, never by Gloxi directly. It serves ``weather_now`` and
``weather_forecast`` from the Open-Meteo forecast API. Tests inject a fake
transport so nothing goes on the network.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Callable
from typing import Any, TextIO

from vilna_mcp_weather import __version__
from vilna_mcp_weather.client import (
    MAX_DAYS,
    MAX_PLACE,
    MIN_DAYS,
    Client,
    Transport,
    WeatherError,
)
from vilna_mcp_weather.geocode import FLAG_ENV, Geocoder, geocode_enabled, system_location

PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")

_PLACE = {
    "type": "string",
    "maxLength": MAX_PLACE,
    "description": "Place name. It is not sent to the forecast API; it is turned into "
    "coordinates first, when the geocoding is switched on, and otherwise the place cannot "
    "be resolved.",
}
_LAT = {
    "type": "number",
    "minimum": -90,
    "maximum": 90,
    "description": "Latitude in degrees. Only this and longitude, rounded to 0.1°, are sent.",
}
_LON = {
    "type": "number",
    "minimum": -180,
    "maximum": 180,
    "description": "Longitude in degrees. Only this and latitude, rounded to 0.1°, are sent.",
}
_LOCATION = {
    "place": _PLACE,
    "latitude": _LAT,
    "longitude": _LON,
}
_READ = {"readOnlyHint": True, "openWorldHint": True}


def _tool(name, description, props, required, **annotations):
    return {
        "name": name,
        "description": description,
        "inputSchema": {
            "type": "object",
            "properties": props,
            "required": required,
            "additionalProperties": False,
        },
        "annotations": annotations,
    }


TOOLS = [
    _tool(
        "weather_now",
        "Current weather at a place or at latitude and longitude. "
        "Give a place name, or latitude and longitude, or nothing for where the person is. "
        "The request to the "
        "forecast API carries only coordinates, rounded to 0.1°.",
        _LOCATION,
        [],
        **_READ,
    ),
    _tool(
        "weather_forecast",
        "Daily forecast for 1 to 16 days at a place or at latitude and longitude. "
        "The first day is today, so tomorrow needs days=2. "
        "Give a place name, or latitude and longitude, or nothing for where the person is. "
        "The request to the "
        "forecast API carries only coordinates, rounded to 0.1°.",
        {
            **_LOCATION,
            "days": {
                "type": "integer",
                "minimum": MIN_DAYS,
                "maximum": MAX_DAYS,
                "description": "How many days of forecast from today, 1 to 16 (7 if left out)",
            },
        },
        [],
        **_READ,
    ),
]
_SCHEMAS = {t["name"]: t["inputSchema"] for t in TOOLS}
_TYPES: dict[str, Callable[[Any], bool]] = {
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, int | float) and not isinstance(v, bool),
}


def check_arguments(name: str, args: Any) -> dict:
    schema = _SCHEMAS[name]
    if not isinstance(args, dict):
        raise WeatherError("arguments must be an object")
    unknown = set(args) - set(schema["properties"])
    if unknown:
        raise WeatherError(f"unknown arguments: {sorted(unknown)}")
    missing = [k for k in schema["required"] if k not in args]
    if missing:
        raise WeatherError(f"missing arguments: {missing}")
    for k, v in args.items():
        prop = schema["properties"][k]
        if not _TYPES[prop["type"]](v):
            raise WeatherError(f"'{k}' must be a {prop['type']}")
        if "enum" in prop and v not in prop["enum"]:
            raise WeatherError(f"'{k}' must be one of {prop['enum']}")
        if "maxLength" in prop and len(v) > prop["maxLength"]:
            raise WeatherError(f"'{k}' must be at most {prop['maxLength']} characters")
        if "minimum" in prop and v < prop["minimum"]:
            raise WeatherError(f"'{k}' must be at least {prop['minimum']}")
        if "maximum" in prop and v > prop["maximum"]:
            raise WeatherError(f"'{k}' must be at most {prop['maximum']}")
    return args


class Server:
    def __init__(self, client: Client) -> None:
        self.client = client
        self._handlers: dict[str, Callable[..., dict]] = {
            "weather_now": client.weather_now,
            "weather_forecast": client.weather_forecast,
        }

    def handle(self, msg: Any) -> dict | None:
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            return _error(None, -32600, "not a JSON-RPC 2.0 message")
        method, id_ = msg.get("method"), msg.get("id")
        if "id" not in msg:
            return None
        params = msg.get("params") or {}
        if not isinstance(params, dict):
            return _error(id_, -32602, "params must be an object")
        if method == "initialize":
            asked = params.get("protocolVersion")
            version = asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
            return _result(
                id_,
                {
                    "protocolVersion": version,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "vilna-mcp-weather", "version": __version__},
                },
            )
        if method == "ping":
            return _result(id_, {})
        if method == "tools/list":
            return _result(id_, {"tools": TOOLS})
        if method == "tools/call":
            return _result(id_, self.call(params.get("name"), params.get("arguments", {})))
        return _error(id_, -32601, f"unknown method {method}")

    def call(self, name: Any, args: Any) -> dict:
        if not isinstance(name, str) or name not in self._handlers:
            return _tool_error(f"unknown tool {name}")
        try:
            out = self._handlers[name](**check_arguments(name, args))
        except WeatherError as e:
            return _tool_error(str(e))
        except Exception as e:  # report, keep serving
            return _tool_error(f"{type(e).__name__}: {e}")
        return {
            "content": [{"type": "text", "text": dump(out)}],
            "structuredContent": out,
            "isError": False,
        }

    def serve(self, stdin: TextIO, stdout: TextIO) -> None:
        for line in stdin:
            if not line.strip():
                continue
            try:
                msg = json.loads(line)
            except (ValueError, RecursionError):
                response = _error(None, -32700, "not valid JSON")
            else:
                try:
                    response = self.handle(msg)
                except Exception as e:  # noqa: BLE001 - one bad call never ends the server
                    id_ = msg.get("id") if isinstance(msg, dict) else None
                    response = _error(_plain_id(id_), -32603, f"internal error: {type(e).__name__}")
            if response is not None:
                stdout.write(dump(response) + "\n")
                stdout.flush()


def dump(value: Any) -> str:
    """One JSON line that every reader splits the same way and every encoder can write."""
    text = json.dumps(value, ensure_ascii=False)
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return json.dumps(value)
    for sep in ("\x85", "\u2028", "\u2029"):
        text = text.replace(sep, f"\\u{ord(sep):04x}")
    return text


def _plain_id(id_: Any) -> Any:
    return id_ if isinstance(id_, str | int) and not isinstance(id_, bool) else None


def _result(id_: Any, result: Any) -> dict:
    return {"jsonrpc": "2.0", "id": id_, "result": result}


def _error(id_: Any, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": id_, "error": {"code": code, "message": message}}


def _tool_error(message: str) -> dict:
    return {"content": [{"type": "text", "text": message}], "isError": True}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="vilna-mcp-weather")
    p.add_argument(
        "--timeout",
        type=float,
        default=None,
        help="HTTPS timeout in seconds (default: 10)",
    )
    args = p.parse_args(argv)
    try:
        # A place name is turned into coordinates by the geocoder (the name is sent to
        # geocoding-api.open-meteo.com). On unless GLOXI_WEATHER_GEOCODE is set to off.
        options = {"timeout": args.timeout} if args.timeout is not None else {}
        raw = os.environ.get(FLAG_ENV)
        on = True if raw is None or not raw.strip() else geocode_enabled()
        geocoder = Geocoder(enabled=on, **system_location(), **options)
        client = Client(resolver=geocoder, **options)
    except WeatherError as e:
        print(f"vilna-mcp-weather: {e}", file=sys.stderr)
        return 2
    Server(client).serve(sys.stdin, sys.stdout)
    return 0


# Imported by tests that build a server around a fake transport.
def server_with(transport: Transport, **kwargs: Any) -> Server:
    return Server(Client(transport, **kwargs))
