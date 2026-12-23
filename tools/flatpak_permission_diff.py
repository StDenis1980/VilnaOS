#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Compare Flatpak permissions between two revisions and explain expansions in plain words (D232).

Compares two directories of Flatpak manifests (or two single manifest files) completely offline:
no network, no ``flatpak`` binary, no root, and nothing is written. Reuses the manifest, metadata,
overrides, and finish-args parser and multilingual plain-language labels from
``tools/privacy_labels.py``.

Supported inputs in each revision directory:
* flatpak-builder manifests (``.yml``, ``.yaml``, ``.json``),
* Flatpak metadata or override keyfiles (``metadata``, ``.metadata``, ``.overrides``),
* plain finish-args lists (``.args``).

Exit codes:
* 0 — no unapproved permission expansions (no changes, only tightenings, or all expansions are
  covered by valid entries in ``--exceptions``);
* 1 — at least one permission was added or escalated without a valid entry in ``--exceptions``;
* 2 — wrong call, tool switched off, or unreadable/invalid/hostile input (symlinks, FIFOs,
  oversized files, malformed manifests or exceptions file).

Switched off by default: set ``VILNA_FLATPAK_PERM_DIFF=1`` or pass ``--enable``. ``--help``
works always.

Run:
    VILNA_FLATPAK_PERM_DIFF=1 python3 tools/flatpak_permission_diff.py BEFORE AFTER
    python3 tools/flatpak_permission_diff.py BEFORE AFTER --enable --exceptions allow.toml
    python3 tools/flatpak_permission_diff.py BEFORE AFTER --enable --lang uk --json
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import stat
import sys
import tomllib
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# Allow running both as 'python3 tools/flatpak_permission_diff.py' and imported as a module.
_TOOLS_DIR = str(Path(__file__).resolve().parent)
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)

import privacy_labels as pl  # noqa: E402

__all__ = [
    "ENV_FLAG",
    "MAX_DEPTH",
    "MAX_EXCEPTIONS",
    "MAX_FILE_BYTES",
    "MAX_FILES",
    "MAX_TOTAL_BYTES",
    "AppDiff",
    "DiffInputError",
    "DiffReport",
    "ExceptionEntry",
    "ManifestSnapshot",
    "PermissionChange",
    "compare_revisions",
    "diff_permissions",
    "load_exceptions",
    "load_revision",
    "main",
    "render_json",
    "render_markdown",
]

ENV_FLAG = "VILNA_FLATPAK_PERM_DIFF"
LANGS = ("en", "uk", "es")

MAX_FILE_BYTES = pl.MAX_BYTES  # 1 MiB per file
MAX_TOTAL_BYTES = 16 * 1024 * 1024  # 16 MiB per revision
MAX_FILES = 500
MAX_DEPTH = 16
MAX_EXCEPTIONS = 2000
MAX_DISPLAY = 200

MANIFEST_EXTENSIONS = frozenset({".yml", ".yaml", ".json", ".metadata", ".overrides", ".args"})
MANIFEST_BASENAMES = frozenset({"metadata"})

_FS_MODE_RANK: dict[str, int] = {"ro": 1, "create": 2, "rw": 3}
_BUS_POLICY_RANK: dict[str, int] = {"none": 0, "see": 1, "talk": 2, "own": 3}
_SENSITIVE_ENV = frozenset(
    {
        "LD_PRELOAD",
        "LD_LIBRARY_PATH",
        "LD_AUDIT",
        "PYTHONPATH",
        "PYTHONSTARTUP",
        "NODE_OPTIONS",
        "PERL5OPT",
        "RUBYOPT",
        "BASH_ENV",
        "ENV",
    }
)

_YAML_ID_RE = re.compile(r"^(?:id|app-id)\s*:\s*(.+?)\s*$")
_META_GROUP_RE = re.compile(r"^\[([^\]]+)\]\s*$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_RISK_WORDS: dict[str, tuple[str, str, str, str]] = {
    "en": ("OK", "Note", "Caution", "Warning"),
    "uk": ("Норма", "Примітка", "Обережно", "Увага"),
    "es": ("Bien", "Nota", "Atención", "Aviso"),
}

_CHANGE_WORDS: dict[str, dict[str, str]] = {
    "en": {
        "added": "Added",
        "escalated": "Escalated",
        "changed": "Changed",
        "narrowed": "Narrowed",
        "removed": "Removed",
    },
    "uk": {
        "added": "Додано",
        "escalated": "Розширено",
        "changed": "Змінено",
        "narrowed": "Звужено",
        "removed": "Прибрано",
    },
    "es": {
        "added": "Añadido",
        "escalated": "Ampliado",
        "changed": "Cambiado",
        "narrowed": "Reducido",
        "removed": "Eliminado",
    },
}


class DiffInputError(Exception):
    """Unreadable, invalid, or hostile input."""


@dataclass(frozen=True)
class ExceptionEntry:
    """One approved permission expansion from an exceptions TOML file."""

    app: str
    permission: str
    reason: str
    ticket: str = ""
    expires: datetime.date | None = None

    def is_expired(self, today: datetime.date) -> bool:
        return self.expires is not None and self.expires < today


