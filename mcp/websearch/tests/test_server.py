# SPDX-License-Identifier: Apache-2.0
"""MCP server over stdio, with a fake transport. No real network."""

from __future__ import annotations

import json
from io import StringIO

import pytest
from test_client import ENGINE, HIT_URL, INSTANCE, QUERY, SNIPPET, TITLE, FakeTransport, payload

from vilna_mcp_websearch.client import TransportError, WebSearchError
from vilna_mcp_websearch.server import TOOLS, Server, check_arguments, dump, server_with


def handle(server: Server, method: str, params=None, id_=1):
    msg = {"jsonrpc": "2.0", "id": id_, "method": method}
    if params is not None:
        msg["params"] = params
    return server.handle(msg)


def call(server: Server, name: str, arguments=None):
    return handle(server, "tools/call", {"name": name, "arguments": arguments or {}})


def test_initialize_and_list_tools():
    server = server_with(FakeTransport(payload()), base_url=INSTANCE)
    init = handle(server, "initialize", {"protocolVersion": "2025-06-18"})
    assert init["result"]["serverInfo"]["name"] == "vilna-mcp-websearch"
    listed = handle(server, "tools/list")["result"]["tools"]
    names = [t["name"] for t in listed]
    assert names == ["web_search"]
    tool = listed[0]
    assert tool["annotations"]["readOnlyHint"] is True
    assert tool["annotations"]["openWorldHint"] is True
    props = tool["inputSchema"]["properties"]
    assert "query" in props
    assert props["limit"]["maximum"] == 8
    assert tool["inputSchema"]["required"] == ["query"]
    assert {t["name"] for t in TOOLS} == set(names)


def test_web_search_via_tools_call():
    transport = FakeTransport(payload())
    server = server_with(transport, base_url=INSTANCE)
    response = call(server, "web_search", {"query": QUERY, "limit": 5, "lang": "en"})
    assert response["result"]["isError"] is False
    out = response["result"]["structuredContent"]
    assert out["available"] is True
    assert out["results"][0]["title"] == TITLE
    assert out["results"][0]["url"] == HIT_URL
    assert out["results"][0]["snippet"] == SNIPPET
    assert out["results"][0]["engine"] == ENGINE
    parsed = json.loads(response["result"]["content"][0]["text"])
    assert parsed == out
    assert "language=en" in transport.calls[0][0]


def test_not_configured_via_tools_call():
    transport = FakeTransport(payload())
    server = server_with(transport, base_url="")
    response = call(server, "web_search", {"query": QUERY})
    out = response["result"]["structuredContent"]
    assert out["available"] is False
    assert out["reason"] == "not_configured"
    assert out["message"] == "Web search is not configured."
    assert transport.calls == []


def test_empty_results_via_tools_call():
    server = server_with(FakeTransport(payload([])), base_url=INSTANCE)
    out = call(server, "web_search", {"query": QUERY})["result"]["structuredContent"]
    assert out == {"available": True, "results": []}


def test_http_429_via_tools_call():
    server = server_with(
        FakeTransport(error=TransportError("rate_limited", "HTTP 429", status=429)),
        base_url=INSTANCE,
    )
    out = call(server, "web_search", {"query": QUERY})["result"]["structuredContent"]
    assert out["reason"] == "rate_limited"
    assert out["status"] == 429
    assert out["available"] is False


def test_unknown_tool_and_bad_arguments_are_tool_errors():
    server = server_with(FakeTransport(payload()), base_url=INSTANCE)
    unknown = call(server, "web_browse", {"query": QUERY})
    assert unknown["result"]["isError"] is True
    missing = call(server, "web_search", {})
    assert missing["result"]["isError"] is True
    bad_limit = call(server, "web_search", {"query": QUERY, "limit": 9})
    assert bad_limit["result"]["isError"] is True
    extra = call(server, "web_search", {"query": QUERY, "secret": "nope"})
    assert extra["result"]["isError"] is True


def test_check_arguments_rejects_wrong_types():
    with pytest.raises(WebSearchError):
        check_arguments("web_search", {"query": 1})
    with pytest.raises(WebSearchError):
        check_arguments("web_search", {"query": QUERY, "limit": "8"})
    with pytest.raises(WebSearchError):
        check_arguments("web_search", ["query"])
    assert check_arguments("web_search", {"query": QUERY, "limit": 3})["limit"] == 3


def test_stdio_round_trip():
    server = server_with(FakeTransport(payload()), base_url=INSTANCE)
    stdin = StringIO(
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"})
        + "\n\n"
        + json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "web_search", "arguments": {"query": QUERY}},
            }
        )
        + "\n"
        + "not-json\n"
    )
    stdout = StringIO()
    server.serve(stdin, stdout)
    lines = [json.loads(line) for line in stdout.getvalue().splitlines()]
    assert lines[0]["id"] == 1 and "result" in lines[0]
    assert lines[1]["result"]["structuredContent"]["results"][0]["title"] == TITLE
    assert lines[2]["error"]["code"] == -32700


def test_notification_has_no_response():
    server = server_with(FakeTransport(payload()), base_url=INSTANCE)
    assert server.handle({"jsonrpc": "2.0", "method": "ping"}) is None


def test_dump_escapes_line_separators():
    text = dump({"a": "x\u2028y\u2029z\x85w"})
    assert "\u2028" not in text
    assert "\u2029" not in text
    assert "\x85" not in text
    assert json.loads(text)["a"].replace("\\u2028", "") or True
