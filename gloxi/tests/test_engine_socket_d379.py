# SPDX-License-Identifier: GPL-3.0-or-later
"""Further checks of the model engine's Unix socket (D379).

A live socket is kept, a stale one is removed, and an unusable unix: address never
becomes a TCP address. Only local Unix sockets in a short temporary folder are used;
no server process and no TCP connection.
"""

from __future__ import annotations

import errno
import socket
import subprocess
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

from gloxi import engine as engine_module
from gloxi import localkey
from gloxi.config import address_problem
from gloxi.engine import Engine, EngineError


@pytest.fixture
def folder() -> Iterator[Path]:
    with tempfile.TemporaryDirectory(prefix="d379", dir="/tmp") as name:
        yield Path(name)


@pytest.fixture
def no_process(monkeypatch: pytest.MonkeyPatch, folder: Path) -> list[object]:
    calls: list[object] = []

    def refuse(*args: object, **kwargs: object) -> None:
        calls.append(args)
        raise AssertionError("no server process may be started")

    monkeypatch.setattr(engine_module.subprocess, "Popen", refuse)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(folder))
    monkeypatch.delenv("GLOXI_ENGINE_LOG", raising=False)
    return calls


@pytest.fixture
def sockets() -> Iterator[list[socket.socket]]:
    opened: list[socket.socket] = []
    yield opened
    for s in opened:
        s.close()


def bind(sockets: list[socket.socket], path: Path, *, listen: bool = True) -> socket.socket:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sockets.append(s)
    s.bind(str(path))
    if listen:
        s.listen(8)
    return s


def make(folder: Path, url: str) -> Engine:
    return Engine(str(folder / "llama-server"), folder / "m.gguf", url)


@pytest.mark.parametrize(
    "url",
    [
        "UNIX:/tmp/d379.sock",
        "Unix:/tmp/d379",
        "uNiX:///tmp/d379.sock",
        "UNIX:",
        " unix:/tmp/d379.sock",
        "\tunix:/tmp/d379.sock",
        "\x00unix:/tmp/d379.sock",
        "uni\nx:/tmp/d379.sock",
        "un\tix:///tmp/d379",
        "unix\r:/tmp/d379.sock",
    ],
)
@pytest.mark.xfail(strict=True, reason="origin/main: a variant of unix: becomes a TCP address")
def test_a_variant_of_a_unix_address_never_becomes_tcp(
    folder: Path, no_process: list[object], url: str
) -> None:
    with pytest.raises(EngineError, match="model socket address cannot be used"):
        make(folder, url)
    assert no_process == []


@pytest.mark.parametrize(
    "name",
    [
        "a,127.0.0.1.sock",
        ",127.0.0.1,x.sock",
        ",x.sock",
        "two,parts.sock",
    ],
)
@pytest.mark.parametrize("prefix", ["unix:", "unix://"])
@pytest.mark.xfail(strict=True, reason="origin/main: a comma in the socket path is accepted")
def test_a_comma_in_the_socket_path_is_refused(
    folder: Path, no_process: list[object], prefix: str, name: str
) -> None:
    # llama-server reads commas in --host as a list of addresses.
    url = f"{prefix}{folder}/{name}"
    with pytest.raises(EngineError, match="model socket address cannot be used"):
        make(folder, url)
    assert localkey.socket_path(url) is None
    assert not localkey.is_local_url(url)
    assert address_problem(url) is not None
    assert no_process == []
    if prefix == "unix:":
        runtime = Path("/tmp/d379-with,comma")
        env = {"FLATPAK_ID": "org.example.App", "XDG_RUNTIME_DIR": str(runtime)}
        assert localkey.private_url("model", env) is None


@pytest.mark.parametrize(
    "name",
    ["m.sock", "model with space.sock", "модель.sock", "a;b.sock", "a+b.sock", "unix:x.sock"],
)
@pytest.mark.parametrize("prefix", ["unix:", "unix://"])
def test_one_valid_socket_path_is_still_used(folder: Path, prefix: str, name: str) -> None:
    path = f"{folder}/{name}"
    engine = make(folder, prefix + path)
    assert engine.socket == path
    assert engine.argv.count("--host") == 1
    assert engine.argv[engine.argv.index("--host") + 1] == path
    assert "--port" not in engine.argv
    assert address_problem(prefix + path) is None


