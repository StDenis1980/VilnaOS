# SPDX-License-Identifier: GPL-3.0-or-later
"""The Unix socket of the local model engine (D271).

gloxi.engine.Engine starts llama-server with ``--host <path>.sock`` when the local
model address is ``unix:/path/name.sock`` (the Flatpak's own socket, gloxi.localkey),
gives the child ``umask=0o077`` and removes a socket file left by a killed server.

The stand-in ``llama-server`` here is a small Python HTTP server that does what
llama.cpp b12048 does: ``--host`` on the command line wins over LLAMA_ARG_HOST; a host
ending in ``.sock`` is an AF_UNIX socket, anything else a TCP address on ``--port``;
bind fails when the path already exists (a stale socket, a file, a directory or a
symlink); the socket file is left behind on exit. Set
D271_LLAMA_SERVER=/path/to/llama-server and D271_LLAMA_MODEL=/path/to/model.gguf to run
the same checks against a real llama-server.

No network beyond this computer, no root, short socket paths under /tmp.
Known bugs of origin/main are marked pytest.mark.xfail(strict=True).
"""

from __future__ import annotations

import contextlib
import os
import shutil
import signal
import socket
import stat
import sys
import tempfile
import textwrap
import time
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

from gloxi import localkey
from gloxi.config import ConfigError, check_addresses, load_settings
from gloxi.engine import Engine, EngineError

REAL_SERVER = os.environ.get("D271_LLAMA_SERVER")
REAL_MODEL = os.environ.get("D271_LLAMA_MODEL", "/nonexistent.gguf")

# origin/main: Engine.start() removes any socket at its path before launching the
# server, also one that another live server still listens on.
LIVE_SOCKET_REMOVED = pytest.mark.xfail(
    strict=True,
    reason="origin/main: _remove_socket() unlinks a socket that is still listened on",
)
# origin/main: a unix: address that localkey.socket_path() refuses is treated as a TCP
# address, and the server is started with --host 127.0.0.1 --port 80.
UNIX_FALLS_BACK_TO_TCP = pytest.mark.xfail(
    strict=True,
    reason="origin/main: an unusable unix: address becomes --host 127.0.0.1 --port 80",
)

FAKE_SERVER = textwrap.dedent(
    """\
    import os
    import socket
    import sys
    import threading
    from http.server import BaseHTTPRequestHandler
    from socketserver import TCPServer, ThreadingMixIn, UnixStreamServer

    args = sys.argv[1:]
    hosts = args[args.index("--host") + 1].split(",")
    port = int(args[args.index("--port") + 1]) if "--port" in args else 8080
    with open(args[args.index("--api-key-file") + 1]) as f:
        f.read()


    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200 if self.path == "/health" else 404)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *a):
            pass

        def address_string(self):
            return "stand-in"


    class ThreadingUnix(ThreadingMixIn, UnixStreamServer):
        daemon_threads = True


    class ThreadingTCP(ThreadingMixIn, TCPServer):
        daemon_threads = True
        allow_reuse_address = True


    servers = []
    try:
        for host in hosts:
            if host.endswith(".sock"):
                servers.append(ThreadingUnix(host, H))
            else:
                server = ThreadingTCP.__new__(ThreadingTCP)
                server.address_family = socket.AF_INET6 if ":" in host else socket.AF_INET
                TCPServer.__init__(server, (host, port), H)
                servers.append(server)
    except OSError as exc:
        print(f"couldn't bind HTTP server socket: {exc}", file=sys.stderr)
        sys.exit(1)

    for server in servers[1:]:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    servers[0].serve_forever()
    """
)


def _servers() -> list[str]:
    return ["stand-in", "llama-server"] if REAL_SERVER else ["stand-in"]


needs_proc = pytest.mark.skipif(
    not Path("/proc/self/net/tcp").exists(), reason="needs /proc to list the sockets of a process"
)


@pytest.fixture(params=_servers())
def binary(request, tmp_path) -> str:
    if request.param == "llama-server":
        return str(REAL_SERVER)
    folder = tmp_path / "bin"
    folder.mkdir()
    script = folder / "llama-server"
    script.write_text(f"#!{sys.executable}\n{FAKE_SERVER}")
    script.chmod(0o755)
    return str(script)


@pytest.fixture
def model(binary) -> Path:
    return Path(REAL_MODEL) if binary == REAL_SERVER else Path(binary).parent / "m.gguf"


@pytest.fixture
def short_dir() -> Iterator[Path]:
    # A socket path has room for 107 bytes only.
    folder = tempfile.mkdtemp(prefix="d271", dir="/tmp")
    try:
        yield Path(folder)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


@pytest.fixture
def engines() -> Iterator[list[Engine]]:
    started: list[Engine] = []
    yield started
    for engine in started:
        engine.stop()