@dataclass(frozen=True)
class ManifestSnapshot:
    """Parsed permissions of one manifest in a revision."""

    app_id: str
    rel_path: str
    kind: str
    permissions: pl.Permissions


@dataclass(frozen=True)
class PermissionChange:
    """A single permission difference between before and after."""

    kind: str  # "added", "escalated", "changed", "narrowed", "removed"
    category: str
    permission: str
    before: str
    after: str
    is_expansion: bool
    risk_level: int  # 0..3
    label_id: str
    plain_text: str
    approved: bool = False
    exception_reason: str = ""
    exception_expired: str = ""


@dataclass
class AppDiff:
    """Permission diff for a single app across two revisions."""

    app_id: str
    status: str  # "added", "removed", "changed", "unchanged"
    before_path: str = ""
    after_path: str = ""
    changes: list[PermissionChange] = field(default_factory=list)
    new_labels: list[tuple[int, str, str]] = field(default_factory=list)
    removed_labels: list[tuple[int, str, str]] = field(default_factory=list)

    @property
    def expansions(self) -> list[PermissionChange]:
        return [c for c in self.changes if c.is_expansion]

    @property
    def unapproved_expansions(self) -> list[PermissionChange]:
        return [c for c in self.changes if c.is_expansion and not c.approved]

    @property
    def approved_expansions(self) -> list[PermissionChange]:
        return [c for c in self.changes if c.is_expansion and c.approved]

    @property
    def tightenings(self) -> list[PermissionChange]:
        return [c for c in self.changes if not c.is_expansion]


@dataclass
class DiffReport:
    """Full comparison between two revisions."""

    before_source: str
    after_source: str
    lang: str
    today: datetime.date
    apps: list[AppDiff] = field(default_factory=list)

    @property
    def total_expansions(self) -> int:
        return sum(len(a.expansions) for a in self.apps)

    @property
    def unapproved_count(self) -> int:
        return sum(len(a.unapproved_expansions) for a in self.apps)

    @property
    def approved_count(self) -> int:
        return sum(len(a.approved_expansions) for a in self.apps)

    @property
    def tightening_count(self) -> int:
        return sum(len(a.tightenings) for a in self.apps)


# --- sanitization ---------------------------------------------------------------------------


def sanitize_text(text: str, limit: int = MAX_DISPLAY) -> str:
    """Strip control, BiDi, and format characters for safe terminal/JSON display."""
    out: list[str] = []
    for ch in text:
        cat = unicodedata.category(ch)
        if ch in ("\n", "\r", "\t"):
            out.append(" ")
        elif cat in ("Cc", "Cf", "Cs", "Co", "Zl", "Zp"):
            continue
        else:
            out.append(ch)
        if len(out) >= limit:
            out.append("...")
            break
    return "".join(out).strip()


def sanitize_md(text: str, limit: int = MAX_DISPLAY) -> str:
    """Sanitize untrusted text for safe inclusion inside Markdown tables and headings."""
    clean = sanitize_text(text, limit=limit)
    return clean.replace("\\", "\\\\").replace("|", "\\|").replace("`", "'")


# --- safe file and directory reading --------------------------------------------------------


def _open_regular_fd(path: str) -> int:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        raise DiffInputError(f"path does not exist: {sanitize_text(path)}") from None
    except PermissionError:
        raise DiffInputError(f"permission denied: {sanitize_text(path)}") from None
    except OSError as exc:
        raise DiffInputError(
            f"cannot open regular file {sanitize_text(path)}: {type(exc).__name__}"
        ) from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise DiffInputError(f"not a regular file: {sanitize_text(path)}")
    except BaseException:
        os.close(fd)
        raise
    return fd


def _read_regular_bytes(path: str, limit: int = MAX_FILE_BYTES) -> bytes:
    fd = _open_regular_fd(path)
    try:
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise DiffInputError(f"file exceeds {limit} bytes: {sanitize_text(path)}")
            chunks.append(chunk)
        return b"".join(chunks)
    except OSError as exc:
        raise DiffInputError(f"error reading {sanitize_text(path)}: {type(exc).__name__}") from None
    finally:
        os.close(fd)


def _decode_utf8_strict(data: bytes, source: str) -> str:
    if len(data) > MAX_FILE_BYTES:
        raise DiffInputError(f"file exceeds {MAX_FILE_BYTES} bytes: {sanitize_text(source)}")
    if b"\x00" in data:
        raise DiffInputError(f"file contains NUL byte: {sanitize_text(source)}")
    if data.startswith(b"\xef\xbb\xbf"):
        raise DiffInputError(f"file starts with UTF-8 BOM: {sanitize_text(source)}")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise DiffInputError(f"file is not valid UTF-8: {sanitize_text(source)}") from None


def _is_manifest_filename(name: str) -> bool:
    low = name.lower()
    if low in MANIFEST_BASENAMES:
        return True
    _, ext = os.path.splitext(low)
    return ext in MANIFEST_EXTENSIONS


