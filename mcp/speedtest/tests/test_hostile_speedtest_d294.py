# SPDX-License-Identifier: Apache-2.0
"""D294: hostile tests for the speed test MCP server (mcp/speedtest).

The test server and its answers are untrusted: the configured URL can be wrong
or hostile, and the server can hang, cut the connection, send too little or too
much. These tests use fake transports and clocks, and the real
``UrllibTransport`` against a loopback HTTPS server with a throw-away
certificate in ``tmp_path``. Nothing leaves the machine and nothing needs root.

Covered: forged server addresses (plain http, ``file://``, userinfo spoofing,
CRLF, control characters, odd hosts), redirects to local, metadata or plain
http addresses, interrupted and truncated transfers, empty and short answers,
hanging and slow servers, bodies over the byte cap, absurd byte counts and
clocks, and hostile tool arguments.

Real defects are kept as strict xfails: the assertion states the correct
behaviour, so the suite is clean on the base commit and turns red (XPASS) once
the defect is fixed.
"""

from __future__ import annotations

import io
import json
import math
import shutil
import socket
import ssl
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from vilna_mcp_speedtest import client as cl
from vilna_mcp_speedtest.client import MB, Client, SpeedError, UrllibTransport, parse_server
from vilna_mcp_speedtest.server import Server

SERVER = "https://speed.example.org/backend"


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


class Fake:
    """A transport on a fake clock. ``get`` answers can be scripted per request."""

    def __init__(self, clock, get=None, post=None, step=0.5, post_step=None):
        self.clock = clock
        self.getf = get
        self.postf = post
        self.step = step
        self.post_step = step if post_step is None else post_step
        self.gets = 0
        self.posts = 0
        self.urls: list[str] = []

    def get(self, url, *, timeout, max_bytes):
        self.gets += 1
        self.urls.append(url)
        self.clock.t += self.step
        if self.getf is not None:
            return self.getf(self, url, max_bytes)
        return 4 * MB if "garbage" in url else 0

    def post(self, url, data, *, timeout):
        self.posts += 1
        self.urls.append(url)
        self.clock.t += self.post_step
        if self.postf is not None:
            return self.postf(self, url, data)
        return None


def run_fake(factory, server=SERVER):
    clock = Clock()
    fake = factory(clock)
    try:
        out = Client(server, transport=fake, clock=clock, env={}).run()
    except Exception as e:  # noqa: BLE001 - recorded so the assertion can name it
        out = {"exception": f"{type(e).__name__}: {e}"}
    return out, fake


def mcp_call(client: Client, args=None) -> dict:
    msg = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "speedtest_run", "arguments": {} if args is None else args},
    }
    return Server(client).handle(msg)["result"]


def honest_no(out: dict) -> bool:
    """An honest refusal: not available, and no speed, ping or quality numbers."""
    if "exception" in out or out.get("available") is not False:
        return False
    numbers = ("download_mbit_s", "upload_mbit_s", "ping_ms", "jitter_ms", "quality")
    return not any(k in out for k in numbers)


def finite_or_none(value) -> bool:
    return value is None or (
        isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)
    )


# -- forged server addresses -----------------------------------------------------------


@pytest.mark.parametrize(
    "raw",
    [
        "http://speed.example.org",
        "HTTP://speed.example.org",
        "file:///etc/passwd",
        "file://localhost/etc/passwd",
        "ftp://speed.example.org",
        "gopher://speed.example.org",
        "javascript:alert(1)",
        "https:speed.example.org",
        "//speed.example.org",
        "speed.example.org",
        "https://speed.example.org@127.0.0.1/",
        "https://trusted.example@127.0.0.1",
        "https://user:pw@speed.example.org",
        "https://speed.example.org\\@127.0.0.1",
        "https://speed.example.org/?a=1",
        "https://speed.example.org/#x",
        "https://speed.example.org:bad",
        "https://speed.example.org:99999",
        "https://speed.example.org:-1",
        "https:///x",
        "https://[::1",
        "https://speed.example.org\r\nX-Injected: yes",
        "https://" + "a" * 400 + ".example.org",
        "",
        None,
        5,
        ["https://speed.example.org"],
    ],
)
def test_server_urls_that_are_not_plain_https_are_refused(raw):
    assert parse_server(raw) is None


