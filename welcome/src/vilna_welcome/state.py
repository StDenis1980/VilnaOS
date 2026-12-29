# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether the cards still have to be shown after login.

The package puts an empty file into /etc/skel, so only accounts created after
it was installed have it: a person who already used the computer before an
update is not a newcomer and gets no window. Closing the window in any way
(Skip, Start, the close button, Escape) removes the file. The list of programs
opens the cards regardless of it.
"""

from __future__ import annotations

import contextlib
import os
import pwd
from pathlib import Path

# Sessions that are nobody's desktop: the login screen and first-boot setup.
SYSTEM_SESSIONS = ("gdm", "gnome-initial-setup")


def marker() -> Path:
    # Where useradd copies it from /etc/skel, whatever XDG_CONFIG_HOME says.
    return Path.home() / ".config" / "vilna-welcome-new"


def due(user: str | None = None) -> bool:
    if user is None:
        user = pwd.getpwuid(os.getuid()).pw_name
    return user not in SYSTEM_SESSIONS and marker().exists()


def seen() -> None:
    # A read-only home: the cards come back, nothing else breaks.
    with contextlib.suppress(OSError):
        marker().unlink(missing_ok=True)