def mode(path: str | Path) -> int:
    return stat.S_IMODE(os.lstat(path).st_mode)


def start(engines: list[Engine], binary: str, model: Path, url: str, timeout: float = 60) -> Engine:
    engine = Engine(binary, model, url)
    engines.append(engine)
    engine.start(timeout=timeout)
    return engine


def fails_to_start(engines: list[Engine], binary: str, model: Path, url: str) -> Engine:
    engine = Engine(binary, model, url)
    engines.append(engine)
    with pytest.raises(EngineError):
        engine.start(timeout=60)
    return engine


def alive(engine: Engine) -> bool:
    return engine._proc is not None and engine._proc.poll() is None


def listening_sockets(pid: int) -> list[tuple[str, str]]:
    """(kind, local address) of every socket of ``pid``: tcp, tcp6 or unix."""
    inodes = set()
    for fd in os.listdir(f"/proc/{pid}/fd"):
        try:
            target = os.readlink(f"/proc/{pid}/fd/{fd}")
        except OSError:
            continue
        if target.startswith("socket:["):
            inodes.add(target[8:-1])
    found = []
    for kind in ("tcp", "tcp6", "unix"):
        try:
            with open(f"/proc/{pid}/net/{kind}") as f:
                lines = f.read().splitlines()[1:]
        except FileNotFoundError:  # a kernel without IPv6 has no tcp6 table
            continue
        for line in lines:
            parts = line.split()
            inode = parts[6] if kind == "unix" else parts[9]
            if inode in inodes:
                found.append((kind, parts[-1] if kind == "unix" else parts[1]))
    return found


def health(path: str | Path) -> int:
    with httpx.Client(transport=httpx.HTTPTransport(uds=str(path))) as client:
        return client.get("http://localhost/health", timeout=5).status_code


def accepts(path: str | Path) -> bool:
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    probe.settimeout(5)
    try:
        probe.connect(str(path))
    except OSError:
        return False
    finally:
        probe.close()
    return True


# -- permissions ------------------------------------------------------------------------


@pytest.mark.parametrize("umask", [0o022, 0o000, 0o002, 0o077])
def test_socket_is_for_this_person_only_whatever_the_umask(
    engines, binary, model, short_dir, umask
):
    path = short_dir / "m.sock"
    old = os.umask(umask)
    try:
        start(engines, binary, model, f"unix:{path}")
    finally:
        os.umask(old)
    assert stat.S_ISSOCK(os.lstat(path).st_mode)
    assert mode(path) & 0o077 == 0, oct(mode(path))
    assert os.lstat(path).st_uid == os.getuid()


def test_a_private_runtime_folder_stays_private(engines, binary, model, short_dir):
    short_dir.chmod(0o700)
    path = short_dir / "m.sock"
    start(engines, binary, model, f"unix:{path}")
    assert mode(short_dir) & 0o077 == 0


def test_the_engine_leaves_the_runtime_folder_mode_alone(engines, binary, model, short_dir):
    short_dir.chmod(0o755)
    path = short_dir / "m.sock"
    start(engines, binary, model, f"unix:{path}")
    # The engine leaves the folder as it is; the socket itself stays private.
    assert mode(short_dir) == 0o755
    assert mode(path) & 0o077 == 0


# -- a stale socket, and other things at its place ---------------------------------------


def test_a_socket_left_by_a_killed_server_is_replaced(engines, binary, model, short_dir):
    path = short_dir / "m.sock"
    first = start(engines, binary, model, f"unix:{path}")
    os.kill(first._proc.pid, signal.SIGKILL)
    first._proc.wait(timeout=10)
    assert stat.S_ISSOCK(os.lstat(path).st_mode)  # left behind, as after a crash
    assert not accepts(path)
    again = start(engines, binary, model, f"unix:{path}")
    assert alive(again)
    assert health(path) == 200
    assert mode(path) & 0o077 == 0


def test_a_stale_socket_made_by_someone_else_is_replaced(engines, binary, model, short_dir):
    path = short_dir / "m.sock"
    stale = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    stale.bind(str(path))
    stale.close()
    assert stat.S_ISSOCK(os.lstat(path).st_mode)
    start(engines, binary, model, f"unix:{path}")
    assert health(path) == 200


def test_a_regular_file_at_the_socket_path_is_kept(engines, binary, model, short_dir):
    path = short_dir / "m.sock"
    path.write_text("not a socket")
    path.chmod(0o640)
    fails_to_start(engines, binary, model, f"unix:{path}").stop()
    assert path.read_text() == "not a socket"
    assert mode(path) == 0o640