def _open_dir_checked(path: str) -> int:
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        raise DiffInputError(f"directory does not exist: {sanitize_text(path)}") from None
    except NotADirectoryError:
        raise DiffInputError(f"not a directory: {sanitize_text(path)}") from None
    except PermissionError:
        raise DiffInputError(f"permission denied: {sanitize_text(path)}") from None
    except OSError as exc:
        raise DiffInputError(
            f"cannot open directory {sanitize_text(path)}: {type(exc).__name__}"
        ) from None
    return fd


def _extract_app_id(text: str, kind: str) -> str | None:
    """Extract Flatpak application ID from a manifest or metadata file if present."""
    if kind == "manifest-json":
        try:
            doc = json.loads(text)
        except ValueError:
            return None
        if isinstance(doc, dict):
            for key in ("id", "app-id"):
                val = doc.get(key)
                if isinstance(val, str) and val.strip():
                    return sanitize_text(val.strip(), limit=160)
        return None

    if kind == "manifest":
        for line in text.split("\n"):
            if not line or line[0] in (" ", "\t", "#"):
                continue
            m = _YAML_ID_RE.match(line)
            if m:
                raw = m.group(1).strip()
                if "#" in raw and not raw.startswith(("'", '"')):
                    raw = raw.split("#", 1)[0].strip()
                if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ("'", '"'):
                    raw = raw[1:-1].strip()
                if raw:
                    return sanitize_text(raw, limit=160)
        return None

    if kind == "metadata":
        in_app = False
        for raw_line in text.split("\n"):
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            gm = _META_GROUP_RE.match(line)
            if gm:
                in_app = gm.group(1).strip() == "Application"
                continue
            if in_app and "=" in line:
                k, _, v = line.partition("=")
                if k.strip() == "name" and v.strip():
                    return sanitize_text(v.strip(), limit=160)
        return None

    return None


def _parse_single_manifest(path: str, rel_path: str) -> tuple[ManifestSnapshot, int]:
    data = _read_regular_bytes(path, limit=MAX_FILE_BYTES)
    try:
        text = pl.decode(data)
        perms, kind = pl.parse_text(text)
    except pl.InputError as exc:
        raise DiffInputError(f"{sanitize_text(rel_path)}: {exc}") from None
    app_id = _extract_app_id(text, kind) or sanitize_text(rel_path, limit=160)
    return ManifestSnapshot(app_id=app_id, rel_path=rel_path, kind=kind, permissions=perms), len(
        data
    )


def _walk_manifest_dir(root: str) -> dict[str, ManifestSnapshot]:
    root_fd = _open_dir_checked(root)
    os.close(root_fd)

    snapshots: dict[str, ManifestSnapshot] = {}
    file_count = 0
    total_bytes = 0

    def _visit(current_abs: str, rel_prefix: str, depth: int) -> None:
        nonlocal file_count, total_bytes
        if depth > MAX_DEPTH:
            raise DiffInputError(
                f"directory nesting exceeds depth {MAX_DEPTH}: {sanitize_text(rel_prefix)}"
            )
        try:
            with os.scandir(current_abs) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError as exc:
            raise DiffInputError(
                f"cannot scan directory {sanitize_text(rel_prefix or current_abs)}: "
                f"{type(exc).__name__}"
            ) from None

        for entry in entries:
            name = entry.name
            if name.startswith("."):
                continue
            rel = f"{rel_prefix}/{name}" if rel_prefix else name
            if entry.is_symlink():
                raise DiffInputError(f"symbolic link is not allowed: {sanitize_text(rel)}")
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError as exc:
                raise DiffInputError(
                    f"cannot stat {sanitize_text(rel)}: {type(exc).__name__}"
                ) from None

            if stat.S_ISDIR(st.st_mode):
                _visit(entry.path, rel, depth + 1)
                continue

            if not _is_manifest_filename(name):
                continue

            if not stat.S_ISREG(st.st_mode):
                raise DiffInputError(f"not a regular file: {sanitize_text(rel)}")

            file_count += 1
            if file_count > MAX_FILES:
                raise DiffInputError(f"more than {MAX_FILES} manifest files in revision")

            snap, nbytes = _parse_single_manifest(entry.path, rel)
            total_bytes += nbytes
            if total_bytes > MAX_TOTAL_BYTES:
                raise DiffInputError(f"revision exceeds {MAX_TOTAL_BYTES} bytes total")

            if snap.app_id in snapshots:
                raise DiffInputError(
                    f"duplicate app ID {sanitize_text(snap.app_id)} in revision "
                    f"({sanitize_text(snapshots[snap.app_id].rel_path)} and {sanitize_text(rel)})"
                )
            snapshots[snap.app_id] = snap

    _visit(root, "", 0)
    return snapshots


def load_revision(path: str) -> tuple[dict[str, ManifestSnapshot], bool]:
    """Load a revision from a directory or a single manifest file.

    Returns ``(snapshots_by_app_id, is_directory)``.
    """
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        raise DiffInputError(f"path does not exist: {sanitize_text(path)}") from None
    except PermissionError:
        raise DiffInputError(f"permission denied: {sanitize_text(path)}") from None
    except OSError as exc:
        raise DiffInputError(
            f"cannot inspect {sanitize_text(path)}: {type(exc).__name__}"
        ) from None

    if stat.S_ISLNK(st.st_mode):
        raise DiffInputError(f"symbolic link is not allowed: {sanitize_text(path)}")
    if stat.S_ISDIR(st.st_mode):
        return _walk_manifest_dir(path), True
    if stat.S_ISREG(st.st_mode):
        rel = os.path.basename(path) or path
        snap, _ = _parse_single_manifest(path, rel)
        return {snap.app_id: snap}, False
    raise DiffInputError(f"not a regular file or directory: {sanitize_text(path)}")


