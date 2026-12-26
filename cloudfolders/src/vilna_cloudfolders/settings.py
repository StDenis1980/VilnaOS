# SPDX-License-Identifier: GPL-3.0-or-later
"""What the person chose in «Хмарні теки»: accounts, folders and their modes (ADR 0036).

Kept in ``$XDG_CONFIG_HOME/vilna-cloud-folders/settings.json``. Everything the two
programs read (the ``onedrive`` config and ``sync_list``, the ``rclone mount``
arguments) is generated from this file by :mod:`vilna_cloudfolders.plan`; nothing
here is read back from them.

A folder is a path inside the cloud account, relative to its root, with ``/`` between
the parts (``Documents/Work``). Its mode:

- ``local``  «Тримати на пристрої»: a full copy on the device (the ``onedrive`` client);
- ``ondemand`` «На вимогу»: seen through ``rclone mount``, downloaded when opened;
- ``off``    «Не синхронізувати»: neither.

A folder that is not listed takes the mode of the nearest listed folder above it, and
the root of the account is ``ondemand``.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

MODES = ("local", "ondemand", "off")
KINDS = ("onedrive",)
# Kinds that will come later (ADR 0036, 8): refused with a clear message, not a crash.
LATER_KINDS = ("vilna",)
BUILD_DIRS = ("node_modules", "target", ".venv", "__pycache__", ".gradle")
DEFAULT_CACHE_GB = 30
MIN_CACHE_GB = 1
MAX_CACHE_GB = 2000
MAX_FOLDERS = 500
MAX_PATH = 1024
MAX_NAME = 64
ACCOUNT_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
# Characters the two programs read as patterns: sync_list takes * as a wildcard and has
# no escape, so a folder whose name holds one could select other folders.
PATTERN_CHARS = set("*?[]{}\\")


APP_ID_RE = re.compile(r"^[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$")


class SettingsError(ValueError):
    """A value the person or Gloxi gave that cannot be used; the message says why."""


def config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "vilna-cloud-folders"


def cache_root() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "vilna-cloud-folders"


def clean_folder(path: Any) -> str:
    """A folder path inside the account in one spelling, or :class:`SettingsError`."""
    if not isinstance(path, str):
        raise SettingsError("a folder must be text")
    if len(path) > MAX_PATH:
        raise SettingsError(f"a folder path must be at most {MAX_PATH} characters")
    if any(ord(c) < 0x20 or ord(c) == 0x7F for c in path):
        raise SettingsError("a folder path must not contain control characters")
    parts = [p for p in path.strip("/").split("/") if p != ""]
    if not parts:
        raise SettingsError("choose a folder, not the whole account")
    for part in parts:
        if part in (".", ".."):
            raise SettingsError("a folder path must not contain . or ..")
        if PATTERN_CHARS & set(part):
            raise SettingsError("folder names with * ? [ ] { } or \\ are not supported yet")
        if part != part.strip():
            raise SettingsError("a folder name must not start or end with a space")
    return "/".join(parts)


def is_inside(child: str, parent: str) -> bool:
    return child == parent or child.startswith(parent + "/")


@dataclass
class Account:
    id: str
    kind: str = "onedrive"
    name: str = "OneDrive"
    # Where the folders kept on the device live, and where the cloud is seen on demand.
    sync_dir: str = "~/OneDrive"
    mount_dir: str = "~/Хмара/OneDrive"
    cache_limit_gb: int = DEFAULT_CACHE_GB
    skip_build_dirs: bool = True
    paused: bool = False
    folders: dict[str, str] = field(default_factory=dict)
    # Vilna's Microsoft application id the account signed in with ("" = the programs'
    # own sign-in); onedrive must use the same id as the token it was given.
    app_id: str = ""

    def mode_of(self, folder: str) -> str:
        """The mode a folder actually has: its own, or that of the nearest listed parent."""
        best, depth = "ondemand", -1
        for listed, mode in self.folders.items():
            if is_inside(folder, listed) and listed.count("/") > depth:
                best, depth = mode, listed.count("/")
        return best

    def local_folders(self) -> list[str]:
        return sorted(f for f, m in self.folders.items() if m == "local")

    def sync_path(self) -> Path:
        return Path(os.path.expanduser(self.sync_dir))

    def mount_path(self) -> Path:
        return Path(os.path.expanduser(self.mount_dir))

    def confdir(self) -> Path:
        """The ``onedrive --confdir`` of this account: ours, never ``~/.config/onedrive``."""
        return config_dir() / "accounts" / self.id / "onedrive"

    def cache_dir(self) -> Path:
        return cache_root() / self.id


def check_account(account: Account) -> Account:
    if not isinstance(account.id, str) or not ACCOUNT_ID.match(account.id):
        raise SettingsError("an account id is 1-32 small Latin letters, digits or -")
    if account.kind in LATER_KINDS:
        raise SettingsError(f"accounts of kind '{account.kind}' are not available yet")
    if account.kind not in KINDS:
        raise SettingsError(f"unknown account kind '{account.kind}'")
    if not isinstance(account.name, str) or not 0 < len(account.name) <= MAX_NAME:
        raise SettingsError(f"an account name is 1-{MAX_NAME} characters")
    if any(ord(c) < 0x20 or ord(c) == 0x7F for c in account.name):
        raise SettingsError("an account name must not contain control characters")
    for attr in ("sync_dir", "mount_dir"):
        value = getattr(account, attr)
        if not isinstance(value, str) or not (value.startswith("/") or value.startswith("~/")):
            raise SettingsError(f"'{attr}' must be an absolute folder")
        if any(ord(c) < 0x20 for c in value) or len(value) > MAX_PATH:
            raise SettingsError(f"'{attr}' is not a valid folder")
    sync, mount = account.sync_path(), account.mount_path()
    if sync == mount or sync in mount.parents or mount in sync.parents:
        raise SettingsError("the folder on the device and the on-demand folder must not overlap")
    if (
        isinstance(account.cache_limit_gb, bool)
        or not isinstance(account.cache_limit_gb, int)
        or not MIN_CACHE_GB <= account.cache_limit_gb <= MAX_CACHE_GB
    ):
        raise SettingsError(f"the cache limit is {MIN_CACHE_GB}-{MAX_CACHE_GB} GB")
    if not isinstance(account.folders, dict) or len(account.folders) > MAX_FOLDERS:
        raise SettingsError(f"at most {MAX_FOLDERS} folders")
    folders = {}
    for folder, mode in account.folders.items():
        if mode not in MODES:
            raise SettingsError(f"a mode is one of {list(MODES)}")
        folders[clean_folder(folder)] = mode
    account.folders = folders
    if not isinstance(account.app_id, str) or (
        account.app_id and not APP_ID_RE.match(account.app_id)
    ):
        raise SettingsError("the application id is not valid")
    account.skip_build_dirs = bool(account.skip_build_dirs)
    account.paused = bool(account.paused)
    return account


@dataclass
class Settings:
    accounts: list[Account] = field(default_factory=list)

    def get(self, account_id: str | None) -> Account:
        if account_id is None:
            if len(self.accounts) == 1:
                return self.accounts[0]
            if not self.accounts:
                raise SettingsError("no cloud account yet: add one first")
            raise SettingsError("several accounts: say which one")
        for account in self.accounts:
            if account.id == account_id:
                return account
        raise SettingsError(f"no account '{account_id}'")

    def to_json(self) -> dict[str, Any]:
        return {"version": 1, "accounts": [asdict(a) for a in self.accounts]}


def from_json(data: Any) -> Settings:
    if not isinstance(data, dict) or not isinstance(data.get("accounts", []), list):
        raise SettingsError("the settings file is damaged")
    known = set(Account.__dataclass_fields__)
    accounts = []
    for raw in data.get("accounts", []):
        if not isinstance(raw, dict) or "id" not in raw:
            raise SettingsError("the settings file is damaged")
        accounts.append(check_account(Account(**{k: v for k, v in raw.items() if k in known})))
    ids = [a.id for a in accounts]
    if len(ids) != len(set(ids)):
        raise SettingsError("the settings file is damaged: an account is listed twice")
    return Settings(accounts)


def settings_path() -> Path:
    return config_dir() / "settings.json"


def load(path: Path | None = None) -> Settings:
    path = path or settings_path()
    try:
        if path.exists() and not path.is_file():
            raise SettingsError("the settings file is not a regular file")
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return Settings()
    try:
        return from_json(json.loads(text))
    except (ValueError, TypeError, RecursionError) as e:
        raise SettingsError(f"the settings file is damaged: {e}") from None


def write_private(path: Path, text: str) -> None:
    """Write a file atomically, readable by the person only."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def save(settings: Settings, path: Path | None = None) -> None:
    write_private(
        path or settings_path(), json.dumps(settings.to_json(), ensure_ascii=False, indent=2) + "\n"
    )