@pytest.mark.parametrize(
    "raw",
    [
        "https://speed.example.org/\r\n",
        "https://speed.example.org\n",
        "https://speed.example.org\t",
        "  https://speed.example.org  ",
    ],
)
def test_surrounding_whitespace_is_stripped_and_never_reaches_the_request(raw):
    parsed = parse_server(raw)
    assert parsed == ("https://speed.example.org", "speed.example.org")


@pytest.mark.parametrize(
    "raw",
    [
        "https://speed.example.org\x00",
        "https://speed.example\x00.org",
        "https://speed.example.org\x7f",
        "https://speed.example.org\x0b",
    ],
)
def test_control_characters_inside_the_server_url_never_cause_a_request_or_a_crash(raw):
    # parse_server lets these through; the real transport then fails before connecting.
    # The answer must be a refusal (a structured "no" or a tool error), never numbers,
    # and the server keeps serving.
    out = io.StringIO()
    lines = [
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "speedtest_run", "arguments": {}},
            }
        ),
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}),
    ]
    Server(Client(raw, env={})).serve(io.StringIO("\n".join(lines) + "\n"), out)
    answers = [json.loads(line) for line in out.getvalue().split("\n") if line]
    assert answers[-1] == {"jsonrpc": "2.0", "id": 2, "result": {}}
    first = answers[0]
    refused = (
        "error" in first
        or first["result"]["isError"]
        or (first["result"]["structuredContent"]["available"] is False)
    )
    assert refused, first
    assert "mbit" not in first["result"].get("content", [{"text": ""}])[0]["text"]


@pytest.mark.parametrize(
    "raw", ["https://speed.example\r\n.org", "https://speed.example.org\r\n/backend"]
)
def test_line_breaks_removed_by_the_url_parser_never_stay_in_the_server(raw):
    # urllib removes ASCII tab, CR and LF from a URL before parsing it (bpo-43882),
    # so they cannot become header injection; the result must be free of them.
    parsed = parse_server(raw)
    assert parsed is not None
    assert not any(c in parsed[0] + parsed[1] for c in "\r\n\t")


@pytest.mark.parametrize(
    "raw",
    [
        "https://127.0.0.1/",
        "https://localhost/",
        "https://[::1]/",
        "https://169.254.169.254/",
        "https://10.0.0.1/",
        "https://192.168.0.1/",
        "https://172.16.0.1/",
        "https://[::ffff:127.0.0.1]/",
        "https://0.0.0.0/",
    ],
)
def test_local_and_private_servers_are_only_reachable_when_configured(raw):
    # The server is chosen by the person or the system, never by the model: the tool
    # takes no arguments. A local LibreSpeed server is a legitimate configuration, so
    # the URL itself is accepted; what matters is that a call cannot name another one.
    assert parse_server(raw) is not None
    clock = Clock()
    fake = Fake(clock)
    client = Client(raw, transport=fake, clock=clock, env={})
    result = mcp_call(client, {"server": "https://evil.example.com"})
    assert result["isError"] is True
    assert fake.urls == []


def test_the_environment_cannot_be_overridden_by_tool_arguments():
    clock = Clock()
    fake = Fake(clock)
    client = Client(transport=fake, clock=clock, env={"VILNA_SPEEDTEST_SERVER": SERVER})
    for args in (
        {"server": "https://127.0.0.1"},
        {"url": "file:///etc/passwd"},
        {"host": "169.254.169.254"},
        {"VILNA_SPEEDTEST_SERVER": "https://evil.example.com"},
    ):
        result = mcp_call(client, args)
        assert result["isError"] is True
    assert fake.urls == []


