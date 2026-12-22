# SPDX-License-Identifier: Apache-2.0
"""Tidying a folder such as Downloads: a plan first, moves after the person agrees.

Nothing here deletes. A plan only *names* what could be moved; duplicates go to a
``Duplicates`` folder and old installers are only pointed out, so the person decides
about deleting them separately (the ``delete`` operation, with its own consent).
"""

from __future__ import annotations

import os
from pathlib import PurePath

# Folder names are fixed English words: they are the same for every language, so a
# later "undo" and a second tidy-up find them again.
DUPLICATES = "Duplicates"
NAME_MAX = 255  # bytes, the limit of the usual Linux file systems

_BY_CATEGORY = {
    "Documents": "pdf doc docx odt rtf txt md epub xls xlsx ods csv ppt pptx odp tex",
    "Images": "jpg jpeg png gif webp bmp tif tiff svg heic heif avif raw cr2 nef",
    "Videos": "mp4 mkv avi mov webm wmv flv m4v mpg mpeg",
    "Music": "mp3 flac wav ogg opus m4a aac wma",
    "Archives": "zip tar gz tgz bz2 xz zst 7z rar",
    "Installers": "deb rpm exe msi dmg pkg appimage flatpakref flatpakrepo apk iso",
}
CATEGORY_OF = {ext: cat for cat, exts in _BY_CATEGORY.items() for ext in exts.split()}
INSTALLER_EXTENSIONS = frozenset(_BY_CATEGORY["Installers"].split()) - {"iso"}
# A download in progress, or a program's scratch file: never touched.
PARTIAL_SUFFIXES = (".part", ".crdownload", ".download", ".tmp", ".opdownload", ".!qb", ".aria2")


def extension(name: str) -> str:
    """``tar.gz`` is an archive, ``Report.PDF`` a document: the last suffix, lowercased."""
    return PurePath(name).suffix.lstrip(".").lower()


def category(name: str) -> str | None:
    return CATEGORY_OF.get(extension(name))


def is_partial(name: str) -> bool:
    return name.lower().endswith(PARTIAL_SUFFIXES)


def unique_name(name: str, taken: set[str]) -> str:
    """``name``, or ``stem (2).ext`` when ``name`` is taken; never overwrites."""
    if name not in taken:
        return name
    p = PurePath(name)
    stem, suffix = p.stem, p.suffix
    n = 2
    while (candidate := _fit(stem, f" ({n}){suffix}")) in taken:
        n += 1
    return candidate


def _fit(stem: str, tail: str) -> str:
    """``stem + tail`` within the name limit, cutting whole characters off the stem."""
    room = max(NAME_MAX - len(os.fsencode(tail)), 0)
    while len(os.fsencode(stem)) > room:
        stem = stem[:-1]
    return stem + tail
