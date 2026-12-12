# SPDX-License-Identifier: Apache-2.0
"""Gloxi's [network] live_data switch, stored in the Gloxi configuration file (D145).

This is not a GNOME key. The settings program may read and change it the
same way it changes the desktop keys, through a dedicated backend. A change
is a reversible risk-2 action (the security layer asks, and returns
undo_arguments). This module does not open the network.

The file is ``$XDG_CONFIG_HOME/gloxi/config.toml`` (or ``~/.config/gloxi/config.toml``).
Only the ``[network] live_data`` key is written; the rest of the file is kept.
The environment variable ``GLOXI_NETWORK_LIVE`` still wins when it is set:
a change of the file is stored, and the caller is told that the variable
overrides it until it is unset.

Kept in line with ``gloxi.net_live`` (same modes, same file layout). This
package does not import Gloxi.
"""

from __future__ import annotations

import contextlib
import os
import re
import tempfile
from collections.abc import Mapping
from pathlib import Path

MODES = ("never", "ask")
DEFAULT = "never"
ENV_NAME = "GLOXI_NETWORK_LIVE"
SCHEMA = "org.vilna.gloxi.network"
KEY = "live_data"
MAX_CONFIG = 1_048_576

_NETWORK_HEAD = re.compile(r"^\s*\[network\]\s*(?:#.*)?$", re.IGNORECASE)
_OTHER_HEAD = re.compile(r"^\s*\[")
_LIVE_LINE = re.compile(r"^(\s*live_data\s*=\s*)(?:\"[^\"]*\"|'[^']*'|[^#\n]+?)(\s*(?:#.*)?)?$")


class NetworkLiveError(Exception):
    """The mode is unknown, or the configuration file cannot be used."""


def parse_mode(value: object, *, default: str | None = None) -> str:
    if value is None or value == "":
        if default is None:
            raise NetworkLiveError("network live_data must be one of never, ask, got ''")
        return default
    if not isinstance(value, str) or value not in MODES:
        raise NetworkLiveError(
            f"network live_data must be one of {', '.join(MODES)}, got {value!r}"
        )
    return value


def config_path(env: Mapping[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    base = env.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "gloxi" / "config.toml"


def env_mode(env: Mapping[str, str] | None = None) -> str | None:
    """The mode from ``GLOXI_NETWORK_LIVE``, or None when the variable is unset or empty."""
    env = os.environ if env is None else env
    raw = env.get(ENV_NAME)
    if not raw:
        return None
    return parse_mode(raw)


def read_file_mode(path: Path, default: str = DEFAULT) -> str:
    if not path.is_file():
        return default
    data = _load_toml(path)
    network = data.get("network", {})
    if not isinstance(network, dict):
        raise NetworkLiveError(f"{path}: [network] must be a table")
    if network.get("live_data") in (None, ""):
        return default
    return parse_mode(network.get("live_data"))


def write_file_mode(path: Path, mode: str) -> None:
    mode = parse_mode(mode)
    try:
        if path.exists() and not path.is_file():
            raise NetworkLiveError(f"cannot write {path}: not a file")
        if path.is_file():
            text = _read_limited(path)
            _load_toml_text(text, path)
            updated = _edit_network_live(text, mode)
        else:
            updated = f'[network]\nlive_data = "{mode}"\n'
            path.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write(path, updated)
    except NetworkLiveError:
        raise
    except OSError as exc:
        raise NetworkLiveError(f"cannot write {path}: {exc}") from exc


class GloxiConfigBackend:
    """A settings backend for the one Gloxi key ``(SCHEMA, KEY)``."""

    def __init__(
        self,
        path: Path | None = None,
        env: Mapping[str, str] | None = None,
        *,
        memory: dict[str, str] | None = None,
    ) -> None:
        self.path = path
        self.env = dict(os.environ if env is None else env)
        self.memory = memory

    def get(self, schema: str, key: str) -> str | None:
        if schema != SCHEMA or key != KEY:
            return None
        if self.memory is not None:
            return self.memory.get(KEY, DEFAULT)
        env_value = env_mode(self.env)
        if env_value is not None:
            return env_value
        if self.path is None:
            return DEFAULT
        return read_file_mode(self.path)

    def set(self, schema: str, key: str, value: object) -> None:
        if schema != SCHEMA or key != KEY:
            raise NetworkLiveError(f"{schema} {key} is not a Gloxi network setting")
        mode = parse_mode(value)
        if self.memory is not None:
            self.memory[KEY] = mode
            return
        if self.path is None:
            raise NetworkLiveError("no Gloxi configuration file to write")
        write_file_mode(self.path, mode)

    def env_overrides(self) -> bool:
        """True when a file change would not be the effective mode."""
        if self.memory is not None:
            return False
        return env_mode(self.env) is not None


def _load_toml(path: Path) -> dict:
    return _load_toml_text(_read_limited(path), path)


def _read_limited(path: Path) -> str:
    try:
        size = path.stat().st_size
        if size > MAX_CONFIG:
            raise NetworkLiveError(f"{path} is too large to be a configuration file")
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise NetworkLiveError(f"cannot read {path}: {exc}") from exc


def _load_toml_text(text: str, path: Path) -> dict:
    import tomllib

    try:
        data = tomllib.loads(text)
    except (ValueError, RecursionError) as exc:
        raise NetworkLiveError(f"cannot read {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise NetworkLiveError(f"{path}: configuration must be a table")
    return data


def _edit_network_live(text: str, mode: str) -> str:
    lines = text.splitlines(keepends=True)
    start = None
    for i, line in enumerate(lines):
        if _NETWORK_HEAD.match(line.rstrip("\r\n")):
            start = i
            break
    if start is None:
        addition = f'[network]\nlive_data = "{mode}"\n'
        if text and not text.endswith(("\n", "\r")):
            return text + "\n" + addition
        return text + addition
    end = len(lines)
    for j in range(start + 1, len(lines)):
        if _OTHER_HEAD.match(lines[j]):
            end = j
            break
    for k in range(start + 1, end):
        match = _LIVE_LINE.match(lines[k].rstrip("\r\n"))
        if match:
            newline = "\n" if lines[k].endswith("\n") else ""
            if lines[k].endswith("\r\n"):
                newline = "\r\n"
            comment = match.group(2) or ""
            lines[k] = f'{match.group(1)}"{mode}"{comment}{newline}'
            return "".join(lines)
    lines.insert(start + 1, f'live_data = "{mode}"\n')
    return "".join(lines)


def _atomic_write(path: Path, text: str) -> None:
    directory = path.parent
    fd, tmp = tempfile.mkstemp(prefix=".gloxi-network-", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
