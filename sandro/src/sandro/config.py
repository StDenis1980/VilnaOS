# SPDX-License-Identifier: GPL-3.0-or-later
"""Settings and file locations for Sandro-lite.

The config file is ``$XDG_CONFIG_HOME/sandro/config.toml``::

    # Folders Gloxi may work in. Resources elsewhere are out of bounds
    # (+1 risk level, permissions.md 4.2) and never get a lasting permission.
    allowed_roots = ["~/Documents", "~/Desktop"]

    # Single files the person dropped on Gloxi (roadmap 1.2, R-3): Gloxi may
    # only read them. Gloxi writes this list and empties it when a new
    # conversation starts.
    read_files = []

    # More resources than this in one request is a bulk action (+1 level).
    bulk_threshold = 20

    # Seconds to wait for the user before a confirmation counts as "deny".
    confirm_timeout = 300  # seconds; no answer is a refusal (#1104)

    # Local model for Keros (ADR 0010): the llama-server Gloxi uses, on this
    # device only, or "off". Seconds it may spend on one tool result.
    keros_model = "http://127.0.0.1:8080/v1"
    keros_budget = 20

The highest level Sandro-lite will carry out is R2 (roadmap 2.3); this is not
a setting. Runtime state lives in ``$XDG_STATE_HOME/sandro/`` (journal,
permissions) and the socket in ``$XDG_RUNTIME_DIR/vilna/sandro.sock`` (ADR 0005).
"""

from __future__ import annotations

import contextlib
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from sandro.risk import Level

# Sandro-lite runs in the user's session and cannot isolate anything, so it
# carries out R0-R2 only; R3-R4 wait for the system Sandro (roadmap 2.3).
LITE_MAX_LEVEL = Level.R2
DEFAULT_ALLOWED_ROOTS = ("~/Documents",)
DEFAULT_BULK_THRESHOLD = 20
DEFAULT_CONFIRM_TIMEOUT = 300.0  # no answer in this time is a refusal (#1104)
DEFAULT_KEROS_MODEL = "http://127.0.0.1:8080/v1"
DEFAULT_KEROS_BUDGET = 20.0
# A "session" permission lapses after this much idle time (permissions.md 5.3).
SESSION_IDLE_SECONDS = 30 * 60


# The system Sandro's settings for every person (ADR 0013, ADR 0025): ``~``
# in them is the home of the person a request is for.
SYSTEM_CONFIG_PATH = Path("/etc/sandro/config.toml")


class ConfigError(Exception):
    """The config file exists but cannot be used."""


def expand_user(path: str, home: Path | None = None) -> Path:
    """``~`` as this process's home, or as ``home`` (the person gloxid serves)."""
    if home is None:
        return Path(path).expanduser()
    if path == "~":
        return home
    if path.startswith("~/"):
        return home / path[2:]
    return Path(path)


def _xdg(var: str, fallback: str) -> Path:
    value = os.environ.get(var)
    if value and os.path.isabs(value):
        return Path(value)
    return Path.home() / fallback


# Until December 2026 Sandro was called Herkos (docs/adr/README.md). A
# person's folder with the old name becomes the new one the first time
# Sandro looks for it, so their permissions and journal stay.
OLD_NAME = "herkos"


def moved_from_old_name(path: Path) -> Path:
    """``path``, a ``…/sandro`` folder; its old ``…/herkos`` twin is renamed to it once."""
    old = path.with_name(OLD_NAME)
    if not path.exists() and old.is_dir() and not old.is_symlink():
        # On failure the old folder stays; Sandro starts with a new, empty one.
        with contextlib.suppress(OSError):
            old.rename(path)
    return path


def runtime_dir() -> Path:
    value = os.environ.get("XDG_RUNTIME_DIR")
    if not value or not os.path.isabs(value):
        raise ConfigError("XDG_RUNTIME_DIR is not set; Sandro needs a private runtime folder")
    return Path(value)


