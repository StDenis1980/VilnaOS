# SPDX-License-Identifier: GPL-3.0-or-later
"""Gloxi for other programs (gloxi.endpoint, gloxi.appkeys): ADR 0016, option A."""

from __future__ import annotations

import json
import stat
import threading
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fake_server import FakeLlamaServer

from gloxi import endpoint, localkey
from gloxi.appkeys import AppKeyError, KeyStore
from gloxi.cli import main as cli_main
from gloxi.config import ConfigError, load_settings
from gloxi.engine import CODE_URL


class FimServer(FakeLlamaServer):
    """Answers /infill and /v1/completions like llama-server, and remembers the path."""

    def __init__(self) -> None:
        super().__init__()
        self.paths: list[str] = []

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.paths.append(request.url.path)
        if request.url.path.endswith("/chat/completions"):
            return super()._handle(request)
        self.requests.append(json.loads(request.content))
        return httpx.Response(200, json={"content": "    return a * b\n"})


@pytest.fixture
def store(tmp_path):
    return KeyStore(tmp_path / "app-keys.json")


def serve(store, upstream, *, fim_url: str = "", chat_key: str | None = None):
    upstreams = endpoint.Upstreams(
        "http://127.0.0.1:8080/v1",
        "local",
        chat_key=chat_key,
        fim_url=fim_url,
        transport=upstream.transport(),
    )
    return endpoint.Endpoint(store, upstreams, 0).start()


@pytest.fixture
def running(store):
    fake = FimServer()
    started = []

    def start(**kwargs):
        ep = serve(store, fake, **kwargs)
        started.append(ep)
        return ep, fake, httpx.Client(base_url=f"http://127.0.0.1:{ep.port}", timeout=10)

    yield start
    for ep in started:
        ep.stop()


