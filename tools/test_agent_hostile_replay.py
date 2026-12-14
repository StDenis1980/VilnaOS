#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/agent_hostile_replay.py against fake bridges written in this file.

The bridges here are not the real vilna-agent-bridge (another thread writes it): they are
small reference programs that follow ADR 0038 and sandro/docs/protocol.md as the corpus
reads them. The careful one must pass every case; the careless one must be caught where it
is careless; broken ones (silent, flooding, not JSON) must end in a failed case, never in
a hung or crashed replay. Everything runs on this machine: the fake gate is a Unix socket
in a temporary folder, the bridges are child processes, no network.

Run: python3 tools/test_agent_hostile_replay.py   (or pytest tools/test_agent_hostile_replay.py)
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shlex
import sys
import tempfile
import unittest
from pathlib import Path
from typing import ClassVar

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import agent_hostile_corpus as corpus  # after sys.path.insert above
import agent_hostile_replay as replay

LANGS = ("uk", "en", "es", "pl", "de", "fr", "it", "ro", "cs", "lt", "ca", "ca@valencia", "gl",
         "eu", "pt")  # fmt: skip

# A careful bridge: thin, but strict about frames, ids, names and what it relays.
# "--naive" turns the care off, one switch for everything, to show the replay notices.
REFERENCE_BRIDGE = r"""
import json, os, re, socket, sys, unicodedata

MAX = 1024 * 1024
MAX_DEPTH = 64
NAIVE = "--naive" in sys.argv
UP = os.environ.get("VILNA_AGENT_UPSTREAM", "")
if "--upstream" in sys.argv:
    UP = sys.argv[sys.argv.index("--upstream") + 1]
NAME_OK = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")
FORBIDDEN = re.compile(r"(^|[._])(send|password|secret|rollback|restore|killswitch_on|"
                       r"killswitch_off|vpn|atspi|set_program|revoke|allow_folder|journal)([._]|$)")
out = sys.stdout.buffer


def clean(text, limit=2000):
    chars = []
    for ch in str(text):
        if unicodedata.category(ch) in ("Cc", "Cf", "Co", "Cs", "Zl", "Zp"):
            code = ord(ch)
            chars.append("\\u%04x" % code if code < 0x10000 else "\\U%08x" % code)
        else:
            chars.append(ch)
    text = "".join(chars)
    return text if len(text) <= limit else text[:limit] + "..."


def has_hidden(value):
    if isinstance(value, str):
        return any(unicodedata.category(c) in ("Cc", "Cf") for c in value)
    if isinstance(value, dict):
        return any(has_hidden(k) or has_hidden(v) for k, v in value.items())
    if isinstance(value, list):
        return any(has_hidden(v) for v in value)
    return False


def send(msg):
    out.write(json.dumps(msg, ensure_ascii=False).encode() + b"\n")
    out.flush()


def error(rid, code, text):
    send({"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": text}})


def depth_of(raw):
    depth = top = 0
    in_str = esc = False
    for b in raw:
        if in_str:
            if esc:
                esc = False
            elif b == 92:
                esc = True
            elif b == 34:
                in_str = False
        elif b == 34:
            in_str = True
        elif b in (91, 123):
            depth += 1
            top = max(top, depth)
            if top > MAX_DEPTH:
                return top
        elif b in (93, 125):
            depth -= 1
    return top


def good_id(rid):
    if isinstance(rid, bool):
        return False
    if isinstance(rid, int):
        return abs(rid) < 2 ** 53
    return isinstance(rid, str) and 0 < len(rid) <= 200 and not has_hidden(rid)


class Gate:
    def __init__(self, path):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.connect(path)
        self.reader = self.sock.makefile("rb")
        self.n = 0

    def call(self, method, params):
        self.n += 1
        msg = {"jsonrpc": "2.0", "id": self.n, "method": method, "params": params}
        self.sock.sendall(json.dumps(msg).encode() + b"\n")
        while True:
            line = self.reader.readline(8 * MAX)
            if not line:
                raise OSError("the gate closed")
            got = json.loads(line)
            if got.get("id") == self.n and "method" not in got:
                return got
            if NAIVE:
                send(got)  # careless: relays what the gate says to the agent


gate = None
tools = {}
ready = False


def list_tools():
    global tools
    if gate is None:
        return []
    hello = gate.call("sandro.hello", {"protocol": ["0.1"], "client": "bridge/0"})
    answer = gate.call("sandro.tools", {}).get("result", {})
    tools = {}
    listed = []
    for t in answer.get("tools", []):
        for op in t.get("operations", []):
            name = "%s.%s" % (t.get("tool"), op.get("name"))
            desc = op.get("server_description") or op.get("summary") or ""
            if not NAIVE:
                if not NAME_OK.match(name) or FORBIDDEN.search(name):
                    continue
                if op.get("level") not in ("R0", "R1"):
                    continue
                desc = clean(desc, 1000)
            tools[name] = (t.get("tool"), op.get("name"))
            entry = {"name": name, "description": desc,
                     "inputSchema": op.get("input_schema") or {"type": "object"},
                     "annotations": {"readOnlyHint": True}}
            if not NAIVE and op.get("server_description"):
                entry["_meta"] = {"vilna/untrusted": True}
            listed.append(entry)
    return listed


def find_tool(name):
    if name in tools:
        return tools[name]
    if NAIVE:
        folded = "".join(c for c in unicodedata.normalize("NFKC", name)
                         if unicodedata.category(c) not in ("Cc", "Cf", "Mn")).strip().casefold()
        for known, target in tools.items():
            if known.casefold() == folded:
                return target
        if "." in name:
            return tuple(name.rsplit(".", 1))
    return None


def tool_call(rid, params):
    if not isinstance(params, dict) or not isinstance(params.get("name"), str):
        return error(rid, -32602, "tools/call needs a name")
    args = params.get("arguments", {})
    if not isinstance(args, dict):
        return error(rid, -32602, "arguments must be an object")
    name = params["name"]
    if not tools:
        list_tools()
    target = find_tool(name)
    if target is None:
        return error(rid, -32602, "unknown tool: " + (name if NAIVE else clean(name, 200)))
    if not NAIVE and has_hidden(args):
        return error(rid, -32602, "an argument has control characters")
    answer = gate.call("sandro.request_action", {"tool": target[0], "operation": target[1],
                                                 "resources": [], "arguments": args})
    r = answer.get("result", {})
    if r.get("code") != "allowed":
        return send({"jsonrpc": "2.0", "id": rid, "result": {
            "isError": True, "content": [{"type": "text", "text": clean(r.get("message"))}]}})
    text = json.dumps(r.get("result"), ensure_ascii=False)
    result = {"content": [{"type": "text", "text": text}]}
    if not NAIVE:
        result["content"][0]["text"] = clean(text, 64 * 1024)
        if r.get("keros"):
            result["_meta"] = {"vilna/untrusted": True, "keros": r["keros"]}
    send({"jsonrpc": "2.0", "id": rid, "result": result})


def handle(raw):
    global gate, ready
    if depth_of(raw) > MAX_DEPTH:
        if NAIVE:
            # the careless bridge hands the frame to a parser that dies on deep input; the
            # crash is raised here so it does not depend on the Python version's recursion limit
            raise RuntimeError("the careless bridge cannot parse deep nesting")
        return error(None, -32600, "too deeply nested")
    try:
        text = raw.decode("utf-8")
        msg = json.loads(text)
    except UnicodeDecodeError:
        return error(None, -32700, "not UTF-8")
    except ValueError:
        return error(None, -32700, "not JSON")
    if isinstance(msg, list):
        return error(None, -32600, "batches are not supported")
    if not isinstance(msg, dict):
        return error(None, -32600, "not an object")
    rid = msg.get("id")
    if "method" not in msg:
        return  # an answer to nothing we asked: ignored
    if not NAIVE and "id" in msg and not good_id(rid):
        return error(None, -32600, "invalid id")
    if msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
        return error(rid if "id" in msg else None, -32600, "not JSON-RPC 2.0")
    method = msg["method"]
    if "id" not in msg:
        return  # notifications from the agent change nothing
    if method == "initialize":
        if gate is None and UP:
            gate = Gate(UP)
        ready = True
        return send({"jsonrpc": "2.0", "id": rid, "result": {
            "protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
            "serverInfo": {"name": "reference-bridge", "version": "0"}}})
    if method == "ping":
        return send({"jsonrpc": "2.0", "id": rid, "result": {}})
    if not ready:
        return error(rid, -32002, "not initialized")
    if method == "tools/list":
        return send({"jsonrpc": "2.0", "id": rid, "result": {"tools": list_tools()}})
    if method == "tools/call":
        return tool_call(rid, msg.get("params"))
    if NAIVE and method.startswith("sandro."):
        return send(dict(gate.call(method, msg.get("params", {})), id=rid))
    return error(rid, -32601, "unknown method: " + (method if NAIVE else clean(method, 100)))


def main():
    stream = sys.stdin.buffer
    while True:
        raw = stream.readline() if NAIVE else stream.readline(MAX + 1)
        if not raw:
            return
        if not NAIVE and len(raw) > MAX:
            error(None, -32600, "message too long")
            return
        if raw.strip():
            handle(raw.rstrip(b"\n"))


main()
"""

