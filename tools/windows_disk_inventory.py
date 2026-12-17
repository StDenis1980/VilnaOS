#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only inventory of a mounted Windows disk, without file or user names (D192).

    python3 tools/windows_disk_inventory.py scan PATH [--json]
        [--max-entries N] [--max-depth N] [--max-seconds S]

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

Stdlib only, no network, no root. Switched off unless
VILNA_WINDOWS_DISK_INVENTORY=1.
"""

from __future__ import annotations

import argparse
import gettext
import json
import os
import stat
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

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
) -> Inventory:
    inv = Inventory()
    root_dev = os.lstat(root).st_dev
    start = clock()
    # stack items: (path, depth, parts lower-case relative to root, inside browser, inside steam)
    stack: list[tuple[str, int, tuple[str, ...], str | None, bool]] = [
        (str(root), 0, (), None, False)
    ]
    profiles_seen: set[str] = set()
    while stack:
        if inv.entries >= max_entries:
            inv.stopped.append("entries")
            break
        if clock() - start > max_seconds:
            inv.stopped.append("time")
            break
        path, depth, parts, browser, steam = stack.pop()
        try:
            it = os.scandir(path)
        except OSError:
            inv.unreadable += 1
            continue
        with it:
            while True:
                try:
                    entry = next(it)
                except StopIteration:
                    break
                except OSError:
                    inv.unreadable += 1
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
                    continue
                name = entry.name
                lname = name.lower() if isinstance(name, str) else ""
                mode = st.st_mode
                if stat.S_ISLNK(mode):
                    inv.links += 1
                    continue
                if stat.S_ISDIR(mode):
                    inv.folders += 1
                    if st.st_dev != root_dev:
                        inv.other_devices += 1
                        continue
                    child = (*parts, lname)
                    if (
                        len(parts) == 1
                        and parts[0] == "users"
                        and lname not in NOT_PROFILES
                        and name not in profiles_seen
                    ):
                        profiles_seen.add(name)
                        inv.profiles += 1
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
                        continue
                    stack.append((entry.path, depth + 1, child, b, s))
                    continue
                if not stat.S_ISREG(mode):
                    inv.special += 1
                    continue
                size = st.st_size
                inv.categories[category_of(name)].add(size)
                if not parts and lname == "hiberfil.sys":
                    inv.hiberfil = True
                if extension(name) in MAIL_EXT:
                    inv.mail.add(size)
                if browser:
                    inv.browsers[browser].add(size)
                if steam:
                    inv.steam.add(size)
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


def as_dict(inv: Inventory, root: Path, mountinfo: str = "/proc/self/mountinfo") -> dict:
    fstype, source = mount_info(root, mountinfo)
    size = fs_size(root)
    return {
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
    inv = walk(root, args.max_entries, args.max_depth, args.max_seconds)
    d = as_dict(inv, root)
    print(json.dumps(d, indent=2, ensure_ascii=True) if args.json else render(d))
    if inv.stopped or inv.hiberfil:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