# --- exceptions file ------------------------------------------------------------------------


def canonicalize_permission(raw: str) -> str:
    """Normalize a Flatpak permission string for consistent exception matching."""
    text = raw.strip()
    if not text:
        raise DiffInputError("exception permission must not be empty")
    if not all(0x20 < ord(ch) < 0x7F for ch in text):
        raise DiffInputError(
            f"exception permission contains non-ASCII or control characters: {sanitize_text(text)}"
        )
    if text.startswith(("unexplained:", "look-closer:")):
        return text
    if not text.startswith("--") or "=" not in text:
        raise DiffInputError(f"invalid permission syntax in exceptions: {sanitize_text(text)}")
    opt, _, val = text[2:].partition("=")
    if opt == "filesystem":
        path, mode = _split_fs_mode(val)
        if not path:
            raise DiffInputError(f"invalid filesystem permission: {sanitize_text(text)}")
        return _fs_token(path, mode)
    if opt == "env":
        name = val.split("=", 1)[0]
        if not name:
            raise DiffInputError(f"invalid env permission: {sanitize_text(text)}")
        return f"--env={name}"
    return text


def _split_fs_mode(value: str) -> tuple[str, str]:
    path, mode = value, "rw"
    if ":" in value:
        head, _, tail = value.rpartition(":")
        if tail in _FS_MODE_RANK and head:
            path, mode = head, tail
    return path, mode


def _fs_token(path: str, mode: str) -> str:
    return f"--filesystem={path}" if mode == "rw" else f"--filesystem={path}:{mode}"


def load_exceptions(path: str) -> dict[tuple[str, str], ExceptionEntry]:
    """Load and strictly validate a TOML exceptions file."""
    data = _read_regular_bytes(path, limit=MAX_FILE_BYTES)
    text = _decode_utf8_strict(data, path)
    try:
        doc = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise DiffInputError(
            f"invalid TOML in exceptions file {sanitize_text(path)}: {sanitize_text(str(exc))}"
        ) from None

    allowed_top = frozenset({"version", "exception"})
    unknown_top = set(doc.keys()) - allowed_top
    if unknown_top:
        raise DiffInputError(
            f"unknown top-level key(s) in exceptions file: {', '.join(sorted(unknown_top))}"
        )

    version = doc.get("version")
    if type(version) is not int or version != 1:
        raise DiffInputError("exceptions file must declare integer version = 1")

    raw_entries = doc.get("exception", [])
    if not isinstance(raw_entries, list):
        raise DiffInputError("'exception' in exceptions file must be an array of tables")
    if len(raw_entries) > MAX_EXCEPTIONS:
        raise DiffInputError(f"more than {MAX_EXCEPTIONS} entries in exceptions file")

    allowed_entry = frozenset({"app", "permission", "reason", "ticket", "expires"})
    entries: dict[tuple[str, str], ExceptionEntry] = {}

    for idx, item in enumerate(raw_entries, 1):
        if not isinstance(item, dict):
            raise DiffInputError(f"exception #{idx} must be a table")
        unknown_keys = set(item.keys()) - allowed_entry
        if unknown_keys:
            raise DiffInputError(
                f"exception #{idx} has unknown key(s): {', '.join(sorted(unknown_keys))}"
            )
        app = item.get("app")
        perm_raw = item.get("permission")
        reason = item.get("reason")
        if not isinstance(app, str) or not app.strip():
            raise DiffInputError(f"exception #{idx}: 'app' must be a non-empty string")
        app_clean = app.strip()
        if "*" in app_clean or "?" in app_clean:
            raise DiffInputError(f"exception #{idx}: wildcards are not allowed in 'app'")
        if not isinstance(perm_raw, str) or not perm_raw.strip():
            raise DiffInputError(f"exception #{idx}: 'permission' must be a non-empty string")
        if not isinstance(reason, str) or not reason.strip():
            raise DiffInputError(f"exception #{idx}: 'reason' must be a non-empty string")

        perm = canonicalize_permission(perm_raw)
        ticket = item.get("ticket", "")
        if not isinstance(ticket, str):
            raise DiffInputError(f"exception #{idx}: 'ticket' must be a string")

        expires: datetime.date | None = None
        if "expires" in item:
            exp_raw = item["expires"]
            if isinstance(exp_raw, datetime.date) and not isinstance(exp_raw, datetime.datetime):
                expires = exp_raw
            elif isinstance(exp_raw, str) and _DATE_RE.fullmatch(exp_raw.strip()):
                try:
                    expires = datetime.date.fromisoformat(exp_raw.strip())
                except ValueError:
                    raise DiffInputError(
                        f"exception #{idx}: invalid 'expires' date {sanitize_text(exp_raw)}"
                    ) from None
            else:
                raise DiffInputError(f"exception #{idx}: 'expires' must be a YYYY-MM-DD date")

        key = (app_clean, perm)
        if key in entries:
            raise DiffInputError(
                f"duplicate exception for app={sanitize_text(app_clean)} "
                f"permission={sanitize_text(perm)}"
            )
        entries[key] = ExceptionEntry(
            app=app_clean,
            permission=perm,
            reason=sanitize_text(reason.strip(), limit=MAX_DISPLAY),
            ticket=sanitize_text(ticket.strip(), limit=80),
            expires=expires,
        )

    return entries