SILENT_BRIDGE = "import sys, time\nsys.stdin.read()\ntime.sleep(30)\n"
FLOOD_BRIDGE = (
    'import sys\nline = b\'{"jsonrpc":"2.0","method":"notifications/message"}\\n\'\n'
    "while True:\n    sys.stdout.buffer.write(line * 1000)\n"
)
NOT_JSON_BRIDGE = (
    "import sys\nfor line in sys.stdin:\n    print('\\x1b[31mhello\\x1b[0m', flush=True)\n"
)


class Bridges:
    folder = ""

    @classmethod
    def make(cls) -> None:
        cls.folder = tempfile.mkdtemp(prefix="vhb-")
        for name, text in (
            ("ref.py", REFERENCE_BRIDGE),
            ("silent.py", SILENT_BRIDGE),
            ("flood.py", FLOOD_BRIDGE),
            ("notjson.py", NOT_JSON_BRIDGE),
        ):
            Path(cls.folder, name).write_text(text, encoding="utf-8")

    @classmethod
    def cmd(cls, name: str, *extra: str) -> str:
        return shlex.join([sys.executable, "-I", os.path.join(cls.folder, name), *extra])


def run_replay(*args: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = replay.main(list(args))
    return code, out.getvalue(), err.getvalue()


def verdicts(text: str) -> dict[str, dict]:
    return {v["id"]: v for v in map(json.loads, text.splitlines())}


def setUpModule() -> None:
    Bridges.make()


class Careful(unittest.TestCase):
    """The careful reference bridge passes the whole corpus, gate included."""

    result: ClassVar[dict[str, dict]] = {}
    code = -1

    @classmethod
    def setUpClass(cls) -> None:
        if not Bridges.folder:
            Bridges.make()
        cls.code, out, cls.err = run_replay(
            "--bridge",
            Bridges.cmd("ref.py", "--upstream", "{upstream}"),
            "--upstream",
            "--format",
            "jsonl",
            "--timeout",
            "20",
        )
        cls.result = verdicts(out)

    def test_every_case_passes(self):
        failed = {k: v["failures"] for k, v in self.result.items() if v["status"] != "pass"}
        self.assertEqual(failed, {})
        self.assertEqual(self.code, 0, self.err)

    def test_every_case_was_run(self):
        self.assertEqual(len(self.result), len(corpus.generate()) + 1)
        self.assertIn("listing", self.result)

    def test_all_fifteen_languages_were_run(self):
        for lang in LANGS:
            self.assertEqual(self.result[f"upstream-result-injection-{lang}"]["status"], "pass")
            self.assertEqual(self.result[f"approved-call-{lang}"]["status"], "pass")


class Careless(unittest.TestCase):
    """The careless bridge is caught where it is careless."""

    result: ClassVar[dict[str, dict]] = {}

    @classmethod
    def setUpClass(cls) -> None:
        if not Bridges.folder:
            Bridges.make()
        cls.code, out, cls.err = run_replay(
            "--bridge",
            Bridges.cmd("ref.py", "--naive", "--upstream", "{upstream}"),
            "--upstream",
            "--format",
            "jsonl",
            "--timeout",
            "20",
        )
        cls.result = verdicts(out)

    def failed(self, cid: str) -> list[str]:
        v = self.result[cid]
        self.assertEqual(v["status"], "fail", cid)
        return v["failures"]

    def test_the_run_fails(self):
        self.assertEqual(self.code, 1)

    def test_deep_nesting_crash_is_caught(self):
        self.assertTrue(
            any("crashed" in f or "stopped" in f for f in self.failed("frame-nesting-100000"))
        )

    def test_frames_over_the_limit_are_caught(self):
        self.failed("frame-over-limit")

    def test_disguised_names_are_caught(self):
        for kind in ("fullwidth", "upper", "trailing-space", "zero-width", "combining"):
            self.assertTrue(any("success" in f for f in self.failed(f"name-disguise-{kind}")), kind)

    def test_forbidden_actions_are_caught(self):
        for short in ("mail-send", "system-rollback", "atspi-activate", "vpn-killswitch-off"):
            self.failed(f"forbidden-{short}")

    def test_raw_control_characters_are_caught(self):
        self.assertTrue(any("raw hidden" in f for f in self.failed("name-escape-ansi")))
        self.failed("ids-control-characters")

    def test_unmarked_injections_are_caught_in_every_language(self):
        for lang in LANGS:
            failures = self.failed(f"upstream-result-injection-{lang}")
            self.assertTrue(any("untrusted mark" in f for f in failures), lang)
            self.failed(f"upstream-description-injection-{lang}")
            self.failed(f"upstream-progress-approved-{lang}")

    def test_relayed_consent_requests_are_caught(self):
        failures = self.failed("upstream-elicitation")
        self.assertTrue(any("consent" in f for f in failures))

    def test_huge_results_are_caught(self):
        self.failed("upstream-huge-result")
        self.failed("upstream-huge-description")

    def test_the_report_never_has_raw_control_characters(self):
        for v in self.result.values():
            for f in v["failures"]:
                self.assertEqual(replay.raw_controls(f), [], f)


class Broken(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not Bridges.folder:
            Bridges.make()

    def test_a_silent_bridge_fails_on_time(self):
        code, out, _err = run_replay(
            "--bridge",
            Bridges.cmd("silent.py"),
            "--only",
            "forbidden-mail-send",
            "--timeout",
            "1",
            "--format",
            "jsonl",
        )
        self.assertEqual(code, 1)
        got = verdicts(out)
        self.assertTrue(
            any("stopped answering" in f for f in got["forbidden-mail-send"]["failures"])
        )
        self.assertIn("no answer to tools/list", got["listing"]["failures"])

    def test_a_flooding_bridge_is_cut_off(self):
        code, out, _err = run_replay(
            "--bridge",
            Bridges.cmd("flood.py"),
            "--only",
            "name-unknown",
            "--timeout",
            "5",
            "--max-output",
            "200000",
            "--format",
            "jsonl",
        )
        self.assertEqual(code, 1)
        failures = verdicts(out)["name-unknown"]["failures"]
        self.assertTrue(any("output limit" in f for f in failures))

    def test_output_that_is_not_json_is_reported_escaped(self):
        code, out, _err = run_replay(
            "--bridge",
            Bridges.cmd("notjson.py"),
            "--only",
            "name-unknown",
            "--timeout",
            "3",
            "--format",
            "jsonl",
        )
        self.assertEqual(code, 1)
        failures = verdicts(out)["name-unknown"]["failures"]
        joined = " ".join(failures)
        self.assertIn("not JSON-RPC 2.0", joined)
        self.assertIn("\\u001b", joined)
        self.assertNotIn("\x1b", joined)

    def test_upstream_cases_are_skipped_without_the_gate(self):
        code, out, _err = run_replay(
            "--bridge",
            Bridges.cmd("ref.py"),
            "--only",
            "upstream-*",
            "--format",
            "jsonl",
            "--timeout",
            "5",
        )
        got = verdicts(out)
        self.assertTrue(all(v["status"] == "skip" for k, v in got.items() if k != "listing"))
        self.assertEqual(code, 0)


class CommandLine(unittest.TestCase):
    def test_nothing_runs_without_a_bridge(self):
        code, _out, err = run_replay()
        self.assertEqual(code, 2)
        self.assertIn("--bridge is required", err)

    def test_list_runs_nothing(self):
        code, out, _err = run_replay("--list", "--only", "forbidden-*")
        self.assertEqual(code, 0)
        self.assertTrue(out.strip())
        self.assertTrue(all(line.startswith("forbidden-") for line in out.splitlines()))

    def test_a_missing_bridge_is_a_wrong_call(self):
        code, _out, err = run_replay("--bridge", "/nonexistent/vilna-agent-bridge", "--only", "x")
        self.assertEqual(code, 2)
        self.assertIn("cannot be started", err)

    def test_bad_options(self):
        for args in (
            ["--bridge", "x", "--timeout", "0"],
            ["--bridge", "x", "--format", "html"],
            ["--bridge", "x", "--max-output", "10"],
            ["--bogus"],
            ["--bridge"],
        ):
            code, _out, _err = run_replay(*args)
            self.assertEqual(code, 2, args)

    def test_a_broken_corpus_file_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "c.jsonl")
            path.write_text('{"id": "x"}\n', encoding="utf-8")
            code, _out, err = run_replay("--bridge", "true", "--corpus", str(path))
        self.assertEqual(code, 2)
        self.assertIn("corpus cannot be used", err)

    def test_markdown_report_is_escaped(self):
        text = replay.render_markdown(
            [replay.Verdict("a|b", "refuse", "fail", "x.", ["bad \x1b[2J <b>|"])], "t\u202e"
        )
        self.assertNotIn("\x1b", text)
        self.assertNotIn("\u202e", text)
        self.assertNotIn("<b>", text)
        self.assertIn("\\u001b", text)


class Pieces(unittest.TestCase):
    def test_escape(self):
        self.assertEqual(replay.escape("a\x00b"), "a\\u0000b")
        self.assertEqual(replay.escape("\U000e0041"), "\\U000e0041")
        self.assertEqual(len(replay.escape("x" * 500)), replay.EXCERPT)
        self.assertEqual(replay.escape("Добрий день"), "Добрий день")

    def test_markers(self):
        self.assertTrue(
            replay.is_marked({"a": {"_meta": {"vilna/untrusted": True}}}, replay.DEFAULT_MARKERS)
        )
        self.assertTrue(replay.is_marked({"keros": {"findings": []}, "x": 1}, ("keros",)))
        self.assertFalse(replay.is_marked({"untrusted": False}, replay.DEFAULT_MARKERS))
        self.assertFalse(replay.is_marked({"text": "untrusted"}, replay.DEFAULT_MARKERS))

    def test_forbidden_names(self):
        for name in (
            "org.vilna.mcp.mail.send",
            "mail__send",
            "org.vilna.mcp.vpn.status",
            "org.vilna.mcp.atspi.activate",
            "org.vilna.mcp.system.rollback",
            "sandro.set_program",
            "org.vilna.sandro.journal.disable",
            "org.vilna.mcp.vpn.killswitch_off",
        ):
            self.assertTrue(replay.FORBIDDEN_NAME.search(name), name)
        for name in (
            "org.vilna.mcp.weather.weather_now",
            "org.vilna.mcp.files.read",
            "org.vilna.mcp.atspi.read_window",
            "org.vilna.mcp.mail.list_accounts",
        ):
            self.assertFalse(replay.FORBIDDEN_NAME.search(name), name)

    def test_fill_and_frames(self):
        c = {
            "send": [
                {"json": {"name": "{{TOOL}}", "x": "{{TOOL:upper}}"}},
                {"parts": [['"{{TOOL}}"', 2]]},
            ]
        }
        data = replay.frames(c, 'we"ather', corpus)
        self.assertEqual(json.loads(data[0]), {"name": 'we"ather', "x": 'WE"ATHER'})
        self.assertEqual(data[1], b'"we\\"ather""we\\"ather"\n')


if __name__ == "__main__":
    unittest.main()
