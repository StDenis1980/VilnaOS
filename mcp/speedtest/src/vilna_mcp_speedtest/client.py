# SPDX-License-Identifier: Apache-2.0
"""Internet speed test against one LibreSpeed-compatible server.

The server is chosen by the person or the system (``VILNA_SPEEDTEST_SERVER``,
an ``https`` URL), never by the model: the tool takes no arguments. Only that
host is contacted, only over ``https``, redirects are refused, and no cookies,
no identifiers and no personal data are sent. Downloads are random bytes from
the server, uploads are zeros. The server necessarily sees the IP address of
the connection, as any web server does.

A transport and a clock can be injected so tests never touch the network. A
failed or missing measurement becomes an honest ``available: false`` result;
numbers are never invented.
"""

from __future__ import annotations

import http.client
import math
import os
import socket
import ssl
import statistics
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from gettext import gettext as _
from typing import Any, Protocol
from urllib.parse import urlsplit

SERVER_ENV = "VILNA_SPEEDTEST_SERVER"
SCHEME = "https"
USER_AGENT = "vilna-mcp-speedtest"
PING_ROUNDS = 5
DOWNLOAD_CHUNK_MB = 4
UPLOAD_CHUNK_MB = 2
MAX_DOWNLOAD_MB = 32
MAX_UPLOAD_MB = 16
PHASE_SECONDS = 6.0
TIMEOUT = 10.0
MAX_PING_BYTES = 4096
MB = 1_000_000

NO_SERVER = _("No speed test: no test server is set up.")
NO_RESULT = _("No speed test result.")


class SpeedError(Exception):
    """The transport could not complete a request (network, size, host, timeout)."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


class Transport(Protocol):
    def get(self, url: str, *, timeout: float, max_bytes: int) -> int:
        """Read the body, return the number of bytes read, or raise ``SpeedError``."""

    def post(self, url: str, data: bytes, *, timeout: float) -> None:
        """Send ``data``, discard the answer, or raise ``SpeedError``."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


class UrllibTransport:
    """https only, to one host, no redirects, no cookies, bounded reads."""

    def __init__(self, host: str) -> None:
        self.host = host
        self._opener = urllib.request.build_opener(_NoRedirect)

    def _check(self, url: str) -> None:
        parts = urlsplit(url)
        if parts.scheme != SCHEME or parts.hostname != self.host:
            raise SpeedError("host")

    def _open(self, req: urllib.request.Request, timeout: float):
        try:
            return self._opener.open(req, timeout=timeout)
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise SpeedError(failure_reason(e)) from e

    def get(self, url: str, *, timeout: float, max_bytes: int) -> int:
        self._check(url)
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})  # noqa: S310
        total = 0
        with self._open(req, timeout) as resp:
            expected = resp.length
            while True:
                try:
                    block = resp.read(65536)
                except (OSError, http.client.IncompleteRead) as e:
                    raise SpeedError(type(e).__name__) from e
                if not block:
                    if expected is not None and total != expected:
                        raise SpeedError("truncated")
                    return total
                total += len(block)
                if total > max_bytes:
                    raise SpeedError("size")

    def post(self, url: str, data: bytes, *, timeout: float) -> None:
        self._check(url)
        req = urllib.request.Request(  # noqa: S310
            url,
            data=data,
            method="POST",
            headers={"User-Agent": USER_AGENT, "Content-Type": "application/octet-stream"},
        )
        with self._open(req, timeout) as resp:
            try:
                resp.read(MAX_PING_BYTES)
            except OSError as e:
                raise SpeedError(type(e).__name__) from e


def failure_reason(e: BaseException) -> str:
    """Why a request failed, in a few fixed words: ``dns``, ``tls``, ``timeout``, ``connect``,
    ``http`` or ``other``. A dead DNS and a dead network are different problems."""
    inner = e.reason if isinstance(e, urllib.error.URLError) else e
    if isinstance(e, urllib.error.HTTPError):
        return "http"
    if isinstance(inner, socket.gaierror):
        return "dns"
    if isinstance(inner, TimeoutError | socket.timeout):
        return "timeout"
    if isinstance(inner, ssl.SSLError):
        return "tls"
    if isinstance(inner, ConnectionError | OSError):
        return "connect"
    return "other"


