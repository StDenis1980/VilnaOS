# SPDX-License-Identifier: Apache-2.0
import io
import json

import pytest

from vilna_mcp_speedtest import server
from vilna_mcp_speedtest.client import Client
from vilna_mcp_speedtest.server import Server, SpeedtestError, check_arguments


def ask(srv, method, params=None, id_=1):
    return srv.handle({"jsonrpc": "2.0", "id": id_, "method": method, "params": params or {}})


def srv():
    return Server(Client("", env={}))


def test_the_tool_is_listed_and_takes_no_arguments():
    (tool,) = ask(srv(), "tools/list")["result"]["tools"]
    assert tool["name"] == "speedtest_run"
    assert tool["inputSchema"]["properties"] == {}


def test_a_call_without_a_server_is_a_result_not_an_error():
    out = ask(srv(), "tools/call", {"name": "speedtest_run", "arguments": {}})["result"]
    assert out["isError"] is False and out["structuredContent"]["available"] is False


@pytest.mark.parametrize("args", [{"url": "https://evil.example"}, [], "x", 3, None])
def test_arguments_are_refused_so_the_model_cannot_choose_a_host(args):
    with pytest.raises(SpeedtestError):
        check_arguments("speedtest_run", args)


def test_an_unknown_tool_is_an_error_result():
    assert ask(srv(), "tools/call", {"name": "format_disk"})["result"]["isError"] is True


def test_one_bad_line_does_not_end_the_server():
    stdin = io.StringIO('not json\n{"jsonrpc":"2.0","id":2,"method":"ping"}\n')
    stdout = io.StringIO()
    srv().serve(stdin, stdout)
    lines = [json.loads(line) for line in stdout.getvalue().splitlines()]
    assert lines[0]["error"]["code"] == -32700 and lines[1]["result"] == {}


def test_main_runs_on_an_empty_input(monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    assert server.main([]) == 0
