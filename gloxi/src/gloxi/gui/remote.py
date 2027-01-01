# SPDX-License-Identifier: GPL-3.0-or-later
"""The window's side of gloxid (ADR 0025).

``RemoteController`` has the same calls as ``ChatController``, so the window
does not care whether Gloxi runs in its own process or as the system service.
Requests go over the socket and wait for their answer; events from the
service (the answer as it streams in, notes, errors) arrive on a reader
thread and go to the view through ``dispatch`` (in the window: the GTK main
loop, so they stay in order).
"""

from __future__ import annotations

import contextlib
import itertools
import json
import os
import re
import socket
import subprocess
import threading
from collections.abc import Callable
from gettext import gettext as _
from pathlib import Path
from typing import Any

from gloxi import ai_notice, saved_place
from gloxi.gui.controller import (
    ChatView,
    ModelChoice,
    mark_answer,
    mark_place,
    show_action,
    show_origin,
)
from gloxi.programs import Change, Program, parse
from gloxi.vpn_intro import LAUNCHABLE, installer_choice, mark_handed

TIMEOUT = 10.0
# Sandro waits this long for the person's yes or no (sandro/docs/protocol.md).
ASK_TIMEOUT = 3700.0
MAX_LINE = 1 << 20
# A login session id, as logind names them (XDG_SESSION_ID, "3", "c2").
SESSION_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
# At most this many earlier messages are shown again when the window opens.
MAX_SHOWN = 200


class ServiceError(Exception):
    pass


def window_language(env: dict[str, str] | None = None) -> str | None:
    """The language the service should answer in: the window's own."""
    env = os.environ if env is None else env
    for var in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        if env.get(var):
            return env[var]
    return None