def test_the_transport_refuses_userinfo_other_hosts_and_other_schemes():
    t = UrllibTransport("speed.example.org")
    for url in (
        "https://speed.example.org@127.0.0.1/x",
        "https://evil.example.com/x",
        "https://speed.example.org.evil.example.com/x",
        "http://speed.example.org/x",
        "file:///etc/passwd",
        "https://SPEED.EXAMPLE.ORG.evil/x",
    ):
        with pytest.raises(SpeedError):
            t.get(url, timeout=1, max_bytes=10)
        with pytest.raises(SpeedError):
            t.post(url, b"", timeout=1)


# -- hostile tool arguments ------------------------------------------------------------


@pytest.mark.parametrize(
    "args",
    [
        {"size": -1},
        {"size": 10**12},
        {"timeout": -5},
        {"timeout": 0},
        {"duration": float("nan")},
        {"server": None},
        [],
        "x",
        3,
        True,
    ],
)
def test_any_argument_is_refused_before_a_request(args):
    clock = Clock()
    fake = Fake(clock)
    result = mcp_call(Client(SERVER, transport=fake, clock=clock, env={}), args)
    assert result["isError"] is True
    assert fake.urls == []


# -- interrupted connections and odd transports ----------------------------------------


def test_a_reset_mid_download_is_an_honest_no():
    def reset(fake, url, max_bytes):
        if "garbage" in url and fake.gets > 7:
            raise SpeedError("connect")
        return 4 * MB if "garbage" in url else 0

    out, _ = run_fake(lambda c: Fake(c, get=reset))
    assert honest_no(out), out


def test_a_reset_mid_upload_is_an_honest_no():
    def reset(fake, url, data):
        if fake.posts > 2:
            raise SpeedError("connect")

    out, _ = run_fake(lambda c: Fake(c, post=reset))
    assert honest_no(out), out


def test_a_clock_that_goes_backwards_never_gives_a_negative_speed():
    class Back:
        def __init__(self):
            self.t = 100.0

        def __call__(self):
            self.t -= 0.5
            return self.t

    clock = Back()
    out = Client(SERVER, transport=Fake(clock), clock=clock, env={}).run()
    assert out["available"] is False or all(
        finite_or_none(out.get(k)) and (out.get(k) is None or out.get(k) >= 0)
        for k in ("download_mbit_s", "upload_mbit_s", "ping_ms", "jitter_ms")
    )


def test_a_download_that_rounds_to_zero_does_not_raise():
    out, _ = run_fake(lambda c: Fake(c, get=lambda f, u, m: 1 if "garbage" in u else 0, step=1.0))
    assert "exception" not in out, out
    if out["available"]:
        assert finite_or_none(out["download_mbit_s"])
        assert finite_or_none(out.get("minutes_per_100_mb"))


test_a_download_that_rounds_to_zero_does_not_raise = pytest.mark.xfail(
    strict=True,
    reason="a download speed that rounds to 0.0 Mbit/s is not None, so "
    "minutes_per_100_mb divides by zero (ZeroDivisionError)",
)(test_a_download_that_rounds_to_zero_does_not_raise)


def test_a_download_that_rounds_to_zero_is_a_result_through_mcp_not_an_internal_error():
    clock = Clock()
    fake = Fake(clock, get=lambda f, u, m: 1 if "garbage" in u else 0, step=1.0)
    result = mcp_call(Client(SERVER, transport=fake, clock=clock, env={}))
    assert "ZeroDivisionError" not in result["content"][0]["text"]


test_a_download_that_rounds_to_zero_is_a_result_through_mcp_not_an_internal_error = (
    pytest.mark.xfail(
        strict=True,
        reason="the ZeroDivisionError of a near-zero download reaches the caller as the "
        "tool error 'ZeroDivisionError: float division by zero'",
    )(test_a_download_that_rounds_to_zero_is_a_result_through_mcp_not_an_internal_error)
)


