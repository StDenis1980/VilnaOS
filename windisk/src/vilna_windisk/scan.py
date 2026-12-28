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

# Where iCloud for Windows keeps iCloud Photos: one level below the others.
CLOUD_SUBFOLDERS = (("Pictures", "iCloud Photos"),)

# The names OneDrive gives «Desktop», «Documents» and «Pictures» when it moves them
# into itself (folder backup), in English and in the Windows display languages Vilna
# is translated into, plus Russian. The profile folder keeps its English name.
KNOWN_FOLDERS = {
    "Desktop": (
        "Desktop", "Робочий стіл", "Рабочий стол", "Escritorio", "Pulpit", "Bureau",
        "Área de Trabalho", "Ambiente de Trabalho", "Escriptori", "Plocha",
        "Darbalaukis", "Mahaigaina",
    ),
    "Documents": (
        "Documents", "Документи", "Документы", "Documentos", "Dokumenty", "Dokumente",
        "Documenti", "Documente", "Dokumentai", "Dokumentuak",
    ),
    "Pictures": (
        "Pictures", "Зображення", "Изображения", "Imágenes", "Obrazy", "Bilder", "Images",
        "Immagini", "Imagens", "Imatges", "Imagini", "Obrázky", "Paveikslėliai", "Irudiak",
    ),
}  # fmt: skip

# Google Docs, Sheets, Slides… on a computer: a small file that only points to the
# document on Google's servers.
GOOGLE_LINKS = (".gdoc", ".gsheet", ".gslides", ".gdraw", ".gform", ".gsite", ".gmap", ".gjam")

# A scan stops after this many entries or seconds; the result then says
# "at least". A OneDrive folder can hold hundreds of thousands of files.
MAX_ENTRIES = 50_000
MAX_SECONDS = 10.0
EXAMPLES = 5
# «check --all», run by hand before copying: list every file that would be missed.
ALL_ENTRIES = 2_000_000
ALL_SECONDS = 600.0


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
    max_examples: int = EXAMPLES,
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
                                _example(report, folder, entry.path, max_examples)
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                            continue
                        if not entry.is_file(follow_symlinks=False):
                            continue
                    except OSError:
                        report.complete = False
                        continue
                    attrs = attributes(entry.path)
                    if attrs is not None and attrs & CLOUD_ONLY:
                        report.cloud_only += 1
                        _example(report, folder, entry.path, max_examples)
                    else:
                        report.local += 1
        except OSError:
            report.complete = False  # a folder that cannot be listed was not checked
            continue
    return report


def _example(report: Report, folder: Path, path: str, limit: int) -> None:
    if len(report.examples) < limit:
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
        for parts in CLOUD_SUBFOLDERS:
            sub = _real_dir(Path(home.path), *parts)
            if sub is not None:
                found.append(sub)
    return found


def _real_dir(base: Path, *parts: str) -> Path | None:
    """``base/part/…`` when every step is a folder and not a link."""
    for part in parts:
        base = base / part
        if base.is_symlink() or not base.is_dir():
            return None
    return base


def _homes(volume: Path) -> list[Path]:
    users = volume / "Users"
    if users.is_symlink():
        return []
    try:
        with os.scandir(users) as entries:
            return sorted(Path(e.path) for e in entries if not e.is_symlink() and e.is_dir())
    except OSError:
        return []


def _has_files(folder: Path) -> bool:
    """True when the folder holds anything besides Windows' own desktop.ini."""
    try:
        with os.scandir(folder) as entries:
            return any(e.name.casefold() != "desktop.ini" for e in entries)
    except FileNotFoundError:
        return False
    except OSError:
        return True  # unknown: do not claim it is empty


@dataclass
class Notes:
    """What else on a Windows disk would be lost by copying the usual folders."""

    # "OneDrive/Documents": Documents moved into OneDrive, the old folder is empty.
    moved: list[str] = field(default_factory=list)
    google_links: int = 0
    google_drive: bool = False  # Google Drive for desktop was used here
    complete: bool = True

    def __bool__(self) -> bool:
        return bool(self.moved or self.google_links or self.google_drive)

    def as_dict(self) -> dict[str, object]:
        return {
            "kind": "disk",
            "moved_into_onedrive": [_printable(m) for m in self.moved],
            "google_links": self.google_links,
            "google_drive": self.google_drive,
            "complete": self.complete,
        }


def disk_notes(
    volume: Path,
    *,
    max_entries: int = MAX_ENTRIES,
    max_seconds: float = MAX_SECONDS,
    clock: Callable[[], float] = time.monotonic,
) -> Notes:
    """Known folders moved into OneDrive and Google's pointer files, in every home.

    Only names are read. Application data (``AppData``) is not walked.
    """
    notes = Notes()
    homes = _homes(volume)
    for home in homes:
        if _real_dir(home, "AppData", "Local", "Google", "DriveFS") is not None:
            notes.google_drive = True
        try:
            with os.scandir(home) as entries:
                drives = sorted(
                    e.name
                    for e in entries
                    if e.name.casefold().startswith("onedrive")
                    and not e.is_symlink()
                    and e.is_dir()
                )
        except OSError:
            continue
        for drive in drives:
            for profile, names in KNOWN_FOLDERS.items():
                if _has_files(home / profile):
                    continue
                for name in names:
                    moved = _real_dir(home, drive, name)
                    if moved is not None and _has_files(moved):
                        notes.moved.append(f"{drive}/{name}")
    deadline = clock() + max_seconds
    seen = 0
    stack = [str(h) for h in homes]
    skip = {str(h / "AppData") for h in homes}
    while stack:
        try:
            with os.scandir(stack.pop()) as entries:
                for entry in entries:
                    seen += 1
                    if seen > max_entries or clock() > deadline:
                        notes.complete = False
                        return notes
                    if entry.is_symlink():
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        if entry.path not in skip:
                            stack.append(entry.path)
                    elif entry.name.casefold().endswith(GOOGLE_LINKS):
                        notes.google_links += 1
        except OSError:
            notes.complete = False
    return notes


def check_volume(
    volume: Path,
    *,
    attributes: Callable[[str], int | None] = ntfs_attributes,
    max_entries: int = MAX_ENTRIES,
    max_seconds: float = MAX_SECONDS,
    max_examples: int = EXAMPLES,
) -> list[Report]:
    """A report for every cloud folder on a Windows disk."""
    return [
        scan(
            folder,
            attributes=attributes,
            max_entries=max_entries,
            max_seconds=max_seconds,
            max_examples=max_examples,
        )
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
