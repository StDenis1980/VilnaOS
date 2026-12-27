# SPDX-License-Identifier: GPL-3.0-or-later
"""Finds the folders on a Windows disk that a cloud client keeps "on demand",
and the files in them that exist only in the cloud (docs/adr/0035-windows-disk.md).

Windows marks such a folder (OneDrive, Dropbox, iCloud, Nextcloud with virtual
files) with a Cloud Files reparse point (tags 0x9000?01a). The ntfs3 driver
shows the folder as a normal folder; a file that is only in the cloud keeps its
size but has no data on the disk, so on Linux it reads as zeros. Its Windows
attributes say so: ``RECALL_ON_DATA_ACCESS`` (or ``OFFLINE``, ``RECALL_ON_OPEN``).
Both ntfs3 and ntfs-3g give the attributes as the ``system.ntfs_attrib_be``
extended attribute. ntfs-3g without a plugin shows the whole folder as a
symbolic link to "unsupported reparse tag 0x…"; that is reported too.

Nothing here writes to the disk, and nothing follows symbolic links.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

FILE_ATTRIBUTE_REPARSE_POINT = 0x00000400
FILE_ATTRIBUTE_OFFLINE = 0x00001000
FILE_ATTRIBUTE_RECALL_ON_OPEN = 0x00040000
FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x00400000
CLOUD_ONLY = (
    FILE_ATTRIBUTE_OFFLINE | FILE_ATTRIBUTE_RECALL_ON_OPEN | FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS
)

# What ntfs-3g puts as the target of a reparse point it cannot read; older
# releases say "unsupported reparse point", newer "unsupported reparse tag 0x…".
UNSUPPORTED_LINK = "unsupported reparse"

# Folder names cloud clients use in a Windows home, for when the attributes
# cannot be read. "OneDrive - Company" is OneDrive for work.
CLOUD_NAMES = ("onedrive", "dropbox", "icloud", "nextcloud", "google drive")

# A scan stops after this many entries or seconds; the result then says
# "at least". A OneDrive folder can hold hundreds of thousands of files.
MAX_ENTRIES = 50_000
MAX_SECONDS = 10.0
EXAMPLES = 5


def ntfs_attributes(path: str | os.PathLike[str]) -> int | None:
    """The Windows attributes of a file on NTFS, or None (other file systems)."""
    try:
        raw = os.getxattr(path, "system.ntfs_attrib_be", follow_symlinks=False)
    except (OSError, ValueError):
        return None
    if len(raw) != 4:
        return None
    return int.from_bytes(raw, "big")


def unsupported_link(path: str | os.PathLike[str]) -> bool:
    """True for ntfs-3g's stand-in for a reparse point it cannot read."""
    try:
        return os.readlink(path).startswith(UNSUPPORTED_LINK)
    except (OSError, ValueError):
        return False


@dataclass
class Report:
    """What one cloud folder holds, as far as the scan got."""

    folder: Path
    # ntfs-3g shows the folder itself as a broken link: nothing inside is visible.
    unreadable: bool = False
    cloud_only: int = 0
    local: int = 0
    # Unreadable links to cloud folders further down (ntfs-3g).
    unreadable_inside: int = 0
    examples: list[str] = field(default_factory=list)
    complete: bool = True

    @property
    def needs_attention(self) -> bool:
        return self.unreadable or self.cloud_only > 0 or self.unreadable_inside > 0

    def as_dict(self) -> dict[str, object]:
        """For JSON: names that are not UTF-8 get U+FFFD instead of failing."""
        return {
            "folder": _printable(str(self.folder)),
            "unreadable": self.unreadable,
            "cloud_only": self.cloud_only,
            "local": self.local,
            "unreadable_inside": self.unreadable_inside,
            "examples": [_printable(e) for e in self.examples],
            "complete": self.complete,
        }


def _printable(name: str) -> str:
    return name.encode("utf-8", "surrogateescape").decode("utf-8", "replace")


