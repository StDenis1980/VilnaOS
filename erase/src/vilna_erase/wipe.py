# SPDX-License-Identifier: GPL-3.0-or-later
"""The part that erases, run as root through pkexec (polkit asks every time).

It takes no device from its caller: it reads the disks itself and refuses when
the plan has a blocker. The one argument is the computer's name, typed by the
person, so that a stray command does not erase anything.

After ``cryptsetup erase`` the running system still holds the key in memory, so
the computer is switched off at once; from then on nothing can open the disk:
not the password, not the recovery key, not the TPM.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from collections.abc import Callable, Sequence
from typing import Any

from vilna_erase.plan import Plan, PlanError, read_plan

OK, FAILED, REFUSED = 0, 1, 2
Run = Callable[..., Any]


def _no_keys_left(path: str, run: Run) -> bool:
    out = run(
        ("cryptsetup", "luksDump", "--dump-json-metadata", path),
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    return json.loads(out.stdout).get("keyslots") == {}


def erase(plan: Plan, run: Run = subprocess.run) -> list[str]:
    """Destroy the keys of every volume of the plan; the paths that failed."""
    failed = []
    for volume in plan.erase:
        try:
            run(("cryptsetup", "erase", "--batch-mode", volume.path), timeout=600, check=True)
            if not _no_keys_left(volume.path, run):
                failed.append(volume.path)
        except (OSError, subprocess.SubprocessError, ValueError):
            failed.append(volume.path)
    return failed


def main(
    argv: Sequence[str] | None = None,
    *,
    run: Run = subprocess.run,
    plan: Callable[[], Plan] = read_plan,
    hostname: Callable[[], str] = socket.gethostname,
    euid: Callable[[], int] = os.geteuid,
) -> int:
    args = sys.argv[1:] if argv is None else list(argv)
    if euid() != 0:
        print("erase-computer: only root", file=sys.stderr)
        return REFUSED
    if len(args) != 1 or args[0] != hostname():
        print("erase-computer: the computer name does not match", file=sys.stderr)
        return REFUSED
    try:
        todo = plan()
    except PlanError as e:
        print(f"erase-computer: {e}", file=sys.stderr)
        return REFUSED
    if todo.blockers or not todo.erase:
        print(f"erase-computer: {' '.join(todo.blockers) or 'nothing to erase'}", file=sys.stderr)
        return REFUSED
    failed = erase(todo, run)
    if failed:
        # Stay on: the person can still copy files and try again.
        print(f"erase-computer: not erased: {', '.join(failed)}", file=sys.stderr)
        return FAILED
    run(("systemctl", "poweroff", "--force"), check=False)
    return OK


if __name__ == "__main__":
    sys.exit(main())
