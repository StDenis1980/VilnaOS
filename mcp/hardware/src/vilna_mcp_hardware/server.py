# SPDX-License-Identifier: Apache-2.0
"""MCP server over stdio (newline-delimited JSON-RPC 2.0).

    vilna-mcp-hardware

Started by Sandro, never by Gloxi directly. It serves ``hardware_report`` and
``hardware_network`` from what the kernel says in /sys and /proc. It only reads
files and goes nowhere on the network.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, TextIO

from vilna_mcp_hardware import __version__, sysinfo

PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")

_READ = {"readOnlyHint": True, "openWorldHint": False}


class HardwareError(Exception):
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
        "hardware_report",
        "The hardware of this computer: model, processor, memory, graphics, NPU, "
        "network adapters and the kernel driver of each. No serial numbers, no "
        "addresses. Use it to answer what hardware or drivers the computer has.",
        {},
        [],
        **_READ,
    ),
    _tool(
        "hardware_network",
        "The network adapters of this computer: Wi-Fi or cable, connected or not, "
        "the speed of the link to the router and the signal of Wi-Fi, and the "
        "driver of each. It does not measure the speed of the internet.",
        {},
        [],
        **_READ,
    ),
    _tool(
        "hardware_health",
        "How the computer is doing: free space on the disks, free memory and swap, "
        "battery wear and charge, hours since the last start, and `attention`, the "
        "list of what is wrong (empty if nothing). Use it for 'why is it slow', "
        "'am I running out of space', 'is my battery ok'. It does not look at "
        "failed services (hardware_services) or waiting updates.",
        {},
        [],
        **_READ,
    ),
    _tool(
        "hardware_now",
        "How loaded the computer is right now: processor load measured over half a "
        "second, memory, which programs (by their short name) use the most processor "
        "and memory, and `attention`, what is wrong (empty if nothing). Use it for "
        "'what is slowing it down', 'what is using the processor or memory'. It "
        "does not see the graphics card or NPU load; it takes about half a second.",
        {},
        [],
        **_READ,
    ),
    _tool(
        "hardware_services",
        "Which services of the system and of the person's session have failed: "
        "their names only, never their messages. Use it for 'why does something "
        "not work', 'what is broken', 'is any service down'.",
        {},
        [],
        **_READ,
    ),
    _tool(
        "hardware_doctor",
        "One report of what is wrong with this computer, from vilna-doctor: failed "
        "services, how many errors each service wrote to the journal since the start "
        "(names and counts, never the messages), free space, memory and swap, uptime. "
        "Use it when asked to diagnose the computer or to prepare a bug report.",
        {},
        [],
        **_READ,
    ),
]
_SCHEMAS = {t["name"]: t["inputSchema"] for t in TOOLS}


def check_arguments(name: str, args: Any) -> dict:
    if name not in _SCHEMAS:
        raise HardwareError(f"unknown tool {name}")
    if not isinstance(args, dict):
        raise HardwareError("arguments must be an object")
    if args:
        raise HardwareError(f"unknown arguments: {sorted(args)}")
    return args


class Server:
    def __init__(self, root: Path = Path("/")) -> None:
        self.root = root
        self._handlers: dict[str, Callable[[], dict]] = {
            "hardware_report": lambda: sysinfo.hardware(self.root),
            "hardware_network": lambda: sysinfo.network(self.root),
            "hardware_health": lambda: sysinfo.health(self.root),
            "hardware_now": lambda: sysinfo.now(self.root),
            "hardware_services": sysinfo.services,
            "hardware_doctor": sysinfo.doctor,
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
                    "serverInfo": {"name": "vilna-mcp-hardware", "version": __version__},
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
        except HardwareError as e:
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
    p = argparse.ArgumentParser(prog="vilna-mcp-hardware")
    p.add_argument("--root", default="/", help="the folder that holds sys/ and proc/ (for tests)")
    args = p.parse_args(argv)
    Server(Path(args.root)).serve(sys.stdin, sys.stdout)
    return 0
