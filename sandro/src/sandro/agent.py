# SPDX-License-Identifier: GPL-3.0-or-later
"""Session agent: shows the questions of the system Sandro on the person's screen.

The system ``sandrod`` (ADR 0013, step 6) runs as its own user and cannot
reach anybody's screen, so each person's session runs ``sandro-agent``. It
connects to ``/run/sandro/sandro.sock`` as the person, registers, and for
each ``sandro.agent.ask`` request opens the same window as Sandro-lite
(``sandro.dialog``: the question as JSON on stdin, the answer on stdout).
``sandro.agent.cancel`` closes the window: the time to answer is over.
``sandro.agent.notice`` is a notification on the screen with no answer: an
outside agent asked while agent access is off.
While a window is open, the agent tells ``sandrod`` when the screen locks or
blanks and when it is back (``sandro.agent.away``): time on a locked screen
does not count towards the time to answer (Build15.6).

The agent decides nothing. ``sandrod`` checks the answer against the choices
it offered, and anything else, or no answer, is a "no".
"""

from __future__ import annotations

import argparse
import contextlib
import html
import json
import os
import re
import socket
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from sandro import PROTOCOL_VERSION
from sandro.i18n import _

SYSTEM_SOCKET = "/run/sandro/sandro.sock"
# sandrod gives up long before this (confirm_timeout is at most an hour).
MAX_WAIT = 3600.0
MAX_LINE = 1024 * 1024
# sandrod closed the connection without a word: this account is not a person
# in /etc/sandro/system.toml (the login screen, GNOME Initial Setup, an
# account made after installation). sandro-agent.service does not restart on
# this status, so the agent does not knock every few seconds all session.
NOT_SERVED = 77
# How often the screen is checked while a question waits.
AWAY_POLL = 2.0
SCREENSAVER = [
    "gdbus", "call", "--session",
    "--dest", "org.gnome.ScreenSaver",
    "--object-path", "/org/gnome/ScreenSaver",
    "--method", "org.gnome.ScreenSaver.GetActive",
]  # fmt: skip


