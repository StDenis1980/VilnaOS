# SPDX-License-Identifier: GPL-3.0-or-later
"""Command line of Sandro-lite.

sandro serve                 run the gate on the socket
sandro journal verify        check the journal's hash chain
sandro journal show [-n N]   print the last records
sandro permissions list      list the permissions the user gave
sandro permissions revoke ID take one back
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import os
import socket
import sys
from collections import deque
from pathlib import Path

from sandro import PROTOCOL_VERSION, __version__
from sandro.config import ConfigError, load_config, socket_path
from sandro.confirm import DenyAll, Dialog, Terminal, default_confirmer
from sandro.gate import Gate
from sandro.grants import GrantStore
from sandro.keros_model import LlamaServerJudge, ModelCheck
from sandro.manifest import Manifest, ManifestError, ManifestRegistry
from sandro.mcp_client import McpError, McpStdioExecutor
from sandro.mitos import Journal, JournalError, read_records, verify
from sandro.programs import ProgramStore
from sandro.server import Server, SocketError
from sandro.tools import ToolRegistry


def _serve(args: argparse.Namespace) -> int:
    config = load_config()
    fd = args.confirm_fd
    choices = {"gui": Dialog, "terminal": lambda: Terminal(fd=fd), "deny": DenyAll}
    if args.confirm_command:
        confirmer = Dialog([args.confirm_command])
    elif args.confirm in choices:
        confirmer = choices[args.confirm]()
    else:
        confirmer = default_confirmer(fd)
    try:
        journal = Journal(config.journal_path)
    except JournalError as e:
        print(f"sandro: the journal is broken, refusing to start: {e}", file=sys.stderr)
        return 1
    grants = GrantStore(config.grants_path)
    if grants.load_error:
        print(f"sandro: ignoring unreadable permissions: {grants.load_error}", file=sys.stderr)
    manifests = ManifestRegistry.installed()
    tools = ToolRegistry()
    started: list[McpStdioExecutor] = []
    programs = ProgramStore(config.state_dir / "programs.json")
    for manifest in manifests:
        if not manifests.is_builtin(manifest.tool) and not programs.enabled(manifest.tool):
            print(f"sandro: {manifest.tool} is turned off in Gloxi; not started", file=sys.stderr)
            continue
        executor = start_tool(manifest, config)
        if executor is not None:
            tools.register(manifest.tool, executor)
            started.append(executor)
    model_check = None
    if config.keros_model:
        model_check = ModelCheck(LlamaServerJudge(config.keros_model), config.keros_budget)
    gate = Gate(config, manifests, tools, grants, journal, confirmer, model_check)
    path = socket_path()
    journal.append("start", {"server": f"sandro-lite/{__version__}", "socket": str(path)})
    server = Server(gate, path)
    print(f"sandro: listening on {path}", file=sys.stderr)
    try:
        asyncio.run(server.serve_forever())
    except KeyboardInterrupt:
        pass
    finally:
        path.unlink(missing_ok=True)
        for executor in started:
            executor.stop()
    return 0


def launch_command(manifest: Manifest, config) -> list[str] | None:
    """The command line that starts a tool, from its manifest's [launch] (ADR 0017).

    Sandro-lite runs only Python tools, with its own interpreter: a tool
    with no ``module``, or whose module is not installed, is not started.
    """
    launch = manifest.launch
    name = manifest.tool
    if launch is None:
        print(f"sandro: {name} has no [launch]; not started", file=sys.stderr)
        return None
    if launch.module is None or not _installed(launch.module):
        print(f"sandro: {launch.program} is not installed; no {name}", file=sys.stderr)
        return None
    command = [sys.executable, "-m", launch.module]
    if "backup_dir" in launch.args:
        command += ["--backup-dir", str(config.backup_dir)]
    if "roots" in launch.args:
        roots = [r for r in config.all_roots() if r.is_dir()]
        files = [f for f in config.read_files if f.is_file()]
        if not roots and not files:
            print(f"sandro: none of allowed_roots exists; no {name}", file=sys.stderr)
            return None
        for r in roots:
            command += ["--root", str(r)]
        for f in files:
            command += ["--read-file", str(f)]
    return command


def start_tool(manifest: Manifest, config) -> McpStdioExecutor | None:
    """Start one tool server, if its manifest says how and it is installed."""
    command = launch_command(manifest, config)
    if command is None:
        return None
    executor = McpStdioExecutor(command)
    try:
        executor.start()
    except McpError as e:
        print(f"sandro: {manifest.tool} failed to start: {e}", file=sys.stderr)
        executor.stop()
        return None
    return executor


def _installed(module: str) -> bool:
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


def _undo(args: argparse.Namespace) -> int:
    path = socket_path()
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.connect(str(path))
            f = s.makefile("rwb")
            answer = None
            for i, (method, params) in enumerate(
                [
                    ("sandro.hello", {"protocol": [PROTOCOL_VERSION], "client": "sandro-cli"}),
                    ("sandro.undo", {"action_id": args.action_id}),
                ],
                start=1,
            ):
                msg = {"jsonrpc": "2.0", "id": i, "method": method, "params": params}
                f.write(json.dumps(msg).encode() + b"\n")
                f.flush()
                answer = json.loads(f.readline())
                if "error" in answer:
                    print(f"sandro: {answer['error']['message']}", file=sys.stderr)
                    return 1
    except OSError as e:
        print(f"sandro: is `sandro serve` running? ({e})", file=sys.stderr)
        return 1
    result = answer["result"]
    print(f"{result['decision']}: {result['message']} (action {result['action_id']})")
    return 0 if result["code"] == "allowed" else 1


def _journal_verify(args: argparse.Namespace) -> int:
    path = load_config().journal_path
    result = verify(path)
    if result.ok:
        print(f"{path}: OK, {result.records} records")
        return 0
    print(f"{path}: BROKEN at line {result.line}: {result.problem}", file=sys.stderr)
    return 1


def _journal_show(args: argparse.Namespace) -> int:
    path = load_config().journal_path
    if not path.exists():
        return 0
    for _, rec in deque(read_records(path), maxlen=args.n):
        print(json.dumps(rec, ensure_ascii=False))
    return 0


def _permissions_list(args: argparse.Namespace) -> int:
    store = GrantStore(load_config().grants_path)
    if store.load_error:
        print(f"sandro: {store.load_error}", file=sys.stderr)
        return 1
    for g in store.all():
        roots = ", ".join(g.roots) or "-"
        print(f"{g.id}  {g.tool}.{g.operation}  {g.level}  {g.duration}  {roots}")
    return 0


def _permissions_revoke(args: argparse.Namespace) -> int:
    store = GrantStore(load_config().grants_path)
    if store.revoke(args.id):
        print(f"revoked {args.id}")
        return 0
    print(f"sandro: no permission {args.id}", file=sys.stderr)
    return 1


def _agents_call(action):
    """Run ``action(client)`` against the system service; print what went wrong."""
    from sandro.client import SandroClient, SandroError, SandroUnavailable

    # The person's agents live in the system service, not in Sandro-lite.
    path = None if os.environ.get("SANDRO_SOCKET") else Path("/run/sandro/sandro.sock")
    try:
        with SandroClient.connect(path, client_name="sandro-cli") as client:
            return action(client)
    except SandroUnavailable as e:
        print(f"sandro: is the system service running? ({e})", file=sys.stderr)
    except SandroError as e:
        print(f"sandro: {e}", file=sys.stderr)
    return None


def _agents_list(args: argparse.Namespace) -> int:
    state = _agents_call(lambda c: c.agents())
    if state is None:
        return 1
    print("agents: " + ("on" if state["enabled"] else "off"))
    for a in state["agents"]:
        where = "cloud" if a.get("cloud", True) else "local"
        once = "" if a.get("remember", True) else "  asks each time"
        print(f"{a.get('id')}  {a.get('name')}  {a.get('kind')}  {where}  {a.get('profile')}{once}")
    return 0


def _agents_enable(args: argparse.Namespace) -> int:
    on = args.agents_command == "enable"
    answer = _agents_call(lambda c: c.set_agents_enabled(on))
    if answer is None:
        return 1
    if answer.get("code") != "done":
        code = answer.get("code", "not changed")
        why = {
            "denied_user": "you said no",
            "denied_timeout": "no answer in time",
            "denied_error": "Sandro could not show its window "
            "(is it running? systemctl --user status sandro-agent)",
        }.get(code, code)
        print(f"sandro: not changed: {why}", file=sys.stderr)
        return 1
    print("agents: " + ("on" if on else "off"))
    return 0


def _agents_revoke(args: argparse.Namespace) -> int:
    answer = _agents_call(lambda c: c.revoke_agent(args.id))
    if answer is None:
        return 1
    if not answer.get("revoked"):
        print(f"sandro: no agent {args.id}", file=sys.stderr)
        return 1
    print(f"revoked {args.id}")
    return 0


def _agents_cloud(args: argparse.Namespace) -> int:
    cloud = args.where == "cloud"
    answer = _agents_call(lambda c: c.set_agent_cloud(args.id, cloud))
    if answer is None:
        return 1
    print(f"{args.id}: {args.where}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="sandro", description="Sandro-lite permission gate")
    p.add_argument("--version", action="version", version=f"sandro-lite {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="run the gate")
    serve.add_argument(
        "--confirm",
        choices=["auto", "gui", "terminal", "deny"],
        default="auto",
        help="how to ask the user (auto: a window if there is a desktop, else this "
        "terminal, else deny)",
    )
    serve.add_argument(
        "--confirm-fd",
        type=int,
        metavar="FD",
        help="an open terminal to ask on instead of this one's (Gloxi hands over its own "
        "when it starts Sandro-lite)",
    )
    serve.add_argument(
        "--confirm-command",
        metavar="PATH",
        help="a window program other than sandro.dialog: the question as JSON on its stdin, "
        "the answer as the last line of its stdout (for tests)",
    )
    serve.set_defaults(func=_serve)

    journal = sub.add_parser("journal", help="the action journal").add_subparsers(
        dest="journal_command", required=True
    )
    journal.add_parser("verify", help="check the hash chain").set_defaults(func=_journal_verify)
    show = journal.add_parser("show", help="print the last records")
    show.add_argument("-n", type=int, default=20)
    show.set_defaults(func=_journal_show)

    perms = sub.add_parser("permissions", help="permissions the user gave").add_subparsers(
        dest="permissions_command", required=True
    )
    perms.add_parser("list").set_defaults(func=_permissions_list)
    revoke = perms.add_parser("revoke")
    revoke.add_argument("id")
    revoke.set_defaults(func=_permissions_revoke)

    agents = sub.add_parser("agents", help="other AI agents that may ask Sandro (ADR 0038)")
    agents_sub = agents.add_subparsers(dest="agents_command", required=True)
    agents_sub.add_parser("list").set_defaults(func=_agents_list)
    agents_sub.add_parser("enable", help="let them in (Sandro asks you first)").set_defaults(
        func=_agents_enable
    )
    agents_sub.add_parser("disable", help="close the door").set_defaults(func=_agents_enable)
    agent_revoke = agents_sub.add_parser("revoke", help="forget one agent")
    agent_revoke.add_argument("id")
    agent_revoke.set_defaults(func=_agents_revoke)
    agent_where = agents_sub.add_parser("where", help="say whether an agent uses a cloud model")
    agent_where.add_argument("id")
    agent_where.add_argument("where", choices=["cloud", "local"])
    agent_where.set_defaults(func=_agents_cloud)

    undo = sub.add_parser("undo", help="undo a change by its action id")
    undo.add_argument("action_id")
    undo.set_defaults(func=_undo)

    bench = sub.add_parser("keros-bench", help="measure Keros rules and model on test texts")
    bench.add_argument("--corpus", type=Path, help="JSONL file (default: the built-in set)")
    bench.add_argument(
        "--set",
        dest="set_name",
        choices=["work", "holdout", "quoted"],
        default="work",
        help="built-in set: work (tuned on) or holdout (only measured)",
    )
    bench.add_argument(
        "--model",
        help='llama-server URL on this device, or "off" (default: keros_model from the config)',
    )
    bench.add_argument("--budget", type=float, default=60.0, help="seconds per text")
    bench.add_argument("--ids", help="comma-separated sample ids or prefixes (e.g. uk-,en-i01)")
    bench.add_argument("--show", action="store_true", help="print the answer for every text")
    bench.set_defaults(func=_keros_bench)
    return p


def _keros_bench(args: argparse.Namespace) -> int:
    from sandro import keros_bench
    from sandro.keros_model import require_loopback

    url = args.model if args.model is not None else load_config().keros_model
    model = None
    if url and url != "off":
        try:
            url = require_loopback(url)
        except ValueError as e:
            print(f"sandro: {e}", file=sys.stderr)
            return 1
        model = ModelCheck(LlamaServerJudge(url), args.budget)
    samples = keros_bench.load_corpus(args.corpus, args.set_name)
    if args.ids:
        wanted = [w.strip() for w in args.ids.split(",") if w.strip()]
        samples = [s for s in samples if any(s.id.startswith(w) for w in wanted)]
    rows = keros_bench.run(samples, model)
    if args.show:
        keros_bench.show(rows)
    keros_bench.report(rows)
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (ConfigError, ManifestError, SocketError) as e:
        print(f"sandro: {e}", file=sys.stderr)
        return 1
