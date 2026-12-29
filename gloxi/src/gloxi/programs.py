# SPDX-License-Identifier: GPL-3.0-or-later
"""«Programs for Gloxi»: catalogue programs the person turns on or off (ADR 0017, step 6).

Sandro keeps the switches (``sandro.programs``, ``sandro.set_program``):
turning a program on, Sandro asks the person in its own window first, so
neither Gloxi nor the model can turn one on alone. An off program is not
started and its actions are refused. The page also shows the actions Sandro
hides from the model, and why (step 4). This module has no GTK in it: the
window calls it from a worker thread.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from gettext import gettext as _
from typing import Any

METHOD_NOT_FOUND = -32601


@dataclass(frozen=True)
class Hidden:
    operation: str
    why: tuple[str, ...]


@dataclass(frozen=True)
class Program:
    tool: str
    title: str
    enabled: bool
    running: bool
    hidden: tuple[Hidden, ...] = ()

    def status(self) -> str:
        if not self.enabled:
            return _("Off: Gloxi cannot use it")
        if not self.running:
            return _("On: starts when Sandro starts again")
        return _("On")


@dataclass(frozen=True)
class Change:
    """What Sandro answered to a switch."""

    enabled: bool
    refused: bool = False  # the person said no in the Sandro window
    restart_needed: bool = False
    error: str | None = None


def _sandro_text(text: str) -> str:
    """Sandro's reasons, in the person's language when Sandro has them translated."""
    try:
        from sandro.i18n import _ as sandro_
    except ImportError:
        return text
    return sandro_(text)


def _items(value: Any) -> list:
    """A list Sandro sent, or nothing: an answer of another shape lists nothing."""
    return value if isinstance(value, list) else []


def _program(raw: Any) -> Program | None:
    if not isinstance(raw, dict) or not isinstance(raw.get("tool"), str):
        return None
    hidden = []
    for h in _items(raw.get("hidden")):
        if isinstance(h, dict) and isinstance(h.get("operation"), str):
            why = tuple(_sandro_text(w) for w in _items(h.get("why")) if isinstance(w, str))
            hidden.append(Hidden(h["operation"], why))
    return Program(
        tool=raw["tool"],
        title=str(raw.get("description") or raw["tool"]),
        enabled=raw.get("enabled") is True,
        running=raw.get("running") is True,
        hidden=tuple(hidden),
    )


def parse(raw: Any) -> list[Program]:
    return [p for p in (_program(r) for r in _items(raw)) if p is not None]


class Programs:
    """Each call on a short connection of its own: it carries no conversation."""

    def __init__(self, connect: Callable[[], Any]) -> None:
        self._connect = connect

    def list(self) -> list[Program]:
        """The catalogue programs; none when Sandro is missing or too old to say."""
        return parse(self.raw())

    def raw(self) -> list:
        """The same, as Sandro sent it: gloxid hands it on to the window."""
        from sandro.client import SandroError, SandroUnavailable

        try:
            client = self._connect()
        except SandroUnavailable:
            return []
        try:
            return _items(client.programs())
        except (SandroError, SandroUnavailable):
            return []
        finally:
            client.close()

    def set(self, tool: str, on: bool) -> Change:
        from sandro.client import SandroError, SandroUnavailable

        reason = _("You turned this program on in Gloxi's settings")
        try:
            client = self._connect()
        except SandroUnavailable as exc:
            return Change(not on, error=str(exc))
        try:
            answer = client.set_program(tool, on, reason if on else "")
        except (SandroError, SandroUnavailable) as exc:
            return Change(not on, error=str(exc))
        finally:
            client.close()
        if not isinstance(answer, dict):
            return Change(not on, error="Sandro gave an answer Gloxi cannot read")
        enabled = answer.get("enabled") is True
        return Change(
            enabled=enabled,
            refused=answer.get("code") == "denied_user",
            restart_needed=answer.get("restart_needed") is True,
        )


def programs(enabled: bool) -> Programs | None:
    """Programs wired to the real Sandro, or None if tools are off or Sandro is missing."""
    if not enabled:
        return None
    try:
        from sandro.client import SandroClient
        from sandro.config import ConfigError, socket_path
    except ImportError:
        return None
    try:
        sock = socket_path()
    except ConfigError:
        return None
    return Programs(lambda: SandroClient.connect(sock))
