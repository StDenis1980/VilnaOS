# SPDX-License-Identifier: Apache-2.0
"""File operations, limited to the roots given at start-up.

The server checks the roots itself, even though Sandro already has: a tool
must not rely on its caller (defence in depth). Every change keeps a backup
first, so it can be undone with ``restore``.

``restore_snapshot`` puts files back from a Mitos snapshot of the home
(ADR 0026): the system Sandro takes a btrfs snapshot before and after an
action the tool that did it cannot undo, and this tool, running as the
person, copies back what the action changed.
"""

from __future__ import annotations

import codecs
import contextlib
import filecmp
import hashlib
import json
import os
import pwd
import secrets
import shutil
import stat
import time
from collections.abc import Iterable
from datetime import date
from pathlib import Path

from vilna_mcp_files import change_preview, tidy

MAX_READ_BYTES = 1024 * 1024
MAX_DOCUMENT_CHARS = 60_000
MAX_WRITE_BYTES = 10 * 1024 * 1024
# How long a file as it was when the person was asked is remembered: longer than
# a question stays open, so that an answer that never came does not block for good.
ASKED_SECONDS = 15 * 60
MAX_LIST = 1000
MAX_SEARCH_RESULTS = 200
MAX_SEARCH_FILE_BYTES = 2 * 1024 * 1024
# Backups for undo are kept as long as OneDrive keeps version history and
# deleted files for personal accounts: 30 days (decision of 2 November 2026).
DEFAULT_KEEP_DAYS = 30
# Where snapper keeps the snapshots of a home that is a subvolume of its own.
SNAPSHOTS = ".snapshots"
MAX_RESTORE = 1000
MAX_MOVES = 400
MAX_PLAN_SCAN = 5000
MAX_HASHED_FILES = 2000
MAX_HASHED_BYTES = 1024 * 1024 * 1024
# A file touched this recently may still be downloading: it stays where it is.
RECENT_SECONDS = 600
DEFAULT_OLD_INSTALLER_DAYS = 90


class FilesError(Exception):
    """A request the server will not or cannot carry out."""