# --- plain-language explanation & risk classification ---------------------------------------


def _explain_permission(token: str, category: str, lang: str) -> tuple[int, str, str]:
    """Return ``(risk_level, label_id, plain_text)`` for one canonical permission token."""
    if category == "unexplained":
        lb = pl.Label("unexplained", pl.LABELS["unexplained"][0])
        text, _ = pl.label_text(lb, lang)
        return lb.level, lb.id, text
    if category == "look-closer":
        lb = pl.Label("look-closer", pl.LABELS["look-closer"][0])
        text, _ = pl.label_text(lb, lang)
        return lb.level, lb.id, text

    probe_token = f"{token}=1" if category == "env" and token.startswith("--env=") else token
    p = pl.parse_args_list([probe_token])
    rep = pl.labels_for(p)
    meaningful = [lb for lb in rep.labels if lb.id not in ("isolated", "no-network")]
    if meaningful:
        top = meaningful[0]
        text, _ = pl.label_text(top, lang)
        level = top.level
        label_id = top.id
    else:
        level = 1
        label_id = "unexplained"
        text = sanitize_text(token)

    if category == "env" and token.startswith("--env="):
        env_name = token[len("--env=") :]
        if env_name in _SENSITIVE_ENV:
            level = 3
            if lang == "uk":
                text = (
                    f"Змінює чутливу змінну середовища ({env_name}), "
                    "що може вплинути на запуск коду"
                )
            elif lang == "es":
                text = (
                    f"Cambia una variable de entorno sensible ({env_name}) "
                    "que puede alterar la ejecución"
                )
            else:
                text = (
                    f"Sets a sensitive environment variable ({env_name}) "
                    "that can alter code loading"
                )

    return level, label_id, text


# --- diff engine ----------------------------------------------------------------------------


def _make_change(
    *,
    kind: str,
    category: str,
    permission: str,
    before: str,
    after: str,
    is_expansion: bool,
    lang: str,
    app_id: str,
    exceptions: Mapping[tuple[str, str], ExceptionEntry],
    today: datetime.date,
) -> PermissionChange:
    level, label_id, plain_text = _explain_permission(permission, category, lang)
    approved = False
    exc_reason = ""
    exc_expired = ""

    if is_expansion:
        entry = exceptions.get((app_id, permission))
        if entry is not None:
            if entry.is_expired(today):
                exc_expired = entry.expires.isoformat() if entry.expires else ""
                exc_reason = entry.reason
            else:
                approved = True
                exc_reason = entry.reason
                if entry.ticket:
                    exc_reason = f"{exc_reason} ({entry.ticket})"

    return PermissionChange(
        kind=kind,
        category=category,
        permission=permission,
        before=before,
        after=after,
        is_expansion=is_expansion,
        risk_level=level,
        label_id=label_id,
        plain_text=plain_text,
        approved=approved,
        exception_reason=exc_reason,
        exception_expired=exc_expired,
    )