def test_a_directory_at_the_socket_path_is_kept(engines, binary, model, short_dir):
    path = short_dir / "m.sock"
    path.mkdir()
    (path / "inside").write_text("x")
    fails_to_start(engines, binary, model, f"unix:{path}").stop()
    assert path.is_dir() and (path / "inside").read_text() == "x"


# -- a symbolic link at the socket path --------------------------------------------------


def test_a_dangling_symlink_at_the_socket_path_is_not_followed(engines, binary, model, short_dir):
    path = short_dir / "m.sock"
    target = short_dir / "nowhere.sock"
    path.symlink_to(target)
    fails_to_start(engines, binary, model, f"unix:{path}").stop()
    assert path.is_symlink() and os.readlink(path) == str(target)
    assert not os.path.lexists(target)


def test_a_symlink_to_a_file_does_not_touch_the_file(engines, binary, model, short_dir):
    path = short_dir / "m.sock"
    victim = short_dir / "victim.txt"
    victim.write_text("victim")
    victim.chmod(0o644)
    path.symlink_to(victim)
    fails_to_start(engines, binary, model, f"unix:{path}").stop()
    assert path.is_symlink()
    assert victim.read_text() == "victim" and mode(victim) == 0o644


def test_a_symlink_to_a_stale_socket_does_not_remove_that_socket(engines, binary, model, short_dir):
    path = short_dir / "m.sock"
    victim = short_dir / "victim.sock"
    stale = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    stale.bind(str(victim))
    stale.close()
    victim.chmod(0o755)
    path.symlink_to(victim)
    fails_to_start(engines, binary, model, f"unix:{path}").stop()
    assert path.is_symlink()
    assert stat.S_ISSOCK(os.lstat(victim).st_mode) and mode(victim) == 0o755


def test_a_symlink_to_a_live_socket_of_another_server_is_left_alone(
    engines, binary, model, short_dir
):
    other = short_dir / "other.sock"
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(str(other))
    listener.listen(1)
    path = short_dir / "m.sock"
    path.symlink_to(other)
    try:
        fails_to_start(engines, binary, model, f"unix:{path}").stop()
        assert path.is_symlink()
        assert stat.S_ISSOCK(os.lstat(other).st_mode)
        assert accepts(other)
    finally:
        listener.close()


# -- two launches -------------------------------------------------------------------------


def test_a_second_engine_does_not_take_over_a_live_socket(engines, binary, model, short_dir):
    path = short_dir / "m.sock"
    first = start(engines, binary, model, f"unix:{path}")
    inode = os.stat(path).st_ino
    second = Engine(binary, model, f"unix:{path}")
    engines.append(second)
    with pytest.raises(EngineError):
        second.start(timeout=60)
    second.stop()
    assert os.path.lexists(path) and os.stat(path).st_ino == inode
    assert alive(first)
    assert health(path) == 200


def test_a_live_socket_of_another_program_is_not_removed(engines, binary, model, short_dir):
    path = short_dir / "m.sock"
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(str(path))
    listener.listen(1)
    inode = os.stat(path).st_ino
    try:
        fails_to_start(engines, binary, model, f"unix:{path}").stop()
        assert os.path.lexists(path) and os.stat(path).st_ino == inode
        assert accepts(path)
    finally:
        listener.close()


def test_a_failed_second_engine_does_not_remove_the_first_socket_on_stop(
    engines, binary, model, short_dir
):
    # Whatever start() did, stopping the second engine must leave a live first one reachable.
    path = short_dir / "m.sock"
    first = start(engines, binary, model, f"unix:{path}")
    second = Engine(binary, model, f"unix:{path}")
    engines.append(second)
    with contextlib.suppress(EngineError):
        second.start(timeout=60)
    second.stop()
    assert alive(first)
    assert os.path.lexists(path), "the first engine's socket was removed by the second"
    assert health(path) == 200


def test_starting_the_same_engine_twice_keeps_its_server(engines, binary, model, short_dir):
    path = short_dir / "m.sock"
    engine = start(engines, binary, model, f"unix:{path}")
    pid = engine._proc.pid
    inode = os.stat(path).st_ino
    engine.start(timeout=60)
    assert engine._proc.pid == pid and os.stat(path).st_ino == inode


def test_after_stop_the_same_engine_can_start_again(engines, binary, model, short_dir):
    path = short_dir / "m.sock"
    engine = start(engines, binary, model, f"unix:{path}")
    engine.stop()
    assert not os.path.lexists(path)
    engine.start(timeout=60)
    assert health(path) == 200


# -- no TCP port ---------------------------------------------------------------------------


@needs_proc
def test_the_server_on_a_socket_opens_no_tcp_port(engines, binary, model, short_dir):
    path = short_dir / "m.sock"
    engine = start(engines, binary, model, f"unix:{path}")
    assert "--port" not in engine.argv
    sockets = listening_sockets(engine._proc.pid)
    assert [s for s in sockets if s[0] in ("tcp", "tcp6")] == []
    assert any(kind == "unix" and name == str(path) for kind, name in sockets), sockets


