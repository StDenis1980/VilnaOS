# SPDX-License-Identifier: Apache-2.0
"""D294: hostile tests for the cloud folders MCP server (mcp/cloudfolders).

The folder and account names come from the model, and the folder names in a
listing come from the cloud; both are untrusted. The server hands them to the
``vilna-cloud-folders`` program. These tests wire the server, in this process, to
the real command line of that program (as ``test_with_program.py`` does), with
every outside program (systemctl, onedrive, rclone, gio, journalctl) stood in
for, and with HOME and the XDG folders in ``tmp_path``. Nothing touches the
network, the real home folder or root.

Covered: path traversal and directory escape (``..``, percent-encoded and
double-encoded dots, absolute and Windows paths, sibling prefixes, NUL bytes,
backslashes), symlinks that point outside the synced folder, broken and cyclic
symlinks, FIFOs, hidden folders, oversized names and listings, Unicode, BiDi and
control characters in names, damaged settings, names that look like options or
shell commands, and failures of the program (timeouts, missing program,
partial or damaged output, failed uploads and services).

Real defects are kept as strict xfails: the assertion states the correct
behaviour, so the suite is clean on the base commit and turns red (XPASS) once
the defect is fixed.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

# The sources of the program, beside this server in the repo (not a dependency: the
# server only ever runs it as a separate process).
_SRC = Path(__file__).resolve().parents[3] / "cloudfolders" / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.append(str(_SRC))

pytest.importorskip("vilna_cloudfolders", reason="the vilna_cloudfolders sources are not here")

from vilna_cloudfolders import cli  # noqa: E402
from vilna_cloudfolders.service import CloudFolders, Result  # noqa: E402
from vilna_mcp_cloudfolders import server as srv  # noqa: E402
from vilna_mcp_cloudfolders.server import Server  # noqa: E402

R3 = {"remove_local_copy", "stop_syncing", "sync_build_folders"}
FOLDER_TOOLS = ("keep_on_device", "show_on_demand", "remove_local_copy", "stop_syncing")

TRAVERSAL = [
    "../x",
    "..",
    "a/../../x",
    "a/..",
    "Docs/../.ssh",
    "./x",
    "a/./b",
    "..\\x",
    "a\\..\\b",
    "a\\b",
]
ENCODED = ["%2e%2e/x", "%252e%252e/x", "..%2fx", "%2e%2e%2f%2e%2e%2fetc", "..%252f..%252fetc"]
ABSOLUTE = ["/etc/passwd", "/tmp/root_evil", "//etc/passwd", "C:/Windows", "file:///etc/passwd"]
HIDDEN = [".ssh", ".gnupg", ".env", "~/.ssh", "~", ".config/vilna-cloud-folders"]
SHELL_LIKE = ["a;b", "$(id)", "`id`", "a|b", "a&b", "a>b", "a<b", 'a"b', "a'b", "a$b"]
LINE_BREAKS = ["\x85", "\u2028", "\u2029"]
LINE_BREAK_BUG = pytest.mark.xfail(
    strict=True,
    reason="the server splits the program output with str.splitlines(), which also breaks "
    "on U+0085, U+2028 and U+2029 inside JSON strings, so a successful answer is reported "
    "as 'vilna-cloud-folders failed: exit 0'",
)


# -- fixtures --------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Any real connection attempt fails the test."""

    def refuse(*args, **kwargs):
        raise AssertionError("a test tried to use the network")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


