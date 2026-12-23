# SPDX-License-Identifier: GPL-3.0-or-later
"""Sending the record of a test build (``gloxi.usage_log``) to the Vilna team.

Only after the person said yes (``/stats``, asked once on the first start of a
test build), at most once a day, and only the lines of that record: never a
message or an answer. It goes to reports.vilnaos.com as feedback of kind
``usage`` (no contact, never published, kept 90 days): through
``vilna-reportd`` where it runs (gloxid has no network of its own), else
straight from Gloxi (the Flatpak). The ids of what was sent are kept, so the
person can have it deleted (``gloxi usage --forget``).
"""

from __future__ import annotations

import json
import math
import os
import socket
import stat
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from gettext import gettext as _
from pathlib import Path
from typing import Any

import httpx

from gloxi import __version__
from gloxi.backup_intro import Turn
from gloxi.crash import reportd_socket
from gloxi.usage_log import (
    TEST_BUILD,
    UsageLog,
    _error_name,
    _read_regular_text,
    _sanitize_call,
    _token,
)

SERVER = "https://reports.vilnaos.com"
EVERY = 86400
# The server takes 8000 characters of text in one report.
MAX_CHARS = 7900
CHUNKS = 3  # per day; the rest waits
PREVIEW_LINES = 5
MAX_STATE_BYTES = 262_144


def _is_finite_number(value: object) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def line_of(record: dict[str, Any]) -> str:
    """One message as one line. No long runs of digits: the server hides those."""
    when = record.get("t")
    stamp = "?"
    if _is_finite_number(when):
        try:
            stamp = time.strftime("%Y-%m-%dT%H:%M", time.gmtime(when))
        except (OverflowError, OSError, ValueError):
            stamp = "?"
    calls = record.get("calls")
    listed = (
        ",".join(_sanitize_call(c).replace(" ", ":") for c in calls)
        if isinstance(calls, list)
        else ""
    )

    def tok(key: str) -> str:
        found = record.get(key)
        return "-" if found is None else _token(found, default="-")

    def num(key: str) -> str:
        found = record.get(key)
        return str(found) if _is_finite_number(found) else "-"

    raw_err = record.get("error")
    err = "-" if raw_err is None else (_error_name(str(raw_err)) or "-")

    return (
        f"{stamp} way={tok('path')} to={tok('target')} lang={tok('lang')} "
        f"first={num('first_s')} total={num('total_s')} "
        f"empty={'yes' if record.get('empty') else 'no'} error={err} "
        f"calls={listed or '-'}"
    )


def post(text: str) -> tuple[str | None, str | None]:
    """Send one report. ``(id, None)`` when it was taken, else ``(None, why)``."""
    if os.path.exists(reportd_socket()):
        answer = _reportd(
            {
                "op": "feedback",
                "feedback": {
                    "kind": "usage",
                    "channel": "gloxi",
                    "program": "gloxi",
                    "version": __version__,
                    "text": text,
                },
            }
        )
        if isinstance(answer.get("id"), str):
            return answer["id"], None
        return None, str(answer.get("error", "?"))
    ident = str(uuid.uuid4())
    body = {
        "schema": 1,
        "id": ident,
        "kind": "usage",
        "channel": "gloxi",
        "program": "gloxi",
        "version": __version__,
        "text": text,
    }
    return (ident, None) if (why := _https("/v1/feedback", body)) is None else (None, why)


def delete(ids: list[str]) -> str | None:
    """Ask the server to delete what was sent. None when it did, else why not."""
    if os.path.exists(reportd_socket()):
        answer = _reportd({"op": "forget"})
        return None if "deleted" in answer else str(answer.get("error", "?"))
    for start in range(0, len(ids), 100):
        why = _https("/v1/forget", {"ids": ids[start : start + 100]})
        if why is not None:
            return why
    return None


def _reportd(request: dict) -> dict:
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(30.0)
            sock.connect(reportd_socket())
            sock.sendall((json.dumps(request) + "\n").encode("utf-8"))
            answer = json.loads(sock.makefile("rb").readline(65536))
    except (OSError, ValueError) as exc:
        return {"error": type(exc).__name__}
    return answer if isinstance(answer, dict) else {"error": "?"}


def _https(path: str, body: dict) -> str | None:
    try:
        response = httpx.post(SERVER + path, json=body, timeout=30.0)
    except httpx.HTTPError as exc:
        return type(exc).__name__
    return None if response.status_code < 300 else f"HTTP {response.status_code}"


