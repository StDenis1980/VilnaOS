#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Print the MCP client configuration that starts vilna-agent-bridge (ADR 0038).

"Vilna Agent Access": an outside AI agent starts vilna-agent-bridge as a local stdio MCP
server; the bridge talks to Sandro, and Sandro decides who the agent is and what it may
do. This tool prints, for one client, the snippet to put into its configuration file, so
nobody has to write the JSON, YAML or TOML by hand:

    claude-desktop  JSON, claude_desktop_config.json
    cursor          JSON, mcp.json
    goose           YAML, config.yaml
    codex           TOML, config.toml
    universal       JSON with command, args and env, for any other stdio client
    check           a shell command that asks the bridge for tools/list over stdio

The snippet goes to stdout and is valid on its own; where to put it, the source of the
format and what is not confirmed go to stderr. The formats come from the public
documentation of each client (CLIENTS below: the URL and the date it was read).

No token, key or password is ever written: Sandro, not the client, decides who the agent
is (from /proc of the bridge), so the configuration has nothing secret in it. env is
always empty. The path of the bridge is escaped for each format (spaces, quotes,
backslashes, non-ASCII); a path with control characters or "..", or a relative one, is
refused.

Nothing is run and nothing is written: the tool only prints.

Run: python3 tools/agent_client_config.py CLIENT --bridge /path/to/vilna-agent-bridge
                                         [--socket PATH] [--name NAME]
