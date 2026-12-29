#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Explain what is on a drive and whether it is safe to write an OS image to it (D306).

Reads recorded output of "lsblk -J" (--lsblk FILE) and, optionally, of "blkid" or
"blkid -o export" (--blkid FILE). For every disk (or only the one named with --device)
it explains, in Ukrainian, English or Spanish:

1. What is on the drive: partitions, filesystems, labels, sizes, transport (usb, mmc,
   nvme, sata, ...) and signs of an operating system or of data (EFI System Partition,
   Windows NTFS / BitLocker / Microsoft Reserved, macOS APFS / HFS+, Linux root / home /
   swap / LUKS / LVM, VilnaOS / ISO9660 / Ventoy / live USB, backup labels, empty disk).
2. Whether it is safe to write an image to it, and why:
   - unsafe: internal disk, the disk the running system uses, read-only, too small,
     an installed operating system or an encrypted volume, a mounted partition;
   - caution: a removable drive that is not the system disk, large enough and writable,
     but holding filesystems, partitions or labels (writing erases all of it);
   - safe: a removable, writable, unmounted drive that is large enough and empty,
     unpartitioned, or a previously written live ISO / installer medium.

Relation to other tools: mcp/installer (machine.py) surveys the disks of the computer to
plan an installation and installer/ writes to the chosen disk; dualboot_report.py explains
dual boot with Windows; disk_space_report.py explains used space. None of them judges
whether an external drive may be overwritten with an image. This tool uses the same words
as the installer survey (transport, removable, read-only, boot medium).

Strictly read-only: it never runs lsblk, blkid, mount, dd or wipefs, never opens a block
device, never mounts anything, needs no root and uses no network. Input files are
untrusted: only regular files are read (no symbolic links, FIFOs or devices), with size,
line, device-count and JSON nesting limits.

Switched off by default: it runs only with VILNA_DRIVE_REPORT=1 or --enable.
Exit codes: 0 every reported drive is safe to write; 1 at least one drive is unsafe or
needs confirmation (caution); 2 switched off, wrong call, or the input cannot be read or
parsed, or --device names nothing in the input.
"""

from __future__ import annotations

import argparse
import errno
import json
import os
import re
import stat
import sys
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

sys.dont_write_bytecode = True

ENABLE_ENV = "VILNA_DRIVE_REPORT"
VERSION = 1

MAX_FILE_BYTES = 2 * 1024 * 1024  # one recorded lsblk or blkid output
MAX_JSON_DEPTH = 32  # nesting of JSON arrays and objects
MAX_TREE_DEPTH = 16  # nesting of lsblk children
MAX_DEVICES = 4096  # nodes in the lsblk tree
MAX_LINES = 50_000  # lines in blkid output
MAX_LINE_CHARS = 8192
MAX_TEXT = 200  # characters kept of a name, label or model
DEFAULT_MIN_BYTES = 4 * 1024**3  # a drive smaller than this cannot hold an OS image

LANGUAGES = ("uk", "en", "es")

# GPT partition type GUIDs (lower case).
ESP_GUID = "c12a7328-f81f-11d2-ba4b-00a0c93ec93b"
MSR_GUID = "e3c9e316-0b5c-4db8-817d-f92df00215ae"
WIN_RECOVERY_GUID = "de94bba4-06d1-4d40-a16a-bfd50179d6ac"
LINUX_SWAP_GUID = "0657fd6d-a4ab-43c4-84e5-0933c84b4f4f"
LINUX_LVM_GUID = "e6d6d379-f507-44c2-a23c-238f2a3df928"
LINUX_LUKS_GUID = "ca7d7ccb-63ed-4c53-861c-1742536059cc"
LINUX_RAID_GUID = "a19d880f-05fc-4d3b-a006-743f0f84911e"
LINUX_HOME_GUID = "933ac7e1-2eb4-4f13-b844-0e14e2aef915"
APPLE_TYPES = frozenset(
    {
        "7c3457ef-0000-11aa-aa11-00306543ecac",  # Apple APFS
        "48465300-0000-11aa-aa11-00306543ecac",  # Apple HFS/HFS+
        "426f6f74-0000-11aa-aa11-00306543ecac",  # Apple Boot
        "52637672-7900-11aa-aa11-00306543ecac",  # Apple Core Storage
    }
)
APPLE_MBR = frozenset({"0xaf", "af", "0xab", "ab"})
ESP_MBR = frozenset({"0xef", "ef"})

BITLOCKER_FS = frozenset({"bitlocker", "bitlk", "fuse.bitlk"})
LUKS_FS = frozenset({"crypto_luks", "luks"})
LVM_FS = frozenset({"lvm2_member"})
RAID_FS = frozenset({"linux_raid_member", "ddf_raid_member", "isw_raid_member"})
MAC_FS = frozenset({"apfs", "hfs", "hfsplus", "hfs+"})
LINUX_FS = frozenset({"ext2", "ext3", "ext4", "btrfs", "xfs", "f2fs", "reiserfs", "jfs"})
ISO_FS = frozenset({"iso9660", "udf"})
ENCRYPTED_OTHER = frozenset({"crypto_unknown", "crypto_plain", "veracrypt"})
STACK_TYPES = frozenset({"crypt", "lvm", "raid0", "raid1", "raid5", "raid6", "raid10", "mpath"})

SYSTEM_MOUNTS = ("/", "/boot", "/boot/efi", "/efi", "/home", "/var", "/usr", "/nix", "/sysroot")
INTERNAL_TRAN = frozenset({"nvme", "sata", "ata", "scsi", "sas", "spi"})
EXTERNAL_TRAN = frozenset({"usb", "mmc", "sd"})
NOT_DRIVES = frozenset({"loop", "rom"})

LIVE_LABEL_RE = re.compile(
    r"ventoy|vtoye|isoimage|cdrom|\blive\b|installer|esd-iso|vilna[ _-]?live"
)
BACKUP_WORDS = ("backup", "backups", "time machine", "timemachine", "копія", "резерв", "copia")
WINDOWS_WORDS = ("windows", "winre", "recovery")


class InputError(Exception):
    """The input cannot be read or parsed; the tool exits 2."""

    def __init__(self, key: str, **params: Any) -> None:
        super().__init__(key)
        self.key = key
        self.params = params


# --- safe reading ------------------------------------------------------------------------


def read_regular(path: str, limit: int = MAX_FILE_BYTES) -> str:
    """Read a regular UTF-8 file without following a link or blocking on a FIFO."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    flags |= getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        raise InputError("missing", path=path) from None
    except PermissionError:
        raise InputError("denied", path=path) from None
    except OSError as e:
        if e.errno in (errno.ELOOP, getattr(errno, "EMLINK", -1)):
            raise InputError("not_regular", path=path) from None
        if e.errno in (errno.ENAMETOOLONG, errno.ENOTDIR):
            raise InputError("missing", path=path) from None
        raise InputError("cannot_read", path=path, why=type(e).__name__) from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise InputError("not_regular", path=path)
        if st.st_size > limit:
            raise InputError("too_big", path=path, limit=limit)
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 256 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise InputError("too_big", path=path, limit=limit)
            chunks.append(chunk)
    except OSError as e:
        raise InputError("cannot_read", path=path, why=type(e).__name__) from None
    finally:
        os.close(fd)
    raw = b"".join(chunks)
    if b"\x00" in raw:
        raise InputError("nul", path=path)
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise InputError("not_utf8", path=path) from None


