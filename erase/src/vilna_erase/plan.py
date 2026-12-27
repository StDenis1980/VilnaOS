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
    parent: str | None


def _walk(devices: list[dict[str, Any]], parent: str | None = None):
    for d in devices:
        yield _Node(
            path=d["path"],
            type=d.get("type") or "",
            fstype=d.get("fstype") or "",
            uuid=d.get("uuid") or "",
            size=int(d.get("size") or 0),
            mounts=tuple(m for m in d.get("mountpoints") or () if m),
            parent=parent,
        )
        yield from _walk(d.get("children") or [], d["path"])


def make_plan(lsblk: dict[str, Any]) -> Plan:
    nodes: dict[str, _Node] = {}
    for node in _walk(lsblk.get("blockdevices") or []):
        nodes.setdefault(node.path, node)

    def container(node: _Node) -> _Node | None:
        """The LUKS container ``node`` lives in (also through LVM or RAID)."""
        while node.parent is not None:
            parent = nodes[node.parent]
            if node.type == "crypt" and parent.fstype == "crypto_LUKS":
                return parent
            node = parent
        return None

    holding = [n for n in nodes.values() if set(n.mounts) & set(DATA_PATHS)]
    if not any("/" in n.mounts for n in holding):
        return Plan(blockers=(NO_SYSTEM,))
    # lsblk names one device of a btrfs that spans several: take them all by UUID.
    uuids = {n.uuid for n in holding if n.uuid}
    holding += [n for n in nodes.values() if n.uuid in uuids and n not in holding]

    targets: dict[str, bool] = {}  # container path -> holds "/"
    for node in holding:
        luks = container(node)
        if luks is None:
            return Plan(blockers=(NOT_ENCRYPTED,))
        targets[luks.path] = targets.get(luks.path, False) or "/" in node.mounts

    erase = tuple(
        Volume(path, nodes[path].size, "crypto_LUKS")
        for path in sorted(targets, key=lambda p: (targets[p], p))
    )

    def erased(node: _Node) -> bool:
        luks = container(node)
        return node.path in targets or (luks is not None and luks.path in targets)

    keep = tuple(
        Volume(n.path, n.size, n.fstype)
        for n in nodes.values()
        # The EFI partition holds only start-up files; swap and zram are not listed.
        if n.fstype not in ("", "swap", "vfat", "squashfs", "iso9660")
        and not erased(n)
        and not n.path.startswith(("/dev/zram", "/dev/loop"))
    )
    return Plan(erase=erase, keep=keep)


def read_plan(run: Callable[..., Any] = subprocess.run) -> Plan:
    try:
        out = run(LSBLK, capture_output=True, text=True, timeout=30, check=True)
        return make_plan(json.loads(out.stdout))
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as e:
        raise PlanError(str(e)) from e