Exit code: 0 printed, 2 wrong call (unknown client, bad path or name).
"""

from __future__ import annotations

import argparse
import gettext
import json
import os
import re
import shlex
import sys
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass

DEFAULT_NAME = "vilna"
TITLE = "Vilna Agent Access"
NAME = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
MAX_PATH = 4096
CHECKED = "2026-12-15"
# MCP version for the check command: the newest one the bridge lists (mcp/agent-bridge).
MCP_VERSION = "2025-06-18"
GOOSE_TIMEOUT = 300  # the value of the example in the goose documentation


def _(text: str) -> str:
    return gettext.dgettext("vilna-agent-tools", text)


@dataclass(frozen=True)
class Client:
    key: str
    title: str
    syntax: str  # json, yaml, toml, sh
    where: str  # the file (or how) the snippet goes
    source: str  # the public documentation the format was taken from
    unconfirmed: str  # what was not confirmed


CLIENTS = {
    "claude-desktop": Client(
        "claude-desktop",
        "Claude Desktop",
        "json",
        "Linux: ~/.config/Claude/claude_desktop_config.json (Settings > Developer > Edit Config); "
        "merge the server into its mcpServers object",
        "https://modelcontextprotocol.io/docs/develop/connect-local-servers",
        "not confirmed: running vilna-agent-bridge from Claude Desktop on Vilna",
    ),
    "cursor": Client(
        "cursor",
        "Cursor",
        "json",
        "~/.cursor/mcp.json (every project) or .cursor/mcp.json (one project); "
        "merge the server into its mcpServers object",
        "https://cursor.com/docs/context/mcp",
        "not confirmed: running vilna-agent-bridge from Cursor on Vilna",
    ),
    "goose": Client(
        "goose",
        "Goose",
        "yaml",
        "~/.config/goose/config.yaml; put the vilna entry under the existing extensions key",
        "https://goose-docs.ai/docs/getting-started/using-extensions",
        "not confirmed: running vilna-agent-bridge from Goose on Vilna",
    ),
    "codex": Client(
        "codex",
        "Codex",
        "toml",
        "~/.codex/config.toml (or .codex/config.toml of a project)",
        "https://developers.openai.com/codex/mcp",
        "not confirmed: running vilna-agent-bridge from Codex on Vilna",
    ),
    "universal": Client(
        "universal",
        "any stdio MCP client",
        "json",
        "translate the fields into the client's own format: transport stdio, command, args, env",
        "https://modelcontextprotocol.io/specification/2025-06-18/basic/transports",
        "the field names of a client not listed here",
    ),
    "check": Client(
        "check",
        "check",
        "sh",
        "run it in a terminal; Sandro asks about the terminal program: answer No (see the guide)",
        "https://modelcontextprotocol.io/specification/2025-06-18/basic/lifecycle",
        "the exact answer of the bridge while the switch is off",
    ),
}


class Refused(ValueError):
    """A path or a name this tool does not put into a configuration."""


def check_path(path: str, what: str) -> str:
    if not path:
        raise Refused(_("{what}: empty").format(what=what))
    if len(path) > MAX_PATH:
        raise Refused(_("{what}: too long").format(what=what))
    for ch in path:
        if unicodedata.category(ch) in ("Cc", "Cf", "Co", "Cs", "Zl", "Zp"):
            raise Refused(_("{what}: control or invisible characters").format(what=what))
    if not path.startswith("/"):
        raise Refused(_("{what}: must be an absolute path").format(what=what))
    if ".." in path.split("/"):
        raise Refused(_("{what}: must not contain ..").format(what=what))
    return path


def bridge_args(socket: str | None) -> list[str]:
    return ["--socket", socket] if socket else []


# --- the formats --------------------------------------------------------------------------------


def as_json(name: str, bridge: str, args: list[str], cursor: bool) -> str:
    server: dict[str, object] = {"command": bridge, "args": args, "env": {}}
    if cursor:  # the Cursor documentation lists type as required for stdio servers
        server = {"type": "stdio", **server}
    return json.dumps({"mcpServers": {name: server}}, ensure_ascii=False, indent=2) + "\n"


def as_universal(name: str, bridge: str, args: list[str]) -> str:
    data = {"name": name, "title": TITLE, "transport": "stdio", "command": bridge}
    data.update({"args": args, "env": {}})
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def quoted(text: str) -> str:
    """A double-quoted string that YAML (double-quoted scalar) and TOML read the same way.

    Quotes and backslashes are escaped; everything outside printable ASCII becomes \\uXXXX,
    or \\UXXXXXXXX above U+FFFF (both formats know both escapes; JSON-style surrogate
    pairs would be invalid in TOML).
    """
    out = []
    for ch in text:
        code = ord(ch)
        if ch in '"\\':
            out.append("\\" + ch)
        elif 0x20 <= code < 0x7F:
            out.append(ch)
        elif code <= 0xFFFF:
            out.append(f"\\u{code:04X}")
        else:
            out.append(f"\\U{code:08X}")
    return '"' + "".join(out) + '"'


def as_goose(name: str, bridge: str, args: list[str]) -> str:
    lines = [
        f"# {TITLE} (ADR 0038). Format: {CLIENTS['goose'].source} (read {CHECKED})",
        "extensions:",
        f"  {name}:",
        f"    name: {quoted(TITLE)}",
        '    type: "stdio"',
        f"    cmd: {quoted(bridge)}",
        "    args: [" + ", ".join(quoted(a) for a in args) + "]",
        "    enabled: true",
        "    envs: {}",
        f"    timeout: {GOOSE_TIMEOUT}",
    ]
    return "\n".join(lines) + "\n"


def as_codex(name: str, bridge: str, args: list[str]) -> str:
    lines = [
        f"# {TITLE} (ADR 0038). Format: {CLIENTS['codex'].source} (read {CHECKED})",
        f"[mcp_servers.{name}]",
        f"command = {quoted(bridge)}",
        "args = [" + ", ".join(quoted(a) for a in args) + "]",
        "",
        f"[mcp_servers.{name}.env]",
    ]
    return "\n".join(lines) + "\n"


def check_messages() -> list[str]:
    init = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": MCP_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "vilna-check", "version": "1"},
        },
    }
    ready = {"jsonrpc": "2.0", "method": "notifications/initialized"}
    listing = {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
    return [json.dumps(m, separators=(",", ":")) for m in (init, ready, listing)]


def as_check(bridge: str, args: list[str]) -> str:
    command = " ".join(shlex.quote(p) for p in [bridge, *args])
    lines = [
        f"# {TITLE}: does the bridge start, and does Sandro answer tools/list?",
        f"{shlex.quote(bridge)} --version",
        "printf '%s\\n' " + " ".join(shlex.quote(m) for m in check_messages()) + f" | {command}",
    ]
    return "\n".join(lines) + "\n"


def render(client: str, name: str, bridge: str, socket: str | None = None) -> str:
    args = bridge_args(socket)
    if client in ("claude-desktop", "cursor"):
        return as_json(name, bridge, args, cursor=client == "cursor")
    if client == "goose":
        return as_goose(name, bridge, args)
    if client == "codex":
        return as_codex(name, bridge, args)
    if client == "universal":
        return as_universal(name, bridge, args)
    if client == "check":
        return as_check(bridge, args)
    raise Refused(_("unknown client"))


def notes(client: str, bridge: str) -> list[str]:
    c = CLIENTS[client]
    out = [
        _("Where") + f": {c.where}",
        _("Format from") + f": {c.source} (" + _("read") + f" {CHECKED})",
        c.unconfirmed,
        _("The person turns agent access on in Sandro and answers Sandro's pairing window; "
          "the profile is the observer (reading only)."),
    ]  # fmt: skip
    if not os.path.isfile(bridge) or not os.access(bridge, os.X_OK):
        out.append(_("not confirmed: no executable file at the given path on this computer"))
    if bridge.startswith("/home/"):
        out.append(_("the path is in a home folder: it may show your user name if you share it"))
    return out


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        print(f"{self.prog}: {message}", file=sys.stderr)
        raise SystemExit(2)


def main(argv: Sequence[str] | None = None) -> int:
    parser = _Parser(prog="agent_client_config.py", description=_("MCP client configuration"))
    parser.add_argument("client", choices=sorted(CLIENTS))
    parser.add_argument("--bridge", required=True, help=_("absolute path of vilna-agent-bridge"))
    parser.add_argument("--socket", default=None, help=_("a socket other than the default"))
    parser.add_argument("--name", default=DEFAULT_NAME, help=_("the server name in the client"))
    try:
        args = parser.parse_args(sys.argv[1:] if argv is None else list(argv))
    except SystemExit as stop:
        return int(stop.code or 0)
    try:
        if not NAME.match(args.name):
            raise Refused(_("--name: lower-case letters, digits and dashes, up to 32"))
        bridge = check_path(args.bridge, "--bridge")
        socket = check_path(args.socket, "--socket") if args.socket is not None else None
        text = render(args.client, args.name, bridge, socket)
    except Refused as err:
        print(f"agent_client_config.py: {err}", file=sys.stderr)
        return 2
    sys.stdout.write(text)
    for line in notes(args.client, bridge):
        print(line, file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