def shown(value: Any, limit: int = MAX_TEXT) -> str:
    """Text safe to print: control, invisible and bidirectional characters escaped."""
    text = str(value)
    out = []
    for ch in text[:limit]:
        cat = unicodedata.category(ch)
        if cat[0] == "C" or cat in ("Zl", "Zp"):
            out.append(f"\\u{{{ord(ch):04x}}}")
        else:
            out.append(ch)
    if len(text) > limit:
        out.append("...")
    return "".join(out)


# --- value helpers -----------------------------------------------------------------------


def _text(value: Any) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        value = value.strip()
        return shown(value) if value else None
    return None


def _bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value != 0
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ("1", "true", "yes"):
            return True
        if low in ("0", "false", "no"):
            return False
    return None


_UNITS = {
    "": 1,
    "b": 1,
    "k": 1024,
    "kb": 1000,
    "kib": 1024,
    "m": 1024**2,
    "mb": 1000**2,
    "mib": 1024**2,
    "g": 1024**3,
    "gb": 1000**3,
    "gib": 1024**3,
    "t": 1024**4,
    "tb": 1000**4,
    "tib": 1024**4,
    "p": 1024**5,
    "pb": 1000**5,
    "pib": 1024**5,
}
_SIZE_RE = re.compile(r"^\s*(\d+(?:[.,]\d+)?)\s*([kmgtp]i?b?|b)?\s*$", re.IGNORECASE)