def scan(
    folder: Path,
    *,
    attributes: Callable[[str], int | None] = ntfs_attributes,
    max_entries: int = MAX_ENTRIES,
    max_seconds: float = MAX_SECONDS,
    clock: Callable[[], float] = time.monotonic,
) -> Report:
    """Counts the files in ``folder`` that are only in the cloud, and those on the disk."""
    report = Report(folder=folder)
    if folder.is_symlink():
        report.unreadable = unsupported_link(folder)
        return report
    try:
        with os.scandir(folder):
            pass
    except PermissionError:
        report.unreadable = True  # cannot list it: do not say that all files are here
        return report
    except OSError:
        pass
    deadline = clock() + max_seconds
    seen = 0
    stack = [str(folder)]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    seen += 1
                    if seen > max_entries or clock() > deadline:
                        report.complete = False
                        return report
                    try:
                        if entry.is_symlink():
                            if unsupported_link(entry.path):
                                report.unreadable_inside += 1
                                _example(report, folder, entry.path)
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                            continue
                        if not entry.is_file(follow_symlinks=False):
                            continue
                    except OSError:
                        continue
                    attrs = attributes(entry.path)
                    if attrs is not None and attrs & CLOUD_ONLY:
                        report.cloud_only += 1
                        _example(report, folder, entry.path)
                    else:
                        report.local += 1
        except OSError:
            continue
    return report


def _example(report: Report, folder: Path, path: str) -> None:
    if len(report.examples) < EXAMPLES:
        report.examples.append(os.path.relpath(path, folder))


def cloud_folders(
    volume: Path, *, attributes: Callable[[str], int | None] = ntfs_attributes
) -> list[Path]:
    """Cloud folders in the homes of a Windows disk (``Users/<name>/<folder>``).

    A folder counts when it carries a reparse point (ntfs3 shows those as
    folders) or is ntfs-3g's unreadable link, or by its name when the attributes
    cannot be read. Junctions such as ``Users/All Users`` are links and are skipped.
    """
    found: list[Path] = []
    users = volume / "Users"
    if users.is_symlink():
        return found  # never follow a link out of the Windows disk
    try:
        homes = sorted(os.scandir(users), key=lambda e: e.name)
    except PermissionError:
        raise
    except OSError:
        return found
    for home in homes:
        try:
            if home.is_symlink() or not home.is_dir(follow_symlinks=False):
                continue
            children = sorted(os.scandir(home.path), key=lambda e: e.name)
        except OSError:
            continue
        for child in children:
            try:
                if child.is_symlink():
                    if unsupported_link(child.path):
                        found.append(Path(child.path))
                    continue
                if not child.is_dir(follow_symlinks=False):
                    continue
            except OSError:
                continue
            attrs = attributes(child.path)
            named = child.name.casefold().startswith(CLOUD_NAMES)
            if (attrs is not None and attrs & FILE_ATTRIBUTE_REPARSE_POINT) or (
                attrs is None and named
            ):
                found.append(Path(child.path))
    return found


def check_volume(
    volume: Path,
    *,
    attributes: Callable[[str], int | None] = ntfs_attributes,
    max_entries: int = MAX_ENTRIES,
    max_seconds: float = MAX_SECONDS,
) -> list[Report]:
    """A report for every cloud folder on a Windows disk."""
    return [
        scan(folder, attributes=attributes, max_entries=max_entries, max_seconds=max_seconds)
        for folder in cloud_folders(volume, attributes=attributes)
    ]


MOUNT_TYPES = ("ntfs3", "ntfs", "fuseblk")


def _unescape(field_: str) -> str:
    """/proc/self/mountinfo writes space, tab, newline and backslash as \\ooo."""
    out, i = [], 0
    while i < len(field_):
        code = field_[i + 1 : i + 4]
        if field_[i] == "\\" and len(code) == 3 and all(c in "01234567" for c in code):
            out.append(chr(int(code, 8)))
            i += 4
        else:
            out.append(field_[i])
            i += 1
    return "".join(out)


def mount_type(path: str, mountinfo: str | None = None) -> str | None:
    """The file system type of the mount whose mount point is ``path``."""
    if mountinfo is None:
        try:
            mountinfo = Path("/proc/self/mountinfo").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
    found = None
    for line in mountinfo.splitlines():
        left, sep, right = line.partition(" - ")
        fields = left.split()
        if not sep or len(fields) < 5 or not right.split():
            continue
        if _unescape(fields[4]) == path:
            found = right.split()[0]  # the last mount on a path is the visible one
    return found
