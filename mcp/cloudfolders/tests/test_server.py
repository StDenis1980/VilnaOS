# SPDX-License-Identifier: Apache-2.0
import io
import json
import subprocess

import pytest

from vilna_mcp_cloudfolders.server import TOOLS, Server, ToolFailure, check_arguments, to_command

R3 = {"remove_local_copy", "stop_syncing", "sync_build_folders"}


class FakeProgram:
    def __init__(self, answer=None, code=0, stdout=None):
        self.calls = []
        self.answer = answer if answer is not None else {"ok": True}
        self.code = code
        self.stdout = stdout

    def __call__(self, cmd, **kw):
        self.calls.append(cmd)
        out = self.stdout if self.stdout is not None else json.dumps(self.answer) + "\n"
        return subprocess.CompletedProcess(cmd, self.code, out, "")


def call(server, name, args=None):
    return server.handle(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": args or {}},
        }
    )["result"]


def test_only_r3_tools_pass_yes_and_are_marked_destructive():
    for tool in TOOLS:
        name = tool["name"]
        args = {}
        props = tool["inputSchema"]["properties"]
        if "folder" in props:
            args["folder"] = "Documents"
        if "gb" in props:
            args["gb"] = 10
        cmd = to_command(name, check_arguments(name, args))
        assert ("--yes" in cmd) == (name in R3), name
        assert tool["annotations"].get("destructiveHint", False) == (name in R3), name


def test_folder_can_never_become_an_option():
    cmd = to_command("keep_on_device", {"folder": "Documents"})
    assert cmd.index("--") < cmd.index("Documents")
    with pytest.raises(ToolFailure):
        check_arguments("keep_on_device", {"folder": "--yes"})


@pytest.mark.parametrize(
    "name,args",
    [
        ("set_cache_limit", {"gb": 0}),
        ("set_cache_limit", {"gb": 1.5}),
        ("set_cache_limit", {"gb": True}),
        ("set_cache_limit", {"gb": 10**9}),
        ("keep_on_device", {}),
        ("keep_on_device", {"folder": ""}),
        ("keep_on_device", {"folder": "a\nb"}),
        ("keep_on_device", {"folder": "x" * 5000}),
        ("keep_on_device", {"folder": "Docs", "extra": 1}),
        ("status", {"account": 5}),
    ],
)
def test_bad_arguments_never_reach_the_program(name, args):
    program = FakeProgram()
    result = call(Server(["p"], program), name, args)
    assert result["isError"] is True
    assert program.calls == []


def test_program_error_becomes_a_tool_error():
    program = FakeProgram({"error": "the person has to confirm it"}, code=1)
    result = call(Server(["p"], program), "show_on_demand", {"folder": "Docs"})
    assert result["isError"] and "confirm" in result["content"][0]["text"]


def test_garbage_from_the_program_is_an_error_not_a_crash():
    for stdout in ["", "not json", "[1,2]", "{" * 10000]:
        result = call(Server(["p"], FakeProgram(stdout=stdout, code=1)), "status")
        assert result["isError"] is True


def test_serve_survives_bad_lines():
    out = io.StringIO()
    lines = ["not json\n", "[]\n", json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}) + "\n"]
    Server(["p"], FakeProgram()).serve(io.StringIO("".join(lines)), out)
    answers = [json.loads(line) for line in out.getvalue().splitlines()]
    assert answers[-1] == {"jsonrpc": "2.0", "id": 2, "result": {}}
    assert len(answers) == 3
