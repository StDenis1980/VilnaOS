# SPDX-License-Identifier: GPL-3.0-or-later
"""Gloxi for other programs: an OpenAI-compatible address for code editors (ADR 0016, A).

Continue, Cline, Roo Code, Zed, JetBrains and Neovim plug-ins can talk to any
OpenAI-compatible server. They get Gloxi's, not llama-server itself:

- Off until the person turns it on (``[apps] enabled``), and only on 127.0.0.1.
- Each program has its own key (``gloxi apps add``, gloxi.appkeys); without one,
  or with a revoked one, the answer is 401. Web pages cannot send the key: there
  are no CORS headers, so a browser stops the request before it leaves.
- The model on this computer only. The cloud for other programs needs the
  privacy gateway's code mode first (ADR 0016, point 2), so it is not offered.
- Inline suggestions (``/v1/completions``, ``/infill``) go to the code model's
  server (``[apps] fim_url``); without one they are refused, not sent to the
  chat model, which is not trained for them and is slow.
- One line per request in the log: program, path, status. Never the code.
"""

from __future__ import annotations

import json
import sys
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import httpx

from gloxi import localkey
from gloxi.appkeys import KeyStore

HOST = "127.0.0.1"
# Larger than any file an editor sends as context, small enough not to fill memory.
MAX_BODY = 8 << 20
CHAT_MODEL_ID = "gloxi"
FIM_MODEL_ID = "gloxi-code"
# What a program may never choose: llama-server's slot belongs to Gloxi's own conversation.
_DROPPED = ("id_slot",)

FIM_MISSING = (
    "Inline suggestions need Gloxi's code model, and it is not set up on this computer yet."
)


def _log(line: str) -> None:
    print(f"gloxi apps: {line}", file=sys.stderr, flush=True)


class Upstreams:
    """Where requests go: the chat model and, if there is one, the code model."""

    def __init__(
        self,
        chat_url: str,
        chat_model: str,
        *,
        chat_key: str | None = None,
        fim_url: str = "",
        transport: httpx.BaseTransport | None = None,
        timeout: float = 300.0,
    ) -> None:
        self.chat_url = chat_url.rstrip("/")
        self.chat_model = chat_model
        self.chat_headers = localkey.headers_for(self.chat_url, chat_key)
        self.fim_url = fim_url.rstrip("/")
        self.fim_headers = localkey.headers_for(self.fim_url) if self.fim_url else {}
        self.http = httpx.Client(timeout=httpx.Timeout(timeout, connect=5.0), transport=transport)

    def close(self) -> None:
        self.http.close()

    def models(self) -> list[str]:
        return [CHAT_MODEL_ID, *([FIM_MODEL_ID] if self.fim_url else [])]


def _error(status: int, message: str, kind: str = "invalid_request_error") -> tuple[int, bytes]:
    body = {"error": {"message": message, "type": kind, "code": status}}
    return status, json.dumps(body, ensure_ascii=False).encode("utf-8")


def _host_is_local(value: str | None) -> bool:
    """The Host header names this computer; anything else is a rebound web address."""
    if not value:
        return False
    host = value.strip().lower()
    if host.startswith("["):
        host = host[1 : host.find("]")] if "]" in host else host
    else:
        host = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
    return host in localkey.LOOPBACK


