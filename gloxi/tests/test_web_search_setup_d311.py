# SPDX-License-Identifier: GPL-3.0-or-later
"""Hostile tests for setting up web search in Gloxi (the "Web search" window, #887, D311).

The window (`gloxi.gui.search_dialog`) stores the person's Brave Search key, or the
address and login of their SearXNG instance, through `gloxi.search_access` in GNOME
Keyring (`secret-tool`, the secret on stdin). The search program
(`mcp/websearch`: `brave.py`, `searxng_login.py`, `client.py`, `server.py`) reads it
from there or from `VILNA_BRAVE_API_KEY` / `VILNA_SEARXNG_LOGIN`.

Three questions of D311:

1. owner-only storage: the key is kept only where the owner can read it, and saving
   never leaves a copy of it in a file, a temporary file or a backup;
2. the key never reaches logs (DEBUG included), stdout, stderr, messages for the
   person, exceptions or tracebacks;
3. an invalid or hostile key (empty, spaces, CR/LF/NUL, control and BiDi characters,
   too long, refused by the server) is refused or reported clearly, is not sent, and
   does not damage what was stored before.

`secret-tool` is always a fake keyring in memory, and the network is always a fake
transport or a fake opener: nothing here talks to a real keyring or the network.
Every key, password and name is invented and joined from pieces.
"""

from __future__ import annotations

import base64
import io
import json
import logging
import os
import socket
import ssl
import stat
import subprocess
import traceback
import urllib.error
from collections.abc import Iterator
from email.message import Message
from pathlib import Path
from typing import Any
from urllib.parse import quote, quote_plus

import pytest

from gloxi import search_access as sa

websearch = pytest.importorskip("vilna_mcp_websearch", reason="needs mcp/websearch on PYTHONPATH")

from vilna_mcp_websearch import brave, searxng_login  # noqa: E402
from vilna_mcp_websearch import client as ws_client  # noqa: E402
from vilna_mcp_websearch.server import Server  # noqa: E402

# --- invented secrets, joined from pieces ------------------------------------------

KEY = "".join(["BSA", "q7", "Zm2", "invented", "Kx9", "Vt4", "Lp6"])
OTHER_KEY = "".join(["BSA", "r3", "Wn8", "invented", "Hd5", "Ys1", "Qc2"])
TESTER = "tester-" + "nine"
PASSWORD = "".join(["invented", "-", "pass", "-", "Zq8", "Lm3", "Wx6"])
LOGIN = TESTER + ":" + PASSWORD
URL = "https://search.neriva.example.invalid"
BRAVE_SEARCH = "https://api.search.brave.com/"


def forms(secret: str) -> dict[str, str]:
    """The secret itself and the encodings it could leak in."""
    raw = secret.encode("utf-8")
    out = {
        "plain": secret,
        "url": quote(secret, safe=""),
        "url_plus": quote_plus(secret),
        "base64": base64.b64encode(raw).decode("ascii"),
        "base64url": base64.urlsafe_b64encode(raw).decode("ascii"),
        "hex": raw.hex(),
    }
    return {name: value for name, value in out.items() if len(value) >= 8}


def leaked(text: str, *secrets: str) -> list[str]:
    """Names of the forms of any secret found in `text`."""
    found = []
    for secret in secrets:
        for name, value in forms(secret).items():
            if value in text or value.rstrip("=") in text:
                found.append(name)
    return found


def chain_text(exc: BaseException | None) -> str:
    """Everything a traceback, repr or attribute dump of an exception could show."""
    if exc is None:
        return ""
    parts = ["".join(traceback.format_exception(exc))]
    seen: set[int] = set()
    todo: list[BaseException | None] = [exc]
    while todo:
        current = todo.pop()
        if current is None or id(current) in seen:
            continue
        seen.add(id(current))
        parts.append(repr(current))
        parts.append(str(current))
        parts.append(repr(getattr(current, "__dict__", {})))
        parts.append(repr(getattr(current, "args", ())))
        todo.extend([current.__cause__, current.__context__])
    return "\n".join(parts)


