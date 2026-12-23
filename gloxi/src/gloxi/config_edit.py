# SPDX-License-Identifier: GPL-3.0-or-later
"""Turn one switch in ``config.toml`` on or off without disturbing the rest of the file.

The window "What Gloxi remembers about you" uses it for ``[memory] enabled``. The
file is edited as text so the person's comments and order stay; the result is
parsed before it is written, so a mistake here never leaves a broken config.
"""

from __future__ import annotations

import os
import re
import tempfile
import tomllib
from gettext import gettext as _
from pathlib import Path

from gloxi.config import ConfigError, config_path

_HEADER = re.compile(r"^\s*\[(?P<name>[^\[\]]+)\]\s*(#.*)?$")


def _edit(text: str, table: str, key: str, value: bool) -> str:
    literal = "true" if value else "false"
    lines = text.splitlines()
    key_line = re.compile(rf"^(?P<head>\s*{re.escape(key)}\s*=\s*)[^#\s]+(?P<tail>.*)$")
    in_table = False
    last_in_table = -1
    for i, line in enumerate(lines):
        header = _HEADER.match(line)
        if header:
            in_table = header.group("name").strip() == table
            if in_table:
                last_in_table = i
            continue
        if in_table:
            hit = key_line.match(line)
            if hit:
                lines[i] = f"{hit.group('head')}{literal}{hit.group('tail')}"
                return "\n".join(lines) + "\n"
            if line.strip():
                last_in_table = i
    new = f"{key} = {literal}"
    if last_in_table >= 0:
        lines.insert(last_in_table + 1, new)
    else:
        if lines and lines[-1].strip():
            lines.append("")
        lines += [f"[{table}]", new]
    return "\n".join(lines) + "\n"


def set_flag(table: str, key: str, value: bool, path: Path | None = None) -> None:
    """Set ``[table] key = value`` in the config file, creating it if needed."""
    path = config_path() if path is None else path
    try:
        old = path.read_text(encoding="utf-8") if path.is_file() else ""
    except (OSError, ValueError) as exc:
        raise ConfigError(_("cannot read {path}: {reason}").format(path=path, reason=exc)) from exc
    new = _edit(old, table, key, value)
    try:
        tomllib.loads(new)
    except (ValueError, RecursionError) as exc:
        raise ConfigError(
            _("cannot change {path}: {reason}").format(path=path, reason=exc)
        ) from exc
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".config-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(new)
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
    except OSError as exc:
        raise ConfigError(_("cannot write {path}: {reason}").format(path=path, reason=exc)) from exc
