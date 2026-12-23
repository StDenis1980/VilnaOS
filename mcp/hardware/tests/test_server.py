# SPDX-License-Identifier: Apache-2.0
import io
import json
from pathlib import Path

import pytest

from vilna_mcp_hardware import server
from vilna_mcp_hardware.server import HardwareError, Server, check_arguments


def ask(srv: Server, method: str, params=None, id_=1):
    return srv.handle({"jsonrpc": "2.0", "id": id_, "method": method, "params": params or {}})


def test_the_tools_are_listed_and_read_only(tmp_path: Path):
    tools = ask(Server(tmp_path), "tools/list")["result"]["tools"]
    assert {t["name"] for t in tools} == {
        "hardware_report",
        "hardware_network",
        "hardware_health",
        "hardware_now",
        "hardware_services",
        "hardware_doctor",
    }
    assert all(t["annotations"]["readOnlyHint"] for t in tools)


def test_a_call_returns_structured_content(tmp_path: Path):
    out = ask(Server(tmp_path), "tools/call", {"name": "hardware_network", "arguments": {}})[
        "result"
    ]
    assert out["isError"] is False and out["structuredContent"]["adapters"] == []


@pytest.mark.parametrize("args", [{"x": 1}, [], "x", 3, None])
def test_arguments_other_than_none_are_refused(args):
    with pytest.raises(HardwareError):
        check_arguments("hardware_report", args)


def test_an_unknown_tool_is_an_error_result(tmp_path: Path):
    out = ask(Server(tmp_path), "tools/call", {"name": "format_disk"})["result"]
    assert out["isError"] is True


def test_one_bad_line_does_not_end_the_server(tmp_path: Path):
    stdin = io.StringIO('not json\n{"jsonrpc":"2.0","id":2,"method":"ping"}\n')
    stdout = io.StringIO()
    Server(tmp_path).serve(stdin, stdout)
    lines = [json.loads(line) for line in stdout.getvalue().splitlines()]
    assert lines[0]["error"]["code"] == -32700 and lines[1]["result"] == {}


def test_main_runs_on_an_empty_input(monkeypatch, tmp_path: Path):
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    assert server.main(["--root", str(tmp_path)]) == 0
