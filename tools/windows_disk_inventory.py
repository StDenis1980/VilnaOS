#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only inventory of a mounted Windows disk, without file or user names (D192).

    python3 tools/windows_disk_inventory.py scan PATH [--json]
        [--max-entries N] [--max-depth N] [--max-seconds S] [--cloud-only]

PATH is the root of a mounted Windows disk (for example a folder with
Windows/, Users/ and Program Files/). The tool walks the tree and prints a
summary:

* the size of the file system (total and used) and its type, from the mount
  table (/proc/self/mountinfo), not from the disk;
* the number of user profiles under Users/ (Public, Default, Default User,
  All Users and the default templates are not counted), labelled user1, user2
  in the order found, never by name;
* the number and size of files by category: documents, images, video, music,
  archives, programs, other; by extension only;
* browser profiles (Firefox, Chrome, Edge): present or not, and their size;
* Outlook data files (.pst, .ost): present or not, and their size;
* Steam libraries (a steamapps folder): present or not, and their size;
* BitLocker: "not visible from the mounted file system" unless the mount
  table names a BitLocker type; the metadata lives outside the file system;
* hiberfil.sys in the root: a warning that Windows is hibernated or uses fast
  startup, so writing to the disk is not safe.

No file name, folder name or user name is printed, in text or in JSON.
Nothing is written: the walk uses directory listings and lstat only, and no
file content is opened. Symbolic links and reparse points shown as links are
counted, never followed. The walk stays on the device of PATH, so a mount
point inside the tree is not entered. Limits: the number of entries
(--max-entries, 2 000 000 by default), the depth (--max-depth, 64) and the
time (--max-seconds, 600). When a limit is reached, the summary says that the
counts are "at least".

Exit codes: 0 the walk finished; 1 the walk stopped at a limit, or hiberfil.sys
was found (a warning); 2 usage, the tool is switched off, or PATH is not a
readable folder.

With --cloud-only, or VILNA_WINDOWS_DISK_CLOUD_ONLY=1 (off by default), the
walk also looks for OneDrive "Files On-Demand" files whose content is only in
the cloud, and warns that their content will not be copied:

* certain: the Windows attributes from the extended attribute
  system.ntfs_attrib_be have OFFLINE, RECALL_ON_OPEN or
  RECALL_ON_DATA_ACCESS. UNPINNED alone, a reparse point alone or a sparse
  file are not enough;
* heuristic, only when the attributes cannot be read: the file has a size but
  no allocated blocks, and it has a Cloud Files reparse tag (0x9000001A to
  0x9000F01A, from system.ntfs_reparse_data) or lies in a OneDrive folder;
* ntfs-3g without a plugin shows a cloud folder as a symbolic link to
  "unsupported reparse tag 0x9000?01a"; such folders are counted as cloud
  folders that cannot be read, and never followed.

Only extended attributes and link targets are read, never file content.
Exit code 1 also when any cloud-only warning was printed.

With --details --json and VILNA_WINDOWS_COPY_PLAN=1 (off by default), the JSON
also has a "details" section for tools/windows_copy_plan.py. Unlike the default
output, this section contains file and user names and must be kept private.

