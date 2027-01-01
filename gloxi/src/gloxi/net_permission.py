# SPDX-License-Identifier: GPL-3.0-or-later
"""Once-per-session permission for live internet data (D144, ADR 0025 §3).

A session is one appearance of gloxid for a person (their uid), not a window.
The grant does not transfer between people and does not survive a service
restart. Revocation is one call. A log records when and what was allowed.

State of a grant: ``granted_at``, ``expires`` (the end of the session or a
TTL, never more than eight hours) and ``scope`` (``web``, ``weather``,
``news`` or ``all``).

This module does not open the network and does not call the security layer.
New behaviour in Gloxi is behind a flag that is off by default
(``GLOXI_NETWORK_SESSION_PERMISSION`` / ``VILNA_NETWORK_SESSION_PERMISSION``,
or ``[network] session_permission``).
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import math
import os
import secrets
import threading
import time
import tomllib
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from gettext import gettext as _
from pathlib import Path
from typing import Any, Protocol

SCOPES = ("web", "weather", "news", "all")
MAX_TTL_SECONDS = 8 * 3600
FIRST_UID = 1000
LAST_UID = 59999
FORMAT_VERSION = 1
MAX_FILE_BYTES = 1_048_576
MAX_LOG_BYTES = 2_097_152
MAX_LOG_ENTRIES = 1000
FLAG_ENV = ("GLOXI_NETWORK_SESSION_PERMISSION", "VILNA_NETWORK_SESSION_PERMISSION")
TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
FALSE_VALUES = frozenset({"0", "false", "no", "off", ""})

SESSION_NAME = "session.json"
GRANT_NAME = "grant.json"
LOG_NAME = "log.json"
LOCK_NAME = "lock"

NO_DATA = _("No data.")
NO_PERMISSION = _("No data. Internet access is not allowed for this session.")

_SCOPE_ALLOWED = {
    "web": _("Internet access for web search was allowed."),
    "weather": _("Internet access for weather was allowed."),
    "news": _("Internet access for news was allowed."),
    "all": _("Internet access was allowed for this session."),
}
_REVOKED = _("The internet permission was withdrawn.")


class Clock(Protocol):
    def monotonic(self) -> float: ...

    def wall(self) -> float: ...


class SystemClock:
    """The clocks of this process."""

    def monotonic(self) -> float:
        return time.monotonic()

    def wall(self) -> float:
        return time.time()


class PermissionError_(Exception):
    """The store cannot be used (a symlink, a directory that is not a directory)."""


# The name PermissionError is taken by the built-in.
StoreError = PermissionError_


@dataclass(frozen=True)
class Grant:
    """One permission as the caller sees it."""

    granted_at: float
    expires: float
    scope: str
    uid: int
    session: str

    def covers(self, scope: str) -> bool:
        return covers(self.scope, scope)


@dataclass(frozen=True)
class LogEntry:
    """One line of the journal: when and what was allowed or withdrawn."""

    at: float
    action: str
    uid: int
    scope: str
    session: str
    expires: float | None = None
    text: str = ""

    def as_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "at": self.at,
            "action": self.action,
            "uid": self.uid,
            "scope": self.scope,
            "session": self.session,
            "text": self.text,
        }
        if self.expires is not None:
            data["expires"] = self.expires
        return data


def covers(granted: str, needed: str) -> bool:
    """Whether a grant of ``granted`` is enough for a request of ``needed``."""
    if type(granted) is not str or type(needed) is not str:
        return False
    if granted not in SCOPES or needed not in SCOPES:
        return False
    if granted == "all":
        return True
    return granted == needed


def no_permission_result() -> dict[str, Any]:
    """What a live-data tool returns when this session has no grant."""
    return {
        "available": False,
        "reason": "no_permission",
        "message": NO_PERMISSION,
    }


def no_data_result(reason: str = "no_permission") -> dict[str, Any]:
    """An honest 'no data' result; nothing is invented."""
    message = NO_PERMISSION if reason == "no_permission" else NO_DATA
    return {"available": False, "reason": reason, "message": message}


def check_uid(uid: object) -> int:
    """A person's uid, the same range as ``gloxi.network.Network``."""
    if type(uid) is not int or not FIRST_UID <= uid <= LAST_UID:
        raise ValueError(f"not a person's uid: {uid}")
    return uid


def check_scope(scope: object) -> str:
    if type(scope) is not str or scope not in SCOPES:
        raise ValueError(f"scope must be one of {', '.join(SCOPES)}, got {scope!r}")
    return scope


def cap_ttl(ttl: object | None) -> float:
    """A TTL in seconds, at most eight hours. ``None`` means the end of the session."""
    if ttl is None:
        return float(MAX_TTL_SECONDS)
    if isinstance(ttl, bool) or not isinstance(ttl, int | float):
        raise ValueError(f"ttl must be a number of seconds, got {ttl!r}")
    value = float(ttl)
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"ttl must be a positive number of seconds, got {ttl!r}")
    return min(value, float(MAX_TTL_SECONDS))


