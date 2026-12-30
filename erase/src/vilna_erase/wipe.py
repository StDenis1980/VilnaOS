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
import re
import socket
import stat
import subprocess
import sys
from collections.abc import Callable, Sequence
from typing import Any

from vilna_erase.plan import Plan, PlanError, read_plan

OK, FAILED, REFUSED = 0, 1, 2
Run = Callable[..., Any]
Target = Callable[[str], str]


def block_device(path: str) -> str:
    """The device node behind ``path``; ValueError unless it is a disk in /dev.

    ``lsblk`` names a LUKS volume on LVM as /dev/mapper/…, which is a link, so
    links are followed. What they lead to is checked, and only that is erased.
    """
    real = os.path.realpath(path)
    if not (path.startswith("/dev/") and real.startswith("/dev/")):
        raise ValueError(f"not a disk: {path}")
    if not stat.S_ISBLK(os.stat(real).st_mode):
        raise ValueError(f"not a disk: {path}")
    return real


def _dump(path: str, run: Run, *options: str) -> str:
    out = run(
        ("cryptsetup", "luksDump", *options, path),
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    return out.stdout


def _no_keys_left(path: str, run: Run) -> bool:
    try:
        return json.loads(_dump(path, run, "--dump-json-metadata")).get("keyslots") == {}
    except subprocess.CalledProcessError:
        # LUKS1 has no JSON metadata: all of its eight slots must read as empty.
        empty = re.findall(r"^Key Slot [0-7]: DISABLED$", _dump(path, run), re.MULTILINE)
        return len(empty) == 8


def erase(plan: Plan, run: Run = subprocess.run, target: Target = block_device) -> list[str]:
    """Destroy the keys of every volume of the plan; the paths that failed."""
    failed = []
    for volume in plan.erase:
        try:
            device = target(volume.path)
            run(("cryptsetup", "erase", "--batch-mode", device), timeout=600, check=True)
            if not _no_keys_left(device, run):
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
    target: Target = block_device,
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
    failed = erase(todo, run, target)
    if failed:
        # Stay on: the person can still copy files and try again.
        print(f"erase-computer: not erased: {', '.join(failed)}", file=sys.stderr)
        return FAILED
    run(("systemctl", "poweroff", "--force"), check=False)
    return OK


if __name__ == "__main__":
    sys.exit(main())