Stdlib only, no network, no root. Switched off unless
VILNA_WINDOWS_DISK_INVENTORY=1.
"""

from __future__ import annotations

import argparse
import gettext
import json
import os
import re
import stat
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True

DOMAIN = "windows_disk_inventory"
ENV_FLAG = "VILNA_WINDOWS_DISK_INVENTORY"

DEFAULT_MAX_ENTRIES = 2_000_000
DEFAULT_MAX_DEPTH = 64
DEFAULT_MAX_SECONDS = 600.0
HARD_MAX_ENTRIES = 50_000_000
HARD_MAX_DEPTH = 256
HARD_MAX_SECONDS = 86_400.0

CATEGORIES: dict[str, frozenset[str]] = {
    "documents": frozenset(
        [
            "pdf",
            "doc",
            "docx",
            "docm",
            "odt",
            "rtf",
            "txt",
            "xls",
            "xlsx",
            "xlsm",
            "ods",
            "csv",
            "ppt",
            "pptx",
            "pptm",
            "odp",
            "epub",
            "md",
        ]
    ),
    "images": frozenset(
        [
            "jpg",
            "jpeg",
            "png",
            "gif",
            "bmp",
            "tif",
            "tiff",
            "webp",
            "heic",
            "heif",
            "svg",
            "ico",
            "raw",
            "cr2",
            "nef",
            "arw",
            "dng",
        ]
    ),
    "video": frozenset(
        [
            "mp4",
            "mkv",
            "avi",
            "mov",
            "wmv",
            "webm",
            "m4v",
            "mpg",
            "mpeg",
            "3gp",
            "flv",
            "mts",
            "m2ts",
        ]
    ),
    "music": frozenset(
        [
            "mp3",
            "flac",
            "wav",
            "ogg",
            "oga",
            "m4a",
            "aac",
            "wma",
            "opus",
            "aiff",
            "alac",
            "mid",
            "midi",
        ]
    ),
    "archives": frozenset(
        ["zip", "7z", "rar", "tar", "gz", "tgz", "bz2", "xz", "zst", "cab", "iso"]
    ),
    "programs": frozenset(["exe", "msi", "msix", "appx", "dll", "sys", "bat", "cmd", "com", "ps1"]),
}
CATEGORY_ORDER = (*CATEGORIES, "other")
EXT_CATEGORY = {ext: cat for cat, exts in CATEGORIES.items() for ext in exts}

# --- OneDrive "cloud-only" files (D284), behind CLOUD_ENV_FLAG or --cloud-only ---

CLOUD_ENV_FLAG = "VILNA_WINDOWS_DISK_CLOUD_ONLY"

FILE_ATTRIBUTE_REPARSE_POINT = 0x00000400
FILE_ATTRIBUTE_OFFLINE = 0x00001000
FILE_ATTRIBUTE_UNPINNED = 0x00100000
FILE_ATTRIBUTE_RECALL_ON_OPEN = 0x00040000
FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x00400000
# Windows sets these on a file whose content is not on the disk (Files On-Demand).
# UNPINNED alone only says the file may be freed later; its content can still be here.
CLOUD_ONLY_ATTRIBUTES = (
    FILE_ATTRIBUTE_OFFLINE | FILE_ATTRIBUTE_RECALL_ON_OPEN | FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS
)

# Both ntfs3 and ntfs-3g give the Windows attributes as this big-endian xattr.
XATTR_ATTRIBUTES = "system.ntfs_attrib_be"
# ntfs-3g gives the raw reparse point (little-endian items) as this xattr.
XATTR_REPARSE = "system.ntfs_reparse_data"
MAX_REPARSE_BYTES = 16 * 1024

# IO_REPARSE_TAG_CLOUD 0x9000001A .. IO_REPARSE_TAG_CLOUD_F 0x9000F01A: the
# 0x?000 bits name the cloud provider, the rest of the tag stays the same.
CLOUD_TAG_BASE = 0x9000001A
CLOUD_TAG_MASK = 0xFFFF0FFF

# ntfs-3g without a plugin shows a reparse point it cannot read as a symbolic
# link to "unsupported reparse tag 0x…" (older releases: "unsupported reparse point").
UNSUPPORTED_LINK = "unsupported reparse"
_LINK_TAG = re.compile(r"0x([0-9a-fA-F]{1,8})")

# Folder names of OneDrive in a Windows home, used only when the attributes
# cannot be read. "OneDrive - Company" is OneDrive for work or school.
ONEDRIVE_NAMES = ("onedrive",)


def cloud_enabled(env: Mapping[str, str] | None = None) -> bool:
    env = os.environ if env is None else env
    return env.get(CLOUD_ENV_FLAG, "").strip().lower() in ("1", "true", "yes", "on")


def is_cloud_tag(tag: int) -> bool:
    return (tag & CLOUD_TAG_MASK) == CLOUD_TAG_BASE


def is_onedrive_name(name: str) -> bool:
    n = name.casefold()
    return any(n == base or n.startswith(base + " -") for base in ONEDRIVE_NAMES)


def _getxattr(path: str, name: str) -> bytes | None:
    """The xattr value, or None when it is missing, unsupported or unreadable."""
    try:
        return os.getxattr(path, name, follow_symlinks=False)
    except (OSError, ValueError, AttributeError):
        return None


def ntfs_attributes(path: str) -> int | None:
    """The Windows attributes of an entry on NTFS, or None if they cannot be read."""
    raw = _getxattr(path, XATTR_ATTRIBUTES)
    if raw is None or len(raw) != 4:
        return None
    return int.from_bytes(raw, "big")


def reparse_tag(path: str) -> int | None:
    """The reparse tag of an entry, or None if there is no readable reparse data."""
    raw = _getxattr(path, XATTR_REPARSE)
    if raw is None or not 8 <= len(raw) <= MAX_REPARSE_BYTES:
        return None
    return int.from_bytes(raw[:4], "little")


def unsupported_link_tag(path: str) -> tuple[bool, int | None]:
    """(is ntfs-3g's stand-in link, reparse tag named in its target or None)."""
    try:
        target = os.readlink(path)
    except (OSError, ValueError):
        return False, None
    if not target.lower().startswith(UNSUPPORTED_LINK):
        return False, None
    m = _LINK_TAG.search(target)
    return True, int(m.group(1), 16) if m else None


@dataclass
class CloudReport:
    certain_files: int = 0
    certain_bytes: int = 0
    heuristic_files: int = 0
    heuristic_bytes: int = 0
    unreadable_cloud_folders: int = 0
    unreadable_reparse_links: int = 0
    files_without_attributes: int = 0


def classify_cloud_file(
    path: str, st: os.stat_result, in_onedrive: bool, report: CloudReport
) -> str | None:
    """ "certain", "heuristic" or None for one regular file.

    Certain: the Windows attributes say OFFLINE, RECALL_ON_OPEN or
    RECALL_ON_DATA_ACCESS. When the attributes can be read and say none of
    these, the file is on the disk, even if it is sparse or has a cloud tag.
    Heuristic: the attributes cannot be read, and the file has a size but no
    allocated blocks (it reads as zeros) and is a cloud placeholder (cloud
    reparse tag) or lies inside a OneDrive folder. A sparse file elsewhere is
    never counted.
    """
    attrs = ntfs_attributes(path)
    if attrs is not None:
        return "certain" if attrs & CLOUD_ONLY_ATTRIBUTES else None
    report.files_without_attributes += 1
    if st.st_size <= 0 or st.st_blocks != 0:
        return None
    tag = reparse_tag(path)
    if tag is not None and is_cloud_tag(tag):
        return "heuristic"
    if in_onedrive:
        return "heuristic"
    return None


def folder_in_onedrive(path: str, name: str, parent_in_onedrive: bool) -> bool:
    """Whether a folder is inside OneDrive, by an ancestor, its reparse tag or its name."""
    if parent_in_onedrive:
        return True
    tag = reparse_tag(path)
    if tag is not None and is_cloud_tag(tag):
        return True
    return is_onedrive_name(name)


NOT_PROFILES = frozenset({"public", "default", "default user", "all users", "default user.windows"})
MAIL_EXT = frozenset({"pst", "ost"})

# Browser profile folders, relative to a user profile, lower case.
BROWSERS: dict[str, tuple[str, ...]] = {
    "firefox": ("appdata", "roaming", "mozilla", "firefox", "profiles"),
    "chrome": ("appdata", "local", "google", "chrome", "user data"),
    "edge": ("appdata", "local", "microsoft", "edge", "user data"),
}


def _(text: str) -> str:
    return gettext.dgettext(DOMAIN, text)


def enabled(env: Mapping[str, str] | None = None) -> bool:
    env = os.environ if env is None else env
    return env.get(ENV_FLAG, "").strip().lower() in ("1", "true", "yes", "on")


@dataclass
class Counter:
    files: int = 0
    size: int = 0

    def add(self, size: int) -> None:
        self.files += 1
        self.size += size


@dataclass
class Inventory:
    categories: dict[str, Counter] = field(
        default_factory=lambda: {c: Counter() for c in CATEGORY_ORDER}
    )
    profiles: int = 0
    browsers: dict[str, Counter] = field(default_factory=lambda: {b: Counter() for b in BROWSERS})
    browser_dirs: dict[str, int] = field(default_factory=lambda: {b: 0 for b in BROWSERS})
    mail: Counter = field(default_factory=Counter)
    steam: Counter = field(default_factory=Counter)
    steam_dirs: int = 0
    folders: int = 0
    links: int = 0
    special: int = 0
    unreadable: int = 0
    other_devices: int = 0
    entries: int = 0
    stopped: list[str] = field(default_factory=list)
    hiberfil: bool = False
    too_deep: int = 0
    cloud: CloudReport | None = None
    details: Any = field(default=None, repr=False)


def extension(name: str) -> str:
    base = name.rsplit("/", 1)[-1]
    if "." not in base.strip("."):
        return ""
    return base.rsplit(".", 1)[-1].lower()


def category_of(name: str) -> str:
    return EXT_CATEGORY.get(extension(name), "other")


def mount_info(path: Path, mountinfo: str = "/proc/self/mountinfo") -> tuple[str, str]:
    """(file system type, source) of the mount that holds path; ("unknown", "") if not found."""
    try:
        target = os.path.realpath(path)
        with open(mountinfo, encoding="utf-8", errors="replace") as fh:
            lines = fh.read(4 << 20).splitlines()
    except OSError:
        return "unknown", ""
    best = ""
    result = ("unknown", "")
    for line in lines:
        left, sep, right = line.partition(" - ")
        if not sep:
            continue
        fields = left.split()
        rfields = right.split()
        if len(fields) < 5 or len(rfields) < 2:
            continue
        mp = fields[4].replace("\\040", " ").replace("\\011", "\t").replace("\\134", "\\")
        mp_cmp = mp.rstrip("/") or "/"
        under = target == mp_cmp or target.startswith(mp_cmp.rstrip("/") + "/") or mp_cmp == "/"
        if under and len(mp_cmp) >= len(best):
            best = mp_cmp
            result = (rfields[0], rfields[1])
    return result


def fs_size(path: Path) -> tuple[int, int] | None:
    try:
        st = os.statvfs(path)
    except OSError:
        return None
    total = st.f_blocks * st.f_frsize
    used = (st.f_blocks - st.f_bfree) * st.f_frsize
    return total, used


def walk(
    root: Path,
    max_entries: int = DEFAULT_MAX_ENTRIES,
    max_depth: int = DEFAULT_MAX_DEPTH,
    max_seconds: float = DEFAULT_MAX_SECONDS,
    clock=time.monotonic,
    cloud: bool = False,
    details: bool = False,
) -> Inventory:
    inv = Inventory()
    if details:
        cloud = True
        here = str(Path(__file__).resolve().parent)
        if here not in sys.path:
            sys.path.insert(0, here)
        try:
            import windows_copy_plan
        except ImportError as e:
            raise RuntimeError("the copy plan module is not available") from e
        inv.details = windows_copy_plan.Details(root)
    det = inv.details

    def note(
        full: str,
        kind: str,
        size: int | None = None,
        cloud_kind: str | None = None,
        attributes: bool = False,
    ) -> None:
        if det is not None:
            det.add(full, kind, size, cloud_kind, attributes)

    if cloud:
        inv.cloud = CloudReport()
    root_dev = os.lstat(root).st_dev
    start = clock()
    # stack items: (path, depth, parts lower-case relative to root, inside browser,
    # inside steam, inside OneDrive)
    stack: list[tuple[str, int, tuple[str, ...], str | None, bool, bool]] = [
        (str(root), 0, (), None, False, False)
    ]
    profiles_seen: set[str] = set()
    while stack:
        if inv.entries >= max_entries:
            inv.stopped.append("entries")
            break
        if clock() - start > max_seconds:
            inv.stopped.append("time")
            break
        path, depth, parts, browser, steam, onedrive = stack.pop()
        try:
            it = os.scandir(path)
        except OSError:
            inv.unreadable += 1
            note(path, "unreadable")
            continue
        with it:
            while True:
                try:
                    entry = next(it)
                except StopIteration:
                    break
                except OSError:
                    inv.unreadable += 1
                    note(path, "unreadable")
                    break
                inv.entries += 1
                if inv.entries > max_entries:
                    inv.stopped.append("entries")
                    stack.clear()
                    break
                if inv.entries % 1000 == 0 and clock() - start > max_seconds:
                    inv.stopped.append("time")
                    stack.clear()
                    break
                try:
                    st = entry.stat(follow_symlinks=False)
                except OSError:
                    inv.unreadable += 1
                    note(entry.path, "unreadable")
                    continue
                name = entry.name
                lname = name.lower() if isinstance(name, str) else ""
                mode = st.st_mode
                if stat.S_ISLNK(mode):
                    inv.links += 1
                    link_kind = "link"
                    if inv.cloud is not None:
                        stand_in, tag = unsupported_link_tag(entry.path)
                        if stand_in and tag is not None and is_cloud_tag(tag):
                            inv.cloud.unreadable_cloud_folders += 1
                            link_kind = "cloud_link"
                        elif stand_in:
                            inv.cloud.unreadable_reparse_links += 1
                            link_kind = "reparse"
                    note(entry.path, link_kind)
                    continue
                if stat.S_ISDIR(mode):
                    inv.folders += 1
                    if st.st_dev != root_dev:
                        inv.other_devices += 1
                        note(entry.path, "other_device")
                        continue
                    note(entry.path, "dir", attributes=True)
                    child = (*parts, lname)
                    if (
                        len(parts) == 1
                        and parts[0] == "users"
                        and lname not in NOT_PROFILES
                        and name not in profiles_seen
                    ):
                        profiles_seen.add(name)
                        inv.profiles += 1
                        if det is not None:
                            det.profile(name)
                    b = browser
                    if len(child) >= 3 and child[0] == "users":
                        for bname, rel in BROWSERS.items():
                            if child[2:] == rel:
                                b = bname
                                inv.browser_dirs[bname] += 1
                    s = steam or lname == "steamapps"
                    if lname == "steamapps" and not steam:
                        inv.steam_dirs += 1
                    if depth + 1 > max_depth:
                        inv.too_deep += 1
                        if "depth" not in inv.stopped:
                            inv.stopped.append("depth")
                        note(entry.path, "too_deep")
                        continue
                    o = onedrive
                    if inv.cloud is not None:
                        o = folder_in_onedrive(entry.path, lname, onedrive)
                    stack.append((entry.path, depth + 1, child, b, s, o))
                    continue
                if not stat.S_ISREG(mode):
                    inv.special += 1
                    note(entry.path, "special")
                    continue
                size = st.st_size
                inv.categories[category_of(name)].add(size)
                kind = None
                if inv.cloud is not None:
                    kind = classify_cloud_file(entry.path, st, onedrive, inv.cloud)
                    if kind == "certain":
                        inv.cloud.certain_files += 1
                        inv.cloud.certain_bytes += size
                    elif kind == "heuristic":
                        inv.cloud.heuristic_files += 1
                        inv.cloud.heuristic_bytes += size
                if not parts and lname == "hiberfil.sys":
                    inv.hiberfil = True
                if extension(name) in MAIL_EXT:
                    inv.mail.add(size)
                if browser:
                    inv.browsers[browser].add(size)
                if steam:
                    inv.steam.add(size)
                note(entry.path, "file", size, kind, True)
    return inv


def human(n: int) -> str:
    units = ["B", "KiB", "MiB", "GiB", "TiB"]
    x = float(n)
    for u in units:
        if x < 1024 or u == units[-1]:
            return f"{int(x)} {u}" if u == "B" else f"{x:.1f} {u}"
        x /= 1024
    return f"{n} B"


def bitlocker_state(fstype: str, source: str) -> str:
    text = (fstype + " " + source).lower()
    if "bitlk" in text or "bitlocker" in text:
        return "encrypted (BitLocker type in the mount table)"
    return "not visible from the mounted file system"


def cloud_dict(c: CloudReport) -> dict:
    warnings = []
    if c.certain_files:
        warnings.append(
            _(
                "{n} files ({size}) are only in the cloud (OneDrive Files On-Demand); "
                "their content is not on this disk and will not be copied"
            ).format(n=c.certain_files, size=human(c.certain_bytes))
        )
    if c.unreadable_cloud_folders:
        warnings.append(
            _(
                "{n} cloud folders cannot be read by the NTFS driver in use "
                "(unsupported reparse point); the files inside are not visible and "
                "their content will not be copied"
            ).format(n=c.unreadable_cloud_folders)
        )
    if c.unreadable_reparse_links:
        warnings.append(
            _(
                "{n} folders are reparse points that the NTFS driver in use cannot read "
                "(unsupported reparse point, tag unknown); if they are cloud folders, the "
                "files inside are not visible and their content will not be copied"
            ).format(n=c.unreadable_reparse_links)
        )
    if c.heuristic_files:
        warnings.append(
            _(
                "{n} files ({size}) may be only in the cloud (heuristic: no data on the "
                "disk, Windows attributes not readable); their content will probably "
                "not be copied"
            ).format(n=c.heuristic_files, size=human(c.heuristic_bytes))
        )
    return {
        "certain_files": c.certain_files,
        "certain_bytes": c.certain_bytes,
        "heuristic_files": c.heuristic_files,
        "heuristic_bytes": c.heuristic_bytes,
        "unreadable_cloud_folders": c.unreadable_cloud_folders,
        "unreadable_reparse_links": c.unreadable_reparse_links,
        "files_without_attributes": c.files_without_attributes,
        "warnings": warnings,
    }


def as_dict(inv: Inventory, root: Path, mountinfo: str = "/proc/self/mountinfo") -> dict:
    fstype, source = mount_info(root, mountinfo)
    size = fs_size(root)
    d = {
        "filesystem": {
            "type": fstype if fstype.replace("-", "").replace("_", "").isalnum() else "unknown",
            "total_bytes": size[0] if size else None,
            "used_bytes": size[1] if size else None,
        },
        "user_profiles": {
            "count": inv.profiles,
            "labels": [f"user{i + 1}" for i in range(inv.profiles)],
        },
        "categories": {
            c: {"files": inv.categories[c].files, "bytes": inv.categories[c].size}
            for c in CATEGORY_ORDER
        },
        "browsers": {
            b: {
                "present": inv.browser_dirs[b] > 0,
                "files": inv.browsers[b].files,
                "bytes": inv.browsers[b].size,
            }
            for b in BROWSERS
        },
        "outlook_mail": {
            "present": inv.mail.files > 0,
            "files": inv.mail.files,
            "bytes": inv.mail.size,
        },
        "steam": {
            "present": inv.steam_dirs > 0,
            "libraries": inv.steam_dirs,
            "files": inv.steam.files,
            "bytes": inv.steam.size,
        },
        "bitlocker": bitlocker_state(fstype, source),
        "hibernation": {
            "hiberfil_present": inv.hiberfil,
            "warning": (
                _(
                    "hiberfil.sys found: Windows is hibernated or uses fast startup; "
                    "writing to this disk is not safe"
                )
                if inv.hiberfil
                else None
            ),
        },
        "walk": {
            "folders": inv.folders,
            "links_not_followed": inv.links,
            "special_files": inv.special,
            "unreadable": inv.unreadable,
            "other_devices_skipped": inv.other_devices,
            "entries": inv.entries,
            "stopped_by": sorted(set(inv.stopped)),
            "complete": not inv.stopped,
        },
    }
    if inv.cloud is not None:
        d["cloud_only"] = cloud_dict(inv.cloud)
    if inv.details is not None:
        d["details"] = inv.details.as_dict()
    return d


def render(d: dict) -> str:
    at_least = "" if d["walk"]["complete"] else _(" (at least; the walk stopped early)")
    fs = d["filesystem"]
    lines = [_("Windows disk inventory (read-only, no file or user names)")]
    if fs["total_bytes"] is not None:
        lines.append(
            _("File system: {t}, {total} total, {used} used").format(
                t=fs["type"], total=human(fs["total_bytes"]), used=human(fs["used_bytes"])
            )
        )
    else:
        lines.append(_("File system: {t}, size unknown").format(t=fs["type"]))
    up = d["user_profiles"]
    labels = ", ".join(up["labels"]) if up["labels"] else "-"
    lines.append(_("User profiles: {n} ({labels})").format(n=up["count"], labels=labels))
    lines.append(_("Files by category{more}:").format(more=at_least))
    for c in CATEGORY_ORDER:
        v = d["categories"][c]
        lines.append(f"  {c:10} {v['files']:>9}  {human(v['bytes'])}")
    lines.append(_("Browser profiles:"))
    for b, v in d["browsers"].items():
        state = _("present") if v["present"] else _("not found")
        lines.append(f"  {b:8} {state}, {v['files']} files, {human(v['bytes'])}")
    m = d["outlook_mail"]
    lines.append(
        _("Outlook data files: {s}, {n} files, {size}").format(
            s=_("present") if m["present"] else _("not found"), n=m["files"], size=human(m["bytes"])
        )
    )
    s = d["steam"]
    lines.append(
        _("Steam libraries: {s}, {n} libraries, {f} files, {size}").format(
            s=_("present") if s["present"] else _("not found"),
            n=s["libraries"],
            f=s["files"],
            size=human(s["bytes"]),
        )
    )
    lines.append(_("BitLocker: {s}").format(s=d["bitlocker"]))
    h = d["hibernation"]
    if h["hiberfil_present"]:
        lines.append(_("Warning: {w}").format(w=h["warning"]))
    else:
        lines.append(_("hiberfil.sys: not found in the root"))
    w = d["walk"]
    lines.append(
        _(
            "Walk: {f} folders, {l} links not followed, {u} unreadable, {o} other devices skipped"
        ).format(
            f=w["folders"],
            l=w["links_not_followed"],
            u=w["unreadable"],
            o=w["other_devices_skipped"],
        )
    )
    if not w["complete"]:
        lines.append(_("Stopped by limit: {s}").format(s=", ".join(w["stopped_by"])))
    c = d.get("cloud_only")
    if c is not None:
        lines.append(
            _(
                "Cloud-only files: {c} certain, {h} heuristic, {u} cloud folders not readable"
            ).format(
                c=c["certain_files"],
                h=c["heuristic_files"],
                u=c["unreadable_cloud_folders"],
            )
        )
        for warning in c["warnings"]:
            lines.append(_("Warning: {w}").format(w=warning))
    return "\n".join(lines)


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        print(f"{DOMAIN}: usage error", file=sys.stderr)
        raise SystemExit(2)


def _limit(value: str, kind, hard):
    v = kind(value)
    if not (0 < v <= hard):
        raise argparse.ArgumentTypeError("limit out of range")
    return v


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    given = list(sys.argv[1:] if argv is None else argv)
    parser = Parser(prog="windows_disk_inventory.py", description=_("Windows disk inventory."))
    parser.add_argument("command", choices=("scan",))
    parser.add_argument("path", metavar="PATH")
    parser.add_argument("--json", action="store_true")
    parser.add_argument(
        "--max-entries",
        type=lambda v: _limit(v, int, HARD_MAX_ENTRIES),
        default=DEFAULT_MAX_ENTRIES,
    )
    parser.add_argument(
        "--max-depth", type=lambda v: _limit(v, int, HARD_MAX_DEPTH), default=DEFAULT_MAX_DEPTH
    )
    parser.add_argument(
        "--max-seconds",
        type=lambda v: _limit(v, float, HARD_MAX_SECONDS),
        default=DEFAULT_MAX_SECONDS,
    )
    parser.add_argument("--cloud-only", action="store_true")
    parser.add_argument(
        "--details",
        action="store_true",
        help="include private paths for a copy plan (--json and VILNA_WINDOWS_COPY_PLAN=1)",
    )
    if not enabled(env) and not any(a in ("-h", "--help") for a in given):
        print(
            _("{d}: switched off. Set {flag}=1 to use it.").format(d=DOMAIN, flag=ENV_FLAG),
            file=sys.stderr,
        )
        return 2
    args = parser.parse_args(given)
    root = Path(args.path)
    try:
        st = os.lstat(root)
    except OSError:
        print(f"{DOMAIN}: " + _("cannot read PATH"), file=sys.stderr)
        return 2
    if stat.S_ISLNK(st.st_mode):
        print(f"{DOMAIN}: " + _("PATH is a symbolic link; give the folder itself"), file=sys.stderr)
        return 2
    if not stat.S_ISDIR(st.st_mode):
        print(f"{DOMAIN}: " + _("PATH is not a folder"), file=sys.stderr)
        return 2
    if not os.access(root, os.R_OK | os.X_OK):
        print(f"{DOMAIN}: " + _("PATH is not readable"), file=sys.stderr)
        return 2
    cloud = args.cloud_only or cloud_enabled(env)
    if args.details:
        e = os.environ if env is None else env
        on = e.get("VILNA_WINDOWS_COPY_PLAN", "").strip().lower() in ("1", "true", "yes", "on")
        if not on or not args.json:
            print(
                f"{DOMAIN}: --details needs --json and VILNA_WINDOWS_COPY_PLAN=1",
                file=sys.stderr,
            )
            return 2
        try:
            inv = walk(
                root, args.max_entries, args.max_depth, args.max_seconds, cloud=True, details=True
            )
        except RuntimeError as err:
            print(f"{DOMAIN}: {err}", file=sys.stderr)
            return 2
        print(
            f"{DOMAIN}: the detailed inventory contains file and user names; keep it private",
            file=sys.stderr,
        )
    else:
        inv = walk(root, args.max_entries, args.max_depth, args.max_seconds, cloud=cloud)
    d = as_dict(inv, root)
    print(json.dumps(d, indent=2, ensure_ascii=True) if args.json else render(d))
    if inv.stopped or inv.hiberfil:
        return 1
    if inv.cloud is not None and cloud_dict(inv.cloud)["warnings"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
