# SPDX-License-Identifier: GPL-3.0-or-later
"""Local crash reports (ADR 0018, Gloxi 0.1).

When Gloxi stops on an unhandled error, it writes a short report to
``$XDG_STATE_HOME/gloxi/crashes/``. Nothing is sent anywhere: ``/feedback``
offers to add the latest one to the feedback form, where the person sees it.
The same error is also handed to ``vilna-reportd`` when it runs (type and our
own frames only); that service sends it only after the person's answer.

What a report holds: the Gloxi version, the type of the error and the
traceback lines from our own packages only (``gloxi``, ``sandro``,
``privacy_gateway``), as ``package/file.py:line in function``. Never the
error message (it may quote what the person wrote), local variables, other
packages' frames or full paths.
"""

from __future__ import annotations

import json
import os
import socket
import stat
import sys
import threading
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType

from gloxi import __version__

OUR_PACKAGES = ("gloxi", "sandro", "privacy_gateway")
MAX_REPORTS = 10
MAX_FRAMES = 30
# /feedback offers a report this recent.
RECENT = 7 * 86400


def reportd_socket() -> str:
    return os.environ.get("VILNA_REPORTD_SOCKET") or "/run/vilna-reportd/control"


def reportd_request(exc_type: type[BaseException], tb: TracebackType | None) -> dict[str, object]:
    """What ``vilna-reportd`` is told: type name and our own frames, no message."""
    frames = []
    for frame in traceback.extract_tb(tb):
        where = _our_frame(frame.filename)
        if where:
            frames.append({"file": where, "line": frame.lineno, "function": frame.name})
    return {
        "op": "exception",
        "report": {
            "program": {"name": "gloxi", "version": __version__, "packaging": "other"},
            "exception": exc_type.__name__,
            "frames": frames[-MAX_FRAMES:][::-1],
        },
    }


def hand_over(
    exc_type: type[BaseException], tb: TracebackType | None, path: str | None = None
) -> bool:
    """Tell ``vilna-reportd`` about the error, if it runs here (ADR 0018).

    The service decides what happens next: it sends the report only when the
    person answered "automatically", asks otherwise, and drops it on "never".
    Best effort and quick: no service (a Flatpak, a developer's machine) is no
    error. True if the service took it.
    """
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(1.0)
            sock.connect(path or reportd_socket())
            line = json.dumps(reportd_request(exc_type, tb)) + "\n"
            sock.sendall(line.encode("utf-8"))
            answer = sock.makefile("rb").readline(65536)
        return "error" not in json.loads(answer)
    except (OSError, ValueError):
        return False


def crash_dir() -> Path:
    value = os.environ.get("XDG_STATE_HOME")
    base = Path(value) if value and os.path.isabs(value) else Path.home() / ".local/state"
    return base / "gloxi" / "crashes"


def _our_frame(filename: str) -> str | None:
    """``gloxi/chat.py`` for a file inside one of our packages, else None."""
    parts = Path(filename).parts
    for i in range(len(parts) - 1, -1, -1):
        if parts[i] in OUR_PACKAGES:
            return "/".join(parts[i:])
    return None


def report_text(
    exc_type: type[BaseException], tb: TracebackType | None, *, when: float | None = None
) -> str:
    """The report: facts only, in English, as in a bug report."""
    stamp = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(when or time.time()))
    lines = [f"Gloxi {__version__} crashed at {stamp}", f"Error: {exc_type.__name__}"]
    frames = []
    for frame in traceback.extract_tb(tb):
        where = _our_frame(frame.filename)
        if where:
            frames.append(f"  {where}:{frame.lineno} in {frame.name}")
    lines += frames[-MAX_FRAMES:] or ["  (no frames in Gloxi's own code)"]
    return "\n".join(lines) + "\n"


def save(text: str, folder: Path | None = None, *, when: float | None = None) -> Path | None:
    """Write one report, keeping the newest ``MAX_REPORTS``. None if it cannot."""
    folder = folder or crash_dir()
    try:
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = folder / time.strftime("crash-%Y%m%d-%H%M%S.txt", time.gmtime(when or time.time()))
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW | os.O_CLOEXEC
        with os.fdopen(os.open(path, flags, 0o600), "w", encoding="utf-8") as fh:
            fh.write(text)
        for old in sorted(folder.glob("crash-*.txt"))[:-MAX_REPORTS]:
            old.unlink(missing_ok=True)
    except OSError:
        return None
    return path


@dataclass(frozen=True)
class Crash:
    path: Path
    time: float
    text: str


def latest(folder: Path | None = None, *, now: float | None = None) -> Crash | None:
    """The newest report from the last ``RECENT`` seconds, if any."""
    folder = folder or crash_dir()
    now = time.time() if now is None else now
    try:
        reports = sorted(folder.glob("crash-*.txt"))
        if not reports:
            return None
        path = reports[-1]
        # Only a file Gloxi wrote: never a link to another file.
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        with os.fdopen(fd, "rb") as fh:
            st = os.fstat(fh.fileno())
            if not stat.S_ISREG(st.st_mode) or now - st.st_mtime > RECENT:
                return None
            text = fh.read(16000).decode("utf-8", "replace")[:4000]
        return Crash(path, st.st_mtime, text)
    except OSError:
        return None


def install(folder: Path | None = None) -> None:
    """Write a report for any unhandled error (any thread), then let Python print it as usual."""
    previous: Callable = sys.excepthook

    def hook(exc_type, exc, tb) -> None:
        if not issubclass(exc_type, (KeyboardInterrupt, SystemExit)):
            save(report_text(exc_type, tb), folder)
            hand_over(exc_type, tb)
        previous(exc_type, exc, tb)

    sys.excepthook = hook
    previous_thread = threading.excepthook

    def thread_hook(args: threading.ExceptHookArgs) -> None:
        if not issubclass(args.exc_type, (KeyboardInterrupt, SystemExit)):
            save(report_text(args.exc_type, args.exc_traceback), folder)
            hand_over(args.exc_type, args.exc_traceback)
        previous_thread(args)

    threading.excepthook = thread_hook