REASON_TEXT = {
    "dns": _("The name of the test server could not be resolved (DNS)."),
    "connect": _("The test server could not be reached."),
    "timeout": _("The test server did not answer in time."),
    "tls": _("The secure connection to the test server failed."),
    "http": _("The test server refused the request."),
}
SLOW_MBIT = 5.0
FAST_MBIT = 50.0


def parse_server(raw: str | None) -> tuple[str, str] | None:
    """``(base_url, host)`` of a usable server URL, or ``None``."""
    if not raw or not isinstance(raw, str) or len(raw) > 300:
        return None
    try:
        parts = urlsplit(raw.strip())
        host = parts.hostname
        parts.port  # noqa: B018 - raises ValueError on a bad port
    except ValueError:
        return None
    if parts.scheme != SCHEME or not host or parts.username or parts.password:
        return None
    if parts.query or parts.fragment:
        return None
    return f"{SCHEME}://{parts.netloc}{parts.path.rstrip('/')}", host


def _mbit(num_bytes: int, seconds: float) -> float | None:
    if num_bytes <= 0 or seconds <= 0 or not math.isfinite(seconds):
        return None
    return round(num_bytes * 8 / seconds / 1_000_000, 1)


class Client:
    def __init__(
        self,
        server: str | None = None,
        *,
        transport: Transport | None = None,
        clock: Callable[[], float] = time.monotonic,
        env: Mapping[str, str] | None = None,
    ) -> None:
        env = os.environ if env is None else env
        self.server = parse_server(server if server is not None else env.get(SERVER_ENV))
        self.transport = transport
        self.clock = clock

    def run(self) -> dict:
        if self.server is None:
            return {"available": False, "reason": "no_server", "message": NO_SERVER}
        base, host = self.server
        transport = self.transport or UrllibTransport(host)
        out: dict[str, Any] = {"available": False, "server_host": host}
        try:
            ping = self._ping(transport, base)
            down_bytes, down_s = self._download(transport, base)
            up_bytes, up_s = self._upload(transport, base)
        except SpeedError as e:
            out.update(reason=e.reason, message=REASON_TEXT.get(e.reason, NO_RESULT))
            return out
        down, up = _mbit(down_bytes, down_s), _mbit(up_bytes, up_s)
        if down is None and up is None:
            out.update(reason="no_data", message=NO_RESULT)
            return out
        out.update(
            available=True,
            ping_ms=ping[0],
            jitter_ms=ping[1],
            download_mbit_s=down,
            upload_mbit_s=up,
            data_used_mb=round((down_bytes + up_bytes) / MB, 1),
        )
        if down:
            out["quality"] = "slow" if down < SLOW_MBIT else "fast" if down >= FAST_MBIT else "ok"
            # For the person's questions about how long a download takes.
            out["minutes_per_100_mb"] = round(100 * 8 / down / 60, 2)
        return out

    def _ping(self, transport: Transport, base: str) -> tuple[float, float]:
        times: list[float] = []
        for i in range(PING_ROUNDS):
            start = self.clock()
            transport.get(f"{base}/empty.php?r={i}", timeout=TIMEOUT, max_bytes=MAX_PING_BYTES)
            times.append((self.clock() - start) * 1000)
        jitter = statistics.mean(abs(a - b) for a, b in zip(times, times[1:], strict=False))
        return round(min(times), 1), round(jitter, 1)

    def _download(self, transport: Transport, base: str) -> tuple[int, float]:
        total, spent = 0, 0.0
        while total < MAX_DOWNLOAD_MB * MB and spent < PHASE_SECONDS:
            start = self.clock()
            url = f"{base}/garbage.php?ckSize={DOWNLOAD_CHUNK_MB}&r={total}"
            got = transport.get(url, timeout=TIMEOUT, max_bytes=(DOWNLOAD_CHUNK_MB + 1) * MB)
            spent += self.clock() - start
            total += got
        return total, spent

    def _upload(self, transport: Transport, base: str) -> tuple[int, float]:
        chunk = bytes(UPLOAD_CHUNK_MB * MB)
        total, spent = 0, 0.0
        while total < MAX_UPLOAD_MB * MB and spent < PHASE_SECONDS:
            start = self.clock()
            transport.post(f"{base}/empty.php?r={total}", chunk, timeout=TIMEOUT)
            spent += self.clock() - start
            total += len(chunk)
        return total, spent
