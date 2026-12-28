# SPDX-License-Identifier: Apache-2.0
"""MCP server over stdio (newline-delimited JSON-RPC 2.0).

    vilna-mcp-rates

Started by Sandro, never by Gloxi directly. One read-only tool,
``exchange_rate``. The requests it makes carry no amount and no currency.
"""

from __future__ import annotations

import json
import sys
from typing import Any, TextIO

from vilna_mcp_rates import __version__
from vilna_mcp_rates.client import Client, RatesError, cache_dir

PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")

_CODE = {"type": "string", "maxLength": 3, "description": "ISO 4217 code, for example USD"}

TOOLS = [
    {
        "name": "exchange_rate",
        "description": "Convert a sum at the official reference rate (European Central Bank; "
        "National Bank of Ukraine for hryvnia). Returns the result, the rate, its date "
        "and the source.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "amount": {
                    "type": "string",
                    "maxLength": 24,
                    "description": "Plain number with a dot, for example 1250.50",
                },
                "from_currency": _CODE,
                "to_currency": _CODE,
            },
            "required": ["amount", "from_currency", "to_currency"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": True},
    }
]


class Server:
    def __init__(self, client: Client) -> None:
        self.client = client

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
                    "serverInfo": {"name": "vilna-mcp-rates", "version": __version__},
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
        if name != "exchange_rate":
            return _tool_error(f"unknown tool {name}")
        if not isinstance(args, dict) or set(args) != {"amount", "from_currency", "to_currency"}:
            return _tool_error("give amount, from_currency and to_currency")
        try:
            out = self.client.exchange_rate(**args)
        except RatesError as e:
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


def main() -> int:
    Server(Client(cache=cache_dir())).serve(sys.stdin, sys.stdout)
    return 0
