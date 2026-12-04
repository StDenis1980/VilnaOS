# SPDX-License-Identifier: GPL-3.0-or-later
"""Conformance tests for any Sandro: they start it as a program and talk to it
only through its socket, the way Gloxi does (ADR 0003, ADR 0005).

    uv run pytest conformance                                  # Sandro-lite
    SANDRO_SERVE="rs/target/debug/sandrod serve --confirm deny" \\
        uv run pytest conformance                              # Sandro in Rust

The program gets private XDG folders and a config that allows one folder and
turns the Keros model off. It must answer "no" to every confirmation
(``--confirm deny``): nothing here may depend on a person.
"""

from __future__ import annotations

import contextlib
import json
import os
import shlex
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import pytest

PROTOCOL = "0.1"
DEFAULT_SERVE = [sys.executable, "-m", "sandro", "serve", "--confirm", "deny"]


def serve_command() -> list[str]:
    value = os.environ.get("SANDRO_SERVE")
    return shlex.split(value) if value else list(DEFAULT_SERVE)


@dataclass
class Sandro:
    socket: Path
    docs: Path
    state: Path
    process: subprocess.Popen
    env: dict[str, str]


class Client:
    def __init__(self, path: Path) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(10)
        self.sock.connect(str(path))
        self.file = self.sock.makefile("rwb")
        self.next_id = 0

    def send_raw(self, data: bytes) -> None:
        self.file.write(data)
        self.file.flush()

    def recv(self):
        line = self.file.readline()
        return json.loads(line) if line else None

    def call(self, method: str, params=None):
        self.next_id += 1
        msg = {"jsonrpc": "2.0", "id": self.next_id, "method": method}
        if params is not None:
            msg["params"] = params
        self.send_raw(json.dumps(msg).encode() + b"\n")
        return self.recv()

    def hello(self):
        return self.call("sandro.hello", {"protocol": [PROTOCOL], "client": "conformance"})

    def close(self) -> None:
        self.sock.close()


AGENT = """\
#!{python}
# A scripted confirmation window: logs each question, answers from a file.
import json, os, sys
d = os.environ["SANDRO_TEST_AGENT"]
q = json.load(sys.stdin)
with open(os.path.join(d, "questions.jsonl"), "a", encoding="utf-8") as f:
    f.write(json.dumps(q, ensure_ascii=False) + "\\n")
try:
    with open(os.path.join(d, "answer"), encoding="utf-8") as f:
        print(f.read().strip())
except FileNotFoundError:
    print("deny")
"""


@dataclass
class Agent:
    """The person, played by a script: what it was asked, what it answers."""

    dir: Path

    def answer(self, value: str) -> None:
        (self.dir / "answer").write_text(value, encoding="utf-8")

    def questions(self) -> list[dict]:
        path = self.dir / "questions.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


@contextlib.contextmanager
def start_sandro(tmp_path: Path, extra_args=(), extra_env=None):
    runtime = tmp_path / "run"
    runtime.mkdir(mode=0o700)
    docs = tmp_path / "home" / "Documents"
    docs.mkdir(parents=True)
    config = tmp_path / "config" / "sandro"
    config.mkdir(parents=True)
    (config / "config.toml").write_text(
        f'allowed_roots = ["{docs}"]\nkeros_model = "off"\n', encoding="utf-8"
    )
    env = dict(os.environ)
    env.update(
        XDG_RUNTIME_DIR=str(runtime),
        XDG_STATE_HOME=str(tmp_path / "state"),
        XDG_CONFIG_HOME=str(tmp_path / "config"),
        HOME=str(tmp_path / "home"),
        LANG="C.UTF-8",
        LANGUAGE="",
        LC_ALL="",
        LC_MESSAGES="",
        # No system catalogue (ADR 0017) unless a test gives one.
        SANDRO_MANIFEST_DIR=str(tmp_path / "no-manifests"),
    )
    env.update(extra_env or {})
    env.pop("DISPLAY", None)
    env.pop("WAYLAND_DISPLAY", None)
    path = runtime / "vilna" / "sandro.sock"
    proc = subprocess.Popen(
        serve_command() + list(extra_args),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    deadline = time.monotonic() + 20
    while not path.exists():
        if proc.poll() is not None:
            err = proc.stderr.read().decode(errors="replace") if proc.stderr else ""
            pytest.fail(f"Sandro exited with {proc.returncode}: {err}")
        if time.monotonic() > deadline:
            proc.kill()
            pytest.fail("Sandro did not create its socket in 20 s")
        time.sleep(0.05)
    yield Sandro(path, docs, tmp_path / "state", proc, env)
    proc.terminate()
    try:
        proc.wait(5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(5)
    if proc.stderr:
        proc.stderr.close()


@pytest.fixture
def sandro(tmp_path: Path):
    with start_sandro(tmp_path) as h:
        yield h


@pytest.fixture
def with_agent(tmp_path: Path):
    """Sandro that asks a scripted window; the window answers what the test says."""
    agent_dir = tmp_path / "agent"
    agent_dir.mkdir()
    script = agent_dir / "window"
    script.write_text(AGENT.format(python=sys.executable), encoding="utf-8")
    script.chmod(0o700)
    agent = Agent(agent_dir)
    extra = ["--confirm-command", str(script)]
    with start_sandro(tmp_path, extra, {"SANDRO_TEST_AGENT": str(agent_dir)}) as h:
        yield h, agent


@pytest.fixture
def client(sandro: Sandro):
    c = Client(sandro.socket)
    yield c
    c.close()
