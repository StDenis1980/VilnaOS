# SPDX-License-Identifier: GPL-3.0-or-later
"""Turn one switch in ``config.toml`` on or off without disturbing the rest of the file.

The window "What Gloxi remembers about you" uses it for ``[memory] enabled``. The
file is edited as text so the person's comments and order stay; the result is
parsed before it is written, so a mistake here never leaves a broken config.
"""

from __future__ import annotations

import contextlib
import fcntl
import os
import re
import stat
import tempfile
import tomllib
from gettext import gettext as _
from pathlib import Path

from gloxi.config import ConfigError, config_path

_HEADER = re.compile(r"^\s*\[(?P<name>[^\[\]]+)\]\s*(#.*)?$")
_ARRAY_HEADER = re.compile(r"^\s*\[\[[^\[\]]+\]\]\s*(#.*)?$")
_IDENT = re.compile(r"^[A-Za-z0-9_-]+$")
_TABLE_IDENT = re.compile(r"^[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)*$")


def _split_value_and_comment(rhs: str) -> tuple[str, str]:
    """Split a TOML single-line value from any trailing ``# comment``."""
    in_quote: str | None = None
    escaped = False
    for idx, ch in enumerate(rhs):
        if in_quote == '"':
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_quote = None
        elif in_quote == "'":
            if ch == "'":
                in_quote = None
        elif ch in ('"', "'"):
            in_quote = ch
        elif ch == "#":
            value = rhs[:idx]
            ws_len = len(value) - len(value.rstrip(" \t"))
            split_at = idx - ws_len
            return rhs[:split_at], rhs[split_at:]
    return rhs.rstrip(" \t"), rhs[len(rhs.rstrip(" \t")) :]


def _advance_multiline(line: str, quote: str | None) -> str | None:
    """Track triple-quoted multiline TOML string state across lines."""
    i = 0
    n = len(line)
    in_single: str | None = None
    escaped = False
    while i < n:
        if quote is not None:
            if quote == '"""' and escaped:
                escaped = False
                i += 1
                continue
            if quote == '"""' and line[i] == "\\":
                escaped = True
                i += 1
                continue
            if line[i : i + 3] == quote:
                quote = None
                i += 3
                continue
            i += 1
        elif in_single is not None:
            if in_single == '"' and escaped:
                escaped = False
            elif in_single == '"' and line[i] == "\\":
                escaped = True
            elif line[i] == in_single:
                in_single = None
            i += 1
        else:
            if line[i] == "#":
                break
            if line[i : i + 3] in ('"""', "'''"):
                quote = line[i : i + 3]
                i += 3
                continue
            if line[i] in ('"', "'"):
                in_single = line[i]
            i += 1
    return quote


def _edit(text: str, table: str, key: str, value: bool) -> str:
    literal = "true" if value else "false"
    lines = text.splitlines()
    key_prefix = re.compile(rf"^(?P<head>\s*{re.escape(key)}\s*=\s*)(?P<rest>.*)$")
    in_table = False
    last_in_table = -1
    ml_quote: str | None = None
    for i, line in enumerate(lines):
        if ml_quote is not None:
            ml_quote = _advance_multiline(line, ml_quote)
            if in_table and line.strip():
                last_in_table = i
            continue
        if _ARRAY_HEADER.match(line):
            in_table = False
            continue
        header = _HEADER.match(line)
        if header:
            in_table = header.group("name").strip() == table
            if in_table:
                last_in_table = i
            continue
        if in_table:
            hit = key_prefix.match(line)
            if hit:
                _, tail = _split_value_and_comment(hit.group("rest"))
                lines[i] = f"{hit.group('head')}{literal}{tail}"
                return "\n".join(lines) + "\n"
            if line.strip():
                last_in_table = i
        ml_quote = _advance_multiline(line, ml_quote)
    new = f"{key} = {literal}"
    if last_in_table >= 0:
        lines.insert(last_in_table + 1, new)
    else:
        if lines and lines[-1].strip():
            lines.append("")
        lines += [f"[{table}]", new]
    return "\n".join(lines) + "\n"


def _read_regular_nofollow(path: Path) -> str:
    """Read ``path`` as UTF-8 if it exists, refusing symlinks and non-regular files."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return ""
    except OSError as exc:
        raise ConfigError(_("cannot read {path}: {reason}").format(path=path, reason=exc)) from exc
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise ConfigError(_("cannot change {path}: not a regular file").format(path=path))
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
        with os.fdopen(fd, "r", encoding="utf-8") as handle:
            return handle.read()
    except (OSError, ValueError) as exc:
        raise ConfigError(_("cannot read {path}: {reason}").format(path=path, reason=exc)) from exc


@contextlib.contextmanager
def _file_lock(path: Path):
    lock_path = path.parent / f".{path.name}.lock"
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(lock_path, flags, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        with contextlib.suppress(OSError):
            fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def set_flag(table: str, key: str, value: bool, path: Path | None = None) -> None:
    """Set ``[table] key = value`` in the config file, creating it if needed."""
    if not isinstance(table, str) or not _TABLE_IDENT.match(table):
        raise ConfigError(_("invalid config table name: {table}").format(table=repr(table)))
    if not isinstance(key, str) or not _IDENT.match(key):
        raise ConfigError(_("invalid config key name: {key}").format(key=repr(key)))
    if not isinstance(value, bool):
        raise ConfigError(_("expected true or false, got {value}").format(value=repr(value)))

    path = config_path() if path is None else path
    # Reject symlinks and non-regular files before touching the parent directory.
    _read_regular_nofollow(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with _file_lock(path):
            old = _read_regular_nofollow(path)
            new = _edit(old, table, key, value)
            try:
                tomllib.loads(new)
            except (ValueError, RecursionError) as exc:
                raise ConfigError(
                    _("cannot change {path}: {reason}").format(path=path, reason=exc)
                ) from exc
            fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".config-")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(new)
                os.replace(tmp, path)
            except BaseException:
                Path(tmp).unlink(missing_ok=True)
                raise
    except ConfigError:
        raise
    except OSError as exc:
        raise ConfigError(_("cannot write {path}: {reason}").format(path=path, reason=exc)) from exc
