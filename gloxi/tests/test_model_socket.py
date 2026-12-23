# SPDX-License-Identifier: GPL-3.0-or-later
"""The local model behind a Unix socket (``unix:/path/name.sock``)."""

from __future__ import annotations

import json
import socketserver
import tempfile
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler
from pathlib import Path

import pytest

from gloxi import localkey
from gloxi.config import ConfigError, ModelEndpoint, check_addresses, load_settings
from gloxi.endpoint import Upstreams
from gloxi.engine import Engine, listening
from gloxi.llm import ChatClient


class Model(BaseHTTPRequestHandler):
    seen: list[tuple[str, str | None]] = []

    def log_message(self, *args: object) -> None:
        pass

    def address_string(self) -> str:
        return "socket"

    def _answer(self) -> None:
        self.seen.append((self.path, self.headers.get("Authorization")))
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        body = json.dumps({"choices": [{"message": {"content": "привіт"}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = _answer


@pytest.fixture
def model() -> Iterator[str]:
    # A short folder: a socket path has room for 107 bytes only.
    with tempfile.TemporaryDirectory(dir="/tmp") as folder:
        path = f"{folder}/m.sock"
        Model.seen = []
        with socketserver.ThreadingUnixStreamServer(path, Model) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            yield f"unix:{path}"
            server.shutdown()


def test_the_client_talks_to_the_socket_with_the_key(model):
    with ChatClient(ModelEndpoint(url=model, model="local", api_key="k1")) as client:
        assert client.complete([{"role": "user", "content": "hi"}]) == "привіт"
    assert listening(model)
    assert Model.seen[0] == ("/v1/chat/completions", "Bearer k1")
    assert Model.seen[1][0] == "/health"


def test_gloxi_for_other_programs_reaches_the_socket(model):
    upstreams = Upstreams(model, "local")
    try:
        url = f"{upstreams.chat_url}/chat/completions"
        assert upstreams.chat_http.post(url, json={}).status_code == 200
    finally:
        upstreams.close()


@pytest.mark.parametrize(
    "url", ["unix:", "unix:m.sock", "unix:/run/model", "unix:/a\n.sock", "unix:/" + "a" * 120]
)
def test_a_socket_address_that_cannot_work_is_refused(url):
    assert localkey.socket_path(url) is None
    assert not localkey.is_local_url(url)


def test_settings_take_a_socket_for_the_local_model_only(tmp_path):
    env = {"GLOXI_LOCAL_URL": "unix:///run/vilna-llm/llm.sock"}
    settings = check_addresses(load_settings(tmp_path / "none.toml", env))
    assert localkey.socket_path(settings.local.url) == "/run/vilna-llm/llm.sock"
    cloud = tmp_path / "config.toml"
    cloud.write_text('[cloud]\nurl = "unix:/run/x.sock"\nmodel = "m"\n')
    with pytest.raises(ConfigError):
        check_addresses(load_settings(cloud, {}))


def test_in_the_flatpak_the_model_gets_a_socket_of_the_sandbox(tmp_path):
    env = {"FLATPAK_ID": "io.github.stdenis1980.Gloxi", "XDG_RUNTIME_DIR": "/run/user/1000"}
    url = load_settings(tmp_path / "none.toml", env).local.url
    assert localkey.socket_path(url) == "/run/user/1000/gloxi-model.sock"
    # Outside it a llama-server started by hand is still found on its port.
    assert load_settings(tmp_path / "none.toml", {}).local.url.startswith("http://127.0.0.1:")


def test_the_engine_listens_on_the_socket_and_clears_a_stale_one(tmp_path):
    with tempfile.TemporaryDirectory(dir="/tmp") as folder:
        path = Path(folder) / "m.sock"
        engine = Engine("llama-server", tmp_path / "m.gguf", f"unix:{path}")
        assert str(path) in engine.argv and "--port" not in engine.argv
        stale = socketserver.UnixStreamServer(str(path), Model)
        stale.server_close()  # the file stays, as after a killed server
        engine._remove_socket()
        assert not path.exists()
        path.write_text("not a socket")
        engine._remove_socket()
        assert path.exists()
