# SPDX-License-Identifier: Apache-2.0
"""MCP server over stdio (newline-delimited JSON-RPC 2.0).

    vilna-mcp-websearch

Started by Sandro, never by Gloxi directly. It serves ``web_search`` from
Brave Search with the person's own key, or from a configured SearXNG JSON
API. Tests inject a fake transport so nothing goes on the network. No key
and no URL ship with it (not configured).
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from typing import Any, TextIO

from vilna_mcp_websearch import __version__
from vilna_mcp_websearch.client import (
    MAX_LANG,
    MAX_LIMIT,
    MAX_QUERY,
    MIN_LIMIT,
    Client,
    Transport,
    WebSearchError,
)

PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")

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
        "web_search",
        "Search the web through the configured search service. "
        "Returns title, url, a short snippet and the engine for each hit, "
        "at most 8. If search is not configured, or cannot "
        "be read, the result says so; hits are never invented.",
        {
            "query": {
                "type": "string",
                "maxLength": MAX_QUERY,
                "description": "The search query",
            },
            "lang": {
                "type": "string",
                "maxLength": MAX_LANG,
                "description": "Language tag for the search, for example uk or ca@valencia",
            },
            "limit": {
                "type": "integer",
                "minimum": MIN_LIMIT,
                "maximum": MAX_LIMIT,
                "description": "How many hits, 1 to 8 (8 if left out)",
            },
            "confirmed": {
                "type": "boolean",
                "description": "Set by the app after the person has seen the query and "
                "said yes. Never set by a model.",
            },
        },
        ["query"],
        **_READ,
    ),
]
_SCHEMAS = {t["name"]: t["inputSchema"] for t in TOOLS}
_TYPES: dict[str, Callable[[Any], bool]] = {
    "string": lambda v: isinstance(v, str),
    "boolean": lambda v: isinstance(v, bool),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, int | float) and not isinstance(v, bool),
}


def check_arguments(name: str, args: Any) -> dict:
    schema = _SCHEMAS[name]
    if not isinstance(args, dict):
        raise WebSearchError("arguments must be an object")
    unknown = set(args) - set(schema["properties"])
    if unknown:
        raise WebSearchError(f"unknown arguments: {sorted(unknown)}")
    missing = [k for k in schema["required"] if k not in args]
    if missing:
        raise WebSearchError(f"missing arguments: {missing}")
    for k, v in args.items():
        prop = schema["properties"][k]
        if not _TYPES[prop["type"]](v):
            raise WebSearchError(f"'{k}' must be a {prop['type']}")
        if "enum" in prop and v not in prop["enum"]:
            raise WebSearchError(f"'{k}' must be one of {prop['enum']}")
        if "maxLength" in prop and isinstance(v, str) and len(v) > prop["maxLength"]:
            raise WebSearchError(f"'{k}' must be at most {prop['maxLength']} characters")
        if "minimum" in prop and isinstance(v, int | float) and v < prop["minimum"]:
            raise WebSearchError(f"'{k}' must be at least {prop['minimum']}")
        if "maximum" in prop and isinstance(v, int | float) and v > prop["maximum"]:
            raise WebSearchError(f"'{k}' must be at most {prop['maximum']}")
    return args


class Server:
    def __init__(self, client: Client) -> None:
        self.client = client
        self._handlers: dict[str, Callable[..., dict]] = {
            "web_search": client.web_search,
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
                    "serverInfo": {"name": "vilna-mcp-websearch", "version": __version__},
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
        except WebSearchError as e:
            return _tool_error(str(e))
        except Exception as e:  # report, keep serving
            return _tool_error(f"{type(e).__name__}: the search failed")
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


BAD_URL = "the search instance URL must be https with a host"


class _Misconfigured:
    """Stands in for the client when a setting is bad: every search says so."""

    def __init__(self, message: str) -> None:
        self.message = message

    def web_search(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return {
            "available": False,
            "reason": "bad_configuration",
            "message": f"Web search is not set up correctly: {self.message}.",
        }


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="vilna-mcp-websearch")
    p.add_argument(
        "--url",
        default=None,
        help="HTTPS URL of the SearXNG instance (default: VILNA_SEARXNG_URL, else empty)",
    )
    p.add_argument(
        "--provider",
        choices=("brave", "searxng"),
        default=None,
        help="search service (default: VILNA_SEARCH_PROVIDER, else searxng with a URL, else brave)",
    )
    p.add_argument(
        "--timeout",
        type=float,
        default=None,
        help="HTTPS timeout in seconds (default: 10)",
    )
    args = p.parse_args(argv)
    kwargs: dict[str, Any] = {}
    if args.url is not None:
        kwargs["base_url"] = args.url
    if args.provider is not None:
        kwargs["provider"] = args.provider
    if args.timeout is not None:
        kwargs["timeout"] = args.timeout
    try:
        client: Client | _Misconfigured = Client(**kwargs)
    except (WebSearchError, ValueError) as e:
        # A bad setting must not stop the service: keep serving and say what is wrong.
        # Only our own fixed messages are shown; a ValueError from parsing the
        # address could repeat the address itself.
        message = str(e) if isinstance(e, WebSearchError) else BAD_URL
        print(f"vilna-mcp-websearch: {message}; web search is off", file=sys.stderr)
        client = _Misconfigured(message)
    Server(client).serve(sys.stdin, sys.stdout)
    return 0


# Imported by tests that build a server around a fake transport.
def server_with(transport: Transport, **kwargs: Any) -> Server:
    return Server(Client(transport, **kwargs))
