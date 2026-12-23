# SPDX-License-Identifier: GPL-3.0-or-later
"""The keys of the programs that may use Gloxi (ADR 0016, option A).

Each program the person lets in (a code editor, say) gets its own key, shown
once. Gloxi keeps only the SHA-256 of a key, so the file holds nothing a program
could use; a key is taken back by its program's name. The file lives beside the
config, and only its owner can read or write it.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import tempfile
from dataclasses import dataclass
from datetime import date
from pathlib import Path

# A recognisable start, so a key pasted somewhere it should not be is easy to find.
PREFIX = "gloxi-"
MAX_NAME = 60


class AppKeyError(Exception):
    """A key could not be added, found or written; the message is for the person."""


@dataclass(frozen=True)
class AppKey:
    name: str
    sha256: str
    created: str  # ISO date


def keys_path(env: dict[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    base = env.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "gloxi" / "app-keys.json"


def _digest(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _clean_name(name: str) -> str:
    name = " ".join(str(name).split())
    if not name:
        raise AppKeyError("the program needs a name, for example VS Code")
    if len(name) > MAX_NAME:
        raise AppKeyError(f"the name is longer than {MAX_NAME} characters")
    return name


class KeyStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = keys_path() if path is None else path

    def load(self) -> list[AppKey]:
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return []
        except OSError as exc:
            raise AppKeyError(f"cannot read {self.path}: {exc}") from exc
        try:
            data = json.loads(raw)
            return [
                AppKey(str(item["name"]), str(item["sha256"]), str(item.get("created", "")))
                for item in data.get("keys", [])
            ]
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            raise AppKeyError(f"{self.path} is damaged: {exc}") from exc

    def _save(self, keys: list[AppKey]) -> None:
        folder = self.path.parent
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        data = {"keys": [k.__dict__ for k in keys]}
        fd, name = tempfile.mkstemp(prefix=".app-keys-", dir=folder)  # mode 0600
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
                f.write("\n")
            os.replace(name, self.path)
        except BaseException:
            Path(name).unlink(missing_ok=True)
            raise

    def add(self, name: str, *, today: date | None = None) -> str:
        """A new key for ``name``, returned once; the store keeps only its hash."""
        name = _clean_name(name)
        keys = self.load()
        if any(k.name.casefold() == name.casefold() for k in keys):
            raise AppKeyError(f"{name} already has a key; revoke it first to make a new one")
        key = PREFIX + secrets.token_urlsafe(32)
        created = (today or date.today()).isoformat()
        self._save([*keys, AppKey(name, _digest(key), created)])
        return key

    def revoke(self, name: str) -> bool:
        keys = self.load()
        kept = [k for k in keys if k.name.casefold() != _clean_name(name).casefold()]
        if len(kept) == len(keys):
            return False
        self._save(kept)
        return True

    def who(self, key: str) -> str | None:
        """The program that owns ``key``, or None. Read afresh, so a revoke counts at once."""
        if not key.startswith(PREFIX):
            return None
        digest = _digest(key)
        try:
            keys = self.load()
        except AppKeyError:
            return None
        found = None
        for k in keys:
            # Compare every entry the same way, so timing does not tell which one is close.
            if hmac.compare_digest(k.sha256, digest):
                found = k.name
        return found
