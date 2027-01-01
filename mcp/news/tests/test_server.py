# SPDX-License-Identifier: Apache-2.0
"""MCP server over stdio: tools, arguments, fake transport. No real network."""

from __future__ import annotations

import json
from io import StringIO

import pytest
from test_client import (
    LINK_A,
    RIVER,
    RIVER_URL,
    TITLE_A,
    FakeTransport,
    rss_feed,
    rss_item,
)

from vilna_mcp_news.catalog import builtin_sources
from vilna_mcp_news.client import NewsError, TransportError
from vilna_mcp_news.server import TOOLS, Server, check_arguments, dump, server_with


def handle(server: Server, method: str, params: dict | None = None, id_: int = 1) -> dict:
    msg = {"jsonrpc": "2.0", "id": id_, "method": method, "params": params or {}}
    response = server.handle(msg)
    assert response is not None
    return response


def test_initialize_and_list_tools():
    server = server_with(FakeTransport(), sources=builtin_sources())
    init = handle(server, "initialize", {"protocolVersion": "2025-06-18"})
    assert init["result"]["serverInfo"]["name"] == "vilna-mcp-news"
    listed = handle(server, "tools/list")
    names = [t["name"] for t in listed["result"]["tools"]]
    assert names == ["news_sources", "news_headlines"]
    assert {t["name"] for t in TOOLS} == set(names)


def test_only_the_headlines_are_marked_as_going_out():
    server = server_with(FakeTransport(), sources=builtin_sources())
    tools = handle(server, "tools/list")["result"]["tools"]
    assert {t["name"]: t["annotations"]["openWorldHint"] for t in tools} == {
        "news_sources": False,
        "news_headlines": True,
    }


def test_news_sources_via_tools_call():
    server = server_with(FakeTransport(), sources=builtin_sources())
    response = handle(
        server,
        "tools/call",
        {"name": "news_sources", "arguments": {"language": "en"}},
    )
    out = response["result"]["structuredContent"]
    assert out["available"] is True
    assert out["sources"][0]["id"] == RIVER
    assert "url" not in out["sources"][0]


def test_news_headlines_via_tools_call():
    transport = FakeTransport({RIVER_URL: rss_feed(rss_item(TITLE_A, LINK_A))})
    server = server_with(transport, sources=builtin_sources())
    response = handle(
        server,
        "tools/call",
        {
            "name": "news_headlines",
            "arguments": {
                "source_ids": [RIVER],
                "limit": 5,
                "timezone": "Europe/Madrid",
            },
        },
    )
    assert response["result"]["isError"] is False
    out = response["result"]["structuredContent"]
    assert out["headlines"][0]["title"] == TITLE_A
    assert out["headlines"][0]["time"] == "2027-03-10T14:00:00+01:00"
    parsed = json.loads(response["result"]["content"][0]["text"])
    assert parsed == out


def test_unknown_tool_and_bad_arguments_are_tool_errors():
    server = server_with(FakeTransport(), sources=builtin_sources())
    unknown = handle(server, "tools/call", {"name": "news_body", "arguments": {}})
    assert unknown["result"]["isError"] is True
    missing = handle(server, "tools/call", {"name": "news_headlines", "arguments": {}})
    assert missing["result"]["isError"] is True
    assert "source_ids" in missing["result"]["content"][0]["text"]
    extra = handle(
        server,
        "tools/call",
        {"name": "news_headlines", "arguments": {"source_ids": [RIVER], "body": True}},
    )
    assert extra["result"]["isError"] is True


def test_limit_over_twenty_is_rejected_by_the_schema():
    server = server_with(FakeTransport(), sources=builtin_sources())
    response = handle(
        server,
        "tools/call",
        {"name": "news_headlines", "arguments": {"source_ids": [RIVER], "limit": 21}},
    )
    assert response["result"]["isError"] is True


def test_stdio_round_trip():
    transport = FakeTransport({RIVER_URL: rss_feed(rss_item(TITLE_A, LINK_A))})
    server = server_with(transport, sources=builtin_sources())
    request = dump(
        {
            "jsonrpc": "2.0",
            "id": 7,
            "method": "tools/call",
            "params": {"name": "news_sources", "arguments": {"language": "en"}},
        }
    )
    stdin = StringIO(request + "\n")
    stdout = StringIO()
    server.serve(stdin, stdout)
    lines = [line for line in stdout.getvalue().splitlines() if line]
    assert len(lines) == 1
    reply = json.loads(lines[0])
    assert reply["id"] == 7
    assert reply["result"]["structuredContent"]["sources"][0]["id"] == RIVER


def test_invalid_json_is_a_parse_error():
    server = server_with(FakeTransport(), sources=builtin_sources())
    stdin = StringIO("{not json\n")
    stdout = StringIO()
    server.serve(stdin, stdout)
    reply = json.loads(stdout.getvalue())
    assert reply["error"]["code"] == -32700


def test_notification_has_no_reply():
    server = server_with(FakeTransport(), sources=builtin_sources())
    assert server.handle({"jsonrpc": "2.0", "method": "ping"}) is None


def test_network_error_is_honest_structured_content():
    transport = FakeTransport(errors={RIVER_URL: TransportError("no_network", "down")})
    server = server_with(transport, sources=builtin_sources())
    response = handle(
        server,
        "tools/call",
        {"name": "news_headlines", "arguments": {"source_ids": [RIVER]}},
    )
    out = response["result"]["structuredContent"]
    assert out["available"] is False
    assert out["reason"] == "no_network"


def test_check_arguments_rejects_a_non_object():
    with pytest.raises(NewsError, match="object"):
        check_arguments("news_sources", [])
