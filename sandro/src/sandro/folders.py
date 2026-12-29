# SPDX-License-Identifier: GPL-3.0-or-later
"""Folders the person let Gloxi work in later, on request (``sandro.allow_folder``).

``allowed_roots`` in the config is what the person wrote by hand. A folder Gloxi
asked for, for example Downloads while tidying it, goes here once the person said
yes in Sandro's own window: ``folders.json`` in the state folder, which the
model cannot write and Sandro reads on every start. Sandro refuses to ask about
a folder that would let Gloxi reach secrets or the whole home (``vet_folder``).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import threading
from collections.abc import Iterable
from pathlib import Path

MAX_FOLDERS = 64
MAX_BYTES = 256 * 1024
MAX_PATH = 4096

# Outside the home, system folders are never offered. The documents portal
# (/run/user/<uid>/doc) is how a sandboxed Gloxi sees a folder the person
# picked, so only that part of /run is allowed.
SYSTEM_DIRS = ("/etc", "/proc", "/sys", "/dev", "/boot", "/usr", "/bin", "/sbin", "/lib", "/var")


def _portal_folder(real: Path) -> bool:
    """A folder inside the documents portal's mount, as a sandbox sees it.

    In a Flatpak ``/run/user/<uid>/doc`` is a link to ``/run/flatpak/doc``, so the
    resolved path of a folder the person picked starts with the latter.
    """
    parts = real.parts
    if real.is_relative_to("/run/flatpak/doc"):
        return len(parts) > 5  # /run/flatpak/doc/<id>/<folder>
    return real.is_relative_to("/run/user") and len(parts) > 6 and parts[4] == "doc"


_PORTAL_PATH = re.compile(r"^/run/(?:flatpak|user/\d+)/doc/([0-9A-Za-z_-]+)(/[^\0]+)?$")


def portal_host_path(path: str, uid: int | None = None) -> str | None:
    """The host's path of a portal folder given as a sandbox saw it, or None.

    A sandbox sees ``/run/flatpak/doc/<id>/<folder>``; the host, where Sandro runs,
    sees the same document at ``/run/user/<uid>/doc/<id>/<folder>``.
    """
    m = _PORTAL_PATH.match(path)
    if m is None or ".." in path.split("/"):
        return None
    return f"/run/user/{os.getuid() if uid is None else uid}/doc/{m.group(1)}{m.group(2) or ''}"


def release_portal(path: str) -> bool:
    """Take the documents portal's access back (``flatpak document-unexport``).

    A sandboxed app cannot do this for itself, so Sandro does it on the host.
    Best effort: False when the path is not a portal folder or the command fails.
    """
    host = portal_host_path(path)
    if host is None:
        return False
    try:
        done = subprocess.run(  # noqa: S603 - fixed argument list, no shell
            ["flatpak", "document-unexport", host],  # noqa: S607
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


class FolderRefused(ValueError):
    """The folder cannot be offered to the person; the message says why (English, short)."""


def vet_folder(raw: object, *, home: Path, protected: Iterable[Path] = ()) -> Path:
    """The folder to ask the person about, or ``FolderRefused``.

    Refused: a path that is not absolute or has ``..``; a file or a missing folder;
    ``/``, the home or a folder that contains it; anything hidden inside the home
    (``~/.ssh``, ``~/.config``…); system folders; Sandro's own folders.
    A symbolic link is judged by where it leads.
    """
    if not isinstance(raw, str) or not raw or len(raw) > MAX_PATH or "\0" in raw:
        raise FolderRefused("the folder must be a path")
    given = Path(raw)
    if not given.is_absolute() or ".." in given.parts:
        raise FolderRefused("the folder must be an absolute path without '..'")
    try:
        real = given.resolve(strict=True)
    except (OSError, RuntimeError):
        raise FolderRefused("there is no such folder") from None
    if not real.is_dir():
        raise FolderRefused("this is not a folder")
    real_home = home.resolve()
    for candidate in (given, real):
        if candidate == Path(candidate.anchor) or real_home.is_relative_to(candidate):
            raise FolderRefused("this folder contains the whole home")
    if real.is_relative_to(real_home):
        inside = real.relative_to(real_home).parts
        if any(part.startswith(".") for part in inside):
            raise FolderRefused("hidden folders of the home hold settings and keys")
    else:
        if real.is_relative_to("/run") and not _portal_folder(real):
            raise FolderRefused("system folders are not for Gloxi")
        if any(real.is_relative_to(d) for d in SYSTEM_DIRS) or real == Path("/root"):
            raise FolderRefused("system folders are not for Gloxi")
    for p in protected:
        try:
            guard = p.resolve()
        except (OSError, RuntimeError):
            continue
        if real.is_relative_to(guard) or guard.is_relative_to(real):
            raise FolderRefused("Sandro's own folders are not for Gloxi")
    # Where it leads: a link given here could be turned to a hidden folder
    # after the person's "yes".
    return real


class FolderStore:
    """``folders.json`` in the state folder: ``{"folders": [path, ...]}``."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        self.load_error: str | None = None

    def folders(self) -> tuple[Path, ...]:
        """Re-read on every call, so a change by another process shows at once."""
        with self._lock:
            return tuple(Path(f) for f in self._read())

    def _read(self) -> list[str]:
        try:
            if self.path.stat().st_size > MAX_BYTES:
                raise ValueError("too big")
            data = json.loads(self.path.read_text(encoding="utf-8"))
            items = data.get("folders") if isinstance(data, dict) else None
            if not isinstance(items, list):
                raise ValueError("'folders' must be a list")
            self.load_error = None
            return [f for f in items[:MAX_FOLDERS] if isinstance(f, str) and f.startswith("/")]
        except FileNotFoundError:
            return []
        except (OSError, ValueError) as e:
            # A broken file allows nothing.
            self.load_error = f"{self.path}: {e}"
            return []

    def add(self, folder: Path) -> None:
        with self._lock:
            items = self._read()
            if str(folder) not in items:
                if len(items) >= MAX_FOLDERS:
                    raise ValueError("too many folders")
                items.append(str(folder))
            self._write(items)

    def remove(self, folder: Path) -> bool:
        with self._lock:
            items = self._read()
            if str(folder) not in items:
                return False
            self._write([f for f in items if f != str(folder)])
            return True

    def _write(self, items: list[str]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".folders.")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"folders": items}, f, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
