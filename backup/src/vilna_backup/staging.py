# SPDX-License-Identifier: GPL-3.0-or-later
"""Put restored files in place only once all of them are there.

restic writes into a staging folder first. A full disk or a damaged backup
fails there, with the person's files untouched. Then each file gets a
temporary name beside the one it replaces, and is renamed over it in one step:
a file is either the old one or the whole restored one, never cut short.
"""

from __future__ import annotations

import contextlib
import errno
import os
import secrets
import shutil
import stat
from collections.abc import Iterable, Mapping
from pathlib import Path

PREFIX = ".vilna-restore-"
# One file that cannot be replaced is left as it is; anything else (a full disk) stops all.
_ONLY_THIS_FILE = {errno.EACCES, errno.EPERM, errno.EROFS, errno.EBUSY, errno.ENOTDIR, errno.EISDIR}

Signature = tuple[int, ...] | None


def signature(path: Path) -> Signature:
    """What tells whether a file was touched since it was looked at."""
    try:
        st = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None
    sig = (st.st_dev, st.st_ino, st.st_mode, st.st_size, st.st_mtime_ns)
    # Replacing one name of a hard-linked file changes the ctime of the others.
    return sig if st.st_nlink > 1 else (*sig, st.st_ctime_ns)


def blocked(root: Path, path: Path) -> bool:
    """A link or a file stands where a folder on the way from ``root`` should be.

    Writing through a link could change files anywhere, so it is never followed.
    """
    current = root
    for part in path.relative_to(root).parts[:-1]:
        current = current / part
        try:
            st = os.lstat(current)
        except FileNotFoundError:
            return False
        if not stat.S_ISDIR(st.st_mode):
            return True
    return False


def remove_tree(path: Path) -> None:
    """Remove a staging folder, also when the backup had read-only folders."""
    if path.is_symlink() or not path.is_dir():
        path.unlink(missing_ok=True)
        return
    for folder, _dirs, _files in os.walk(path):
        os.chmod(folder, stat.S_IMODE(os.lstat(folder).st_mode) | stat.S_IRWXU)
    shutil.rmtree(path)


def make_folders(path: Path) -> list[Path]:
    """``mkdir -p``; returns the folders that were not there, outermost first."""
    missing = []
    current = path
    while not current.exists():
        missing.append(current)
        current = current.parent
    path.mkdir(parents=True, exist_ok=True)
    return missing[::-1]


def remove_empty(folders: Iterable[Path]) -> None:
    for folder in reversed(list(folders)):
        with contextlib.suppress(OSError):  # something is in it now: it stays
            folder.rmdir()


def _copy_beside(source: Path, temporary: Path) -> None:
    """``source`` under the name ``temporary``, which may be on another file system."""
    try:
        os.rename(source, temporary)
        return
    except OSError as e:
        if e.errno != errno.EXDEV:
            raise
    mode = os.lstat(source).st_mode
    if stat.S_ISFIFO(mode):
        os.mkfifo(temporary, stat.S_IMODE(mode))
    else:
        shutil.copy2(source, temporary, follow_symlinks=False)


def place(
    staging: Path, root: Path, files: Mapping[Path, Signature], folders: Iterable[Path] = ()
) -> tuple[list[Path], list[Path]]:
    """Move ``files`` (names under ``root``) out of ``staging`` into ``root``.

    ``files`` gives for each name what was there when the person was asked
    (``None``: nothing). A name that holds something else by now is left alone.
    ``folders`` are folders the backup has and ``root`` lacks. Returns the
    names written and the names left as they are.
    """
    made: list[Path] = []
    ready: dict[Path, Path] = {}
    placed: list[Path] = []
    left: list[Path] = []
    wanted: list[Path] = []  # empty folders of the backup, kept once everything went well
    done = False
    try:
        for dest, seen in files.items():
            source = staging / dest.relative_to(root)
            if (
                not os.path.lexists(source)
                or (source.is_dir() and not source.is_symlink())  # never a folder over a file
                or blocked(root, dest)
                or signature(dest) != seen
            ):
                left.append(dest)
                continue
            temporary = dest.parent / f"{PREFIX}{secrets.token_hex(8)}"
            try:
                made += make_folders(dest.parent)
                ready[dest] = temporary
                _copy_beside(source, temporary)
            except OSError as e:
                if e.errno not in _ONLY_THIS_FILE:
                    raise
                ready.pop(dest, None)
                temporary.unlink(missing_ok=True)
                left.append(dest)
        for folder in folders:
            if not blocked(root, folder) and not os.path.lexists(folder):
                made += make_folders(folder)
                wanted.append(folder)
        os.sync()
        for dest, temporary in list(ready.items()):
            # Looked at again right before: copying the others may have taken long.
            if blocked(root, dest) or signature(dest) != files[dest]:
                left.append(dest)
                continue
            try:
                os.replace(temporary, dest)
            except OSError as e:
                if e.errno not in _ONLY_THIS_FILE:
                    raise
                left.append(dest)
                continue
            del ready[dest]
            placed.append(dest)
        done = True
    finally:
        for temporary in ready.values():
            temporary.unlink(missing_ok=True)
        keep = placed + wanted if done else placed
        remove_empty(f for f in made if not any(p.is_relative_to(f) for p in keep))
    # New folders get the permissions and times they had, innermost first.
    for folder in sorted(set(made), key=lambda p: len(p.parts), reverse=True):
        source = staging / folder.relative_to(root)
        if folder.is_dir() and source.is_dir():
            shutil.copystat(source, folder)
    return placed, left
