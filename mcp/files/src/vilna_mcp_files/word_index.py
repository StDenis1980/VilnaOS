# SPDX-License-Identifier: Apache-2.0
"""Local word search over the folders the person chose (first step of #781).

The index is a SQLite FTS5 table kept in a private folder of the person
(0700, files 0600). Only folders inside the roots of the files server are
indexed: the boundary is checked with that server's own
`content_search.resolve_folder`, and the walk never follows a symbolic
link. Hidden files and folders, and files that look like keys or secrets,
are not indexed; neither are binary, non-text or huge files.

Everything is off unless `VILNA_FILES_WORD_INDEX=1` is set. One call,
`delete_all`, removes the whole index folder.

Limits, said plainly: the FTS5 `unicode61` tokenizer splits text into
words, ignores case and Latin accents, but does not know Ukrainian (or any)
morphology: "документ" does not find "документи". Only a prefix query
("документ"*) finds inflected forms, and it may also find other words with
the same beginning.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import stat
import sys
from collections.abc import Sequence
from pathlib import Path

from vilna_mcp_files import content_search
from vilna_mcp_files.files import SNAPSHOTS, FilesError

ENABLE_ENV = "VILNA_FILES_WORD_INDEX"
INDEX_DIR_ENV = "VILNA_FILES_WORD_INDEX_DIR"
INDEX_NAME = "word-index.sqlite3"
MARKER_NAME = ".vilna-word-index"
MARKER_TEXT = "vilna word index\n"
SCHEMA_VERSION = "1"

MAX_QUERY_CHARS = content_search.MAX_QUERY_CHARS
MAX_QUERY_WORDS = 20
MAX_RESULTS = 50
DEFAULT_RESULTS = 10
MAX_FILES = 20_000
MAX_FILE_BYTES = content_search.MAX_FILE_BYTES
MAX_TOTAL_BYTES = 200 * 1024 * 1024
MAX_FOLDERS = 20

TEXT_SUFFIXES = content_search.TEXT_SUFFIXES | frozenset(
    {".rst", ".log", ".markdown", ".text", ".org"}
)

# Names that look like keys, passwords or credentials, whatever the suffix.
_SECRET_WORDS = re.compile(
    r"(^|[._-])(secret|secrets|password|passwords|passwd|credential|credentials|"
    r"token|tokens|apikey|api_key|private[_-]?key|keystore|wallet|seed)([._-]|$)",
    re.IGNORECASE,
)
_SECRET_SUFFIXES = frozenset(
    {".pem", ".key", ".p12", ".pfx", ".jks", ".keystore", ".kdbx", ".gpg", ".asc", ".ppk"}
)
_SECRET_PREFIXES = ("id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", ".env", "keys.env")

_WORD = re.compile(r"[^\W_]+", re.UNICODE)


class WordIndexError(Exception):
    """A request the index will not or cannot carry out."""


class WordIndexDisabled(WordIndexError):
    """The feature is off (no flag) or SQLite has no FTS5."""


def enabled(environ: dict[str, str] | None = None) -> bool:
    env = os.environ if environ is None else environ
    return env.get(ENABLE_ENV) == "1"


def fts5_available() -> bool:
    try:
        con = sqlite3.connect(":memory:")
        try:
            con.execute("CREATE VIRTUAL TABLE t USING fts5(x)")
        finally:
            con.close()
    except sqlite3.Error:
        return False
    return True


def default_index_dir() -> Path:
    given = os.environ.get(INDEX_DIR_ENV)
    if given:
        return Path(given)
    state = os.environ.get("XDG_STATE_HOME")
    base = Path(state) if state and os.path.isabs(state) else Path.home() / ".local" / "state"
    return base / "vilna" / "word-index"


def looks_secret(name: str) -> bool:
    """A file or folder name that looks like a key, a password or a secret."""
    low = name.casefold()
    if low.startswith(_SECRET_PREFIXES) or low == "env":
        return True
    if Path(low).suffix in _SECRET_SUFFIXES:
        return True
    return _SECRET_WORDS.search(low) is not None


def _hidden_or_secret(name: str) -> bool:
    return name.startswith(".") or looks_secret(name)


# -- the index folder ------------------------------------------------------


def _check_index_dir(index_dir: Path, roots: Sequence[Path]) -> Path:
    if not index_dir.is_absolute():
        raise WordIndexError("the index folder must be an absolute path")
    if index_dir.is_symlink():
        raise WordIndexError("the index folder must not be a symbolic link")
    real = Path(os.path.realpath(index_dir))
    for root in roots:
        r = Path(os.path.realpath(root))
        if real == r or real.is_relative_to(r):
            raise WordIndexError("the index folder must be outside the allowed folders")
    return index_dir


def _prepare_index_dir(index_dir: Path) -> None:
    if not index_dir.exists():
        index_dir.mkdir(mode=0o700, parents=True)
        (index_dir / MARKER_NAME).touch(mode=0o600)
        (index_dir / MARKER_NAME).write_text(MARKER_TEXT, encoding="utf-8")
    st = os.lstat(index_dir)
    if not stat.S_ISDIR(st.st_mode):
        raise WordIndexError("the index folder is not a folder")
    if st.st_uid != os.getuid():
        raise WordIndexError("the index folder belongs to another user")
    marker = index_dir / MARKER_NAME
    if marker.is_symlink() or not marker.is_file():
        raise WordIndexError("the folder is not a word index folder")
    if marker.read_text(encoding="utf-8", errors="replace") != MARKER_TEXT:
        raise WordIndexError("the folder is not a word index folder")
    os.chmod(index_dir, 0o700)


def _is_index_dir(index_dir: Path) -> bool:
    marker = index_dir / MARKER_NAME
    try:
        return (
            not index_dir.is_symlink()
            and index_dir.is_dir()
            and not marker.is_symlink()
            and marker.read_text(encoding="utf-8") == MARKER_TEXT
        )
    except OSError:
        return False


def _connect(index_dir: Path, *, create: bool) -> sqlite3.Connection:
    db = index_dir / INDEX_NAME
    if db.is_symlink():
        raise WordIndexError("the index file must not be a symbolic link")
    if not create and not db.is_file():
        raise WordIndexError("there is no index yet")
    old = os.umask(0o077)
    try:
        con = sqlite3.connect(db)
    finally:
        os.umask(old)
    try:
        os.chmod(db, 0o600)
        con.execute("PRAGMA secure_delete = ON")
        con.execute("PRAGMA journal_mode = DELETE")
        if create:
            con.executescript(
                """
                CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS files (
                    id INTEGER PRIMARY KEY,
                    path TEXT NOT NULL UNIQUE,
                    folder TEXT NOT NULL,
                    size INTEGER NOT NULL,
                    mtime_ns INTEGER NOT NULL
                );
                CREATE VIRTUAL TABLE IF NOT EXISTS words USING fts5(
                    name, body, tokenize = 'unicode61 remove_diacritics 2'
                );
                """
            )
            con.execute("INSERT OR IGNORE INTO meta VALUES ('schema', ?)", (SCHEMA_VERSION,))
            con.commit()
    except sqlite3.Error:
        con.close()
        raise
    _fix_modes(index_dir)
    return con


def _fix_modes(index_dir: Path) -> None:
    for name in (INDEX_NAME, INDEX_NAME + "-journal", INDEX_NAME + "-wal", INDEX_NAME + "-shm"):
        p = index_dir / name
        try:
            if p.is_file() and not p.is_symlink():
                os.chmod(p, 0o600)
        except OSError:
            pass


# -- choosing folders ------------------------------------------------------


def _roots(roots: Sequence[Path | str]) -> tuple[Path, ...]:
    real = tuple(Path(os.path.realpath(r)) for r in roots)
    if not real:
        raise WordIndexError("at least one allowed folder (root) is required")
    return real


def check_folder(folder: str, roots: Sequence[Path], backup_dir: Path | None = None) -> Path:
    """The real folder to index, or an error if it is not allowed.

    A folder that is itself a symbolic link is refused, even when it points
    inside the allowed folders. The rest of the boundary (absolute path,
    inside the roots, not a snapshot, not the undo copies) is the files
    server's own check.
    """
    if isinstance(folder, str) and folder and "\x00" not in folder:
        try:
            if os.path.isabs(folder) and Path(folder).is_symlink():
                raise WordIndexError(f"{folder} is a symbolic link")
        except (OSError, ValueError):
            pass
    try:
        real = content_search.resolve_folder(folder, roots, backup_dir=backup_dir)
    except FilesError as exc:
        raise WordIndexError(str(exc)) from None
    # Only the part below the allowed root counts: a parent above it (say a
    # home folder) is not the person's choice here.
    for root in roots:
        root = Path(os.path.realpath(root))
        if real == root or real.is_relative_to(root):
            below = real.relative_to(root).parts
            if (
                _hidden_or_secret(real.name)
                and real != root
                or any(_hidden_or_secret(part) for part in below)
            ):
                raise WordIndexError(f"{folder} is a hidden or secret-looking folder")
            break
    return real


# -- walking ---------------------------------------------------------------


def _walk(folder: Path, roots: Sequence[Path], backup: Path | None):
    """Yield (kind, path): kind is 'file', 'skip' or 'unreadable'."""
    stack = [folder]
    seen: set[tuple[int, int]] = set()
    while stack:
        current = stack.pop()
        try:
            fd = os.open(current, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        except OSError:
            yield ("unreadable", current)
            continue
        try:
            real = content_search._fd_path(fd)
            if not content_search._inside(real, roots) or SNAPSHOTS in real.parts:
                continue
            if backup is not None and (real == backup or real.is_relative_to(backup)):
                continue
            st = os.fstat(fd)
            key = (st.st_dev, st.st_ino)
            if key in seen:
                continue
            seen.add(key)
            try:
                names = sorted(os.listdir(fd))
            except OSError:
                yield ("unreadable", real)
                continue
            for name in names:
                try:
                    mode = os.lstat(name, dir_fd=fd).st_mode
                except OSError:
                    continue
                child = real / name
                if stat.S_ISLNK(mode):
                    yield ("skip", child)
                elif stat.S_ISDIR(mode):
                    if _hidden_or_secret(name) or name == SNAPSHOTS:
                        yield ("skip", child)
                    else:
                        stack.append(child)
                elif stat.S_ISREG(mode):
                    if _hidden_or_secret(name):
                        yield ("skip", child)
                    else:
                        yield ("file", child)
                else:
                    yield ("skip", child)
        finally:
            os.close(fd)


def _read_text(path: Path, roots: Sequence[Path]) -> tuple[str | None, str]:
    """(text, reason). text is None when the file is skipped; reason says why."""
    if path.suffix.casefold() not in TEXT_SUFFIXES:
        return None, "not a text file"
    try:
        data = content_search._read_regular(path, roots, MAX_FILE_BYTES)
    except content_search._Skip:
        return None, "too large"
    except (FilesError, OSError):
        return None, "unreadable"
    if data is None:
        return None, "unreadable"
    if b"\x00" in data:
        return None, "binary"
    try:
        return data.decode("utf-8"), "ok"
    except UnicodeDecodeError:
        return None, "binary"


# -- public operations -----------------------------------------------------


def _require_enabled() -> None:
    if not enabled():
        raise WordIndexDisabled(f"word search is off; set {ENABLE_ENV}=1 to turn it on")
    if not fts5_available():
        raise WordIndexDisabled("this Python's SQLite was built without FTS5; no index is made")


def build(
    folders: Sequence[str],
    *,
    roots: Sequence[Path | str],
    index_dir: Path | None = None,
    backup_dir: Path | None = None,
) -> dict:
    """Index `folders` (inside `roots`), updating changed and removing gone files."""
    _require_enabled()
    real_roots = _roots(roots)
    if not folders or len(folders) > MAX_FOLDERS:
        raise WordIndexError(f"choose between 1 and {MAX_FOLDERS} folders")
    real_backup = Path(os.path.realpath(backup_dir)) if backup_dir is not None else None
    chosen = [check_folder(f, real_roots, backup_dir=backup_dir) for f in folders]
    index_dir = _check_index_dir(Path(index_dir or default_index_dir()), real_roots)
    _prepare_index_dir(index_dir)
    con = _connect(index_dir, create=True)
    counts = {"indexed": 0, "updated": 0, "unchanged": 0, "removed": 0, "skipped": 0}
    try:
        known = {
            row[1]: (row[0], row[2], row[3])
            for row in con.execute("SELECT id, path, size, mtime_ns FROM files")
        }
        present: set[str] = set()
        total = 0
        files_seen = 0
        truncated = False
        for folder in chosen:
            for kind, path in _walk(folder, real_roots, real_backup):
                if kind != "file":
                    counts["skipped"] += 1
                    continue
                files_seen += 1
                if files_seen > MAX_FILES or total > MAX_TOTAL_BYTES:
                    truncated = True
                    break
                try:
                    st = os.lstat(path)
                except OSError:
                    counts["skipped"] += 1
                    continue
                key = str(path)
                if key in present:
                    continue
                text, _why = _read_text(path, real_roots)
                if text is None:
                    counts["skipped"] += 1
                    continue
                present.add(key)
                total += st.st_size
                old = known.get(key)
                if old is not None and old[1] == st.st_size and old[2] == st.st_mtime_ns:
                    counts["unchanged"] += 1
                    continue
                if old is not None:
                    con.execute("DELETE FROM words WHERE rowid = ?", (old[0],))
                    con.execute(
                        "UPDATE files SET size = ?, mtime_ns = ?, folder = ? WHERE id = ?",
                        (st.st_size, st.st_mtime_ns, str(folder), old[0]),
                    )
                    rowid = old[0]
                    counts["updated"] += 1
                else:
                    cur = con.execute(
                        "INSERT INTO files (path, folder, size, mtime_ns) VALUES (?, ?, ?, ?)",
                        (key, str(folder), st.st_size, st.st_mtime_ns),
                    )
                    rowid = cur.lastrowid
                    counts["indexed"] += 1
                con.execute(
                    "INSERT INTO words (rowid, name, body) VALUES (?, ?, ?)",
                    (rowid, path.stem, text),
                )
            if truncated:
                break
        # Files that were indexed before but are gone, unreadable or no longer
        # chosen are removed, unless the walk stopped at a limit.
        chosen_set = {str(f) for f in chosen}
        if not truncated:
            for key, (rowid, _s, _m) in known.items():
                if key not in present:
                    con.execute("DELETE FROM words WHERE rowid = ?", (rowid,))
                    con.execute("DELETE FROM files WHERE id = ?", (rowid,))
                    counts["removed"] += 1
        else:
            for key, (rowid, _s, _m) in known.items():
                if key not in present and not os.path.lexists(key):
                    con.execute("DELETE FROM words WHERE rowid = ?", (rowid,))
                    con.execute("DELETE FROM files WHERE id = ?", (rowid,))
                    counts["removed"] += 1
        con.execute(
            "INSERT OR REPLACE INTO meta VALUES ('folders', ?)",
            (json.dumps(sorted(chosen_set), ensure_ascii=False),),
        )
        con.execute(
            "INSERT OR REPLACE INTO meta VALUES ('roots', ?)",
            (json.dumps([str(r) for r in real_roots], ensure_ascii=False),),
        )
        con.commit()
    finally:
        con.close()
        _fix_modes(index_dir)
    counts["truncated"] = truncated
    return counts


def query_words(query: str) -> list[str]:
    """Words of the query; FTS5 syntax in it is never passed on."""
    if not isinstance(query, str) or "\x00" in query:
        raise WordIndexError("query must be a string")
    if len(query) > MAX_QUERY_CHARS:
        raise WordIndexError(f"query must be at most {MAX_QUERY_CHARS} characters")
    words = _WORD.findall(query)
    if not words:
        raise WordIndexError("query must contain a word")
    if len(words) > MAX_QUERY_WORDS:
        raise WordIndexError(f"query must have at most {MAX_QUERY_WORDS} words")
    return words


def search(
    query: str,
    *,
    index_dir: Path | None = None,
    limit: int = DEFAULT_RESULTS,
    prefix: bool = False,
) -> list[dict]:
    """Files that contain every word of `query`, best first."""
    _require_enabled()
    words = query_words(query)
    limit = max(1, min(int(limit), MAX_RESULTS))
    parts = []
    for w in words:
        quoted = '"' + w.replace('"', '""') + '"'
        parts.append(quoted + "*" if prefix else quoted)
    match = " AND ".join(parts)
    index_dir = Path(index_dir or default_index_dir())
    if index_dir.is_symlink() or not _is_index_dir(index_dir):
        raise WordIndexError("there is no index yet")
    con = _connect(index_dir, create=False)
    try:
        rows = con.execute(
            "SELECT f.path, snippet(words, 1, '[', ']', '…', 12) FROM words "
            "JOIN files f ON f.id = words.rowid WHERE words MATCH ? "
            "ORDER BY bm25(words), f.path LIMIT ?",
            (match, limit),
        ).fetchall()
    except sqlite3.Error as exc:
        raise WordIndexError(f"the index cannot be searched: {exc}") from None
    finally:
        con.close()
    return [{"path": p, "excerpt": s} for p, s in rows]


def delete_all(*, index_dir: Path | None = None) -> dict:
    """Remove the whole index folder. Works even when the feature is off."""
    index_dir = Path(index_dir or default_index_dir())
    if index_dir.is_symlink():
        raise WordIndexError("the index folder must not be a symbolic link")
    if not index_dir.exists():
        return {"deleted": False, "left": []}
    if not _is_index_dir(index_dir):
        raise WordIndexError("the folder is not a word index folder; nothing was deleted")
    if os.lstat(index_dir).st_uid != os.getuid():
        raise WordIndexError("the index folder belongs to another user")
    removed = 0
    for entry in list(os.scandir(index_dir)):
        if entry.is_dir(follow_symlinks=False):
            raise WordIndexError("unexpected folder inside the index folder; nothing more deleted")
        os.unlink(entry.path)
        removed += 1
    os.rmdir(index_dir)
    left = [e.name for e in os.scandir(index_dir)] if index_dir.exists() else []
    return {"deleted": True, "removed": removed, "left": left}


def status(*, index_dir: Path | None = None) -> dict:
    index_dir = Path(index_dir or default_index_dir())
    out = {"enabled": enabled(), "fts5": fts5_available(), "index": False, "files": 0}
    if _is_index_dir(index_dir) and (index_dir / INDEX_NAME).is_file():
        con = _connect(index_dir, create=False)
        try:
            out["files"] = con.execute("SELECT count(*) FROM files").fetchone()[0]
        finally:
            con.close()
        out["index"] = True
    return out


# -- command line ----------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m vilna_mcp_files.word_index",
        description="Local word search in chosen folders (off unless VILNA_FILES_WORD_INDEX=1).",
    )
    parser.add_argument("--index-dir", type=Path, default=None)
    sub = parser.add_subparsers(dest="command", required=True)
    b = sub.add_parser("index", help="build or refresh the index")
    b.add_argument("--root", action="append", default=[], help="allowed folder (repeatable)")
    b.add_argument("--folder", action="append", default=[], help="chosen folder (repeatable)")
    b.add_argument("--backup-dir", type=Path, default=None)
    s = sub.add_parser("search", help="search the index")
    s.add_argument("query")
    s.add_argument("--limit", type=int, default=DEFAULT_RESULTS)
    s.add_argument("--prefix", action="store_true", help="match the beginning of words")
    sub.add_parser("delete-all", help="delete the whole index")
    sub.add_parser("status", help="say whether the feature and the index exist")
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0
    try:
        if args.command == "index":
            result = build(
                args.folder,
                roots=args.root,
                index_dir=args.index_dir,
                backup_dir=args.backup_dir,
            )
        elif args.command == "search":
            result = {
                "results": search(
                    args.query, index_dir=args.index_dir, limit=args.limit, prefix=args.prefix
                )
            }
        elif args.command == "delete-all":
            result = delete_all(index_dir=args.index_dir)
        else:
            result = status(index_dir=args.index_dir)
    except WordIndexDisabled as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    except (WordIndexError, OSError, sqlite3.Error) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