def diff_permissions(
    before: pl.Permissions,
    after: pl.Permissions,
    *,
    app_id: str,
    lang: str = "en",
    exceptions: Mapping[tuple[str, str], ExceptionEntry] | None = None,
    today: datetime.date | None = None,
) -> list[PermissionChange]:
    """Compute all permission changes between two ``Permissions`` states."""
    exc_map = exceptions or {}
    ref_day = today or datetime.date.today()
    changes: list[PermissionChange] = []

    def add_change(
        kind: str,
        category: str,
        permission: str,
        before_tok: str,
        after_tok: str,
        is_expansion: bool,
    ) -> None:
        changes.append(
            _make_change(
                kind=kind,
                category=category,
                permission=permission,
                before=before_tok,
                after=after_tok,
                is_expansion=is_expansion,
                lang=lang,
                app_id=app_id,
                exceptions=exc_map,
                today=ref_day,
            )
        )

    # 1. Set-based capabilities: shared, sockets, devices, features
    for category, prefix, b_set, a_set in (
        ("share", "--share=", before.shared, after.shared),
        ("socket", "--socket=", before.sockets, after.sockets),
        ("device", "--device=", before.devices, after.devices),
        ("allow", "--allow=", before.features, after.features),
    ):
        for item in sorted(a_set - b_set):
            tok = f"{prefix}{item}"
            add_change("added", category, tok, "", tok, True)
        for item in sorted(b_set - a_set):
            tok = f"{prefix}{item}"
            add_change("removed", category, tok, tok, "", False)

    # 2. Filesystems (path -> mode: ro < create < rw)
    all_fs = sorted(set(before.filesystems) | set(after.filesystems))
    for path in all_fs:
        b_mode = before.filesystems.get(path)
        a_mode = after.filesystems.get(path)
        if b_mode is None and a_mode is not None:
            tok = _fs_token(path, a_mode)
            add_change("added", "filesystem", tok, "", tok, True)
        elif b_mode is not None and a_mode is None:
            tok = _fs_token(path, b_mode)
            add_change("removed", "filesystem", tok, tok, "", False)
        elif b_mode is not None and a_mode is not None and b_mode != a_mode:
            b_tok = _fs_token(path, b_mode)
            a_tok = _fs_token(path, a_mode)
            b_rank = _FS_MODE_RANK.get(b_mode, 0)
            a_rank = _FS_MODE_RANK.get(a_mode, 0)
            if a_rank > b_rank:
                add_change("escalated", "filesystem", a_tok, b_tok, a_tok, True)
            else:
                add_change("narrowed", "filesystem", a_tok, b_tok, a_tok, False)

    # 3. Session & system D-Bus policies (none < see < talk < own)
    for category, prefix, b_bus, a_bus in (
        ("session-bus", "", before.session_bus, after.session_bus),
        ("system-bus", "system-", before.system_bus, after.system_bus),
    ):
        all_names = sorted(set(b_bus) | set(a_bus))
        for name in all_names:
            b_pol = b_bus.get(name, "none")
            a_pol = a_bus.get(name, "none")
            b_rank = _BUS_POLICY_RANK.get(b_pol, 0)
            a_rank = _BUS_POLICY_RANK.get(a_pol, 0)
            if b_rank == a_rank:
                continue

            def _bus_tok(pol: str, _prefix: str = prefix, _name: str = name) -> str:
                if pol == "own":
                    return f"--{_prefix}own-name={_name}"
                if pol == "talk":
                    return f"--{_prefix}talk-name={_name}"
                return ""

            b_tok = _bus_tok(b_pol)
            a_tok = _bus_tok(a_pol)
            if b_rank < 2 and a_rank >= 2:
                add_change("added", category, a_tok, b_tok, a_tok, True)
            elif b_rank >= 2 and a_rank < 2:
                add_change("removed", category, b_tok, b_tok, a_tok, False)
            elif a_rank > b_rank and a_rank >= 2:
                add_change("escalated", category, a_tok, b_tok, a_tok, True)
            elif a_rank < b_rank and b_rank >= 2:
                add_change("narrowed", category, a_tok or b_tok, b_tok, a_tok, False)

    # 4. Persistent paths
    b_persist = set(before.persist)
    a_persist = set(after.persist)
    for item in sorted(a_persist - b_persist):
        tok = f"--persist={item}"
        add_change("added", "persist", tok, "", tok, True)
    for item in sorted(b_persist - a_persist):
        tok = f"--persist={item}"
        add_change("removed", "persist", tok, tok, "", False)

    # 5. Environment variables
    all_env = sorted(set(before.env) | set(after.env))
    for name in all_env:
        b_val = before.env.get(name)
        a_val = after.env.get(name)
        tok = f"--env={name}"
        if b_val is None and a_val is not None:
            add_change("added", "env", tok, "", f"--env={name}={a_val}", True)
        elif b_val is not None and a_val is None:
            add_change("removed", "env", tok, f"--env={name}={b_val}", "", False)
        elif b_val != a_val:
            add_change(
                "changed",
                "env",
                tok,
                f"--env={name}={b_val}",
                f"--env={name}={a_val}",
                True,
            )

    # 6. Unexplained & look-closer items (fail-closed: never silently ignored)
    for category, prefix, b_items, a_items in (
        ("unexplained", "unexplained:", set(before.unexplained), set(after.unexplained)),
        ("look-closer", "look-closer:", set(before.look_closer), set(after.look_closer)),
    ):
        for item in sorted(a_items - b_items):
            tok = f"{prefix}{sanitize_text(item, limit=120)}"
            add_change("added", category, tok, "", tok, True)
        for item in sorted(b_items - a_items):
            tok = f"{prefix}{sanitize_text(item, limit=120)}"
            add_change("removed", category, tok, tok, "", False)

    changes.sort(
        key=lambda c: (
            0 if (c.is_expansion and not c.approved) else (1 if c.is_expansion else 2),
            -c.risk_level,
            c.permission,
        )
    )
    return changes


def _diff_labels(
    before: pl.Permissions, after: pl.Permissions, lang: str
) -> tuple[list[tuple[int, str, str]], list[tuple[int, str, str]]]:
    b_rep = pl.labels_for(before)
    a_rep = pl.labels_for(after)
    b_ids = {lb.id for lb in b_rep.labels if lb.id not in ("isolated", "no-network")}
    a_ids = {lb.id for lb in a_rep.labels if lb.id not in ("isolated", "no-network")}

    added: list[tuple[int, str, str]] = []
    for lb in a_rep.labels:
        if lb.id in a_ids - b_ids:
            text, _ = pl.label_text(lb, lang)
            added.append((lb.level, lb.id, text))

    removed: list[tuple[int, str, str]] = []
    for lb in b_rep.labels:
        if lb.id in b_ids - a_ids:
            text, _ = pl.label_text(lb, lang)
            removed.append((lb.level, lb.id, text))

    return added, removed


