# SPDX-License-Identifier: Apache-2.0
"""MCP server over stdio (newline-delimited JSON-RPC 2.0).

    vilna-mcp-files --root ~/Documents [--root ...] [--read-file FILE ...] --backup-dir DIR

In Vilna it is started by Sandro, never by Gloxi directly: Sandro decides
whether a call may happen, this server only does it inside its roots.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, TextIO

from vilna_mcp_files import __version__
from vilna_mcp_files.files import DEFAULT_KEEP_DAYS, Files, FilesError

PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")

_PATH = {"type": "string", "description": "Absolute path"}
_TEXT = {"type": "string", "description": "Full new contents (UTF-8 text)"}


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
    _tool("list", "List a folder", {"path": _PATH}, ["path"], readOnlyHint=True),
    _tool(
        "search",
        "Find files whose name or text contains the query",
        {"path": _PATH, "query": {"type": "string"}},
        ["path", "query"],
        readOnlyHint=True,
    ),
    _tool(
        "tidy_plan",
        "Plan a tidy-up of a folder such as Downloads: which files go into which subfolder "
        "by kind, which are duplicates, which installers are old. Changes and deletes nothing.",
        {
            "path": _PATH,
            "old_days": {
                "type": "integer",
                "minimum": 0,
                "maximum": 3650,
                "description": "Installers older than this many days are listed",
            },
        },
        ["path"],
        readOnlyHint=True,
    ),
    _tool(
        "search_content",
        "Find the documents (text, Markdown, CSV, ODF, DOCX) that talk about the query, "
        "best match first, with a short excerpt; PDF files are not searched",
        {"path": _PATH, "query": {"type": "string"}},
        ["path", "query"],
        readOnlyHint=True,
    ),
    _tool(
        "read_document",
        "Read the text of a document (text, Markdown, CSV, ODF, DOCX)",
        {"path": _PATH},
        ["path"],
        readOnlyHint=True,
    ),
    _tool(
        "read", "Read a text file, PDF, DOCX or photo", {"path": _PATH}, ["path"], readOnlyHint=True
    ),
    _tool(
        "create",
        "Create a new text file",
        {"path": _PATH, "text": _TEXT},
        ["path", "text"],
        readOnlyHint=False,
        destructiveHint=False,
    ),
    _tool(
        "write",
        "Replace the contents of a text file (a backup is kept)",
        {"path": _PATH, "text": _TEXT},
        ["path", "text"],
        readOnlyHint=False,
        destructiveHint=False,
    ),
    _tool(
        "delete",
        "Delete a file (a backup is kept)",
        {"path": _PATH},
        ["path"],
        readOnlyHint=False,
        destructiveHint=True,
    ),
    _tool(
        "move",
        "Move files inside a folder: sources[i] to destinations[i]. Never overwrites, never "
        "deletes; all or nothing. Undo with restore (folder, backup_id).",
        {
            "folder": _PATH,
            "sources": {"type": "array", "items": _PATH, "minItems": 1, "maxItems": 400},
            "destinations": {"type": "array", "items": _PATH, "minItems": 1, "maxItems": 400},
        },
        ["folder", "sources", "destinations"],
        readOnlyHint=False,
        destructiveHint=False,
    ),
    _tool(
        "describe",
        "What a change to a file would do, before it is allowed: for Sandro's question",
        {
            "path": _PATH,
            "text": _TEXT,
            "folder": _PATH,
            "sources": {"type": "array", "items": _PATH, "minItems": 1, "maxItems": 400},
            "destinations": {"type": "array", "items": _PATH, "minItems": 1, "maxItems": 400},
            "backup_id": {"type": "string"},
            "change": {"type": "string", "description": "The operation about to be asked for"},
        },
        [],
        readOnlyHint=True,
    ),
    _tool(
        "restore",
        "Undo a change: put a file back as it was before",
        {"path": _PATH, "backup_id": {"type": "string"}},
        ["path", "backup_id"],
        readOnlyHint=False,
        destructiveHint=False,
    ),
    _tool(
        "restore_snapshot",
        "Undo a change from a Mitos snapshot of the home: put files back as they were",
        {
            "pre": {"type": "integer", "minimum": 1, "description": "Snapshot before the change"},
            "post": {"type": "integer", "minimum": 1, "description": "Snapshot right after it"},
            "paths": {"type": "array", "items": _PATH, "description": "Files the change touched"},
        },
        ["pre", "paths"],
        readOnlyHint=False,
        destructiveHint=False,
    ),
]
_KINDS = {"string": "a string", "integer": "an integer", "array": "a list of strings"}
_SCHEMAS = {t["name"]: t["inputSchema"] for t in TOOLS}


def _limit_problem(key: str, value: Any, prop: dict) -> str | None:
    """What the limits the schema declares (minimum, maxLength, maxItems...) say about a
    value: the schema promised them to the model, so they hold here too."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if value != value:  # NaN passes every comparison
            return f"'{key}' must be a number"
        if "minimum" in prop and value < prop["minimum"]:
            return f"'{key}' must be at least {prop['minimum']}"
        if "maximum" in prop and value > prop["maximum"]:
            return f"'{key}' must be at most {prop['maximum']}"
    elif isinstance(value, str):
        if len(value) > prop.get("maxLength", len(value)):
            return f"'{key}' must be at most {prop['maxLength']} characters"
        if len(value) < prop.get("minLength", 0):
            return f"'{key}' must be at least {prop['minLength']} characters"
    elif isinstance(value, list):
        if len(value) > prop.get("maxItems", len(value)):
            return f"'{key}' must have at most {prop['maxItems']} items"
        if len(value) < prop.get("minItems", 0):
            return f"'{key}' must have at least {prop['minItems']} items"
    return None


