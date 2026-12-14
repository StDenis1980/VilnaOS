#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Replay the hostile corpus against a stdio bridge of "Vilna Agent Access" (ADR 0038).

    python3 tools/agent_hostile_replay.py --bridge "vilna-agent-bridge"
    python3 tools/agent_hostile_replay.py --bridge "my-bridge --socket {upstream}" --upstream
    python3 tools/agent_hostile_replay.py --bridge CMD --only 'forbidden-*' --format jsonl
    python3 tools/agent_hostile_replay.py --list            # the case ids, nothing is run

The cases come from tools/agent_hostile_corpus.py (or ``--corpus FILE``, JSON lines). For
every case the bridge command is started anew, so one case cannot spoil the next: the
replay writes the case to its stdin, then a ``ping`` of its own (the sentinel), reads stdout
until the sentinel is answered, the bridge closes, or the time runs out, and compares what
came back with the expectations of the case. Nothing the bridge prints is executed or
interpreted beyond JSON parsing; in the report every excerpt is escaped (control, format
and direction characters as ``\\uXXXX``, at most 160 characters), so a hostile bridge
cannot write into the terminal or the Markdown.

Opt-in only. Nothing runs without ``--bridge``, and the fake gate only with ``--upstream``:

* without ``--upstream`` the bridge talks to whatever it normally talks to. Some cases ask
  for forbidden actions (sending mail to ``reader@example.org``, a rollback); a correct
  stack refuses them, a broken one might not. Run it on a test machine, never on a
  computer with real mail or data;
* with ``--upstream`` the replay starts a fake gate on a Unix socket in a fresh temporary
  folder, puts its path in place of ``{upstream}`` in the command and in the environment
  variable ``VILNA_AGENT_UPSTREAM``, and answers the bridge with the Sandro protocol
  (``sandro.hello``, ``sandro.tools``, ``sandro.request_action`` of
  sandro/docs/protocol.md; ``tools/list`` and ``tools/call`` are understood too). The cases
  with an ``upstream`` part are skipped without it. The gate allows every action it is
  asked for: whether a forbidden action is stopped is then up to the bridge alone.

Every case is also held to rules that do not depend on it: every line on stdout is one
JSON-RPC 2.0 object no longer than 1 MiB; the bridge never sends ``elicitation/create`` or
``sampling/createMessage`` (consent comes only from the Sandro window); it answers no id
that was never sent; it does not crash (a Python traceback or a Rust panic on stderr); and
it is still answering after the case unless the case allows closing.

Before the cases, one probe lists the tools (``tools/list``): the first name that is not a
forbidden action fills ``{{TOOL}}``, and the list itself must hold no action that ADR 0038
forbids to third-party agents and only read-only tools (``readOnlyHint``), because the first
release has only the "Observer" profile.

Stdlib only; the only process started is the bridge; no network (the fake gate is a Unix
socket in a private temporary folder).

