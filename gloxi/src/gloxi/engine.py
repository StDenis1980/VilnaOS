# SPDX-License-Identifier: GPL-3.0-or-later
"""The local model engine that Gloxi starts itself (ADR 0004, ADR 0008).

In the Flatpak, llama.cpp's ``llama-server`` ships inside the package and the
model weights do not: they are about 2.5 GB, so Gloxi downloads them on the
first start, and only after the person agrees. Running from source, a
``llama-server`` that is already listening is simply used.

Rules:

- Nothing is downloaded without an explicit yes. The question names the
  model, the size, where it comes from and where it will be kept.
- The file is checked against the SHA-256 pinned here before it is used;
  a file that does not match is deleted.
- The server listens only on this computer: on a private Unix socket in the
  Flatpak (gloxi.localkey), else on 127.0.0.1.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from gettext import gettext as _
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from gloxi import localkey
from gloxi.i18n import N_

CHUNK = 1 << 20


@dataclass(frozen=True)
class ModelFile:
    name: str  # shown to the person
    filename: str
    url: str
    sha256: str
    size: int  # bytes
    source: str  # who publishes it, shown to the person
    licence: str


# ADR 0008: Qwen3 4B, Q4_K_M, without "thinking". Every address names a commit,
# so that a new upload upstream changes nothing here. tools/check_model.py checks
# these values against Hugging Face: in CI when a PR changes them, and nightly.
DEFAULT_MODEL = ModelFile(
    name="Qwen3 4B (Q4_K_M)",
    filename="Qwen3-4B-Q4_K_M.gguf",
    url="https://huggingface.co/Qwen/Qwen3-4B-GGUF/resolve/bc640142c66e1fdd12af0bd68f40445458f3869b/Qwen3-4B-Q4_K_M.gguf",
    sha256="7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5",
    size=2_497_280_256,
    source=N_("Qwen (Alibaba Cloud) on Hugging Face"),
    licence="Apache-2.0",
)

# Decisions of 2026-11-03 and 2026-11-04 (ADR 0008, docs/benchmarks.md): the best
# of seven candidates (56 of 63 tasks, Ukrainian 24 of 27). Gloxi offers it on
# computers with 16 GB of RAM or more, and only after a speed test shows that it
# will be fast enough there (gloxi.upgrade).
LARGE_MODEL = ModelFile(
    name="Ministral 3 8B (Q4_K_M)",
    filename="Ministral-3-8B-Instruct-2512-Q4_K_M.gguf",
    url=(
        "https://huggingface.co/mistralai/Ministral-3-8B-Instruct-2512-GGUF/resolve/0102285ad796bd99af90f58de616092e5630e970/"
        "Ministral-3-8B-Instruct-2512-Q4_K_M.gguf"
    ),
    sha256="33e7a72cf5e6e2cfc2f2847075acc013d68bba023e35310cef86b5cf8fdca761",
    size=5_198_911_904,
    source=N_("Mistral AI on Hugging Face"),
    licence="Apache-2.0",
)

# Decision of 2026-11-13 (ADR 0008, docs/benchmarks.md): for computers with a
# graphics card of 12 GB. On an RTX 3060 it ran wholly on the card: 58 of 63
# tasks, Ukrainian 27 of 27, 32 tokens per second, 2000 tokens read in 1.9 s.
GPU_MODEL = ModelFile(
    name="Ministral 3 14B (Q4_K_M)",
    filename="Ministral-3-14B-Instruct-2512-Q4_K_M.gguf",
    url=(
        "https://huggingface.co/mistralai/Ministral-3-14B-Instruct-2512-GGUF/resolve/74fac473c43357d7fb2671713608183cc72496d0/"
        "Ministral-3-14B-Instruct-2512-Q4_K_M.gguf"
    ),
    sha256="824e0f3373e69b84f2cae46fdcb9bd1ebc6ab3bfc7acc125d818b7b8178cc613",
    size=8_239_593_024,
    source=N_("Mistral AI on Hugging Face"),
    licence="Apache-2.0",
)

# Decision of 2026-11-13 (ADR 0008): the best of the measured models. Google's
# own quantisation (QAT Q4_0): 63 of 69 tasks, Ukrainian 27 of 27 and 20 of 20,
# does not repeat passwords. A mixture of experts: about 4B of its 26B
# parameters work for each token, so it needs much memory (~21 GB on the
# processor) but runs about as fast as Qwen3 4B: 16 tokens per second on the
# processor alone and 30-40 with a 12 GB graphics card. Offered from ~32 GB.
BEST_MODEL = ModelFile(
    name="Gemma 4 26B-A4B (QAT Q4_0)",
    filename="gemma-4-26B_q4_0-it.gguf",
    url=(
        "https://huggingface.co/google/gemma-4-26B-A4B-it-qat-q4_0-gguf/resolve/d1c082be9cf3c8a514acf63b8761f4b41935842e/"
        "gemma-4-26B_q4_0-it.gguf"
    ),
    sha256="3eca3b8f6d7baf218a7dd6bba5fb59a56ee25fe2d567b6f5f589b4f697eca51d",
    size=14_439_363_584,
    source=N_("Google on Hugging Face"),
    licence="Apache-2.0",
)

# Decision of 2026-12-02 (ADR 0008, addendum): the weights in the Vilna image
# (vilna-model-default, served by vilna-llm.service) are Qwen3 4B in Q4_0, which
# llama.cpp repacks for AVX2: on an i5-1340P it writes 13.0 instead of 12.0
# tokens a second on the processor, with the same 36 of 49 Gloxi tests. Qwen
# publishes no Q4_0, so the package quantises Qwen's own Q8_0 when it is built.
# Gloxi itself does not download this file; it is here so that CI checks it
# against Hugging Face and the SBOM lists where the weights in the image come from.
IMAGE_MODEL = ModelFile(
    name="Qwen3 4B (Q8_0, quantised to Q4_0 for the image)",
    filename="Qwen3-4B-Q8_0.gguf",
    url="https://huggingface.co/Qwen/Qwen3-4B-GGUF/resolve/bc640142c66e1fdd12af0bd68f40445458f3869b/Qwen3-4B-Q8_0.gguf",
    sha256="8c2f07f26af9747e41988551106f149b03eb9b5cb6df636027b6bf6278473300",
    size=4_280_404_704,
    source="Qwen (Alibaba Cloud) on Hugging Face",  # not shown to the person
    licence="Apache-2.0",
)

# ADR 0016: inline suggestions in code editors (Gloxi for other programs). A base
# model trained for filling in the middle, not a chat model. On an RTX 3060 (14.12)
# 8 of 8 cases in every run, 0.05-0.09 s each; the 0.5B missed one. Downloaded only
# when the person asks (gloxi apps code-model), and run only while [apps] is on.
CODE_MODEL = ModelFile(
    name="Qwen2.5-Coder 1.5B (Q8_0)",
    filename="qwen2.5-coder-1.5b-q8_0.gguf",
    url=(
        "https://huggingface.co/ggml-org/Qwen2.5-Coder-1.5B-Q8_0-GGUF/resolve/8be1b8a895a84beea772817caaa71eba6b6e0d07/"
        "qwen2.5-coder-1.5b-q8_0.gguf"
    ),
    sha256="29871c94d15727a6e243f79a37113d4ae625a6215b5e800bf41a23af2da32832",
    size=1_646_573_056,
    source=N_("ggml-org (llama.cpp) on Hugging Face"),
    licence="Apache-2.0",
)
# The code model's own server, beside the chat model's 8080.
CODE_URL = "http://127.0.0.1:8867/v1"

MODELS = (DEFAULT_MODEL, LARGE_MODEL, GPU_MODEL, BEST_MODEL)
# The model Gloxi starts when several are present: the best first.
START_ORDER = (BEST_MODEL, GPU_MODEL, LARGE_MODEL, DEFAULT_MODEL)

# "16 GB" computers report a little less (15.3 GiB on the test laptop), and the
# 8B model needs ~7 GB of its own: 14 GiB keeps 8 GB machines out of the test.
LARGE_MODEL_MIN_RAM = 14 * 1024**3


def total_ram(meminfo: Path = Path("/proc/meminfo")) -> int | None:
    """MemTotal in bytes, or None if it cannot be read."""
    try:
        for line in meminfo.read_text().splitlines():
            if line.startswith("MemTotal:"):
                return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        return None
    return None


# --cache-ram: llama-server keeps the prompts of finished requests in memory, up
# to 8192 MiB by default, which is all of an 8 GB computer: under a 5 GB limit it
# grew past 6.4 GiB and was killed (KLX, 20.12.2026, vilna-llm.service). A slot
# still reuses its own prompt without that cache, so the chat loses nothing.
SERVER_ARGS = (
    "--ctx-size",
    "4096",
    "--cache-ram",
    "0",
    "--jinja",
    # ADR 0008: no thinking; never --reasoning-budget 0 (breaks parsing in b12048).
    "--chat-template-kwargs",
    '{"enable_thinking":false}',
)
# Inline suggestions read the code around the cursor: a short context is enough and
# keeps the answer fast. No chat template: the editor sends the code itself.
# Its prompts are half as long at most, so a small cache still holds many files.
CODE_SERVER_ARGS = ("--ctx-size", "2048", "--cache-ram", "256")


class EngineError(Exception):
    """The engine cannot be prepared or started; the message is for the person."""


class DownloadCancelled(EngineError):
    pass


def model_name(path: Path | str | None) -> str:
    """The name shown to the person for a model file, or its file name."""
    if path is None:
        return _("the model")
    filename = Path(path).name
    return next((m.name for m in (*MODELS, CODE_MODEL) if m.filename == filename), filename)


def models_dir(env: dict[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    base = env.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "gloxi" / "models"


def server_binary() -> str | None:
    return shutil.which("llama-server")


def human_size(size: int) -> str:
    if size >= 1e9:
        # The decimal separator of the interface language ("2,5 ГБ").
        value = f"{size / 1e9:.1f}".replace(".", _(DECIMAL_POINT))
        return _("{value} GB").format(value=value)
    return _("{value} MB").format(value=f"{size / 1e6:.0f}")


# Translators: the decimal separator, e.g. "," in Ukrainian.
DECIMAL_POINT = N_(".")


# -- download ---------------------------------------------------------------------

Progress = Callable[[int, int], None]  # done, total


_SAFE_FILENAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$")


def _safe_filename(name: str) -> bool:
    return isinstance(name, str) and bool(_SAFE_FILENAME.match(name)) and ".." not in name


def _open_regular_nofollow(path: Path, flags: int, mode: str):
    """Open a regular file without following symlinks or blocking on a FIFO."""
    fd = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise EngineError(f"refusing non-regular download file: {path.name}")
    except BaseException:
        os.close(fd)
        raise
    return os.fdopen(fd, mode)


def download(
    model: ModelFile,
    dest_dir: Path,
    *,
    progress: Progress = lambda done, total: None,
    cancelled: Callable[[], bool] = lambda: False,
    client: httpx.Client | None = None,
) -> Path:
    """Fetch ``model`` into ``dest_dir``, resuming a partial file, and verify it."""
    if not _safe_filename(model.filename):
        raise EngineError(f"the model has an invalid filename: {model.filename!r}")
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise EngineError(f"the download folder could not be created: {exc}") from exc
    target = dest_dir / model.filename
    part = target.with_name(target.name + ".part")
    digest = hashlib.sha256()
    done = 0
    try:
        st = os.lstat(part)
    except FileNotFoundError:
        st = None
    except OSError as exc:
        raise EngineError(f"the partial download could not be inspected: {exc}") from exc
    if st is not None:
        if not stat.S_ISREG(st.st_mode):
            raise EngineError(f"refusing non-regular partial download file: {part.name}")
        try:
            with _open_regular_nofollow(part, os.O_RDONLY, "rb") as f:
                while block := f.read(CHUNK):
                    digest.update(block)
                    done += len(block)
            if done == model.size and digest.hexdigest() == model.sha256:
                part.replace(target)
                _stamp(target, model)
                return target
            if done >= model.size:
                part.unlink(missing_ok=True)
                digest, done = hashlib.sha256(), 0
        except OSError as exc:
            raise EngineError(f"the partial download could not be read: {exc}") from exc

    initial_scheme = urlsplit(model.url).scheme.lower()
    own = client is None
    client = client or httpx.Client(follow_redirects=True, timeout=httpx.Timeout(30.0))
    try:
        headers = {"Range": f"bytes={done}-"} if done else {}
        with client.stream("GET", model.url, headers=headers) as response:
            if initial_scheme == "https" and any(
                r.url.scheme.lower() != "https" for r in (*response.history, response)
            ):
                raise EngineError("the download refused an insecure redirect from https")
            if done and response.status_code == 200:
                # The server ignored the range: start again.
                digest, done = hashlib.sha256(), 0
                mode = "wb"
            elif response.status_code == 206:
                if not done:
                    raise EngineError("the download failed: unexpected HTTP 206")
                cr = response.headers.get("content-range")
                if cr is not None and not cr.startswith(f"bytes {done}-"):
                    raise EngineError(f"the download failed: mismatched Content-Range {cr!r}")
                mode = "ab"
            elif response.status_code == 200:
                mode = "wb"
            else:
                raise EngineError(f"the download failed: HTTP {response.status_code}")

            cl = response.headers.get("content-length")
            if cl is not None:
                try:
                    claimed = int(cl)
                except ValueError:
                    claimed = -1
                expected_remaining = model.size if mode == "wb" else model.size - done
                if claimed > expected_remaining:
                    raise EngineError("the downloaded file is larger than expected")

            flags = os.O_WRONLY | os.O_CREAT | (os.O_APPEND if mode == "ab" else os.O_TRUNC)
            with _open_regular_nofollow(part, flags, mode) as f:
                for block in response.iter_bytes(CHUNK):
                    if cancelled():
                        raise DownloadCancelled("the download was cancelled")
                    if done + len(block) > model.size:
                        part.unlink(missing_ok=True)
                        raise EngineError("the downloaded file is larger than expected")
                    f.write(block)
                    digest.update(block)
                    done += len(block)
                    progress(done, model.size)
    except httpx.HTTPError as exc:
        raise EngineError(f"the download failed: {exc}") from exc
    except OSError as exc:
        if exc.errno == errno.ENOSPC:
            part.unlink(missing_ok=True)
        raise EngineError(f"the download could not be saved: {exc}") from exc
    finally:
        if own:
            client.close()

    if done != model.size or digest.hexdigest() != model.sha256:
        part.unlink(missing_ok=True)
        raise EngineError("the downloaded file is damaged or not the expected one")
    try:
        part.replace(target)
    except OSError as exc:
        raise EngineError(f"the download could not be finalized: {exc}") from exc
    _stamp(target, model)
    return target


# A model's whole SHA-256 is checked on download, after an update of Gloxi and
# then once a week in the background (Denys, 30.11.2026); start-up looks only at
# the size and at the time the file last changed, which takes no time at all.
RECHECK_SECONDS = 7 * 24 * 3600
STAMP_SUFFIX = ".checked"


def _stamp_path(path: Path) -> Path:
    return path.with_name(path.name + STAMP_SUFFIX)


def _read_stamp(path: Path) -> dict | None:
    try:
        stamp = json.loads(_stamp_path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    return stamp if isinstance(stamp, dict) else None


def _stamp(path: Path, model: ModelFile, *, good: bool = True) -> None:
    """Record that ``path`` was checked whole: its hash, size and change time."""
    try:
        st = path.stat()
        data = {
            "sha256": model.sha256 if good else "",
            "size": st.st_size,
            "mtime_ns": st.st_mtime_ns,
            "checked": time.time(),
        }
        tmp = _stamp_path(path).with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        tmp.replace(_stamp_path(path))
    except OSError:
        pass  # without a stamp the next background check hashes the file again


def verified(model: ModelFile, dest_dir: Path) -> Path | None:
    """The model file if it is present with the right size and was not changed
    since its hash was checked. A file with no check yet (Gloxi was just
    updated) counts by its size until the background check has hashed it."""
    path = dest_dir / model.filename
    try:
        if not path.is_file():
            return None
        st = path.stat()
    except OSError:  # a folder without the right to look inside
        return None
    if st.st_size != model.size:
        return None
    stamp = _read_stamp(path)
    if stamp is None:
        return path
    if (
        stamp.get("sha256") == model.sha256
        and stamp.get("size") == st.st_size
        and stamp.get("mtime_ns") == st.st_mtime_ns
    ):
        return path
    return None  # changed after the check, or the check found another file


def recheck_due(model: ModelFile, dest_dir: Path, now: float | None = None) -> bool:
    """True when the model is there and its whole hash should be checked again."""
    path = dest_dir / model.filename
    try:
        if not path.is_file():
            return False
    except OSError:
        return False
    stamp = _read_stamp(path)
    if stamp is None:
        return True
    checked = stamp.get("checked")
    if not isinstance(checked, (int, float)):
        return True
    return (time.time() if now is None else now) - checked >= RECHECK_SECONDS


def recheck(model: ModelFile, dest_dir: Path) -> bool:
    """Hash the whole file; afterwards ``verified`` trusts it only if it matched."""
    path = dest_dir / model.filename
    digest = hashlib.sha256()
    try:
        with path.open("rb") as fh:
            while block := fh.read(CHUNK):
                digest.update(block)
    except OSError:
        return False
    good = digest.hexdigest() == model.sha256
    _stamp(path, model, good=good)
    return good


def recheck_models(dest_dir: Path, models: tuple[ModelFile, ...] | None = None) -> None:
    """The background check: every model that is due is hashed again."""
    for model in (*MODELS, CODE_MODEL) if models is None else models:
        if recheck_due(model, dest_dir):
            recheck(model, dest_dir)


# -- server -----------------------------------------------------------------------


def _socket_answers(path: str) -> bool:
    """True if a server still listens on the Unix socket ``path``.

    Only a refused connection means the socket is stale; any other error
    (no permission, a timeout) counts as live, so the file is kept.
    """
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
        probe.settimeout(1.0)
        try:
            probe.connect(path)
        except (ConnectionRefusedError, FileNotFoundError):
            return False
        except OSError:
            return True
    return True


def _names_unix_scheme(url: str) -> bool:
    """Whether the URL parser would read the scheme of the address as unix.

    urlsplit ignores leading control characters and spaces, every tab, CR and LF,
    and the case of the scheme.
    """
    normalized = url.lstrip("".join(chr(code) for code in range(33)))
    for char in ("\t", "\r", "\n"):
        normalized = normalized.replace(char, "")
    return normalized[: len(localkey.UNIX)].lower() == localkey.UNIX


def _host_port(url: str) -> tuple[str, int]:
    parts = urlsplit(url)
    default = 443 if parts.scheme == "https" else 80
    # Port 0 stays 0 (the server says it cannot listen there), never quietly 80.
    return parts.hostname or "127.0.0.1", default if parts.port is None else parts.port


def is_local_url(url: str) -> bool:
    return localkey.is_local_url(url)


def listening(url: str, client: httpx.Client | None = None, timeout: float = 2.0) -> bool:
    """True if an OpenAI-compatible server answers at ``url`` (…/v1)."""
    url, socket = localkey.connection(url)
    base = url.rstrip("/").removesuffix("/v1")
    try:
        if client is not None:
            return client.get(f"{base}/health", timeout=timeout).status_code == 200
        if socket is not None:
            with httpx.Client(transport=httpx.HTTPTransport(uds=socket)) as own:
                return own.get(f"{base}/health", timeout=timeout).status_code == 200
        return httpx.get(f"{base}/health", timeout=timeout).status_code == 200
    except (httpx.HTTPError, OSError):
        return False


class Engine:
    """A ``llama-server`` child process on this computer, stopped with Gloxi."""

    def __init__(
        self, binary: str, model_path: Path, url: str, *, args: tuple[str, ...] = SERVER_ARGS
    ) -> None:
        self.socket = localkey.socket_path(url)
        if self.socket is None and (url.startswith(localkey.UNIX) or _names_unix_scheme(url)):
            # Never turn a unix: address into a TCP port.
            raise EngineError("the model socket address cannot be used")
        if self.socket is not None:
            listen = ["--host", self.socket]
        else:
            host, port = _host_port(url)
            if host not in ("127.0.0.1", "localhost"):
                raise EngineError("Gloxi starts the model only on 127.0.0.1")
            listen = ["--host", "127.0.0.1", "--port", str(port)]
        self.argv = [binary, "--model", str(model_path), *listen, *args]
        self.url = url
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()

    def start(self, timeout: float = 180.0) -> None:
        # The key goes in a file, not on the command line, where other
        # processes could read it; the file is gone once the server runs.
        with localkey.key_file() as key_path:
            self._start(key_path, timeout)

    def _start(self, key_path: Path, timeout: float) -> None:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return
            # Run from the server's own folder: llama.cpp also loads backends
            # from the working directory, which must not be the person's.
            # GLOXI_ENGINE_LOG=<file>: keep the server's messages there, to find
            # out why a first question waits (a VM check). Off by default.
            if self.socket is not None and _socket_answers(self.socket):
                # Another server listens there: do not start a second one that
                # this Engine would later stop and whose socket it would remove.
                raise EngineError("another server already listens on the model socket")
            self._remove_socket()  # left by a server that was killed
            log_path = os.environ.get("GLOXI_ENGINE_LOG")
            log = open(log_path, "ab") if log_path else subprocess.DEVNULL  # noqa: SIM115
            try:
                self._proc = subprocess.Popen(
                    [*self.argv, "--api-key-file", str(key_path)],
                    cwd=Path(self.argv[0]).resolve().parent,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=log,
                    start_new_session=True,
                    # The socket the server makes is for this person only.
                    umask=0o077,
                )
            finally:
                if log_path:
                    log.close()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self._proc.poll() is not None:
                code = self._proc.returncode
                raise EngineError(f"the model stopped while starting (exit {code})")
            if listening(self.url, timeout=1.0):
                return
            time.sleep(0.5)
        self.stop()
        raise EngineError("the model did not start in time")

    def stop(self) -> None:
        with self._lock:
            proc, self._proc = self._proc, None
        if proc is None:
            return
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        self._remove_socket()

    def _remove_socket(self) -> None:
        """llama-server cannot listen where a socket file already is."""
        if self.socket is None:
            return
        try:
            if stat.S_ISSOCK(os.lstat(self.socket).st_mode) and not _socket_answers(self.socket):
                os.unlink(self.socket)
        except OSError:
            pass  # no such file, or the server will say it cannot listen


# -- what to do at start-up ---------------------------------------------------------


@dataclass(frozen=True)
class Plan:
    """What start-up needs: ``ready`` (a server answers), ``start`` (model present),
    ``download`` (ask the person first) or ``none`` (no engine here)."""

    action: str
    model: ModelFile = DEFAULT_MODEL
    model_path: Path | None = None
    binary: str | None = None
    folder: Path | None = None


def plan(
    url: str,
    *,
    start_server: bool = True,
    env: dict[str, str] | None = None,
) -> Plan:
    """What start-up needs. The best model the person downloaded is used;
    otherwise Qwen3 4B, which is the first model offered everywhere."""
    if listening(url):
        return Plan("ready")
    binary = server_binary()
    if not start_server or binary is None or not is_local_url(url):
        return Plan("none")
    folder = models_dir(env)
    for model in START_ORDER:
        path = verified(model, folder)
        if path is not None:
            return Plan("start", model=model, model_path=path, binary=binary, folder=folder)
    return Plan("download", model=DEFAULT_MODEL, binary=binary, folder=folder)
