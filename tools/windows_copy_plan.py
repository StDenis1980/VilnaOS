#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Plan what to copy from a saved Windows disk inventory (D395, issue #613).

    python3 tools/windows_copy_plan.py INVENTORY.json --free-bytes N
        [--format text|json|both] [--lang uk|en|es] [--target-home PATH]
        [--profile userN] [--reserve-bytes N] [--include-hidden] [--include-programs]
        [--windisk WINDISK.json] [--bitlocker-locked] [--enable]

Reads only saved JSON. Nothing is copied, scanned, mounted or written, and no
disk or target folder is touched. With the anonymous inventory of
tools/windows_disk_inventory.py the result is an estimate by file type over the
whole disk. With the optional "details" section (the inventory's --details
option) the result maps user folders to folders in the Linux home and checks
every path. Everything is planned under "<home>/From Windows", so files already
in the Linux home are not overwritten.

Switched off unless VILNA_WINDOWS_COPY_PLAN=1 or --enable.
Exit codes: 0 a detailed plan fits and needs no attention; 1 the plan is an
estimate, does not fit, is incomplete or leaves out personal files; 2 switched
off, wrong call, or invalid input.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True

HERE = Path(__file__).resolve().parent
for _p in (str(HERE), str(HERE.parent / "windisk" / "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import drive_report as dr  # noqa: E402
import windows_disk_inventory as wdi  # noqa: E402
from vilna_windisk import scan as windisk  # noqa: E402

DOMAIN = "windows_copy_plan"
ENABLE_ENV = "VILNA_WINDOWS_COPY_PLAN"
LANGUAGES = ("en", "uk", "es")
MAX_INPUT_BYTES = 16 * 1024 * 1024
MAX_DETAIL_ENTRIES = 100_000
MAX_DETAIL_BYTES = 10 * 1024 * 1024
MAX_PATH_INPUT = 16_384
MAX_INT = 2**63 - 1
NAME_MAX = 255
PATH_MAX = 4096  # Linux PATH_MAX includes the terminating NUL
BLOCK = 4096
BASE_FOLDER = "From Windows"

ATTR_HIDDEN = 0x00000002
ATTR_SYSTEM = 0x00000004
ATTR_ENCRYPTED = 0x00004000

SYSTEM_ROOTS = frozenset(
    {
        "windows", "windows.old", "$recycle.bin", "recycler", "system volume information",
        "recovery", "$winreagent", "boot", "efi", "perflogs", "config.msi", "$windows.~bt",
        "$windows.~ws", "$sysreset",
    }
)  # fmt: skip
PROGRAM_ROOTS = frozenset(
    {
        "program files", "program files (x86)", "programdata", "program files (arm)",
        "xboxgames", "windowsapps",
    }
)  # fmt: skip
ROOT_SYSTEM_FILES = frozenset(
    {
        "pagefile.sys", "hiberfil.sys", "swapfile.sys", "bootmgr", "bootnxt", "bootsect.bak",
        "dumpstack.log", "dumpstack.log.tmp",
    }
)  # fmt: skip
METADATA_FILES = frozenset({"desktop.ini", "thumbs.db"})
APP_DATA = frozenset({"appdata", "local settings", "application data"})

FOLDERS: dict[str, str] = {
    "documents": "Documents",
    "my documents": "Documents",
    "pictures": "Pictures",
    "my pictures": "Pictures",
    "music": "Music",
    "my music": "Music",
    "videos": "Videos",
    "my videos": "Videos",
    "desktop": "Desktop",
    "downloads": "Downloads",
}
CLOUD_FOLDERS: dict[str, str] = dict(FOLDERS)
for _folder, _names in windisk.KNOWN_FOLDERS.items():
    for _name in _names:
        CLOUD_FOLDERS[_name.casefold()] = _folder

RESERVED = frozenset(
    {"con", "prn", "aux", "nul", "conin$", "conout$"}
    | {f"{p}{n}" for p in ("com", "lpt") for n in (*"0123456789", "\u00b9", "\u00b2", "\u00b3")}
)
INVALID_CHARS = frozenset('<>:"\\|?*')
BIDI = frozenset({0x061C, 0x200E, 0x200F, *range(0x202A, 0x202F), *range(0x2066, 0x206A)})

SUMMARY_TARGETS = {
    "documents": "Documents",
    "images": "Pictures",
    "music": "Music",
    "video": "Videos",
    "archives": "Archives",
    "other": "Other",
}
ENTRY_TYPES = frozenset(
    {"file", "dir", "link", "cloud_link", "reparse", "special", "unreadable", "other_device",
     "too_deep"}
)  # fmt: skip
GROUP_REASONS = frozenset({"system", "programs", "app_data", "browser", "games"})
ATTENTION = frozenset(
    {
        "cloud_only", "cloud_possible", "cloud_folder", "reparse", "efs", "bitlocker",
        "unreadable", "other_device", "path_too_long", "reserved_name", "unsafe_path",
        "invalid_name", "collision", "google_link", "special", "too_deep",
    }
)  # fmt: skip


class PlanError(Exception):
    """Invalid input; the message is safe to print."""


def fail(message: str) -> Any:
    raise PlanError(message)


def obj(value: Any, what: str, required: Sequence[str] = (), optional: Sequence[str] = ()) -> dict:
    if not isinstance(value, dict):
        fail(f"{what} must be an object")
    missing = set(required) - set(value)
    if missing:
        fail(f"{what}: missing field {sorted(missing)[0]}")
    if required and set(value) - set(required) - set(optional):
        fail(f"{what}: unknown field")
    return value


def num(value: Any, what: str) -> int:
    if type(value) is not int or not 0 <= value <= MAX_INT:
        fail(f"{what} must be a non-negative 64-bit integer")
    return value


def boolean(value: Any, what: str) -> bool:
    if type(value) is not bool:
        fail(f"{what} must be true or false")
    return value


def text(value: Any, what: str, limit: int = MAX_PATH_INPUT) -> str:
    if not isinstance(value, str) or len(value) > limit:
        fail(f"{what} must be text of limited length")
    return value


def counter(value: Any, what: str, extra: Sequence[str] = ()) -> tuple[int, int]:
    d = obj(value, what, ("files", "bytes", *extra))
    files = num(d["files"], f"{what}.files")
    size = num(d["bytes"], f"{what}.bytes")
    if files == 0 and size:
        fail(f"{what}: bytes without files")
    if "present" in extra:
        boolean(d["present"], f"{what}.present")
    return files, size


def is_cloud_folder(name: str) -> bool:
    n = name.casefold()
    return any(n == base or n.startswith(base + " -") for base in windisk.CLOUD_NAMES)


@dataclass(frozen=True)
class Area:
    category: str = ""
    owner: str | None = None
    parts: tuple[str, ...] = ()
    reason: str | None = None


def area(path: str, is_dir: bool = False) -> Area:
    """Where an entry belongs. Names of folders match exactly, ignoring case."""
    p = tuple(path.split("/"))
    low = tuple(x.casefold() for x in p)
    if low[0] in SYSTEM_ROOTS:
        return Area(reason="system")
    if low[0] in PROGRAM_ROOTS:
        return Area(reason="programs")
    if len(low) == 1 and not is_dir and low[0] in ROOT_SYSTEM_FILES:
        return Area(reason="system")
    folders = low if is_dir else low[:-1]
    owner = None
    public = False
    if low[0] == "users" and (len(p) >= 3 or (len(p) == 2 and is_dir)):
        profile = low[1]
        if profile == "public":
            public = True
        elif profile in wdi.NOT_PROFILES:
            return Area(reason="system")
        else:
            owner = p[1]
        for browser in wdi.BROWSERS.values():
            if folders[2 : 2 + len(browser)] == browser:
                return Area(owner=owner, reason="browser")
    if "steamapps" in folders:
        return Area(owner=owner, reason="games")
    if not is_dir and low[-1] in METADATA_FILES:
        return Area(owner=owner, reason="system")
    if low[0] != "users":
        return Area("Other", None, ("Other", "Disk", *p))
    if len(p) == 1 or (len(p) == 2 and not is_dir):
        return Area("Other", None, ("Other", "Disk", *p))
    rest = p[2:]
    rl = low[2:]
    prefix: tuple[str, ...] = ("Public",) if public else ()

    def put(category: str, tail: tuple[str, ...]) -> Area:
        return Area(category, owner, (*prefix, category, *tail), None)

    if not rest:
        return Area(owner=owner, parts=prefix)
    if rl[0] in APP_DATA:
        return Area(owner=owner, reason="app_data")
    if not is_dir and len(rest) == 1:
        n = rl[0]
        if n in ("ntuser.dat", "ntuser.ini") or n.startswith(("ntuser.dat.", "ntuser.dat{")):
            return Area(owner=owner, reason="system")
    minimum = 1 if is_dir else 2
    if len(rest) >= minimum and rl[0] in FOLDERS:
        return put(FOLDERS[rl[0]], rest[1:])
    if len(rest) >= minimum and is_cloud_folder(rest[0]):
        sub = rest[1:]
        if len(sub) >= minimum and sub[0].casefold() in CLOUD_FOLDERS:
            return put(CLOUD_FOLDERS[sub[0].casefold()], (rest[0], *sub[1:]))
        return put("Cloud", rest)
    if not is_dir and wdi.category_of(p[-1]) == "archives":
        return put("Archives", rest)
    return put("Other", rest)


def unsafe_char(ch: str) -> bool:
    o = ord(ch)
    return (
        o < 0x20
        or 0x7F <= o < 0xA0
        or 0xD800 <= o <= 0xDFFF
        or o in BIDI
        or unicodedata.category(ch) in ("Zl", "Zp")
    )


def path_problem(path: str) -> str | None:
    """A reason when a relative path cannot stay inside the target folder."""
    if not path or any(unsafe_char(ch) for ch in path):
        return "unsafe_path"
    if any(part in ("", ".", "..") for part in path.split("/")):
        return "unsafe_path"
    if "\\" in path or re.match(r"^[A-Za-z]:", path):
        return "unsafe_path"
    return None


def name_problem(parts: Sequence[str]) -> str | None:
    for part in parts:
        stem = part.split(".", 1)[0].rstrip(" ").casefold()
        if stem in RESERVED:
            return "reserved_name"
        if part.endswith((".", " ")) or any(ch in INVALID_CHARS for ch in part):
            return "invalid_name"
    return None


def byte_len(value: str) -> int:
    return len(value.encode("utf-8", "surrogatepass"))


class Details:
    """Optional detailed list collected by the existing inventory walk.

    Only metadata is recorded. Personal paths are kept, so the output is private.
    System, program and application data are only counted, to keep the list small.
    """

    def __init__(self, root: Path):
        self.root = str(root)
        self.entries: list[dict] = []
        self.groups: dict[tuple, dict] = {}
        self.profiles: list[str] = []
        self.truncated = False
        self.used = 0

    def relative(self, full: str) -> str:
        rel = os.path.relpath(full, self.root)
        return "" if rel == os.curdir else rel

    def profile(self, name: str) -> None:
        self.profiles.append(name)

    def add(
        self,
        full: str,
        kind: str,
        size: int | None = None,
        cloud: str | None = None,
        read_attributes: bool = False,
    ) -> None:
        rel = self.relative(full)
        if len(rel) > MAX_PATH_INPUT:
            self.truncated = True
            return
        # Outside personal data, count without storing names or reading attributes.
        a = area(rel, is_dir=kind in ("dir", "too_deep", "other_device")) if rel else Area()
        if a.reason in GROUP_REASONS:
            group_type = "file" if kind == "file" else kind
            if kind == "dir":
                return
            key = (a.reason, group_type)
            g = self.groups.get(key)
            if g is None:
                g = {"reason": a.reason, "type": group_type, "count": 0, "bytes": 0}
                self.groups[key] = g
            g["count"] += 1
            g["bytes"] += size or 0
            return
        attrs = wdi.ntfs_attributes(full) if read_attributes else None
        if kind == "dir":
            relevant = ATTR_HIDDEN | ATTR_SYSTEM | ATTR_ENCRYPTED
            if attrs is None or not attrs & relevant:
                return
        readable = kind != "file" or os.access(full, os.R_OK)
        entry = {
            "path": rel,
            "type": kind,
            "bytes": size,
            "attributes": attrs,
            "cloud": cloud,
            "readable": readable,
        }
        # The inventory prints indented JSON; count generously.
        cost = len(json.dumps(entry, ensure_ascii=True)) + 128
        if len(self.entries) >= MAX_DETAIL_ENTRIES or self.used + cost > MAX_DETAIL_BYTES:
            self.truncated = True
            return
        self.entries.append(entry)
        self.used += cost

    def as_dict(self) -> dict:
        return {
            "version": 1,
            "profiles": list(self.profiles),
            "entries": self.entries,
            "groups": [self.groups[k] for k in sorted(self.groups)],
            "truncated": self.truncated,
        }


TOP_FIELDS = (
    "filesystem", "user_profiles", "categories", "browsers", "outlook_mail", "steam",
    "bitlocker", "hibernation", "walk",
)  # fmt: skip
WALK_COUNTS = (
    "folders", "links_not_followed", "special_files", "unreadable", "other_devices_skipped",
    "entries",
)  # fmt: skip
CLOUD_FIELDS = (
    "certain_files", "certain_bytes", "heuristic_files", "heuristic_bytes",
    "unreadable_cloud_folders", "unreadable_reparse_links", "files_without_attributes",
)  # fmt: skip
BITLOCKER_NAMED = wdi.bitlocker_state("bitlocker", "")
BITLOCKER_UNKNOWN = wdi.bitlocker_state("", "")


def validate(data: Any) -> dict:
    d = obj(data, "inventory", TOP_FIELDS, ("cloud_only", "details"))
    fs = obj(d["filesystem"], "filesystem", ("type", "total_bytes", "used_bytes"))
    text(fs["type"], "filesystem.type", 100)
    for k in ("total_bytes", "used_bytes"):
        if fs[k] is not None:
            num(fs[k], f"filesystem.{k}")
    up = obj(d["user_profiles"], "user_profiles", ("count", "labels"))
    count = num(up["count"], "user_profiles.count")
    labels = up["labels"]
    if (
        not isinstance(labels, list)
        or len(labels) != count
        or any(x != f"user{i + 1}" for i, x in enumerate(labels))
    ):
        fail("user_profiles: labels do not match the count")
    cats = obj(d["categories"], "categories", wdi.CATEGORY_ORDER)
    total_files = total_bytes = 0
    for c in wdi.CATEGORY_ORDER:
        f, b = counter(cats[c], f"categories.{c}")
        total_files += f
        total_bytes += b

    def subset(f: int, b: int, what: str) -> None:
        if f > total_files or b > total_bytes:
            fail(f"{what} exceeds the inventory totals")

    browsers = obj(d["browsers"], "browsers", tuple(wdi.BROWSERS))
    for b in wdi.BROWSERS:
        subset(*counter(browsers[b], f"browsers.{b}", ("present",)), f"browsers.{b}")
    subset(*counter(d["outlook_mail"], "outlook_mail", ("present",)), "outlook_mail")
    subset(*counter(d["steam"], "steam", ("present", "libraries")), "steam")
    num(d["steam"]["libraries"], "steam.libraries")
    if d["bitlocker"] not in (BITLOCKER_NAMED, BITLOCKER_UNKNOWN):
        fail("bitlocker: unknown value")
    hib = obj(d["hibernation"], "hibernation", ("hiberfil_present", "warning"))
    boolean(hib["hiberfil_present"], "hibernation.hiberfil_present")
    if hib["warning"] is not None:
        text(hib["warning"], "hibernation.warning")
    w = obj(d["walk"], "walk", (*WALK_COUNTS, "stopped_by", "complete"))
    for k in WALK_COUNTS:
        num(w[k], f"walk.{k}")
    stopped = w["stopped_by"]
    if not isinstance(stopped, list) or any(
        not isinstance(s, str) or s not in ("entries", "depth", "time") for s in stopped
    ):
        fail("walk.stopped_by: unknown value")
    if boolean(w["complete"], "walk.complete") == bool(stopped):
        fail("walk: complete does not match stopped_by")
    if "cloud_only" in d:
        c = obj(d["cloud_only"], "cloud_only", (*CLOUD_FIELDS, "warnings"))
        for k in CLOUD_FIELDS:
            num(c[k], f"cloud_only.{k}")
        if not isinstance(c["warnings"], list) or any(
            not isinstance(x, str) for x in c["warnings"]
        ):
            fail("cloud_only.warnings must be a list of text")
        subset(
            c["certain_files"] + c["heuristic_files"],
            c["certain_bytes"] + c["heuristic_bytes"],
            "cloud_only",
        )
        if c["certain_files"] == 0 and c["certain_bytes"]:
            fail("cloud_only: bytes without files")
        if c["heuristic_files"] == 0 and c["heuristic_bytes"]:
            fail("cloud_only: bytes without files")
        if c["unreadable_cloud_folders"] + c["unreadable_reparse_links"] > w["links_not_followed"]:
            fail("cloud_only exceeds the number of links")
    if "details" in d:
        validate_details(d, total_files, total_bytes)
    return d


def validate_details(d: dict, total_files: int, total_bytes: int) -> None:
    det = obj(d["details"], "details", ("version", "profiles", "entries", "groups", "truncated"))
    if type(det["version"]) is not int or det["version"] != 1:
        fail("details: unsupported version")
    truncated = boolean(det["truncated"], "details.truncated")
    profiles = det["profiles"]
    if (
        not isinstance(profiles, list)
        or len(profiles) != d["user_profiles"]["count"]
        or any(not isinstance(p, str) or not p or len(p) > MAX_PATH_INPUT for p in profiles)
        or len(set(profiles)) != len(profiles)
    ):
        fail("details.profiles do not match user_profiles")
    entries = det["entries"]
    groups = det["groups"]
    if not isinstance(entries, list) or len(entries) > MAX_DETAIL_ENTRIES:
        fail("details.entries must be a list within the size limit")
    if not isinstance(groups, list) or len(groups) > len(GROUP_REASONS) * len(ENTRY_TYPES):
        fail("details.groups must be a list within the size limit")
    known = set(profiles)
    files = size = 0
    for e in entries:
        obj(e, "details entry", ("path", "type", "bytes", "attributes", "cloud", "readable"))
        p = text(e["path"], "details entry path")
        kind = e["type"]
        if not isinstance(kind, str) or kind not in ENTRY_TYPES:
            fail("details entry: unknown type")
        if e["bytes"] is not None:
            num(e["bytes"], "details entry bytes")
        elif kind == "file":
            fail("details entry: a file needs a size")
        if e["attributes"] is not None:
            num(e["attributes"], "details entry attributes")
        boolean(e["readable"], "details entry readable")
        if e["cloud"] not in (None, "certain", "heuristic"):
            fail("details entry: unknown cloud value")
        if kind == "file":
            files += 1
            size += e["bytes"]
        if not path_problem(p):
            parts = p.split("/")
            if parts[0].casefold() == "users" and len(parts) >= 3:
                who = parts[1]
                if who.casefold() not in wdi.NOT_PROFILES and who not in known:
                    a = area(p)
                    if a.owner is not None and a.reason not in GROUP_REASONS:
                        fail("details entry: unknown user profile")
    seen: set[tuple[str, str]] = set()
    for g in groups:
        obj(g, "details group", ("reason", "type", "count", "bytes"))
        if not isinstance(g["reason"], str) or g["reason"] not in GROUP_REASONS:
            fail("details group: unknown reason")
        if not isinstance(g["type"], str) or g["type"] not in ENTRY_TYPES:
            fail("details group: unknown type")
        c = num(g["count"], "details group count")
        b = num(g["bytes"], "details group bytes")
        key = (g["reason"], g["type"])
        if key in seen:
            fail("details group: duplicate")
        seen.add(key)
        if g["type"] == "file":
            files += c
            size += b
    if truncated:
        if files > total_files or size > total_bytes:
            fail("details exceed the inventory totals")
    elif (files, size) != (total_files, total_bytes):
        fail("details do not match the inventory totals")


def validate_windisk(data: Any) -> dict:
    """Counts only; the saved vilna-windisk report may contain folder and user names."""
    if not isinstance(data, list) or len(data) > MAX_DETAIL_ENTRIES:
        fail("windisk report must be a list")
    out = {
        "cloud_only": 0, "unreadable": 0, "moved_into_onedrive": 0, "google_links": 0,
        "google_drive": False, "complete": True,
    }  # fmt: skip
    for item in data:
        if isinstance(item, dict) and item.get("kind") == "disk":
            obj(
                item,
                "windisk notes",
                ("kind", "moved_into_onedrive", "google_links", "google_drive", "complete"),
            )
            moved = item["moved_into_onedrive"]
            if not isinstance(moved, list) or any(not isinstance(m, str) for m in moved):
                fail("windisk notes: invalid moved folders")
            out["moved_into_onedrive"] += len(moved)
            out["google_links"] += num(item["google_links"], "windisk google_links")
            out["google_drive"] |= boolean(item["google_drive"], "windisk google_drive")
        else:
            obj(
                item,
                "windisk folder",
                (
                    "folder", "unreadable", "cloud_only", "local", "unreadable_inside",
                    "examples", "complete",
                ),
            )  # fmt: skip
            text(item["folder"], "windisk folder name", 100_000)
            if not isinstance(item["examples"], list) or any(
                not isinstance(x, str) for x in item["examples"]
            ):
                fail("windisk folder: invalid examples")
            out["cloud_only"] += num(item["cloud_only"], "windisk cloud_only")
            num(item["local"], "windisk local")
            out["unreadable"] += int(boolean(item["unreadable"], "windisk unreadable"))
            out["unreadable"] += num(item["unreadable_inside"], "windisk unreadable_inside")
        out["complete"] &= boolean(item["complete"], "windisk complete")
    return out


class Skipped:
    def __init__(self) -> None:
        self.by_reason: dict[str, dict] = {}
        self.items: list[dict] = []

    def add(
        self,
        reason: str,
        count: int = 1,
        size: int | None = None,
        path: str | None = None,
        overlap: bool = False,
    ) -> None:
        if count <= 0:
            return
        s = self.by_reason.setdefault(
            reason,
            {
                "reason": reason, "count": 0, "known_bytes": 0, "unknown_size": 0,
                "overlaps_other_counts": overlap,
            },
        )  # fmt: skip
        s["count"] += count
        if size is None:
            s["unknown_size"] += count
        else:
            s["known_bytes"] += size
        if path is not None:
            self.items.append({"source": path, "reason": reason, "bytes": size})


def check_home(home: str) -> str:
    if home == "~":
        return home
    if (
        not home.startswith("/")
        or home.startswith("//")
        or any(unsafe_char(ch) for ch in home)
        or byte_len(home) > PATH_MAX - 1
    ):
        fail("target home must be an absolute POSIX path or ~")
    parts = home.split("/")[1:]
    if home.endswith("/") and home != "/":
        parts = parts[:-1]
    if home != "/" and any(p in ("", ".", "..") for p in parts):
        fail("target home must not contain empty, . or .. components")
    return home.rstrip("/")


def allocated(size: int) -> int:
    return ((size + BLOCK - 1) // BLOCK) * BLOCK


def norm(path: str) -> str:
    return unicodedata.normalize("NFC", path)


def build_plan(
    data: dict | None,
    free_bytes: int,
    *,
    target_home: str = "~",
    profile: str | None = None,
    reserve_bytes: int = 0,
    include_hidden: bool = False,
    include_programs: bool = False,
    bitlocker_locked: bool = False,
    windisk_report: list | None = None,
) -> dict:
    num(free_bytes, "free space")
    num(reserve_bytes, "reserve")
    home = check_home(target_home)
    base = f"{home}/{BASE_FOLDER}"
    categories: dict[tuple[str | None, str, str], dict] = {}
    copy: list[dict] = []
    skipped = Skipped()
    warnings: list[str] = []
    attention = False
    needed = 0
    content = 0
    lower: int | None = None
    complete = True

    def warn(code: str, serious: bool = True) -> None:
        nonlocal attention
        if code not in warnings:
            warnings.append(code)
        attention |= serious

    def add_category(who: str | None, category: str, folder: str, files: int, size: int) -> None:
        key = (who, category, folder)
        c = categories.setdefault(
            key,
            {"profile": who, "category": category, "target": folder, "files": 0, "bytes": 0},
        )
        c["files"] += files
        c["bytes"] += size

    wd = validate_windisk(windisk_report) if windisk_report is not None else None
    if data is not None:
        validate(data)
    elif not bitlocker_locked:
        fail("an inventory is required")

    locked = bitlocker_locked
    if data is not None and data["bitlocker"] == BITLOCKER_NAMED:
        locked = True
    mode = "locked" if data is None else ("detailed" if "details" in data else "estimate")

    if data is not None:
        labels = data["user_profiles"]["labels"]
        if profile is not None:
            if profile not in labels:
                fail("--profile is not a profile of this inventory")
            if mode != "detailed":
                fail("--profile needs a detailed inventory")
        w = data["walk"]
        c_cloud = data.get("cloud_only")
        if not w["complete"]:
            complete = False
            warn("incomplete")
        if data["hibernation"]["hiberfil_present"]:
            warn("hibernation")
        if c_cloud is None:
            warn("cloud_not_checked")
        elif c_cloud["files_without_attributes"]:
            warn("attributes_unknown", serious=False)
        if not locked:
            warn("bitlocker_unknown", serious=False)
        if mode != "detailed":
            warn("attributes_not_recorded", serious=False)
    elif profile is not None:
        fail("--profile needs a detailed inventory")

    if locked:
        attention = True
        warn("bitlocker")
        if data is not None:
            for c in wdi.CATEGORY_ORDER:
                v = data["categories"][c]
                skipped.add("bitlocker", v["files"], v["bytes"])
    elif mode == "estimate":
        assert data is not None
        warn("estimate")
        cats = data["categories"]
        overhead = 0
        for c, target in SUMMARY_TARGETS.items():
            v = cats[c]
            if v["files"]:
                add_category(None, target, f"{base}/{target}", v["files"], v["bytes"])
                content += v["bytes"]
                # At most BLOCK - 1 bytes of rounding per file.
                overhead += v["files"] * (BLOCK - 1)
        needed = content + overhead
        p = cats["programs"]
        skipped.add("programs", p["files"], p["bytes"])
        overlap = 0
        w = data["walk"]
        cloud = data.get("cloud_only")
        special_links = 0
        if cloud is not None:
            skipped.add("cloud_only", cloud["certain_files"], cloud["certain_bytes"], overlap=True)
            skipped.add(
                "cloud_possible", cloud["heuristic_files"], cloud["heuristic_bytes"], overlap=True
            )
            skipped.add("cloud_folder", cloud["unreadable_cloud_folders"])
            skipped.add("reparse", cloud["unreadable_reparse_links"])
            special_links = cloud["unreadable_cloud_folders"] + cloud["unreadable_reparse_links"]
            overlap += cloud["certain_bytes"] + cloud["heuristic_bytes"]
        bfiles = sum(v["files"] for v in data["browsers"].values())
        bbytes = sum(v["bytes"] for v in data["browsers"].values())
        skipped.add("browser", bfiles, bbytes, overlap=True)
        skipped.add("games", data["steam"]["files"], data["steam"]["bytes"], overlap=True)
        overlap += bbytes + data["steam"]["bytes"]
        skipped.add("link", w["links_not_followed"] - special_links)
        skipped.add("special", w["special_files"])
        skipped.add("unreadable", w["unreadable"])
        skipped.add("other_device", w["other_devices_skipped"])
        lower = max(0, content - overlap)
        if data["user_profiles"]["count"] > 1:
            warn("multiple_profiles", serious=False)
    else:
        assert data is not None
        det = data["details"]
        if det["truncated"]:
            complete = False
            warn("details_truncated")
        profiles = det["profiles"]
        label_of = {name: f"user{i + 1}" for i, name in enumerate(profiles)}
        separate = len(profiles) > 1 and profile is None

        for g in det["groups"]:
            reason = g["reason"]
            known = g["bytes"] if g["type"] == "file" else None
            skipped.add(reason, g["count"], known)

        parents: dict[str, int] = {}
        for e in det["entries"]:
            if e["type"] == "dir" and e["attributes"] is not None:
                parents[e["path"]] = parents.get(e["path"], 0) | e["attributes"]

        files_at: set[str] = set()
        dirs_at: set[str] = set()
        entries = sorted(
            (e for e in det["entries"] if e["type"] != "dir" or _unsafe(e["path"])),
            key=lambda e: e["path"],
        )
        for e in entries:
            path = e["path"]
            kind = e["type"]
            size = e["bytes"]
            problem = path_problem(path)
            if problem:
                if path == "" and kind == "unreadable":
                    problem = "unreadable"
                skipped.add(problem, 1, size, path)
                continue
            is_dir = kind in ("dir", "too_deep", "other_device")
            a = area(path, is_dir=is_dir)
            who = label_of.get(a.owner) if a.owner is not None else None
            reason = a.reason
            attrs = e["attributes"] or 0
            parts = path.split("/")
            for i in range(1, len(parts)):
                parent = "/".join(parts[:i])
                if parent in parents:
                    attrs |= parents[parent] & (ATTR_HIDDEN | ATTR_SYSTEM | ATTR_ENCRYPTED)
            if who is None and a.owner is not None:
                reason = reason or "unsafe_path"
            if profile is not None and who is not None and who != profile:
                reason = "other_profile"
            type_reason = {
                "link": "link",
                "cloud_link": "cloud_folder",
                "reparse": "reparse",
                "special": "special",
                "unreadable": "unreadable",
                "other_device": "other_device",
                "too_deep": "too_deep",
            }.get(kind)
            if reason is None:
                reason = type_reason
            if reason is None and not e["readable"]:
                reason = "unreadable"
            if reason is None and kind == "dir":
                continue
            if reason is None:
                if e["cloud"] == "certain" or attrs & wdi.CLOUD_ONLY_ATTRIBUTES:
                    reason = "cloud_only"
                elif e["cloud"] == "heuristic":
                    reason = "cloud_possible"
                elif attrs & ATTR_ENCRYPTED:
                    reason = "efs"
                elif attrs & (ATTR_HIDDEN | ATTR_SYSTEM) and not include_hidden:
                    reason = "hidden"
                elif parts[-1].casefold().endswith(windisk.GOOGLE_LINKS):
                    reason = "google_link"
                elif wdi.category_of(parts[-1]) == "programs" and not include_programs:
                    reason = "windows_program"
            prefix = (who,) if separate and who is not None else ()
            target_parts = (*prefix, *a.parts)
            target = "/".join((base, *target_parts))
            if reason is None:
                reason = name_problem(target_parts)
            if reason is None and (
                byte_len(target) >= PATH_MAX
                or any(byte_len(x) > NAME_MAX for x in (*parts, *target_parts))
            ):
                reason = "path_too_long"
            if reason is None:
                nt = norm(target)
                ancestors = []
                cur = base
                for x in target_parts[:-1]:
                    cur = f"{cur}/{x}"
                    ancestors.append(norm(cur))
                if nt in files_at or nt in dirs_at or any(x in files_at for x in ancestors):
                    reason = "collision"
                else:
                    files_at.add(nt)
                    dirs_at.update(ancestors)
            if reason is not None:
                skipped.add(reason, 1, size, path)
                continue
            assert size is not None
            folder_parts = (*prefix, *a.parts[: len(a.parts) - _tail_len(a, parts)])
            folder = "/".join((base, *folder_parts))
            add_category(who, a.category, folder, 1, size)
            copy.append(
                {
                    "source": path,
                    "target": target,
                    "category": a.category,
                    "profile": who,
                    "bytes": size,
                }
            )
            content += size
            needed += allocated(size)
            if e["attributes"] is None:
                warn("attributes_unknown", serious=False)

    if wd is not None:
        if wd["cloud_only"] or wd["unreadable"] or wd["google_links"] or wd["google_drive"]:
            warn("windisk")
        if wd["moved_into_onedrive"]:
            warn("moved", serious=False)
        if not wd["complete"]:
            warn("windisk_incomplete")

    if any(r in ATTENTION for r in skipped.by_reason):
        attention = True
    total_needed = needed + reserve_bytes
    fits = not locked and total_needed <= free_bytes
    if not fits and not locked:
        attention = True
    if locked:
        status = "blocked"
    elif not fits:
        status = "not_enough_space"
    elif attention:
        status = "check"
    else:
        status = "ready"
    return {
        "version": 1,
        "copy_performed": False,
        "mode": mode,
        "status": status,
        "complete": complete and mode != "locked",
        "categories": sorted(
            categories.values(),
            key=lambda c: c["target"],
        ),
        "space": {
            "content_bytes": content,
            "estimated_disk_bytes": needed,
            "minimum_content_bytes": content if lower is None else lower,
            "reserve_bytes": reserve_bytes,
            "total_needed_bytes": total_needed,
            "free_bytes": free_bytes,
            "fits": fits,
            "shortfall_bytes": max(0, total_needed - free_bytes),
            "remaining_bytes": max(0, free_bytes - total_needed),
        },
        "not_copied": [skipped.by_reason[k] for k in sorted(skipped.by_reason)],
        "warnings": warnings,
        "windisk": wd,
        "copy": copy,
        "not_copied_items": skipped.items,
    }


def _unsafe(path: str) -> bool:
    return path_problem(path) is not None


def _tail_len(a: Area, parts: list[str]) -> int:
    # The category folder is the first category component; Public may precede it.
    start = (
        1
        if a.parts
        and a.parts[0] == "Public"
        and len(a.parts) > 1
        and (len(parts) >= 3 and parts[0].casefold() == "users" and parts[1].casefold() == "public")
        else 0
    )
    return len(a.parts) - (start + 1)


# key: (English, Ukrainian, Spanish)
TEXTS: dict[str, tuple[str, str, str]] = {
    "title": ("Copy plan from Windows (nothing has been copied)",
              "План копіювання з Windows (нічого не скопійовано)",
              "Plan de copia desde Windows (no se ha copiado nada)"),
    "copy": ("Planned files", "Заплановані файли", "Archivos previstos"),
    "none": ("nothing", "нічого", "nada"),
    "files": ("files: {n}", "файлів: {n}", "archivos: {n}"),
    "content": ("Size of the files", "Розмір файлів", "Tamaño de los archivos"),
    "needed": ("Space needed, with reserve", "Потрібно місця з резервом",
               "Espacio necesario, con reserva"),
    "minimum": ("Lower estimate of the file size", "Нижня оцінка розміру файлів",
                "Estimación mínima del tamaño de los archivos"),
    "free": ("Free space on target", "Вільне місце у призначенні",
             "Espacio libre en el destino"),
    "fits": ("There is enough space.", "Місця достатньо.", "Hay espacio suficiente."),
    "short": ("Not enough space; missing {size}.", "Не вистачає місця: {size}.",
              "No hay espacio suficiente; faltan {size}."),
    "blocked": ("Copying is not possible while the disk is locked.",
                "Копіювання неможливе, доки диск заблоковано.",
                "No se puede copiar mientras el disco esté bloqueado."),
    "skipped": ("Will not be copied", "Не буде скопійовано", "No se copiará"),
    "unknown": ("unknown", "невідомо", "desconocido"),
    "overlap": ("may overlap with other counts", "може перетинатися з іншими підрахунками",
                "puede coincidir con otros recuentos"),
    "more": ("and {n} more", "і ще {n}", "y {n} más"),
    "notes": ("Notes", "Примітки", "Notas"),
    "windisk": ("Saved cloud report: cloud-only files {cloud}, unreadable folders {unreadable}, "
                "Google links {google}",
                "Збережений звіт про хмару: файлів лише в хмарі {cloud}, недоступних тек "
                "{unreadable}, посилань Google {google}",
                "Informe guardado de la nube: archivos solo en la nube {cloud}, carpetas "
                "ilegibles {unreadable}, enlaces de Google {google}"),

    "c.Documents": ("Documents", "Документи", "Documentos"),
    "c.Pictures": ("Pictures", "Зображення", "Imágenes"),
    "c.Music": ("Music", "Музика", "Música"),
    "c.Videos": ("Videos", "Відео", "Vídeos"),
    "c.Desktop": ("Desktop", "Робочий стіл", "Escritorio"),
    "c.Downloads": ("Downloads", "Завантаження", "Descargas"),
    "c.Cloud": ("Cloud folders", "Хмарні теки", "Carpetas en la nube"),
    "c.Archives": ("Archives", "Архіви", "Archivos comprimidos"),
    "c.Other": ("Other files", "Інші файли", "Otros archivos"),

    "r.system": ("Windows system files", "Системні файли Windows", "Archivos del sistema Windows"),
    "r.programs": ("Installed programs and program data", "Встановлені програми та їхні дані",
                   "Programas instalados y sus datos"),
    "r.app_data": ("Application settings and data", "Налаштування й дані програм",
                   "Configuración y datos de aplicaciones"),
    "r.browser": ("Browser profiles; export bookmarks from the browser",
                  "Профілі браузерів; експортуйте закладки з браузера",
                  "Perfiles del navegador; exporte los marcadores desde el navegador"),
    "r.games": ("Steam games; install them again", "Ігри Steam; установіть їх знову",
                "Juegos de Steam; vuelva a instalarlos"),
    "r.windows_program": ("Windows program files", "Файли програм Windows",
                          "Archivos de programas de Windows"),
    "r.hidden": ("Hidden or system items", "Приховані або системні елементи",
                 "Elementos ocultos o del sistema"),
    "r.cloud_only": ("Only in the cloud (OneDrive or another service)",
                     "Лише в хмарі (OneDrive або інший сервіс)",
                     "Solo en la nube (OneDrive u otro servicio)"),
    "r.cloud_possible": ("Probably only in the cloud", "Імовірно, лише в хмарі",
                         "Probablemente solo en la nube"),
    "r.cloud_folder": ("Cloud folder that cannot be read", "Хмарна тека, яку не вдалося прочитати",
                       "Carpeta en la nube que no se puede leer"),
    "r.reparse": ("Reparse point that cannot be read", "Недоступна точка повторного розбору",
                  "Punto de análisis que no se puede leer"),
    "r.efs": ("Encrypted with Windows EFS", "Зашифровано засобами Windows EFS",
              "Cifrado con Windows EFS"),
    "r.bitlocker": ("Disk locked or encrypted with BitLocker",
                    "Диск заблоковано або зашифровано BitLocker",
                    "Disco bloqueado o cifrado con BitLocker"),
    "r.unreadable": ("Could not be read (permission denied or read error)",
                     "Не вдалося прочитати (немає доступу або помилка читання)",
                     "No se pudo leer (permiso denegado o error de lectura)"),
    "r.other_device": ("Another file system inside the disk", "Інша файлова система на диску",
                       "Otro sistema de archivos dentro del disco"),
    "r.path_too_long": ("Path or file name too long", "Задовгий шлях або назва файлу",
                        "Ruta o nombre de archivo demasiado largo"),
    "r.reserved_name": ("Reserved Windows name", "Зарезервована назва Windows",
                        "Nombre reservado de Windows"),
    "r.invalid_name": ("Name that Windows does not allow", "Назва, недопустима у Windows",
                       "Nombre no permitido en Windows"),
    "r.unsafe_path": ("Unsafe path", "Небезпечний шлях", "Ruta no segura"),
    "r.collision": ("Conflicts with another target", "Конфлікт з іншим файлом призначення",
                    "Conflicto con otro destino"),
    "r.google_link": ("Only a link to a Google document", "Лише посилання на документ Google",
                      "Solo un enlace a un documento de Google"),
    "r.link": ("Link or junction (not followed)", "Посилання (без переходу за ним)",
               "Enlace (no se sigue)"),
    "r.special": ("Special file", "Спеціальний файл", "Archivo especial"),
    "r.too_deep": ("Folder nested too deeply", "Надто глибока вкладеність теки",
                   "Carpeta con demasiados niveles"),
    "r.other_profile": ("Another user profile", "Інший профіль користувача",
                        "Otro perfil de usuario"),

    "w.estimate": (
        "This is an estimate by file type over the whole disk, including Windows and programs. "
        "It does not know the original folders. Use a detailed inventory for an exact plan.",
        "Це оцінка за типами файлів на всьому диску, разом із Windows і програмами. "
        "Початкові теки невідомі. Для точного плану потрібен докладний інвентар.",
        "Es una estimación por tipo de archivo de todo el disco, incluidos Windows y los "
        "programas. No se conocen las carpetas originales. Use un inventario detallado para "
        "obtener un plan exacto."),
    "w.incomplete": ("The inventory is incomplete; there may be more files.",
                     "Інвентар неповний; файлів може бути більше.",
                     "El inventario está incompleto; puede haber más archivos."),
    "w.details_truncated": ("The detailed list reached its size limit.",
                            "Докладний перелік досяг обмеження розміру.",
                            "La lista detallada alcanzó su límite de tamaño."),
    "w.hibernation": ("Windows may be hibernated; shut it down fully and scan again.",
                             "Windows може бути в режимі сну; вимкніть її та повторіть сканування.",
                      "Windows puede estar hibernando; apáguelo por completo y vuelva a escanear."),
    "w.cloud_not_checked": ("Files that are only in the cloud were not checked.",
                            "Файли, що є лише в хмарі, не перевірялися.",
                            "No se comprobaron los archivos que están solo en la nube."),
    "w.attributes_unknown": ("Windows attributes could not be read for some files; hidden, "
                             "encrypted or cloud-only files may be missing from the warnings.",
                             "Для деяких файлів не вдалося прочитати атрибути Windows; приховані, "
                             "зашифровані або хмарні файли могли залишитися непоміченими.",
                             "No se pudieron leer los atributos de Windows de algunos archivos; "
                             "pueden pasar inadvertidos archivos ocultos, cifrados o en la nube."),
    "w.bitlocker_unknown": ("BitLocker status is unknown.",
                            "Стан BitLocker невідомий.",
                            "El inventario no indica si el disco se desbloqueó de BitLocker."),
    "w.bitlocker": ("Unlock the BitLocker disk and scan it again.",
                    "Розблокуйте диск BitLocker і повторіть сканування.",
                    "Desbloquee el disco BitLocker y vuelva a escanear."),
    "w.attributes_not_recorded": (
        "The summary does not record system folders, EFS encryption, hidden files, long paths "
        "or reserved names.",
        "Загальний звіт не містить даних про системні теки, шифрування EFS, приховані файли, "
        "довгі шляхи та зарезервовані назви.",
        "El resumen no registra carpetas del sistema, cifrado EFS, archivos ocultos, rutas "
        "largas ni nombres reservados."),
    "w.multiple_profiles": ("The disk has several user profiles; their files are not separated.",
                            "На диску кілька профілів користувачів; їхні файли не розділено.",
                            "Hay varios perfiles; sus archivos no se separan."),
    "w.windisk": ("The saved cloud report found files that may be missed.",
                  "Збережений звіт про хмару виявив файли, які можуть не скопіюватися.",
                  "El informe guardado de la nube encontró archivos que podrían perderse."),
    "w.moved": ("Some Windows folders were moved into OneDrive.",
                "Деякі теки Windows перенесено до OneDrive.",
                "Algunas carpetas de Windows se movieron a OneDrive."),
    "w.windisk_incomplete": ("The saved cloud report is incomplete.",
                             "Збережений звіт про хмару неповний.",
                             "El informe guardado de la nube está incompleto."),
}  # fmt: skip

SHOWN_ITEMS = 20


def render(plan: dict, lang: str = "en") -> str:
    idx = LANGUAGES.index(lang)

    def t(key: str, **kw: Any) -> str:
        return TEXTS[key][idx].format(**kw)

    def safe(s: str) -> str:
        return "".join(f"\\u{{{ord(ch):04x}}}" if unsafe_char(ch) else ch for ch in s)

    lines = [t("title"), "", t("copy") + ":"]
    if not plan["categories"]:
        lines.append("  " + t("none"))
    for c in plan["categories"]:
        lines.append(
            f"  {t('c.' + c['category'])} -> {safe(c['target'])}: "
            f"{t('files', n=c['files'])}, {wdi.human(c['bytes'])}"
        )
    s = plan["space"]
    lines += [
        "",
        f"{t('content')}: {wdi.human(s['content_bytes'])}",
        f"{t('needed')}: {wdi.human(s['estimated_disk_bytes'] + s['reserve_bytes'])}",
    ]
    if plan["mode"] == "estimate":
        lines.append(f"{t('minimum')}: {wdi.human(s['minimum_content_bytes'])}")
    lines.append(f"{t('free')}: {wdi.human(s['free_bytes'])}")
    if plan["status"] == "blocked":
        lines.append(t("blocked"))
    elif s["fits"]:
        lines.append(t("fits"))
    else:
        lines.append(t("short", size=wdi.human(s["shortfall_bytes"])))
    lines += ["", t("skipped") + ":"]
    if not plan["not_copied"]:
        lines.append("  " + t("none"))
    for r in plan["not_copied"]:
        size = t("unknown") if r["unknown_size"] == r["count"] else wdi.human(r["known_bytes"])
        extra = f" ({t('overlap')})" if r["overlaps_other_counts"] else ""
        lines.append(f"  {t('r.' + r['reason'])}: {r['count']}, {size}{extra}")
    for item in plan["not_copied_items"][:SHOWN_ITEMS]:
        lines.append(f"    - {safe(item['source']) or '.'}: {t('r.' + item['reason'])}")
    if len(plan["not_copied_items"]) > SHOWN_ITEMS:
        lines.append("    " + t("more", n=len(plan["not_copied_items"]) - SHOWN_ITEMS))
    if plan["warnings"] or plan["windisk"] is not None:
        lines += ["", t("notes") + ":"]
    for w in plan["warnings"]:
        lines.append("  - " + t("w." + w))
    wd = plan["windisk"]
    if wd is not None:
        lines.append(
            "  - "
            + t(
                "windisk",
                cloud=wd["cloud_only"],
                unreadable=wd["unreadable"],
                google=wd["google_links"],
            )
        )
    return "\n".join(lines)


def parse_json(raw: str) -> Any:
    def pairs(items: list[tuple[str, Any]]) -> dict:
        out: dict = {}
        for k, v in items:
            if k in out:
                fail("JSON contains a duplicate key")
            out[k] = v
        return out

    def constant(_: str) -> Any:
        return fail("JSON contains a non-finite number")

    try:
        data = json.loads(
            raw.removeprefix("\ufeff"), object_pairs_hook=pairs, parse_constant=constant
        )
        dr._check_depth(data)
    except dr.InputError:
        raise PlanError("JSON is nested too deeply") from None
    except (ValueError, RecursionError):
        raise PlanError("input is not valid JSON") from None
    return data


def load(path: str) -> Any:
    try:
        raw = dr.read_regular(path, MAX_INPUT_BYTES)
    except dr.InputError as e:
        raise PlanError(
            f"cannot read input file ({e.key}); limit {MAX_INPUT_BYTES} bytes"
        ) from None
    return parse_json(raw)


def size_arg(value: str) -> int:
    m = re.fullmatch(r"([0-9]{1,19})\s*([A-Za-z]{0,3})", value)
    if not m:
        raise argparse.ArgumentTypeError("expected bytes or a size such as 10GiB")
    unit = m.group(2).lower()
    if unit == "b":
        unit = ""
    if unit not in dr._UNITS:
        raise argparse.ArgumentTypeError("unknown size unit")
    n = int(m.group(1)) * dr._UNITS[unit]
    if n > MAX_INT:
        raise argparse.ArgumentTypeError("size is too large")
    return n


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    given = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(
        prog="windows_copy_plan.py",
        description="Plan copying from a saved Windows disk inventory; copies nothing.",
        allow_abbrev=False,
    )
    parser.add_argument("inventory", nargs="?", metavar="INVENTORY")
    parser.add_argument(
        "--free-bytes",
        required=True,
        type=size_arg,
        help="free space on the target: bytes, or e.g. 10GiB",
    )
    parser.add_argument(
        "--reserve-bytes",
        default=0,
        type=size_arg,
        help="additional space to leave free (default 0)",
    )
    parser.add_argument(
        "--target-home",
        default="~",
        help="Linux home used for the plan; it is not opened (default ~)",
    )
    parser.add_argument("--profile", help="only this profile, e.g. user1 (detailed inventory)")
    parser.add_argument(
        "--include-hidden", action="store_true", help="include hidden personal files"
    )
    parser.add_argument(
        "--include-programs",
        action="store_true",
        help="include Windows program files stored with personal files",
    )
    parser.add_argument(
        "--bitlocker-locked",
        action="store_true",
        help="the source disk is locked with BitLocker; no inventory is needed",
    )
    parser.add_argument(
        "--windisk", metavar="FILE", help="saved JSON of vilna-windisk check --json"
    )
    parser.add_argument("--format", choices=("text", "json", "both"), default="text")
    parser.add_argument("--lang", choices=LANGUAGES, default="en")
    parser.add_argument("--enable", action="store_true", help=f"enable for this run ({ENABLE_ENV})")
    env = os.environ if env is None else env
    on = env.get(ENABLE_ENV, "").strip().lower() in ("1", "true", "yes", "on")
    if "--enable" not in given and not on and not any(a in ("-h", "--help") for a in given):
        print(f"{DOMAIN}: switched off. Set {ENABLE_ENV}=1 or use --enable.", file=sys.stderr)
        return 2
    try:
        args = parser.parse_args(given)
    except SystemExit as e:
        return 0 if e.code == 0 else 2
    try:
        data = load(args.inventory) if args.inventory is not None else None
        wd = load(args.windisk) if args.windisk is not None else None
        if args.windisk is not None and wd is None:
            fail("windisk report must be a list")
        plan = build_plan(
            data,
            args.free_bytes,
            target_home=args.target_home,
            profile=args.profile,
            reserve_bytes=args.reserve_bytes,
            include_hidden=args.include_hidden,
            include_programs=args.include_programs,
            bitlocker_locked=args.bitlocker_locked,
            windisk_report=wd,
        )
    except PlanError as e:
        print(f"{DOMAIN}: {e}", file=sys.stderr)
        return 2
    out: list[str] = []
    if args.format in ("json", "both"):
        out.append(json.dumps(plan, indent=2, ensure_ascii=True))
    if args.format in ("text", "both"):
        out.append(render(plan, args.lang))
    encoded = "\n".join(out) + "\n"
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(errors="backslashreplace")
        sys.stdout.write(encoded)
        sys.stdout.flush()
    except BrokenPipeError:
        return 2
    return 0 if plan["status"] == "ready" else 1


if __name__ == "__main__":
    sys.exit(main())
