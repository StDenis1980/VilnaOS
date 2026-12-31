# SPDX-License-Identifier: Apache-2.0
"""D340: the web search service at its first start (VilnaOS #962).

Issue #962: after the first boot ``vilna-mcp-websearch@1000`` was ``failed``.
The cause was confirmed in a VM: the unit's sandbox failed with
226/NAMESPACE, because SELinux did not let systemd create the ``bus`` mount
point inside the empty /run/user. That was fixed in the unit (#965). These
tests look at the program itself and at what the unit asks of it on a first
start:

- no network, no key, no saved instance, no secret-tool, no session bus;
- no home folder, no state folder, a read-only working folder;
- a bad setting in /etc/vilna/websearch.env (address, provider, timeout);
- a broken address saved in the keyring, a missing privacy gateway;
- input that is closed or not UTF-8.

In every case the program must keep serving and answer with a clear result,
and no key or password may show up in the answer or in stderr.

The program runs in a child process with a clean, invented environment, so the
real ``main()`` and the real exit code are tested. The child blocks every
network connection and every real ``secret-tool``; nothing leaves the computer.
Every name, address, login and key is invented.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
UNIT = Path(__file__).resolve().parents[3] / "sandro" / "systemd" / "vilna-mcp-websearch@.service"

# Obviously fake placeholders, never real keys.
FAKE_KEY = "FAKE-PLACEHOLDER-KEY-0000"
FAKE_LOGIN = "tester:FAKE-PLACEHOLDER-PASS-0000"
FAKE_BAD_KEY = "FAKE PLACEHOLDER KEY WITH SPACES"

# Runs inside the child: no network, no secret-tool, invented keyring answers.
CHILD = r"""
import json, os, runpy, socket, subprocess, sys

attempts = []

def no_network(*args, **kwargs):
    attempts.append("network")
    raise OSError("network is blocked in this test")

socket.socket.connect = no_network
socket.socket.connect_ex = no_network
socket.create_connection = no_network
socket.getaddrinfo = no_network

from vilna_mcp_websearch import brave, searxng_login

mode = os.environ.get("D340_KEYRING", "empty")
stored = {
    "empty": {},
    "no_secret_tool": None,
    "brave": {"brave": os.environ.get("D340_STORED_KEY", "")},
    "searxng": {
        "searxng-url": os.environ.get("D340_STORED_URL", ""),
        "searxng": os.environ.get("D340_STORED_LOGIN", ""),
    },
}[mode]

def fake_run(command, *args, **kwargs):
    command = tuple(command)
    if not command or command[0] != "secret-tool":
        raise AssertionError("unexpected process")
    if stored is None:
        raise FileNotFoundError("secret-tool")
    attempts.append("keyring")
    value = stored.get(command[-1], "")
    return subprocess.CompletedProcess(command, 0 if value else 1, value, "")

subprocess.run = fake_run
sys.argv = ["vilna-mcp-websearch", *sys.argv[1:]]
code = 0
try:
    runpy.run_module("vilna_mcp_websearch", run_name="__main__")
except SystemExit as exc:
    code = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
finally:
    sys.stderr.write("\nD340-ATTEMPTS " + json.dumps(attempts) + "\n")
