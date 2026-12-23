# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline tests for ``gloxi.voice.store`` and the model download path (D230).

Exercises ``gloxi.engine.download`` / ``verified`` / ``recheck`` together with
``gloxi.voice.store.install`` / ``unpack`` / ``take`` / ``installed`` /
``pinned`` / ``remove`` against an in-process localhost HTTP server bound to
``127.0.0.1:0``. No external network, no root, all names and payloads invented.
"""

from __future__ import annotations

import ast
import errno
import hashlib
import io
import os
import shutil
import socket
import tarfile
import threading
import time
import zipfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
import pytest
from gloxi.engine import EngineError, ModelFile, download, recheck, verified
from gloxi.voice import store
from gloxi.voice.models import Pack

from gloxi import engine

# -- Localhost fake HTTP server ---------------------------------------------------


@dataclass
class _Route:
    body: bytes = b""
    status: int = 200
    headers: dict[str, str] = field(default_factory=dict)
    supports_range: bool = True
    cut_after: list[int | None] = field(default_factory=list)
    bad_content_range: str | None = None
    force_206: bool = False
    claimed_length: int | None = None
    stream_extra_bytes: int = 0
    delay_s: float = 0.0
    redirect_to: str | None = None
    calls: int = 0


class _FakeModelServer:
    """In-process HTTP server on 127.0.0.1:0 for deterministic download tests."""

    def __init__(self) -> None:
        self.routes: dict[str, _Route] = {}
        self.requests: list[tuple[str, dict[str, str]]] = []
        self._lock = threading.Lock()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:
                return

            def do_GET(self) -> None:
                with owner._lock:
                    hdrs = {k.lower(): v for k, v in self.headers.items()}
                    owner.requests.append((self.path, hdrs))
                    route = owner.routes.get(self.path)
                    if route is not None:
                        call_idx = route.calls
                        route.calls += 1
                    else:
                        call_idx = 0

                if route is None:
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    return

                if route.delay_s > 0:
                    time.sleep(route.delay_s)

                if route.redirect_to is not None:
                    self.send_response(route.status if 300 <= route.status < 400 else 302)
                    self.send_header("Location", route.redirect_to)
                    self.send_header("Content-Length", "0")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    return

                if route.status != 200:
                    self.send_response(route.status)
                    self.send_header("Content-Length", str(len(route.body)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    if route.body:
                        self.wfile.write(route.body)
                    return

                body = route.body
                rng = hdrs.get("range")
                start = 0
                status = 200
                extra_headers = dict(route.headers)

                if rng and route.supports_range and rng.startswith("bytes="):
                    spec = rng.removeprefix("bytes=").removesuffix("-")
                    try:
                        start = int(spec)
                    except ValueError:
                        start = 0
                    if start >= len(body):
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{len(body)}")
                        self.send_header("Content-Length", "0")
                        self.send_header("Connection", "close")
                        self.end_headers()
                        return
                    status = 206
                    payload = body[start:]
                    cr = (
                        route.bad_content_range
                        if route.bad_content_range is not None
                        else f"bytes {start}-{len(body) - 1}/{len(body)}"
                    )
                    extra_headers["Content-Range"] = cr
                elif route.force_206:
                    status = 206
                    payload = body[10:] if len(body) > 10 else body
                    extra_headers["Content-Range"] = (
                        route.bad_content_range or f"bytes 10-{max(len(body) - 1, 10)}/{len(body)}"
                    )
                else:
                    payload = body

                cut = route.cut_after[call_idx] if call_idx < len(route.cut_after) else None

                self.send_response(status)
                for k, v in extra_headers.items():
                    self.send_header(k, v)
                if route.stream_extra_bytes > 0:
                    # Close-delimited stream without Content-Length to test streaming bomb.
                    self.send_header("Connection", "close")
                    self.end_headers()
                    chunk = b"B" * 4096
                    remaining = len(payload) + route.stream_extra_bytes
                    try:
                        if payload:
                            self.wfile.write(payload)
                            self.wfile.flush()
                            remaining -= len(payload)
                        while remaining > 0:
                            n = min(len(chunk), remaining)
                            self.wfile.write(chunk[:n])
                            self.wfile.flush()
                            remaining -= n
                    except OSError:
                        pass
                    return

                claimed = route.claimed_length if route.claimed_length is not None else len(payload)
                self.send_header("Content-Length", str(claimed))
                self.send_header("Connection", "close")
                self.end_headers()

                to_send = payload if cut is None else payload[:cut]
                try:
                    self.wfile.write(to_send)
                    self.wfile.flush()
                except OSError:
                    pass

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._httpd.daemon_threads = True
        self._thread = threading.Thread(
            target=self._httpd.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        )
        self._thread.start()

    @property
    def base_url(self) -> str:
        host, port = self._httpd.server_address[:2]
        return f"http://{host}:{port}"

    def add(self, path: str, route: _Route) -> str:
        with self._lock:
            self.routes[path] = route
        return f"{self.base_url}{path}"

    def close(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=2.0)


@contextmanager
def fake_server():
    srv = _FakeModelServer()
    try:
        yield srv
    finally:
        srv.close()


# -- Fixture builders (all invented data) -----------------------------------------


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _pseudo_weights(size: int, seed: bytes = b"d230") -> bytes:
    """Deterministic incompressible bytes (ratio ~1.0 under bz2, like real ONNX)."""
    out = bytearray()
    block = seed
    while len(out) < size:
        block = hashlib.sha256(block).digest()
        out.extend(block)
    return bytes(out[:size])


def _make_model(
    data: bytes,
    url: str,
    *,
    filename: str = "demo-voice.onnx",
    sha256: str | None = None,
    size: int | None = None,
) -> ModelFile:
    return ModelFile(
        name="Invented Voice Model",
        filename=filename,
        url=url,
        sha256=_sha256(data) if sha256 is None else sha256,
        size=len(data) if size is None else size,
        source="localhost test fixture",
        licence="CC0-1.0",
    )


def _make_pack(
    data: bytes,
    url: str,
    *,
    filename: str = "demo-pack.tar.bz2",
    folder: str = "demo-pack",
    members: tuple[str, ...] = (),
    sha256: str | None = None,
    size: int | None = None,
) -> Pack:
    return Pack(
        key="demo-pack",
        kind="piper",
        file=_make_model(data, url, filename=filename, sha256=sha256, size=size),
        folder=folder,
        author="Test Author",
        members=members,
    )


def _tar_bz2_bytes(top: str, files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:bz2") as tar:
        for rel, content in files.items():
            info = tarfile.TarInfo(f"{top}/{rel}")
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content))
    return buf.getvalue()


def _wheel_bytes(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


def _run_with_timeout(fn, timeout: float = 1.5) -> tuple[bool, Any, BaseException | None]:
    """Run ``fn`` in a daemon thread; returns (finished, value, exception)."""
    out: dict[str, Any] = {"done": False, "val": None, "exc": None}

    def target() -> None:
        try:
            out["val"] = fn()
        except BaseException as exc:  # noqa: BLE001
            out["exc"] = exc
        finally:
            out["done"] = True

    t = threading.Thread(target=target, daemon=True)
    t.start()
    t.join(timeout=timeout)
    return out["done"], out["val"], out["exc"]


# -- Section A: Localhost HTTP server — install, interrupt, resume, idempotency ---


def test_store_install_tar_bz2_over_localhost_http(tmp_path: Path) -> None:
    archive = _tar_bz2_bytes(
        "demo-stt",
        {"model.onnx": _pseudo_weights(2048, b"stt"), "tokens.txt": b"a 1\nb 2\n"},
    )
    with fake_server() as srv:
        url = srv.add("/models/demo-stt.tar.bz2", _Route(body=archive))
        pack = _make_pack(archive, url, filename="demo-stt.tar.bz2", folder="demo-stt")
        base = tmp_path / "voice"
        seen_progress: list[tuple[int, int]] = []

        folder = store.install(pack, base, progress=lambda d, t: seen_progress.append((d, t)))

        assert folder == base / "demo-stt"
        assert (folder / "model.onnx").read_bytes() == _pseudo_weights(2048, b"stt")
        assert (folder / "tokens.txt").read_bytes() == b"a 1\nb 2\n"
        assert store.installed(pack, base) == folder
        assert store.missing((pack,), base) == ()
        # Downloaded archive removed after successful unpack.
        assert not (base / ".downloads" / "demo-stt.tar.bz2").exists()
        assert not (base / ".demo-stt.unpacking").exists()
        assert seen_progress and seen_progress[-1] == (len(archive), len(archive))


def test_store_install_wheel_over_localhost_http(tmp_path: Path) -> None:
    whl = _wheel_bytes(
        {
            "stress_pkg/stress.trie": b"TRIE-DATA-12345",
            "stress_pkg/LICENSE": b"MIT-TEST",
            "stress_pkg/ignored.py": b"print(1)\n",
        }
    )
    with fake_server() as srv:
        url = srv.add("/pypi/demo_stress-1.0.whl", _Route(body=whl))
        pack = _make_pack(
            whl,
            url,
            filename="demo_stress-1.0.whl",
            folder="demo-stress",
            members=("stress_pkg/stress.trie", "stress_pkg/LICENSE"),
        )
        base = tmp_path / "voice"
        folder = store.install(pack, base)

        assert (folder / "stress.trie").read_bytes() == b"TRIE-DATA-12345"
        assert (folder / "LICENSE").read_bytes() == b"MIT-TEST"
        assert not (folder / "ignored.py").exists()
        assert store.installed(pack, base) == folder


def test_store_install_single_file_over_localhost_http(tmp_path: Path) -> None:
    payload = b"SILERO-FAKE-ONNX-" * 150
    with fake_server() as srv:
        url = srv.add("/vad/demo_vad.onnx", _Route(body=payload))
        pack = _make_pack(payload, url, filename="demo_vad.onnx", folder="demo-vad")
        base = tmp_path / "voice"
        folder = store.install(pack, base)

        assert (folder / "demo_vad.onnx").read_bytes() == payload
        assert store.installed(pack, base) == folder


def test_store_install_is_idempotent_with_zero_http_requests(tmp_path: Path) -> None:
    payload = b"IDEMPOTENT-VOICE-" * 100
    with fake_server() as srv:
        url = srv.add("/vad/idemp.onnx", _Route(body=payload))
        pack = _make_pack(payload, url, filename="idemp.onnx", folder="idemp-vad")
        base = tmp_path / "voice"

        first = store.install(pack, base)
        assert len(srv.requests) == 1

        second = store.install(pack, base)
        assert second == first
        assert len(srv.requests) == 1


def test_store_install_interrupted_then_resumed_over_localhost_http(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(engine, "CHUNK", 512)
    weights = _pseudo_weights(4096, b"resume")
    archive = _tar_bz2_bytes("resumed-pack", {"weights.bin": weights})
    cut = 1536
    assert 0 < cut < len(archive)

    with fake_server() as srv:
        url = srv.add(
            "/models/resumed-pack.tar.bz2",
            _Route(body=archive, cut_after=[cut, None]),
        )
        pack = _make_pack(archive, url, filename="resumed-pack.tar.bz2", folder="resumed-pack")
        base = tmp_path / "voice"

        # First attempt drops mid-stream; .part is kept for resume, pack not installed.
        with pytest.raises(EngineError, match="download failed"):
            store.install(pack, base)

        part = base / ".downloads" / "resumed-pack.tar.bz2.part"
        assert part.is_file()
        assert 0 < part.stat().st_size <= cut
        saved = part.stat().st_size
        assert store.installed(pack, base) is None

        # Second attempt sends Range: bytes=<cut>- and completes the install.
        folder = store.install(pack, base)
        assert folder == base / "resumed-pack"
        assert (folder / "weights.bin").read_bytes() == weights
        assert not part.exists()
        assert srv.requests[0][1].get("range") is None
        assert srv.requests[1][1].get("range") == f"bytes={saved}-"


def test_store_install_restarts_when_localhost_ignores_range(tmp_path: Path) -> None:
    payload = b"NO-RANGE-SERVER-" * 200
    with fake_server() as srv:
        url = srv.add("/models/norange.onnx", _Route(body=payload, supports_range=False))
        pack = _make_pack(payload, url, filename="norange.onnx", folder="norange")
        base = tmp_path / "voice"
        downloads = base / ".downloads"
        downloads.mkdir(parents=True)
        (downloads / "norange.onnx.part").write_bytes(payload[:300])

        folder = store.install(pack, base)
        assert (folder / "norange.onnx").read_bytes() == payload
        assert srv.requests[0][1].get("range") == "bytes=300-"


def test_download_oversized_existing_part_is_discarded_and_restarted(tmp_path: Path) -> None:
    payload = b"SMALL-MODEL-" * 50
    with fake_server() as srv:
        url = srv.add("/models/small.onnx", _Route(body=payload))
        model = _make_model(payload, url, filename="small.onnx")
        (tmp_path / "small.onnx.part").write_bytes(b"JUNK" * (len(payload) + 100))

        path = download(model, tmp_path)
        assert path.read_bytes() == payload
        assert srv.requests[0][1].get("range") is None


@pytest.mark.xfail(
    strict=True,
    reason="V2: full-size .part sends Range: bytes=<size>- and triggers HTTP 416",
)
def test_download_exact_size_valid_part_finalizes_without_416(tmp_path: Path) -> None:
    payload = b"COMPLETE-PART-" * 100
    with fake_server() as srv:
        url = srv.add("/models/full.onnx", _Route(body=payload))
        model = _make_model(payload, url, filename="full.onnx")
        (tmp_path / "full.onnx.part").write_bytes(payload)

        path = download(model, tmp_path)
        assert path == tmp_path / "full.onnx"
        assert path.read_bytes() == payload
        assert not (tmp_path / "full.onnx.part").exists()


@pytest.mark.xfail(
    strict=True,
    reason="V2: corrupt full-size .part sends Range: bytes=<size>- and fails with 416",
)
def test_download_exact_size_corrupt_part_restarts_without_416(tmp_path: Path) -> None:
    payload = b"GOOD-CONTENT-" * 100
    corrupt = b"X" * len(payload)
    with fake_server() as srv:
        url = srv.add("/models/corrupt-full.onnx", _Route(body=payload))
        model = _make_model(payload, url, filename="corrupt-full.onnx")
        (tmp_path / "corrupt-full.onnx.part").write_bytes(corrupt)

        path = download(model, tmp_path)
        assert path.read_bytes() == payload
        assert srv.requests[0][1].get("range") is None


@pytest.mark.xfail(
    strict=True,
    reason="V1: download() ignores mismatched Content-Range on 206 Partial Content",
)
def test_download_rejects_mismatched_content_range_on_206(tmp_path: Path) -> None:
    payload = b"0123456789" * 40
    with fake_server() as srv:
        url = srv.add(
            "/models/bad-range.onnx",
            _Route(body=payload, bad_content_range=f"bytes 0-{len(payload) - 1}/{len(payload)}"),
        )
        model = _make_model(payload, url, filename="bad-range.onnx")
        (tmp_path / "bad-range.onnx.part").write_bytes(payload[:100])

        with pytest.raises(EngineError, match="range|206|Content-Range"):
            download(model, tmp_path)


@pytest.mark.xfail(
    strict=True,
    reason="V1: download() accepts unsolicited 206 when no Range header was sent",
)
def test_download_rejects_unsolicited_206_when_starting_from_zero(tmp_path: Path) -> None:
    payload = b"UNSOLICITED-206-" * 40
    with fake_server() as srv:
        url = srv.add("/models/unsolicited206.onnx", _Route(body=payload, force_206=True))
        model = _make_model(payload, url, filename="unsolicited206.onnx")

        with pytest.raises(EngineError, match="206|range|unexpected"):
            download(model, tmp_path)


# -- Section B: Hash verification, truncation & corrupt archives ------------------


def test_download_rejects_wrong_hash_same_size_over_localhost(tmp_path: Path) -> None:
    expected = b"EXPECTED-BYTES-" * 80
    tampered = expected[:-1] + (b"!" if expected[-1:] != b"!" else b"?")
    assert len(tampered) == len(expected)

    with fake_server() as srv:
        url = srv.add("/models/wronghash.onnx", _Route(body=tampered))
        model = _make_model(expected, url, filename="wronghash.onnx")

        with pytest.raises(EngineError, match="damaged|expected"):
            download(model, tmp_path)

        assert not (tmp_path / "wronghash.onnx").exists()
        assert not (tmp_path / "wronghash.onnx.part").exists()


def test_download_rejects_truncated_clean_response_over_localhost(tmp_path: Path) -> None:
    expected = b"FULL-PAYLOAD-" * 100
    truncated = expected[: len(expected) // 2]

    with fake_server() as srv:
        url = srv.add("/models/trunc.onnx", _Route(body=truncated))
        model = _make_model(expected, url, filename="trunc.onnx")

        with pytest.raises(EngineError, match="damaged|expected"):
            download(model, tmp_path)

        assert not (tmp_path / "trunc.onnx").exists()
        assert not (tmp_path / "trunc.onnx.part").exists()


def test_download_and_pinned_reject_uppercase_sha256_pin(tmp_path: Path) -> None:
    payload = b"CASE-SENSITIVE-PIN"
    with fake_server() as srv:
        url = srv.add("/models/upper.onnx", _Route(body=payload))
        model = _make_model(
            payload,
            url,
            filename="upper.onnx",
            sha256=_sha256(payload).upper(),
        )
        with pytest.raises(EngineError, match="damaged|expected"):
            download(model, tmp_path)

    raw = tmp_path / "raw.onnx"
    raw.write_bytes(payload)
    assert not store.pinned(raw, model)


def test_store_install_rejects_fetch_returning_tampered_file(tmp_path: Path) -> None:
    expected = b"PINNED-MODEL-BYTES"
    tampered = b"EVIL---MODEL-BYTES"
    planted = tmp_path / "planted.onnx"
    planted.write_bytes(tampered)
    pack = _make_pack(expected, "http://127.0.0.1:1/unused", filename="m.onnx", folder="m-pack")

    with pytest.raises(EngineError, match="not the expected file"):
        store.install(pack, tmp_path / "voice", fetch=lambda *a, **kw: planted)

    assert not planted.exists()
    assert store.installed(pack, tmp_path / "voice") is None


def test_store_install_corrupt_tar_bz2_cleans_unpacking_dir(tmp_path: Path) -> None:
    garbage = b"NOT-A-VALID-TAR-BZ2-ARCHIVE" * 20
    with fake_server() as srv:
        url = srv.add("/models/bad.tar.bz2", _Route(body=garbage))
        pack = _make_pack(garbage, url, filename="bad.tar.bz2", folder="bad-tar")
        base = tmp_path / "voice"

        with pytest.raises(EngineError, match="damaged"):
            store.install(pack, base)

        assert not (base / ".bad-tar.unpacking").exists()
        assert not (base / "bad-tar").exists()


def test_store_install_corrupt_wheel_cleans_unpacking_dir(tmp_path: Path) -> None:
    garbage = b"NOT-A-ZIP-WHEEL" * 20
    with fake_server() as srv:
        url = srv.add("/pypi/bad.whl", _Route(body=garbage))
        pack = _make_pack(
            garbage,
            url,
            filename="bad.whl",
            folder="bad-whl",
            members=("pkg/data.bin",),
        )
        base = tmp_path / "voice"

        with pytest.raises(EngineError, match="damaged"):
            store.install(pack, base)

        assert not (base / ".bad-whl.unpacking").exists()
        assert not (base / "bad-whl").exists()


def test_store_take_rejects_missing_member_and_forged_zip_header(tmp_path: Path) -> None:
    whl = tmp_path / "ok.whl"
    whl.write_bytes(_wheel_bytes({"pkg/a.bin": b"hello"}))
    with pytest.raises(EngineError, match="lacks"):
        store.take(whl, tmp_path / "out1", ("pkg/missing.bin",), limit=1024)

    # Forge info.file_size smaller than the actual uncompressed stream (4096 -> 10).
    real_data = b"A" * 4096
    raw = bytearray(_wheel_bytes({"pkg/bomb.bin": real_data}))
    cd_off = raw.index(b"PK\x01\x02")
    raw[22:26] = (10).to_bytes(4, "little")
    raw[cd_off + 24 : cd_off + 28] = (10).to_bytes(4, "little")
    forged = tmp_path / "forged.whl"
    forged.write_bytes(bytes(raw))

    with pytest.raises(EngineError, match="larger than expected|damaged"):
        store.take(forged, tmp_path / "out2", ("pkg/bomb.bin",), limit=100_000)


@pytest.mark.parametrize("member_type", [tarfile.LNKTYPE, tarfile.FIFOTYPE])
def test_store_unpack_rejects_hardlink_and_fifo_in_tar(tmp_path: Path, member_type: bytes) -> None:
    arc = tmp_path / "hostile.tar.bz2"
    with tarfile.open(arc, "w:bz2") as tar:
        info = tarfile.TarInfo("demo/bad_entry")
        info.type = member_type
        if member_type == tarfile.LNKTYPE:
            info.linkname = "/etc/passwd"
        tar.addfile(info)

    with pytest.raises(EngineError, match="unexpected entry"):
        store.unpack(arc, tmp_path / "dest", "demo", limit=10_000)


# -- Section C: HTTP errors, timeouts, redirects & streaming size bombs -----------


@pytest.mark.parametrize("status", [404, 500, 503, 429])
def test_download_http_errors_over_localhost(tmp_path: Path, status: int) -> None:
    payload = b"EXPECTED"
    with fake_server() as srv:
        url = srv.add(f"/err/{status}", _Route(body=b"error", status=status))
        model = _make_model(payload, url, filename=f"err_{status}.onnx")

        with pytest.raises(EngineError, match=f"HTTP {status}"):
            download(model, tmp_path)

        assert not (tmp_path / model.filename).exists()


def test_download_timeout_on_slow_localhost_server(tmp_path: Path) -> None:
    payload = b"SLOW-DATA"
    with fake_server() as srv:
        url = srv.add("/slow/model.onnx", _Route(body=payload, delay_s=0.6))
        model = _make_model(payload, url, filename="slow.onnx")
        with (
            httpx.Client(timeout=httpx.Timeout(0.1)) as client,
            pytest.raises(EngineError, match="download failed"),
        ):
            download(model, tmp_path, client=client)

        assert not (tmp_path / "slow.onnx").exists()


def test_download_connection_refused_on_closed_localhost_port(tmp_path: Path) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        unused_port = s.getsockname()[1]

    payload = b"NEVER-REACHED"
    model = _make_model(payload, f"http://127.0.0.1:{unused_port}/m.onnx", filename="closed.onnx")
    with pytest.raises(EngineError, match="download failed"):
        download(model, tmp_path)


def test_download_follows_valid_localhost_redirect(tmp_path: Path) -> None:
    payload = b"REDIRECTED-MODEL-" * 60
    with fake_server() as srv:
        real_url = srv.add("/real/model.onnx", _Route(body=payload))
        redir_url = srv.add("/old/model.onnx", _Route(status=302, redirect_to=real_url))
        model = _make_model(payload, redir_url, filename="redir.onnx")

        path = download(model, tmp_path)
        assert path.read_bytes() == payload


def test_download_rejects_redirect_loop_and_file_scheme(tmp_path: Path) -> None:
    payload = b"NEVER"
    with fake_server() as srv:
        loop_a = f"{srv.base_url}/loop-a"
        loop_b = f"{srv.base_url}/loop-b"
        srv.add("/loop-a", _Route(status=302, redirect_to=loop_b))
        srv.add("/loop-b", _Route(status=302, redirect_to=loop_a))
        file_redir = srv.add("/to-file", _Route(status=302, redirect_to="file:///etc/passwd"))

        with pytest.raises(EngineError, match="download failed"):
            download(_make_model(payload, loop_a, filename="loop.onnx"), tmp_path)

        with pytest.raises(EngineError, match="download failed"):
            download(_make_model(payload, file_redir, filename="file.onnx"), tmp_path)


@pytest.mark.xfail(
    strict=True,
    reason="V7: download() follows HTTPS -> HTTP downgrade redirects silently",
)
def test_download_rejects_https_to_http_downgrade_redirect(tmp_path: Path) -> None:
    payload = b"DOWNGRADE-PAYLOAD-" * 40
    with fake_server() as srv:
        http_target = srv.add("/plain/model.onnx", _Route(body=payload))

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.scheme == "https":
                return httpx.Response(302, headers={"Location": http_target})
            return httpx.Response(200, content=payload)

        model = _make_model(payload, "https://models.invalid/model.onnx", filename="downgrade.onnx")
        with (
            httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True) as client,
            pytest.raises(EngineError, match="https|downgrade|redirect|scheme"),
        ):
            download(model, tmp_path, client=client)


@pytest.mark.xfail(
    strict=True,
    reason="V3: download() does not check Content-Length before streaming to disk",
)
def test_download_aborts_on_oversized_content_length(tmp_path: Path) -> None:
    expected = b"TINY-MODEL"
    oversized = b"Z" * 100_000
    with fake_server() as srv:
        url = srv.add("/models/oversized.onnx", _Route(body=oversized))
        model = _make_model(expected, url, filename="oversized.onnx")
        progress_seen: list[int] = []

        with pytest.raises(EngineError, match="larger|size|damaged"):
            download(model, tmp_path, progress=lambda d, _t: progress_seen.append(d))

        # Must abort before writing the 100 KB body to disk.
        assert not progress_seen or max(progress_seen) <= len(expected)


@pytest.mark.xfail(
    strict=True,
    reason="V3: download() has no streaming cap and writes chunks past model.size",
)
def test_download_aborts_streaming_bomb_past_model_size(tmp_path: Path) -> None:
    expected = b"BOUNDED-MODEL-" * 20
    with fake_server() as srv:
        # Close-delimited response (no Content-Length) streaming 64 KB past model.size.
        url = srv.add(
            "/models/bomb.onnx",
            _Route(body=expected, stream_extra_bytes=65_536),
        )
        model = _make_model(expected, url, filename="bomb.onnx")
        max_written = 0

        def on_progress(done: int, _total: int) -> None:
            nonlocal max_written
            max_written = max(max_written, done)

        with pytest.raises(EngineError, match="larger|size|damaged"):
            download(model, tmp_path, progress=on_progress)

        assert max_written <= len(expected) + 8192
        assert not (tmp_path / "bomb.onnx.part").exists()


# -- Section D: Disk full (ENOSPC) & read-only cache dir --------------------------


@pytest.mark.xfail(
    strict=True,
    reason="V4: download() leaks raw OSError(ENOSPC) instead of EngineError",
)
def test_download_enospc_raises_engine_error_and_cleans_part(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = b"DISK-FULL-TEST-" * 200
    with fake_server() as srv:
        url = srv.add("/models/enospc.onnx", _Route(body=payload))
        model = _make_model(payload, url, filename="enospc.onnx")

        orig_open = Path.open

        class _FullFile:
            def __init__(self, inner: Any) -> None:
                self._inner = inner

            def __enter__(self) -> _FullFile:
                self._inner.__enter__()
                return self

            def __exit__(self, *args: Any) -> Any:
                return self._inner.__exit__(*args)

            def write(self, data: bytes) -> int:
                raise OSError(errno.ENOSPC, "No space left on device")

        def failing_open(self: Path, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
            fh = orig_open(self, mode, *args, **kwargs)
            if self.name.endswith(".part") and ("w" in mode or "a" in mode):
                return _FullFile(fh)
            return fh

        orig_fdopen = os.fdopen

        def failing_fdopen(fd: int, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
            fh = orig_fdopen(fd, mode, *args, **kwargs)
            if "w" in mode or "a" in mode:
                return _FullFile(fh)
            return fh

        monkeypatch.setattr(Path, "open", failing_open)
        monkeypatch.setattr(os, "fdopen", failing_fdopen)

        with pytest.raises(EngineError):
            download(model, tmp_path)

        assert not (tmp_path / "enospc.onnx.part").exists()


@pytest.mark.xfail(
    strict=True,
    reason="V4: download() leaks raw PermissionError on read-only dest_dir",
)
def test_download_readonly_dest_dir_raises_engine_error(tmp_path: Path) -> None:
    if os.geteuid() == 0:
        pytest.skip("root bypasses POSIX mode 0o555")
    ro_dir = tmp_path / "readonly"
    ro_dir.mkdir(mode=0o555)
    try:
        payload = b"READONLY-TEST"
        with fake_server() as srv:
            url = srv.add("/models/ro.onnx", _Route(body=payload))
            model = _make_model(payload, url, filename="ro.onnx")
            with pytest.raises(EngineError):
                download(model, ro_dir)
    finally:
        ro_dir.chmod(0o755)


def test_store_install_enospc_during_unpack_cleans_tmp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = _tar_bz2_bytes("enospc-tar", {"model.onnx": _pseudo_weights(2048, b"enospc")})
    with fake_server() as srv:
        url = srv.add("/models/enospc-tar.tar.bz2", _Route(body=archive))
        pack = _make_pack(archive, url, filename="enospc-tar.tar.bz2", folder="enospc-tar")
        base = tmp_path / "voice"

        def fail_extract(*_args: Any, **_kwargs: Any) -> None:
            raise OSError(errno.ENOSPC, "No space left on device")

        monkeypatch.setattr(tarfile.TarFile, "extract", fail_extract)

        with pytest.raises(EngineError, match="could not be unpacked"):
            store.install(pack, base)

        assert not (base / ".enospc-tar.unpacking").exists()
        assert not (base / "enospc-tar").exists()


def test_store_install_enospc_during_single_file_copy_cleans_tmp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = b"SINGLE-ENOSPC-" * 50
    with fake_server() as srv:
        url = srv.add("/models/single.onnx", _Route(body=payload))
        pack = _make_pack(payload, url, filename="single.onnx", folder="single-pack")
        base = tmp_path / "voice"
        # Pre-existing unmarked folder should remain untouched if unpack fails before replace.
        prior = base / "single-pack"
        prior.mkdir(parents=True)
        (prior / "keep.txt").write_text("prior", encoding="utf-8")

        def fail_copy(*_args: Any, **_kwargs: Any) -> None:
            raise OSError(errno.ENOSPC, "No space left on device")

        monkeypatch.setattr(shutil, "copyfile", fail_copy)

        with pytest.raises(EngineError, match="could not be unpacked"):
            store.install(pack, base)

        assert not (base / ".single-pack.unpacking").exists()
        assert (prior / "keep.txt").read_text(encoding="utf-8") == "prior"


# -- Section E: File substitution, symlinks, FIFOs & path traversal ---------------


@pytest.mark.xfail(
    strict=True,
    reason="V5: download() does not validate model.filename against path traversal",
)
@pytest.mark.parametrize("bad_name", ["../escape.onnx", "/tmp/escape.onnx", "sub/escape.onnx"])
def test_download_rejects_filename_path_traversal(tmp_path: Path, bad_name: str) -> None:
    payload = b"TRAVERSAL-BYTES"
    dest = tmp_path / "cache"
    dest.mkdir()
    with fake_server() as srv:
        url = srv.add("/models/trav.onnx", _Route(body=payload))
        model = _make_model(payload, url, filename=bad_name)
        with pytest.raises(EngineError, match="filename|name|invalid"):
            download(model, dest)
    assert not (tmp_path / "escape.onnx").exists()


@pytest.mark.xfail(
    strict=True,
    reason="V5: download() follows existing symlink at .part and overwrites target",
)
def test_download_refuses_existing_symlink_part_file(tmp_path: Path) -> None:
    victim = tmp_path / "victim.txt"
    victim.write_text("ORIGINAL-SECRET", encoding="utf-8")
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "m.onnx.part").symlink_to(victim)

    payload = b"OVERWRITE-ATTEMPT-" * 10
    with fake_server() as srv:
        url = srv.add("/models/m.onnx", _Route(body=payload))
        model = _make_model(payload, url, filename="m.onnx")
        with pytest.raises(EngineError):
            download(model, cache)

    assert victim.read_text(encoding="utf-8") == "ORIGINAL-SECRET"


@pytest.mark.xfail(
    strict=True,
    reason="V5: download() follows dangling symlink at .part and creates target",
)
def test_download_refuses_dangling_symlink_part_file(tmp_path: Path) -> None:
    victim = tmp_path / "created_via_symlink.txt"
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "m.onnx.part").symlink_to(victim)

    payload = b"DANGLING-SYMLINK-TEST"
    with fake_server() as srv:
        url = srv.add("/models/m.onnx", _Route(body=payload))
        model = _make_model(payload, url, filename="m.onnx")
        with pytest.raises(EngineError):
            download(model, cache)

    assert not victim.exists()


@pytest.mark.xfail(
    strict=True,
    reason="V5: download() opens FIFO at .part without O_NOFOLLOW/regular check",
)
def test_download_refuses_fifo_part_file(tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    cache.mkdir()
    fifo = cache / "m.onnx.part"
    os.mkfifo(fifo)

    payload = b"FIFO-TEST"
    with fake_server() as srv:
        url = srv.add("/models/m.onnx", _Route(body=payload))
        model = _make_model(payload, url, filename="m.onnx")
        finished, _val, exc = _run_with_timeout(lambda: download(model, cache), timeout=0.6)

    assert finished, "download() blocked on FIFO .part file"
    assert isinstance(exc, EngineError)


@pytest.mark.parametrize(
    "bad_folder",
    ["../evil", "/etc", ".hidden", "a/b", "foo..bar", "", "bad name", "a\\b"],
)
def test_store_rejects_bad_folder_names(tmp_path: Path, bad_folder: str) -> None:
    payload = b"DATA"
    pack = _make_pack(payload, "http://127.0.0.1:1/unused", filename="x.onnx", folder=bad_folder)
    base = tmp_path / "voice"

    assert store.installed(pack, base) is None
    with pytest.raises(EngineError, match="bad folder name"):
        store.install(pack, base, fetch=lambda *a, **kw: tmp_path / "never")
    store.remove(pack, base)  # must be a safe no-op


@pytest.mark.xfail(
    strict=True,
    reason="V6c: single-file store.install() does not validate pack.file.filename",
)
def test_store_install_single_file_rejects_filename_traversal(tmp_path: Path) -> None:
    payload = b"SINGLE-FILE-TRAVERSAL"
    src = tmp_path / "src.onnx"
    src.write_bytes(payload)
    pack = _make_pack(
        payload,
        "http://127.0.0.1:1/unused",
        filename="../escaped.onnx",
        folder="safe-folder",
    )
    base = tmp_path / "voice"

    with pytest.raises(EngineError):
        store.install(pack, base, fetch=lambda *a, **kw: src)

    assert not (base / "escaped.onnx").exists()


@pytest.mark.xfail(
    strict=True,
    reason="V6a: store.installed() follows a symlink on .gloxi-pack marker",
)
def test_store_installed_rejects_symlink_marker(tmp_path: Path) -> None:
    payload = b"MARKER-SYMLINK-TEST"
    pack = _make_pack(payload, "http://127.0.0.1:1/unused", filename="m.onnx", folder="demo")
    base = tmp_path / "voice"
    folder = base / "demo"
    folder.mkdir(parents=True)
    outside = tmp_path / "forged_hash.txt"
    outside.write_text(pack.file.sha256 + "\n", encoding="utf-8")
    (folder / store.MARKER).symlink_to(outside)

    assert store.installed(pack, base) is None


@pytest.mark.xfail(
    strict=True,
    reason="V6b: store.pinned() follows symlinks and blocks on FIFOs",
)
def test_store_pinned_rejects_symlink_and_fifo(tmp_path: Path) -> None:
    payload = b"PINNED-REGULAR-ONLY"
    model = _make_model(payload, "http://127.0.0.1:1/unused", filename="m.onnx")
    real = tmp_path / "real.onnx"
    real.write_bytes(payload)
    link = tmp_path / "link.onnx"
    link.symlink_to(real)
    assert store.pinned(link, model) is False

    fifo = tmp_path / "pipe.onnx"
    os.mkfifo(fifo)
    finished, val, _exc = _run_with_timeout(lambda: store.pinned(fifo, model), timeout=0.6)
    assert finished, "store.pinned() blocked on FIFO"
    assert val is False


@pytest.mark.xfail(
    strict=True,
    reason="V6d: store.install() fails when .<folder>.unpacking is a symlink",
)
def test_store_install_recovers_from_planted_symlink_unpacking_tmp(tmp_path: Path) -> None:
    payload = b"RECOVER-TMP-SYMLINK"
    with fake_server() as srv:
        url = srv.add("/models/rec.onnx", _Route(body=payload))
        pack = _make_pack(payload, url, filename="rec.onnx", folder="rec-pack")
        base = tmp_path / "voice"
        base.mkdir(parents=True)
        victim_dir = tmp_path / "victim_dir"
        victim_dir.mkdir()
        (victim_dir / "precious.txt").write_text("do not delete", encoding="utf-8")
        (base / ".rec-pack.unpacking").symlink_to(victim_dir)

        folder = store.install(pack, base)
        assert (folder / "rec.onnx").read_bytes() == payload
        assert (victim_dir / "precious.txt").read_text(encoding="utf-8") == "do not delete"


@pytest.mark.xfail(
    strict=True,
    reason="V6e: store.install() fails when target folder is a regular file",
)
def test_store_install_replaces_planted_regular_file_at_folder(tmp_path: Path) -> None:
    payload = b"REPLACE-REGULAR-FILE"
    with fake_server() as srv:
        url = srv.add("/models/reg.onnx", _Route(body=payload))
        pack = _make_pack(payload, url, filename="reg.onnx", folder="reg-pack")
        base = tmp_path / "voice"
        base.mkdir(parents=True)
        (base / "reg-pack").write_text("planted file, not a directory", encoding="utf-8")

        folder = store.install(pack, base)
        assert folder.is_dir()
        assert (folder / "reg.onnx").read_bytes() == payload


def test_store_remove_unlinks_symlink_without_touching_target(tmp_path: Path) -> None:
    payload = b"REMOVE-SAFE"
    pack = _make_pack(payload, "http://127.0.0.1:1/unused", filename="r.onnx", folder="rm-pack")
    base = tmp_path / "voice"
    base.mkdir(parents=True)
    victim = tmp_path / "victim_dir"
    victim.mkdir()
    (victim / "keep.txt").write_text("safe", encoding="utf-8")
    (base / "rm-pack").symlink_to(victim)

    store.remove(pack, base)
    assert not (base / "rm-pack").is_symlink()
    assert (victim / "keep.txt").read_text(encoding="utf-8") == "safe"


def test_store_install_replaces_tampered_or_unmarked_folder(tmp_path: Path) -> None:
    payload = b"FRESH-MODEL-DATA-" * 40
    with fake_server() as srv:
        url = srv.add("/models/fresh.onnx", _Route(body=payload))
        pack = _make_pack(payload, url, filename="fresh.onnx", folder="fresh-pack")
        base = tmp_path / "voice"
        stale = base / "fresh-pack"
        stale.mkdir(parents=True)
        (stale / "stale.bin").write_bytes(b"old")
        (stale / store.MARKER).write_text("0" * 64 + "\n", encoding="utf-8")

        folder = store.install(pack, base)
        assert not (folder / "stale.bin").exists()
        assert (folder / "fresh.onnx").read_bytes() == payload
        assert store.installed(pack, base) == folder


def test_engine_verified_and_recheck_detect_file_substitution(tmp_path: Path) -> None:
    payload = b"AUTHENTIC-WEIGHTS-" * 100
    with fake_server() as srv:
        url = srv.add("/models/auth.gguf", _Route(body=payload))
        model = _make_model(payload, url, filename="auth.gguf")
        target = download(model, tmp_path)

    assert verified(model, tmp_path) == target
    orig_st = target.stat()

    # Replace with same-size tampered content and a different mtime -> verified() rejects.
    tampered = b"T" * len(payload)
    target.write_bytes(tampered)
    os.utime(target, ns=(orig_st.st_atime_ns, orig_st.st_mtime_ns + 5_000_000_000))
    assert verified(model, tmp_path) is None

    # Even if an attacker restores the exact mtime_ns, recheck() hashes the file and rejects it.
    os.utime(target, ns=(orig_st.st_atime_ns, orig_st.st_mtime_ns))
    assert verified(model, tmp_path) == target
    assert recheck(model, tmp_path) is False
    assert verified(model, tmp_path) is None
    assert engine.recheck_due(model, tmp_path, now=time.time() + engine.RECHECK_SECONDS + 1) is True


# -- Section F: Offline hygiene (AST check) ---------------------------------------


def test_module_stays_strictly_offline() -> None:
    source = Path(__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    forbidden = {"urllib.request", "requests", "subprocess", "aiohttp"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name not in forbidden
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert node.module not in forbidden