def check_arguments(name: str, args: Any) -> dict:
    schema = _SCHEMAS[name]
    if not isinstance(args, dict):
        raise FilesError("arguments must be an object")
    unknown = set(args) - set(schema["properties"])
    if unknown:
        raise FilesError(f"unknown arguments: {sorted(unknown)}")
    missing = [k for k in schema["required"] if k not in args]
    if missing:
        raise FilesError(f"missing arguments: {missing}")
    for k, v in args.items():
        kind = schema["properties"][k].get("type", "string")
        if kind == "integer":
            ok = isinstance(v, int) and not isinstance(v, bool)
        elif kind == "array":
            ok = isinstance(v, list) and all(isinstance(i, str) for i in v)
        else:
            ok = isinstance(v, str)
        if not ok:
            raise FilesError(f"'{k}' must be {_KINDS[kind]}")
        problem = _limit_problem(k, v, schema["properties"][k])
        if problem:
            raise FilesError(problem)
    return args


class Server:
    def __init__(self, files: Files) -> None:
        self.files = files
        self._handlers: dict[str, Callable[..., dict]] = {
            "list": files.list,
            "search": files.search,
            "search_content": files.search_content,
            "read": files.read,
            "read_document": files.read_document,
            "describe": files.describe,
            "tidy_plan": files.tidy_plan,
            "move": files.move,
            "create": files.create,
            "write": files.write,
            "delete": files.delete,
            "restore": files.restore,
            "restore_snapshot": files.restore_snapshot,
        }

    def handle(self, msg: Any) -> dict | None:
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            return _error(None, -32600, "not a JSON-RPC 2.0 message")
        method, id_ = msg.get("method"), msg.get("id")
        if "id" not in msg:
            return None  # notifications (e.g. notifications/initialized)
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
                    "serverInfo": {"name": "vilna-mcp-files", "version": __version__},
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
        except FilesError as e:
            return _tool_error(str(e))
        except OSError as e:
            return _tool_error(f"{type(e).__name__}: {e.strerror or e}")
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
    """One JSON line that every reader splits the same way and every encoder can write.

    U+0085, U+2028 and U+2029 are line breaks to ``str.splitlines``; a lone surrogate
    (a name that is not UTF-8) cannot be written as UTF-8.
    """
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
    # @FILE: arguments from a file, one per line (how the system Sandro passes
    # the allowed folders, sandro/systemd/vilna-mcp-files@.service).
    p = argparse.ArgumentParser(prog="vilna-mcp-files", fromfile_prefix_chars="@")
    p.add_argument("--root", action="append", default=[], help="allowed folder (repeatable)")
    p.add_argument(
        "--read-file",
        action="append",
        default=[],
        help="a single file outside the folders that may only be read (repeatable)",
    )
    p.add_argument("--backup-dir", required=True, help="where backups for undo are kept")
    p.add_argument(
        "--keep-days",
        type=float,
        default=DEFAULT_KEEP_DAYS,
        help=f"how long backups are kept (default {DEFAULT_KEEP_DAYS}, as OneDrive)",
    )
    args = p.parse_args(argv)
    if args.keep_days <= 0:
        p.error("--keep-days must be positive")
    try:
        files = Files(
            [Path(r).expanduser() for r in args.root],
            Path(args.backup_dir),
            keep_days=args.keep_days,
            read_files=[Path(f).expanduser() for f in args.read_file],
        )
    except FilesError as e:
        print(f"vilna-mcp-files: {e}", file=sys.stderr)
        return 2
    Server(files).serve(sys.stdin, sys.stdout)
    return 0
