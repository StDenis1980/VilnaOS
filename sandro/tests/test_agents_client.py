# SPDX-License-Identifier: GPL-3.0-or-later
"""The person's side of ADR 0038: ``sandro.agents*`` through the client and the CLI.

Sandro-lite does not know these methods (only the system service does), so a
small fake server answers them.
"""

import json
import socket
import threading

import pytest

from sandro import PROTOCOL_VERSION
from sandro.cli import main
from sandro.client import SandroClient, SandroError


@pytest.fixture
def fake(tmp_path, monkeypatch):
    path = tmp_path / "sandro.sock"
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(path))
    server.listen(4)
    state = {
        "enabled": False,
        "agents": [
            {"id": "a1", "name": "Cursor", "kind": "native", "cloud": True, "profile": "observer"}
        ],
    }
    seen: list[tuple[str, dict]] = []

    def answer(method, params):
        seen.append((method, params))
        if method == "sandro.hello":
            return {"protocol": PROTOCOL_VERSION}
        if method == "sandro.agents":
            return dict(state)
        if method == "sandro.agents.enable":
            state["enabled"] = params["enabled"]
            return {"enabled": params["enabled"], "code": "done"}
        if method == "sandro.agents.revoke":
            before = len(state["agents"])
            state["agents"] = [a for a in state["agents"] if a["id"] != params["id"]]
            return {"revoked": len(state["agents"]) != before}
        if method == "sandro.agents.set":
            state["agents"][0]["cloud"] = params["cloud"]
            return {"id": params["id"], "cloud": params["cloud"]}
        raise AssertionError(method)

    def serve():
        while True:
            try:
                conn, _ = server.accept()
            except OSError:
                return
            with conn, conn.makefile("rwb") as f:
                for line in f:
                    msg = json.loads(line)
                    reply = {
                        "jsonrpc": "2.0",
                        "id": msg["id"],
                        "result": answer(msg["method"], msg["params"]),
                    }
                    f.write(json.dumps(reply).encode() + b"\n")
                    f.flush()

    threading.Thread(target=serve, daemon=True).start()
    monkeypatch.setenv("SANDRO_SOCKET", str(path))
    yield path, state, seen
    server.close()


def test_client_turns_the_door_and_edits_one_agent(fake):
    path, state, _ = fake
    with SandroClient.connect(path) as c:
        assert c.agents()["enabled"] is False
        assert c.set_agents_enabled(True)["code"] == "done"
        assert c.agents()["enabled"] is True
        c.set_agent_cloud("a1", False)
        assert c.agents()["agents"][0]["cloud"] is False
        assert c.revoke_agent("a1")["revoked"] is True
        assert c.agents()["agents"] == []


def test_cli_lists_and_changes(fake, capsys):
    _, state, _ = fake
    assert main(["agents", "list"]) == 0
    out = capsys.readouterr().out
    assert "agents: off" in out and "Cursor" in out and "cloud" in out
    assert main(["agents", "enable"]) == 0
    assert state["enabled"] is True
    assert main(["agents", "where", "a1", "local"]) == 0
    assert state["agents"][0]["cloud"] is False
    assert main(["agents", "revoke", "a1"]) == 0
    assert main(["agents", "revoke", "a1"]) == 1  # already gone
    assert main(["agents", "disable"]) == 0
    assert state["enabled"] is False


def test_cli_says_when_the_service_is_missing(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SANDRO_SOCKET", str(tmp_path / "none.sock"))
    assert main(["agents", "list"]) == 1
    assert "system service" in capsys.readouterr().err


def test_sandro_error_is_printed(fake, monkeypatch, capsys):
    def boom(_client):
        raise SandroError(-32010, "agents are off")

    from sandro import cli

    assert cli._agents_call(boom) is None
    assert "agents are off" in capsys.readouterr().err