def screen_locked() -> bool | None:
    """True while GNOME's screen shield is up (locked or blank); None: cannot tell."""
    try:
        out = subprocess.run(SCREENSAVER, capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode != 0:
        return None
    return "true" in out.stdout


NOTIFY = [
    "gdbus", "call", "--session",
    "--dest", "org.freedesktop.Notifications",
    "--object-path", "/org/freedesktop/Notifications",
    "--method", "org.freedesktop.Notifications.Notify",
]  # fmt: skip


NOTICE_END = " You can turn agent access on in Permissions."
NOTICE_PROGRAM = "«{program}» asked to connect and got nothing." + NOTICE_END
NOTICE_SOMEONE = "A program asked to connect and got nothing." + NOTICE_END
NOTICE_LATE_TITLE = "Nothing was allowed"
NOTICE_LATE = (
    "«{program}» asked to connect, and the question closed without an answer. "
    "Connect it again from that program to be asked once more."
)
NOTICE_UNKNOWN = (
    "A program asked to connect and got nothing: Sandro could not tell which program "
    "it was. Its agent was told how to connect."
)
NOTICE_MESSAGES = (
    NOTICE_PROGRAM,
    NOTICE_SOMEONE,
    NOTICE_LATE_TITLE,
    NOTICE_LATE,
    NOTICE_UNKNOWN,
)


def notice_text(params: dict[str, Any]) -> tuple[str, str] | None:
    """Title and text of a ``sandro.agent.notice``; None for one we do not know."""
    program = " ".join(str(params.get("program") or "").split())[:80]
    if params.get("kind") == "agent_pairing_unanswered" and program:
        return _(NOTICE_LATE_TITLE), _(NOTICE_LATE).format(program=program)
    if params.get("kind") == "agent_unidentified":
        return _(NOTICE_LATE_TITLE), _(NOTICE_UNKNOWN)
    if params.get("kind") != "agent_access_off":
        return None
    body = _(NOTICE_PROGRAM if program else NOTICE_SOMEONE)
    return _("Agent access is off"), body.format(program=program)


def show_notice(title: str, body: str, popen=subprocess.Popen) -> None:
    """A desktop notification. The body may be read as markup, so it is escaped;
    each string goes to gdbus as a quoted GVariant string."""
    words = (title, html.escape(body, quote=False))
    title, body = (json.dumps(w, ensure_ascii=False) for w in words)
    args = ['"Sandro"', "0", '"sandro-symbolic"', title, body, "[]", "{}", "10000"]
    with contextlib.suppress(OSError):
        proc = popen(
            [*NOTIFY, *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        threading.Thread(target=proc.wait, daemon=True).start()


def look(path: object) -> dict[str, Any] | None:
    """Where ``path`` leads and whether that is a folder; None if nothing is there.

    For ``sandro.allow_folder``: sandrod cannot see the home. Sandro decides
    what may be allowed; this only says what is on the disk.
    """
    if not isinstance(path, str) or not os.path.isabs(path):
        return None
    try:
        real = os.path.realpath(path, strict=True)
        real.encode("utf-8")
    except (OSError, ValueError):
        return None
    return {"real": real, "folder": os.path.isdir(real)}


def user_dir(name: str, home: Path | None = None) -> str | None:
    """The person's ``XDG_<name>_DIR`` as their user-dirs have it, or None.

    For ``sandro.download_dir`` and ``sandro.documents_dir``: the folders are
    called in the person's language («Завантаження», «Документи»), and neither
    sandrod nor Gloxi can read the home.
    """
    home = home or Path.home()
    config = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    try:
        text = (config / "user-dirs.dirs").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    m = re.search(rf'^XDG_{name}_DIR="([^"\n]+)"', text, re.M)
    if not m:
        return None
    path = os.path.normpath(m.group(1).replace("$HOME", str(home)))
    # The home itself means "no such folder" (xdg-user-dirs).
    return path if os.path.isabs(path) and path != str(home) else None


USER_DIRS = {
    "sandro.agent.download_dir": "DOWNLOAD",
    "sandro.agent.documents_dir": "DOCUMENTS",
}


class NotServed(ConnectionError):
    """sandrod answers nobody on this account."""


def default_window() -> list[str]:
    return [sys.executable, "-m", "sandro.dialog"]


class Agent:
    def __init__(
        self,
        sock: socket.socket,
        window: list[str],
        locked: Callable[[], bool | None] = screen_locked,
        poll: float = AWAY_POLL,
    ) -> None:
        self.sock = sock
        self.locked = locked
        self.poll = poll
        self.away = False
        self.stop = threading.Event()
        self.file = sock.makefile("rb")
        self.window = window
        self.write_lock = threading.Lock()
        self.windows: dict[str, subprocess.Popen[bytes]] = {}
        self.windows_lock = threading.Lock()
        self.next_id = 0

    def send(self, msg: dict[str, Any]) -> None:
        line = json.dumps(msg, ensure_ascii=False).encode() + b"\n"
        with self.write_lock:
            self.sock.sendall(line)

    def read(self) -> dict[str, Any] | None:
        line = self.file.readline(MAX_LINE + 1)
        if not line:
            return None
        msg = json.loads(line)
        return msg if isinstance(msg, dict) else {}

    def call(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        """A request of ours, before any question can arrive."""
        self.next_id += 1
        try:
            # sandrod may close the connection of an unknown uid before our
            # first line arrives: then writing fails, not reading.
            self.send({"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params})
            reply = self.read()
        except (BrokenPipeError, ConnectionResetError) as e:
            raise NotServed("Sandro closed the connection without an answer") from e
        if reply is None:
            raise NotServed("Sandro closed the connection without an answer")
        if "error" in reply:
            raise ConnectionError(f"{method}: {reply['error'].get('message')}")
        return reply.get("result") or {}

    def register(self) -> None:
        self.call("sandro.hello", {"protocol": PROTOCOL_VERSION, "client": "sandro-agent"})
        self.call("sandro.agent.register", {})

    def ask(self, ask_id: str, question: dict[str, Any]) -> None:
        answer = "failed"  # no window, no answer of the person's: denied_error
        try:
            proc = subprocess.Popen(
                self.window,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            proc = None
        if proc is not None:
            with self.windows_lock:
                self.windows[ask_id] = proc
            try:
                out, _ = proc.communicate(json.dumps(question).encode(), timeout=MAX_WAIT)
                lines = out.decode(errors="replace").strip().splitlines()
                answer = lines[-1].strip() if lines else "failed"
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            finally:
                with self.windows_lock:
                    self.windows.pop(ask_id, None)
        with contextlib.suppress(OSError):
            self.send({"jsonrpc": "2.0", "id": ask_id, "result": {"answer": answer}})

    def cancel(self, ask_id: str) -> None:
        with self.windows_lock:
            proc = self.windows.get(ask_id)
        if proc is not None:
            proc.kill()

    def watch(self) -> None:
        """Tell sandrod when the screen locks or comes back, while a window is open."""
        while not self.stop.wait(self.poll):
            with self.windows_lock:
                waiting = bool(self.windows)
            away = bool(waiting and self.locked())
            if away != self.away:
                self.away = away
                msg = {"jsonrpc": "2.0", "method": "sandro.agent.away", "params": {"away": away}}
                try:
                    self.send(msg)
                except OSError:
                    return

    def serve(self) -> None:
        threading.Thread(target=self.watch, daemon=True).start()
        try:
            self._serve()
        finally:
            self.stop.set()

    def _serve(self) -> None:
        while (msg := self.read()) is not None:
            method = msg.get("method")
            params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
            if method == "sandro.agent.ask" and isinstance(msg.get("id"), str):
                threading.Thread(target=self.ask, args=(msg["id"], params), daemon=True).start()
            elif method == "sandro.agent.cancel" and isinstance(params.get("id"), str):
                self.cancel(params["id"])
            elif method == "sandro.agent.notice" and "id" not in msg:
                if words := notice_text(params):
                    show_notice(*words)
            elif method == "sandro.agent.look" and isinstance(msg.get("id"), str):
                seen = look(params.get("path")) or {}
                self.send({"jsonrpc": "2.0", "id": msg["id"], "result": seen})
            elif method in USER_DIRS and isinstance(msg.get("id"), str):
                found = user_dir(USER_DIRS[method])
                result = {"path": found} if found else {}
                self.send({"jsonrpc": "2.0", "id": msg["id"], "result": result})
            elif "id" in msg and method is not None:
                err = {"code": -32601, "message": f"unknown method {method}"}
                self.send({"jsonrpc": "2.0", "id": msg["id"], "error": err})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="sandro-agent", description="Show the system Sandro's questions in this session."
    )
    parser.add_argument("--socket", default=SYSTEM_SOCKET)
    parser.add_argument(
        "--window-command", metavar="PATH", help="a window program other than sandro.dialog"
    )
    args = parser.parse_args(argv)
    window = [args.window_command] if args.window_command else default_window()
    try:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.connect(args.socket)
        agent = Agent(sock, window)
        agent.register()
    except NotServed as e:
        print(f"sandro-agent: {args.socket}: {e}: this account is not served", file=sys.stderr)
        return NOT_SERVED
    except (OSError, ConnectionError, ValueError) as e:
        print(f"sandro-agent: {args.socket}: {e}", file=sys.stderr)
        return 1
    print(f"sandro-agent: registered with {args.socket}", file=sys.stderr)
    try:
        agent.serve()
        print(f"sandro-agent: {args.socket} closed the connection", file=sys.stderr)
    except (OSError, ValueError) as e:
        print(f"sandro-agent: {e}", file=sys.stderr)
    # Sandro went away (restart, update): systemd starts the agent again.
    return 1


if __name__ == "__main__":
    sys.exit(main())
