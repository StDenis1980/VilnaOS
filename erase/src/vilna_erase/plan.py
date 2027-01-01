# SPDX-License-Identifier: GPL-3.0-or-later
"""What erasing would destroy and what it would leave, read from ``lsblk`` (no root).

Erasing is cryptographic: the key slots of the LUKS2 system disk are destroyed,
so nothing on it can be decrypted again. That is only true when every place
where Vilna keeps people's data is inside such a disk. Anything else is a
**blocker**: then nothing is erased and the person is told why.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from vilna_erase.i18n import N_

LSBLK = (
    "lsblk",
    "--json",
    # Without it (or the NAME column) lsblk gives a flat list, with no "children".
    "--tree",
    "--bytes",
    "--output",
    "PATH,TYPE,FSTYPE,UUID,SIZE,MOUNTPOINTS",
)
# Where people's data lives: each of these that is mounted must be inside LUKS.
DATA_PATHS = ("/", "/var", "/home", "/root", "/srv")

NOT_ENCRYPTED = N_(
    "The disk of this computer is not encrypted, so it cannot be erased securely from here."
)
NO_SYSTEM = N_("The system disk could not be found, so nothing can be erased.")


class PlanError(Exception):
    """The disks could not be read."""


@dataclass(frozen=True)
class Volume:
    path: str
    size: int
    fstype: str = ""


@dataclass(frozen=True)
class Plan:
    #: LUKS containers to destroy, the one with "/" last.
    erase: tuple[Volume, ...] = ()
    #: File systems that stay as they are (Windows, other disks, memory cards).
    keep: tuple[Volume, ...] = ()
    #: Why nothing can be erased (msgids); empty when it can.
    blockers: tuple[str, ...] = ()


@dataclass
class _Node:
    path: str
    type: str
    fstype: str
    uuid: str
    size: int
    mounts: tuple[str, ...]
    #: Every device underneath: an LVM volume or RAID can have several.
    parents: set[str]


def _walk(devices: list[dict[str, Any]], parent: str | None = None):
    for d in devices:
        yield _Node(
            path=d["path"],
            type=d.get("type") or "",
            fstype=d.get("fstype") or "",
            uuid=d.get("uuid") or "",
            size=int(d.get("size") or 0),
            mounts=tuple(m for m in d.get("mountpoints") or () if m),
            parents={parent} if parent else set(),
        )
        yield from _walk(d.get("children") or [], d["path"])


def make_plan(lsblk: dict[str, Any]) -> Plan:
    nodes: dict[str, _Node] = {}
    # lsblk lists such a device once under each of its parents.
    for node in _walk(lsblk.get("blockdevices") or []):
        nodes.setdefault(node.path, node).parents.update(node.parents)

    def containers(node: _Node) -> set[str] | None:
        """The LUKS containers ``node`` lives in; None when a part of it is outside."""
        if not node.parents:
            return None
        found: set[str] = set()
        for path in node.parents:
            parent = nodes[path]
            if node.type == "crypt" and parent.fstype == "crypto_LUKS":
                found.add(path)
                continue
            below = containers(parent)
            if below is None:
                return None
            found |= below
        return found

    holding = [n for n in nodes.values() if set(n.mounts) & set(DATA_PATHS)]
    if not any("/" in n.mounts for n in holding):
        return Plan(blockers=(NO_SYSTEM,))
    # lsblk names one device of a btrfs that spans several: take them all by UUID.
    uuids = {n.uuid for n in holding if n.uuid}
    holding += [n for n in nodes.values() if n.uuid in uuids and n not in holding]

    targets: dict[str, bool] = {}  # container path -> holds "/"
    for node in holding:
        luks = containers(node)
        if luks is None:
            return Plan(blockers=(NOT_ENCRYPTED,))
        for path in luks:
            targets[path] = targets.get(path, False) or "/" in node.mounts

    erase = tuple(
        Volume(path, nodes[path].size, "crypto_LUKS")
        for path in sorted(targets, key=lambda p: (targets[p], p))
    )

    def erased(node: _Node) -> bool:
        luks = containers(node)
        return node.path in targets or (luks is not None and luks <= targets.keys())

    def gone(node: _Node) -> bool:
        """Erased, or a part of LVM or RAID that holds only volumes that are."""
        if erased(node):
            return True
        if node.fstype not in ("LVM2_member", "linux_raid_member"):
            return False
        inside = [n for n in nodes.values() if node.path in n.parents]
        return bool(inside) and all(gone(n) for n in inside)

    keep = tuple(
        Volume(n.path, n.size, n.fstype)
        for n in nodes.values()
        # Our EFI partition holds only start-up files; zram is memory, not a disk.
        # A swap partition outside LUKS may hold pieces of files, so it is listed.
        if n.fstype not in ("", "squashfs", "iso9660")
        and not set(n.mounts) & {"/boot/efi", "/efi"}
        # Swap with a new random key at every start: nothing in it can be read
        # again after the computer is off, so it is not listed as staying.
        and not (
            n.type == "crypt"
            and n.fstype == "swap"
            and all(nodes[p].fstype == "" for p in n.parents)
        )
        and not gone(n)
        and not n.path.startswith(("/dev/zram", "/dev/loop"))
    )
    return Plan(erase=erase, keep=keep)


def read_plan(run: Callable[..., Any] = subprocess.run) -> Plan:
    try:
        out = run(LSBLK, capture_output=True, text=True, timeout=30, check=True)
        return make_plan(json.loads(out.stdout))
    except (
        OSError,
        subprocess.SubprocessError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        RecursionError,
    ) as e:
        raise PlanError(str(e)) from e
