# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether the cards still have to be shown after login.

One empty file in the person's configuration: written when the window is closed
in any way (Skip, Start, the close button, Escape). The list of programs opens
the cards regardless of it.
"""

from __future__ import annotations

import os
import pwd
from pathlib import Path

# Sessions that are nobody's desktop: the login screen and first-boot setup.
SYSTEM_SESSIONS = ("gdm", "gnome-initial-setup")


def marker() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME", "")
    config = Path(base) if os.path.isabs(base) else Path.home() / ".config"
    return config / "vilna-welcome-done"


def due(user: str | None = None) -> bool:
    if user is None:
        user = pwd.getpwuid(os.getuid()).pw_name
    return user not in SYSTEM_SESSIONS and not marker().exists()


def seen() -> None:
    try:
        marker().parent.mkdir(parents=True, exist_ok=True)
        marker().touch()
    except OSError:
        pass  # A full or read-only home: the cards come back, nothing else breaks.