class Capture:
    """Logs at DEBUG, stdout and stderr of one scenario."""

    def __init__(self, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]):
        self.caplog = caplog
        self.capsys = capsys
        self.extra: list[str] = []
        caplog.set_level(logging.DEBUG)
        logging.getLogger().setLevel(logging.DEBUG)

    def add(self, *texts: Any) -> None:
        self.extra.extend(str(t) for t in texts)

    def text(self) -> str:
        out = self.capsys.readouterr()
        records = []
        for record in self.caplog.records:
            records.append(record.getMessage())
            records.append(repr(record.args))
            if record.exc_info and record.exc_info[1] is not None:
                records.append(chain_text(record.exc_info[1]))
        return "\n".join([self.caplog.text, out.out, out.err, *records, *self.extra])

    def assert_clean(self, *secrets: str) -> None:
        found = leaked(self.text(), *secrets)
        assert not found, f"a secret leaked in these forms: {sorted(set(found))}"


@pytest.fixture
def capture(
    caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> Iterator[Capture]:
    root = logging.getLogger()
    before = root.level
    yield Capture(caplog, capsys)
    root.setLevel(before)


@pytest.fixture(autouse=True)
def no_real_keyring_or_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """The search program never reads the developer's own keyring or environment."""

    def refuse(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("a real secret-tool or network call was attempted")

    monkeypatch.setattr(brave, "read_keyring", lambda: "")
    monkeypatch.setattr(searxng_login, "read_keyring", lambda: "")
    monkeypatch.setattr(searxng_login, "read_url", lambda: "")
    monkeypatch.setattr(subprocess, "run", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    for name in (
        brave.ENV_KEY,
        searxng_login.ENV_LOGIN,
        "VILNA_SEARXNG_URL",
        "VILNA_SEARCH_PROVIDER",
    ):
        monkeypatch.delenv(name, raising=False)


# --- fake keyring --------------------------------------------------------------------


class Keyring:
    """`secret-tool` as a dictionary by provider; records every call."""

    def __init__(self, items: dict[str, str] | None = None) -> None:
        self.items: dict[str, str] = dict(items or {})
        self.calls: list[dict[str, Any]] = []

    def __call__(self, command: Any, *, input: str | None = None, **kwargs: Any):  # noqa: A002
        command = tuple(command)
        self.calls.append({"command": command, "input": input, "kwargs": kwargs})
        action, provider = command[1], command[-1]
        if action == "store":
            self.items[provider] = input or ""
        elif action == "clear":
            self.items.pop(provider, None)
        found = provider in self.items
        return subprocess.CompletedProcess(
            command, 0 if found or action != "lookup" else 1, self.items.get(provider, ""), ""
        )

    def argv_text(self) -> str:
        return "\n".join(" ".join(c["command"]) + " " + repr(c["kwargs"]) for c in self.calls)


class BrokenKeyring(Keyring):
    """`secret-tool` that fails in one chosen way."""

    def __init__(self, failure: str, secret: str = "") -> None:
        super().__init__()
        self.failure = failure
        self.secret = secret

    def __call__(self, command: Any, *, input: str | None = None, **kwargs: Any):  # noqa: A002
        command = tuple(command)
        self.calls.append({"command": command, "input": input, "kwargs": kwargs})
        if self.failure == "missing":
            raise FileNotFoundError(2, "No such file or directory", "secret-tool")
        if self.failure == "timeout":
            raise subprocess.TimeoutExpired(command, 60)
        if self.failure == "decode":
            (self.secret + "\xff").encode("latin-1").decode("utf-8")
        if self.failure == "oserror":
            raise PermissionError(13, "Permission denied", "secret-tool")
        if self.failure == "exit":
            # secret-tool failed and, badly, repeated what it got on stderr.
            return subprocess.CompletedProcess(command, 1, self.secret, "failed: " + self.secret)
        raise AssertionError(self.failure)


def stored_brave(key: str = KEY) -> Keyring:
    ring = Keyring()
    sa.save_brave(key, run=ring)
    return ring


# --- fake network --------------------------------------------------------------------


class Transport:
    """Records requests; answers with a body or raises."""

    def __init__(self, body: bytes = b'{"type": "search"}', error: BaseException | None = None):
        self.body = body
        self.error = error
        self.calls: list[dict[str, Any]] = []

    def get(self, url: str, *, timeout: float, max_bytes: int, headers: Any = None) -> bytes:
        self.calls.append({"url": url, "headers": dict(headers or {})})
        if self.error is not None:
            raise self.error
        return self.body


class Resp:
    def __init__(self, body: bytes, url: str, ctype: str = "application/json") -> None:
        self._body = io.BytesIO(body)
        self.url = url
        self.headers = Message()
        self.headers["Content-Type"] = ctype

    def read(self, n: int = -1) -> bytes:
        return self._body.read(n)

    def __enter__(self) -> Resp:
        return self

    def __exit__(self, *_exc: Any) -> None:
        return None


class Opener:
    """A urllib opener that answers or raises, and keeps the requests it saw."""

    def __init__(self, resp: Resp | None = None, exc: BaseException | None = None) -> None:
        self.resp = resp
        self.exc = exc
        self.requests: list[Any] = []

    def open(self, request: Any, timeout: float | None = None) -> Resp:
        self.requests.append(request)
        if self.exc is not None:
            raise self.exc
        assert self.resp is not None
        return self.resp


def brave_client(transport: Any, key: str = KEY) -> ws_client.Client:
    return ws_client.Client(transport, env={brave.ENV_KEY: key})


def http_error(status: int, body: bytes = b"", url: str = BRAVE_SEARCH) -> urllib.error.HTTPError:
    headers = Message()
    headers["Content-Type"] = "application/json"
    return urllib.error.HTTPError(url, status, "Error", headers, io.BytesIO(body))


def call_server(server: Server, arguments: dict[str, Any]) -> dict[str, Any]:
    reply = server.handle(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "web_search", "arguments": arguments},
        }
    )
    assert reply is not None
    return reply


def files_under(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*"))


def files_holding(root: Path, *secrets: str) -> list[Path]:
    hits = []
    for path in root.rglob("*"):
        try:
            if path.is_symlink() or not path.is_file():
                continue
            data = path.read_bytes()
        except OSError:
            continue
        text = data.decode("utf-8", "replace")
        if any(leaked(text, s) for s in secrets):
            hits.append(path)
    return hits


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A private HOME and XDG folders, and the working directory inside it."""
    root = tmp_path / "home"
    for name in ("", "data", "config", "cache", "state", "run", "work"):
        (root / name).mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(root))
    monkeypatch.setenv("XDG_DATA_HOME", str(root / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(root / "config"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(root / "cache"))
    monkeypatch.setenv("XDG_STATE_HOME", str(root / "state"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(root / "run"))
    monkeypatch.chdir(root / "work")
    return root


# --- 1. owner-only storage -----------------------------------------------------------


def test_saving_the_key_writes_no_file_anywhere_even_with_a_permissive_umask(home: Path) -> None:
    old = os.umask(0o000)
    try:
        ring = Keyring()
        sa.save_brave(KEY, run=ring)
        sa.save_searxng(URL, TESTER, PASSWORD, run=ring)
        sa.saved(run=ring)
        sa.forget(run=ring)
    finally:
        os.umask(old)
    assert ring.items == {}
    assert files_holding(home, KEY, PASSWORD, LOGIN) == []
    assert files_under(home / "work") == []


def test_the_key_goes_to_secret_tool_only_on_stdin_and_never_in_argv_or_environment() -> None:
    ring = Keyring()
    sa.save_brave(KEY, run=ring)
    stores = [c for c in ring.calls if c["command"][1] == "store"]
    assert [c["input"] for c in stores] == [KEY]
    assert not leaked(ring.argv_text(), KEY)
    for call in ring.calls:
        assert call["command"][0] == "secret-tool"
        assert "env" not in call["kwargs"] and "shell" not in call["kwargs"]
        assert call["kwargs"].get("capture_output") is True


def test_the_searxng_password_goes_to_secret_tool_only_on_stdin() -> None:
    ring = Keyring()
    sa.save_searxng(URL, TESTER, PASSWORD, run=ring)
    assert ring.items["searxng"] == LOGIN
    assert not leaked(ring.argv_text(), PASSWORD, LOGIN)


@pytest.mark.parametrize("mode", [0o644, 0o666, 0o664, 0o777])
def test_saving_does_not_touch_a_stray_world_readable_file_or_follow_a_symlink(
    home: Path, mode: int
) -> None:
    work = home / "work"
    stray = work / "brave-key"
    stray.write_text(OTHER_KEY, encoding="utf-8")
    stray.chmod(mode)
    victim = work / "victim.txt"
    victim.write_text("keep me", encoding="utf-8")
    victim.chmod(0o644)
    link = work / "key-link"
    link.symlink_to(victim)
    ring = Keyring()
    sa.save_brave(KEY, run=ring)
    assert stray.read_text(encoding="utf-8") == OTHER_KEY
    assert stat.S_IMODE(stray.stat().st_mode) == mode  # not ours to change
    assert victim.read_text(encoding="utf-8") == "keep me"
    assert link.is_symlink()
    assert files_holding(home, KEY) == []


def test_the_administrator_address_file_is_read_only_and_a_symlink_gives_no_secret(
    home: Path,
) -> None:
    env_file = home / "websearch.env"
    env_file.write_text(f"VILNA_SEARXNG_URL={URL}\n", encoding="utf-8")
    assert sa.system_address(env_file) == URL
    link = home / "websearch-link.env"
    link.symlink_to(env_file)
    # Whatever it returns, it is an address, never a stored key.
    assert KEY not in sa.system_address(link)
    assert sa.system_address(home / "missing.env") == ""


def test_the_stored_key_is_never_handed_back_by_the_setup_module() -> None:
    ring = stored_brave()
    assert sa.saved(run=ring) == ("brave", "")
    public = [name for name in dir(sa) if not name.startswith("_")]
    for name in public:
        value = getattr(sa, name)
        if callable(value):
            continue
        assert KEY not in repr(value)


def test_status_says_brave_without_showing_the_key(capture: Capture) -> None:
    ring = stored_brave()
    state = sa.saved(run=ring)
    capture.add(state, repr(ring.items.keys()))
    assert state[0] == "brave"
    capture.assert_clean(KEY)


# --- 2. the key never leaks ----------------------------------------------------------


def test_saving_the_key_logs_and_prints_nothing(capture: Capture) -> None:
    ring = Keyring()
    sa.save_brave(KEY, run=ring)
    capture.add(ring.argv_text())
    capture.assert_clean(KEY)


def test_rotating_the_key_replaces_it_and_logs_neither_key(capture: Capture) -> None:
    ring = stored_brave()
    sa.save_brave(OTHER_KEY, run=ring)
    assert ring.items["brave"] == OTHER_KEY
    capture.add(ring.argv_text())
    capture.assert_clean(KEY, OTHER_KEY)


def test_removing_the_key_clears_it_and_logs_nothing(capture: Capture) -> None:
    ring = stored_brave()
    sa.forget(run=ring)
    assert "brave" not in ring.items
    assert sa.saved(run=ring) == ("", "")
    capture.add(ring.argv_text())
    capture.assert_clean(KEY)


@pytest.mark.parametrize("bad", ["", "   ", "short", KEY + "\r\nX-Other: 1", KEY + "\x00"])
def test_a_refused_key_is_not_repeated_in_the_error(bad: str, capture: Capture) -> None:
    ring = stored_brave()
    with pytest.raises(sa.SearchAccessError) as info:
        sa.save_brave(bad, run=ring)
    capture.add(str(info.value), chain_text(info.value))
    assert ring.items["brave"] == KEY  # the stored key stays
    if bad.strip(" \r\n\x00") not in ("", "short"):
        capture.assert_clean(KEY)


@pytest.mark.parametrize("failure", ["missing", "timeout", "oserror", "exit"])
def test_a_failing_keyring_reports_without_the_key_in_message_or_traceback(
    failure: str, capture: Capture
) -> None:
    ring = BrokenKeyring(failure, KEY)
    with pytest.raises(sa.SearchAccessError) as info:
        sa.save_brave(KEY, run=ring)
    message = str(info.value)
    assert message
    assert not leaked(message, KEY)
    capture.add(message)
    logging.getLogger("gloxi.search_access").debug("save failed", exc_info=info.value)
    shown = chain_text(info.value)
    capture.assert_clean(KEY)
    assert not leaked(shown, KEY), "the key is in the exception chain (repr or attributes)"


@pytest.mark.parametrize("failure", ["missing", "timeout", "oserror"])
def test_reading_the_status_with_a_failing_keyring_does_not_leak(
    failure: str, capture: Capture
) -> None:
    ring = BrokenKeyring(failure, KEY)
    with pytest.raises(sa.SearchAccessError) as info:
        sa.saved(run=ring)
    assert not leaked(str(info.value), KEY)
    capture.assert_clean(KEY)
    assert not leaked(chain_text(info.value), KEY), "the key is in the exception chain"


def test_removing_with_a_keyring_that_keeps_the_key_reports_without_it(capture: Capture) -> None:
    class Sticky(Keyring):
        def __call__(self, command: Any, *, input: str | None = None, **kwargs: Any):  # noqa: A002
            if tuple(command)[1] == "clear":
                self.calls.append({"command": tuple(command), "input": input, "kwargs": kwargs})
                return subprocess.CompletedProcess(command, 1, "", "")
            return super().__call__(command, input=input, **kwargs)

    ring = Sticky({"brave": KEY})
    with pytest.raises(sa.SearchAccessError) as info:
        sa.forget(run=ring)
    capture.add(str(info.value), chain_text(info.value))
    capture.assert_clean(KEY)


def _transport_failure(exc: BaseException) -> tuple[ws_client.TransportError | None, Opener]:
    opener = Opener(exc=exc)
    transport = ws_client.UrllibTransport(opener, allowed_host=brave.HOST)
    try:
        transport.get(
            brave.search_url("stone circle", None, 3),
            timeout=5,
            max_bytes=1000,
            headers={brave.KEY_HEADER: KEY},
        )
    except ws_client.TransportError as err:
        return err, opener
    return None, opener


NETWORK_FAILURES = {
    "401": lambda: http_error(401, b'{"message": "invalid token ' + KEY.encode() + b'"}'),
    "403": lambda: http_error(403, b"forbidden " + KEY.encode()),
    "429": lambda: http_error(429, b"slow down " + KEY.encode()),
    "500": lambda: http_error(500, KEY.encode()),
    "timeout": lambda: TimeoutError("timed out"),
    "dns": lambda: urllib.error.URLError(socket.gaierror(-2, "Name or service not known")),
    "tls": lambda: urllib.error.URLError(
        ssl.SSLCertVerificationError(1, "certificate verify failed")
    ),
    "refused": lambda: urllib.error.URLError(ConnectionRefusedError(111, "Connection refused")),
}


@pytest.mark.parametrize("kind", sorted(NETWORK_FAILURES))
def test_network_failures_of_the_real_transport_keep_the_key_out_of_the_error(
    kind: str, capture: Capture
) -> None:
    err, opener = _transport_failure(NETWORK_FAILURES[kind]())
    assert err is not None
    sent = opener.requests[0]
    assert sent.get_header(brave.KEY_HEADER.capitalize()) == KEY
    assert KEY not in sent.full_url
    assert not leaked(str(err), KEY)
    logging.getLogger("vilna_mcp_websearch").debug("search failed", exc_info=err)
    capture.assert_clean(KEY)
    assert not leaked(chain_text(err), KEY), "the key is in the transport exception chain"


@pytest.mark.parametrize(
    "reason, status",
    [
        ("auth_failed", 401),
        ("auth_failed", 403),
        ("rate_limited", 429),
        ("http_error", 500),
        ("timeout", None),
        ("no_network", None),
        ("bad_response", None),
    ],
)
def test_search_errors_reach_the_caller_without_the_key(
    reason: str, status: int | None, capture: Capture
) -> None:
    error = ws_client.TransportError(reason, f"{reason} {KEY}", status=status)
    transport = Transport(error=error)
    reply = call_server(Server(brave_client(transport)), {"query": "stone circle"})
    text = json.dumps(reply)
    result = reply["result"]["structuredContent"]
    assert result["available"] is False
    assert result["reason"] == reason
    assert not leaked(text, KEY)
    capture.assert_clean(KEY)


def test_a_malformed_answer_is_no_data_without_the_key(capture: Capture) -> None:
    for body in (b"not json " + KEY.encode(), b"\xff\xfe" + KEY.encode(), b"[" + KEY.encode()):
        out = brave_client(Transport(body=body)).web_search("stone circle")
        assert out["available"] is False
        capture.add(out)
    capture.assert_clean(KEY)


def _echo_body(text: str) -> bytes:
    return json.dumps(
        {
            "web": {
                "results": [
                    {
                        "title": "Your token " + text,
                        "url": "https://pridava.example.invalid/a",
                        "description": "X-Subscription-Token: " + text,
                    }
                ]
            }
        }
    ).encode()


def test_an_answer_that_echoes_the_key_is_not_passed_on(capture: Capture) -> None:
    reply = call_server(
        Server(brave_client(Transport(body=_echo_body(KEY)))), {"query": "stone circle"}
    )
    capture.add(reply)
    capture.assert_clean(KEY)
    assert not leaked(json.dumps(reply), KEY), "the echoed key is passed on in the results"


@pytest.mark.parametrize("form", ["url", "base64"])
def test_an_answer_that_echoes_an_encoded_key_is_not_passed_on(form: str) -> None:
    reply = call_server(
        Server(brave_client(Transport(body=_echo_body(forms(KEY)[form])))),
        {"query": "stone circle"},
    )
    assert not leaked(json.dumps(reply), KEY), "the echoed key is passed on in the results"


def test_an_answer_that_echoes_the_searxng_password_is_not_passed_on() -> None:
    body = json.dumps(
        {
            "results": [
                {
                    "title": "login " + LOGIN,
                    "url": "https://pridava.example.invalid/a",
                    "content": "password " + PASSWORD,
                }
            ]
        }
    ).encode()
    client = ws_client.Client(
        Transport(body=body),
        env={"VILNA_SEARXNG_URL": "https://search.neriva.invalid", searxng_login.ENV_LOGIN: LOGIN},
    )
    reply = call_server(Server(client), {"query": "stone circle"})
    assert not leaked(json.dumps(reply), PASSWORD, LOGIN), "the echoed login is passed on"


def test_an_unexpected_transport_exception_does_not_reach_the_caller_with_the_key(
    capture: Capture,
) -> None:
    transport = Transport(error=ValueError("Invalid header value " + repr(KEY.encode())))
    reply = call_server(Server(brave_client(transport)), {"query": "stone circle"})
    capture.add(reply)
    capture.assert_clean(KEY)
    assert not leaked(json.dumps(reply), KEY), "the server repeats the exception text with the key"


def test_the_key_is_sent_only_in_the_header_to_brave() -> None:
    transport = Transport()
    brave_client(transport).web_search("stone circle")
    (call,) = transport.calls
    assert call["url"].startswith(BRAVE_SEARCH)
    assert KEY not in call["url"]
    assert call["headers"] == {brave.KEY_HEADER: KEY}


def test_a_searxng_instance_never_receives_the_brave_key() -> None:
    transport = Transport(body=b'{"results": []}')
    client = ws_client.Client(
        transport, env={brave.ENV_KEY: KEY, "VILNA_SEARXNG_URL": "https://search.neriva.invalid"}
    )
    client.web_search("stone circle")
    (call,) = transport.calls
    assert not leaked(json.dumps(call), KEY)


def test_the_command_line_of_the_search_program_has_no_option_for_the_key() -> None:
    source = Path(ws_client.__file__).with_name("server.py").read_text(encoding="utf-8")
    assert "--key" not in source and "--api-key" not in source and "--token" not in source


def test_an_undecodable_keyring_answer_gives_a_clean_message_and_log(capture: Capture) -> None:
    for call in (lambda ring: sa.save_brave(KEY, run=ring), lambda ring: sa.saved(run=ring)):
        ring = BrokenKeyring("decode", KEY)
        with pytest.raises(sa.SearchAccessError) as info:
            call(ring)
        capture.add(str(info.value), "".join(traceback.format_exception(info.value)))
    capture.assert_clean(KEY)


def test_an_undecodable_keyring_answer_leaves_no_key_in_the_exception_chain() -> None:
    for call in (lambda ring: sa.save_brave(KEY, run=ring), lambda ring: sa.saved(run=ring)):
        ring = BrokenKeyring("decode", KEY)
        with pytest.raises(sa.SearchAccessError) as info:
            call(ring)
        assert not leaked(chain_text(info.value), KEY), "the key is in the exception chain"


# --- 3. invalid and hostile keys -----------------------------------------------------

REFUSED_KEYS = {
    "empty": "",
    "spaces": "    ",
    "tabs": "\t\t",
    "newline": "\n",
    "too-short": "abc1234",
    "too-long": "k" * 201,
    "huge": "k" * (100 * 1024),
    "inner-space": KEY[:6] + " " + KEY[6:],
    "crlf-header": KEY + "\r\nX-Other: 1",
    "lf-header": KEY + "\nX-Other: 1",
    "inner-cr": KEY[:5] + "\r" + KEY[5:],
    "nul": KEY + "\x00",
    "inner-nul": KEY[:5] + "\x00" + KEY[5:],
    "escape": KEY + "\x1b[31m",
    "delete": KEY + "\x7f",
    "inner-nel": KEY[:5] + "\x85" + KEY[5:],
    "inner-line-separator": KEY[:5] + "\u2028" + KEY[5:],
    "paragraph-separator": KEY[:5] + "\u2029" + KEY[5:],
    "bidi-override": KEY + "\u202e",
    "bidi-isolate": "\u2066" + KEY,
    "zero-width": KEY[:5] + "\u200b" + KEY[5:],
    "non-ascii": KEY + "é",
    "cyrillic-lookalike": KEY + "а",
    "fullwidth": "ＢＳＡ" + KEY,
    "quote": KEY + '"',
    "semicolon": KEY + ";rm",
    "colon-login": TESTER + ":" + PASSWORD + " x",
}


@pytest.mark.parametrize("name", sorted(REFUSED_KEYS))
def test_an_invalid_key_is_refused_and_nothing_is_stored(name: str, capture: Capture) -> None:
    bad = REFUSED_KEYS[name]
    ring = Keyring()
    with pytest.raises(sa.SearchAccessError) as info:
        sa.save_brave(bad, run=ring)
    assert str(info.value) == "This is not a valid API key."
    assert ring.items == {}
    assert not any(c["command"][1] in ("store", "clear") for c in ring.calls)
    capture.add(str(info.value))
    capture.assert_clean(KEY)


@pytest.mark.parametrize("name", sorted(REFUSED_KEYS))
def test_an_invalid_key_does_not_replace_or_erase_the_stored_one(name: str) -> None:
    ring = Keyring()
    sa.save_searxng(URL, TESTER, PASSWORD, run=ring)
    before = dict(ring.items)
    with pytest.raises(sa.SearchAccessError):
        sa.save_brave(REFUSED_KEYS[name], run=ring)
    assert ring.items == before


@pytest.mark.parametrize("name", sorted(REFUSED_KEYS))
def test_an_invalid_key_in_the_environment_is_not_sent(name: str) -> None:
    bad = REFUSED_KEYS[name]
    transport = Transport()
    if bad != bad.strip() and brave._KEY.fullmatch(bad.strip()):
        # Surrounding whitespace is stripped, as when a key is pasted: the key is used.
        ws_client.Client(transport, env={brave.ENV_KEY: bad}).web_search("stone circle")
        assert len(transport.calls) == 1
        assert transport.calls[0]["headers"] == {brave.KEY_HEADER: bad.strip()}
        return
    out = ws_client.Client(transport, env={brave.ENV_KEY: bad}).web_search("stone circle")
    assert out["available"] is False and out["reason"] == "not_configured"
    assert transport.calls == []


@pytest.mark.parametrize("pad", [" ", "  ", "\n", "\r\n", "\t", " \n"])
def test_surrounding_whitespace_from_pasting_is_stripped_before_storing(pad: str) -> None:
    ring = Keyring()
    sa.save_brave(pad + KEY + pad, run=ring)
    assert ring.items["brave"] == KEY


def test_a_key_of_the_wrong_type_is_not_stored() -> None:
    for value in (None, 12345, KEY.encode(), [KEY]):
        ring = Keyring()
        with pytest.raises((sa.SearchAccessError, TypeError, AttributeError)):
            sa.save_brave(value, run=ring)  # type: ignore[arg-type]
        assert ring.items == {}


def test_a_well_formed_key_refused_by_the_server_gives_a_clear_reason_without_the_key(
    capture: Capture,
) -> None:
    opener = Opener(exc=http_error(401, b'{"error": "invalid subscription token ' + KEY.encode()))
    transport = ws_client.UrllibTransport(opener, allowed_host=brave.HOST)
    reply = call_server(Server(brave_client(transport)), {"query": "stone circle"})
    result = reply["result"]["structuredContent"]
    assert result["available"] is False
    assert result["reason"] == "auth_failed"
    assert result["status"] == 401
    assert len(opener.requests) == 1  # no retry with the refused key
    capture.add(reply)
    capture.assert_clean(KEY)


def test_the_setup_does_not_check_the_key_online_before_saving() -> None:
    # Saving never opens the network: the autouse fixture would fail a socket call.
    ring = Keyring()
    sa.save_brave(OTHER_KEY, run=ring)
    assert ring.items["brave"] == OTHER_KEY


def test_removing_leaves_no_copy_and_a_second_remove_is_harmless(home: Path) -> None:
    ring = stored_brave()
    sa.forget(run=ring)
    sa.forget(run=ring)
    assert ring.items == {}
    assert files_holding(home, KEY) == []


def test_switching_to_searxng_keeps_the_brave_key_but_the_address_wins() -> None:
    ring = stored_brave()
    sa.save_searxng(URL, TESTER, PASSWORD, run=ring)
    assert sa.saved(run=ring) == ("searxng", URL)
    sa.forget(run=ring)
    assert ring.items == {}


HOSTILE_LOGINS = {
    "short-password": TESTER + ":short",
    "no-password": TESTER + ":",
    "no-name": ":" + PASSWORD,
    "crlf": LOGIN + "\r\nX-Other: 1",
    "nul": LOGIN + "\x00",
    "space-in-name": "tester nine:" + PASSWORD,
    "long": TESTER + ":" + "p" * 201,
    "non-ascii": TESTER + ":" + PASSWORD + "é",
}


@pytest.mark.parametrize("name", sorted(HOSTILE_LOGINS))
def test_a_hostile_searxng_login_is_refused_and_not_repeated(name: str, capture: Capture) -> None:
    ring = Keyring()
    login = HOSTILE_LOGINS[name]
    tester, _, password = login.partition(":")
    with pytest.raises(sa.SearchAccessError) as info:
        sa.save_searxng(URL, tester, password, run=ring)
    assert ring.items == {}
    capture.add(str(info.value), chain_text(info.value))
    capture.assert_clean(PASSWORD)


@pytest.mark.parametrize(
    "url",
    [
        "http://search.neriva.example.invalid",
        "https://tester:" + PASSWORD + "@search.neriva.example.invalid",
        "https://search.neriva.example.invalid/?key=" + KEY,
        "https://search.neriva.example.invalid/#" + KEY,
        "https://search.neriva.example.invalid:8443",
        "https://",
        "https://search.neriva.example.invalid/a b",
    ],
)
def test_a_bad_searxng_address_is_refused_without_repeating_a_secret(
    url: str, capture: Capture
) -> None:
    ring = Keyring()
    with pytest.raises(sa.SearchAccessError) as info:
        sa.save_searxng(url, TESTER, PASSWORD, run=ring)
    assert ring.items == {}
    capture.add(str(info.value))
    capture.assert_clean(PASSWORD, KEY)


TRAILING_SPACE = {
    "cr": "\r",
    "nel": "\x85",
    "line-separator": "\u2028",
    "paragraph-separator": "\u2029",
    "no-break-space": "\xa0",
    "ideographic-space": "\u3000",
}


@pytest.mark.parametrize("name", sorted(TRAILING_SPACE))
def test_trailing_unicode_whitespace_is_stripped_and_never_stored(name: str) -> None:
    tail = TRAILING_SPACE[name]
    ring = Keyring()
    sa.save_brave(KEY + tail, run=ring)
    assert ring.items["brave"] == KEY
    ring = Keyring()
    sa.save_searxng(URL, TESTER, PASSWORD + tail, run=ring)
    assert ring.items["searxng"] == LOGIN
    transport = Transport()
    ws_client.Client(transport, env={brave.ENV_KEY: KEY + tail}).web_search("stone circle")
    assert transport.calls[0]["headers"] == {brave.KEY_HEADER: KEY}