@dataclass(frozen=True)
class Config:
    allowed_roots: tuple[Path, ...] = field(
        default_factory=lambda: tuple(Path(p).expanduser() for p in DEFAULT_ALLOWED_ROOTS)
    )
    # Files outside the allowed folders that may only be read (R0).
    read_files: tuple[Path, ...] = ()
    bulk_threshold: int = DEFAULT_BULK_THRESHOLD
    confirm_timeout: float = DEFAULT_CONFIRM_TIMEOUT
    max_level: Level = LITE_MAX_LEVEL
    keros_model: str | None = DEFAULT_KEROS_MODEL  # None: off
    keros_budget: float = DEFAULT_KEROS_BUDGET
    state_dir: Path = field(
        default_factory=lambda: moved_from_old_name(
            _xdg("XDG_STATE_HOME", ".local/state") / "sandro"
        )
    )

    @property
    def journal_path(self) -> Path:
        return self.state_dir / "journal.jsonl"

    @property
    def backup_dir(self) -> Path:
        """Backups the files tool keeps for undo (retention: permissions.md 11)."""
        return self.state_dir / "backups" / "files"

    @property
    def grants_path(self) -> Path:
        return self.state_dir / "permissions.json"

    @property
    def folders_path(self) -> Path:
        """Folders the person let Gloxi use on request (``sandro.allow_folder``)."""
        return self.state_dir / "folders.json"

    def all_roots(self) -> tuple[Path, ...]:
        """``allowed_roots`` and the folders the person added later, each once."""
        from sandro.folders import FolderStore

        roots = list(self.allowed_roots)
        for folder in FolderStore(self.folders_path).folders():
            if folder not in roots:
                roots.append(folder)
        return tuple(roots)


def default_config_path() -> Path:
    return moved_from_old_name(_xdg("XDG_CONFIG_HOME", ".config") / "sandro") / "config.toml"


def socket_path() -> Path:
    # SANDRO_SOCKET: the system sandrod (/run/sandro/sandro.sock) for gloxid,
    # which has no session of its own (ADR 0025).
    value = os.environ.get("SANDRO_SOCKET")
    if value and os.path.isabs(value):
        return Path(value)
    return runtime_dir() / "vilna" / "sandro.sock"


def load_config(path: Path | None = None, *, home: Path | None = None) -> Config:
    """The settings at ``path``; with ``home``, ``~`` is that person's home, not ours."""
    path = path or default_config_path()
    try:
        with path.open("rb") as f:
            data = tomllib.load(f)
    except FileNotFoundError:
        if home is None:
            return Config()
        return Config(allowed_roots=tuple(expand_user(r, home) for r in DEFAULT_ALLOWED_ROOTS))
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise ConfigError(f"{path}: {e}") from None

    known = {
        "allowed_roots",
        "read_files",
        "bulk_threshold",
        "confirm_timeout",
        "keros_model",
        "keros_budget",
    }
    unknown = set(data) - known
    if unknown:
        raise ConfigError(f"{path}: unknown keys {sorted(unknown)}")
    kwargs: dict = {}
    if "allowed_roots" in data:
        roots = data["allowed_roots"]
        if not isinstance(roots, list) or not all(isinstance(r, str) and r for r in roots):
            raise ConfigError(f"{path}: allowed_roots must be a list of folders")
        expanded = tuple(expand_user(r, home) for r in roots)
        if not all(r.is_absolute() for r in expanded):
            raise ConfigError(f"{path}: allowed_roots must be absolute or start with ~")
        kwargs["allowed_roots"] = expanded
    if "read_files" in data:
        files = data["read_files"]
        if not isinstance(files, list) or not all(isinstance(f, str) and f for f in files):
            raise ConfigError(f"{path}: read_files must be a list of files")
        expanded = tuple(expand_user(f, home) for f in files)
        if not all(f.is_absolute() for f in expanded):
            raise ConfigError(f"{path}: read_files must be absolute or start with ~")
        kwargs["read_files"] = expanded
    if "bulk_threshold" in data:
        n = data["bulk_threshold"]
        if not isinstance(n, int) or isinstance(n, bool) or n < 1:
            raise ConfigError(f"{path}: bulk_threshold must be a positive integer")
        kwargs["bulk_threshold"] = n
    if "confirm_timeout" in data:
        t = data["confirm_timeout"]
        if not isinstance(t, int | float) or isinstance(t, bool) or not 1 <= t <= 3600:
            raise ConfigError(f"{path}: confirm_timeout must be 1-3600 seconds")
        kwargs["confirm_timeout"] = float(t)
    if "keros_model" in data:
        m = data["keros_model"]
        if m == "off":
            kwargs["keros_model"] = None
        else:
            from sandro.keros_model import require_loopback

            try:
                kwargs["keros_model"] = require_loopback(m) if isinstance(m, str) else None
            except ValueError as e:
                raise ConfigError(f"{path}: keros_model: {e}") from None
            if kwargs["keros_model"] is None:
                raise ConfigError(f'{path}: keros_model must be a URL or "off"')
    if "keros_budget" in data:
        b = data["keros_budget"]
        if not isinstance(b, int | float) or isinstance(b, bool) or not 1 <= b <= 300:
            raise ConfigError(f"{path}: keros_budget must be 1-300 seconds")
        kwargs["keros_budget"] = float(b)
    return Config(**kwargs)
