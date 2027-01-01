# SPDX-License-Identifier: GPL-3.0-or-later
"""Client for the Sandro socket, for Gloxi (sandro/docs/protocol.md).

    with SandroClient.connect() as sandro:
        outcome = sandro.request_action(
            tool="org.vilna.mcp.files", operation="read",
            resources=["file:///home/u/Documents/a.txt"],
            arguments={"path": "/home/u/Documents/a.txt"},
            reason="The user asked to summarise a.txt", user_turn=3,
        )
        if outcome["decision"] == "allowed": ...

Blocking and line-based on purpose: a call can wait for the user's answer
in the Sandro window, so run it off the UI thread.
"""

from __future__ import annotations

import json
import socket
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from sandro import PROTOCOL_VERSION
from sandro.config import socket_path

# The user may take a while to answer: sandrod waits up to confirm_timeout
# (at most an hour), and while the screen is locked up to half an hour.
DEFAULT_TIMEOUT = 3700.0


class SandroUnavailable(Exception):
    """Sandro is not running or the connection broke. Treat as a denial."""


class SandroError(Exception):
    """Sandro answered with a JSON-RPC error (a bad request)."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


class SandroClient:
    def __init__(self, sock: socket.socket, client_name: str) -> None:
        self._sock = sock
        self._file = sock.makefile("rwb")
        self._next_id = 0
        self.server: dict[str, Any] = self._call(
            "sandro.hello", {"protocol": [PROTOCOL_VERSION], "client": client_name}
        )

    @classmethod
    def connect(
        cls,
        path: Path | None = None,
        *,
        client_name: str = "gloxi",
        timeout: float = DEFAULT_TIMEOUT,
    ) -> SandroClient:
        path = path or socket_path()
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        try:
            sock.connect(str(path))
            return cls(sock, client_name)
        except OSError as e:
            sock.close()
            raise SandroUnavailable(f"cannot reach Sandro at {path}: {e}") from None

    def request_action(
        self,
        *,
        tool: str,
        operation: str,
        reason: str,
        resources: Sequence[str] = (),
        arguments: Mapping[str, Any] | None = None,
        user_turn: int | None = None,
        ask: bool = True,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "tool": tool,
            "operation": operation,
            "reason": reason,
            "resources": list(resources),
            "arguments": dict(arguments or {}),
        }
        if user_turn is not None:
            params["origin"] = {"user_turn": user_turn}
        if not ask:
            params["ask"] = False
        return self._call("sandro.request_action", params)

    def undo(self, action_id: str) -> dict[str, Any]:
        return self._call("sandro.undo", {"action_id": action_id})

    def tools(self) -> list[dict[str, Any]]:
        """The tools and operations Sandro will consider (``sandro.tools``)."""
        answer = self._call("sandro.tools", {})
        tools = answer.get("tools") if isinstance(answer, dict) else None
        return [t for t in tools if isinstance(t, dict)] if isinstance(tools, list) else []

    def programs(self) -> list[dict[str, Any]]:
        """Catalogue programs, on or off (``sandro.programs``, ADR 0017 step 6)."""
        answer = self._call("sandro.programs", {})
        programs = answer.get("programs") if isinstance(answer, dict) else None
        if not isinstance(programs, list):
            return []
        return [p for p in programs if isinstance(p, dict)]

    def set_program(self, tool: str, enabled: bool, reason: str = "") -> dict[str, Any]:
        """Turn a catalogue program on (Sandro asks the person first) or off."""
        answer = self._call(
            "sandro.set_program", {"tool": tool, "enabled": enabled, "reason": reason}
        )
        return answer if isinstance(answer, dict) else {}

    def allow_folder(self, path: str, reason: str = "") -> dict[str, Any]:
        """Ask to work in one more folder; Sandro asks the person in its own window."""
        answer = self._call("sandro.allow_folder", {"path": path, "reason": reason})
        return answer if isinstance(answer, dict) else {}

    def download_dir(self) -> str | None:
        """The person's Downloads folder as the system Sandro knows it, or None."""
        answer = self._call("sandro.download_dir", {})
        path = answer.get("path") if isinstance(answer, dict) else None
        return path if isinstance(path, str) and path else None

    def documents_dirs(self) -> list[str]:
        """The person's Documents folders as the system Sandro knows them.

        The current one first, then the old ``~/Documents`` while it is there.
        """
        answer = self._call("sandro.documents_dir", {})
        if not isinstance(answer, dict):
            return []
        paths = (answer.get("path"), answer.get("old"))
        return [p for p in paths if isinstance(p, str) and p]

    def release_folder(self, path: str) -> dict[str, Any]:
        """Forget a folder and take the documents portal's access back (best effort)."""
        answer = self._call("sandro.release_folder", {"path": path})
        return answer if isinstance(answer, dict) else {}

    def agents(self) -> dict[str, Any]:
        """Other AI agents (ADR 0038): ``{"enabled": bool, "agents": [...]}``.

        Only the system service (``sandrod``) answers; Sandro-lite does not.
        """
        answer = self._call("sandro.agents", {})
        if not isinstance(answer, dict):
            return {"enabled": False, "agents": []}
        agents = answer.get("agents")
        return {
            "enabled": answer.get("enabled") is True,
            "agents": [a for a in agents if isinstance(a, dict)]
            if isinstance(agents, list)
            else [],
        }

    def set_agents_enabled(self, enabled: bool) -> dict[str, Any]:
        """Turn the door for other agents on (Sandro asks the person) or off."""
        answer = self._call("sandro.agents.enable", {"enabled": enabled})
        return answer if isinstance(answer, dict) else {}

    def revoke_agent(self, agent_id: str) -> dict[str, Any]:
        """Forget one agent; it is asked about again the next time it comes."""
        answer = self._call("sandro.agents.revoke", {"id": agent_id})
        return answer if isinstance(answer, dict) else {}

    def set_agent_cloud(self, agent_id: str, cloud: bool) -> dict[str, Any]:
        """Say whether an agent sends what it reads to a cloud model."""
        answer = self._call("sandro.agents.set", {"id": agent_id, "cloud": cloud})
        return answer if isinstance(answer, dict) else {}

    def session(self) -> dict[str, Any]:
        return self._call("sandro.session", {})

    def close(self) -> None:
        try:
            self._file.close()
        finally:
            self._sock.close()

    def __enter__(self) -> SandroClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _call(self, method: str, params: dict) -> Any:
        self._next_id += 1
        msg = {"jsonrpc": "2.0", "id": self._next_id, "method": method, "params": params}
        try:
            self._file.write(json.dumps(msg, ensure_ascii=False).encode() + b"\n")
            self._file.flush()
            line = self._file.readline()
        except OSError as e:
            raise SandroUnavailable(f"connection to Sandro broke: {e}") from None
        if not line:
            raise SandroUnavailable("Sandro closed the connection")
        try:
            answer = json.loads(line)
        except ValueError:
            raise SandroUnavailable("Sandro sent something that is not JSON") from None
        if "error" in answer:
            err = answer["error"]
            raise SandroError(err.get("code", 0), err.get("message", "error"))
        return answer.get("result")