def make_handler(store: KeyStore, upstreams: Upstreams) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "Gloxi"
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            pass  # our own line instead, without the address and the query

        # -- answering -----------------------------------------------------------------

        def _send(self, status: int, body: bytes, kind: str = "application/json") -> None:
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _refuse(self, status: int, message: str, app: str = "-") -> None:
            code, body = _error(status, message)
            _log(f"{app} {self.command} {self.path.split('?', 1)[0]} {code}")
            # The body may still be unread: close, or its bytes would be taken for
            # the next request on this connection.
            self.close_connection = True
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

        def _app(self) -> str | None:
            """The program behind this request, after the checks every request passes."""
            if not _host_is_local(self.headers.get("Host")):
                self._refuse(403, "Gloxi answers only addresses on this computer.")
                return None
            auth = self.headers.get("Authorization", "")
            key = auth[7:].strip() if auth[:7].lower() == "bearer " else ""
            app = store.who(key) if key else None
            if app is None:
                self._refuse(401, "This program has no valid Gloxi key. Make one: gloxi apps add")
            return app

        def _body(self, app: str) -> dict | None:
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                self._refuse(411, "The request needs a Content-Length.", app)
                return None
            if length < 0 or length > MAX_BODY:
                self._refuse(413, "The request is too large.", app)
                return None
            try:
                data = json.loads(self.rfile.read(length) or b"null")
            except (ValueError, RecursionError):
                self._refuse(400, "The request is not JSON.", app)
                return None
            if not isinstance(data, dict):
                self._refuse(400, "The request must be a JSON object.", app)
                return None
            for name in _DROPPED:
                data.pop(name, None)
            return data

        # -- methods -------------------------------------------------------------------

        def do_GET(self) -> None:  # noqa: N802 - http.server's name
            app = self._app()
            if app is None:
                return
            if self.path.split("?", 1)[0].rstrip("/") not in ("/v1/models", "/models"):
                self._refuse(404, "Not found.", app)
                return
            data = [{"id": m, "object": "model", "owned_by": "gloxi"} for m in upstreams.models()]
            body = json.dumps({"object": "list", "data": data}).encode("utf-8")
            _log(f"{app} GET /v1/models 200")
            self._send(200, body)

        def do_POST(self) -> None:  # noqa: N802
            app = self._app()
            if app is None:
                return
            path = self.path.split("?", 1)[0].rstrip("/")
            if path in ("/v1/chat/completions", "/chat/completions"):
                data = self._body(app)
                if data is None:
                    return
                data["model"] = upstreams.chat_model
                self._forward(
                    app,
                    f"{upstreams.chat_url}/chat/completions",
                    upstreams.chat_headers,
                    data,
                )
            elif path in ("/v1/completions", "/completions", "/infill"):
                data = self._body(app)
                if data is None:
                    return
                if not upstreams.fim_url:
                    self._refuse(503, FIM_MISSING, app)
                    return
                data.pop("model", None)
                target = (
                    _server_root(upstreams.fim_url) + "/infill"
                    if path == "/infill"
                    else f"{upstreams.fim_url}/completions"
                )
                self._forward(app, target, upstreams.fim_headers, data)
            else:
                self._refuse(404, "Not found.", app)

        def _forward(self, app: str, url: str, headers: dict[str, str], data: dict) -> None:
            request = upstreams.http.build_request(
                "POST", url, json=data, headers={**headers, "Accept": "*/*"}
            )
            try:
                response = upstreams.http.send(request, stream=True)
            except httpx.HTTPError as exc:
                self._refuse(502, f"Gloxi's model does not answer: {type(exc).__name__}", app)
                return
            try:
                kind = response.headers.get("content-type", "application/json")
                streaming = kind.startswith("text/event-stream")
                self.send_response(response.status_code)
                self.send_header("Content-Type", kind)
                if streaming:
                    # The length is not known: the connection ends with the answer.
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Connection", "close")
                    self.close_connection = True
                    self.end_headers()
                    for chunk in response.iter_bytes():
                        self.wfile.write(chunk)
                        self.wfile.flush()
                else:
                    body = response.read()
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                _log(f"{app} POST {self.path.split('?', 1)[0]} {response.status_code}")
            except (httpx.HTTPError, OSError) as exc:
                # The program went away, or the model stopped half-way: nothing more to send.
                _log(f"{app} POST {self.path.split('?', 1)[0]} cut off: {type(exc).__name__}")
                self.close_connection = True
            finally:
                response.close()

    return Handler


def _server_root(url: str) -> str:
    """llama-server's own paths (``/infill``) are beside ``/v1``, not under it."""
    return url[: -len("/v1")] if url.endswith("/v1") else url


class Endpoint:
    """The server in a thread of its own; ``stop`` ends it."""

    def __init__(
        self, store: KeyStore, upstreams: Upstreams, port: int, *, host: str = HOST
    ) -> None:
        self.upstreams = upstreams
        self.server = ThreadingHTTPServer((host, port), make_handler(store, upstreams))
        self.server.daemon_threads = True
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def port(self) -> int:
        return int(self.server.server_address[1])

    def start(self) -> Endpoint:
        self._thread.start()
        _log(f"listening on http://{HOST}:{self.port}/v1")
        return self

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.upstreams.close()


def start_from_settings(
    settings: Any, *, store: KeyStore | None = None, report: Callable[[str], None] = _log
) -> Endpoint | None:
    """Start Gloxi for other programs if the person turned it on; never stop Gloxi itself."""
    if not getattr(settings, "apps_enabled", False):
        return None
    upstreams = Upstreams(
        settings.local.url,
        settings.local.model,
        chat_key=settings.local.api_key,
        fim_url=settings.apps_fim_url,
    )
    try:
        return Endpoint(store or KeyStore(), upstreams, settings.apps_port).start()
    except OSError as exc:
        upstreams.close()
        report(f"cannot listen on {HOST}:{settings.apps_port}: {exc}")
        return None