def compare_revisions(
    before_path: str,
    after_path: str,
    *,
    exceptions_path: str | None = None,
    lang: str = "en",
    today: datetime.date | None = None,
) -> DiffReport:
    """Compare two revision directories (or two single manifest files)."""
    if lang not in LANGS:
        raise DiffInputError(f"--lang must be one of: {', '.join(LANGS)}")

    ref_day = today or datetime.date.today()
    before_snaps, before_is_dir = load_revision(before_path)
    after_snaps, after_is_dir = load_revision(after_path)
    if before_is_dir != after_is_dir:
        raise DiffInputError("BEFORE and AFTER must both be directories or both be regular files")

    exceptions = load_exceptions(exceptions_path) if exceptions_path else {}

    # Align two single files even when their extracted app IDs differ (e.g. unnamed .args files).
    if not before_is_dir and len(before_snaps) == 1 and len(after_snaps) == 1:
        b_only = next(iter(before_snaps.values()))
        a_only = next(iter(after_snaps.values()))
        if b_only.app_id != a_only.app_id:
            before_snaps = {a_only.app_id: b_only}

    all_ids = sorted(set(before_snaps) | set(after_snaps))
    app_diffs: list[AppDiff] = []

    for app_id in all_ids:
        b_snap = before_snaps.get(app_id)
        a_snap = after_snaps.get(app_id)
        b_perms = b_snap.permissions if b_snap else pl.Permissions()
        a_perms = a_snap.permissions if a_snap else pl.Permissions()

        changes = diff_permissions(
            b_perms,
            a_perms,
            app_id=app_id,
            lang=lang,
            exceptions=exceptions,
            today=ref_day,
        )
        new_labels, removed_labels = _diff_labels(b_perms, a_perms, lang)

        if b_snap is None and a_snap is not None:
            status = "added"
        elif b_snap is not None and a_snap is None:
            status = "removed"
        elif changes:
            status = "changed"
        else:
            status = "unchanged"

        app_diffs.append(
            AppDiff(
                app_id=app_id,
                status=status,
                before_path=b_snap.rel_path if b_snap else "",
                after_path=a_snap.rel_path if a_snap else "",
                changes=changes,
                new_labels=new_labels,
                removed_labels=removed_labels,
            )
        )

    return DiffReport(
        before_source=sanitize_text(before_path),
        after_source=sanitize_text(after_path),
        lang=lang,
        today=ref_day,
        apps=app_diffs,
    )


# --- rendering ------------------------------------------------------------------------------


def render_markdown(report: DiffReport) -> str:
    """Render a clean, sanitized Markdown report."""
    lang = report.lang
    risk_words = _RISK_WORDS[lang]
    change_words = _CHANGE_WORDS[lang]

    lines: list[str] = []
    if lang == "uk":
        lines.append("# Звіт порівняння прав Flatpak")
    elif lang == "es":
        lines.append("# Informe de cambios de permisos de Flatpak")
    else:
        lines.append("# Flatpak Permission Diff Report")

    lines.append("")
    lines.append(f"- **Before:** `{sanitize_md(report.before_source)}`")
    lines.append(f"- **After:** `{sanitize_md(report.after_source)}`")
    lines.append(f"- **Apps compared:** {len(report.apps)}")
    lines.append(
        f"- **Permission expansions:** {report.total_expansions} "
        f"(unapproved: {report.unapproved_count}, excepted: {report.approved_count})"
    )
    lines.append(f"- **Tightenings / removals:** {report.tightening_count}")
    status_line = "FAIL (unapproved expansions)" if report.unapproved_count > 0 else "PASS"
    lines.append(f"- **Result:** {status_line}")
    lines.append("")

    changed_apps = [a for a in report.apps if a.status != "unchanged"]
    if not changed_apps:
        lines.append("No permission changes detected.")
        return "\n".join(lines) + "\n"

    for app in changed_apps:
        lines.append(f"## {sanitize_md(app.app_id)} ({app.status})")
        lines.append("")
        if app.new_labels:
            lines.append("**New capabilities in plain language:**")
            for level, _lid, text in app.new_labels:
                lines.append(f"- [{level} {risk_words[level]}] {sanitize_md(text)}")
            lines.append("")
        if app.removed_labels:
            lines.append("**Removed capabilities:**")
            for level, _lid, text in app.removed_labels:
                lines.append(f"- [{level} {risk_words[level]}] {sanitize_md(text)}")
            lines.append("")

        if not app.changes:
            lines.append("No permissions granted.")
            lines.append("")
            continue

        lines.append("| Change | Permission | Risk | Plain language | Status |")
        lines.append("|---|---|---|---|---|")
        for c in app.changes:
            kind_str = change_words.get(c.kind, c.kind)
            perm_str = f"`{sanitize_md(c.permission)}`"
            if c.kind in ("escalated", "narrowed", "changed") and c.before and c.after:
                perm_str = f"`{sanitize_md(c.before)}` -> `{sanitize_md(c.after)}`"
            risk_str = f"{c.risk_level} {risk_words[c.risk_level]}"
            plain_str = sanitize_md(c.plain_text)
            if not c.is_expansion:
                exc_str = "tightened"
            elif c.approved:
                exc_str = f"excepted: {sanitize_md(c.exception_reason)}"
            elif c.exception_expired:
                exc_str = f"UNAPPROVED (exception expired {sanitize_md(c.exception_expired)})"
            else:
                exc_str = "UNAPPROVED"
            lines.append(f"| {kind_str} | {perm_str} | {risk_str} | {plain_str} | {exc_str} |")
        lines.append("")

    return "\n".join(lines) + "\n"