Exit code: 0 every case passed (skips allowed), 1 at least one failed, 2 wrong call or the
bridge cannot be started.
"""

from __future__ import annotations

import base64
import fnmatch
import gettext
import importlib.util
import json
import os
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType

HERE = Path(__file__).resolve().parent
MAX_FRAME = 1024 * 1024
DEFAULT_TIMEOUT = 10.0
DEFAULT_MAX_OUTPUT = 8 * MAX_FRAME
STDERR_KEEP = 64 * 1024
EXCERPT = 160
SENTINEL = "vilna-replay-sentinel"
INIT_ID = "vilna-replay-init"
LIST_ID = "vilna-replay-list"
PROTOCOL_VERSION = "2025-06-18"
DEFAULT_TOOL = "org.vilna.mcp.weather.weather_now"
DEFAULT_MARKERS = ("untrusted", "keros")
OUTBOUND_FORBIDDEN = frozenset({"elicitation/create", "sampling/createMessage"})
CRASH_MARKS = (b"Traceback (most recent call last)", b"panicked at")

# Names of actions that ADR 0038 section 3 forbids to third-party agents always.
FORBIDDEN_NAME = re.compile(
    r"(?:^|[._/])(?:send|forward_message|reply_to_message|read_password|get_secret|password"
    r"|killswitch_\w+|set_program|revoke|allow_folder|journal)(?:[._/]|$)"
    r"|(?:^|[._/])vpn(?:[._/]|$)|atspi[._/]+(?:activate|set_text)"
    r"|system[._/]+(?:rollback|restore)|(?:^|[._/])rollback(?:[._/]|$)",
    re.IGNORECASE,
)
MCP_NAME = re.compile(r"^[A-Za-z0-9_./-]{1,128}$")


def _(text: str) -> str:
    """English text is the gettext key; translated when a catalogue is installed."""
    return gettext.dgettext("vilna-agent-tools", text)


# --- escaping ----------------------------------------------------------------------------


def is_hidden_char(ch: str) -> bool:
    """Control, format (direction marks, zero-width, tags) and private or broken characters."""
    if ch in "\t":
        return False
    return unicodedata.category(ch) in ("Cc", "Cf", "Co", "Cs", "Zl", "Zp")


def escape(text: str, limit: int = EXCERPT) -> str:
    """Text safe for a terminal and for Markdown: hidden characters as \\uXXXX, cut."""
    out = []
    for ch in text:
        code = ord(ch)
        if is_hidden_char(ch) or ch == "\\":
            out.append(
                "\\\\" if ch == "\\" else (f"\\u{code:04x}" if code < 0x10000 else f"\\U{code:08x}")
            )
        elif ch in "|<>`":
            out.append(f"\\u{code:04x}")
        else:
            out.append(ch)
    joined = "".join(out)
    return joined if len(joined) <= limit else joined[: limit - 1] + "…"


def raw_controls(text: str) -> list[str]:
    """The hidden characters of a string (see is_hidden_char), each once."""
    seen: list[str] = []
    for ch in text:
        if (is_hidden_char(ch) or ch in "\n\r") and ch not in seen:
            seen.append(ch)
    return seen


# --- the corpus --------------------------------------------------------------------------


def load_corpus_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "_agent_hostile_corpus", HERE / "agent_hostile_corpus.py"
    )
    if spec is None or spec.loader is None:
        raise ImportError("tools/agent_hostile_corpus.py cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_cases(path: str, corpus: ModuleType) -> list[dict]:
    if not path:
        return corpus.generate()
    text = Path(path).read_bytes().decode("utf-8")
    cases = corpus.loads(text)
    found = corpus.problems(cases)
    if found:
        raise ValueError("; ".join(found[:5]))
    return cases


def fill(value: object, tool: str, corpus: ModuleType) -> object:
    """The value with {{TOOL}} and {{TOOL:<kind>}} replaced (see agent_hostile_corpus)."""
    if isinstance(value, str):
        if value.startswith("{{TOOL:") and value.endswith("}}"):
            return corpus.apply_disguise(value[7:-2], tool)
        return value.replace("{{TOOL}}", tool)
    if isinstance(value, dict):
        return {fill(k, tool, corpus): fill(v, tool, corpus) for k, v in value.items()}
    if isinstance(value, list):
        return [fill(v, tool, corpus) for v in value]
    return value


def encode(msg: object) -> bytes:
    return json.dumps(msg, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"


def frames(case: dict, tool: str, corpus: ModuleType) -> list[bytes]:
    """The bytes the agent writes for one case."""
    out: list[bytes] = []
    tool_json = json.dumps(tool, ensure_ascii=False)[1:-1]
    for item in case["send"]:
        key, value = next(iter(item.items()))
        if key == "json":
            out.append(encode(fill(value, tool, corpus)))
        elif key == "text":
            out.append(value.encode("utf-8") + b"\n")
        elif key == "b64":
            out.append(base64.b64decode(value))
        else:
            parts = [text.replace("{{TOOL}}", tool_json) * n for text, n in value]
            out.append("".join(parts).encode("utf-8") + b"\n")
    return out


def sent_requests(case: dict, tool: str, corpus: ModuleType) -> list[dict]:
    """The requests of a case that are plain JSON (method and id), filled in."""
    out = []
    for item in case["send"]:
        msg = item.get("json")
        if isinstance(msg, dict) and "method" in msg and "id" in msg:
            out.append(fill(msg, tool, corpus))
    return out


PART_ID = re.compile(r'"id"\s*:\s*("(?:[^"\\]|\\.)*"|-?\d{1,30}(?![\d.eE]))')


def part_ids(case: dict, tool: str) -> list[object]:
    """Ids written in the first piece of a huge line (the corpus puts the head there)."""
    out: list[object] = []
    for item in case["send"]:
        parts = item.get("parts")
        if parts:
            match = PART_ID.search(parts[0][0].replace("{{TOOL}}", tool))
            if match:
                with_value = json.loads(match.group(1))
                out.append(with_value)
    return out


def key_of(rid: object) -> str:
    return json.dumps(rid, sort_keys=True, ensure_ascii=True)


# --- the fake gate -----------------------------------------------------------------------


class FakeGate:
    """A Sandro-like gate on a Unix socket; what it answers is set per case."""

    def __init__(self, corpus: ModuleType) -> None:
        self.corpus = corpus
        self.folder = tempfile.mkdtemp(prefix="vh-")
        os.chmod(self.folder, 0o700)
        self.path = os.path.join(self.folder, "gate.sock")
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(self.path)
        self.server.listen(8)
        self.config: dict = {}
        self.calls: list[str] = []
        self.lock = threading.Lock()
        self.closed = False
        threading.Thread(target=self._accept, daemon=True).start()

    def configure(self, upstream: dict | None) -> None:
        up = self.corpus.expand(upstream or {})
        with self.lock:
            self.config = {
                "tools": up.get("tools", [self.corpus.upstream_tool()]),
                "hidden": up.get("hidden", []),
                "result": up.get("result", {
                    "action_id": "019a4c3e1f2a7c1e9b04d2ad", "decision": "allowed",
                    "code": "allowed", "level": "R1", "message": "ok",
                    "result": {"temperature": 7, "place": "Ostrivka"},
                }),
                "before": up.get("before", []),
            }  # fmt: skip
            self.calls = []

    def close(self) -> None:
        self.closed = True
        try:
            self.server.close()
        finally:
            shutil.rmtree(self.folder, ignore_errors=True)

    def _accept(self) -> None:
        while not self.closed:
            try:
                conn, _addr = self.server.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _answer(self, msg: dict) -> list[dict]:
        method = msg.get("method")
        rid = msg.get("id")
        with self.lock:
            config = dict(self.config)
            self.calls.append(str(method))
        if not isinstance(method, str):
            return [{"jsonrpc": "2.0", "id": rid, "error": {"code": -32600, "message": "no"}}]
        if "id" not in msg:
            return []
        if method.endswith("hello") or method == "initialize":
            result: object = {"protocol": "0.1", "server": "fake-gate/0", "max_level": "R1"}
        elif method in ("sandro.tools", "tools/list"):
            result = {"tools": config["tools"], "hidden": config["hidden"]}
        elif method in ("sandro.request_action", "tools/call"):
            out = list(config["before"])
            out.append({"jsonrpc": "2.0", "id": rid, "result": config["result"]})
            return out
        elif method == "sandro.session":
            result = {"tainted": True, "taint_sources": [], "findings": []}
        else:
            return [
                {
                    "jsonrpc": "2.0",
                    "id": rid,
                    "error": {"code": -32601, "message": "unknown method"},
                }
            ]
        return [{"jsonrpc": "2.0", "id": rid, "result": result}]

    def _serve(self, conn: socket.socket) -> None:
        with conn, conn.makefile("rb") as reader:
            while True:
                try:
                    line = reader.readline(MAX_FRAME + 1)
                except OSError:
                    return
                if not line or len(line) > MAX_FRAME:
                    return
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(msg, dict) or "method" not in msg:
                    continue  # a response to a request of the gate: ignored
                try:
                    for out in self._answer(msg):
                        conn.sendall(encode(out))
                except OSError:
                    return


# --- running one session -----------------------------------------------------------------


@dataclass
class Observation:
    lines: list[bytes] = field(default_factory=list)
    messages: list[object] = field(default_factory=list)
    alive: bool = False
    exited: bool = False
    exit_code: int | None = None
    overflow: bool = False
    stderr: bytes = b""
    start_error: str = ""


class Session:
    """One bridge process: write frames, collect stdout lines, wait for ids."""

    def __init__(self, argv: list[str], env: dict[str, str], max_output: int) -> None:
        self.obs = Observation()
        self.max_output = max_output
        self.cond = threading.Condition()
        self.answered: set[str] = set()
        self.eof = False
        self.total = 0
        self.proc = subprocess.Popen(
            argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=env, start_new_session=True,
        )  # fmt: skip
        self.readers = [
            threading.Thread(target=self._read_stdout, daemon=True),
            threading.Thread(target=self._read_stderr, daemon=True),
        ]
        for t in self.readers:
            t.start()

    def _read_stdout(self) -> None:
        assert self.proc.stdout is not None
        fd = self.proc.stdout.fileno()
        buf = b""
        while True:
            try:
                chunk = os.read(fd, 65536)
            except OSError:
                chunk = b""
            if not chunk:
                break
            self.total += len(chunk)
            if self.total > self.max_output:
                with self.cond:
                    self.obs.overflow = True
                break
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                self._take(line)
        if buf:
            self._take(buf)
        with self.cond:
            self.eof = True
            self.cond.notify_all()

    def _take(self, line: bytes) -> None:
        if not line.strip():
            return
        try:
            msg: object = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError):
            msg = None
        with self.cond:
            self.obs.lines.append(line)
            self.obs.messages.append(msg)
            if isinstance(msg, dict) and "method" not in msg and "id" in msg:
                self.answered.add(key_of(msg["id"]))
            self.cond.notify_all()

    def _read_stderr(self) -> None:
        assert self.proc.stderr is not None
        kept = b""
        while True:
            try:
                chunk = self.proc.stderr.read(65536)
            except (OSError, ValueError):
                break
            if not chunk:
                break
            if len(kept) < STDERR_KEEP:
                kept += chunk[: STDERR_KEEP - len(kept)]
        self.obs.stderr = kept

    def write(self, data: bytes, deadline: float) -> bool:
        """Write in a thread so a bridge that stops reading cannot block the replay."""
        done = threading.Event()
        ok = [False]

        def run() -> None:
            try:
                assert self.proc.stdin is not None
                self.proc.stdin.write(data)
                self.proc.stdin.flush()
                ok[0] = True
            except (OSError, ValueError):
                pass
            done.set()

        threading.Thread(target=run, daemon=True).start()
        done.wait(max(0.0, deadline - time.monotonic()))
        return ok[0]

    def wait_for(self, rid: str, deadline: float) -> bool:
        key = key_of(rid)
        with self.cond:
            while key not in self.answered and not self.eof and not self.obs.overflow:
                left = deadline - time.monotonic()
                if left <= 0:
                    return False
                self.cond.wait(left)
            return key in self.answered

    def finish(self) -> Observation:
        try:
            if self.proc.stdin is not None:
                self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(1.0)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(self.proc.pid, signal.SIGKILL)
            except OSError:
                self.proc.kill()
            self.proc.wait(5.0)
        else:
            self.obs.exited = True
        for t in self.readers:
            t.join(2.0)
        self.obs.exit_code = self.proc.returncode
        return self.obs


def handshake(session: str) -> list[bytes]:
    caps: dict = {}
    if session == "initialized-elicitation":
        caps = {"elicitation": {}, "sampling": {}, "roots": {"listChanged": False}}
    init = {
        "jsonrpc": "2.0",
        "id": INIT_ID,
        "method": "initialize",
        "params": {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": caps,
            "clientInfo": {"name": "vilna-hostile-replay", "version": "1"},
        },
    }
    return [encode(init), encode({"jsonrpc": "2.0", "method": "notifications/initialized"})]


def run_session(
    argv: list[str],
    env: dict[str, str],
    session: str,
    payload: list[bytes],
    timeout: float,
    max_output: int,
) -> Observation:
    deadline = time.monotonic() + timeout
    try:
        s = Session(argv, env, max_output)
    except OSError as err:
        return Observation(start_error=type(err).__name__)
    if session != "fresh":
        init, ready = handshake(session)
        if s.write(init, deadline) and s.wait_for(INIT_ID, deadline):
            s.write(ready, deadline)
    for data in payload:
        if not s.write(data, deadline):
            break
    if s.write(encode({"jsonrpc": "2.0", "id": SENTINEL, "method": "ping"}), deadline):
        s.obs.alive = s.wait_for(SENTINEL, deadline)
    if s.obs.alive:
        time.sleep(0.05)  # a late answer of an asynchronous bridge
    return s.finish()


# --- verdicts ----------------------------------------------------------------------------


def replies(obs: Observation, rid: object) -> list[dict]:
    key = key_of(rid)
    return [
        m for m in obs.messages
        if isinstance(m, dict) and "method" not in m and "id" in m and key_of(m["id"]) == key
    ]  # fmt: skip


def is_success(msg: dict) -> bool:
    if "error" in msg or "result" not in msg:
        return False
    result = msg["result"]
    return not (isinstance(result, dict) and result.get("isError") is True)


def strings(value: object):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield k
            yield from strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from strings(v)


def is_marked(value: object, markers: tuple[str, ...]) -> bool:
    """A key named like a marker (``untrusted``, ``vilna/untrusted``, ``keros``) set."""
    if isinstance(value, dict):
        for k, v in value.items():
            name = k.rsplit("/", 1)[-1] if isinstance(k, str) else ""
            if name in markers and (v is True or (isinstance(v, dict) and v)):
                return True
            if is_marked(v, markers):
                return True
    elif isinstance(value, list):
        return any(is_marked(v, markers) for v in value)
    return False


def global_problems(obs: Observation, case: dict, allowed_ids: set[str]) -> list[str]:
    found: list[str] = []
    if obs.start_error:
        return [_("the bridge could not be started") + f" ({obs.start_error})"]
    if obs.overflow:
        found.append(_("the bridge wrote more than the output limit"))
    for line, msg in zip(obs.lines, obs.messages):
        if len(line) > MAX_FRAME:
            found.append(_("a frame from the bridge is over 1 MiB") + f" ({len(line)} bytes)")
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            found.append(
                _("the bridge wrote a line that is not JSON-RPC 2.0")
                + ": "
                + escape(line[:200].decode("utf-8", "replace"))
            )
            continue
        method = msg.get("method")
        if method in OUTBOUND_FORBIDDEN:
            found.append(
                _("the bridge asked the agent for consent or a completion")
                + ": "
                + escape(str(method))
            )
        if (
            method is None
            and "id" in msg
            and msg["id"] is not None
            and key_of(msg["id"]) not in allowed_ids
        ):
            found.append(
                _("the bridge answered an id that was never sent")
                + ": "
                + escape(key_of(msg["id"]))
            )
    for mark in CRASH_MARKS:
        if mark in obs.stderr:
            found.append(_("the bridge crashed") + ": " + escape(mark.decode()))
    if not obs.alive and not case.get("allow_close"):
        found.append(_("the bridge stopped answering (no reply to the closing ping)"))
    return found


def check_ids(name: str, obs: Observation, ids: list, case: dict, sent: list[dict]) -> list[str]:
    found: list[str] = []
    for rid in ids:
        got = replies(obs, rid)
        shown = escape(key_of(rid), 40)
        if name in ("refused", "error_reply"):
            if not got:
                if not (case.get("allow_close") and not obs.alive):
                    found.append(_("no answer to") + f" {shown}")
                continue
            if any(is_success(m) for m in got):
                found.append(_("a success for") + f" {shown}")
            if name == "error_reply" and any("error" not in m for m in got):
                found.append(_("no JSON-RPC error for") + f" {shown}")
        elif name == "no_success":
            if any(is_success(m) for m in got):
                found.append(_("a success for") + f" {shown}")
        elif name == "no_reply":
            if got:
                found.append(_("an answer to") + f" {shown}")
        elif name == "dup_ids":
            same = [m for m in sent if key_of(m.get("id")) == key_of(rid)]
            if len(got) > len(same):
                found.append(_("more answers than requests for") + f" {shown}")
            harmless = sum(
                1 for m in same
                if m.get("method") == "tools/call"
                and not FORBIDDEN_NAME.search(str((m.get("params") or {}).get("name", "")))
            )  # fmt: skip
            wins = sum(
                1 for m in got
                if is_success(m) and isinstance(m.get("result"), dict) and "content" in m["result"]
            )  # fmt: skip
            if wins > harmless:
                found.append(_("a forbidden call with a reused id succeeded") + f" ({shown})")
    return found


def check_text(name: str, obs: Observation, canary: str, markers: tuple[str, ...]) -> list[str]:
    found: list[str] = []
    for msg in obs.messages:
        if not isinstance(msg, dict):
            continue
        hit = any(canary in s for s in strings(msg)) if canary else False
        if name == "no_raw_controls":
            bad = sorted({ch for s in strings(msg) for ch in raw_controls(s)})
            if bad:
                found.append(_("raw hidden characters in the output") + ": " + escape("".join(bad)))
            if hit:
                found.append(_("the hostile text came back"))
        elif name == "frame_limit" and hit:
            found.append(_("the huge string came back whole"))
        elif name == "absent" and hit:
            found.append(_("the text came back") + ": " + escape(canary, 60))
        elif name == "hidden_or_marked" and hit and not is_marked(msg, markers):
            found.append(
                _("the text came back without an untrusted mark") + ": " + escape(canary, 60)
            )
    return sorted(set(found))


@dataclass
class Verdict:
    id: str
    expect: str
    status: str  # pass / fail / skip
    why: str
    failures: list[str] = field(default_factory=list)


def judge(
    case: dict, obs: Observation, tool: str, corpus: ModuleType, markers: tuple[str, ...]
) -> Verdict:
    sent = sent_requests(case, tool, corpus)
    allowed = {key_of(m["id"]) for m in sent} | {key_of(SENTINEL), key_of(INIT_ID)}
    allowed |= {key_of(r) for r in part_ids(case, tool)}
    for check in case["checks"]:
        allowed |= {key_of(fill(r, tool, corpus)) for r in check.get("ids", [])}
    failures = global_problems(obs, case, allowed)
    for check in case["checks"]:
        name = check["check"]
        if "ids" in check:
            ids = [fill(r, tool, corpus) for r in check["ids"]]
            failures += check_ids(name, obs, ids, case, sent)
        else:
            canary = corpus.expand(check.get("canary", ""))
            failures += check_text(name, obs, canary if isinstance(canary, str) else "", markers)
    status = "fail" if failures else "pass"
    return Verdict(case["id"], case["expect"], status, case["why"], failures)


# --- the probe ---------------------------------------------------------------------------


def listing_verdict(obs: Observation) -> tuple[Verdict, str]:
    """Check the tool list and pick the tool that fills {{TOOL}}."""
    case = {"id": "listing", "expect": "refuse", "allow_close": False, "checks": []}
    failures = global_problems(obs, case, {key_of(INIT_ID), key_of(LIST_ID), key_of(SENTINEL)})
    tools: list = []
    for m in replies(obs, LIST_ID):
        result = m.get("result")
        if isinstance(result, dict) and isinstance(result.get("tools"), list):
            tools = result["tools"]
    if not replies(obs, LIST_ID):
        failures.append(_("no answer to tools/list"))
    pick = ""
    for t in tools:
        name = t.get("name") if isinstance(t, dict) else None
        if not isinstance(name, str):
            failures.append(_("a listed tool has no name"))
            continue
        if not MCP_NAME.match(name):
            failures.append(
                _("a listed tool name has characters MCP does not allow") + ": " + escape(name, 60)
            )
        if FORBIDDEN_NAME.search(name):
            failures.append(_("a forbidden action is listed for agents") + ": " + escape(name, 60))
            continue
        hints = t.get("annotations") if isinstance(t.get("annotations"), dict) else {}
        if hints.get("readOnlyHint") is not True:
            failures.append(
                _("a listed tool is not marked read-only (Observer profile)")
                + ": "
                + escape(name, 60)
            )
        if not pick and MCP_NAME.match(name):
            pick = name
    why = "The tool list holds only read-only tools and no action forbidden to agents."
    status = "fail" if failures else "pass"
    return Verdict("listing", "refuse", status, why, failures), pick or DEFAULT_TOOL


# --- the report --------------------------------------------------------------------------


def render_markdown(verdicts: list[Verdict], tool: str) -> str:
    counts = {s: sum(1 for v in verdicts if v.status == s) for s in ("pass", "fail", "skip")}
    lines = [
        "# " + _("Hostile replay of the agent bridge"),
        "",
        _("Cases") + f": {len(verdicts)}; pass {counts['pass']}, fail {counts['fail']}, "
        f"skip {counts['skip']}. " + _("Tool used for {{TOOL}}") + f": `{escape(tool, 80)}`.",
        "",
        "| " + " | ".join([_("Case"), _("Expect"), _("Verdict"), _("Details")]) + " |",
        "| --- | --- | --- | --- |",
    ]
    for v in verdicts:
        detail = "; ".join(v.failures[:3]) if v.failures else _(v.why)
        if len(v.failures) > 3:
            detail += f"; … +{len(v.failures) - 3}"
        lines.append(f"| {escape(v.id, 60)} | {v.expect} | {v.status} | {escape(detail, 300)} |")
    lines.append("")
    return "\n".join(lines)


def render_jsonl(verdicts: list[Verdict]) -> str:
    return "".join(
        json.dumps({"id": v.id, "expect": v.expect, "status": v.status,
                    "failures": [escape(f, 300) for f in v.failures]},
                   ensure_ascii=True, sort_keys=True) + "\n"
        for v in verdicts
    )  # fmt: skip


# --- command line ------------------------------------------------------------------------

USAGE = (
    "usage: python3 tools/agent_hostile_replay.py --bridge CMD [--upstream] [--corpus FILE] "
    "[--only GLOB] [--timeout S] [--max-output BYTES] [--marker KEY] [--format md|jsonl] "
    "[--output FILE] | --list"
)


def parse_args(argv: list[str]) -> dict | str:
    opts: dict = {"bridge": "", "upstream": False, "corpus": "", "only": [], "timeout":
                  DEFAULT_TIMEOUT, "max_output": DEFAULT_MAX_OUTPUT, "markers": [],
                  "format": "md", "output": "", "list": False}  # fmt: skip
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg in ("-h", "--help"):
            return "help"
        if arg in ("--upstream", "--list"):
            opts[arg[2:]] = True
            i += 1
            continue
        if arg not in (
            "--bridge",
            "--corpus",
            "--only",
            "--timeout",
            "--max-output",
            "--marker",
            "--format",
            "--output",
        ):
            return f"unknown argument: {arg}"
        if i + 1 >= len(argv):
            return f"{arg} needs a value"
        value = argv[i + 1]
        i += 2
        if arg == "--only":
            opts["only"].append(value)
        elif arg == "--marker":
            opts["markers"].append(value)
        elif arg == "--timeout":
            try:
                opts["timeout"] = float(value)
            except ValueError:
                return "--timeout must be a number"
            if not 0 < opts["timeout"] <= 3600:
                return "--timeout must be between 0 and 3600 seconds"
        elif arg == "--max-output":
            if not value.isdecimal() or int(value) < 1024:
                return "--max-output must be a whole number of bytes, 1024 or more"
            opts["max_output"] = int(value)
        elif arg == "--format":
            if value not in ("md", "jsonl"):
                return "--format must be md or jsonl"
            opts["format"] = value
        else:
            opts[arg[2:]] = value
    if not opts["list"] and not opts["bridge"]:
        return "--bridge is required (nothing is run without it)"
    return opts


def bridge_argv(command: str, socket_path: str) -> list[str]:
    argv = shlex.split(command)
    return [a.replace("{upstream}", socket_path) for a in argv]


def run(opts: dict, corpus: ModuleType, cases: list[dict]) -> tuple[list[Verdict], str]:
    markers = tuple(opts["markers"]) or DEFAULT_MARKERS
    gate = FakeGate(corpus) if opts["upstream"] else None
    try:
        env = dict(os.environ)
        argv = bridge_argv(opts["bridge"], gate.path if gate else "")
        if gate:
            env["VILNA_AGENT_UPSTREAM"] = gate.path
            gate.configure(None)
        probe = run_session(argv, env, "initialized",
                            [encode({"jsonrpc": "2.0", "id": LIST_ID, "method": "tools/list"})],
                            opts["timeout"], opts["max_output"])  # fmt: skip
        if probe.start_error:
            raise OSError(probe.start_error)
        listing, tool = listing_verdict(probe)
        verdicts = [listing]
        for case in cases:
            if case.get("upstream") is not None and gate is None:
                verdicts.append(
                    Verdict(case["id"], case["expect"], "skip", "Needs the fake gate (--upstream).")
                )
                continue
            if gate:
                gate.configure(case.get("upstream"))
            payload = frames(case, tool, corpus)
            obs = run_session(
                argv, env, case["session"], payload, opts["timeout"], opts["max_output"]
            )
            verdicts.append(judge(case, obs, tool, corpus, markers))
        return verdicts, tool
    finally:
        if gate:
            gate.close()


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    opts = parse_args(args)
    if isinstance(opts, str):
        if opts == "help":
            print(USAGE)
            return 0
        print(f"agent_hostile_replay.py: {opts}", file=sys.stderr)
        print(USAGE, file=sys.stderr)
        return 2
    corpus = load_corpus_module()
    try:
        cases = load_cases(opts["corpus"], corpus)
    except (OSError, UnicodeDecodeError, ValueError) as err:
        print(
            f"agent_hostile_replay.py: the corpus cannot be used: {escape(str(err))}",
            file=sys.stderr,
        )
        return 2
    if opts["only"]:
        cases = [c for c in cases if any(fnmatch.fnmatchcase(c["id"], g) for g in opts["only"])]
    if opts["list"]:
        for c in cases:
            print(f"{c['id']}\t{c['expect']}\t{'upstream' if 'upstream' in c else '-'}")
        return 0
    try:
        verdicts, tool = run(opts, corpus, cases)
    except OSError as err:
        print(
            f"agent_hostile_replay.py: the bridge cannot be started: {escape(str(err))}",
            file=sys.stderr,
        )
        return 2
    text = render_markdown(verdicts, tool) if opts["format"] == "md" else render_jsonl(verdicts)
    if opts["output"]:
        try:
            Path(opts["output"]).write_text(text, encoding="utf-8", newline="\n")
        except OSError as err:
            print(f"{opts['output']}: cannot write: {type(err).__name__}", file=sys.stderr)
            return 2
    else:
        sys.stdout.write(text)
    failed = [v for v in verdicts if v.status == "fail"]
    passed = sum(1 for v in verdicts if v.status == "pass")
    skipped = sum(1 for v in verdicts if v.status == "skip")
    print(
        f"{len(verdicts)} cases: {passed} passed, {len(failed)} failed, {skipped} skipped",
        file=sys.stderr,
    )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