@needs_proc
@pytest.mark.parametrize(
    "env",
    [
        {"LLAMA_ARG_HOST": "0.0.0.0"},
        {"LLAMA_ARG_HOST": "127.0.0.1"},
        {"LLAMA_ARG_PORT": "18080"},
    ],
)
def test_llama_environment_does_not_add_a_tcp_port(
    engines, binary, model, short_dir, monkeypatch, env
):
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    path = short_dir / "m.sock"
    engine = start(engines, binary, model, f"unix:{path}")
    assert [s for s in listening_sockets(engine._proc.pid) if s[0] != "unix"] == []


def test_a_unix_url_with_a_socket_never_names_a_tcp_host(binary, model, short_dir):
    path = short_dir / "m.sock"
    for url in (f"unix:{path}", f"unix://{path}"):
        engine = Engine(binary, model, url)
        assert engine.socket == str(path)
        assert engine.argv[engine.argv.index("--host") + 1] == str(path)
        assert "--port" not in engine.argv


BAD_UNIX_URLS = [
    "unix:/" + "a" * 110 + ".sock",  # longer than 107 bytes
    "unix:/tmp/d271-model",  # does not end in .sock
    "unix:relative.sock",
    "unix:",
]


@pytest.mark.parametrize("url", BAD_UNIX_URLS)
def test_settings_refuse_a_unix_address_that_cannot_work(url, tmp_path):
    with pytest.raises(ConfigError):
        check_addresses(load_settings(tmp_path / "none.toml", {"GLOXI_LOCAL_URL": url}))


@pytest.mark.parametrize("url", BAD_UNIX_URLS)
def test_the_engine_never_falls_back_to_tcp_for_a_unix_address(binary, model, url):
    assert localkey.socket_path(url) is None
    try:
        engine = Engine(binary, model, url)
    except EngineError:
        return
    host = engine.argv[engine.argv.index("--host") + 1]
    assert "--port" not in engine.argv, f"{url!r} became --host {host} --port"
    assert host.endswith(".sock")


# -- clean shutdown and edge cases ---------------------------------------------------------


def test_clean_stop_removes_the_socket(engines, binary, model, short_dir):
    path = short_dir / "m.sock"
    engine = start(engines, binary, model, f"unix:{path}")
    engine.stop()
    assert not os.path.lexists(path)
    engine.stop()  # twice is harmless


def test_stop_after_the_server_was_killed_removes_the_socket(engines, binary, model, short_dir):
    path = short_dir / "m.sock"
    engine = start(engines, binary, model, f"unix:{path}")
    os.kill(engine._proc.pid, signal.SIGKILL)
    engine._proc.wait(timeout=10)
    assert os.path.lexists(path)
    engine.stop()
    assert not os.path.lexists(path)


def test_stop_does_not_remove_a_regular_file_put_in_place(engines, binary, model, short_dir):
    path = short_dir / "m.sock"
    engine = start(engines, binary, model, f"unix:{path}")
    os.kill(engine._proc.pid, signal.SIGKILL)
    engine._proc.wait(timeout=10)
    path.unlink()
    path.write_text("someone else")
    engine.stop()
    assert path.read_text() == "someone else"


def test_the_longest_socket_path_works(engines, binary, model, short_dir):
    base = f"{short_dir}/"
    path = Path(base + "c" * (localkey.MAX_SOCKET_PATH - len(base) - 5) + ".sock")
    assert len(os.fsencode(path)) == 107
    start(engines, binary, model, f"unix:{path}")
    assert health(path) == 200


def test_a_missing_parent_folder_fails_cleanly(engines, binary, model, short_dir):
    path = short_dir / "missing" / "m.sock"
    began = time.monotonic()
    fails_to_start(engines, binary, model, f"unix:{path}").stop()
    assert time.monotonic() - began < 55
    assert not path.parent.exists()


def test_a_read_only_folder_fails_cleanly(engines, binary, model, short_dir):
    if os.geteuid() == 0:
        pytest.skip("root writes into a read-only folder")
    folder = short_dir / "ro"
    folder.mkdir(mode=0o500)
    path = folder / "m.sock"
    try:
        fails_to_start(engines, binary, model, f"unix:{path}").stop()
        assert not os.path.lexists(path)
    finally:
        folder.chmod(0o700)


def test_a_parent_that_is_a_file_fails_cleanly(engines, binary, model, short_dir):
    parent = short_dir / "file"
    parent.write_text("x")
    fails_to_start(engines, binary, model, f"unix:{parent}/m.sock").stop()
    assert parent.read_text() == "x"