def test_every_reported_number_is_finite():
    for step in (0.5, 1e-9, 10.0):
        out, _ = run_fake(lambda c, s=step: Fake(c, step=s))
        for key in ("ping_ms", "jitter_ms", "download_mbit_s", "upload_mbit_s", "data_used_mb"):
            assert finite_or_none(out.get(key)), (step, out)


def test_an_upload_that_takes_no_time_is_not_reported_as_a_number():
    class NoTime(Fake):
        def post(self, url, data, *, timeout):
            self.posts += 1

    out, _ = run_fake(NoTime)
    assert "exception" not in out
    assert out.get("upload_mbit_s") is None


def test_empty_downloads_do_not_loop_forever():
    out, fake = run_fake(lambda c: Fake(c, get=lambda f, u, m: 0))
    assert "exception" not in out
    assert fake.gets < 100
    assert out.get("download_mbit_s") is None


# -- the real transport against a loopback HTTPS server --------------------------------

needs_openssl = pytest.mark.skipif(shutil.which("openssl") is None, reason="openssl not found")


class Loopback(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    mode = "ok"
    hits: list[tuple[str, str]] = []

    def log_message(self, *args):
        pass

    def _send(self, code, body=b"", headers=None):
        self.send_response(code)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        Loopback.hits.append(("GET", self.path))
        m = Loopback.mode
        port = self.server.server_port
        if m == "ok":
            return self._send(200, b"x" * 4_000_000 if "garbage" in self.path else b"")
        if m == "redirect_local":
            return self._send(302, b"", {"Location": f"https://127.0.0.1:{port}/empty.php"})
        if m == "redirect_meta":
            return self._send(302, b"", {"Location": "https://169.254.169.254/latest/"})
        if m == "redirect_http":
            return self._send(301, b"", {"Location": "http://127.0.0.1/"})
        if m == "redirect_file":
            return self._send(302, b"", {"Location": "file:///etc/passwd"})
        if m == "empty":
            return self._send(200, b"")
        if m in ("truncated", "truncated_download_only"):
            if m == "truncated_download_only" and "garbage" not in self.path:
                return self._send(200, b"")
            self.send_response(200)
            self.send_header("Content-Length", "4000000")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(b"x" * 1000)
            self.close_connection = True
            return None
        if m == "chunked_truncated":
            self.send_response(200)
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            self.wfile.write(b"3e8\r\n" + b"x" * 1000 + b"\r\n")
            self.wfile.flush()
            self.close_connection = True
            return None
        if m == "hang":
            time.sleep(4)
            return None
        if m == "huge":
            return self._send(200, b"x" * 20_000_000 if "garbage" in self.path else b"")
        if m == "huge_ping":
            return self._send(200, b"x" * 1_000_000)
        if m == "infinite":
            self.send_response(200)
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            try:
                while True:
                    self.wfile.write(b"10000\r\n" + b"x" * 65536 + b"\r\n")
                    self.wfile.flush()
            except OSError:
                return None
        if m == "500":
            return self._send(500, b"err")
        if m == "html":
            return self._send(200, b"<html>not a speed test server</html>")
        return self._send(404)

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        self.rfile.read(n)
        Loopback.hits.append(("POST", self.path))
        if Loopback.mode == "post_reset":
            self.connection.close()
            self.close_connection = True
            return None
        return self._send(200, b"")


class QuietServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass


@pytest.fixture(scope="module")
def loopback(tmp_path_factory):
    if shutil.which("openssl") is None:
        pytest.skip("openssl not found")
    d = tmp_path_factory.mktemp("tls")
    cert, key = d / "cert.pem", d / "key.pem"
    subprocess.run(
        [
            "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
            "-keyout", str(key), "-out", str(cert), "-days", "2", "-subj", "/CN=localhost",
            "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1",
        ],
        check=True,
        capture_output=True,
    )  # fmt: skip
    server = QuietServer(("127.0.0.1", 0), Loopback)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    server.socket = ctx.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_port, cert
    server.shutdown()
    server.server_close()


@pytest.fixture
def real(loopback, monkeypatch):
    port, cert = loopback
    monkeypatch.setenv("SSL_CERT_FILE", str(cert))
    monkeypatch.delenv("https_proxy", raising=False)
    monkeypatch.delenv("HTTPS_PROXY", raising=False)

    def go(mode, timeout=None):
        Loopback.mode = mode
        Loopback.hits = []
        old = cl.TIMEOUT
        if timeout is not None:
            cl.TIMEOUT = timeout
        try:
            started = time.monotonic()
            client = Client(f"https://127.0.0.1:{port}/")
            try:
                out = client.run()
            except Exception as e:  # noqa: BLE001
                out = {"exception": f"{type(e).__name__}: {e}"}
            return out, time.monotonic() - started, list(Loopback.hits)
        finally:
            cl.TIMEOUT = old

    return go


@needs_openssl
def test_loopback_https_server_gives_a_measurement(real):
    out, _, hits = real("ok")
    assert out.get("available") is True, out
    assert out["download_mbit_s"] > 0 and out["upload_mbit_s"] > 0
    assert all("@" not in path for _, path in hits)


@needs_openssl
@pytest.mark.parametrize(
    "mode", ["redirect_local", "redirect_meta", "redirect_http", "redirect_file"]
)
def test_redirects_are_refused_and_not_followed(real, mode):
    out, _, hits = real(mode)
    assert honest_no(out), out
    assert len(hits) == 1


@needs_openssl
def test_a_hanging_server_ends_with_a_timeout(real):
    out, spent, _ = real("hang", timeout=1.0)
    assert honest_no(out), out
    assert out["reason"] == "timeout"
    assert spent < 4


@needs_openssl
@pytest.mark.parametrize("mode", ["huge", "huge_ping", "infinite"])
def test_bodies_over_the_byte_cap_are_refused(real, mode):
    out, spent, _ = real(mode, timeout=2.0)
    assert honest_no(out), out
    assert out["reason"] == "size"
    assert spent < 10


@needs_openssl
def test_a_server_error_is_an_honest_no(real):
    out, _, _ = real("500")
    assert honest_no(out), out
    assert out["reason"] == "http"


@needs_openssl
def test_an_upload_connection_closed_by_the_server_is_an_honest_no(real):
    out, _, _ = real("post_reset")
    assert honest_no(out), out


@needs_openssl
def test_a_chunked_body_cut_short_never_becomes_a_speed(real):
    out, _, _ = real("chunked_truncated")
    assert "download_mbit_s" not in out or out.get("available") is False, out


@needs_openssl
@pytest.mark.parametrize("mode", ["truncated", "truncated_download_only"])
def test_a_download_cut_short_before_its_content_length_is_not_counted_as_received(real, mode):
    out, _, _ = real(mode)
    # Each 4 MB chunk arrives as 1000 bytes because the server closes early.
    assert honest_no(out), out


for _name in ("test_a_download_cut_short_before_its_content_length_is_not_counted_as_received",):
    globals()[_name] = pytest.mark.xfail(
        strict=True,
        reason="a body shorter than its Content-Length ends the read without an error, so "
        "the partial bytes are counted and a speed is reported as available",
    )(globals()[_name])


@needs_openssl
def test_an_untrusted_certificate_is_an_honest_tls_failure(loopback, monkeypatch):
    port, _ = loopback
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    Loopback.mode = "ok"
    out = Client(f"https://127.0.0.1:{port}/").run()
    assert honest_no(out), out
    assert out["reason"] == "tls"


def test_a_closed_port_is_an_honest_no():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    out = Client(f"https://127.0.0.1:{port}/").run()
    assert honest_no(out), out


def test_the_result_is_json_serialisable_without_nan():
    clock = Clock()
    out = Client(SERVER, transport=Fake(clock), clock=clock, env={}).run()
    json.dumps(out, allow_nan=False)
