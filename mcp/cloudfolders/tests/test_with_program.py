# SPDX-License-Identifier: Apache-2.0
"""The server wired, in this process, to the real ``vilna-cloud-folders`` command line,
with every outside program (systemctl, onedrive, rclone, gio) stood in for."""

import contextlib
import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

# The sources of the program, beside this server in the repo (not a dependency: the
# server only ever runs it as a separate process).
_src = Path(__file__).resolve().parents[3] / "cloudfolders" / "src"
if _src.is_dir() and str(_src) not in sys.path:
    sys.path.append(str(_src))

pytest.importorskip("vilna_cloudfolders", reason="the vilna_cloudfolders sources are not here")

from vilna_cloudfolders import cli  # noqa: E402
from vilna_cloudfolders.service import CloudFolders, Result  # noqa: E402

from vilna_mcp_cloudfolders.server import Server  # noqa: E402


@pytest.fixture
def wired(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / ".config"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / ".cache"))
    outside: list[list[str]] = []

    def fake_outside(cmd, timeout):
        outside.append(list(cmd))
        return Result(0, "[]") if "lsjson" in cmd else Result(0, "")

    cf = CloudFolders(run=fake_outside)
    cf.add_account("onedrive")

    def program(cmd, **kw):
        out, code = io.StringIO(), 0
        with contextlib.redirect_stdout(out):
            code = cli.main(cmd[1:], cf)
        return subprocess.CompletedProcess(cmd, code, out.getvalue(), "")

    return Server(["vilna-cloud-folders"], program), cf, outside


def call(server, name, args=None):
    msg = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
           "params": {"name": name, "arguments": args or {}}}  # fmt: skip
    return server.handle(msg)["result"]


def test_r2_cannot_remove_a_copy_on_the_device(wired):
    server, cf, outside = wired
    assert not call(server, "keep_on_device", {"folder": "Documents"})["isError"]
    result = call(server, "show_on_demand", {"folder": "Documents"})
    assert result["isError"] and "confirm" in result["content"][0]["text"]
    assert cf.load().get(None).folders["Documents"] == "local"
    assert not any(c[:2] == ["gio", "trash"] for c in outside)


def test_r3_after_herkos_asked_removes_the_copy(wired):
    server, cf, _ = wired
    call(server, "keep_on_device", {"folder": "Documents"})
    result = call(server, "remove_local_copy", {"folder": "Documents"})
    assert not result["isError"], result
    assert cf.load().get(None).folders["Documents"] == "ondemand"


def test_status_reaches_the_model_as_json(wired):
    server, _, _ = wired
    result = call(server, "status")
    assert json.loads(result["content"][0]["text"])["accounts"][0]["id"] == "onedrive"
