# SPDX-License-Identifier: Apache-2.0
"""MCP server over stdio (newline-delimited JSON-RPC 2.0).

    vilna-mcp-news

Started by Sandro, never by Gloxi directly. It serves ``news_sources`` and
``news_headlines`` from a catalog of RSS/Atom feeds. Tests inject a fake
transport so nothing goes on the network.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from typing import Any, TextIO

from vilna_mcp_news import __version__
from vilna_mcp_news.client import (
    MAX_LIMIT,
    MIN_LIMIT,
    Client,
    NewsError,
    Transport,
)

PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")

_READ = {"readOnlyHint": True, "openWorldHint": True}
# The catalogue ships with the program: listing it goes nowhere (#1197).
_LOCAL = {"readOnlyHint": True, "openWorldHint": False}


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
        "news_sources",
        "List news sources from the catalog, optionally filtered by language "
        "and country. Returns id, name, language and country. Feed addresses "
        "are not returned.",
        {
            "language": {
                "type": "string",
                "maxLength": 32,
                "description": "Language code, for example uk or ca@valencia",
            },
            "country": {
                "type": "string",
                "maxLength": 8,
                "description": "Country code, for example ES or UA",
            },
        },
        [],
        **_LOCAL,
    ),
    _tool(
        "news_headlines",
        "Latest headlines from catalog sources the person chose. Give their "
        "source ids. Returns title, source, time in the person's time zone, "
        "and link. Article bodies are not returned. At most 20 headlines.",
        {
            "source_ids": {
                "type": "array",
                "items": {"type": "string", "maxLength": 80},
                "minItems": 1,
                "maxItems": 20,
                "description": "Catalog ids of the sources to read",
            },
            "limit": {
                "type": "integer",
                "minimum": MIN_LIMIT,
                "maximum": MAX_LIMIT,
                "description": "How many headlines, 1 to 20 (20 if left out)",
            },
            "since": {
                "type": "string",
                "maxLength": 80,
                "description": "Only headlines at or after this ISO 8601 date and time",
            },
            "timezone": {
                "type": "string",
                "maxLength": 64,
                "description": "IANA time zone for the times (UTC if left out)",
            },
        },
        ["source_ids"],
        **_READ,
    ),
]
_SCHEMAS = {t["name"]: t["inputSchema"] for t in TOOLS}
_TYPES: dict[str, Callable[[Any], bool]] = {
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, int | float) and not isinstance(v, bool),
    "array": lambda v: isinstance(v, list),
}


def check_arguments(name: str, args: Any) -> dict:
    schema = _SCHEMAS[name]
    if not isinstance(args, dict):
        raise NewsError("arguments must be an object")
    unknown = set(args) - set(schema["properties"])
    if unknown:
        raise NewsError(f"unknown arguments: {sorted(unknown)}")
    missing = [k for k in schema["required"] if k not in args]
    if missing:
        raise NewsError(f"missing arguments: {missing}")
    for k, v in args.items():
        prop = schema["properties"][k]
        if not _TYPES[prop["type"]](v):
            raise NewsError(f"'{k}' must be a {prop['type']}")
        if "enum" in prop and v not in prop["enum"]:
            raise NewsError(f"'{k}' must be one of {prop['enum']}")
        if "maxLength" in prop and isinstance(v, str) and len(v) > prop["maxLength"]:
            raise NewsError(f"'{k}' must be at most {prop['maxLength']} characters")
        if "minimum" in prop and isinstance(v, int | float) and v < prop["minimum"]:
            raise NewsError(f"'{k}' must be at least {prop['minimum']}")
        if "maximum" in prop and isinstance(v, int | float) and v > prop["maximum"]:
            raise NewsError(f"'{k}' must be at most {prop['maximum']}")
        if prop["type"] == "array":
            if "minItems" in prop and len(v) < prop["minItems"]:
                raise NewsError(f"'{k}' must have at least {prop['minItems']} items")
            if "maxItems" in prop and len(v) > prop["maxItems"]:
                raise NewsError(f"'{k}' must have at most {prop['maxItems']} items")
            item = prop.get("items") or {}
            if item.get("type") == "string":
                if any(not isinstance(x, str) for x in v):
                    raise NewsError(f"'{k}' must be a list of strings")
                max_len = item.get("maxLength")
                if max_len is not None and any(len(x) > max_len for x in v):
                    raise NewsError(f"items of '{k}' must be at most {max_len} characters")
    return args


class Server:
    def __init__(self, client: Client) -> None:
        self.client = client
        self._handlers: dict[str, Callable[..., dict]] = {
            "news_sources": client.news_sources,
            "news_headlines": client.news_headlines,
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
                    "serverInfo": {"name": "vilna-mcp-news", "version": __version__},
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
        except NewsError as e:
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
    p = argparse.ArgumentParser(prog="vilna-mcp-news")
    p.add_argument(
        "--timeout",
        type=float,
        default=None,
        help="HTTPS timeout in seconds (default: 10)",
    )
    args = p.parse_args(argv)
    try:
        client = Client(timeout=args.timeout) if args.timeout is not None else Client()
    except NewsError as e:
        print(f"vilna-mcp-news: {e}", file=sys.stderr)
        return 2
    Server(client).serve(sys.stdin, sys.stdout)
    return 0


# Imported by tests that build a server around a fake transport.
def server_with(transport: Transport, **kwargs: Any) -> Server:
    return Server(Client(transport, **kwargs))