sys.exit(code)
"""

INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}


def search(query: str = "weather in Kyiv", id_: int = 2) -> dict:
    return {
        "jsonrpc": "2.0",
        "id": id_,
        "method": "tools/call",
        "params": {"name": "web_search", "arguments": {"query": query}},
    }


def lines(*messages: dict) -> bytes:
    return "".join(json.dumps(m) + "\n" for m in messages).encode("utf-8")


class Run:
    def __init__(self, code: int, out: bytes, err: bytes) -> None:
        self.code = code
        self.stdout = out.decode("utf-8", "replace")
        text = err.decode("utf-8", "replace")
        self.stderr, _, tail = text.rpartition("\nD340-ATTEMPTS ")
        self.attempts = json.loads(tail) if tail.strip() else []
        self.replies = [json.loads(line) for line in self.stdout.splitlines() if line.strip()]

    def result(self, id_: int = 2) -> dict:
        reply = next(r for r in self.replies if r.get("id") == id_)
        return reply["result"]

    def answer(self, id_: int = 2) -> dict:
        """The structured answer of web_search, or the tool error."""
        result = self.result(id_)
        if "structuredContent" in result:
            return result["structuredContent"]
        return {"tool_error": result["content"][0]["text"]}


def run_service(
    tmp_path: Path,
    *messages: dict,
    env: dict[str, str] | None = None,
    args: tuple[str, ...] = (),
    keyring: str = "empty",
    stdin: bytes | None = None,
    cwd: Path | None = None,
    pythonpath: list[Path] | None = None,
) -> Run:
    home = tmp_path / "home-missing"
    child_env = {
        "PATH": str(tmp_path / "no-programs"),
        "HOME": str(home),
        "XDG_STATE_HOME": str(home / ".local" / "state"),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "XDG_RUNTIME_DIR": str(tmp_path / "runtime-missing"),
        "PYTHONPATH": os.pathsep.join(str(p) for p in (pythonpath or [SRC])),
        "PYTHONDONTWRITEBYTECODE": "1",
        "D340_KEYRING": keyring,
        **(env or {}),
    }
    data = lines(*(messages or (INIT, search()))) if stdin is None else stdin
    proc = subprocess.run(
        [sys.executable, "-c", CHILD, *args],
        input=data,
        capture_output=True,
        env=child_env,
        cwd=str(cwd or tmp_path),
        timeout=60,
        check=False,
    )
    return Run(proc.returncode, proc.stdout, proc.stderr)


def assert_served(run: Run) -> None:
    """The program started, answered initialize and ended normally."""
    assert "Traceback" not in run.stderr, run.stderr
    assert run.code == 0, (run.code, run.stderr)
    assert run.replies and run.replies[0]["id"] == 1 and "result" in run.replies[0]


def assert_no_secret(run: Run, *secrets: str) -> None:
    for secret in secrets:
        assert secret not in run.stdout
        assert secret not in run.stderr


# --- what already works on main ------------------------------------------------


def test_first_start_without_key_or_instance_says_not_configured(tmp_path):
    run = run_service(tmp_path)
    assert_served(run)
    answer = run.answer()
    assert answer["available"] is False
    assert answer["reason"] == "not_configured"
    assert answer["message"] == "Web search is not configured."


def test_missing_secret_tool_says_not_configured(tmp_path):
    run = run_service(tmp_path, keyring="no_secret_tool")
    assert_served(run)
    assert run.answer()["reason"] == "not_configured"


def test_no_session_bus_says_not_configured(tmp_path):
    # The unit points the bus at its own runtime folder; the socket may be absent.
    run = run_service(
        tmp_path,
        env={"DBUS_SESSION_BUS_ADDRESS": f"unix:path={tmp_path}/runtime-missing/bus"},
    )
    assert_served(run)
    assert run.answer()["reason"] == "not_configured"


def test_key_with_a_wrong_shape_counts_as_no_key(tmp_path):
    run = run_service(tmp_path, env={"VILNA_BRAVE_API_KEY": FAKE_BAD_KEY})
    assert_served(run)
    assert run.answer()["reason"] == "not_configured"
    assert_no_secret(run, FAKE_BAD_KEY)


def test_no_network_with_a_key_answers_no_network(tmp_path):
    run = run_service(tmp_path, env={"VILNA_BRAVE_API_KEY": FAKE_KEY})
    assert_served(run)
    answer = run.answer()
    assert answer["available"] is False
    assert answer["reason"] == "no_network"
    assert "network" in run.attempts
    assert_no_secret(run, FAKE_KEY)


def test_no_network_with_an_instance_answers_no_network(tmp_path):
    run = run_service(
        tmp_path,
        env={
            "VILNA_SEARXNG_URL": "https://search.neriva.invalid",
            "VILNA_SEARXNG_LOGIN": FAKE_LOGIN,
        },
    )
    assert_served(run)
    assert run.answer()["reason"] == "no_network"
    assert_no_secret(run, FAKE_LOGIN, "FAKE-PLACEHOLDER-PASS-0000")


def test_provider_searxng_without_an_instance_says_no_instance(tmp_path):
    run = run_service(tmp_path, env={"VILNA_SEARCH_PROVIDER": "searxng"})
    assert_served(run)
    assert run.answer()["reason"] == "no_instance"


def test_no_home_and_no_state_folder_is_fine(tmp_path):
    run = run_service(tmp_path)
    assert_served(run)
    assert not (tmp_path / "home-missing").exists()
    assert not (tmp_path / "runtime-missing").exists()


def test_read_only_working_folder_is_fine(tmp_path):
    work = tmp_path / "readonly"
    work.mkdir()
    work.chmod(0o555)
    try:
        run = run_service(tmp_path, cwd=work)
    finally:
        work.chmod(0o755)
    assert_served(run)
    assert run.answer()["reason"] == "not_configured"
    assert list(work.iterdir()) == []


def test_nothing_is_written_anywhere(tmp_path):
    run = run_service(tmp_path, env={"VILNA_BRAVE_API_KEY": FAKE_KEY})
    assert_served(run)
    assert sorted(p.name for p in tmp_path.iterdir()) == []


def test_keyring_instance_with_a_bad_scheme_says_not_configured(tmp_path):
    run = run_service(
        tmp_path, keyring="searxng", env={"D340_STORED_URL": "http://search.neriva.invalid"}
    )
    assert_served(run)
    assert run.answer()["reason"] == "not_configured"


def test_without_the_privacy_gateway_the_search_is_refused_not_crashed(tmp_path):
    blocker = tmp_path / "blocker"
    blocker.mkdir()
    (blocker / "privacy_gateway.py").write_text(
        "raise ImportError('privacy gateway is missing in this test')\n", encoding="utf-8"
    )
    run = run_service(
        tmp_path,
        env={"VILNA_BRAVE_API_KEY": FAKE_KEY},
        pythonpath=[blocker, SRC],
    )
    assert_served(run)
    result = run.result()
    assert result["isError"] is True
    assert "network" not in run.attempts
    assert_no_secret(run, FAKE_KEY)


def test_input_closed_at_once_ends_normally(tmp_path):
    run = run_service(tmp_path, stdin=b"")
    assert "Traceback" not in run.stderr
    assert run.code == 0
    assert run.stdout == ""


def test_unit_keeps_the_fix_for_962():
    if not UNIT.is_file():
        pytest.skip("the unit file is not in this checkout")
    text = UNIT.read_text(encoding="utf-8")
    assert "RuntimeDirectory=vilna-websearch-%i" in text
    assert "BindReadOnlyPaths=-/run/user/%i/bus:/run/vilna-websearch-%i/bus" in text
    assert "\nBindReadOnlyPaths=-/run/user/%i/bus\n" not in text
    assert "StateDirectory" not in text
    assert "EnvironmentFile=-/etc/vilna/websearch.env" in text


# --- bad settings must not stop the service (fixed by the proposed diff) --------

BAD_URLS = [
    "http://search.neriva.invalid",
    "https://[search.neriva.invalid",
    "https://search.neriva.invalid:abc",
    "https://search.neriva.invalid\uff0f",
    "https://search.neriva.invalid:8443",
    "search.neriva.invalid",
    "https://tester:FAKE-PLACEHOLDER-PASS-0000@search.neriva.invalid",
]


BAD_START = "D340: a bad setting ends the service at start"


@pytest.mark.parametrize("url", BAD_URLS)
def test_bad_instance_address_keeps_serving_and_says_so(tmp_path, url):
    run = run_service(tmp_path, env={"VILNA_SEARXNG_URL": url})
    assert_served(run)
    answer = run.answer()
    assert answer["available"] is False
    assert answer["reason"] == "bad_configuration"
    assert "https" in answer["message"]
    assert "network" not in run.attempts
    assert_no_secret(run, "FAKE-PLACEHOLDER-PASS-0000", "neriva")


def test_bad_url_argument_keeps_serving_and_says_so(tmp_path):
    run = run_service(tmp_path, args=("--url", "https://[search.neriva.invalid"))
    assert_served(run)
    assert run.answer()["reason"] == "bad_configuration"


@pytest.mark.parametrize("provider", ["google", "BRAVE", "searx"])
def test_bad_provider_keeps_serving_and_says_so(tmp_path, provider):
    run = run_service(tmp_path, env={"VILNA_SEARCH_PROVIDER": provider})
    assert_served(run)
    answer = run.answer()
    assert answer["reason"] == "bad_configuration"
    assert "brave or searxng" in answer["message"]


@pytest.mark.parametrize("timeout", ["0", "-1", "1000", "nan"])
def test_bad_timeout_keeps_serving_and_says_so(tmp_path, timeout):
    run = run_service(tmp_path, args=(f"--timeout={timeout}",))
    assert_served(run)
    answer = run.answer()
    assert answer["reason"] == "bad_configuration"
    assert "timeout" in answer["message"]


def test_bad_setting_still_answers_ping_and_tools_list(tmp_path):
    run = run_service(
        tmp_path,
        INIT,
        {"jsonrpc": "2.0", "id": 3, "method": "ping"},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/list"},
        search(id_=5),
        env={"VILNA_SEARXNG_URL": "http://search.neriva.invalid"},
    )
    assert_served(run)
    assert run.result(3) == {}
    assert [t["name"] for t in run.result(4)["tools"]] == ["web_search"]
    assert run.answer(5)["reason"] == "bad_configuration"


def test_bad_setting_explains_itself_on_stderr_without_the_value(tmp_path):
    run = run_service(
        tmp_path,
        env={"VILNA_SEARXNG_URL": "https://tester:FAKE-PLACEHOLDER-PASS-0000@[neriva.invalid"},
    )
    assert_served(run)
    assert "vilna-mcp-websearch:" in run.stderr
    assert_no_secret(run, "FAKE-PLACEHOLDER-PASS-0000", "neriva")


KEYRING_BROKEN = "D340: a broken address in the keyring gives 'ValueError: the search failed'"


@pytest.mark.parametrize(
    "stored", ["https://[search.neriva.invalid", "https://a.neriva.invalid:abc"]
)
def test_broken_keyring_address_says_not_configured(tmp_path, stored):
    run = run_service(tmp_path, keyring="searxng", env={"D340_STORED_URL": stored})
    assert_served(run)
    answer = run.answer()
    assert answer.get("reason") == "not_configured", answer
    assert "network" not in run.attempts


def test_input_that_is_not_utf8_is_answered_and_serving_goes_on(tmp_path):
    data = b"\xff\xfe not utf-8\n" + lines({"jsonrpc": "2.0", "id": 7, "method": "ping"})
    run = run_service(tmp_path, stdin=data)
    assert "Traceback" not in run.stderr
    assert run.code == 0
    assert run.replies[0]["error"]["code"] == -32700
    assert run.replies[-1] == {"jsonrpc": "2.0", "id": 7, "result": {}}
