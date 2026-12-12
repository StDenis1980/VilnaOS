# SPDX-License-Identifier: Apache-2.0
"""MCP server over stdio (newline-delimited JSON-RPC 2.0).

    vilna-mcp-speedtest

Started by Sandro, never by Gloxi directly. It serves ``speedtest_run``, which
measures the speed of the internet against one configured LibreSpeed server.
Tests inject a fake transport so nothing goes on the network.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from typing import Any, TextIO

from vilna_mcp_speedtest import __version__
from vilna_mcp_speedtest.client import Client

PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")

_READ = {"readOnlyHint": True, "openWorldHint": True}


class SpeedtestError(Exception):
    """A request the server cannot answer; the text goes back to the caller."""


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
        "speedtest_run",
        "Measure the speed of the internet connection: ping, download and upload. "
        "It sends no personal data, only test bytes, to one fixed test server, and "
        "uses up to about 50 MB of traffic. Run it only when the person asks for the "
        "speed of the internet. Not the same as the link speed to the router: to tell "
        "whether a slow internet is the Wi-Fi or the provider, compare download_mbit_s "
        "with link_speed_mbit of hardware_network. The result has quality (slow, ok, "
        "fast) and minutes_per_100_mb for how long a download takes. If reason is dns, "
        "the name of the server could not be resolved: a DNS problem, not a dead network.",
        {},
        [],
        **_READ,
    ),
]
_SCHEMAS = {t["name"]: t["inputSchema"] for t in TOOLS}


def check_arguments(name: str, args: Any) -> dict:
    if name not in _SCHEMAS:
        raise SpeedtestError(f"unknown tool {name}")
    if not isinstance(args, dict):
        raise SpeedtestError("arguments must be an object")
    if args:
        raise SpeedtestError(f"unknown arguments: {sorted(args)}")
    return args


class Server:
    def __init__(self, client: Client | None = None) -> None:
        self.client = client or Client()
        self._handlers: dict[str, Callable[[], dict]] = {"speedtest_run": self.client.run}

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
                    "serverInfo": {"name": "vilna-mcp-speedtest", "version": __version__},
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
            check_arguments(name, args)
            out = self._handlers[name]()
        except SpeedtestError as e:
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
    p = argparse.ArgumentParser(prog="vilna-mcp-speedtest")
    p.add_argument("--server", default=None, help="https URL of a LibreSpeed server")
    args = p.parse_args(argv)
    Server(Client(args.server)).serve(sys.stdin, sys.stdout)
    return 0
