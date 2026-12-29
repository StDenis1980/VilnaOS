# SPDX-License-Identifier: GPL-3.0-or-later
"""What the window and the terminal tell the person before and after erasing."""

from __future__ import annotations

import pwd
import socket
import subprocess
from collections.abc import Callable
from typing import Any

from vilna_erase.i18n import N_, _
from vilna_erase.plan import Plan, Volume

HELPER = "/usr/libexec/vilna/erase-computer"

WHAT = N_("Every account, file, program, setting and password on this computer will be erased.")
FOREVER = N_(
    "This cannot be undone. The computer switches off and Vilna has to be installed again."
)
ELSEWHERE = N_(
    "Copies in backups and clouds stay. Remove this computer from your online accounts yourself."
)
STAYS = N_("These stay as they are and may hold your files:")
ACCOUNTS = N_("Accounts that will be erased: {names}")
CONFIRM = N_("To confirm, type the name of this computer: {name}")
MISMATCH = N_("The name does not match. Nothing was erased.")
CANCELLED = N_("Cancelled. Nothing was erased.")
FAILED = N_("Erasing did not finish. Do not give the computer away yet.")
UNKNOWN = N_("The disks could not be read, so nothing can be erased.")

# pkexec: the person closed the password window, or polkit refused.
PKEXEC_REFUSED = (126, 127)


def people(getpwall: Callable[[], list[Any]] = pwd.getpwall) -> list[str]:
    """The names of the people with an account (not system users)."""
    return [(u.pw_gecos.split(",")[0] or u.pw_name) for u in getpwall() if 1000 <= u.pw_uid < 60000]


def size(volume: Volume) -> str:
    return f"{volume.size / 1e9:.0f} GB"


def describe(plan: Plan, names: list[str]) -> list[str]:
    """The lines to read before erasing; only the reasons when it cannot be done."""
    if plan.blockers:
        return [_(b) for b in plan.blockers]
    lines = [_(WHAT), _(FOREVER)]
    if names:
        lines.append(_(ACCOUNTS).format(names=", ".join(names)))
    if plan.keep:
        lines.append(_(STAYS))
        lines += [f"  {v.path}  {v.fstype}  {size(v)}" for v in plan.keep]
    lines.append(_(ELSEWHERE))
    return lines


def run_helper(typed: str, run: Callable[..., Any] = subprocess.run) -> str | None:
    """Ask polkit and erase. None when the computer is switching off, else what to say."""
    if typed != socket.gethostname():
        return _(MISMATCH)
    try:
        code = run(("pkexec", HELPER, typed), check=False).returncode
    except OSError:
        return _(FAILED)
    if code == 0:
        return None
    return _(CANCELLED) if code in PKEXEC_REFUSED else _(FAILED)