def parse_size(value: Any) -> int | None:
    """Bytes from an lsblk size: a number (bytes) or text such as 14.9G or 512M."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, float):
        return int(value) if value >= 0 else None
    if not isinstance(value, str):
        return None
    m = _SIZE_RE.match(value)
    if not m:
        return None
    unit = (m.group(2) or "").lower()
    if unit not in _UNITS:
        return None
    return int(float(m.group(1).replace(",", ".")) * _UNITS[unit])


def human_size(n: int | None) -> str:
    if n is None:
        return "?"
    for unit, div in (("TiB", 1024**4), ("GiB", 1024**3), ("MiB", 1024**2), ("KiB", 1024)):
        if n >= div:
            v = n / div
            return f"{v:.1f} {unit}" if v < 100 else f"{v:.0f} {unit}"
    return f"{n} B"


def _mounts(node: Mapping[str, Any]) -> list[str]:
    out: list[str] = []
    mps = node.get("mountpoints")
    if isinstance(mps, list):
        for mp in mps:
            if isinstance(mp, str) and mp.strip():
                out.append(shown(mp.strip(), 300))
    single = node.get("mountpoint")
    if isinstance(single, str) and single.strip():
        cleaned = shown(single.strip(), 300)
        if cleaned not in out:
            out.append(cleaned)
    return out


def dev_key(name: str) -> str:
    """Normalised device name: /dev/sdb1 and sdb1 are the same."""
    n = name.strip()
    return n[5:] if n.startswith("/dev/") else n


# --- lsblk -------------------------------------------------------------------------------


@dataclass
class Node:
    name: str
    kind: str
    size: int | None
    model: str | None = None
    vendor: str | None = None
    tran: str | None = None
    rm: bool | None = None
    ro: bool | None = None
    hotplug: bool | None = None
    fstype: str | None = None
    label: str | None = None
    partlabel: str | None = None
    parttype: str | None = None
    parttypename: str | None = None
    uuid: str | None = None
    pttype: str | None = None
    sec_type: str | None = None
    mounts: list[str] = field(default_factory=list)
    children: list[Node] = field(default_factory=list)
    enriched: list[str] = field(default_factory=list)

    def walk(self) -> list[Node]:
        out = [self]
        for c in self.children:
            out.extend(c.walk())
        return out


def _check_depth(data: Any) -> None:
    stack: list[tuple[Any, int]] = [(data, 1)]
    while stack:
        cur, depth = stack.pop()
        if depth > MAX_JSON_DEPTH:
            raise InputError("too_deep", limit=MAX_JSON_DEPTH)
        if isinstance(cur, dict):
            stack.extend((v, depth + 1) for v in cur.values())
        elif isinstance(cur, list):
            stack.extend((v, depth + 1) for v in cur)


def _node(raw: Mapping[str, Any], depth: int, counter: list[int]) -> Node:
    if depth > MAX_TREE_DEPTH:
        raise InputError("tree_deep", limit=MAX_TREE_DEPTH)
    counter[0] += 1
    if counter[0] > MAX_DEVICES:
        raise InputError("too_many", limit=MAX_DEVICES)
    name = _text(raw.get("name")) or _text(raw.get("kname")) or _text(raw.get("path"))
    if not name:
        raise InputError("no_name")
    node = Node(
        name=name,
        kind=(_text(raw.get("type")) or "").lower(),
        size=parse_size(raw.get("size")),
        model=_text(raw.get("model")),
        vendor=_text(raw.get("vendor")),
        tran=(_text(raw.get("tran")) or "").lower() or None,
        rm=_bool(raw.get("rm")),
        ro=_bool(raw.get("ro")),
        hotplug=_bool(raw.get("hotplug")),
        fstype=(_text(raw.get("fstype")) or "").lower() or None,
        label=_text(raw.get("label")),
        partlabel=_text(raw.get("partlabel")),
        parttype=(_text(raw.get("parttype")) or "").lower() or None,
        parttypename=_text(raw.get("parttypename")),
        uuid=_text(raw.get("uuid")),
        pttype=(_text(raw.get("pttype")) or "").lower() or None,
        mounts=_mounts(raw),
    )
    kids = raw.get("children")
    if kids is not None:
        if not isinstance(kids, list):
            raise InputError("bad_children", name=node.name)
        for kid in kids:
            if not isinstance(kid, dict):
                raise InputError("bad_children", name=node.name)
            node.children.append(_node(kid, depth + 1, counter))
    return node


def parse_lsblk(text: str) -> list[Node]:
    """Top-level devices of recorded lsblk -J output."""
    try:
        data = json.loads(text)
    except (ValueError, RecursionError) as e:
        raise InputError("bad_json", why=getattr(e, "msg", "too deeply nested")) from None
    _check_depth(data)
    if not isinstance(data, dict):
        raise InputError("not_object")
    devs = data.get("blockdevices")
    if not isinstance(devs, list):
        raise InputError("no_blockdevices")
    if not devs:
        raise InputError("empty_list")
    counter = [0]
    out = []
    for d in devs:
        if not isinstance(d, dict):
            raise InputError("bad_entry")
        out.append(_node(d, 1, counter))
    return out


# --- blkid -------------------------------------------------------------------------------

_KV_RE = re.compile(r'([A-Z][A-Z0-9_]*)=("(?:[^"\\]|\\.)*"|[^\s"]*)')


def _unquote(v: str) -> str:
    if len(v) >= 2 and v[0] == '"' and v[-1] == '"':
        v = re.sub(r"\\(.)", r"\1", v[1:-1])
    return v


def parse_blkid(text: str) -> dict[str, dict[str, str]]:
    """Device name -> tags, from default blkid output or blkid -o export."""
    lines = text.splitlines()
    if len(lines) > MAX_LINES:
        raise InputError("too_many_lines", limit=MAX_LINES)
    result: dict[str, dict[str, str]] = {}
    export_dev: str | None = None
    export_tags: dict[str, str] = {}
    export_mode = False

    def store(dev: str, tags: dict[str, str]) -> None:
        key = dev_key(dev)
        if key:
            result.setdefault(key, {}).update(tags)

    for line in lines:
        if len(line) > MAX_LINE_CHARS:
            raise InputError("line_long", limit=MAX_LINE_CHARS)
        s = line.strip()
        if not s:
            if export_dev:
                store(export_dev, export_tags)
            export_dev, export_tags = None, {}
            continue
        if s.startswith("#"):
            continue
        m = re.match(r"^(/\S+|[^\s:]+):\s*(.*)$", s)
        if m and "=" in m.group(2) and not export_mode:
            tags = {k: _unquote(v) for k, v in _KV_RE.findall(m.group(2))}
            store(m.group(1), tags)
            continue
        m2 = re.match(r"^([A-Z][A-Z0-9_]*)=(.*)$", s)
        if m2:
            export_mode = True
            k, v = m2.group(1), m2.group(2).strip()
            if k == "DEVNAME":
                if export_dev:
                    store(export_dev, export_tags)
                export_dev, export_tags = v, {}
            elif export_dev:
                export_tags[k] = v
            continue
        raise InputError("bad_blkid", line=s)
    if export_dev:
        store(export_dev, export_tags)
    return result


def enrich(nodes: Sequence[Node], tags: Mapping[str, Mapping[str, str]]) -> None:
    """Fill fields lsblk left empty from blkid; lsblk values win."""
    for top in nodes:
        for n in top.walk():
            t = tags.get(dev_key(n.name))
            if not t:
                continue
            for tag, attr in (
                ("TYPE", "fstype"),
                ("LABEL", "label"),
                ("PARTLABEL", "partlabel"),
                ("PTTYPE", "pttype"),
                ("SEC_TYPE", "sec_type"),
                ("UUID", "uuid"),
            ):
                val = t.get(tag)
                if val and not getattr(n, attr):
                    clean = shown(val)
                    setattr(n, attr, clean.lower() if attr in ("fstype", "pttype") else clean)
                    n.enriched.append(tag)


# --- what is on a drive ------------------------------------------------------------------


def _low(*vals: str | None) -> str:
    return " ".join(v.lower() for v in vals if v)


def is_esp(n: Node) -> bool:
    pt = n.parttype or ""
    return (
        pt == ESP_GUID
        or pt in ESP_MBR
        or (n.parttypename or "").lower() == "efi system"
        or any(mp in ("/boot/efi", "/efi") for mp in n.mounts)
    )


def is_system_mount(mp: str) -> bool:
    if mp == "[SWAP]":
        return True
    return any(mp == s or (s != "/" and mp.startswith(s + "/")) for s in SYSTEM_MOUNTS)


def node_roles(n: Node, top: bool = False) -> list[str]:
    """Signs of what a node holds (stable English ids, translated when printed)."""
    roles: list[str] = []
    fs = n.fstype or ""
    pt = n.parttype or ""
    words = _low(n.label, n.partlabel, n.parttypename)
    if is_esp(n):
        roles.append("esp")
    if pt == MSR_GUID or "microsoft reserved" in words:
        roles.append("msr")
    if pt == WIN_RECOVERY_GUID:
        roles.append("win_recovery")
    if fs in BITLOCKER_FS or (n.sec_type or "").lower() in BITLOCKER_FS or "bitlocker" in words:
        roles.append("bitlocker")
    elif fs == "ntfs":
        roles.append("ntfs")
    if fs in MAC_FS or pt in APPLE_TYPES or pt in APPLE_MBR:
        roles.append("macos")
    if fs in LUKS_FS or pt == LINUX_LUKS_GUID or n.kind == "crypt":
        roles.append("luks")
    if fs in LVM_FS or pt == LINUX_LVM_GUID or n.kind == "lvm":
        roles.append("lvm")
    if fs in RAID_FS or pt == LINUX_RAID_GUID or n.kind.startswith("raid"):
        roles.append("raid")
    if fs in ENCRYPTED_OTHER:
        roles.append("encrypted_other")
    if fs == "swap" or pt == LINUX_SWAP_GUID or "[SWAP]" in n.mounts:
        roles.append("swap")
    if fs in ISO_FS:
        roles.append("iso")
    if LIVE_LABEL_RE.search(words) and "iso" not in roles:
        roles.append("live_label")
    if any(w in words for w in BACKUP_WORDS):
        roles.append("backup")
    if "/" in n.mounts:
        roles.append("linux_root")
    elif "/home" in n.mounts or pt == LINUX_HOME_GUID or "home" in _low(n.label, n.partlabel):
        roles.append("linux_home")
    elif fs in LINUX_FS:
        roles.append("linux_fs")
    if fs in ("vfat", "fat", "fat32", "fat16", "fat12", "exfat") and "esp" not in roles:
        roles.append(fs if fs == "exfat" else "fat")
    if fs == "ntfs" and any(w in words for w in WINDOWS_WORDS):
        roles.append("windows")
    if not top and not roles and (fs or n.label or n.partlabel):
        roles.append("data")
    return roles


OS_ROLES = frozenset(
    {"msr", "win_recovery", "bitlocker", "macos", "luks", "lvm", "raid", "swap", "encrypted_other"}
)


@dataclass
class Drive:
    node: Node
    verdict: str = "unsafe"
    contents: list[str] = field(default_factory=list)
    reasons: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    passed: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    removable: bool = False
    live: bool = False
    empty: bool = False
    parts: list[dict[str, Any]] = field(default_factory=list)


def _part_dict(n: Node) -> dict[str, Any]:
    return {
        "name": n.name,
        "type": n.kind or None,
        "size_bytes": n.size,
        "size": human_size(n.size),
        "fstype": n.fstype,
        "label": n.label,
        "partlabel": n.partlabel,
        "parttype": n.parttype,
        "uuid": n.uuid,
        "mountpoints": list(n.mounts),
        "roles": node_roles(n),
        "from_blkid": list(n.enriched),
        "children": [_part_dict(c) for c in n.children],
    }


def evaluate(disk: Node, min_bytes: int) -> Drive:
    d = Drive(node=disk)
    nodes = disk.walk()
    d.parts = [_part_dict(c) for c in disk.children]
    roles_by = {id(n): node_roles(n, top=(n is disk)) for n in nodes}
    all_roles: list[str] = []
    for n in nodes:
        for r in roles_by[id(n)]:
            if r not in all_roles:
                all_roles.append(r)
    if disk.pttype:
        all_roles.append("table_" + disk.pttype)

    tran = disk.tran
    external_tran = tran in EXTERNAL_TRAN or dev_key(disk.name).startswith("mmcblk")
    flagged_removable = bool(disk.rm) or bool(disk.hotplug)
    internal = (tran in INTERNAL_TRAN and not flagged_removable) or (
        not external_tran and not flagged_removable
    )
    d.removable = not internal and (external_tran or flagged_removable)

    mounts = [(n, mp) for n in nodes for mp in n.mounts]
    system_mounts = [(n, mp) for n, mp in mounts if is_system_mount(mp)]
    other_mounts = [(n, mp) for n, mp in mounts if not is_system_mount(mp)]

    children = [n for n in nodes if n is not disk]
    parts = [n for n in children if n.kind in ("part", "")]
    d.empty = not children and not disk.fstype and not disk.pttype
    live_marks = any(r in ("iso", "live_label") for r in all_roles)
    installed_marks = any(r in OS_ROLES or r in ("linux_root", "linux_home") for r in all_roles)
    # A live ISO / installer medium: ISO9660/UDF or a Ventoy/Vilna/live label, and no sign
    # of an installed system (LUKS, LVM, swap, MSR, macOS, BitLocker).
    d.live = live_marks and not installed_marks

    unsafe: list[tuple[str, dict[str, Any]]] = []
    caution: list[tuple[str, dict[str, Any]]] = []

    if disk.kind in NOT_DRIVES or dev_key(disk.name).startswith(("loop", "sr", "zram")):
        unsafe.append(("not_a_drive", {"kind": disk.kind or dev_key(disk.name)}))
    if system_mounts:
        unsafe.append(
            (
                "system_disk",
                {"places": ", ".join(sorted({f"{n.name}:{mp}" for n, mp in system_mounts}))},
            )
        )
    if internal and not system_mounts:
        unsafe.append(("internal", {"tran": tran or "?"}))
    elif not d.removable and not internal:
        unsafe.append(("not_removable", {"tran": tran or "?"}))
    if any(n.ro for n in nodes):
        unsafe.append(("read_only", {}))
    elif disk.ro is None:
        unsafe.append(("ro_unknown", {}))
    if disk.size is None:
        unsafe.append(("size_unknown", {}))
    elif disk.size < min_bytes:
        unsafe.append(("too_small", {"size": human_size(disk.size), "min": human_size(min_bytes)}))

    os_found = [r for r in all_roles if r in OS_ROLES]
    if "ntfs" in all_roles and any(r in ("msr", "win_recovery", "esp") for r in all_roles):
        os_found.append("windows")
    if "linux_fs" in all_roles and "esp" in all_roles and not d.live:
        os_found.append("linux_installed")
    if "esp" in all_roles and not d.live and not internal and not os_found:
        # An EFI partition on a removable drive without live-media marks: an installed
        # system on a USB disk, or an installer; either way ask before erasing.
        caution.append(("esp_present", {}))
    if os_found and not system_mounts:
        unsafe.append(("os_content", {"what": ",".join(dict.fromkeys(os_found))}))
    elif os_found:
        d.contents.extend(os_found)
    if other_mounts and not system_mounts:
        unsafe.append(
            (
                "mounted",
                {"places": ", ".join(sorted({f"{n.name}:{mp}" for n, mp in other_mounts}))},
            )
        )

    if not unsafe:
        if d.live:
            d.passed.append(("live_media", {}))
        elif d.empty:
            d.passed.append(("empty", {}))
        else:
            what = [r for r in all_roles if r not in ("esp",)] or ["partitions"]
            if parts or disk.fstype or disk.pttype:
                caution.append(("has_data", {"what": ",".join(what), "count": len(parts)}))

    if d.removable:
        d.passed.append(("removable_ok", {"tran": tran or "?"}))
    if disk.ro is False and not any(n.ro for n in nodes):
        d.passed.append(("writable_ok", {}))
    if not mounts:
        d.passed.append(("unmounted_ok", {}))
    if disk.size is not None and disk.size >= min_bytes:
        d.passed.append(("large_enough", {"size": human_size(disk.size)}))

    d.contents = list(dict.fromkeys(d.contents + all_roles))
    if d.empty:
        d.contents.insert(0, "empty")
    if unsafe:
        d.verdict = "unsafe"
        d.reasons = unsafe + caution
    elif caution:
        d.verdict = "caution"
        d.reasons = caution
    else:
        d.verdict = "safe"
        d.reasons = []
    return d


def select(tops: Sequence[Node], device: str | None) -> list[tuple[Node, str | None]]:
    """Drives to report; a partition named by --device selects the disk that holds it."""
    if device is None:
        return [(t, None) for t in tops]
    want = dev_key(device)
    for t in tops:
        for n in t.walk():
            if dev_key(n.name) == want:
                return [(t, None if n is t else n.name)]
    raise InputError("no_device", device=device)


# --- messages ----------------------------------------------------------------------------

ROLE_TEXT: dict[str, dict[str, str]] = {
    "en": {
        "esp": "EFI System Partition",
        "msr": "Microsoft Reserved partition (Windows)",
        "win_recovery": "Windows recovery partition",
        "bitlocker": "BitLocker-encrypted volume (Windows)",
        "ntfs": "NTFS filesystem",
        "windows": "Windows",
        "macos": "macOS volume (APFS/HFS+)",
        "luks": "LUKS-encrypted volume",
        "lvm": "LVM volume",
        "raid": "RAID member",
        "encrypted_other": "encrypted volume",
        "swap": "swap",
        "iso": "ISO9660/UDF image (live or installer medium)",
        "live_label": "live / installer medium label",
        "backup": "backup label",
        "linux_root": "Linux root filesystem (/)",
        "linux_home": "Linux home",
        "linux_fs": "Linux filesystem",
        "linux_installed": "installed Linux system (EFI + Linux filesystem)",
        "fat": "FAT filesystem",
        "exfat": "exFAT filesystem",
        "data": "data",
        "empty": "empty, unpartitioned disk",
        "partitions": "partitions",
        "table_gpt": "GPT partition table",
        "table_dos": "MBR partition table",
    },
    "uk": {
        "esp": "системний розділ EFI",
        "msr": "зарезервований розділ Microsoft (Windows)",
        "win_recovery": "розділ відновлення Windows",
        "bitlocker": "том, зашифрований BitLocker (Windows)",
        "ntfs": "файлова система NTFS",
        "windows": "Windows",
        "macos": "том macOS (APFS/HFS+)",
        "luks": "том, зашифрований LUKS",
        "lvm": "том LVM",
        "raid": "учасник RAID",
        "encrypted_other": "зашифрований том",
        "swap": "swap",
        "iso": "образ ISO9660/UDF (live або встановлювальний носій)",
        "live_label": "мітка live / встановлювального носія",
        "backup": "мітка резервної копії",
        "linux_root": "коренева файлова система Linux (/)",
        "linux_home": "домашній розділ Linux",
        "linux_fs": "файлова система Linux",
        "linux_installed": "встановлена система Linux (EFI + файлова система Linux)",
        "fat": "файлова система FAT",
        "exfat": "файлова система exFAT",
        "data": "дані",
        "empty": "порожній диск без розділів",
        "partitions": "розділи",
        "table_gpt": "таблиця розділів GPT",
        "table_dos": "таблиця розділів MBR",
    },
    "es": {
        "esp": "partición del sistema EFI",
        "msr": "partición reservada de Microsoft (Windows)",
        "win_recovery": "partición de recuperación de Windows",
        "bitlocker": "volumen cifrado con BitLocker (Windows)",
        "ntfs": "sistema de archivos NTFS",
        "windows": "Windows",
        "macos": "volumen de macOS (APFS/HFS+)",
        "luks": "volumen cifrado con LUKS",
        "lvm": "volumen LVM",
        "raid": "miembro de RAID",
        "encrypted_other": "volumen cifrado",
        "swap": "swap",
        "iso": "imagen ISO9660/UDF (medio live o de instalación)",
        "live_label": "etiqueta de medio live / de instalación",
        "backup": "etiqueta de copia de seguridad",
        "linux_root": "sistema de archivos raíz de Linux (/)",
        "linux_home": "partición personal de Linux",
        "linux_fs": "sistema de archivos Linux",
        "linux_installed": "sistema Linux instalado (EFI + sistema de archivos Linux)",
        "fat": "sistema de archivos FAT",
        "exfat": "sistema de archivos exFAT",
        "data": "datos",
        "empty": "disco vacío, sin particiones",
        "partitions": "particiones",
        "table_gpt": "tabla de particiones GPT",
        "table_dos": "tabla de particiones MBR",
    },
}

M: dict[str, dict[str, str]] = {
    "en": {
        "title": "Drive report (from recorded lsblk/blkid output; nothing was mounted or changed)",
        "drive": "Drive {name}",
        "model": "Model: {model}",
        "size": "Size: {size}",
        "transport": "Transport: {tran}; removable: {rm}; read-only: {ro}",
        "yes": "yes",
        "no": "no",
        "unknown": "unknown",
        "contents": "What is on it:",
        "part_line": "  {name}: {size}, {fs}{label}{mounts}",
        "label": ', label "{label}"',
        "mounted_at": ", mounted at {mp}",
        "no_parts": "  (no partitions)",
        "signs": "Signs: {signs}",
        "verdict_safe": (
            "Verdict: SAFE to write an image (everything on it will still be overwritten)."
        ),
        "verdict_caution": "Verdict: CAUTION - confirm before writing; do not write blindly.",
        "verdict_unsafe": "Verdict: UNSAFE - do not write an image to this drive.",
        "why": "Why:",
        "passed": "Checks passed:",
        "selected": "(selected by {part}, which is on this drive)",
        "not_a_drive": "This is not a physical drive ({kind}).",
        "system_disk": "The running system uses this drive ({places}); writing would destroy it.",
        "internal": "It is an internal disk (transport {tran}, not removable).",
        "not_removable": "It is not a removable drive (transport {tran}).",
        "read_only": "The drive is read-only; an image cannot be written to it.",
        "ro_unknown": "It is not recorded whether the drive is read-only (no RO column).",
        "too_small": "It is too small for an OS image ({size}, at least {min} needed).",
        "size_unknown": "Its size is unknown, so it cannot be confirmed large enough.",
        "os_content": (
            "It holds an operating system or an encrypted volume ({what}); writing would "
            "destroy it."
        ),
        "mounted": "A partition is mounted ({places}); unmount it first and check what is on it.",
        "esp_present": (
            "It has an EFI System Partition but no live-medium marks; it may hold an "
            "installed system."
        ),
        "has_data": (
            "It holds {count} partition(s) with {what}; writing will erase all existing data."
        ),
        "live_media": "It looks like a previously written live ISO or installer medium.",
        "empty": "It is empty and has no partitions.",
        "removable_ok": "It is a removable drive (transport {tran}).",
        "writable_ok": "It is writable.",
        "unmounted_ok": "Nothing on it is mounted.",
        "large_enough": "It is large enough ({size}).",
        "overwrite": "Writing an image erases everything on the drive.",
    },
    "uk": {
        "title": (
            "Звіт про диск (зі записаного виводу lsblk/blkid; нічого не змонтовано й не змінено)"
        ),
        "drive": "Диск {name}",
        "model": "Модель: {model}",
        "size": "Розмір: {size}",
        "transport": "Підключення: {tran}; знімний: {rm}; лише читання: {ro}",
        "yes": "так",
        "no": "ні",
        "unknown": "невідомо",
        "contents": "Що на ньому:",
        "part_line": "  {name}: {size}, {fs}{label}{mounts}",
        "label": ', мітка "{label}"',
        "mounted_at": ", змонтовано в {mp}",
        "no_parts": "  (розділів немає)",
        "signs": "Ознаки: {signs}",
        "verdict_safe": (
            "Висновок: БЕЗПЕЧНО писати образ (усе, що на ньому є, все одно буде перезаписано)."
        ),
        "verdict_caution": "Висновок: ОБЕРЕЖНО - підтвердьте перед записом; не пишіть наосліп.",
        "verdict_unsafe": "Висновок: НЕБЕЗПЕЧНО - не пишіть образ на цей диск.",
        "why": "Чому:",
        "passed": "Пройдені перевірки:",
        "selected": "(вибрано за {part}, який є на цьому диску)",
        "not_a_drive": "Це не фізичний диск ({kind}).",
        "system_disk": "На цьому диску працює поточна система ({places}); запис її знищить.",
        "internal": "Це внутрішній диск (підключення {tran}, не знімний).",
        "not_removable": "Це не знімний диск (підключення {tran}).",
        "read_only": "Диск лише для читання; записати на нього образ не можна.",
        "ro_unknown": "Не записано, чи диск лише для читання (немає стовпця RO).",
        "too_small": "Він замалий для образу системи ({size}, потрібно щонайменше {min}).",
        "size_unknown": "Його розмір невідомий, тож не можна підтвердити, що він достатній.",
        "os_content": (
            "На ньому є операційна система або зашифрований том ({what}); запис її знищить."
        ),
        "mounted": (
            "Розділ змонтовано ({places}); спершу відмонтуйте його і перевірте, що на ньому."
        ),
        "esp_present": (
            "На ньому є системний розділ EFI, але немає ознак live-носія; там може бути "
            "встановлена система."
        ),
        "has_data": "На ньому {count} розділ(ів) із {what}; запис зітре всі наявні дані.",
        "live_media": "Схоже на раніше записаний live ISO або встановлювальний носій.",
        "empty": "Він порожній і не має розділів.",
        "removable_ok": "Це знімний диск (підключення {tran}).",
        "writable_ok": "На нього можна записувати.",
        "unmounted_ok": "Нічого на ньому не змонтовано.",
        "large_enough": "Його розмір достатній ({size}).",
        "overwrite": "Запис образу стирає все, що є на диску.",
    },
    "es": {
        "title": (
            "Informe de unidad (de la salida guardada de lsblk/blkid; no se montó ni cambió nada)"
        ),
        "drive": "Unidad {name}",
        "model": "Modelo: {model}",
        "size": "Tamaño: {size}",
        "transport": "Conexión: {tran}; extraíble: {rm}; solo lectura: {ro}",
        "yes": "sí",
        "no": "no",
        "unknown": "desconocido",
        "contents": "Qué contiene:",
        "part_line": "  {name}: {size}, {fs}{label}{mounts}",
        "label": ', etiqueta "{label}"',
        "mounted_at": ", montada en {mp}",
        "no_parts": "  (sin particiones)",
        "signs": "Señales: {signs}",
        "verdict_safe": (
            "Veredicto: SEGURO para escribir una imagen (todo lo que haya se "
            "sobrescribirá igualmente)."
        ),
        "verdict_caution": (
            "Veredicto: PRECAUCIÓN - confirme antes de escribir; no escriba a ciegas."
        ),
        "verdict_unsafe": "Veredicto: NO SEGURO - no escriba una imagen en esta unidad.",
        "why": "Por qué:",
        "passed": "Comprobaciones superadas:",
        "selected": "(seleccionada por {part}, que está en esta unidad)",
        "not_a_drive": "No es una unidad física ({kind}).",
        "system_disk": (
            "El sistema en ejecución usa esta unidad ({places}); escribir lo destruiría."
        ),
        "internal": "Es un disco interno (conexión {tran}, no extraíble).",
        "not_removable": "No es una unidad extraíble (conexión {tran}).",
        "read_only": "La unidad es de solo lectura; no se puede escribir una imagen en ella.",
        "ro_unknown": "No consta si la unidad es de solo lectura (falta la columna RO).",
        "too_small": (
            "Es demasiado pequeña para una imagen del sistema ({size}, se necesitan al "
            "menos {min})."
        ),
        "size_unknown": (
            "Su tamaño es desconocido, así que no se puede confirmar que sea suficiente."
        ),
        "os_content": (
            "Contiene un sistema operativo o un volumen cifrado ({what}); escribir lo destruiría."
        ),
        "mounted": (
            "Hay una partición montada ({places}); desmóntela primero y compruebe qué contiene."
        ),
        "esp_present": (
            "Tiene una partición del sistema EFI pero ninguna señal de medio live; "
            "puede contener un sistema instalado."
        ),
        "has_data": (
            "Contiene {count} partición(es) con {what}; escribir borrará todos los datos "
            "existentes."
        ),
        "live_media": "Parece un ISO live o medio de instalación escrito anteriormente.",
        "empty": "Está vacía y no tiene particiones.",
        "removable_ok": "Es una unidad extraíble (conexión {tran}).",
        "writable_ok": "Se puede escribir en ella.",
        "unmounted_ok": "Nada en ella está montado.",
        "large_enough": "Su tamaño es suficiente ({size}).",
        "overwrite": "Escribir una imagen borra todo lo que hay en la unidad.",
    },
}

ERRORS: dict[str, dict[str, str]] = {
    "en": {
        "off": "drive_report is off: set {env}=1 or pass --enable",
        "no_input": "no input: pass --lsblk FILE with recorded lsblk -J output",
        "missing": "file not found: {path}",
        "denied": "permission denied: {path}",
        "not_regular": "not a regular file (symbolic link, FIFO or device): {path}",
        "cannot_read": "cannot read {path} ({why})",
        "too_big": "{path} is larger than the limit of {limit} bytes",
        "nul": "{path} contains NUL bytes",
        "not_utf8": "{path} is not valid UTF-8",
        "bad_json": "lsblk input is not valid JSON ({why})",
        "too_deep": "JSON nesting deeper than {limit}",
        "tree_deep": "device tree deeper than {limit}",
        "too_many": "more than {limit} devices",
        "not_object": "lsblk JSON root must be an object",
        "no_blockdevices": "lsblk JSON must contain a 'blockdevices' list",
        "empty_list": "lsblk JSON lists no block devices",
        "bad_entry": "lsblk blockdevices contains an entry that is not an object",
        "bad_children": "children of {name} is not a list of objects",
        "no_name": "a device in lsblk JSON has no name",
        "too_many_lines": "blkid input has more than {limit} lines",
        "line_long": "a blkid line is longer than {limit} characters",
        "bad_blkid": (
            "blkid input has a line that is neither 'device: KEY=...' nor 'KEY=value': {line}"
        ),
        "no_device": "--device {device} is not in the lsblk input",
        "bad_min": "--min-bytes must be a positive size",
    },
    "uk": {
        "off": "drive_report вимкнено: задайте {env}=1 або передайте --enable",
        "no_input": "немає вхідних даних: передайте --lsblk FILE зі записаним виводом lsblk -J",
        "missing": "файл не знайдено: {path}",
        "denied": "немає доступу: {path}",
        "not_regular": "не звичайний файл (символьне посилання, FIFO або пристрій): {path}",
        "cannot_read": "не вдалося прочитати {path} ({why})",
        "too_big": "{path} більший за ліміт {limit} байтів",
        "nul": "{path} містить байти NUL",
        "not_utf8": "{path} не є коректним UTF-8",
        "bad_json": "вхід lsblk не є коректним JSON ({why})",
        "too_deep": "вкладеність JSON глибша за {limit}",
        "tree_deep": "дерево пристроїв глибше за {limit}",
        "too_many": "більше ніж {limit} пристроїв",
        "not_object": "корінь JSON lsblk має бути об'єктом",
        "no_blockdevices": "JSON lsblk має містити список 'blockdevices'",
        "empty_list": "JSON lsblk не містить жодного блокового пристрою",
        "bad_entry": "blockdevices lsblk містить запис, що не є об'єктом",
        "bad_children": "children у {name} не є списком об'єктів",
        "no_name": "пристрій у JSON lsblk не має назви",
        "too_many_lines": "вхід blkid має більше ніж {limit} рядків",
        "line_long": "рядок blkid довший за {limit} символів",
        "bad_blkid": (
            "у вході blkid є рядок, що не є ні 'пристрій: KEY=...', ні 'KEY=value': {line}"
        ),
        "no_device": "--device {device} немає у вході lsblk",
        "bad_min": "--min-bytes має бути додатним розміром",
    },
    "es": {
        "off": "drive_report está desactivado: defina {env}=1 o pase --enable",
        "no_input": "sin entrada: pase --lsblk FILE con la salida guardada de lsblk -J",
        "missing": "archivo no encontrado: {path}",
        "denied": "permiso denegado: {path}",
        "not_regular": "no es un archivo normal (enlace simbólico, FIFO o dispositivo): {path}",
        "cannot_read": "no se puede leer {path} ({why})",
        "too_big": "{path} supera el límite de {limit} bytes",
        "nul": "{path} contiene bytes NUL",
        "not_utf8": "{path} no es UTF-8 válido",
        "bad_json": "la entrada de lsblk no es JSON válido ({why})",
        "too_deep": "anidamiento JSON más profundo que {limit}",
        "tree_deep": "árbol de dispositivos más profundo que {limit}",
        "too_many": "más de {limit} dispositivos",
        "not_object": "la raíz del JSON de lsblk debe ser un objeto",
        "no_blockdevices": "el JSON de lsblk debe contener una lista 'blockdevices'",
        "empty_list": "el JSON de lsblk no lista ningún dispositivo de bloques",
        "bad_entry": "blockdevices de lsblk contiene una entrada que no es un objeto",
        "bad_children": "children de {name} no es una lista de objetos",
        "no_name": "un dispositivo del JSON de lsblk no tiene nombre",
        "too_many_lines": "la entrada de blkid tiene más de {limit} líneas",
        "line_long": "una línea de blkid supera {limit} caracteres",
        "bad_blkid": (
            "la entrada de blkid tiene una línea que no es 'dispositivo: KEY=...' ni "
            "'KEY=value': {line}"
        ),
        "no_device": "--device {device} no está en la entrada de lsblk",
        "bad_min": "--min-bytes debe ser un tamaño positivo",
    },
}


def _fmt(text: str, params: Mapping[str, Any]) -> str:
    safe = {
        k: (shown(v, 300) if k in ("path", "line", "device", "why", "name") else v)
        for k, v in params.items()
    }
    try:
        return text.format(**safe)
    except (KeyError, IndexError, ValueError):
        return text


def role_list(roles: Sequence[str], lang: str) -> str:
    table = ROLE_TEXT[lang]
    return ", ".join(table.get(r, r) for r in roles)


def reason_text(code: str, params: Mapping[str, Any], lang: str) -> str:
    p = dict(params)
    if "what" in p:
        p["what"] = role_list(str(p["what"]).split(","), lang)
    return _fmt(M[lang].get(code, code), p)


def _yn(v: bool | None, t: Mapping[str, str]) -> str:
    return t["unknown"] if v is None else (t["yes"] if v else t["no"])


def drive_json(d: Drive, lang: str, selected: str | None) -> dict[str, Any]:
    n = d.node
    return {
        "name": n.name,
        "selected_by": selected,
        "model": n.model,
        "vendor": n.vendor,
        "size_bytes": n.size,
        "size": human_size(n.size),
        "transport": n.tran,
        "removable": d.removable,
        "rm": n.rm,
        "hotplug": n.hotplug,
        "read_only": n.ro,
        "partition_table": n.pttype,
        "empty": d.empty,
        "live_medium": d.live,
        "contents": d.contents,
        "contents_text": role_list(d.contents, lang),
        "partitions": d.parts,
        "verdict": d.verdict,
        "verdict_text": M[lang]["verdict_" + d.verdict],
        "reasons": [{"code": c, "text": reason_text(c, p, lang)} for c, p in d.reasons],
        "checks_passed": [{"code": c, "text": reason_text(c, p, lang)} for c, p in d.passed],
    }


def render_text(drives: Sequence[tuple[Drive, str | None]], lang: str) -> str:
    t = M[lang]
    lines = [t["title"], ""]
    for d, selected in drives:
        n = d.node
        head = t["drive"].format(name=n.name)
        if selected:
            head += " " + t["selected"].format(part=selected)
        lines.append(head)
        if n.model or n.vendor:
            lines.append(
                "  " + t["model"].format(model=" ".join(x for x in (n.vendor, n.model) if x))
            )
        lines.append("  " + t["size"].format(size=human_size(n.size)))
        lines.append(
            "  "
            + t["transport"].format(
                tran=n.tran or t["unknown"],
                rm=_yn(d.removable, t),
                ro=_yn(n.ro, t),
            )
        )
        lines.append("  " + t["contents"])
        kids = [c for c in n.walk() if c is not n]
        if not kids:
            fs = n.fstype or ""
            if fs or n.label:
                lines.append(
                    _fmt(
                        t["part_line"],
                        {
                            "name": n.name,
                            "size": human_size(n.size),
                            "fs": fs or "-",
                            "label": _fmt(t["label"], {"label": n.label}) if n.label else "",
                            "mounts": "".join(_fmt(t["mounted_at"], {"mp": mp}) for mp in n.mounts),
                        },
                    )
                )
            else:
                lines.append(t["no_parts"])
        for c in kids:
            label = c.label or c.partlabel
            lines.append(
                _fmt(
                    t["part_line"],
                    {
                        "name": ("    " + c.name) if c not in n.children else c.name,
                        "size": human_size(c.size),
                        "fs": c.fstype or c.kind or "-",
                        "label": _fmt(t["label"], {"label": label}) if label else "",
                        "mounts": "".join(_fmt(t["mounted_at"], {"mp": mp}) for mp in c.mounts),
                    },
                )
            )
        if d.contents:
            lines.append("  " + t["signs"].format(signs=role_list(d.contents, lang)))
        lines.append("  " + t["verdict_" + d.verdict])
        if d.reasons:
            lines.append("  " + t["why"])
            for c, p in d.reasons:
                lines.append("    - " + reason_text(c, p, lang))
        if d.verdict == "safe" or d.passed:
            lines.append("  " + t["passed"])
            for c, p in d.passed:
                lines.append("    - " + reason_text(c, p, lang))
        if d.verdict == "safe":
            lines.append("  " + t["overwrite"])
        lines.append("")
    return "\n".join(lines)


# --- command line ------------------------------------------------------------------------


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Any:
        self.print_usage(sys.stderr)
        print(f"{self.prog}: error: {shown(message, 300)}", file=sys.stderr)
        raise SystemExit(2)


def build_parser() -> argparse.ArgumentParser:
    p = _Parser(
        prog="drive_report.py",
        description=(
            "Explain from recorded lsblk -J and blkid output what is on a drive and whether"
            " it is safe to write an OS image to it (uk, en, es). Runs no commands and mounts"
            f" nothing. Switched off unless {ENABLE_ENV}=1 or --enable."
        ),
    )
    p.add_argument("--enable", action="store_true", help="run even if the environment flag is off")
    p.add_argument("--lsblk", metavar="FILE", help="recorded output of lsblk -J (JSON)")
    p.add_argument("--blkid", metavar="FILE", help="recorded output of blkid or blkid -o export")
    p.add_argument("--device", metavar="DEV", help="only the drive DEV (or the drive holding it)")
    p.add_argument(
        "--min-bytes",
        metavar="SIZE",
        default=str(DEFAULT_MIN_BYTES),
        help="smallest drive that can hold an OS image (bytes or e.g. 4G; default 4 GiB)",
    )
    p.add_argument("--lang", choices=LANGUAGES, default="en")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    return p


def flag_on(env: Mapping[str, str]) -> bool:
    return env.get(ENABLE_ENV, "").strip().lower() in ("1", "true", "yes", "on")


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    env = os.environ if env is None else env
    argv = list(sys.argv[1:] if argv is None else argv)
    lang = "en"
    for i, a in enumerate(argv):
        if a.startswith("--lang="):
            lang = a.split("=", 1)[1]
        elif a == "--lang" and i + 1 < len(argv):
            lang = argv[i + 1]
    if lang not in LANGUAGES:
        lang = "en"
    args = build_parser().parse_args(argv)
    lang = args.lang
    err = ERRORS[lang]
    if not args.enable and not flag_on(env):
        print(_fmt(err["off"], {"env": ENABLE_ENV}), file=sys.stderr)
        return 2
    try:
        if not args.lsblk:
            raise InputError("no_input")
        min_bytes = parse_size(args.min_bytes)
        if not min_bytes:
            raise InputError("bad_min")
        tops = parse_lsblk(read_regular(args.lsblk))
        if args.blkid:
            enrich(tops, parse_blkid(read_regular(args.blkid)))
        chosen = select(tops, args.device)
    except InputError as e:
        print("drive_report: " + _fmt(err.get(e.key, e.key), e.params), file=sys.stderr)
        return 2
    except RecursionError:
        print("drive_report: " + _fmt(err["too_deep"], {"limit": MAX_JSON_DEPTH}), file=sys.stderr)
        return 2

    drives = [(evaluate(t, min_bytes), sel) for t, sel in chosen]
    overall = (
        "safe"
        if all(d.verdict == "safe" for d, _ in drives)
        else ("unsafe" if any(d.verdict == "unsafe" for d, _ in drives) else "caution")
    )
    code = 0 if overall == "safe" else 1
    if args.json:
        out = {
            "schema": VERSION,
            "language": lang,
            "overall": overall,
            "exit": code,
            "min_bytes": min_bytes,
            "read_only": True,
            "mounted_anything": False,
            "drives": [drive_json(d, lang, sel) for d, sel in drives],
        }
        print(json.dumps(out, ensure_ascii=False, sort_keys=True, indent=2))
    else:
        sys.stdout.write(render_text(drives, lang))
    return code


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    sys.exit(main())
