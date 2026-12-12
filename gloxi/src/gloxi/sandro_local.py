# SPDX-License-Identifier: GPL-3.0-or-later
"""Sandro-lite inside the Gloxi Flatpak (decision of 2.11.2026).

On an ordinary Linux there is no system Sandro, so the Flatpak carries
Sandro-lite and the files tool, and Gloxi starts Sandro as a separate process
in the same sandbox. The socket stays private to the sandbox.

The sandbox sees no files of its own accord. The person chooses the folders
Gloxi may work in with the system folder chooser (the document portal); only
those folders become visible, and they are Sandro's ``allowed_roots``.

This is weaker than Vilna, where Sandro is a system service apart from the
user's session: here Gloxi and Sandro share one sandbox. The app description
says so.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import socket
import subprocess
import sys
import time
import tomllib
from pathlib import Path


class SandroStartError(Exception):
    pass


def in_flatpak(env: dict[str, str] | None = None) -> bool:
    env = os.environ if env is None else env
    return bool(env.get("FLATPAK_ID")) or Path("/.flatpak-info").exists()


def config_file(env: dict[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    base = env.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    folder = Path(base) / "sandro"
    old = Path(base) / "herkos"  # Sandro's old name, until December 2026
    if not folder.exists() and old.is_dir() and not old.is_symlink():
        with contextlib.suppress(OSError):
            old.rename(folder)  # keep the folders the person chose
    return folder / "config.toml"


def socket_file(env: dict[str, str] | None = None) -> Path | None:
    env = os.environ if env is None else env
    runtime = env.get("XDG_RUNTIME_DIR")
    return Path(runtime) / "vilna" / "sandro.sock" if runtime else None


# -- allowed folders ----------------------------------------------------------------


def _load(path: Path) -> dict:
    """The config; a broken one counts as empty and is written anew on change."""
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, tomllib.TOMLDecodeError, UnicodeDecodeError):
        return {}


def _toml_value(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return repr(value)
    if isinstance(value, str):
        # json's escapes are TOML's for a basic string: a line break or another
        # control character in a folder name cannot start a new key.
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list | tuple):
        return "[" + ", ".join(_toml_value(v) for v in value) + "]"
    raise TypeError(f"cannot write {value!r} to the Sandro config")


def _save(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# Written by Gloxi: folders you chose for Gloxi, and Sandro settings.",
        *(f"{key} = {_toml_value(value)}" for key, value in data.items()),
    ]
    tmp = path.with_name(path.name + ".tmp")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    tmp.replace(path)


def granted_file(env: dict[str, str] | None = None) -> Path:
    """``folders.json``: folders the person let Gloxi use when it asked (``sandro.allow_folder``).

    Sandro writes it after a "yes" in its own window; Gloxi only reads it and,
    when the person stops sharing a folder, takes it out.
    """
    env = os.environ if env is None else env
    base = env.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "sandro" / "folders.json"


def granted_folders(path: Path | None = None) -> list[Path]:
    try:
        data = json.loads((path or granted_file()).read_text(encoding="utf-8"))
        items = data.get("folders") if isinstance(data, dict) else None
    except (OSError, ValueError):
        return []
    return [Path(f) for f in items if isinstance(f, str) and f.startswith("/")] if items else []


def _forget_granted(folder: Path, path: Path | None = None) -> None:
    path = path or granted_file()
    kept = [f for f in granted_folders(path) if f != folder]
    if len(kept) == len(granted_folders(path)):
        return
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps({"folders": [str(f) for f in kept]}), encoding="utf-8")
    tmp.replace(path)


def allowed_folders(path: Path | None = None, granted: Path | None = None) -> list[Path]:
    """The folders the person chose, and those they allowed when Gloxi asked.

    None until they choose (not Sandro's default).
    """
    data = _load(path or config_file())
    chosen = [Path(p) for p in data.get("allowed_roots", [])]
    return chosen + [f for f in granted_folders(granted) if f not in chosen]


def ensure_config(path: Path | None = None) -> None:
    """In the sandbox, start with no folders rather than Sandro's ``~/Documents``."""
    path = path or config_file()
    if not path.exists():
        _save(path, {"allowed_roots": []})


def set_allowed_folders(folders: list[Path], path: Path | None = None) -> None:
    path = path or config_file()
    data = _load(path)
    unique: list[str] = []
    for folder in folders:
        text = str(folder)
        if text not in unique:
            unique.append(text)
    data["allowed_roots"] = unique
    _save(path, data)


def add_folder(folder: Path, path: Path | None = None) -> list[Path]:
    data = _load(path or config_file())
    chosen = [Path(p) for p in data.get("allowed_roots", [])]
    if folder not in chosen:
        chosen.append(folder)
    set_allowed_folders(chosen, path)
    return allowed_folders(path)


def remove_folder(
    folder: Path, path: Path | None = None, granted: Path | None = None
) -> list[Path]:
    _forget_granted(folder, granted)
    data = _load(path or config_file())
    chosen = [Path(p) for p in data.get("allowed_roots", []) if Path(p) != folder]
    set_allowed_folders(chosen, path)
    return allowed_folders(path, granted)


def dropped_files(path: Path | None = None) -> list[Path]:
    """Files the person dropped on Gloxi in this conversation (Sandro ``read_files``)."""
    data = _load(path or config_file())
    return [Path(p) for p in data.get("read_files", [])]


def set_dropped_files(files: list[Path], path: Path | None = None) -> list[Path]:
    """Sandro lets Gloxi only read these files, nothing beside them (roadmap 1.2,
    R-3). Gloxi empties the list when a new conversation starts."""
    path = path or config_file()
    data = _load(path)
    unique: list[str] = []
    for f in files:
        if str(f) not in unique:
            unique.append(str(f))
    if unique:
        data["read_files"] = unique
    else:
        data.pop("read_files", None)
    _save(path, data)
    return [Path(f) for f in unique]


# -- the process --------------------------------------------------------------------


def alive(sock: Path) -> bool:
    """True if something accepts connections on the socket."""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(1.0)
            s.connect(str(sock))
        return True
    except OSError:
        return False


class LocalSandro:
    """``sandro serve`` as a child of Gloxi, restarted when the folders change."""

    def __init__(
        self,
        command: list[str] | None = None,
        env: dict[str, str] | None = None,
        confirm_fd: int | None = None,
    ):
        self.command = command or [sys.executable, "-m", "sandro", "serve", "--confirm", "auto"]
        self.env = env
        # Gloxi's terminal, for asking when there is no desktop: Sandro runs in
        # its own session (Ctrl+C in the chat must not stop it), so it has no
        # controlling terminal of its own.
        self.confirm_fd = confirm_fd
        self._proc: subprocess.Popen | None = None

    @property
    def socket(self) -> Path | None:
        return socket_file(self.env if self.env is not None else None)

    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def start(self, timeout: float = 15.0) -> None:
        if self.running():
            return
        sock = self.socket
        if sock is None:
            raise SandroStartError("XDG_RUNTIME_DIR is not set")
        if alive(sock):
            return  # another Gloxi in this sandbox already started it
        sock.unlink(missing_ok=True)  # a stale socket from a crash
        command, fds = list(self.command), ()
        if self.confirm_fd is not None and os.isatty(self.confirm_fd):
            # A copy above 2: the terminal is often Gloxi's stdin (fd 0), and
            # the child's fd 0 is /dev/null.
            fd = fcntl.fcntl(self.confirm_fd, fcntl.F_DUPFD_CLOEXEC, 3)
            command += ["--confirm-fd", str(fd)]
            fds = (fd,)
        try:
            self._proc = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=self.env,
                pass_fds=fds,
                start_new_session=True,
            )
        finally:
            for fd in fds:
                os.close(fd)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self._proc.poll() is not None:
                code = self._proc.returncode
                raise SandroStartError(f"Sandro stopped while starting (exit {code})")
            if alive(sock):
                return
            time.sleep(0.1)
        self.stop()
        raise SandroStartError("Sandro did not start in time")

    def stop(self) -> None:
        proc, self._proc = self._proc, None
        if proc is None or proc.poll() is not None:
            return
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()

    def restart(self) -> None:
        self.stop()
        self.start()


def start_if_needed(tools_enabled: bool, confirm_fd: int | None = None) -> LocalSandro | None:
    """In the Flatpak, start the bundled Sandro unless one already listens.

    ``confirm_fd`` is the terminal Sandro may ask on (the chat in a terminal).
    """
    if not tools_enabled or not in_flatpak():
        return None
    sock = socket_file()
    if sock is None:
        return None
    ensure_config()
    # Dropped files belong to one conversation, never to the next start.
    if dropped_files():
        set_dropped_files([])
    sandro = LocalSandro(confirm_fd=confirm_fd)
    try:
        sandro.start()
    except SandroStartError as exc:
        print(f"gloxi: {exc}", file=sys.stderr)
        return None
    return sandro
