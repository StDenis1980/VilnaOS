# SPDX-License-Identifier: GPL-3.0-or-later
"""What Vilna installed from .deb files, and the log of what it did.

``~/.local/share/vilna-deb/installed.json`` lists the programs with the
files Vilna wrote for each of them; ``~/.local/state/vilna-deb/log.jsonl``
gets a line for every installation, update and removal (English, for
people who look and for error reports). A broken file is read as empty and
kept aside, never a crash.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import fcntl
import json
import os
from collections.abc import Iterator
from pathlib import Path

VERSION = 1


def data_dir(env: dict[str, str] | None = None) -> Path:
    env = dict(os.environ) if env is None else env
    home = Path(env.get("HOME") or os.path.expanduser("~"))
    return Path(env.get("XDG_DATA_HOME") or home / ".local" / "share") / "vilna-deb"


def state_dir(env: dict[str, str] | None = None) -> Path:
    env = dict(os.environ) if env is None else env
    home = Path(env.get("HOME") or os.path.expanduser("~"))
    return Path(env.get("XDG_STATE_HOME") or home / ".local" / "state") / "vilna-deb"


def cache_dir(env: dict[str, str] | None = None) -> Path:
    env = dict(os.environ) if env is None else env
    home = Path(env.get("HOME") or os.path.expanduser("~"))
    return Path(env.get("XDG_CACHE_HOME") or home / ".cache") / "vilna-deb"


def now() -> str:
    return dt.datetime.now(dt.UTC).replace(microsecond=0).isoformat()


class Records:
    def __init__(self, folder: Path, log_folder: Path) -> None:
        self.path = folder / "installed.json"
        self.log_path = log_folder / "log.jsonl"
        self.lock_path = log_folder / "lock"

    def load(self) -> dict[str, dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            with contextlib.suppress(OSError):
                self.path.replace(self.path.with_suffix(".broken"))
            return {}
        packages = data.get("packages") if isinstance(data, dict) else None
        if not isinstance(packages, dict):
            return {}
        return {k: v for k, v in packages.items() if isinstance(v, dict)}

    def save(self, packages: dict[str, dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        body = {"version": VERSION, "packages": packages}
        tmp.write_text(json.dumps(body, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self.path)

    def log(self, event: str, **fields: object) -> None:
        with contextlib.suppress(OSError):
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            line = json.dumps({"time": now(), "event": event, **fields}, ensure_ascii=False)
            with self.log_path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")

    @contextlib.contextmanager
    def locked(self) -> Iterator[bool]:
        """One change at a time; yields False when another one is running."""
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        with self.lock_path.open("a") as fh:
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                yield False
                return
            try:
                yield True
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)
