# SPDX-License-Identifier: Apache-2.0
"""MCP server over stdio (newline-delimited JSON-RPC 2.0).

    vilna-mcp-reminders

Started by Sandro, never by Gloxi directly. It keeps the person's reminders in
one small file (``store.py``); ``vilna-reminders-notify`` shows them when they
are due. The server counts the moment itself: the model passes minutes from
now or a date and time, never a calendar calculation. It uses no network.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, TextIO

from vilna_mcp_reminders import __version__
from vilna_mcp_reminders.store import MAX_TEXT, REPEATS, ReminderError, Store, default_path

PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
MAX_MINUTES = 366 * 24 * 60

# fromisoformat() lets through a NUL and offset minutes of 60 and more.
_BAD_AT = re.compile(r"\x00|T.*[+-]\d\d:?[6-9]\d")

_READ = {"readOnlyHint": True, "openWorldHint": False}
_CHANGE = {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}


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
        "set",
        "Remind the person of something. Give `text` and either `in_minutes` "
        "(minutes from now) or `at` (the date and time in the person's own time, "
        "like 2026-12-09T18:00). For a reminder that rings again, add `repeat`: daily, "
        "weekdays, weekends, weekly, fortnightly, monthly or yearly; it rings first "
        "at the given time, and the later ones follow from it (weekly: the same "
        "weekday; monthly: the same day of the month). "
        "The answer says when it will ring.",
        {
            "text": {"type": "string", "maxLength": MAX_TEXT},
            "in_minutes": {"type": "integer", "minimum": 1, "maximum": MAX_MINUTES},
            "at": {"type": "string", "maxLength": 40},
            "repeat": {"type": "string", "maxLength": 20, "enum": sorted(REPEATS)},
        },
        ["text"],
        **_CHANGE,
    ),
    _tool(
        "list",
        "The reminders that are waiting, the nearest first.",
        {},
        [],
        **_READ,
    ),
    _tool(
        "cancel",
        "Cancel a waiting reminder by its id from list.",
        {"id": {"type": "string", "maxLength": 20}},
        ["id"],
        **_CHANGE,
    ),
    _tool(
        "skip",
        "Skip one occurrence of a repeating reminder; the series goes on and rings "
        "again at the next occurrence. Give `id` from list, and optionally `occurrence`: "
        "the day to skip, like 2026-12-11 (without it, the next ring that is waiting). "
        "To stop the whole series, use cancel.",
        {
            "id": {"type": "string", "maxLength": 20},
            "occurrence": {"type": "string", "maxLength": 40},
        },
        ["id"],
        **_CHANGE,
    ),
    _tool(
        "restore",
        "Undo a change: put the reminders back as they were before",
        {"values": {"type": "object"}},
        ["values"],
        **_CHANGE,
    ),
]
_SCHEMAS = {t["name"]: t["inputSchema"] for t in TOOLS}
_KINDS = {"string": str, "integer": int, "object": dict}


def check_arguments(name: str, args: Any) -> dict:
    schema = _SCHEMAS.get(name)
    if schema is None:
        raise ReminderError(f"unknown tool {name}")
    if not isinstance(args, dict):
        raise ReminderError("arguments must be an object")
    props = schema["properties"]
    extra = sorted(set(args) - set(props))
    if extra:
        raise ReminderError(f"unknown arguments: {extra}")
    missing = [k for k in schema["required"] if k not in args]
    if missing:
        raise ReminderError(f"missing arguments: {missing}")
    for key, value in args.items():
        kind = _KINDS[props[key]["type"]]
        if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
            raise ReminderError(f"{key} must be a {props[key]['type']}")
        if kind is int and not props[key]["minimum"] <= value <= props[key]["maximum"]:
            raise ReminderError(f"{key} is out of range")
        if kind is str and len(value) > props[key]["maxLength"]:
            raise ReminderError(f"{key} is too long")
    return args


def _local(now: datetime) -> str:
    return now.isoformat(timespec="minutes")


def _view(item: dict) -> dict:
    view = {"id": item["id"], "text": item["text"], "due": item["due"]}
    if "repeat" in item:
        view["repeat"] = item["repeat"]
    return view


class Reminders:
    def __init__(self, store: Store, clock: Callable[[], datetime] | None = None) -> None:
        self.store = store
        self.clock = clock or (lambda: datetime.now().astimezone())

    def set(
        self,
        text: str,
        in_minutes: int | None = None,
        at: str | None = None,
        repeat: str | None = None,
    ) -> dict:
        if (in_minutes is None) == (at is None):
            raise ReminderError("give either in_minutes or at, not both and not neither")
        now = self.clock()
        if in_minutes is not None:
            due = now + timedelta(minutes=in_minutes)
        else:
            try:
                if _BAD_AT.search(at):
                    raise ValueError
                due = datetime.fromisoformat(at)
            except ValueError:
                raise ReminderError("at must look like 2026-12-09T18:00") from None
            if due.tzinfo is None:
                due = due.astimezone()  # the person's own time
        item = self.store.add(text, due.replace(second=0, microsecond=0), now, repeat)
        return {
            **_view(item),
            "now": _local(now),
            "undo_arguments": {"values": {"remove": [item["id"]]}},
        }

    def list(self) -> dict:
        return {"now": _local(self.clock()), "reminders": [_view(i) for i in self.store.items()]}

    def cancel(self, id: str) -> dict:  # noqa: A002 - the argument name is the API
        item = self.store.remove(id)
        return {**_view(item), "undo_arguments": {"values": {"put": [item]}}}

    def skip(self, id: str, occurrence: str | None = None) -> dict:  # noqa: A002 - the API name
        before, after, day = self.store.skip_occurrence(id, occurrence, self.clock())
        answer: dict = {
            "id": before["id"],
            "text": before["text"],
            "skipped": day,
            "undo_arguments": {"values": {"put": [before]}},
        }
        if after is None:
            answer["next"] = None
        else:
            answer["next"] = after["due"]
            if "skip" in after:
                answer["skipped_occurrences"] = list(after["skip"])
        return answer

    def restore(self, values: dict) -> dict:
        unknown = sorted(set(values) - {"remove", "put"})
        if unknown:
            raise ReminderError(f"unknown values: {unknown}")
        removed, put = [], []
        for id_ in values.get("remove", []) if isinstance(values.get("remove"), list) else []:
            try:
                self.store.remove(id_)
                removed.append(id_)
            except ReminderError:
                pass  # already gone or already shown
        for item in values.get("put", []) if isinstance(values.get("put"), list) else []:
            self.store.put_back(item)
            put.append(item.get("id"))
        return {"removed": removed, "put_back": put}


class Server:
    def __init__(self, reminders: Reminders) -> None:
        self.reminders = reminders
        self._handlers: dict[str, Callable[..., dict]] = {
            "set": reminders.set,
            "list": reminders.list,
            "cancel": reminders.cancel,
            "skip": reminders.skip,
            "restore": reminders.restore,
        }

    def handle(self, msg: Any) -> dict | None:
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            return _error(None, -32600, "not a JSON-RPC 2.0 message")
        method, id_ = msg.get("method"), msg.get("id")
        if "id" not in msg:
            return None
        params = msg.get("params")
        if params is None:
            params = {}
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
                    "serverInfo": {"name": "vilna-mcp-reminders", "version": __version__},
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
        except ReminderError as e:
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
    p = argparse.ArgumentParser(prog="vilna-mcp-reminders")
    p.add_argument("--file", help="the reminders file (default: ~/.local/share/vilna/)")
    args = p.parse_args(argv)
    store = Store(Path(args.file) if args.file else default_path())
    Server(Reminders(store)).serve(sys.stdin, sys.stdout)
    return 0