def auth(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


# -- keys ------------------------------------------------------------------------------


def test_the_key_file_keeps_only_a_hash_and_only_its_owner_can_read_it(store):
    key = store.add("VS Code")
    text = store.path.read_text(encoding="utf-8")
    assert key not in text
    assert stat.S_IMODE(store.path.stat().st_mode) & 0o077 == 0
    assert store.who(key) == "VS Code"


def test_a_revoked_key_no_longer_opens_anything(store):
    key = store.add("Zed")
    assert store.revoke("zed")
    assert store.who(key) is None
    assert not store.revoke("Zed")


def test_one_program_one_key(store):
    store.add("VS Code")
    with pytest.raises(AppKeyError):
        store.add("vs code")


def test_a_damaged_key_file_lets_nobody_in(store):
    key = store.add("VS Code")
    store.path.write_text("{not json", encoding="utf-8")
    assert store.who(key) is None


# -- the server ------------------------------------------------------------------------


def test_without_a_valid_key_nothing_reaches_the_model(store, running):
    _ep, fake, client = running()
    for headers in ({}, auth("gloxi-wrong"), auth(localkey.KEY)):
        r = client.post(
            "/v1/chat/completions",
            json={"messages": [{"role": "user", "content": "hi"}]},
            headers=headers,
        )
        assert r.status_code == 401
        assert "error" in r.json()
    assert fake.requests == []


def test_a_program_chats_with_the_local_model_under_gloxis_name(store, running):
    key = store.add("Continue")
    _ep, fake, client = running(chat_key="local-server-key")
    r = client.post(
        "/v1/chat/completions",
        json={"model": "gpt-4o", "id_slot": 0, "messages": [{"role": "user", "content": "hi"}]},
        headers=auth(key),
    )
    assert r.status_code == 200
    assert r.json()["choices"][0]["message"]["content"] == fake.reply
    sent = fake.requests[-1]
    # The program cannot pick a model Gloxi does not have, nor Gloxi's own cache slot.
    assert sent["model"] == "local"
    assert "id_slot" not in sent


def test_the_local_server_gets_its_own_key_not_the_programs(store):
    seen = {}

    class Recorder(FakeLlamaServer):
        def _handle(self, request):
            seen["auth"] = request.headers.get("authorization")
            return super()._handle(request)

    key = store.add("Cline")
    ep = serve(store, Recorder(), chat_key="local-server-key")
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{ep.port}") as client:
            client.post("/v1/chat/completions", json={"messages": []}, headers=auth(key))
    finally:
        ep.stop()
    assert seen["auth"] == "Bearer local-server-key"


def test_a_streamed_answer_arrives_whole(store, running):
    key = store.add("Zed")
    _ep, fake, client = running()
    body = {"stream": True, "messages": [{"role": "user", "content": "hi"}]}
    with client.stream("POST", "/v1/chat/completions", json=body, headers=auth(key)) as r:
        assert r.headers["content-type"].startswith("text/event-stream")
        text = "".join(r.iter_text())
    pieces = [
        json.loads(line[6:])["choices"][0]["delta"].get("content", "")
        for line in text.splitlines()
        if line.startswith("data: {")
    ]
    assert "".join(pieces) == fake.reply
    assert text.rstrip().endswith("data: [DONE]")


def test_inline_suggestions_are_refused_without_the_code_model(store, running):
    key = store.add("VS Code")
    _ep, fake, client = running()
    r = client.post("/v1/completions", json={"prompt": "def f("}, headers=auth(key))
    assert r.status_code == 503
    assert "code model" in r.json()["error"]["message"]
    assert fake.requests == []  # not sent to the chat model instead


def test_inline_suggestions_go_to_the_code_model(store, running):
    key = store.add("VS Code")
    _ep, fake, client = running(fim_url="http://127.0.0.1:8081/v1")
    r = client.post(
        "/infill",
        json={"input_prefix": "def mul(a, b):\n", "input_suffix": ""},
        headers=auth(key),
    )
    assert r.status_code == 200
    r = client.post("/v1/completions", json={"prompt": "x", "model": "any"}, headers=auth(key))
    assert r.status_code == 200
    r = client.post("/completion", json={"prompt": "x"}, headers=auth(key))
    assert r.status_code == 200
    assert fake.paths == ["/infill", "/v1/completions", "/completion"]
    models = client.get("/v1/models", headers=auth(key)).json()["data"]
    assert {m["id"] for m in models} == {endpoint.CHAT_MODEL_ID, endpoint.FIM_MODEL_ID}


def test_a_web_address_that_points_here_is_refused(store, running):
    key = store.add("VS Code")
    _ep, fake, client = running()
    r = client.get("/v1/models", headers={**auth(key), "Host": "evil.example:8866"})
    assert r.status_code == 403


def test_browsers_get_no_permission_to_read_answers(store, running):
    key = store.add("VS Code")
    _ep, _fake, client = running()
    r = client.get("/v1/models", headers={**auth(key), "Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in r.headers


def test_a_request_too_large_is_refused_before_it_is_read(store, running, monkeypatch):
    monkeypatch.setattr(endpoint, "MAX_BODY", 100)
    key = store.add("VS Code")
    _ep, fake, client = running()
    r = client.post("/v1/chat/completions", content=b"{" + b" " * 200 + b"}", headers=auth(key))
    assert r.status_code == 413
    assert fake.requests == []


def test_a_model_that_does_not_answer_is_a_clear_error(store):
    def down(request):
        raise httpx.ConnectError("refused", request=request)

    key = store.add("VS Code")
    upstreams = endpoint.Upstreams(
        "http://127.0.0.1:8080/v1", "local", transport=httpx.MockTransport(down)
    )
    ep = endpoint.Endpoint(store, upstreams, 0).start()
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{ep.port}") as client:
            r = client.post("/v1/chat/completions", json={"messages": []}, headers=auth(key))
    finally:
        ep.stop()
    assert r.status_code == 502


# -- settings and start ----------------------------------------------------------------


def test_off_unless_the_person_turns_it_on(tmp_path):
    settings = load_settings(tmp_path / "none.toml", env={})
    assert settings.apps_enabled is False
    assert endpoint.start_from_settings(settings) is None


def test_the_code_model_must_be_on_this_computer(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[apps]\nfim_url = "http://example.com:8081/v1"\n', encoding="utf-8")
    with pytest.raises(ConfigError):
        load_settings(path, env={})


def test_a_busy_port_does_not_stop_gloxi(store):
    first = endpoint.Endpoint(
        store, endpoint.Upstreams("http://127.0.0.1:8080/v1", "local"), 0
    ).start()
    told = []
    try:
        local = SimpleNamespace(url="http://127.0.0.1:8080/v1", model="local", api_key=None)
        settings = SimpleNamespace(
            apps_enabled=True, apps_port=first.port, apps_fim_url="", local=local
        )
        assert endpoint.start_from_settings(settings, store=store, report=told.append) is None
    finally:
        first.stop()
    assert told


# -- the command -----------------------------------------------------------------------


def test_gloxi_apps_add_list_revoke(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert cli_main(["apps", "add", "VS", "Code"]) == 0
    key = capsys.readouterr().out.strip().splitlines()[-1]
    assert KeyStore(tmp_path / "gloxi" / "app-keys.json").who(key) == "VS Code"
    assert cli_main(["apps", "list"]) == 0
    assert "VS Code" in capsys.readouterr().out
    assert cli_main(["apps", "revoke", "VS Code"]) == 0
    assert cli_main(["apps", "revoke", "VS Code"]) == 1


# -- the code model --------------------------------------------------------------------


class FakeEngine:
    url = "http://127.0.0.1:8867/v1"

    def __init__(self, *, fail: bool = False) -> None:
        self.go = threading.Event()
        self.fail = fail
        self.stopped = False

    def start(self) -> None:
        self.go.wait(5)
        if self.fail:
            raise RuntimeError("no memory")

    def stop(self) -> None:
        self.stopped = True


def test_suggestions_wait_for_the_code_model_then_go_to_it(store, running):
    key = store.add("VS Code")
    ep, fake, client = running()
    engine = FakeEngine()
    thread = ep.start_code_model(engine)
    r = client.post("/infill", json={"input_prefix": "def f("}, headers=auth(key))
    assert r.status_code == 503
    assert "starting" in r.json()["error"]["message"]
    engine.go.set()
    thread.join(5)
    r = client.post("/infill", json={"input_prefix": "def f("}, headers=auth(key))
    assert r.status_code == 200
    assert fake.paths == ["/infill"]
    ep.stop()
    assert engine.stopped


def test_a_code_model_that_fails_leaves_the_chat_working(store, running):
    key = store.add("VS Code")
    ep, fake, client = running()
    engine = FakeEngine(fail=True)
    engine.go.set()
    ep.start_code_model(engine).join(5)
    r = client.post("/v1/completions", json={"prompt": "x"}, headers=auth(key))
    assert r.status_code == 503
    assert "could not start" in r.json()["error"]["message"]
    r = client.post("/v1/chat/completions", json={"messages": []}, headers=auth(key))
    assert r.status_code == 200


def test_the_code_model_runs_without_the_chat_template():
    from gloxi.engine import CODE_SERVER_ARGS, SERVER_ARGS, Engine

    code = Engine("/usr/bin/llama-server", Path("m.gguf"), CODE_URL, args=CODE_SERVER_ARGS)
    chat = Engine("/usr/bin/llama-server", Path("m.gguf"), "http://127.0.0.1:8080/v1")
    assert "--jinja" not in code.argv
    assert "--jinja" in chat.argv and tuple(chat.argv[-len(SERVER_ARGS) :]) == SERVER_ARGS
    assert code.argv[code.argv.index("--port") + 1] != chat.argv[chat.argv.index("--port") + 1]


def test_the_code_model_is_never_downloaded_without_a_yes(tmp_path, monkeypatch, capsys):
    from gloxi import engine

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    fetched = []
    monkeypatch.setattr(engine, "download", lambda *a, **k: fetched.append(a))
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    assert cli_main(["apps", "code-model"]) == 1
    assert fetched == []
    out = capsys.readouterr().out
    assert "Apache-2.0" in out and "1.5B" in out
