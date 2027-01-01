# SPDX-License-Identifier: Apache-2.0
"""MCP server over stdio (newline-delimited JSON-RPC 2.0).

    vilna-mcp-reference

Started by Sandro, never by Gloxi directly. It serves ``reference_search``
from the files the person downloaded with ``vilna-reference``. It never uses
the internet and never writes.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, TextIO

from vilna_mcp_reference import __version__
from vilna_mcp_reference.client import (
    MAX_LANG,
    MAX_LIMIT,
    MAX_QUERY,
    MIN_LIMIT,
    Client,
    ReferenceError_,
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
        "reference_search",
        "Look up facts, people, places and word meanings in the Wikipedia and Wiktionary "
        "downloaded to this computer. Call it for such a question instead of answering from "
        "memory. Works without the internet. Returns article titles, their text, the licence "
        "and the month of the snapshot; the articles may be out of date. If nothing is "
        "downloaded, the result says so; articles are never invented.",
        {
            "query": {
                "type": "string",
                "maxLength": MAX_QUERY,
                "description": "The name of the thing as a title, in the dictionary form and "
                "language of the question, e.g. Леся Українка, photosynthesis",
            },
            "lang": {
                "type": "string",
                "maxLength": MAX_LANG,
                "description": "Language of the article, for example uk or es",
            },
            "limit": {
                "type": "integer",
                "minimum": MIN_LIMIT,
                "maximum": MAX_LIMIT,
                "description": "How many articles, 1 to 4 (2 if left out)",
            },
            "more": {
                "type": "boolean",
                "description": "True when the person asks for more about the subject just "
                "searched: gives the next part of the article",
            },
        },
        ["query"],
        readOnlyHint=True,
        openWorldHint=False,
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
        raise ReferenceError_("arguments must be an object")
    unknown = set(args) - set(schema["properties"])
    if unknown:
        raise ReferenceError_(f"unknown arguments: {sorted(unknown)}")
    missing = [k for k in schema["required"] if k not in args]
    if missing:
        raise ReferenceError_(f"missing arguments: {missing}")
    for k, v in args.items():
        prop = schema["properties"][k]
        if not _TYPES[prop["type"]](v):
            raise ReferenceError_(f"'{k}' must be a {prop['type']}")
        if "enum" in prop and v not in prop["enum"]:
            raise ReferenceError_(f"'{k}' must be one of {prop['enum']}")
        if "maxLength" in prop and isinstance(v, str) and len(v) > prop["maxLength"]:
            raise ReferenceError_(f"'{k}' must be at most {prop['maxLength']} characters")
        if "minimum" in prop and isinstance(v, int | float) and v < prop["minimum"]:
            raise ReferenceError_(f"'{k}' must be at least {prop['minimum']}")
        if "maximum" in prop and isinstance(v, int | float) and v > prop["maximum"]:
            raise ReferenceError_(f"'{k}' must be at most {prop['maximum']}")
    return args


class Server:
    def __init__(self, client: Client) -> None:
        self.client = client
        self._handlers: dict[str, Callable[..., dict]] = {
            "reference_search": client.reference_search,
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
                    "serverInfo": {"name": "vilna-mcp-reference", "version": __version__},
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
        except ReferenceError_ as e:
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
    p = argparse.ArgumentParser(prog="vilna-mcp-reference")
    p.add_argument("--dir", type=Path, default=None, help="folder with the .zim files")
    args = p.parse_args(argv)
    client = Client(args.dir)
    try:
        Server(client).serve(sys.stdin, sys.stdout)
    finally:
        client.close()
    return 0