@dataclass
class UsageShare:
    """The person's answer, what is still to send, and the talk that asks."""

    log: UsageLog
    post: Callable[[str], tuple[str | None, str | None]] = post
    delete: Callable[[list[str]], str | None] = delete
    clock: Callable[[], float] = time.time
    test_build: bool = TEST_BUILD
    step: str = "idle"

    def __post_init__(self) -> None:
        self._sending = threading.Lock()

    # -- what is kept ------------------------------------------------------------

    @property
    def path(self) -> Path:
        return self.log.path.with_name("usage-share.json")

    def _state(self) -> dict[str, Any]:
        raw = _read_regular_text(self.path, MAX_STATE_BYTES)
        if raw is None:
            return {}
        try:
            state = json.loads(raw)
        except (ValueError, RecursionError):
            return {}
        return state if isinstance(state, dict) else {}

    def _keep(self, **changes: Any) -> bool:
        state = {**self._state(), **changes}
        tmp = self.path.with_suffix(".tmp")
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd = os.open(tmp, flags, 0o600)
            try:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    return False
                os.fchmod(fd, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fd = -1
                    fh.write(json.dumps(state))
            finally:
                if fd >= 0:
                    os.close(fd)
            os.replace(tmp, self.path)
        except OSError:
            return False
        return True

    def consent(self) -> bool | None:
        value = self._state().get("send")
        return value if isinstance(value, bool) else None

    def pending(self) -> list[dict[str, Any]]:
        """Lines written since the last report, and only since the person said yes."""
        if self.consent() is not True:
            return []
        after = self._state().get("after")
        if not _is_finite_number(after):
            return []
        return [r for r in self.log.read() if _is_finite_number(r.get("t")) and r["t"] > after]

    def sent_ids(self) -> list[str]:
        ids = self._state().get("ids")
        return [i for i in ids if isinstance(i, str)] if isinstance(ids, list) else []

    # -- sending -----------------------------------------------------------------

    def due(self) -> bool:
        last = self._state().get("last")
        waited = not _is_finite_number(last) or self.clock() - last >= EVERY
        return self.consent() is True and waited and bool(self.pending())

    def send(self) -> str | None:
        """Send what waits. None when all of it (or nothing) went, else why not."""
        if self.consent() is not True or not self._sending.acquire(blocking=False):
            return None
        try:
            rows = self.pending()
            for _chunk in range(CHUNKS):
                if not rows or self.consent() is not True:
                    break
                text = f"Gloxi {__version__} usage, one line per message"
                taken = 0
                for record in rows:
                    line = line_of(record)
                    if len(text) + len(line) + 1 > MAX_CHARS:
                        if taken == 0:
                            budget = MAX_CHARS - len(text) - 1
                            if budget > 0:
                                text += "\n" + line[:budget]
                                taken = 1
                        break
                    text += "\n" + line
                    taken += 1
                if taken == 0:
                    rows = rows[1:]
                    continue
                ident, why = self.post(text)
                if ident is None:
                    return why
                if self.consent() is True:
                    self._keep(
                        ids=[*self.sent_ids(), ident],
                        after=rows[taken - 1]["t"],
                        last=self.clock(),
                    )
                else:
                    self._keep(ids=[*self.sent_ids(), ident])
                    break
                rows = rows[taken:]
            return None
        finally:
            self._sending.release()

    def send_if_due(self) -> None:
        """After an answer: send in the background when a day has passed."""
        if self.due():
            # Mark the try first: a server that is down is not asked after every message.
            self._keep(last=self.clock())
            threading.Thread(target=self.send, daemon=True).start()

    def forget(self) -> str | None:
        """Stop sending and delete on the server what was sent."""
        self._keep(send=False, after=None)
        ids = self.sent_ids()
        if not ids:
            return None
        why = self.delete(ids)
        if why is None:
            self._keep(ids=[])
        return why

    # -- the talk (/stats), turn by turn like the other talks ---------------------

    @property
    def active(self) -> bool:
        return self.step == "ask"

    def offer(self) -> bool:
        """Whether to ask on start: a test build, and no answer yet."""
        return self.test_build and self.consent() is None

    def _choices(self) -> tuple[str, ...]:
        return (_("Yes, send once a day"), _("No, keep it on this computer"))

    def start(self) -> Turn:
        self.step = "ask"
        text = _(
            "This is a test build of Gloxi. To find what is slow or broken, it can send the "
            "Vilna team once a day one line for each message: the time, the language, how "
            "many seconds the answer took, which functions ran and any error. Never what "
            "you wrote or what I answered, and no name. You can change this with /stats."
        )
        lines = [line_of(r) for r in self.log.read()[-PREVIEW_LINES:]]
        if lines:
            text += "\n\n" + _("The latest lines look like this:") + "\n" + "\n".join(lines)
        return Turn(text, self._choices())

    def answer(self, text: str) -> Turn:
        choices = self._choices()
        said = text.strip().lower()
        if said in ("1", choices[0].lower()):
            self.step = "idle"
            # Only what happens from now on: the yes is not for the past.
            if not self._keep(send=True, after=self.clock()):
                return Turn(_("I could not save your answer, so nothing is sent."), done=True)
            return Turn(_("Thank you. I will send it once a day. /stats turns it off."), done=True)
        if said in ("2", choices[1].lower()):
            self.step = "idle"
            self._keep(send=False, after=None)
            return Turn(_("All right. Nothing is sent. /stats changes this."), done=True)
        return Turn(_("Please answer with 1 or 2."), choices)

    def cancel(self) -> Turn:
        """No answer: nothing is sent, and Gloxi asks again on a later start."""
        self.step = "idle"
        return Turn(_("All right. Nothing is sent. /stats changes this."), done=True)