def session_permission_enabled(
    env: Mapping[str, str] | None = None,
    *,
    config_value: bool | None = None,
    config_text: str | None = None,
) -> bool:
    """Whether Gloxi should use the session grant. Off when unset or broken."""
    found = _env_flag(os.environ if env is None else env, FLAG_ENV)
    if found is not None:
        return found
    if isinstance(config_value, bool):
        return config_value
    table = _network_table(config_text)
    raw = table.get("session_permission")
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        text = raw.strip().casefold()
        return text in TRUE_VALUES
    return False


def default_state_dir(
    uid: int,
    env: Mapping[str, str] | None = None,
    *,
    parent: Path | None = None,
) -> Path:
    """Where one person's grant files live, under a parent the caller chose.

    This never writes. It does not pick ``/var/lib/gloxi`` on its own: the
    caller (gloxid) passes the service state directory.
    """
    check_uid(uid)
    if parent is None:
        mapping = os.environ if env is None else env
        raw = mapping.get("GLOXI_STATE_DIRECTORY") or mapping.get("STATE_DIRECTORY")
        if raw:
            parent = Path(raw)
        else:
            base = mapping.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
            parent = Path(base) / "gloxi"
    return Path(parent) / "net_permission" / str(uid)


def _env_flag(env: Mapping[str, str], names: tuple[str, ...]) -> bool | None:
    for name in names:
        if name not in env:
            continue
        text = str(env[name]).strip().casefold()
        return text in TRUE_VALUES
    return None


def _network_table(config_text: str | None) -> dict[str, Any]:
    if not config_text:
        return {}
    try:
        data = tomllib.loads(config_text)
    except (tomllib.TOMLDecodeError, ValueError, RecursionError, MemoryError):
        return {}
    if not isinstance(data, dict):
        return {}
    table = data.get("network")
    return table if isinstance(table, dict) else {}


@dataclass
class _Record:
    granted_at: float
    granted_mono: float
    expires: float
    ttl: float
    scope: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "granted_at": self.granted_at,
            "granted_mono": self.granted_mono,
            "expires": self.expires,
            "ttl": self.ttl,
            "scope": self.scope,
        }


