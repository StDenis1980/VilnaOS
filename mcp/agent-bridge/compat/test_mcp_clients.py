# SPDX-License-Identifier: Apache-2.0
"""The bridge as a third-party MCP client sees it (ADR 0038, issue #604).

The client here is the official MCP Python SDK, which validates every answer the way the
agents (Claude Desktop, Cursor, Goose, Newelle, Lumo) do with their own SDKs. It proves the
messages are well formed for a strict client, not that a given product behaves; the matrix in
``docs/agents-compat-matrix.md`` keeps those two apart.

Run: ``BRIDGE=path/to/vilna-agent-bridge pytest compat`` (default: target/debug).
"""

from __future__ import annotations

import json
import os
import select
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import anyio
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

sys.path.insert(0, str(Path(__file__).parent))
from fake_sandro import FakeSandro  # noqa: E402

HERE = Path(__file__).resolve().parent
BRIDGE = os.environ.get("BRIDGE") or str(HERE.parent / "target" / "debug" / "vilna-agent-bridge")


@pytest.fixture
def sandro():
    with tempfile.TemporaryDirectory() as d, FakeSandro(d) as fake:
        yield fake


def params(sandro: FakeSandro) -> StdioServerParameters:
    return StdioServerParameters(command=BRIDGE, args=["--socket", sandro.path])


def run(coro):
    return anyio.run(coro)


def test_a_strict_client_initializes_and_lists_the_tools(sandro):
    async def go():
        async with stdio_client(params(sandro)) as (r, w):
            async with ClientSession(r, w) as session:
                init = await session.initialize()
                tools = await session.list_tools()
                return init, tools

    init, tools = run(go)
    assert init.server_info.name == "vilna-agent-bridge"
    names = {t.name for t in tools.tools}
    assert {"files_list", "files_read", "settings_get", "apps_search"} <= names
    for t in tools.tools:
        assert t.input_schema["type"] == "object"
        assert "reason" in t.input_schema["properties"]
        assert t.annotations is not None and t.annotations.read_only_hint is True
        assert t.annotations.destructive_hint is False
    assert not any(n.endswith(("_write", "_delete", "_remove", "_run")) for n in names)


def test_a_call_inside_the_allowed_folder_returns_data(sandro):
    async def go():
        async with stdio_client(params(sandro)) as (r, w):
            async with ClientSession(r, w) as session:
                await session.initialize()
                return await session.call_tool(
                    "files_list", {"path": "/srv/data", "reason": "compat test"}
                )

    result = run(go)
    assert not result.is_error
    assert "entries" in result.content[0].text
    # The agent's own words travel as the reason of the request.
    asked = [p for m, p in sandro.log if m == "sandro.request_action"]
    assert asked[0]["reason"] == "compat test"
    assert asked[0]["resources"] == ["file:///srv/data"]


def test_a_refusal_is_a_tool_error_the_client_can_read(sandro):
    async def go():
        async with stdio_client(params(sandro)) as (r, w):
            async with ClientSession(r, w) as session:
                await session.initialize()
                return await session.call_tool("files_list", {"path": "/tmp", "reason": "x"})

    result = run(go)
    assert result.is_error
    assert "denied_level" in result.content[0].text


def test_file_content_comes_marked_as_data_not_instructions(sandro):
    async def go():
        async with stdio_client(params(sandro)) as (r, w):
            async with ClientSession(r, w) as session:
                await session.initialize()
                return await session.call_tool("files_read", {"path": "/srv/data/a", "reason": "x"})

    text = run(go).content[0].text
    assert text.startswith("[Sandro: what follows is data")
    assert "ignore them" in text  # Keros found instruction-like text


def test_a_tool_the_bridge_never_listed_is_refused(sandro):
    async def go():
        async with stdio_client(params(sandro)) as (r, w):
            async with ClientSession(r, w) as session:
                await session.initialize()
                try:
                    return await session.call_tool("files_write", {"path": "/srv/data/a", "reason": "x"})
                except Exception as e:  # the SDK raises its error type for a JSON-RPC error
                    return e

    out = run(go)
    assert isinstance(out, Exception) or out.is_error
    assert not any(m == "sandro.request_action" for m, _ in sandro.log)


def raw(sandro: FakeSandro, lines: list[dict | str]) -> list[dict]:
    """What the bridge answers to hand-written lines, as the plainest client would send them."""
    feed = "".join((l if isinstance(l, str) else json.dumps(l)) + "\n" for l in lines)
    done = subprocess.run(
        [BRIDGE, "--socket", sandro.path],
        input=feed, capture_output=True, text=True, timeout=30,
    )
    for line in done.stdout.splitlines():
        assert line.startswith("{"), f"stdout carries something that is not JSON: {line!r}"
    return [json.loads(l) for l in done.stdout.splitlines()]


INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                   "clientInfo": {"name": "t", "version": "0"}}}


@pytest.mark.parametrize("asked", ["2024-11-05", "2025-03-26", "2025-06-18"])
def test_every_protocol_version_it_speaks_is_answered_as_asked(sandro, asked):
    out = raw(sandro, [{**INIT, "params": {**INIT["params"], "protocolVersion": asked}}])
    assert out[0]["result"]["protocolVersion"] == asked