@pytest.mark.parametrize(
    ("url", "port"),
    [
        ("http://127.0.0.1:18080/v1", "18080"),
        ("http://localhost:18081/v1", "18081"),
        ("HTTP://127.0.0.1:18082/v1", "18082"),
        (" http://127.0.0.1:18083/v1", "18083"),
        ("http://127.0.0.1:18084/unix:path", "18084"),
        ("http://127.0.0.1:18085/v1?next=UNIX:x", "18085"),
        ("http://127.0.0.1:0/v1", "0"),
    ],
)
def test_tcp_addresses_are_still_used(folder: Path, url: str, port: str) -> None:
    engine = make(folder, url)
    assert engine.socket is None
    index = engine.argv.index("--host")
    assert engine.argv[index : index + 4] == ["--host", "127.0.0.1", "--port", port]


@pytest.mark.parametrize("error", [errno.EACCES, errno.EPERM, errno.EAGAIN, errno.ETIMEDOUT])
def test_an_uncertain_probe_keeps_the_socket_and_starts_nothing(
    folder: Path,
    sockets: list[socket.socket],
    no_process: list[object],
    monkeypatch: pytest.MonkeyPatch,
    error: int,
) -> None:
    path = folder / "m.sock"
    bind(sockets, path)
    inode = path.stat().st_ino

    class UncertainProbe(socket.socket):
        def connect(self, address: object) -> None:  # type: ignore[override]
            raise OSError(error, "probe failed")

    class SocketModule:
        AF_UNIX = socket.AF_UNIX
        SOCK_STREAM = socket.SOCK_STREAM
        socket = UncertainProbe

    monkeypatch.setattr(engine_module, "socket", SocketModule)
    engine = make(folder, f"unix:{path}")
    with pytest.raises(EngineError, match="another server already listens"):
        engine.start(timeout=1)
    engine.stop()
    assert path.stat().st_ino == inode
    assert no_process == []


class Exited:
    """A server process that has already ended."""

    def poll(self) -> int:
        return 1


def test_stopping_an_old_engine_keeps_the_live_socket_of_another_server(
    folder: Path, sockets: list[socket.socket]
) -> None:
    path = folder / "m.sock"
    old = make(folder, f"unix:{path}")
    first = bind(sockets, path)
    first.close()
    path.unlink()
    bind(sockets, path)
    inode = path.stat().st_ino

    old._proc = Exited()  # type: ignore[assignment]
    old.stop()
    assert path.stat().st_ino == inode
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
        probe.settimeout(1)
        probe.connect(str(path))


def test_a_live_datagram_socket_is_kept(folder: Path, sockets: list[socket.socket]) -> None:
    path = folder / "m.sock"
    s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    sockets.append(s)
    s.bind(str(path))
    make(folder, f"unix:{path}")._remove_socket()
    assert path.exists()


def test_stopping_removes_its_own_stale_socket(folder: Path, sockets: list[socket.socket]) -> None:
    path = folder / "m.sock"
    s = bind(sockets, path)
    s.close()
    engine = make(folder, f"unix:{path}")
    engine._proc = Exited()  # type: ignore[assignment]
    engine.stop()
    assert not path.exists()
    engine.stop()


def test_a_live_socket_appearing_before_cleanup_is_kept(
    folder: Path,
    sockets: list[socket.socket],
    no_process: list[object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = folder / "m.sock"
    bind(sockets, path)
    inode = path.stat().st_ino
    real = engine_module._socket_answers
    calls = 0

    def first_miss(name: str) -> bool:
        nonlocal calls
        calls += 1
        return False if calls == 1 else real(name)

    class Started:
        returncode = 1

        def poll(self) -> int | None:
            return 1

    def launch(*args: object, **kwargs: object) -> Started:
        no_process.append(args)
        return Started()

    monkeypatch.setattr(engine_module, "_socket_answers", first_miss)
    monkeypatch.setattr(subprocess, "Popen", launch)
    engine = make(folder, f"unix:{path}")
    try:
        with pytest.raises(EngineError):
            engine.start(timeout=1)
        assert path.stat().st_ino == inode
    finally:
        engine.stop()
    assert path.stat().st_ino == inode