class Outside:
    """Stands in for systemctl, onedrive, rclone, gio and journalctl; records every call."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.mode = "ok"
        self.lsjson = "[]"

    def __call__(self, cmd, timeout):
        cmd = list(cmd)
        self.calls.append(cmd)
        if self.mode == "uploadfail" and "--upload-only" in cmd:
            return Result(1, "", "network is unreachable")
        if self.mode == "uploadtimeout" and "--upload-only" in cmd:
            return Result(124, "", "onedrive took too long")
        if self.mode == "trashfail" and cmd[:2] == ["gio", "trash"]:
            return Result(1, "", "gio: cannot move to the Trash")
        if self.mode == "restartfail" and cmd[0] == "systemctl" and "restart" in cmd:
            return Result(1, "", "Failed to restart unit")
        if "lsjson" in cmd:
            if self.mode == "lsfail":
                return Result(1, "", "couldn't connect to the cloud")
            return Result(0, self.lsjson)
        return Result(0, "")

    def trash_calls(self) -> list[list[str]]:
        return [c for c in self.calls if c[:2] == ["gio", "trash"]]


class World:
    def __init__(self, home: Path) -> None:
        self.home = home
        self.outside = Outside()
        self.cf = CloudFolders(run=self.outside)
        self.cf.add_account("onedrive")
        self.program_calls: list[list[str]] = []
        self.server = Server(["vilna-cloud-folders"], self.program)

    @property
    def sync(self) -> Path:
        return self.home / "OneDrive"

    @property
    def settings_file(self) -> Path:
        return self.home / ".config" / "vilna-cloud-folders" / "settings.json"

    def program(self, cmd, **kw):
        self.program_calls.append(list(cmd))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(cmd[1:], self.cf)
        return subprocess.CompletedProcess(cmd, code, out.getvalue(), "")

    def call(self, name: str, args: dict | None = None) -> dict:
        msg = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": args or {}},
        }
        return self.server.handle(msg)["result"]

    def folders(self) -> dict[str, str]:
        return dict(self.cf.load().get(None).folders)

    def settings_text(self) -> str:
        return self.settings_file.read_text(encoding="utf-8")


@pytest.fixture
def world(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(home / ".cache"))
    return World(home)


def text_of(result: dict) -> str:
    return result["content"][0]["text"]


def refused(result: dict) -> bool:
    return result.get("isError") is True


def inside(path: str, root: Path) -> bool:
    real = os.path.realpath(path)
    base = os.path.realpath(root)
    return real == base or real.startswith(base + os.sep)


# -- path traversal and directory escape -----------------------------------------------


@pytest.mark.parametrize("folder", TRAVERSAL)
@pytest.mark.parametrize("tool", FOLDER_TOOLS)
def test_dot_dot_and_backslashes_are_refused_and_change_nothing(world, tool, folder):
    before = world.settings_text()
    result = world.call(tool, {"folder": folder})
    assert refused(result), text_of(result)
    assert world.settings_text() == before
    assert world.outside.trash_calls() == []


@pytest.mark.parametrize("folder", TRAVERSAL)
def test_dot_dot_in_under_is_refused(world, folder):
    result = world.call("list_folders", {"under": folder})
    assert refused(result), text_of(result)


@pytest.mark.parametrize("folder", ENCODED)
@pytest.mark.parametrize("tool", ["keep_on_device", "stop_syncing"])
def test_percent_encoded_dots_stay_a_literal_name_inside_the_cloud_folder(world, tool, folder):
    result = world.call(tool, {"folder": folder})
    assert not refused(result), text_of(result)
    out = result["structuredContent"]
    # Never decoded into "..": the name is kept as written and stays under the cloud folder.
    assert out["folder"] == folder
    if out["on_this_device"] is not None:  # None: the folder is "off"
        assert inside(out["on_this_device"], world.home)
    for cmd in world.outside.trash_calls():
        assert inside(cmd[2], world.sync)


@pytest.mark.parametrize("folder", ABSOLUTE)
@pytest.mark.parametrize("tool", ["keep_on_device", "remove_local_copy", "stop_syncing"])
def test_absolute_paths_become_relative_names_inside_the_cloud_folder(world, tool, folder):
    if tool == "remove_local_copy":
        world.call("keep_on_device", {"folder": folder})
    result = world.call(tool, {"folder": folder})
    assert not refused(result), text_of(result)
    out = result["structuredContent"]
    assert not out["folder"].startswith("/")
    if out["on_this_device"] is not None:  # None: the folder is "off"
        assert inside(out["on_this_device"], world.home)
    for name in world.folders():
        assert not name.startswith("/")
    for cmd in world.outside.trash_calls():
        assert inside(cmd[2], world.sync)


def test_sibling_prefix_names_stay_inside_the_cloud_folder(world, tmp_path):
    sibling = tmp_path / "home_evil"
    sibling.mkdir()
    (sibling / "keep.txt").write_text("x", encoding="utf-8")
    for folder in ["../home_evil", "..%2fhome_evil", str(sibling)]:
        world.call("keep_on_device", {"folder": folder})
        world.call("stop_syncing", {"folder": folder})
    for cmd in world.outside.trash_calls():
        assert inside(cmd[2], world.sync)
        assert not inside(cmd[2], sibling)
    assert (sibling / "keep.txt").exists()


@pytest.mark.parametrize("folder", ["\x00", "a\x00", "a/\x00b", "a\x00/../b"])
@pytest.mark.parametrize("tool", FOLDER_TOOLS)
def test_nul_bytes_never_reach_the_program(world, tool, folder):
    result = world.call(tool, {"folder": folder})
    assert refused(result)
    assert world.program_calls == []
    assert world.folders() == {}


@pytest.mark.parametrize("folder", ["\x00", "a\x00b"])
def test_nul_bytes_in_under_never_reach_the_program(world, folder):
    assert refused(world.call("list_folders", {"under": folder}))
    assert world.program_calls == []


@pytest.mark.parametrize("folder", HIDDEN)
def test_hidden_names_are_cloud_names_not_the_home_folder(world, folder):
    secret = world.home / ".ssh"
    secret.mkdir()
    (secret / "id_ed25519").write_text("not a real key", encoding="utf-8")
    world.call("keep_on_device", {"folder": folder})
    result = world.call("stop_syncing", {"folder": folder})
    if not refused(result) and result["structuredContent"]["on_this_device"] is not None:
        assert inside(result["structuredContent"]["on_this_device"], world.home)
    for cmd in world.outside.trash_calls():
        assert inside(cmd[2], world.sync)
    assert (secret / "id_ed25519").read_text(encoding="utf-8") == "not a real key"


def test_a_symlink_inside_the_synced_folder_is_trashed_as_the_link_not_its_target(world):
    outside = world.home / "outside_secret"
    outside.mkdir()
    (outside / "k.txt").write_text("x", encoding="utf-8")
    world.sync.mkdir(exist_ok=True)
    (world.sync / "Linked").symlink_to(outside)
    assert not refused(world.call("keep_on_device", {"folder": "Linked"}))
    result = world.call("remove_local_copy", {"folder": "Linked"})
    assert not refused(result), text_of(result)
    (trash,) = world.outside.trash_calls()
    # The path handed to gio is the link itself, inside the synced folder.
    assert trash[2] == str(world.sync / "Linked")
    assert (outside / "k.txt").exists()


def test_a_symlink_in_the_middle_of_the_path_never_moves_the_trash_target_outside(world):
    outside = world.home / "outside_secret"
    outside.mkdir()
    (outside / "k.txt").write_text("x", encoding="utf-8")
    (world.sync / "Docs").mkdir(parents=True)
    (world.sync / "Docs" / "Sub").symlink_to(outside)
    assert not refused(world.call("keep_on_device", {"folder": "Docs/Sub"}))
    world.call("remove_local_copy", {"folder": "Docs/Sub"})
    for cmd in world.outside.trash_calls():
        assert cmd[2] == str(world.sync / "Docs" / "Sub")
    assert (outside / "k.txt").exists()


def test_a_synced_folder_that_is_itself_a_symlink_keeps_trash_paths_as_given(world):
    elsewhere = world.home / "elsewhere"
    (elsewhere / "C").mkdir(parents=True)
    if world.sync.is_symlink() or world.sync.exists():
        if world.sync.is_dir() and not world.sync.is_symlink():
            world.sync.rmdir()
        else:
            world.sync.unlink()
    world.sync.symlink_to(elsewhere)
    assert not refused(world.call("keep_on_device", {"folder": "C"}))
    world.call("remove_local_copy", {"folder": "C"})
    for cmd in world.outside.trash_calls():
        assert cmd[2] == str(world.sync / "C")
    assert (elsewhere / "C").is_dir()


def test_broken_and_cyclic_symlinks_in_the_cache_do_not_hang_or_crash_status(world):
    cache = world.home / ".cache" / "vilna-cloud-folders" / "onedrive"
    cache.mkdir(parents=True)
    (cache / "broken").symlink_to(world.home / "does-not-exist")
    (cache / "loop").symlink_to(cache / "loop")
    (cache / "dirloop").symlink_to(cache)
    started = time.monotonic()
    result = world.call("status")
    assert time.monotonic() - started < 10
    assert not refused(result), text_of(result)
    assert isinstance(result["structuredContent"]["accounts"][0]["cache_used_bytes"], int)


def test_a_fifo_in_the_cache_does_not_hang_status(world):
    cache = world.home / ".cache" / "vilna-cloud-folders" / "onedrive"
    cache.mkdir(parents=True)
    os.mkfifo(cache / "fifo")
    started = time.monotonic()
    result = world.call("status")
    assert time.monotonic() - started < 10
    assert not refused(result), text_of(result)


@pytest.mark.xfail(
    strict=True,
    reason="a settings file that is a FIFO blocks the read forever; the program has no "
    "check that the settings file is a regular file, and the in-process call never returns",
)
def test_a_fifo_as_the_settings_file_does_not_hang_status(world, tmp_path):
    world.settings_file.unlink()
    os.mkfifo(world.settings_file)
    script = tmp_path / "call_status.py"
    script.write_text(
        "import sys\n"
        "sys.path[:0] = ["
        + repr(str(_SRC))
        + ", "
        + repr(str(_SRC.parents[1] / "mcp" / "cloudfolders" / "src"))
        + "]\n"
        "import contextlib, io, json, subprocess\n"
        "from vilna_cloudfolders import cli\n"
        "from vilna_cloudfolders.service import CloudFolders, Result\n"
        "from vilna_mcp_cloudfolders.server import Server\n"
        "cf = CloudFolders(run=lambda cmd, t: Result(0, '[]' if 'lsjson' in cmd else ''))\n"
        "def program(cmd, **kw):\n"
        "    out = io.StringIO()\n"
        "    with contextlib.redirect_stdout(out):\n"
        "        code = cli.main(cmd[1:], cf)\n"
        "    return subprocess.CompletedProcess(cmd, code, out.getvalue(), '')\n"
        "msg = {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': 'status'}}\n"
        "print(json.dumps(Server(['vilna-cloud-folders'], program).handle(msg)))\n",
        encoding="utf-8",
    )
    env = dict(os.environ)
    try:
        p = subprocess.run(
            [sys.executable, str(script)],
            capture_output=True,
            text=True,
            timeout=10,
            env=env,
            check=False,
        )
    except subprocess.TimeoutExpired:
        pytest.fail("status blocked on a FIFO settings file")
    answer = json.loads(p.stdout.strip().splitlines()[-1])
    assert "result" in answer or "error" in answer


# -- oversized names, listings and files -----------------------------------------------


@pytest.mark.parametrize("tool", FOLDER_TOOLS)
def test_a_folder_name_over_1024_characters_never_reaches_the_program(world, tool):
    assert refused(world.call(tool, {"folder": "a" * 1025}))
    assert world.program_calls == []


def test_a_deep_folder_path_within_the_limit_stays_inside(world):
    folder = "/".join(["d"] * 400)
    result = world.call("keep_on_device", {"folder": folder})
    assert not refused(result), text_of(result)
    assert inside(result["structuredContent"]["on_this_device"], world.sync)


def test_a_huge_cloud_listing_is_capped(world):
    world.outside.lsjson = json.dumps([{"Name": f"f{i}"} for i in range(5000)])
    result = world.call("list_folders")
    assert not refused(result)
    assert len(result["structuredContent"]["folders"]) <= 300


def test_cloud_names_that_escape_or_are_too_long_are_left_out_of_the_listing(world):
    world.outside.lsjson = json.dumps(
        [
            {"Name": "../../etc"},
            {"Name": ".."},
            {"Name": "."},
            {"Name": "x" * 5000},
            {"Name": "a\\b"},
            {"Name": 5},
            {"Name": None},
            "plain",
            {"Name": "Good"},
        ]
    )
    result = world.call("list_folders")
    assert not refused(result)
    names = [row["folder"] for row in result["structuredContent"]["folders"]]
    assert "Good" in names
    for bad in ["../../etc", "..", ".", "x" * 5000, "a\\b", "5", "plain"]:
        assert bad not in names


@pytest.mark.parametrize(
    "listing",
    [
        '{"a": 1}',
        "not json",
        "null",
        '"text"',
        "42",
        pytest.param(
            "[" * 5000,
            marks=pytest.mark.xfail(
                sys.version_info < (3, 12),
                strict=True,
                reason="list_folders catches only ValueError around json.loads of the rclone "
                "listing; on Python 3.11 a deeply nested array raises RecursionError",
            ),
        ),
    ],
)
def test_a_damaged_cloud_listing_does_not_crash(world, listing):
    world.outside.lsjson = listing
    result = world.call("list_folders")
    assert isinstance(result, dict)
    assert "content" in result


def test_a_cloud_listing_failure_is_reported_with_a_note(world):
    world.outside.mode = "lsfail"
    result = world.call("list_folders")
    assert not refused(result)
    assert "could not read" in result["structuredContent"].get("note", "")


# -- unicode, BiDi and control characters ----------------------------------------------


@pytest.mark.parametrize(
    "folder",
    ["a\nb", "a\rb", "a\x1bb", "a\x7fb", "a\x0bb", "a\x0cb", "a\x1cb", "a\x1db", "a\x1eb"],
)
def test_control_characters_never_reach_the_program(world, folder):
    assert refused(world.call("keep_on_device", {"folder": folder}))
    assert world.program_calls == []


@pytest.mark.parametrize("folder", ["\u202eexe", "a\u200bb", "\uff0e\uff0e/x", "\u2024\u2024/x"])
def test_unicode_lookalikes_and_bidi_names_stay_inside_the_cloud_folder(world, folder):
    result = world.call("keep_on_device", {"folder": folder})
    if not refused(result):
        assert inside(result["structuredContent"]["on_this_device"], world.sync)
    for name in world.folders():
        assert ".." not in name.split("/")


@LINE_BREAK_BUG
@pytest.mark.parametrize("sep", LINE_BREAKS)
def test_a_folder_name_with_a_unicode_line_break_reports_the_change_that_happened(world, sep):
    folder = f"a{sep}b"
    result = world.call("keep_on_device", {"folder": folder})
    assert not refused(result), text_of(result)
    assert result["structuredContent"]["folder"] == folder
    assert world.folders().get(folder) == "local"


@LINE_BREAK_BUG
@pytest.mark.parametrize("sep", LINE_BREAKS)
def test_status_still_works_when_a_stored_folder_name_has_a_unicode_line_break(world, sep):
    world.call("keep_on_device", {"folder": f"a{sep}b"})
    result = world.call("status")
    assert not refused(result), text_of(result)
    names = [row["folder"] for row in result["structuredContent"]["accounts"][0]["folders"]]
    assert f"a{sep}b" in names


@LINE_BREAK_BUG
@pytest.mark.parametrize("sep", LINE_BREAKS)
def test_status_still_works_when_the_account_name_has_a_unicode_line_break(world, sep):
    settings = json.loads(world.settings_text())
    settings["accounts"][0]["name"] = f"One{sep}Drive"
    world.settings_file.write_text(json.dumps(settings), encoding="utf-8")
    result = world.call("status")
    assert not refused(result), text_of(result)
    assert result["structuredContent"]["accounts"][0]["name"] == f"One{sep}Drive"


def test_a_unicode_line_break_in_a_name_is_written_as_one_json_line_to_the_client(world):
    out = io.StringIO()
    line = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "list_folders", "arguments": {}},
        }
    )
    world.server.serve(io.StringIO(line + "\n"), out)
    assert len([a for a in out.getvalue().split("\n") if a]) == 1


# -- option and command injection ------------------------------------------------------


@pytest.mark.parametrize("folder", ["--yes", "-x", "--account", "-", "--"])
@pytest.mark.parametrize("tool", FOLDER_TOOLS)
def test_names_that_look_like_options_never_reach_the_program(world, tool, folder):
    assert refused(world.call(tool, {"folder": folder}))
    assert world.program_calls == []


@pytest.mark.parametrize("folder", SHELL_LIKE)
def test_shell_characters_are_passed_as_one_argument_and_stay_inside(world, folder):
    result = world.call("keep_on_device", {"folder": folder})
    assert not refused(result), text_of(result)
    (cmd,) = [c for c in world.program_calls if "mode" in c]
    assert folder in cmd
    assert cmd.index("--") < cmd.index(folder)
    assert inside(result["structuredContent"]["on_this_device"], world.sync)
    for outside in world.outside.calls:
        assert outside[0] in {"systemctl", "onedrive", "rclone", "gio", "journalctl"}


def test_a_tab_in_a_folder_name_never_reaches_the_program(world):
    assert refused(world.call("keep_on_device", {"folder": "a\tb"}))
    assert world.program_calls == []


@pytest.mark.parametrize(
    "account", ["--yes", "-x", "../x", "onedrive\n", "onedrive;id", "$(id)", "a b", "x" * 33]
)
@pytest.mark.parametrize("tool", ["status", "pause", "sync_build_folders"])
def test_hostile_account_ids_change_nothing(world, tool, account):
    before = world.settings_text()
    result = world.call(tool, {"account": account})
    assert refused(result), text_of(result)
    assert world.settings_text() == before


@pytest.mark.parametrize("tool", sorted(R3))
def test_r3_tools_are_the_only_ones_that_pass_yes(world, tool):
    args = {"folder": "Documents"} if tool != "sync_build_folders" else {}
    world.call(tool, args)
    assert world.program_calls
    for cmd in world.program_calls:
        assert "--yes" in cmd


@pytest.mark.parametrize(
    "tool", ["keep_on_device", "show_on_demand", "pause", "resume", "skip_build_folders"]
)
def test_r2_tools_never_pass_yes(world, tool):
    args = {"folder": "Documents"} if tool in ("keep_on_device", "show_on_demand") else {}
    world.call(tool, args)
    assert world.program_calls
    for cmd in world.program_calls:
        assert "--yes" not in cmd


@pytest.mark.parametrize("gb", [-1, 0, 2001, 10**12, 1.5, True, "10", None, float("nan")])
def test_hostile_cache_limits_never_reach_the_program(world, gb):
    assert refused(world.call("set_cache_limit", {"gb": gb}))
    assert world.program_calls == []


# -- damaged settings ------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad",
    [
        "{not json",
        "[]",
        '{"accounts": "x"}',
        '{"accounts": [{"id": "../x"}]}',
        '{"accounts": [{"id": "onedrive;id"}]}',
        '{"accounts": [{"id": "onedrive", "sync_dir": "/tmp/a", "mount_dir": "/tmp/a/b"}]}',
        '{"accounts": [{"id": "onedrive", "folders": {"../x": "local"}}]}',
        '{"accounts": [{"id": "onedrive"}, {"id": "onedrive"}]}',
        '{"accounts": [{"id": "onedrive", "sync_dir": "relative"}]}',
        "\ufeff{}",
        "",
        "[" * 10000,
    ],
)
@pytest.mark.parametrize("tool", ["status", "keep_on_device", "remove_local_copy"])
def test_damaged_settings_are_an_honest_error_and_nothing_runs(world, tool, bad):
    world.settings_file.write_text(bad, encoding="utf-8")
    args = {"folder": "Docs"} if tool != "status" else {}
    result = world.call(tool, args)
    assert refused(result), text_of(result)
    assert world.outside.trash_calls() == []
    assert world.settings_file.read_text(encoding="utf-8") == bad


def test_settings_that_are_not_utf8_are_an_honest_error(world):
    world.settings_file.write_bytes(b"\xff\xfe{}")
    result = world.call("status")
    assert refused(result), text_of(result)


def test_a_settings_symlink_does_not_crash_status(world):
    other = world.home / "other.json"
    other.write_text(world.settings_text(), encoding="utf-8")
    world.settings_file.unlink()
    world.settings_file.symlink_to(other)
    result = world.call("status")
    assert isinstance(result, dict)
    assert "content" in result


# -- interrupted runs, timeouts, partial output ----------------------------------------


def fake_program(stdout="", code=0, stderr="", exc=None):
    def run(cmd, **kw):
        if exc is not None:
            raise exc
        return subprocess.CompletedProcess(cmd, code, stdout, stderr)

    return run


def call_status(run) -> dict:
    server = Server(["p"], run)
    return server.handle(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "status"}}
    )["result"]


@pytest.mark.parametrize(
    "exc,word",
    [
        (subprocess.TimeoutExpired("p", 50), "too long"),
        (FileNotFoundError(), "not installed"),
        (PermissionError("denied"), "cannot run"),
        (UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid"), "cannot run"),
        (OSError("broken pipe"), "cannot run"),
    ],
)
def test_a_program_that_cannot_finish_is_an_honest_tool_error(exc, word):
    result = call_status(fake_program(exc=exc))
    assert refused(result)
    assert word in text_of(result)


@pytest.mark.parametrize(
    "stdout,code",
    [
        ('{"accounts": [', 0),
        ("", 0),
        ("", 1),
        ("[1, 2]", 0),
        ("null", 0),
        ('"text"', 0),
        ("{" * 10000, 1),
        ('{"ok": true}', 1),
        ('{"ok": true}\n{"cut', 0),
    ],
)
def test_partial_or_damaged_program_output_is_an_error_not_a_result(stdout, code):
    result = call_status(fake_program(stdout=stdout, code=code, stderr=""))
    assert refused(result), text_of(result)


def test_the_call_timeout_stays_below_the_sandro_limit():
    seen = {}

    def run(cmd, **kw):
        seen.update(kw)
        return subprocess.CompletedProcess(cmd, 0, '{"ok": true}', "")

    call_status(run)
    assert 0 < seen["timeout"] < 60
    assert seen["stdin"] == subprocess.DEVNULL


def test_huge_error_texts_are_cut_short():
    for run in (
        fake_program(stdout=json.dumps({"error": "E" * 200000}), code=1),
        fake_program(stdout="", code=2, stderr="S" * 200000),
    ):
        result = call_status(run)
        assert refused(result)
        assert len(text_of(result)) <= srv.MAX_ERROR + 50


def test_an_upload_failure_before_removing_a_copy_changes_nothing(world):
    assert not refused(world.call("keep_on_device", {"folder": "A"}))
    (world.sync / "A").mkdir(parents=True, exist_ok=True)
    (world.sync / "A" / "f.txt").write_text("x", encoding="utf-8")
    for mode in ("uploadfail", "uploadtimeout"):
        world.outside.mode = mode
        result = world.call("remove_local_copy", {"folder": "A"})
        assert refused(result)
        assert "nothing was changed" in text_of(result)
        assert world.folders()["A"] == "local"
        assert world.outside.trash_calls() == []
        assert (world.sync / "A" / "f.txt").exists()


def test_a_failed_trash_is_reported_not_hidden(world):
    assert not refused(world.call("keep_on_device", {"folder": "A"}))
    (world.sync / "A").mkdir(parents=True, exist_ok=True)
    world.outside.mode = "trashfail"
    result = world.call("remove_local_copy", {"folder": "A"})
    assert refused(result)
    assert "stays" in text_of(result)


def test_a_failed_service_restart_is_reported_in_the_answer(world):
    world.outside.mode = "restartfail"
    result = world.call("keep_on_device", {"folder": "B"})
    assert not refused(result)
    out = result["structuredContent"]
    assert out["running"] is False
    assert out["problems"]


def test_the_server_keeps_serving_after_hostile_calls(world):
    lines = []
    for folder in ["../x", "\x00", "--yes", "a" * 5000, "a\u2028b"]:
        lines.append(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": "keep_on_device", "arguments": {"folder": folder}},
                }
            )
        )
    lines.append(json.dumps({"jsonrpc": "2.0", "id": 99, "method": "ping"}))
    out = io.StringIO()
    world.server.serve(io.StringIO("\n".join(lines) + "\n"), out)
    answers = [json.loads(line) for line in out.getvalue().split("\n") if line]
    assert answers[-1] == {"jsonrpc": "2.0", "id": 99, "result": {}}