class Files:
    def __init__(
        self,
        roots: Iterable[Path],
        backup_dir: Path,
        *,
        keep_days: float = DEFAULT_KEEP_DAYS,
        clock=time.time,
        home: Path | None = None,
        read_files: Iterable[Path] = (),
    ) -> None:
        self.roots = tuple(Path(os.path.realpath(r)) for r in roots)
        # Single files the person dropped on Gloxi: only read() may open them
        # (Sandro read_files, roadmap 1.2, R-3).
        self.read_files = frozenset(Path(os.path.realpath(f)) for f in read_files)
        # The person's home, whose snapshots restore_snapshot reads.
        self.home = Path(os.path.realpath(home or pwd.getpwuid(os.getuid()).pw_dir))
        if not self.roots and not self.read_files:
            raise FilesError("at least one root folder is required")
        self.backup_dir = Path(backup_dir)
        self.keep_seconds = keep_days * 86400
        self.clock = clock
        # What each file held when the person was asked about writing it (#1206).
        self._asked: dict[Path, tuple[str, float]] = {}
        self.prune()

    def prune(self) -> int:
        """Delete backups older than the retention period. Returns how many."""
        if not self.backup_dir.is_dir():
            return 0
        removed, now = 0, self.clock()
        for folder in self.backup_dir.iterdir():
            meta = folder / "meta.json"
            try:
                created = json.loads(meta.read_text(encoding="utf-8"))["time"]
            except (OSError, ValueError, KeyError, TypeError):
                continue  # not ours or half-written: leave it alone
            if now - created > self.keep_seconds:
                shutil.rmtree(folder, ignore_errors=True)
                removed += 1
        return removed

    # -- paths -------------------------------------------------------------

    def resolve(self, path: str, *, read_file: bool = False) -> Path:
        """``path`` checked to be inside the roots; with ``read_file``, it may
        also be one of the files that may only be read."""
        if not isinstance(path, str) or not path or "\x00" in path:
            raise FilesError("path must be a non-empty string")
        try:
            os.fsencode(path)  # a lone surrogate is no name on any disk
        except UnicodeEncodeError:
            raise FilesError("path has characters no file name can have") from None
        if not os.path.isabs(path):
            raise FilesError("path must be absolute")
        real = Path(os.path.realpath(path))
        if read_file and real in self.read_files:
            return real
        if not self._inside_roots(real):
            raise FilesError(f"{path} is outside the allowed folders")
        # Snapshots are Mitos's: read-only, and not for Gloxi to look into.
        if SNAPSHOTS in real.parts:
            raise FilesError(f"{path} is inside a snapshot folder")
        # The undo copies are this server's own: a changed meta.json would
        # make restore write anywhere.
        if self._in_backups(real):
            raise FilesError(f"{path} is inside the undo copies of this tool")
        return real

    def _inside_roots(self, real: Path) -> bool:
        return any(real == r or real.is_relative_to(r) for r in self.roots)

    def _in_backups(self, real: Path) -> bool:
        backups = Path(os.path.realpath(self.backup_dir))
        return real == backups or real.is_relative_to(backups)

    def _open_dir(self, folder: Path) -> int:
        """A descriptor for ``folder``, checked to be allowed *after* opening.

        Names are looked up again on every use; between the check in
        :meth:`resolve` and the use, another program could swap a folder
        for a link to elsewhere. Working through the descriptor of a folder
        that was checked once it was open closes that gap.
        """
        try:
            fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        except OSError as e:
            raise FilesError(f"cannot open the folder {folder}: {e.strerror}") from None
        real = _fd_path(fd)
        if not self._inside_roots(real) or SNAPSHOTS in real.parts or self._in_backups(real):
            os.close(fd)
            raise FilesError(f"{folder} moved outside the allowed folders")
        return fd

    def _ensure_dir(self, folder: Path) -> int:
        """Like :meth:`_open_dir`, making the folders that are missing on the way."""
        missing: list[str] = []
        current = folder
        while not os.path.lexists(current):
            missing.append(current.name)
            current = current.parent
        fd = self._open_dir(current)
        try:
            for name in reversed(missing):
                with contextlib.suppress(FileExistsError):
                    os.mkdir(name, dir_fd=fd)
                child = os.open(
                    name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fd
                )
                os.close(fd)
                fd = child
        except OSError as e:
            os.close(fd)
            raise FilesError(f"cannot make the folder {folder}: {e.strerror}") from None
        return fd

    def _open_file(self, f: Path) -> int:
        """A descriptor of the regular file ``f``, never a FIFO or a device, never via a link."""
        dir_fd = self._open_dir(f.parent)
        try:
            fd = os.open(
                f.name,
                os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
                dir_fd=dir_fd,
            )
        except OSError as e:
            raise FilesError(f"cannot open {f}: {e.strerror}") from None
        finally:
            os.close(dir_fd)
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            os.close(fd)
            raise FilesError(f"{f} is not a regular file")
        return fd

    def _open_read_file(self, f: Path) -> int:
        """A descriptor of a dropped file: that very file, never via a link."""
        try:
            fd = os.open(f, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        except OSError as e:
            raise FilesError(f"cannot open {f}: {e.strerror}") from None
        if not stat.S_ISREG(os.fstat(fd).st_mode) or _fd_path(fd) not in self.read_files:
            os.close(fd)
            raise FilesError(f"{f} is not the file that was given")
        return fd

    # -- reading -----------------------------------------------------------

    def list(self, path: str) -> dict:
        folder = self.resolve(path)
        if not folder.is_dir():
            raise FilesError(f"{path} is not a folder")
        entries = []
        dir_fd = self._open_dir(folder)
        try:
            with os.scandir(dir_fd) as it:
                found = sorted(it, key=lambda e: e.name)
            for entry in found[:MAX_LIST]:
                try:
                    st = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                kind = "folder" if stat.S_ISDIR(st.st_mode) else "file"
                entries.append(
                    {
                        "name": entry.name,
                        "type": kind,
                        "size": st.st_size,
                        "modified": _day_of(st.st_mtime),
                    }
                )
        finally:
            os.close(dir_fd)
        return {"path": str(folder), "entries": entries, "truncated": len(entries) >= MAX_LIST}

    def read(self, path: str) -> dict:
        from vilna_mcp_files import extract  # imports this module's error

        f = self.resolve(path, read_file=True)
        if not f.is_file():
            raise FilesError(f"{path} is not a file")
        opened = self._open_read_file(f) if f in self.read_files else self._open_file(f)
        with os.fdopen(opened, "rb") as handle:
            head = handle.read(16)
            what = extract.kind(head, f.name)
            limit = MAX_READ_BYTES if what is None else extract.MAX_DOCUMENT_BYTES
            data = head + handle.read(limit + 1 - len(head))  # never the whole of a huge file
        if what is not None:
            try:
                return {"path": str(f), **extract.extract(data, what)}
            except extract.ExtractError as exc:
                raise FilesError(f"{path}: {exc}") from None
        truncated = len(data) > MAX_READ_BYTES
        try:
            # A cut can fall inside a letter: the decoder keeps such a tail back.
            text = codecs.getincrementaldecoder("utf-8")().decode(
                data[:MAX_READ_BYTES], final=not truncated
            )
        except UnicodeDecodeError:
            raise FilesError(f"{path} is not a UTF-8 text file") from None
        return {"path": str(f), "text": text, "truncated": truncated}

    def read_document(self, path: str) -> dict:
        """The plain text of a document: .txt, .md, .csv, OpenDocument or .docx."""
        from vilna_mcp_files import content_search, extract

        f = self.resolve(path, read_file=True)
        if not f.is_file():
            raise FilesError(f"{path} is not a file")
        suffix = f.suffix.casefold()
        if suffix not in content_search.SUPPORTED_SUFFIXES:
            raise FilesError(f"{path}: only text, ODF and DOCX documents can be read")
        opened = self._open_read_file(f) if f in self.read_files else self._open_file(f)
        with os.fdopen(opened, "rb") as handle:
            data = handle.read(content_search.MAX_FILE_BYTES + 1)
        if len(data) > content_search.MAX_FILE_BYTES:
            raise FilesError(f"{path} is too large")
        if suffix in (".docx", ".odt"):
            # The same reader as ``read``: a paragraph or a table row per line.
            try:
                found = extract.extract(data, suffix[1:], max_chars=MAX_DOCUMENT_CHARS)
            except extract.ExtractError as exc:
                raise FilesError(f"{path}: {exc}") from None
            return {"path": str(f), "text": found["text"], "truncated": found["truncated"]}
        text = content_search.document_text(data, suffix)
        if text is None:
            raise FilesError(f"{path} could not be read as a document")
        return {
            "path": str(f),
            "text": text[:MAX_DOCUMENT_CHARS],
            "truncated": len(text) > MAX_DOCUMENT_CHARS,
        }

    def search_content(self, path: str, query: str) -> dict:
        """Ranked search of the text of documents under ``path`` (BM25, excerpts)."""
        from vilna_mcp_files import content_search

        return content_search.search(path, query, roots=self.roots, backup_dir=self.backup_dir)

    def search(self, path: str, query: str) -> dict:
        folder = self.resolve(path)
        if not folder.is_dir():
            raise FilesError(f"{path} is not a folder")
        if not isinstance(query, str) or not query.strip():
            raise FilesError("query must be a non-empty string")
        needle = query.casefold()
        matches: list[dict] = []
        unreadable: list[OSError] = []
        root_fd = self._open_dir(folder)
        try:
            # Walked through descriptors: a folder swapped for a link is not followed.
            for dirpath, dirnames, filenames, dir_fd in os.fwalk(
                ".", dir_fd=root_fd, onerror=unreadable.append
            ):
                here = _fd_path(dir_fd)
                if not self._inside_roots(here) or self._in_backups(here):
                    dirnames.clear()
                    continue
                dirnames[:] = sorted(
                    d for d in dirnames if not d.startswith(".") and not self._in_backups(here / d)
                )
                for name in sorted(filenames):
                    hit = _match(dir_fd, name, needle)
                    if hit:
                        path_found = folder / os.path.normpath(os.path.join(dirpath, name))
                        matches.append({"path": str(path_found), "match": hit})
                        if len(matches) >= MAX_SEARCH_RESULTS:
                            return {"matches": matches, "truncated": True}
        finally:
            os.close(root_fd)
        out: dict = {"matches": matches, "truncated": False}
        if unreadable:
            # "Nothing found" must not hide "not allowed to look".
            out["unreadable_folders"] = len(unreadable)
        return out

    # -- changing ----------------------------------------------------------

    def create(self, path: str, text: str) -> dict:
        f = self.resolve(path)
        data = _encode(text)  # refused text leaves no undo copy behind
        self._can_create(f, path)
        backup = self._backup(f)
        try:
            self._write(f, data, new=True)
        except FilesError:
            # Nothing was created, so there is nothing to undo.
            shutil.rmtree(self.backup_dir / backup, ignore_errors=True)
            raise
        return {"path": str(f), "backup_id": backup}

    def write(self, path: str, text: str) -> dict:
        f = self.resolve(path)
        self._own(path)
        data = _encode(text)
        self._can_write(f, path)
        self._unchanged_since_asked(f, path)
        data = self._keep_line_end(f, data)
        backup = self._backup(f)
        self._write(f, data)
        return {"path": str(f), "backup_id": backup}

    def delete(self, path: str) -> dict:
        f = self.resolve(path)
        self._own(path)
        self._can_delete(f, path)
        backup = self._backup(f)
        dir_fd = self._open_dir(f.parent)
        try:
            os.unlink(f.name, dir_fd=dir_fd)
        finally:
            os.close(dir_fd)
        return {"path": str(f), "backup_id": backup}

    # -- what an operation needs before it starts --------------------------

    @staticmethod
    def _can_create(f: Path, path: str) -> None:
        if f.exists() or f.is_symlink():
            raise FilesError(f"{path} already exists")
        if not f.parent.is_dir():
            raise FilesError(f"folder {f.parent} does not exist")

    @staticmethod
    def _can_write(f: Path, path: str) -> None:
        if not f.is_file():
            raise FilesError(f"{path} is not an existing file (use create)")
        if not os.access(f, os.W_OK):
            raise FilesError(f"{path} is read-only")

    @staticmethod
    def _can_delete(f: Path, path: str) -> None:
        if not f.is_file():
            raise FilesError(f"{path} is not a file (folders are not deleted)")
        if not os.access(f, os.W_OK):
            raise FilesError(f"{path} is read-only")

    # -- telling what a change will do -------------------------------------

    def describe(
        self,
        path: str | None = None,
        text: str | None = None,
        folder: str | None = None,
        sources: list[str] | None = None,
        destinations: list[str] | None = None,
        backup_id: str | None = None,
        change: str | None = None,
    ) -> dict:
        """What ``write``, ``create``, ``delete`` (by ``path``) or ``move`` (by
        ``folder``) would do, for Sandro to show before it asks. Changes nothing.

        With ``change`` (the operation Sandro is about to ask for), an action
        that cannot happen is answered ``{"impossible": why}``, so that nobody is
        asked about it (#1117). Paths are resolved first: outside the allowed
        folders the answer does not depend on what is there."""
        undo = change_preview.UNDO.format(days=f"{self.keep_seconds / 86400:g}")
        if backup_id is not None:
            return {"facts": self._describe_restore(path, backup_id)}
        if folder is not None:
            if not sources or not destinations or len(sources) != len(destinations):
                raise FilesError("sources and destinations must be lists of the same length")
            root = self.resolve(folder)
            froms = [self.resolve(s) for s in sources]
            tos = [self.resolve(d) for d in destinations]
            if change == "move":
                try:
                    self._move_pairs(folder, sources, destinations)
                except FilesError as e:
                    return {"impossible": str(e)}
            return {"facts": change_preview.moves(root, froms, tos, undo)}
        if path is None:
            raise FilesError("path or folder is required")
        f = self.resolve(path)
        self._own(path)
        check = {
            "create": self._can_create,
            "write": self._can_write,
            "delete": self._can_delete,
        }.get(change or "")
        if check is not None:
            try:
                check(f, path)
            except FilesError as e:
                return {"impossible": str(e)}
        facts: dict = {
            "File": change_preview.clean(f.name),
            "Folder": change_preview.clean(str(f.parent)),
        }
        if not f.is_file():
            if text is None:
                raise FilesError(f"{path} is not a file")
            _encode(text)
            facts |= change_preview.compare("", text)
            facts.pop("Places changed", None)
            facts.pop("Words removed", None)
            facts["To undo"] = undo
            return {"facts": facts}
        if change == "write":
            self._asked[f] = (self._digest(f), self.clock())
        size, old, too_large = self._text_of(f)
        facts["File size"] = size
        if text is None:
            if old:
                facts["Starts with"] = change_preview.clean(old[: change_preview.MAX_SIDE])
        else:
            new = self._keep_line_end(f, _encode(text)).decode("utf-8")
            if too_large or len(new) > change_preview.MAX_COMPARE_BYTES:
                facts["Please note"] = change_preview.TOO_LARGE
            elif old is None:
                facts["Please note"] = change_preview.NOT_TEXT
            else:
                facts |= change_preview.compare(old, new)
        facts["To undo"] = undo
        return {"facts": facts}

    def _digest(self, f: Path) -> str:
        fd = (
            os.open(f, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
            if self._in_backups(f)
            else self._open_file(f)
        )
        with os.fdopen(fd, "rb") as handle:
            return hashlib.file_digest(handle, "sha256").hexdigest()

    def _unchanged_since_asked(self, f: Path, path: str) -> None:
        """Refuse to write over what the person saved while Sandro was asking: the
        new text was made from the file as it was before (#1206)."""
        digest, when = self._asked.pop(f, ("", 0.0))
        if digest and self.clock() - when < ASKED_SECONDS and self._digest(f) != digest:
            raise FilesError(
                f"{path} was changed after you were asked about this, so nothing was "
                "written. Tell the person, and read the file again before changing it"
            )

    def _keep_line_end(self, f: Path, data: bytes) -> bytes:
        """``data`` with the line break that ended the file: a model asked to change
        one date gives the text back without it (#952)."""
        if not data or data.endswith((b"\n", b"\r")):
            return data
        with os.fdopen(self._open_file(f), "rb") as handle:
            size = os.fstat(handle.fileno()).st_size
            handle.seek(max(0, size - 2))
            end = handle.read(2)
        if not end.endswith(b"\n"):
            return data
        return data + (b"\r\n" if end == b"\r\n" else b"\n")

    def _text_of(self, f: Path) -> tuple[str, str | None, bool]:
        """The size of ``f`` as shown, its text (``None``: not plain text or too
        large to compare) and whether it is too large."""
        fd = (
            os.open(f, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
            if self._in_backups(f)  # this server's own undo copy
            else self._open_file(f)
        )
        with os.fdopen(fd, "rb") as handle:
            size = os.fstat(handle.fileno()).st_size
            data = handle.read(change_preview.MAX_COMPARE_BYTES + 1)
        too_large = len(data) > change_preview.MAX_COMPARE_BYTES
        shown = f"{size} B" if size < 1000 else f"{size / 1000:.1f} kB"
        return shown, None if too_large else _plain_text(data), too_large

    def _describe_restore(self, path: str | None, backup_id: str) -> dict:
        """What ``restore`` would bring back. Changes nothing."""
        if path is None or not backup_id.isalnum():
            raise FilesError("path and backup_id are required")
        target = self.resolve(path)
        self._own(path)
        folder = self.backup_dir / backup_id
        try:
            meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
            if meta.get("kind") == "moves":
                if target != Path(meta["path"]):
                    raise FilesError(f"backup {backup_id} belongs to another folder")
                done = [(self._recorded(a), self._recorded(b)) for a, b in meta["moves"]]
                return change_preview.moves(
                    target, [b for _, b in done], [a for a, _ in done], None
                )
            if meta["path"] != str(target):
                raise FilesError(f"backup {backup_id} belongs to another file")
            existed = bool(meta["existed"])
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            raise FilesError(f"no readable backup {backup_id}") from None
        facts: dict = {
            "File": change_preview.clean(target.name),
            "Folder": change_preview.clean(str(target.parent)),
        }
        current = self._text_of(target) if target.is_file() else None
        if not existed:
            facts["Please note"] = change_preview.REMOVES_FILE
            if current:
                facts["File size"] = current[0]
                if current[1]:
                    facts["Starts with"] = change_preview.clean(
                        current[1][: change_preview.MAX_SIDE]
                    )
            return facts
        try:
            size, old, too_large = self._text_of(folder / "content")
        except OSError:
            raise FilesError(f"backup {backup_id} is damaged") from None
        if current is None:
            facts["Please note"] = change_preview.COMES_BACK
            facts["File size"] = size
            if old:
                facts["Starts with"] = change_preview.clean(old[: change_preview.MAX_SIDE])
        elif too_large or current[2]:
            facts["Please note"] = change_preview.TOO_LARGE
        elif old is None or current[1] is None:
            facts["Please note"] = change_preview.NOT_TEXT
        else:
            facts |= change_preview.compare(current[1], old)
        return facts

    # -- tidying -----------------------------------------------------------

    def tidy_plan(self, path: str, old_days: int = DEFAULT_OLD_INSTALLER_DAYS) -> dict:
        """What a tidy-up of ``path`` would do. Changes nothing, deletes nothing.

        Files lying directly in the folder go into one subfolder per kind
        (Documents, Images, ...); a copy of a file that is already there goes to
        ``Duplicates``; installers older than ``old_days`` are only listed.
        """
        folder = self.resolve(path)
        if not folder.is_dir():
            raise FilesError(f"{path} is not a folder")
        dir_fd = self._open_dir(folder)
        now = self.clock()
        files, skipped, taken_top, subfolders = [], [], set(), {}
        recent = 0
        try:
            with os.scandir(dir_fd) as it:
                for i, entry in enumerate(it):
                    name = entry.name
                    taken_top.add(name)
                    if i >= MAX_PLAN_SCAN:
                        skipped.append(
                            {"name": "...", "why": "too many entries; the rest are not looked at"}
                        )
                        break
                    try:
                        st = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if stat.S_ISDIR(st.st_mode):
                        subfolders[name] = None
                    elif not stat.S_ISREG(st.st_mode):
                        skipped.append({"name": name, "why": "not a regular file"})
                    elif name.startswith("."):
                        skipped.append({"name": name, "why": "hidden file"})
                    elif tidy.is_partial(name):
                        skipped.append({"name": name, "why": "an unfinished download"})
                    elif now - st.st_mtime < RECENT_SECONDS:
                        recent += 1
                        skipped.append({"name": name, "why": "changed in the last minutes"})
                    else:
                        files.append((name, st))
            taken = {
                cat: self._names_in(dir_fd, cat)
                for cat in [*tidy.CATEGORY_OF.values(), tidy.DUPLICATES]
                if cat in subfolders
            }
        finally:
            os.close(dir_fd)
        files.sort(key=lambda f: f[0])

        duplicates = self._find_duplicates(folder, files)
        copies = {c for d in duplicates for c in d["copies_names"]}
        moves, left = [], 0
        planned: dict[str, set[str]] = {}

        def place(sub: str, name: str, kind: str, reason: str) -> None:
            names = planned.setdefault(sub, set(taken.get(sub, ())))
            final = tidy.unique_name(name, names)
            names.add(final)
            moves.append(
                {
                    "from": str(folder / name),
                    "to": str(folder / sub / final),
                    "category": kind,
                    "reason": reason,
                }
            )

        for name, _ in files:
            if name in copies:
                place(tidy.DUPLICATES, name, "Duplicates", "an identical copy of another file here")
                continue
            cat = tidy.category(name)
            if cat is None:
                left += 1
                continue
            place(cat, name, cat, f"a .{tidy.extension(name)} file")
        # A category folder that is really a file would make the move fail: say so now.
        clash = [
            c
            for c in {m["to"].split("/")[-2] for m in moves}
            if c in taken_top and c not in subfolders
        ]
        if clash:
            raise FilesError(f"{sorted(clash)} exist in {folder} but are not folders")

        cutoff = now - max(int(old_days), 0) * 86400
        old = [
            {
                "path": str(folder / n),
                "size": st.st_size,
                "days_old": int((now - st.st_mtime) // 86400),
            }
            for n, st in files
            if tidy.extension(n) in tidy.INSTALLER_EXTENSIONS and st.st_mtime < cutoff
        ]
        truncated = len(moves) > MAX_MOVES
        out_duplicates = [
            {"keep": d["keep"], "copies": d["copies"], "size": d["size"]} for d in duplicates
        ]
        return {
            "path": str(folder),
            "moves": moves[:MAX_MOVES],
            "moves_total": len(moves),
            "truncated": truncated,
            "duplicates": out_duplicates,
            "old_installers": old,
            "left_in_place": left,
            "recent_files": recent,
            "skipped": skipped[:50],
            "deletes": 0,
        }

    @staticmethod
    def _names_in(dir_fd: int, name: str) -> set[str]:
        try:
            sub = os.open(
                name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=dir_fd
            )
        except OSError:
            return set()
        try:
            with os.scandir(sub) as it:
                return {e.name for e in it}
        except OSError:
            return set()
        finally:
            os.close(sub)

    def _find_duplicates(self, folder: Path, files: list) -> list[dict]:
        """Groups of identical files (same size, same SHA-256); the oldest is kept."""
        by_size: dict[int, list] = {}
        for name, st in files:
            if st.st_size > 0:
                by_size.setdefault(st.st_size, []).append((name, st))
        hashed_files = hashed_bytes = 0
        groups = []
        for size, same in sorted(by_size.items()):
            if len(same) < 2:
                continue
            by_hash: dict[str, list] = {}
            for name, st in same:
                if hashed_files >= MAX_HASHED_FILES or hashed_bytes + size > MAX_HASHED_BYTES:
                    break
                try:
                    digest = self._sha256(folder / name)
                except FilesError:
                    continue
                hashed_files += 1
                hashed_bytes += size
                by_hash.setdefault(digest, []).append((name, st))
            for items in by_hash.values():
                if len(items) > 1:
                    items.sort(key=lambda it: (it[1].st_mtime, it[0]))
                    groups.append(
                        {
                            "keep": str(folder / items[0][0]),
                            "copies": [str(folder / n) for n, _ in items[1:]],
                            "copies_names": [n for n, _ in items[1:]],
                            "size": size,
                        }
                    )
        return groups

    def _sha256(self, f: Path) -> str:
        h = hashlib.sha256()
        with os.fdopen(self._open_file(f), "rb") as handle:
            while chunk := handle.read(1024 * 1024):
                h.update(chunk)
        return h.hexdigest()

    def _move_pairs(
        self, folder: str, sources: list[str], destinations: list[str]
    ) -> tuple[Path, list[tuple[Path, Path]]]:
        """Every move checked before the first one is made."""
        root = self.resolve(folder)
        if not root.is_dir():
            raise FilesError(f"{folder} is not a folder")
        if not sources or len(sources) != len(destinations):
            raise FilesError("sources and destinations must be lists of the same, non-zero length")
        if len(sources) > MAX_MOVES:
            raise FilesError(f"at most {MAX_MOVES} files in one call")
        pairs, seen = [], set()
        for s, d in zip(sources, destinations, strict=True):
            src, dst = self.resolve(s), self.resolve(d)
            self._own(s)
            self._own(d)
            if src.parent != root:
                raise FilesError(f"{s} is not directly in {folder}")
            if dst.parent.parent != root and dst.parent != root:
                raise FilesError(f"{d} must be in {folder} or in a folder directly inside it")
            if src == dst:
                raise FilesError(f"{s} would not move")
            if dst in seen:
                raise FilesError(f"two files would both go to {d}")
            seen.add(dst)
            st = os.lstat(src) if (src.exists() or src.is_symlink()) else None
            if st is None or not stat.S_ISREG(st.st_mode):
                raise FilesError(f"{s} is not a file")
            if os.path.lexists(dst):
                raise FilesError(f"{d} already exists")
            if dst.parent != root and dst.parent.exists() and not dst.parent.is_dir():
                raise FilesError(f"{dst.parent} is not a folder")
            pairs.append((src, dst))
        return root, pairs

    def move(self, folder: str, sources: list[str], destinations: list[str]) -> dict:
        """Move files inside ``folder``: ``sources[i]`` to ``destinations[i]``.

        Nothing is overwritten and nothing is deleted. Either every move is done
        or none is. The undo is a journal: ``restore`` with the returned backup_id.
        """
        root, pairs = self._move_pairs(folder, sources, destinations)
        root_fd = self._open_dir(root)
        made: list[str] = []
        done: list[tuple[Path, Path]] = []
        try:
            try:
                for src, dst in pairs:
                    if (
                        dst.parent != root
                        and dst.parent.name not in made
                        and not dst.parent.exists()
                    ):
                        os.mkdir(dst.parent.name, 0o755, dir_fd=root_fd)
                        made.append(dst.parent.name)
                    self._move_one(src, dst)
                    done.append((src, dst))
            except (OSError, FilesError) as e:
                _, left = self._undo_moves(root, done, made)
                reason = e.strerror if isinstance(e, OSError) else str(e)
                if left:
                    where = ", ".join(str(item["path"]) for item in left[:5])
                    raise FilesError(
                        f"the move stopped ({reason}) and could not be taken back for "
                        f"{len(left)} file(s), which stay where they are now: {where}"
                    ) from None
                raise FilesError(f"no file was moved: {reason}") from None
        finally:
            os.close(root_fd)
        try:
            backup_id = self._journal_moves(root, done, made)
        except OSError as e:
            # Without the journal the move could not be undone: take it back.
            _, left = self._undo_moves(root, done, made)
            if left:
                where = ", ".join(str(item["path"]) for item in left[:5])
                raise FilesError(
                    f"the undo record could not be written ({e.strerror}) and the move could "
                    f"not be taken back for {len(left)} file(s), which stay where they are "
                    f"now: {where}"
                ) from None
            raise FilesError(
                f"no file was moved: the undo record could not be written ({e.strerror})"
            ) from None
        return {
            "path": str(root),
            "moved": len(done),
            "moves": [{"from": str(a), "to": str(b)} for a, b in done],
            "backup_id": backup_id,
        }

    def _move_one(self, src: Path, dst: Path) -> None:
        """Hard-link then unlink: unlike a rename, it never replaces an existing file.

        The source is checked again once it is linked: if it was swapped for a
        link or another file after the check, the link is taken away. If the
        source cannot be removed, the new link is taken away too, so a failed
        move leaves no copy behind.
        """
        sfd, dfd = self._open_dir(src.parent), self._open_dir(dst.parent)
        try:
            try:
                os.link(src.name, dst.name, src_dir_fd=sfd, dst_dir_fd=dfd, follow_symlinks=False)
            except OSError as e:
                raise FilesError(f"cannot move {src.name}: {e.strerror}") from None
            try:
                st = os.stat(dst.name, dir_fd=dfd, follow_symlinks=False)
                if not stat.S_ISREG(st.st_mode):
                    raise FilesError(f"{src.name} is not a file")
                os.unlink(src.name, dir_fd=sfd)
            except (OSError, FilesError) as e:
                with contextlib.suppress(OSError):
                    os.unlink(dst.name, dir_fd=dfd)
                if isinstance(e, FilesError):
                    raise
                raise FilesError(f"cannot move {src.name}: {e.strerror}") from None
        finally:
            os.close(sfd)
            os.close(dfd)

    def _undo_moves(self, root: Path, done: list, made: list[str]) -> tuple[list[str], list[dict]]:
        restored, skipped = [], []
        for src, dst in reversed(done):
            try:
                if os.path.lexists(src):
                    raise FilesError("the original place is taken again")
                st = os.lstat(dst)
                if not stat.S_ISREG(st.st_mode):
                    raise FilesError("it is no longer a file")
                self._move_one(dst, src)
                restored.append(str(src))
            except (OSError, FilesError) as e:
                why = e.strerror if isinstance(e, OSError) else str(e)
                skipped.append({"path": str(dst), "why": why or "missing"})
        for name in reversed(made):
            with contextlib.suppress(OSError):
                (root / name).rmdir()  # only if empty: the person's files stay
        return restored, skipped

    def _journal_moves(self, root: Path, done: list, made: list[str]) -> str:
        self.prune()
        backup_id = f"{int(self.clock())}{secrets.token_hex(6)}"
        self.backup_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.backup_dir.chmod(0o700)
        folder = self.backup_dir / backup_id
        folder.mkdir(mode=0o700)
        meta = {
            "kind": "moves",
            "path": str(root),
            "existed": False,
            "time": self.clock(),
            "moves": [[str(a), str(b)] for a, b in done],
            "made": made,
        }
        (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
        return backup_id

    def _restore_moves(self, path: str, backup_id: str, meta: dict) -> dict:
        root = self.resolve(path)
        if root != Path(meta["path"]) or not root.is_dir():
            raise FilesError(f"backup {backup_id} belongs to another folder")
        try:
            done = [(self._recorded(a), self._recorded(b)) for a, b in meta["moves"]]
            made = list(meta["made"])
            if not all(
                isinstance(m, str) and "/" not in m and m not in ("", ".", "..") for m in made
            ):
                raise ValueError("not names of folders")
        except (TypeError, ValueError, KeyError):
            raise FilesError(f"backup {backup_id} is damaged") from None
        restored, skipped = self._undo_moves(root, done, made)
        return {"path": str(root), "restored": restored, "skipped": skipped, "undone": backup_id}

    def _recorded(self, path: object) -> Path:
        """A path of the undo journal of a move, as it was written: never followed.

        ``resolve`` follows links, so a moved file or its folder that was
        replaced by a link since would make the undo move the file the link
        points to. The path is taken as spelled, must stay inside the allowed
        folders, and a link anywhere on the way inside them is refused.
        """
        if not isinstance(path, str) or not os.path.isabs(path) or "\x00" in path:
            raise ValueError("not a recorded path")
        named = Path(os.path.normpath(path))
        if str(named) != path.rstrip("/") and str(named) != path:
            raise ValueError("not a recorded path")
        parent = Path(os.path.realpath(named.parent))
        if not self._inside_roots(parent / named.name):
            raise FilesError(f"{path} is outside the allowed folders")
        self._own(str(named))
        return named

    def _own(self, path: str) -> None:
        """A link is not changed through: the change would land on another file.

        Every part of ``path`` that lies inside an allowed folder is looked at,
        so a linked folder on the way counts too. Links above the allowed
        folders (``/home`` on some systems) are not the person's files.
        """
        named = Path(path)
        for part in (named, *named.parents):
            if part.is_symlink() and self._inside_roots(Path(os.path.realpath(part.parent))):
                raise FilesError(f"{path} is a link; change the file it points to by its own name")

    def restore(self, path: str, backup_id: str) -> dict:
        """Put ``path`` back the way it was before the change ``backup_id``.

        The current state is backed up first, so a restore can be undone too.
        """
        if not isinstance(backup_id, str) or not backup_id.isalnum():
            raise FilesError("bad backup_id")
        folder = self.backup_dir / backup_id
        try:
            meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            raise FilesError(
                f"no backup {backup_id} (backups are kept {self.keep_seconds / 86400:g} days)"
            ) from None
        if isinstance(meta, dict) and meta.get("kind") == "moves":
            return self._restore_moves(path, backup_id, meta)
        if (
            not isinstance(meta, dict)
            or not isinstance(meta.get("path"), str)
            or not isinstance(meta.get("existed"), bool)
        ):
            raise FilesError(f"backup {backup_id} is damaged")
        target = self.resolve(meta["path"])
        self._own(path)
        if target != self.resolve(path):
            raise FilesError(f"backup {backup_id} belongs to another file")
        if target != Path(meta["path"]):
            # The file was backed up by its real name; a link there now would
            # put the old content into another file.
            raise FilesError(f"{meta['path']} is now a link; nothing is put back through it")
        undo = self._backup(target)
        if meta["existed"]:
            if not target.parent.is_dir():
                raise FilesError(f"folder {target.parent} no longer exists")
            dir_fd = self._open_dir(target.parent)
            try:
                _copy_into(folder / "content", dir_fd, target.name)
            except OSError as e:
                raise FilesError(f"cannot put {target} back: {e.strerror}") from None
            finally:
                os.close(dir_fd)
        elif target.parent.is_dir():
            dir_fd = self._open_dir(target.parent)
            try:
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(target.name, dir_fd=dir_fd)
            except OSError as e:
                raise FilesError(f"cannot take {target} away: {e.strerror}") from None
            finally:
                os.close(dir_fd)
        return {"path": str(target), "restored": backup_id, "backup_id": undo}

    def restore_snapshot(self, pre: int, paths: list[str], post: int | None = None) -> dict:
        """Put ``paths`` back as they were in snapshot ``pre`` of the home.

        A path the action created goes away; one it changed or deleted comes
        back from the snapshot. With ``post`` (the snapshot right after the
        action), a path the person changed again since is left alone and
        reported in ``skipped``, so undo never loses their later work. No
        backup is kept here: the system Sandro takes a snapshot before this
        call, which makes it undoable in turn.
        """
        before = self._snapshot(pre)
        after = self._snapshot(post) if post is not None else None
        if not isinstance(paths, list) or not paths or len(paths) > MAX_RESTORE:
            raise FilesError(f"paths must be a list of 1 to {MAX_RESTORE} files")
        targets = []
        for p in paths:
            target = self.resolve(p)
            if not target.is_relative_to(self.home):
                raise FilesError(f"{p} is not in the home folder the snapshots are of")
            targets.append(target)
        restored: list[str] = []
        skipped: list[dict] = []

        def skip(t: Path, why: str) -> None:
            skipped.append({"path": str(t), "why": why})

        todo = []
        real_before = Path(os.path.realpath(before))
        for t in sorted(set(targets), key=lambda t: (len(t.parts), str(t))):
            rel = t.relative_to(self.home)
            src = before / rel
            # A link in the snapshot on the way to the file would copy whatever
            # it pointed to, from outside the home, into the home.
            if not Path(os.path.realpath(src.parent)).is_relative_to(real_before):
                skip(t, "links are not restored")
                continue
            if after is not None and not _same(t, after / rel):
                skip(t, "changed again after the action")
                continue
            todo.append((t, src))
        # Folders and files first, from the top down; removals after, from the bottom up.
        for t, src in todo:
            if src.is_symlink():
                skip(t, "links are not restored")
            elif src.is_dir():
                if t.is_dir() and not t.is_symlink():
                    continue
                if t.exists() or t.is_symlink():
                    skip(t, "something else is there now")
                    continue
                dir_fd = self._ensure_dir(t.parent)
                try:
                    os.mkdir(t.name, dir_fd=dir_fd)
                    shutil.copystat(src, _pinned(dir_fd, t.name), follow_symlinks=False)
                finally:
                    os.close(dir_fd)
                restored.append(str(t))
            elif src.is_file():
                if t.is_dir() and not t.is_symlink():
                    skip(t, "a folder is there now")
                    continue
                dir_fd = self._ensure_dir(t.parent)
                try:
                    _copy_into(src, dir_fd, t.name)
                finally:
                    os.close(dir_fd)
                restored.append(str(t))
        for t, src in reversed(todo):
            if src.exists() or src.is_symlink():
                continue
            if not (t.is_symlink() or t.exists()):
                continue
            dir_fd = self._open_dir(t.parent)
            try:
                if t.is_symlink() or t.is_file():
                    os.unlink(t.name, dir_fd=dir_fd)
                    restored.append(str(t))
                elif t.is_dir():
                    try:
                        os.rmdir(t.name, dir_fd=dir_fd)
                        restored.append(str(t))
                    except OSError:
                        skip(t, "the folder is not empty")
            finally:
                os.close(dir_fd)
        return {"snapshot": pre, "restored": sorted(restored), "skipped": skipped}

    def _snapshot(self, number: int) -> Path:
        if not isinstance(number, int) or isinstance(number, bool) or number <= 0:
            raise FilesError("a snapshot is a positive number")
        folder = self.home / SNAPSHOTS / str(number) / "snapshot"
        if not folder.is_dir():
            raise FilesError(f"no snapshot {number} of the home (it may have been cleaned up)")
        return folder

    def _backup(self, f: Path) -> str:
        self.prune()
        backup_id = f"{int(self.clock())}{secrets.token_hex(6)}"
        folder = self.backup_dir / backup_id
        # Copies of the person's files: only the person may even list them,
        # whatever the umask and the mode of their home.
        self.backup_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.backup_dir.chmod(0o700)
        folder.mkdir(mode=0o700)
        existed = f.is_file()
        if existed:
            with os.fdopen(self._open_file(f), "rb") as src, open(folder / "content", "wb") as dst:
                shutil.copyfileobj(src, dst)
            shutil.copystat(f, folder / "content")
        meta = {"path": str(f), "existed": existed, "time": self.clock()}
        (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
        return backup_id

    def _write(self, f: Path, data: bytes, *, new: bool = False) -> None:
        dir_fd = self._open_dir(f.parent)
        # A short name of our own: ".<name>.<random>" is too long for a 250-byte name.
        tmp = _temp_name()
        try:
            fd = os.open(
                tmp,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                0o600,
                dir_fd=dir_fd,
            )
            try:
                with os.fdopen(fd, "wb") as out:
                    out.write(data)
                    out.flush()
                    os.fsync(out.fileno())
                try:
                    mode = os.stat(f.name, dir_fd=dir_fd, follow_symlinks=False).st_mode
                    os.chmod(tmp, stat.S_IMODE(mode), dir_fd=dir_fd)
                except FileNotFoundError:
                    pass  # a new file stays private (0600), like the person's other notes
                if new:
                    _place_new(tmp, f.name, data, dir_fd)
                else:
                    os.replace(tmp, f.name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
            except BaseException:
                with contextlib.suppress(OSError):
                    os.unlink(tmp, dir_fd=dir_fd)
                raise
        except FileExistsError:
            raise FilesError(f"{f} already exists") from None
        except OSError as e:
            raise FilesError(f"cannot write {f}: {e.strerror}") from None
        finally:
            os.close(dir_fd)


def _encode(text: str) -> bytes:
    if not isinstance(text, str):
        raise FilesError("text must be a string")
    try:
        data = text.encode("utf-8")
    except UnicodeEncodeError:
        raise FilesError("text has characters that are not Unicode text") from None
    if len(data) > MAX_WRITE_BYTES:
        raise FilesError("text is too large")
    return data


def _plain_text(data: bytes) -> str | None:
    """The text of a plain UTF-8 file, ``None`` for anything else."""
    if b"\x00" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _temp_name() -> str:
    return f".vilna-{secrets.token_hex(6)}.tmp"


def _pinned(dir_fd: int, name: str) -> str:
    """``name`` in the very folder that is open, whatever its path points to now."""
    return f"/proc/self/fd/{dir_fd}/{name}"


def _copy_into(source: Path, dir_fd: int, name: str) -> None:
    """Put a copy of ``source`` at ``name`` in the open folder, all at once."""
    tmp = _temp_name()
    try:
        shutil.copy2(source, _pinned(dir_fd, tmp))
        os.replace(tmp, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp, dir_fd=dir_fd)
        raise


def _place_new(tmp: str, name: str, data: bytes, dir_fd: int) -> None:
    """Give ``tmp`` the name ``name`` unless something has it: never replaces."""
    try:
        os.link(tmp, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd, follow_symlinks=False)
    except FileExistsError:
        raise
    except OSError:
        # No hard links on this disk: create the file itself, exclusively.
        fd = os.open(
            name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
            0o600,
            dir_fd=dir_fd,
        )
        with os.fdopen(fd, "wb") as out:
            out.write(data)
    os.unlink(tmp, dir_fd=dir_fd)


def _match(dir_fd: int, name: str, needle: str) -> str | None:
    """How the file ``name`` of an open folder matches: by name, by text or not."""
    try:
        st = os.lstat(name, dir_fd=dir_fd)
        if needle in name.casefold():
            return None if stat.S_ISLNK(st.st_mode) else "name"
        # Only regular files: a FIFO would block the server for ever.
        if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_SEARCH_FILE_BYTES:
            return None
        fd = os.open(
            name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=dir_fd
        )
        with os.fdopen(fd, "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                return None
            text = handle.read(MAX_SEARCH_FILE_BYTES).decode("utf-8", errors="ignore")
    except OSError:
        return None
    return "text" if needle in text.casefold() else None


_DELETED = " (deleted)"


def _fd_path(fd: int) -> Path:
    """Where an open folder really is now, as the kernel sees it."""
    try:
        path = os.readlink(f"/proc/self/fd/{fd}")
    except OSError:
        return Path(os.path.realpath(f"/dev/fd/{fd}"))
    # A folder of the documents portal sometimes shows as ``… (deleted)`` for a
    # moment although it is there. The name is trusted only if it leads to this
    # very folder (same device and inode); a folder that really went away does not.
    if path.endswith(_DELETED):
        named = path[: -len(_DELETED)]
        try:
            now, there = os.fstat(fd), os.stat(named)
        except OSError:
            return Path(path)
        if (now.st_dev, now.st_ino) == (there.st_dev, there.st_ino):
            return Path(named)
    return Path(path)


def _same(a: Path, b: Path) -> bool:
    """``a`` is as ``b``: both missing, both folders, equal links or equal files."""
    if a.is_symlink() or b.is_symlink():
        return a.is_symlink() and b.is_symlink() and os.readlink(a) == os.readlink(b)
    if not a.exists() or not b.exists():
        return not a.exists() and not b.exists()
    if a.is_dir() or b.is_dir():
        return a.is_dir() and b.is_dir()
    return filecmp.cmp(a, b, shallow=False)


def _day_of(seconds: float) -> str:
    """The day a file was changed, or "" for a time no calendar holds."""
    try:
        return date.fromtimestamp(seconds).isoformat()
    except (OverflowError, OSError, ValueError):
        return ""