class NetPermission:
    """The session grant for one person, in memory and optionally on disk."""

    def __init__(
        self,
        uid: int,
        *,
        directory: Path | str | None = None,
        clock: Clock | None = None,
    ) -> None:
        self.uid = check_uid(uid)
        self.clock: Clock = clock if clock is not None else SystemClock()
        self.session = secrets.token_hex(16)
        self._lock = threading.RLock()
        self._records: dict[str, _Record] = {}
        self._log: list[LogEntry] = []
        self._expired: set[str] = set()
        self._dir: Path | None = None
        if directory is not None:
            self._dir = _person_dir(Path(directory), self.uid)
            with self._locked():
                self._start_session()

    def grant(self, scope: str, ttl: float | int | None = None) -> Grant:
        """Allow ``scope`` until the TTL or the end of this session (≤ 8 hours)."""
        needed = check_scope(scope)
        seconds = cap_ttl(ttl)
        with self._locked():
            self._reload()
            if not self._same_session():
                # A stale handle must not overwrite the live session's grant.
                raise StoreError("this session has ended")
            now_wall = self.clock.wall()
            now_mono = self.clock.monotonic()
            record = _Record(
                granted_at=now_wall,
                granted_mono=now_mono,
                expires=now_wall + seconds,
                ttl=seconds,
                scope=needed,
            )
            self._records[needed] = record
            self._expired.discard(needed)
            grant = self._public(record)
            self._append_log(
                LogEntry(
                    at=now_wall,
                    action="granted",
                    uid=self.uid,
                    scope=needed,
                    session=self.session,
                    expires=record.expires,
                    text=_SCOPE_ALLOWED[needed],
                )
            )
            self._save()
            return grant

    def allowed(self, scope: str) -> bool:
        """Whether this session still has a grant that covers ``scope``."""
        needed = check_scope(scope)
        with self._locked():
            self._reload()
            return self._current(needed) is not None

    def current(self, scope: str | None = None) -> Grant | None:
        """The live grant that covers ``scope``, or any live grant if omitted."""
        needed = check_scope(scope) if scope is not None else None
        with self._locked():
            self._reload()
            if needed is not None:
                record = self._current(needed)
                return self._public(record) if record is not None else None
            for name in SCOPES:
                record = self._records.get(name)
                if record is not None and self._alive(record):
                    return self._public(record)
            return None

    def grants(self) -> tuple[Grant, ...]:
        """Every live grant in this session."""
        with self._locked():
            self._reload()
            out: list[Grant] = []
            for name in SCOPES:
                record = self._records.get(name)
                if record is not None and self._alive(record):
                    out.append(self._public(record))
            return tuple(out)

    def revoke(self) -> bool:
        """Withdraw every grant of this person in this session. One call."""
        with self._locked():
            self._reload()
            if not self._records:
                return False
            now_wall = self.clock.wall()
            withdrawn = list(self._records.values())
            self._records.clear()
            self._expired.clear()
            for record in withdrawn:
                self._append_log(
                    LogEntry(
                        at=now_wall,
                        action="revoked",
                        uid=self.uid,
                        scope=record.scope,
                        session=self.session,
                        expires=record.expires,
                        text=_REVOKED,
                    )
                )
            self._save()
            return True

    def log(self) -> tuple[LogEntry, ...]:
        """When and what was allowed (and withdrawn), including earlier sessions."""
        with self._locked():
            self._reload_log_only()
            return tuple(self._log)

    def _public(self, record: _Record) -> Grant:
        return Grant(
            granted_at=record.granted_at,
            expires=record.expires,
            scope=record.scope,
            uid=self.uid,
            session=self.session,
        )

    def _current(self, needed: str) -> _Record | None:
        for name in ("all", needed) if needed != "all" else ("all",):
            record = self._records.get(name)
            if record is not None and self._alive(record) and covers(record.scope, needed):
                return record
        # A specific grant never satisfies a request for "all", already handled.
        if needed == "all":
            return None
        record = self._records.get(needed)
        if record is not None and self._alive(record):
            return record
        return None

    def _alive(self, record: _Record) -> bool:
        now_wall = self.clock.wall()
        now_mono = self.clock.monotonic()
        if not self._same_session():
            return False
        if now_wall < record.granted_at:
            return False
        if now_wall >= record.expires:
            return False
        if now_mono < record.granted_mono:
            return False
        elapsed = now_mono - record.granted_mono
        return elapsed < record.ttl

    def _same_session(self) -> bool:
        if self._dir is None:
            return True
        data = _read_json(self._dir / SESSION_NAME, MAX_FILE_BYTES)
        if not isinstance(data, dict):
            return False
        return data.get("uid") == self.uid and data.get("session") == self.session

    def _start_session(self) -> None:
        assert self._dir is not None
        existing_log = _load_log(self._dir / LOG_NAME, self.uid)
        self._log = existing_log
        self._records = {}
        self._expired = set()
        self._write_json(
            self._dir / SESSION_NAME,
            {"version": FORMAT_VERSION, "uid": self.uid, "session": self.session},
        )
        self._write_json(self._dir / GRANT_NAME, self._grant_payload())
        # The log of earlier appearances is kept; it is a journal, not a grant.

    def _reload(self) -> None:
        if self._dir is None:
            self._drop_dead()
            return
        if not self._same_session():
            self._records = {}
            self._expired = set()
            self._reload_log_only()
            return
        payload = _read_json(self._dir / GRANT_NAME, MAX_FILE_BYTES)
        records = _records_from_payload(payload, self.uid, self.session)
        if records is None:
            self._records = {}
        else:
            self._records = records
        self._drop_dead()
        self._reload_log_only()

    def _reload_log_only(self) -> None:
        if self._dir is None:
            return
        loaded = _load_log(self._dir / LOG_NAME, self.uid)
        # Keep anything we just appended in this process if the file is damaged.
        if loaded:
            self._log = loaded
        elif not (self._dir / LOG_NAME).exists():
            self._log = []

    def _drop_dead(self) -> bool:
        dead = [name for name, record in self._records.items() if not self._alive(record)]
        for name in dead:
            self._records.pop(name, None)
        if dead and self._dir is not None:
            # Once observed as expired, the grant must not come back from disk
            # if the wall clock later jumps backward.
            self._write_json(self._dir / GRANT_NAME, self._grant_payload())
        return bool(dead)

    def _append_log(self, entry: LogEntry) -> None:
        self._log.append(entry)
        if len(self._log) > MAX_LOG_ENTRIES:
            self._log = self._log[-MAX_LOG_ENTRIES:]

    def _grant_payload(self) -> dict[str, Any]:
        return {
            "version": FORMAT_VERSION,
            "uid": self.uid,
            "session": self.session,
            "grants": [record.as_dict() for record in self._records.values()],
        }

    def _save(self) -> None:
        if self._dir is None:
            return
        self._write_json(self._dir / GRANT_NAME, self._grant_payload())
        self._write_json(
            self._dir / LOG_NAME,
            {
                "version": FORMAT_VERSION,
                "uid": self.uid,
                "entries": [entry.as_dict() for entry in self._log],
            },
        )

    def _write_json(self, path: Path, payload: dict[str, Any]) -> None:
        _write_json_atomic(path, payload)

    @contextlib.contextmanager
    def _locked(self) -> Iterator[None]:
        with self._lock:
            if self._dir is None:
                yield
                return
            lock_path = self._dir / LOCK_NAME
            fd = _open_lock(lock_path)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                yield
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
                os.close(fd)


