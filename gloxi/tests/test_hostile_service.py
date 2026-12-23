# SPDX-License-Identifier: GPL-3.0-or-later
"""Hostile input for gloxid and the larger-model upgrade (ADR 0025).

Covers ``service.py``, ``upgrade.py`` and the unit files in ``gloxi/systemd/``.
Every request is made-up; nothing is written outside a temporary folder and
nothing leaves the computer. Only behaviour that is already right is asserted,
and no test is skipped or expected to fail. The groups:

* broken JSON and requests that are not objects, including invalid UTF-8;
* a caller who is not the owner (``SO_PEERCRED``), as far as a test can go
  without becoming another user;
* parallel connections and a burst of requests on one connection;
* very long lines and very long fields;
* the upgrade state and the model file: a forged speed, a truncated file, a
  downgrade to a worse model when a better one is already there;
* permissions of the socket and of the unit files, by reading them and by
  binding a socket, never as root.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import socket
import stat
import threading
import time
from pathlib import Path

import httpx
import pytest
from test_service import Running, raw_exchange, wait_for

from gloxi import upgrade
from gloxi.engine import (
    BEST_MODEL,
    DEFAULT_MODEL,
    GPU_MODEL,
    LARGE_MODEL,
    EngineError,
    ModelFile,
    Plan,
    download,
    verified,
)
from gloxi.service import (
    LANGUAGE_RE,
    MAX_LINE,
    SESSION_RE,
    EventView,
    Service,
    bind,
    peer_uid,
)
from gloxi.translate import LANGUAGES, MAX_TEXT
from gloxi.upgrade import Machine, SpeedResult

GIB = 1024**3
SYSTEMD = Path(__file__).resolve().parents[1] / "systemd"
FAST = Machine(31 * GIB, 12 * GIB, 100 * GIB)


@pytest.fixture
def running(tmp_path):
    started = []

    def start(*args, **kwargs):
        r = Running(tmp_path, *args, **kwargs)
        started.append(r)
        return r

    yield start
    for r in started:
        r.close()


def connect(path: Path, timeout: float = 5.0) -> socket.socket:
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    sock.connect(str(path))
    return sock


def send_to_stranger_gate(sock: socket.socket, data: bytes) -> None:
    """Send to a service that may already have shut a stranger out.

    The service closes a foreign connection without reading it, so the write
    can race the close and meet a broken pipe: that, too, is no answer.
    """
    with contextlib.suppress(BrokenPipeError, ConnectionResetError):
        sock.sendall(data)


def recv_until_close(sock: socket.socket, timeout: float = 2.0) -> bytes:
    sock.settimeout(timeout)
    buf = b""
    try:
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            buf += chunk
    except TimeoutError:
        pass
    except OSError:
        pass
    return buf


def recv_replies(sock: socket.socket, count: int = 1, timeout: float = 5.0) -> list[dict]:
    """Read until ``count`` non-event messages or the connection closes."""
    sock.settimeout(timeout)
    buf = b""
    out: list[dict] = []
    end = time.monotonic() + timeout
    while len(out) < count and time.monotonic() < end:
        try:
            sock.settimeout(max(0.05, end - time.monotonic()))
            chunk = sock.recv(65536)
        except TimeoutError:
            break
        except OSError:
            break
        if not chunk:
            break
        buf += chunk
        while b"\n" in buf:
            raw, buf = buf.split(b"\n", 1)
            if not raw.strip():
                continue
            msg = json.loads(raw)
            if "event" not in msg:
                out.append(msg)
    return out


def send_request(path: Path, data: bytes, count: int = 1, timeout: float = 5.0) -> list[dict]:
    sock = connect(path, timeout)
    try:
        sock.sendall(data)
        return recv_replies(sock, count, timeout)
    finally:
        sock.close()


def unit_fields(path: Path) -> dict[str, list[str]]:
    """Key to values, comments stripped. A key may appear more than once.

    Lines that end with a backslash are joined, as systemd does.
    """
    fields: dict[str, list[str]] = {}
    pending = ""
    for raw in path.read_text(encoding="utf-8").splitlines():
        piece = raw.split("#", 1)[0].rstrip()
        if pending:
            piece = pending + piece.strip()
            pending = ""
        stripped = piece.strip()
        if stripped.endswith("\\"):
            pending = stripped[:-1]
            continue
        if not stripped or stripped.startswith("[") or "=" not in stripped:
            continue
        key, _, value = stripped.partition("=")
        fields.setdefault(key.strip(), []).append(value.strip())
    return fields


def tiny_model(data: bytes, name: str = "probe.gguf") -> ModelFile:
    return ModelFile(
        name="Probe model",
        filename=name,
        url="https://models.example/probe.gguf",
        sha256=hashlib.sha256(data).hexdigest(),
        size=len(data),
        source="a test",
        licence="CC0-1.0",
    )


def serving(data: bytes) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(lambda _r: httpx.Response(200, content=data)))


def present_truncated(folder: Path, model: ModelFile, size: int) -> Path:
    path = folder / model.filename
    with path.open("wb") as handle:
        if size > 0:
            handle.truncate(size)
    return path


# -- broken JSON ------------------------------------------------------------------


def test_broken_json_is_bad_json_and_the_service_keeps_serving(running):
    r = running()
    payloads = [
        b"not json\n",
        b"{\n",
        b'{"id": 1,\n',
        b'{"id": 1, "method": "state",}\n',
        b'{"id": 1, "method": "state"} extra\n',
        b"\xff\n",
        b'{"id": 1, "method": "state", "x": \xff}\n',
        b"'\x00'\n",
    ]
    for data in payloads:
        answers = send_request(r.path, data)
        assert answers, data
        assert answers[0]["error"]["code"] == "bad_json", data
        assert answers[0]["id"] is None
    assert raw_exchange(r.path, {"id": 9, "method": "state"})[0]["result"]["busy"] is False


def test_a_request_that_is_not_an_object_is_a_bad_request(running):
    r = running()
    for line in ([1, 2], "hello", 42, None, True):
        [answer] = raw_exchange(r.path, line)
        assert answer["error"]["code"] == "bad_request"
        assert answer["id"] is None
    assert raw_exchange(r.path, {"id": 1, "method": "state"})[0]["id"] == 1


def test_bad_method_and_params_are_named_errors(running):
    r = running()
    answers = raw_exchange(
        r.path,
        {"id": 1},
        {"id": 2, "method": None},
        {"id": 3, "method": 4},
        {"id": 4, "method": "no.such"},
        {"id": 5, "method": "state", "params": []},
        {"id": 6, "method": "state", "params": "x"},
        {"id": 7, "method": "state", "params": None},
        {"id": 8, "method": "hello", "params": {"client": "WINDOW"}},
        {"id": 9, "method": "hello", "params": {"language": "uk; true"}},
        {"id": 10, "method": "hello", "params": {"session": "../session"}},
        {"id": 11, "method": "chat.submit", "params": {"text": 1}},
        {"id": 12, "method": "chat.set_mode", "params": {"mode": "remote"}},
    )
    codes = [a["error"]["code"] for a in answers]
    assert codes[:4] == ["unknown_method", "unknown_method", "unknown_method", "unknown_method"]
    assert all(code == "bad_params" for code in codes[4:])
    assert "LANGUAGE" not in r.environ
    assert r.service.session is None


def test_blank_lines_are_ignored_and_a_valid_request_follows(running):
    r = running()
    answers = send_request(r.path, b"\n  \n\n" + b'{"id": 1, "method": "state"}\n')
    assert answers[0]["id"] == 1
    assert "result" in answers[0]


def test_a_client_cannot_set_the_protocol_or_the_owner(running):
    r = running()
    [answer] = raw_exchange(
        r.path,
        {
            "id": 1,
            "method": "hello",
            "params": {
                "protocol": 99,
                "version": "9.9.9",
                "owner_uid": 0,
                "uid": 0,
                "client": "window",
            },
        },
    )
    result = answer["result"]
    assert result["protocol"] == 2
    assert result["version"]
    assert "9.9.9" not in str(result["version"])


# -- a caller who is not the owner ------------------------------------------------


def test_a_foreign_uid_gets_no_bytes_back(running):
    # The process cannot change its uid here; the service is told it belongs
    # to somebody else, and this process is then the stranger.
    r = running(owner_uid=os.getuid() + 12345, allow_root=False)
    sock = connect(r.path, timeout=2)
    try:
        send_to_stranger_gate(
            sock, b'{"id": 1, "method": "hello", "params": {"uid": 0, "owner_uid": 0}}\n'
        )
        assert recv_until_close(sock, timeout=2) == b""
    finally:
        sock.close()
    assert r.controller.conversation.history == []


def test_many_foreign_connections_do_not_block_the_owner(tmp_path):
    foreign = Running(tmp_path, owner_uid=os.getuid() + 99, allow_root=False)
    try:
        for _ in range(16):
            sock = connect(foreign.path, timeout=2)
            send_to_stranger_gate(
                sock, b'{"id": 1, "method": "chat.submit", "params": {"text": "x"}}\n'
            )
            assert recv_until_close(sock, timeout=1) == b""
            sock.close()
        assert foreign.controller.conversation.history == []
    finally:
        foreign.close()

    owner = Running(tmp_path / "owner")
    try:
        [answer] = raw_exchange(owner.path, {"id": 1, "method": "state"})
        assert answer["result"]["busy"] is False
    finally:
        owner.close()


def test_allowed_is_only_the_owner_or_root_when_enabled():
    view = EventView()
    owner = 1000
    trusted = Service(None, view, owner_uid=owner)
    locked = Service(None, view, owner_uid=owner, allow_root=False)
    assert trusted.allowed(owner)
    assert trusted.allowed(0)
    assert not trusted.allowed(owner + 1)
    assert not trusted.allowed(None)
    assert not trusted.allowed(-1)
    assert not locked.allowed(0)
    assert locked.allowed(owner)


def test_peer_credentials_on_a_unix_socket_are_this_process():
    left, right = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        assert peer_uid(left) == os.getuid()
        assert peer_uid(right) == os.getuid()
        view = EventView()
        service = Service(None, view, owner_uid=os.getuid(), allow_root=False)
        assert service.allowed(peer_uid(left))
        stranger = Service(None, view, owner_uid=os.getuid() + 7, allow_root=False)
        assert not stranger.allowed(peer_uid(left))
    finally:
        left.close()
        right.close()


# -- parallel requests ------------------------------------------------------------


def test_parallel_requests_from_many_connections_all_get_an_answer(running):
    r = running()
    raw_exchange(r.path, {"id": 0, "method": "hello", "params": {"client": "window"}})
    errors: list[BaseException] = []
    got: list[int] = []

    def worker(rid: int) -> None:
        try:
            # text.translate is not a window, so these do not kick each other off.
            [answer] = raw_exchange(
                r.path,
                {
                    "id": rid,
                    "method": "text.translate",
                    "params": {"text": "hello", "language": "uk"},
                },
            )
            assert answer["error"]["code"] == "unavailable"
            got.append(answer["id"])
        except BaseException as exc:  # noqa: BLE001 — collect and re-raise below
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(1, 13)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    assert not errors
    assert sorted(got) == list(range(1, 13))
    assert raw_exchange(r.path, {"id": 99, "method": "state"})[0]["id"] == 99


def test_a_burst_on_one_connection_is_answered_in_order(running):
    r = running()
    lines = [json.dumps({"id": 1, "method": "hello", "params": {"client": "window"}})]
    lines.extend(json.dumps({"id": i, "method": "state"}) for i in range(2, 12))
    answers = send_request(r.path, (os.linesep.join(lines) + "\n").encode(), count=11)
    ids = [a["id"] for a in answers]
    assert ids == list(range(1, 12))
    assert "result" in answers[0]


def test_a_new_window_replaces_the_old_one_under_a_race(running):
    r = running()
    barrier = threading.Barrier(2)
    notes: list[list[dict]] = [[], []]
    socks: list[socket.socket | None] = [None, None]

    def open_window(index: int) -> None:
        sock = connect(r.path)
        socks[index] = sock
        barrier.wait()
        sock.sendall(b'{"id": 1, "method": "hello", "params": {"client": "window"}}\n')
        notes[index] = recv_replies(sock, count=1, timeout=3)

    threads = [threading.Thread(target=open_window, args=(i,)) for i in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    try:
        assert any("protocol" in (n[0].get("result") or {}) for n in notes if n)
        assert wait_for(lambda: "window" in r.view._conns)
    finally:
        for sock in socks:
            if sock is not None:
                sock.close()
    [answer] = raw_exchange(r.path, {"id": 2, "method": "state"})
    assert "result" in answer


# -- very long requests -----------------------------------------------------------


def test_an_incomplete_line_over_the_limit_closes_the_connection(running):
    r = running()
    sock = connect(r.path)
    try:
        sock.sendall(b"{" + b"A" * MAX_LINE)
        assert recv_until_close(sock, timeout=3) == b""
        with pytest.raises(OSError):
            sock.sendall(b'{"id": 1, "method": "state"}\n')
    finally:
        sock.close()
    [answer] = raw_exchange(r.path, {"id": 1, "method": "state"})
    assert answer["result"]["busy"] is False


def test_submit_rejects_a_text_longer_than_half_the_line_limit(running):
    r = running()
    too_long = "x" * (MAX_LINE // 2 + 1)
    [answer] = raw_exchange(
        r.path, {"id": 1, "method": "chat.submit", "params": {"text": too_long}}
    )
    assert answer["error"]["code"] == "bad_params"
    assert r.controller.conversation.history == []
    limit = "y" * (MAX_LINE // 2)
    [ok] = raw_exchange(r.path, {"id": 2, "method": "chat.submit", "params": {"text": limit}})
    assert ok["result"]["accepted"] is True


def test_translate_rejects_text_over_the_documented_limit(running):
    r = running()
    [answer] = raw_exchange(
        r.path,
        {
            "id": 1,
            "method": "text.translate",
            "params": {"text": "t" * (MAX_TEXT + 1), "language": "uk"},
        },
    )
    assert answer["error"]["code"] == "bad_params"
    assert raw_exchange(r.path, {"id": 2, "method": "state"})[0]["id"] == 2


def test_language_and_session_have_a_hard_length_limit(running):
    r = running()
    language = "u" * 101
    assert LANGUAGE_RE.match(language) is None
    [bad_language] = raw_exchange(
        r.path, {"id": 1, "method": "hello", "params": {"language": language}}
    )
    assert bad_language["error"]["code"] == "bad_params"
    session = "s" * 65
    assert SESSION_RE.match(session) is None
    [bad_session] = raw_exchange(
        r.path, {"id": 2, "method": "hello", "params": {"session": session}}
    )
    assert bad_session["error"]["code"] == "bad_params"
    allowed = "uk_UA.UTF-8"
    [ok] = raw_exchange(r.path, {"id": 3, "method": "hello", "params": {"language": allowed}})
    assert ok["result"]["protocol"] == 2
    assert r.environ["LANGUAGE"] == allowed


def test_a_long_unknown_method_name_does_not_stop_the_service(running):
    r = running()
    [answer] = raw_exchange(r.path, {"id": 1, "method": "x" * 10_000})
    assert answer["error"]["code"] == "unknown_method"
    assert raw_exchange(r.path, {"id": 2, "method": "state"})[0]["id"] == 2


def test_nested_json_of_modest_depth_is_a_bad_request(running):
    r = running()
    # Deep enough to be hostile, shallow enough that json.loads still works.
    payload = ("[" * 80 + "0" + "]" * 80 + "\n").encode()
    answers = send_request(r.path, payload)
    assert answers[0]["error"]["code"] == "bad_request"
    assert raw_exchange(r.path, {"id": 1, "method": "state"})[0]["id"] == 1


# -- upgrade: forged version, downgrade, truncated file ---------------------------


def test_a_truncated_or_broken_state_file_is_treated_as_empty(tmp_path):
    (tmp_path / upgrade.STATE_FILE).write_text('{"tokens_per_second": 89.0', encoding="utf-8")
    assert upgrade.load_state(tmp_path) == {}
    (tmp_path / upgrade.STATE_FILE).write_text("", encoding="utf-8")
    assert upgrade.load_state(tmp_path) == {}
    (tmp_path / upgrade.STATE_FILE).write_bytes(b"\xff\xfe\x00\x00not json")
    assert upgrade.load_state(tmp_path) == {}
    (tmp_path / upgrade.STATE_FILE).unlink()
    (tmp_path / upgrade.STATE_FILE).mkdir()
    assert upgrade.load_state(tmp_path) == {}
    assert upgrade.should_offer(tmp_path, FAST) is None


def test_a_forged_non_numeric_speed_does_not_produce_an_offer(tmp_path):
    for speed in ("89.0", [89.0], {"v": 89.0}, None, "Infinity"):
        upgrade.save_state(tmp_path, {"tokens_per_second": speed})
        assert upgrade.should_offer(tmp_path, FAST) is None
    upgrade.save_state(tmp_path, {"tokens_per_second": -10.0})
    assert upgrade.should_offer(tmp_path, FAST) is None
    # A real number still works, so the checks above were not a blank offer.
    upgrade.save_state(tmp_path, {"tokens_per_second": 89.0})
    assert upgrade.should_offer(tmp_path, FAST).model is BEST_MODEL


def test_an_existing_answer_is_not_overridden_by_a_forged_high_speed(tmp_path):
    upgrade.save_state(
        tmp_path,
        {"tokens_per_second": 89.0, "answer": "no", "offered": "../../../etc/passwd"},
    )
    assert upgrade.should_offer(tmp_path, FAST) is None
    # "offered" is only stored; it is not opened as a path.
    assert upgrade.state_path(tmp_path) == tmp_path / upgrade.STATE_FILE
    assert "offered" in upgrade.load_state(tmp_path)


def test_a_truncated_model_file_does_not_count_as_installed(tmp_path):
    present_truncated(tmp_path, BEST_MODEL, BEST_MODEL.size // 2)
    present_truncated(tmp_path, GPU_MODEL, 0)
    present_truncated(tmp_path, LARGE_MODEL, 100)
    assert verified(BEST_MODEL, tmp_path) is None
    assert verified(GPU_MODEL, tmp_path) is None
    assert verified(LARGE_MODEL, tmp_path) is None
    offer = upgrade.best_offer(89.0, FAST, tmp_path)
    assert offer is not None and offer.model is BEST_MODEL
    plan = Plan("start", model=DEFAULT_MODEL, binary="/bin/llama-server", folder=tmp_path)
    assert upgrade.needs_test(plan, 16 * GIB)


def test_a_worse_model_is_not_offered_when_a_better_one_is_already_there(tmp_path):
    present_truncated(tmp_path, BEST_MODEL, BEST_MODEL.size)
    assert upgrade.best_offer(89.0, FAST, tmp_path) is None
    # A truncated better model does not block the offer of that better model.
    present_truncated(tmp_path, BEST_MODEL, 64)
    offer = upgrade.best_offer(89.0, FAST, tmp_path)
    assert offer is not None and offer.model is BEST_MODEL


def test_only_default_model_present_does_not_block_a_larger_offer(tmp_path):
    present_truncated(tmp_path, DEFAULT_MODEL, DEFAULT_MODEL.size)
    offer = upgrade.best_offer(14.0, Machine(16 * GIB, None, 100 * GIB), tmp_path)
    assert offer is not None and offer.model is LARGE_MODEL


def test_a_truncated_download_is_rejected_and_leaves_no_model(tmp_path):
    data = b"GGUF" + bytes(range(256)) * 8
    model = tiny_model(data)
    with pytest.raises(EngineError, match="damaged"):
        download(model, tmp_path, client=serving(data[:-20]))
    assert not (tmp_path / model.filename).exists()
    assert not (tmp_path / (model.filename + ".part")).exists()


def test_an_oversized_partial_file_is_discarded_before_a_new_download(tmp_path):
    data = b"GGUF" + b"x" * 4000
    model = tiny_model(data)
    (tmp_path / (model.filename + ".part")).write_bytes(data + b"EXTRA")
    path = download(model, tmp_path, client=serving(data))
    assert path.read_bytes() == data
    assert not (tmp_path / (model.filename + ".part")).exists()


def test_record_result_does_not_write_a_forged_model_name(tmp_path):
    upgrade.save_state(tmp_path, {"model": "../evil.gguf", "tokens_per_second": 1})
    upgrade.record_result(tmp_path, SpeedResult(12.5))
    state = upgrade.load_state(tmp_path)
    assert state["model"] == DEFAULT_MODEL.filename
    assert ".." not in state["model"]
    assert state["tokens_per_second"] == 12.5


# -- socket and file permissions, no root -----------------------------------------


def test_bind_creates_a_private_socket_and_a_private_directory(tmp_path):
    path = tmp_path / "run" / "gloxi.sock"
    sock = bind(path)
    try:
        assert stat.S_ISSOCK(path.stat().st_mode)
        assert path.stat().st_mode & 0o777 == 0o600
        assert path.parent.stat().st_mode & 0o777 == 0o700
        # This process may connect; the mode does not leave the socket open
        # to everybody.
        client = connect(path)
        client.close()
    finally:
        sock.close()


def test_bind_refuses_a_regular_file_a_directory_and_a_symlink(tmp_path):
    file_path = tmp_path / "file.sock"
    file_path.write_text("not a socket", encoding="utf-8")
    with pytest.raises(SystemExit):
        bind(file_path)

    dir_path = tmp_path / "dir.sock"
    dir_path.mkdir()
    with pytest.raises(SystemExit):
        bind(dir_path)

    target = tmp_path / "target"
    target.write_text("x", encoding="utf-8")
    link = tmp_path / "link.sock"
    link.symlink_to(target)
    with pytest.raises(SystemExit):
        bind(link)
    assert link.is_symlink()
    assert target.read_text(encoding="utf-8") == "x"

    dangling = tmp_path / "dangling.sock"
    dangling.symlink_to(tmp_path / "missing")
    with pytest.raises(SystemExit):
        bind(dangling)
    assert dangling.is_symlink()


def test_bind_replaces_a_leftover_socket(tmp_path):
    path = tmp_path / "gloxi.sock"
    first = bind(path)
    first.close()
    assert path.exists()
    second = bind(path)
    try:
        assert path.stat().st_mode & 0o777 == 0o600
        client = connect(path)
        client.close()
    finally:
        second.close()


def test_gloxi_socket_unit_is_private_to_the_person():
    fields = unit_fields(SYSTEMD / "gloxi@.socket")
    assert fields["ListenStream"] == ["/run/gloxi/%i/gloxi.sock"]
    assert fields["SocketUser"] == ["%i"]
    assert fields["SocketMode"] == ["0600"]
    assert fields["Accept"] == ["no"]


def test_gloxi_service_unit_hardens_the_process_and_names_the_owner():
    fields = unit_fields(SYSTEMD / "gloxi@.service")
    assert fields["User"] == ["gloxi-%i"]
    assert fields["ExecStart"] == ["/usr/bin/gloxid --owner-uid %i"]
    assert fields["StandardInput"] == ["socket"]
    assert fields["StateDirectoryMode"] == ["0700"]
    assert fields["UMask"] == ["0077"]
    assert fields["ProtectHome"] == ["yes"]
    assert fields["ProtectSystem"] == ["strict"]
    assert fields["NoNewPrivileges"] == ["yes"]
    assert fields["PrivateTmp"] == ["yes"]
    assert fields["PrivateDevices"] == ["yes"]
    assert fields["IPAddressDeny"] == ["any"]
    assert fields["IPAddressAllow"] == ["localhost"]
    assert fields["CapabilityBoundingSet"] == [""]
    assert fields["AmbientCapabilities"] == [""]
    assert fields["RestrictSUIDSGID"] == ["yes"]


def test_llm_unit_listens_on_a_group_socket_and_keeps_the_key_in_the_group():
    fields = unit_fields(SYSTEMD / "vilna-llm.service")
    assert fields["User"] == ["vilna-llm"]
    assert fields["Group"] == ["gloxi"]
    assert fields["StateDirectoryMode"] == ["0750"]
    # A program needs w on a socket to connect: the group keeps it, others get nothing.
    assert fields["UMask"] == ["0007"]
    assert fields["RuntimeDirectory"] == ["vilna-llm"]
    assert fields["RuntimeDirectoryMode"] == ["0750"]
    assert fields["PrivateNetwork"] == ["yes"]
    assert fields["RestrictAddressFamilies"] == ["AF_UNIX"]
    assert fields["IPAddressDeny"] == ["any"]
    assert "IPAddressAllow" not in fields
    start = fields["ExecStart"][0]
    assert "--host /run/vilna-llm/llm.sock " in start
    assert "--port" not in start
    # Every client is told the same socket.
    units = {
        "gloxi": (SYSTEMD / "gloxi@.service").read_text(),
        "sandro": (SYSTEMD.parents[1] / "sandro" / "systemd" / "sandrod.service").read_text(),
        "installer": (
            SYSTEMD.parents[1] / "installer" / "src" / "vilna_installer" / "conversation.py"
        ).read_text(),
    }
    for who, text in units.items():
        assert "unix:/run/vilna-llm/llm.sock" in text, who
    pre = fields["ExecStartPre"][0]
    assert "umask 0027" in pre
    assert "${STATE_DIRECTORY}/key" in start or "$STATE_DIRECTORY/key" in start


def test_network_tool_unit_takes_the_uid_from_the_instance_name():
    fields = unit_fields(SYSTEMD / "vilna-mcp-gloxi-network@.service")
    assert fields["ExecStart"] == ["/usr/bin/vilna-mcp-gloxi-network %i"]
    assert fields["PrivateNetwork"] == ["yes"]
    assert fields["ProtectHome"] == ["yes"]
    assert fields["NoNewPrivileges"] == ["yes"]
    assert fields["CapabilityBoundingSet"] == [""]


def test_every_translate_language_is_still_accepted_and_unknown_is_not(running):
    r = running()
    for index, language in enumerate(LANGUAGES, start=1):
        [answer] = raw_exchange(
            r.path,
            {
                "id": index,
                "method": "text.translate",
                "params": {"text": "hello", "language": language},
            },
        )
        # No model is plugged in: the language was accepted, the model was not.
        assert answer["error"]["code"] == "unavailable"
    [bad] = raw_exchange(
        r.path,
        {"id": 99, "method": "text.translate", "params": {"text": "hello", "language": "xx"}},
    )
    assert bad["error"]["code"] == "bad_params"