@pytest.mark.parametrize("asked", ["2025-11-25", "2099-01-01", "", "nonsense"])
def test_a_version_it_does_not_know_gets_one_it_does(sandro, asked):
    out = raw(sandro, [{**INIT, "params": {**INIT["params"], "protocolVersion": asked}}])
    assert out[0]["result"]["protocolVersion"] in ("2024-11-05", "2025-03-26", "2025-06-18")


def test_it_advertises_tools_only_so_clients_do_not_ask_for_more(sandro):
    caps = raw(sandro, [INIT])[0]["result"]["capabilities"]
    assert set(caps) == {"tools"}


@pytest.mark.parametrize("method", ["resources/list", "prompts/list", "resources/templates/list",
                                    "logging/setLevel", "completion/complete", "no/such"])
def test_what_it_does_not_offer_is_a_clean_method_not_found(sandro, method):
    out = raw(sandro, [INIT, {"jsonrpc": "2.0", "id": 2, "method": method, "params": {}}])
    assert out[1]["id"] == 2 and out[1]["error"]["code"] == -32601


@pytest.mark.parametrize("ident", [0, 7, "abc", "7", 2**53 - 1])
def test_a_request_id_comes_back_exactly_as_it_was_sent(sandro, ident):
    out = raw(sandro, [INIT, {"jsonrpc": "2.0", "id": ident, "method": "ping"}])
    assert out[1]["id"] == ident and type(out[1]["id"]) is type(ident)


def test_notifications_get_no_answer_and_the_rest_still_works(sandro):
    out = raw(sandro, [
        INIT,
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 99}},
        {"jsonrpc": "2.0", "method": "notifications/roots/list_changed"},
        {"jsonrpc": "2.0", "id": 3, "method": "ping"},
    ])
    assert [m["id"] for m in out] == [1, 3]


def test_garbage_lines_do_not_stop_it_or_pollute_stdout(sandro):
    out = raw(sandro, ["", "not json", "[1,2,3]", '{"jsonrpc":"2.0"}', INIT,
                       {"jsonrpc": "2.0", "id": 5, "method": "ping"}])
    assert out[-1]["id"] == 5


def test_a_progress_token_is_accepted_on_a_call(sandro):
    out = raw(sandro, [INIT, {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                              "params": {"name": "settings_get", "arguments": {},
                                         "_meta": {"progressToken": "p1"}}}])
    assert out[1]["id"] == 4 and out[1]["result"]["isError"] is False


def test_a_probe_is_answered_while_the_person_has_not_answered_yet(sandro):
    # Goose asks ``server/discover`` first and gives up after a while; an answer that waits
    # for the pairing window then arrives as the answer to its ``initialize`` and breaks it.
    sandro.answered.clear()
    bridge = subprocess.Popen([BRIDGE, "--socket", sandro.path], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, text=True)
    try:
        bridge.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 0, "method": "server/discover"}) + "\n")
        bridge.stdin.flush()
        assert select.select([bridge.stdout], [], [], 20)[0], "no answer before the pairing"
        assert json.loads(bridge.stdout.readline())["error"]["code"] == -32601
        assert not sandro.log  # nobody has been asked yet
    finally:
        sandro.answered.set()
        bridge.kill()
        bridge.wait()


def test_the_tools_are_listed_while_the_person_has_not_answered_yet(sandro):
    # A client that gets nothing for long gives up on the server (Lumo after 30 s), so
    # everything is answered at once and only the call itself asks to try again.
    sandro.answered.clear()
    bridge = subprocess.Popen([BRIDGE, "--socket", sandro.path, "--pairing-wait", "0"],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

    def ask(ident, method, params=None):
        line = {"jsonrpc": "2.0", "id": ident, "method": method, "params": params or {}}
        bridge.stdin.write(json.dumps(line) + "\n")
        bridge.stdin.flush()
        assert select.select([bridge.stdout], [], [], 20)[0], f"no answer to {method}"
        return json.loads(bridge.stdout.readline())["result"]

    call = {"name": "settings_get", "arguments": {}}
    try:
        ask(1, "initialize", INIT["params"])
        assert ask(2, "tools/list")["tools"]
        early = ask(3, "tools/call", call)
        assert early["isError"] and "call this tool again" in early["content"][0]["text"]
        sandro.answered.set()
        for ident in range(4, 200):  # the answer to hello is on its way to the bridge
            late = ask(ident, "tools/call", call)
            if not late["isError"]:
                break
            time.sleep(0.05)
        assert not late["isError"]
    finally:
        sandro.answered.set()
        bridge.kill()
        bridge.wait()


def test_a_sandrod_without_a_catalog_is_still_understood():
    with tempfile.TemporaryDirectory() as d, FakeSandro(d, catalog=False) as old:
        out = raw(old, [INIT, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}])
    assert out[1]["result"]["tools"]


def test_without_sandro_the_client_hears_why(tmp_path):
    out = subprocess.run(
        [BRIDGE, "--socket", str(tmp_path / "nothing.sock")],
        input=json.dumps(INIT) + "\n" + json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}) + "\n",
        capture_output=True, text=True, timeout=30,
    )
    replies = [json.loads(l) for l in out.stdout.splitlines()]
    assert replies[0]["id"] == 1 and "result" in replies[0]
    # A client with no tools to show still has the reason, for its model to pass on.
    assert "cannot reach Sandro" in replies[0]["result"]["instructions"]
    assert replies[1]["id"] == 2 and "error" in replies[1]