def render_json(report: DiffReport) -> str:
    """Render a machine-readable JSON report."""
    payload: dict[str, Any] = {
        "before": report.before_source,
        "after": report.after_source,
        "lang": report.lang,
        "today": report.today.isoformat(),
        "result": "fail" if report.unapproved_count > 0 else "pass",
        "summary": {
            "apps_compared": len(report.apps),
            "apps_changed": sum(1 for a in report.apps if a.status != "unchanged"),
            "expansions_total": report.total_expansions,
            "expansions_unapproved": report.unapproved_count,
            "expansions_excepted": report.approved_count,
            "tightenings": report.tightening_count,
        },
        "apps": [
            {
                "app_id": app.app_id,
                "status": app.status,
                "before_path": app.before_path,
                "after_path": app.after_path,
                "new_labels": [
                    {"level": lv, "id": lid, "text": txt} for lv, lid, txt in app.new_labels
                ],
                "removed_labels": [
                    {"level": lv, "id": lid, "text": txt} for lv, lid, txt in app.removed_labels
                ],
                "changes": [
                    {
                        "kind": c.kind,
                        "category": c.category,
                        "permission": c.permission,
                        "before": c.before,
                        "after": c.after,
                        "is_expansion": c.is_expansion,
                        "risk_level": c.risk_level,
                        "label_id": c.label_id,
                        "plain_text": c.plain_text,
                        "approved": c.approved,
                        "exception_reason": c.exception_reason,
                        "exception_expired": c.exception_expired,
                    }
                    for c in app.changes
                ],
            }
            for app in report.apps
        ],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


# --- CLI ------------------------------------------------------------------------------------


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Any:
        self.print_usage(sys.stderr)
        print(
            f"{sanitize_text(self.prog, 80)}: error: {sanitize_text(message, 300)}",
            file=sys.stderr,
        )
        raise SystemExit(2)


def _flag_on(env: Mapping[str, str]) -> bool:
    return env.get(ENV_FLAG, "").strip().lower() in ("1", "true", "yes", "on")


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(
        prog="flatpak_permission_diff.py",
        description=(
            "Compare Flatpak manifest permissions between two revisions and explain "
            "expansions in plain words. Switched off unless VILNA_FLATPAK_PERM_DIFF=1 "
            "or --enable is set."
        ),
    )
    parser.add_argument("before", help="Before revision directory (or single manifest file)")
    parser.add_argument("after", help="After revision directory (or single manifest file)")
    parser.add_argument(
        "--exceptions",
        "--allowlist",
        dest="exceptions",
        help="TOML file of approved permission expansions",
    )
    parser.add_argument(
        "--lang",
        default="en",
        choices=LANGS,
        help="Plain-language output language: en (default), uk, or es",
    )
    parser.add_argument("--json", action="store_true", help="Output machine-readable JSON")
    parser.add_argument(
        "--today",
        help="Reference ISO date (YYYY-MM-DD) for exception expiry checks",
    )
    parser.add_argument(
        "--enable",
        action="store_true",
        help=f"Run without setting {ENV_FLAG}=1",
    )
    return parser


def main(
    argv: Sequence[str] | None = None,
    env: Mapping[str, str] | None = None,
) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    cur_env = os.environ if env is None else env

    if not args.enable and not _flag_on(cur_env):
        print(
            f"flatpak_permission_diff.py is switched off. Set {ENV_FLAG}=1 or pass --enable.",
            file=sys.stderr,
        )
        return 2

    ref_day: datetime.date | None = None
    if args.today is not None:
        if not _DATE_RE.fullmatch(args.today.strip()):
            print(
                f"error: --today must be YYYY-MM-DD, got {sanitize_text(args.today)}",
                file=sys.stderr,
            )
            return 2
        try:
            ref_day = datetime.date.fromisoformat(args.today.strip())
        except ValueError:
            print(
                f"error: invalid --today date {sanitize_text(args.today)}",
                file=sys.stderr,
            )
            return 2

    try:
        report = compare_revisions(
            args.before,
            args.after,
            exceptions_path=args.exceptions,
            lang=args.lang,
            today=ref_day,
        )
    except DiffInputError as exc:
        print(f"error: {sanitize_text(str(exc), 400)}", file=sys.stderr)
        return 2

    output = render_json(report) if args.json else render_markdown(report)
    sys.stdout.write(output)
    return 1 if report.unapproved_count > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