def login_session(
    env: dict[str, str] | None = None,
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> str | None:
    """The person's login session; a new one tells gloxid that a new login began.

    XDG_SESSION_ID when the session sets it. Vilna's GNOME session does not
    (Build14.10: empty in the terminal, in ``systemctl --user
    show-environment`` and in gnome-shell), so otherwise logind is asked for
    the person's graphical session.
    """
    env = os.environ if env is None else env
    session = env.get("XDG_SESSION_ID", "")
    if SESSION_RE.match(session):
        return session
    try:
        done = run(
            ["loginctl", "show-user", str(os.getuid()), "--property=Display", "--value"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    session = done.stdout.strip() if done.returncode == 0 else ""
    return session if SESSION_RE.match(session) else None


class RemotePrograms:
    """«Programs for Gloxi» through gloxid: the window cannot ask Sandro itself.

    Each request on a connection of its own, which is not the window's: turning
    a program on waits for the person's answer in Sandro's window, and the
    chat must go on meanwhile.
    """

    def __init__(self, path: Path, *, timeout: float = TIMEOUT) -> None:
        self.path = path
        self.timeout = timeout

    def _ask(self, method: str, params: dict, timeout: float) -> dict:
        line = json.dumps({"id": 1, "method": method, "params": params}) + "\n"
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.settimeout(timeout)
                sock.connect(str(self.path))
                sock.sendall(line.encode("utf-8"))
                with sock.makefile("rb") as replies:
                    message = json.loads(replies.readline(MAX_LINE))
        except (OSError, ValueError, RecursionError) as exc:
            raise ServiceError(str(exc)) from None
        result = message.get("result") if isinstance(message, dict) else None
        if not isinstance(result, dict):
            raise ServiceError("the Gloxi service refused the request")
        return result

    def list(self) -> list[Program]:
        try:
            return parse(self._ask("programs.list", {}, self.timeout).get("programs"))
        except ServiceError:
            return []

    def set(self, tool: str, on: bool) -> Change:
        try:
            r = self._ask("programs.set", {"tool": tool, "enabled": on}, ASK_TIMEOUT)
        except ServiceError as exc:
            return Change(not on, error=str(exc))
        error = r.get("error")
        return Change(
            enabled=r.get("enabled") is True,
            refused=r.get("refused") is True,
            restart_needed=r.get("restart_needed") is True,
            error=str(error) if error else None,
        )


class RemoteController:
    def __init__(
        self,
        path: Path,
        view: ChatView,
        *,
        dispatch: Callable[[Callable[[], None]], None] = lambda job: job(),
        language: str | None = None,
        timeout: float = TIMEOUT,
        session: Callable[[], str | None] = login_session,
        vpn_state: Path | None = None,
    ) -> None:
        self.path = path
        # The person's own VPN talk state, where the installer wizard writes.
        self.vpn_state = vpn_state
        self.view = view
        self.dispatch = dispatch
        self.language = language if language is not None else window_language()
        self.timeout = timeout
        self.session = session
        # The earlier messages are shown once, when the window opens.
        self._shown_history = False
        self.busy = False
        self._state: dict = {"cloud_status": "", "current": "local", "choices": []}
        self._ids = itertools.count(1)
        self._lock = threading.Lock()  # one request at a time
        self._waiting: dict[int, dict] = {}
        self._answered = threading.Condition()
        self._sock: socket.socket | None = None
        self._closed = False

    # -- the connection -------------------------------------------------------------

    def connect(self) -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.connect(str(self.path))
        except OSError as exc:
            sock.close()
            raise ServiceError(str(exc)) from None
        self._sock = sock
        threading.Thread(target=self._reader, args=(sock,), daemon=True).start()
        params = {"language": self.language} if self.language else {}
        session = self.session()
        if session:
            params["session"] = session
        hello = self._call("hello", params, reconnect=False)
        self._take_state(hello.get("state"))
        if not self._shown_history:
            self._shown_history = True
            self._show_history(hello.get("history"))

    def _show_history(self, history: Any) -> None:
        """Show the conversation gloxid kept, when the window is opened again.

        gloxid keeps the conversation while the window is closed (Build14.10:
        the reopened window was empty, yet Gloxi answered from what came
        before), so the person sees what Gloxi remembers.
        """
        if not isinstance(history, list):
            return
        view = self.view
        # Old answers are not news for a screen reader.
        self.dispatch(lambda: setattr(view, "replaying", True))
        if any(isinstance(item, dict) for item in history):
            # The conversation began before this window: it starts again with
            # Gloxi saying it is an AI, as every conversation does (ADR 0033).
            def notice() -> None:
                view.start_answer(_("Gloxi"))
                view.append_answer(ai_notice.notice())
                view.finish_answer()

            self.dispatch(notice)
        for item in history[-MAX_SHOWN:]:
            if not isinstance(item, dict) or not isinstance(item.get("text"), str):
                continue
            text = item["text"]
            if item.get("role") == "user":
                self.dispatch(lambda text=text: view.show_user_message(text))
            elif item.get("role") == "assistant":
                mark = item.get("mark")

                origin = item.get("origin")

                def answer(text: str = text, mark: Any = mark, origin: Any = origin) -> None:
                    view.start_answer(_("Gloxi"))
                    if isinstance(mark, dict):
                        mark_answer(view, mark)
                    view.append_answer(text)
                    if isinstance(origin, str):
                        show_origin(view, origin)
                    view.finish_answer()

                self.dispatch(answer)
        self.dispatch(lambda: setattr(view, "replaying", False))

    def close(self) -> None:
        self._closed = True
        sock, self._sock = self._sock, None
        if sock is not None:
            with contextlib.suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)
            sock.close()

    def _reader(self, sock: socket.socket) -> None:
        buf = b""
        try:
            while True:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    raw, buf = buf.split(b"\n", 1)
                    try:
                        message = json.loads(raw)
                    except ValueError:
                        continue
                    if isinstance(message, dict):
                        self._receive(message)
                if len(buf) > MAX_LINE:
                    break
        except OSError:
            pass
        self._lost(sock)

    def _lost(self, sock: socket.socket) -> None:
        with self._answered:
            if self._sock is sock:
                self._sock = None
            self._answered.notify_all()
        if not self._closed:
            self._set_busy(False)
            self.dispatch(
                lambda: self.view.show_error(
                    _("The connection to the Gloxi service was lost. Try again.")
                )
            )

    def _receive(self, message: dict) -> None:
        if "event" in message:
            self._event(str(message["event"]), message)
            return
        rid = message.get("id")
        if isinstance(rid, int):
            with self._answered:
                self._waiting[rid] = message
                self._answered.notify_all()

    def _event(self, name: str, m: dict) -> None:
        view = self.view
        text = str(m.get("text", ""))
        if name == "user_message":
            self.dispatch(lambda: view.show_user_message(text))
        elif name == "start_answer":
            label = str(m.get("label", ""))
            self.dispatch(lambda: view.start_answer(label))
        elif name == "answer_place":
            place = str(m.get("place", ""))
            self.dispatch(lambda: mark_place(view, place))
        elif name == "answer_mark":
            mark = m.get("mark")
            if isinstance(mark, dict):
                self.dispatch(lambda: mark_answer(view, mark))
        elif name == "append_answer":
            piece = str(m.get("piece", ""))
            self.dispatch(lambda: view.append_answer(piece))
        elif name == "answer_origin":
            self.dispatch(lambda: show_origin(view, text))
        elif name == "finish_answer":
            if m.get("quiet"):
                self.dispatch(lambda: view.finish_answer(quiet=True))
            else:
                self.dispatch(view.finish_answer)
        elif name == "error":
            self.dispatch(lambda: view.show_error(text))
        elif name == "note":
            self.dispatch(lambda: view.show_note(text))
        elif name == "action":
            card = m.get("card")
            if isinstance(card, dict):
                self.dispatch(lambda: show_action(view, card))
        elif name == "busy":
            self._set_busy(bool(m.get("busy")))
        elif name == "open_uri":
            url = str(m.get("url", ""))
            if url.startswith(("https://", "mailto:")):
                self.dispatch(lambda: view.open_uri(url))
        elif name == "launch_app":
            app = str(m.get("app", ""))
            if app in LAUNCHABLE:
                self.dispatch(lambda: view.launch_app(app))
        elif name == "replaced":
            self._closed = True  # another window took over; not an error
            self.dispatch(lambda: view.show_note(_("Gloxi is open in another window.")))

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        self.dispatch(lambda: self.view.set_busy(busy))

    def _call(self, method: str, params: dict | None = None, *, reconnect: bool = True) -> Any:
        with self._lock:
            if self._sock is None:
                if not reconnect:
                    raise ServiceError("not connected")
                self._closed = False
                self._lock.release()
                try:
                    self.connect()
                finally:
                    self._lock.acquire()
            sock = self._sock
            if sock is None:
                raise ServiceError("not connected")
            rid = next(self._ids)
            line = json.dumps({"id": rid, "method": method, "params": params or {}}) + "\n"
            try:
                sock.sendall(line.encode("utf-8"))
            except OSError as exc:
                raise ServiceError(str(exc)) from None
            with self._answered:
                ok = self._answered.wait_for(
                    lambda: rid in self._waiting or self._sock is not sock, self.timeout
                )
                message = self._waiting.pop(rid, None)
            if not ok or message is None:
                raise ServiceError("the Gloxi service did not answer")
            if "error" in message:
                err = message["error"] if isinstance(message["error"], dict) else {}
                raise ServiceError(str(err.get("message", "error")))
            return message.get("result", {})

    def _try(self, method: str, params: dict | None = None) -> Any | None:
        try:
            return self._call(method, params)
        except ServiceError:
            self.view.show_error(
                _("Gloxi is not reachable: its service is not running. Try again in a moment.")
            )
            return None

    def _take_state(self, state: Any) -> None:
        if isinstance(state, dict):
            self._state = state
            self.busy = bool(state.get("busy", self.busy))

    # -- what the window calls (ChatController's interface) -------------------------

    def submit(self, raw: str) -> bool:
        if not raw.strip() or self.busy:
            return False
        params: dict[str, Any] = {"text": raw}
        # The picked weather place is in the person's settings, which gloxid
        # cannot read (ProtectHome=yes): the window reads it here and hands it on.
        place = saved_place.read_settings()
        params["weather_place"] = list(place) if place is not None else None
        result = self._try("chat.submit", params)
        return bool(result and result.get("accepted"))

    def reset(self) -> None:
        if not self.busy:
            self._try("chat.reset")

    def report_bad_answer(self) -> bool:
        """The window's "Bad answer" button: same as /badanswer."""
        return self.submit("/badanswer")

    def offer_intro(self, *, always: bool = False) -> bool:
        params: dict[str, Any] = {"always": always}
        # The VPN chosen in the installer wizard is in the person's home,
        # which gloxid cannot read: hand it on (gloxi.vpn_intro).
        choice = installer_choice(self.vpn_state) if not always else None
        if choice:
            params["vpn_chosen"] = choice
        result = self._try("chat.offer_intro", params)
        if choice and isinstance(result, dict) and "vpn_adopted" in result:
            mark_handed(choice, self.vpn_state)
        return bool(result and result.get("started"))

    def report_problem(self) -> bool:
        result = self._try("chat.report_problem")
        return bool(result and result.get("started"))

    def choices(self) -> list[ModelChoice]:
        out = []
        for c in self._state.get("choices") or []:
            if isinstance(c, dict):
                out.append(
                    ModelChoice(str(c.get("mode")), str(c.get("label")), str(c.get("detail")))
                )
        return out or [ModelChoice("local", _("Local"), _("On this computer"))]

    def current_choice(self) -> str:
        modes = [c.mode for c in self.choices()]
        current = str(self._state.get("current", "local"))
        return current if current in modes else modes[0]

    def set_mode(self, mode: str) -> bool:
        result = self._try("chat.set_mode", {"mode": mode})
        if not result:
            return False
        self._take_state(result.get("state"))
        return bool(result.get("ok"))

    def held_back(self) -> int:
        held = self._state.get("held_back", 0)
        return held if isinstance(held, int) and held > 0 else 0

    def share_history(self, share: bool) -> None:
        result = self._try("chat.share_history", {"share": bool(share)})
        if result:
            self._take_state(result.get("state"))

    def cloud_status(self) -> str:
        return str(self._state.get("cloud_status", ""))