def _person_dir(parent: Path, uid: int) -> Path:
    if parent.exists() and (parent.is_symlink() or not parent.is_dir()):
        raise StoreError("directory must be a real directory")
    parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if parent.is_symlink() or not parent.is_dir():
        raise StoreError("directory must be a real directory")
    path = parent / str(uid)
    if path.is_symlink():
        raise StoreError("directory must be a real directory")
    if path.exists() and not path.is_dir():
        raise StoreError("directory must be a real directory")
    path.mkdir(mode=0o700, exist_ok=True)
    if path.is_symlink() or not path.is_dir():
        raise StoreError("directory must be a real directory")
    return path


def _open_lock(path: Path) -> int:
    try:
        return os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    except OSError as exc:
        raise StoreError(f"cannot lock the permission store: {exc}") from exc


def _read_json(path: Path, limit: int) -> dict[str, Any] | None:
    try:
        if path.is_symlink():
            return None
        if not path.exists():
            return None
        if not path.is_file():
            return None
        size = path.stat().st_size
        if size > limit:
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError, RecursionError, MemoryError):
        return None
    return data if isinstance(data, dict) else None


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise StoreError("permission file must be a regular file")
    tmp = path.with_name(path.name + ".tmp")
    if tmp.is_symlink():
        raise StoreError("permission file must be a regular file")
    with contextlib.suppress(FileNotFoundError):
        if tmp.is_file() and not tmp.is_symlink():
            tmp.unlink()
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        fd = os.open(tmp, flags, 0o600)
    except OSError as exc:
        raise StoreError(f"cannot write the permission store: {exc}") from exc
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
        os.chmod(path, 0o600)
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _records_from_payload(
    payload: dict[str, Any] | None, uid: int, session: str
) -> dict[str, _Record] | None:
    if not isinstance(payload, dict):
        return None
    if payload.get("version") != FORMAT_VERSION:
        return None
    if payload.get("uid") != uid or payload.get("session") != session:
        return None
    raw = payload.get("grants")
    if not isinstance(raw, list):
        return None
    out: dict[str, _Record] = {}
    for item in raw:
        record = _record_from_item(item)
        if record is None:
            return None
        out[record.scope] = record
    return out


def _record_from_item(item: object) -> _Record | None:
    if not isinstance(item, dict):
        return None
    try:
        scope = check_scope(item.get("scope"))
        granted_at = _finite_float(item.get("granted_at"))
        granted_mono = _finite_float(item.get("granted_mono"))
        expires = _finite_float(item.get("expires"))
        ttl = _finite_float(item.get("ttl"))
    except (TypeError, ValueError):
        return None
    if ttl <= 0 or ttl > MAX_TTL_SECONDS:
        return None
    if expires < granted_at:
        return None
    return _Record(
        granted_at=granted_at,
        granted_mono=granted_mono,
        expires=expires,
        ttl=ttl,
        scope=scope,
    )


def _finite_float(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError("not a number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("not finite")
    return number


def _load_log(path: Path, uid: int) -> list[LogEntry]:
    data = _read_json(path, MAX_LOG_BYTES)
    if not isinstance(data, dict) or data.get("uid") != uid:
        return []
    raw = data.get("entries")
    if not isinstance(raw, list):
        return []
    out: list[LogEntry] = []
    for item in raw:
        entry = _entry_from_item(item, uid)
        if entry is not None:
            out.append(entry)
        if len(out) >= MAX_LOG_ENTRIES:
            break
    return out


def _entry_from_item(item: object, uid: int) -> LogEntry | None:
    if not isinstance(item, dict):
        return None
    try:
        at = _finite_float(item.get("at"))
        action = item.get("action")
        scope = item.get("scope")
        session = item.get("session")
        text = item.get("text") or ""
    except (TypeError, ValueError):
        return None
    if action not in ("granted", "revoked") or not isinstance(scope, str) or scope not in SCOPES:
        return None
    if not isinstance(session, str) or not session or not isinstance(text, str):
        return None
    if item.get("uid") not in (None, uid):
        return None
    expires = None
    if "expires" in item:
        try:
            expires = _finite_float(item.get("expires"))
        except (TypeError, ValueError):
            expires = None
    return LogEntry(
        at=at,
        action=action,
        uid=uid,
        scope=scope,
        session=session,
        expires=expires,
        text=text,
    )
