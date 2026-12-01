# SPDX-License-Identifier: GPL-3.0-or-later
"""Other ``onedrive`` clients on this device that already sync into a folder.

Before Вільна's panel replaces them, a person may already run the ``onedrive`` client
on their own or through another window (with its configuration in ``~/.config/onedrive``
or a folder next to it). Two clients syncing into the same folder would fight over every
file, so the panel refuses a folder on the device that another client already uses.

Only the ``sync_dir`` line of those configurations is read; nothing is changed.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable
from pathlib import Path

DEFAULT_SYNC_DIR = "~/OneDrive"  # what the onedrive client uses without sync_dir
SYNC_DIR = re.compile(r"""^\s*sync_dir\s*=\s*(?:"([^"]*)"|'([^']*)'|(\S+))\s*$""")
MAX_CONFIG_BYTES = 256 * 1024
MAX_CONFIGS = 64


def _config_home() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"))


def candidate_configs(config_home: Path | None = None, own: Path | None = None) -> list[Path]:
    """``config`` files of other onedrive clients: ``onedrive*/config`` up to two levels deep."""
    home = config_home or _config_home()
    found: list[Path] = []
    try:
        tops = sorted(p for p in home.iterdir() if p.name.startswith("onedrive"))
    except OSError:
        return []
    for top in tops:
        for pattern in ("config", "*/config", "*/*/config"):
            for path in sorted(top.glob(pattern)):
                if own is not None and (path.parent == own or own in path.parents):
                    continue
                if path.is_file():
                    found.append(path)
                if len(found) >= MAX_CONFIGS:
                    return found
    return found


def sync_dir_of(config: Path) -> Path | None:
    """The folder that client syncs into, or None when the file cannot be read."""
    try:
        if config.stat().st_size > MAX_CONFIG_BYTES:
            return None
        text = config.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    value = DEFAULT_SYNC_DIR
    for line in text.splitlines():
        m = SYNC_DIR.match(line)
        if m:
            value = next(g for g in m.groups() if g is not None)
    return Path(os.path.expanduser(value))


def _overlap(a: Path, b: Path) -> bool:
    a, b = Path(os.path.realpath(a)), Path(os.path.realpath(b))
    return a == b or a in b.parents or b in a.parents


def clashes(sync_path: Path, configs: Iterable[Path]) -> list[Path]:
    """Configurations of other clients whose folder is, holds or is inside ``sync_path``."""
    out = []
    for config in configs:
        other = sync_dir_of(config)
        if other is not None and _overlap(sync_path, other):
            out.append(config)
    return out
