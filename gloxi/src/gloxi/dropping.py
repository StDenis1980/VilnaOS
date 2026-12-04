# SPDX-License-Identifier: GPL-3.0-or-later
"""Files dropped on Gloxi (roadmap 1.2, R-3; decision of 2026-12-04).

Dropping a file on the window is the person's permission for Gloxi to read
that one file, until the conversation ends: Herkos gets it in ``read_files``
and lets the files tool read it, nothing beside it and no other operation.
Gloxi does not read it itself: it puts a request in the input field, and the
person sends it or changes it.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from gettext import gettext as _
from pathlib import Path

# A few at a time: each one is read whole into a small model's context.
MAX_DROPPED = 3


@dataclass(frozen=True)
class Drop:
    files: tuple[Path, ...]  # regular files to give Gloxi, at most MAX_DROPPED
    skipped: tuple[Path, ...]  # folders, missing files, and the ones over the limit


def sort_drop(paths: Iterable[Path | None]) -> Drop:
    """Split what was dropped into files Gloxi may read and the rest."""
    files: list[Path] = []
    skipped: list[Path] = []
    for path in paths:
        if path is None:
            continue
        if path.is_file() and len(files) < MAX_DROPPED and path not in files:
            files.append(path)
        elif path not in files:
            skipped.append(path)
    return Drop(tuple(files), tuple(skipped))


def drop_request(files: tuple[Path, ...]) -> str:
    """What Gloxi puts in the input field for the person to send."""
    if len(files) == 1:
        return _("Read the file “{path}” and tell me briefly what it is about.").format(
            path=files[0]
        )
    listed = ", ".join(f"“{f}”" for f in files)
    return _("Read the files {paths} and tell me briefly what each is about.").format(paths=listed)


def skipped_note(skipped: tuple[Path, ...]) -> str:
    names = ", ".join(p.name or str(p) for p in skipped)
    return _("Gloxi takes up to {n} files at a time, and no folders. Not taken: {names}.").format(
        n=MAX_DROPPED, names=names
    )
