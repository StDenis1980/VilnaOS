#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only disk-space report from recorded du, df, flatpak, and btrfs outputs (D235).

Reads recorded outputs of ``df``, ``du``, ``flatpak list``, and ``btrfs`` /
``snapper`` from local fixture files or a directory, classifies the largest
space consumers, evaluates low-space thresholds, and explains in plain language
what is using disk space and what is safe to clean up.

Strictly read-only: never executes system commands, never deletes or modifies
files, never touches live block devices, and never uses the network or root
privileges.

Stdlib only, Python 3.11+.
Switched off by default unless ``VILNA_DISK_SPACE_REPORT=1`` or ``--enable``.

Exit codes:
    0 - report generated with no critical findings (and no warnings under --strict)
    1 - report generated with critical findings (or warnings under --strict)
    2 - usage error, feature flag off, no inputs, or unreadable/invalid/oversized input
"""

from __future__ import annotations

import argparse
import errno
import gettext
import json
import math
import os
import re
import stat
import sys
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True

DOMAIN = "vilna-disk-space-report"
ENV_FLAG = "VILNA_DISK_SPACE_REPORT"
SCHEMA_VERSION = 1

MAX_FILE_BYTES = 1024 * 1024  # 1 MiB per fixture file
MAX_TOTAL_BYTES = 4 * MAX_FILE_BYTES  # 4 MiB across all inputs
MAX_LINES = 50_000
MAX_LINE_CHARS = 4096
MAX_ENTRIES = 10_000
MAX_TOP = 100

DEFAULT_WARN_PCT = 80.0
DEFAULT_CRIT_PCT = 90.0
DEFAULT_MIN_FREE_GIB = 10.0
DEFAULT_TOP = 10

GIB = 1024**3
MIB = 1024**2
KIB = 1024

DEFAULT_DIR_FILENAMES: Mapping[str, str] = {
    "df": "df.txt",
    "du": "du.txt",
    "flatpak": "flatpak.txt",
    "btrfs": "btrfs.txt",
}

PSEUDO_FSTYPES = frozenset(
    {
        "autofs",
        "bpf",
        "cgroup",
        "cgroup2",
        "configfs",
        "debugfs",
        "devpts",
        "devtmpfs",
        "efivarfs",
        "fuse.gvfsd-fuse",
        "fuse.portal",
        "fusectl",
        "hugetlbfs",
        "mqueue",
        "overlay",
        "proc",
        "pstore",
        "ramfs",
        "securityfs",
        "squashfs",
        "sysfs",
        "tmpfs",
        "tracefs",
    }
)

PSEUDO_SOURCES = frozenset(
    {
        "devtmpfs",
        "efivarfs",
        "none",
        "overlay",
        "portal",
        "proc",
        "sysfs",
        "tmpfs",
        "udev",
    }
)

KEY_MOUNTS = frozenset({"/", "/home", "/var", "/var/lib", "/var/home"})

_BIDI_CODEPOINTS = frozenset(
    {
        0x061C,
        0x200E,
        0x200F,
        0x202A,
        0x202B,
        0x202C,
        0x202D,
        0x202E,
        0x2066,
        0x2067,
        0x2068,
        0x2069,
    }
)

_SIZE_RE = re.compile(r"^\s*([+-]?(?:\d+(?:\.\d+)?|\.\d+))\s*([A-Za-z]{0,5})\s*$")

_UNIT_MULTIPLIERS: Mapping[str, int] = {
    "": 1,
    "b": 1,
    "bytes": 1,
    "k": 1024,
    "ki": 1024,
    "kib": 1024,
    "kb": 1000,
    "m": 1024**2,
    "mi": 1024**2,
    "mib": 1024**2,
    "mb": 1000**2,
    "g": 1024**3,
    "gi": 1024**3,
    "gib": 1024**3,
    "gb": 1000**3,
    "t": 1024**4,
    "ti": 1024**4,
    "tib": 1024**4,
    "tb": 1000**4,
    "p": 1024**5,
    "pi": 1024**5,
    "pib": 1024**5,
    "pb": 1000**5,
}

_FLATPAK_RUNTIME_TOKENS = (
    ".Platform",
    ".Sdk",
    ".Locale",
    ".Debug",
    ".Docs",
    ".GL.",
    ".GL32.",
    ".VAAPI.",
    ".ffmpeg",
    ".openh264",
    ".Theme.",
    ".Gtk3theme.",
    ".KStyle.",
)

_BTRFS_DF_LINE_RE = re.compile(
    r"^(Data|Metadata|System|GlobalReserve)\s*,\s*([^:]+):\s*total=([^,\s]+)\s*,\s*used=([^,\s]+)",
    re.IGNORECASE,
)
_BTRFS_QGROUP_RE = re.compile(r"^(\d+/\d+)\s+(\S+)\s+(\S+)(?:\s+(.*))?$")
_BTRFS_SUBVOL_RE = re.compile(r"^ID\s+(\d+)\s+gen\s+\d+\s+top\s+level\s+\d+\s+path\s+(.+)$")
_SNAPPER_LIST_RE = re.compile(r"^\s*(\d+)\*?\s*\|\s*(single|pre|post)\s*\|")

_ = gettext.translation(DOMAIN, fallback=True).gettext

CATEGORY_LABELS: Mapping[str, str] = {
    "models": "Local AI models",
    "flatpak": "Flatpak apps and runtimes",
    "snapshots": "System snapshots (btrfs / snapper)",
    "caches": "Caches, Trash, and temporary files",
    "logs": "System and journal logs",
    "user_files": "Personal files (Downloads, Documents, media)",
    "system": "Operating system files",
    "other": "Other files",
}

CATEGORY_ORDER = (
    "models",
    "flatpak",
    "snapshots",
    "caches",
    "logs",
    "user_files",
    "system",
    "other",
)


class InputError(ValueError):
    """Raised when a fixture file cannot be safely read or validated."""


@dataclass(frozen=True)
class FilesystemEntry:
    source: str
    fstype: str | None
    mountpoint: str
    total_bytes: int
    used_bytes: int
    avail_bytes: int
    used_pct: float
    status: str  # "ok" | "warn" | "critical"


@dataclass(frozen=True)
class DuEntry:
    path: str
    size_bytes: int
    category: str


@dataclass(frozen=True)
class FlatpakEntry:
    name: str
    app_id: str
    size_bytes: int | None
    installation: str | None
    is_runtime: bool


@dataclass
class BtrfsData:
    device_size_bytes: int | None = None
    device_allocated_bytes: int | None = None
    device_unallocated_bytes: int | None = None
    used_bytes: int | None = None
    free_estimated_bytes: int | None = None
    data_total_bytes: int | None = None
    data_used_bytes: int | None = None
    metadata_total_bytes: int | None = None
    metadata_used_bytes: int | None = None
    snapshot_count: int = 0
    snapshot_exclusive_bytes: int = 0
    snapshot_referenced_bytes: int = 0
    parse_warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class CleanupAdvice:
    category: str
    safety: str  # "safe" | "caution" | "do_not_touch"
    reclaimable_bytes: int
    title: str
    explanation: str
    action: str


@dataclass(frozen=True)
class Finding:
    code: str
    severity: str  # "info" | "warn" | "critical"
    area: str  # "df" | "du" | "flatpak" | "btrfs" | "input"
    message: str
    recommendation: str


@dataclass
class DiskSpaceReport:
    schema_version: int
    read_only: bool
    sources: dict[str, bool]
    thresholds: dict[str, float]
    overall_status: str  # "ok" | "warn" | "critical"
    filesystems: list[FilesystemEntry]
    categories: list[dict[str, Any]]
    top_consumers: list[DuEntry]
    flatpak: dict[str, Any]
    btrfs: dict[str, Any]
    advice: list[CleanupAdvice]
    findings: list[Finding]
    parse_warnings: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "read_only": self.read_only,
            "sources": dict(self.sources),
            "thresholds": dict(self.thresholds),
            "overall_status": self.overall_status,
            "filesystems": [asdict(fs) for fs in self.filesystems],
            "categories": list(self.categories),
            "top_consumers": [asdict(item) for item in self.top_consumers],
            "flatpak": dict(self.flatpak),
            "btrfs": dict(self.btrfs),
            "advice": [asdict(a) for a in self.advice],
            "findings": [asdict(f) for f in self.findings],
            "parse_warnings": list(self.parse_warnings),
        }


def sanitize_text(value: str, *, max_len: int = 256) -> str:
    """Strip control and BiDi override characters and clamp length."""
    out: list[str] = []
    for ch in value:
        code = ord(ch)
        if code in _BIDI_CODEPOINTS:
            continue
        if ch in ("\r", "\n", "\t"):
            out.append(" ")
            continue
        if unicodedata.category(ch).startswith("C"):
            continue
        out.append(ch)
        if len(out) >= max_len:
            break
    return " ".join("".join(out).split())


def md_escape(value: str) -> str:
    """Escape characters that could break Markdown tables or inline formatting."""
    clean = sanitize_text(value)
    return (
        clean.replace("\\", "\\\\")
        .replace("|", "\\|")
        .replace("`", "'")
        .replace("[", "\\[")
        .replace("]", "\\]")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def format_bytes(num_bytes: int | None) -> str:
    """Format a non-negative byte count in human-readable binary units."""
    if num_bytes is None:
        return _("unknown")
    if num_bytes < 0:
        return "0 B"
    if num_bytes < KIB:
        return f"{num_bytes} B"
    units = ("KiB", "MiB", "GiB", "TiB", "PiB")
    value = float(num_bytes)
    for unit in units:
        value /= 1024.0
        if value < 1024.0 or unit == units[-1]:
            return f"{value:.1f} {unit}"
    return f"{num_bytes} B"


def parse_size_bytes(raw: str, *, default_multiplier: int = 1) -> int | None:
    """Parse a human-readable or raw integer size string into non-negative bytes."""
    text = raw.strip().replace(",", "")
    if not text or text in {"-", "?", "N/A", "n/a"}:
        return None
    if text == "0.00B":
        return 0
    match = _SIZE_RE.match(text)
    if not match:
        return None
    num_str, unit_str = match.group(1), match.group(2).lower()
    try:
        val = float(num_str)
    except ValueError:
        return None
    if not math.isfinite(val) or val < 0:
        return None
    if unit_str:
        mult = _UNIT_MULTIPLIERS.get(unit_str)
        if mult is None:
            return None
    else:
        mult = default_multiplier
    result = val * mult
    if not math.isfinite(result) or result > 10**18:
        return None
    return int(round(result))


def _check_regular_dir(path: Path) -> None:
    """Ensure a fixture directory exists and is a real directory, not a symlink."""
    try:
        st = os.lstat(os.fspath(path))
    except OSError as exc:
        raise InputError(
            _("Cannot access input directory %s: %s")
            % (sanitize_text(str(path)), exc.strerror or exc)
        ) from exc
    if stat.S_ISLNK(st.st_mode):
        raise InputError(_("Refusing to follow symlink directory: %s") % sanitize_text(str(path)))
    if not stat.S_ISDIR(st.st_mode):
        raise InputError(_("Input path is not a directory: %s") % sanitize_text(str(path)))


def _open_regular_nofollow(path: Path) -> int:
    """Open a regular file without following symlinks or blocking on FIFOs."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(os.fspath(path), flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise InputError(
                _("Refusing to follow symlink: %s") % sanitize_text(str(path))
            ) from exc
        raise InputError(
            _("Cannot open input file %s: %s") % (sanitize_text(str(path)), exc.strerror or exc)
        ) from exc

    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise InputError(_("Input is not a regular file: %s") % sanitize_text(str(path)))
        if st.st_size > MAX_FILE_BYTES:
            raise InputError(
                _("Input file exceeds %d byte limit: %s")
                % (MAX_FILE_BYTES, sanitize_text(str(path)))
            )
    except Exception:
        os.close(fd)
        raise
    return fd


def read_fixture_text(path: Path, budget: list[int]) -> str:
    """Safely read a UTF-8 fixture file within per-file, total, and line limits."""
    fd = _open_regular_nofollow(path)
    chunks: list[bytes] = []
    total = 0
    try:
        while True:
            chunk = os.read(fd, 65_536)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_FILE_BYTES:
                raise InputError(
                    _("Input file exceeds %d byte limit: %s")
                    % (MAX_FILE_BYTES, sanitize_text(str(path)))
                )
            if budget[0] + total > MAX_TOTAL_BYTES:
                raise InputError(_("Total input size exceeds %d byte limit.") % MAX_TOTAL_BYTES)
            chunks.append(chunk)
    finally:
        os.close(fd)

    budget[0] += total
    raw = b"".join(chunks)
    if b"\x00" in raw:
        raise InputError(_("Input file contains NUL bytes: %s") % sanitize_text(str(path)))
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise InputError(_("Input file is not valid UTF-8: %s") % sanitize_text(str(path))) from exc

    lines = text.splitlines()
    if len(lines) > MAX_LINES:
        raise InputError(
            _("Input file exceeds %d line limit: %s") % (MAX_LINES, sanitize_text(str(path)))
        )
    for idx, line in enumerate(lines, start=1):
        if len(line) > MAX_LINE_CHARS:
            raise InputError(
                _("Input line %d exceeds %d character limit: %s")
                % (idx, MAX_LINE_CHARS, sanitize_text(str(path)))
            )
    return text


def _classify_fs_status(
    used_pct: float,
    avail_bytes: int,
    mountpoint: str,
    *,
    warn_pct: float,
    crit_pct: float,
    min_free_gib: float,
) -> str:
    min_free_bytes = int(min_free_gib * GIB)
    crit_free_bytes = int((min_free_gib / 2.0) * GIB)
    is_key = mountpoint in KEY_MOUNTS or mountpoint.startswith("/home/")

    if used_pct >= crit_pct:
        return "critical"
    if is_key and min_free_gib > 0 and avail_bytes < crit_free_bytes:
        return "critical"
    if used_pct >= warn_pct:
        return "warn"
    if is_key and min_free_gib > 0 and avail_bytes < min_free_bytes:
        return "warn"
    return "ok"


def parse_df(
    text: str,
    *,
    warn_pct: float = DEFAULT_WARN_PCT,
    crit_pct: float = DEFAULT_CRIT_PCT,
    min_free_gib: float = DEFAULT_MIN_FREE_GIB,
) -> tuple[list[FilesystemEntry], list[str]]:
    """Parse ``df`` output (-B1, -k/-P, -m, -h, with or without -T)."""
    entries: list[FilesystemEntry] = []
    warnings: list[str] = []
    lines = text.splitlines()
    has_type = False
    default_mult = KIB

    pending_source: str | None = None
    for idx, raw_line in enumerate(lines, start=1):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        low = stripped.lower()
        if low.startswith("filesystem"):
            parts = stripped.split()
            if len(parts) >= 2 and parts[1].lower() == "type":
                has_type = True
            if "1b-blocks" in low or "1-blocks" in low:
                default_mult = 1
            elif "1m-blocks" in low or "1048576-blocks" in low:
                default_mult = MIB
            elif "1g-blocks" in low:
                default_mult = GIB
            elif "size" in low:
                default_mult = 1
            else:
                default_mult = KIB
            pending_source = None
            continue

        parts = stripped.split()
        if len(parts) == 1 and pending_source is None:
            pending_source = parts[0]
            continue
        if pending_source is not None:
            parts = [pending_source, *parts]
            pending_source = None

        min_cols = 7 if has_type else 6
        if len(parts) < min_cols:
            warnings.append(_("df line %d: unexpected column count.") % idx)
            continue

        source = sanitize_text(parts[0], max_len=128)
        if has_type:
            fstype: str | None = sanitize_text(parts[1], max_len=64)
            size_tok, used_tok, avail_tok, pct_tok = parts[2], parts[3], parts[4], parts[5]
            mountpoint = sanitize_text(" ".join(parts[6:]), max_len=256)
        else:
            fstype = None
            size_tok, used_tok, avail_tok, pct_tok = parts[1], parts[2], parts[3], parts[4]
            mountpoint = sanitize_text(" ".join(parts[5:]), max_len=256)

        if (
            (fstype and fstype.lower() in PSEUDO_FSTYPES) or source.lower() in PSEUDO_SOURCES
        ) and mountpoint not in KEY_MOUNTS:
            continue

        total_b = parse_size_bytes(size_tok, default_multiplier=default_mult)
        used_b = parse_size_bytes(used_tok, default_multiplier=default_mult)
        avail_b = parse_size_bytes(avail_tok, default_multiplier=default_mult)
        if total_b is None or used_b is None or avail_b is None:
            warnings.append(
                _("df line %d: invalid size values for %s.") % (idx, mountpoint or source)
            )
            continue

        used_pct: float | None = None
        pct_clean = pct_tok.strip()
        if pct_clean.endswith("%"):
            try:
                parsed_pct = float(pct_clean[:-1])
                if math.isfinite(parsed_pct) and 0.0 <= parsed_pct <= 100.0:
                    used_pct = parsed_pct
            except ValueError:
                used_pct = None
        if used_pct is None:
            denom = used_b + avail_b if (used_b + avail_b) > 0 else total_b
            used_pct = (used_b / denom * 100.0) if denom > 0 else 0.0
        used_pct = round(min(max(used_pct, 0.0), 100.0), 1)

        status = _classify_fs_status(
            used_pct,
            avail_b,
            mountpoint,
            warn_pct=warn_pct,
            crit_pct=crit_pct,
            min_free_gib=min_free_gib,
        )
        entries.append(
            FilesystemEntry(
                source=source,
                fstype=fstype,
                mountpoint=mountpoint,
                total_bytes=total_b,
                used_bytes=used_b,
                avail_bytes=avail_b,
                used_pct=used_pct,
                status=status,
            )
        )
        if len(entries) >= MAX_ENTRIES:
            warnings.append(
                _("df: entry limit (%d) reached; remaining lines ignored.") % MAX_ENTRIES
            )
            break

    if pending_source is not None:
        warnings.append(_("df: trailing incomplete line for %s.") % sanitize_text(pending_source))
    return entries, warnings


def classify_path(path: str) -> str:
    """Classify a filesystem path into a plain-language Vilna OS storage category."""
    norm = path.strip().replace("\\", "/").rstrip("/")
    low = norm.lower()
    parts = [p for p in low.split("/") if p]

    if (
        "gloxi/models" in low
        or "/.ollama" in low
        or "huggingface" in low
        or "llama.cpp" in low
        or low.endswith(".gguf")
        or (
            "models" in parts
            and any(k in low for k in ("gloxi", "ollama", "llm", "whisper", "piper"))
        )
    ):
        return "models"

    if ".snapshots" in parts or "snapper" in parts or "@.snapshots" in low:
        return "snapshots"

    if "/flatpak" in low or "/.var/app" in low or "flatpak" in parts:
        return "flatpak"

    if low.startswith("/var/log") or "journal" in parts or "/logs" in low:
        return "logs"

    if (
        ".cache" in parts
        or "trash" in parts
        or "thumbnails" in parts
        or low.startswith("/var/cache")
        or low.startswith("/tmp")
        or low.startswith("/var/tmp")
        or "/cache/" in low
        or low.endswith("/cache")
    ):
        return "caches"

    if (
        low.startswith("/home/")
        or low.startswith("/var/home/")
        or low.startswith("~/")
        or any(
            folder in parts
            for folder in (
                "downloads",
                "documents",
                "pictures",
                "videos",
                "music",
                "desktop",
            )
        )
    ):
        return "user_files"

    if (
        low.startswith("/usr")
        or low.startswith("/boot")
        or low.startswith("/opt")
        or low.startswith("/var/lib")
        or low.startswith("/etc")
        or low.startswith("/lib")
        or low == "/"
    ):
        return "system"

    return "other"


def _is_strict_ancestor(parent: str, child: str) -> bool:
    p = parent.rstrip("/")
    c = child.rstrip("/")
    if not p or p == c:
        return False
    if p == "/":
        return c.startswith("/") and c != "/"
    return c.startswith(p + "/")


def deduplicate_du_for_totals(entries: Sequence[DuEntry]) -> list[DuEntry]:
    """Exclude entries whose strict ancestor path is also present in ``du`` output."""
    paths = [e.path for e in entries]
    kept: list[DuEntry] = []
    for entry in entries:
        if any(_is_strict_ancestor(other, entry.path) for other in paths):
            continue
        kept.append(entry)
    return kept


def parse_du(text: str) -> tuple[list[DuEntry], list[str]]:
    """Parse ``du`` output (-sb, -sk, -sh, -b, -k, -m, -h)."""
    entries: list[DuEntry] = []
    warnings: list[str] = []
    raw_rows: list[tuple[int, str, str]] = []

    has_human_unit = False
    for idx, raw_line in enumerate(text.splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if "\t" in raw_line:
            size_tok, path_tok = raw_line.split("\t", 1)
            size_tok = size_tok.strip()
            path_tok = path_tok.strip()
        else:
            parts = stripped.split(None, 1)
            if len(parts) < 2:
                warnings.append(_("du line %d: missing path column.") % idx)
                continue
            size_tok, path_tok = parts[0], parts[1].strip()

        if path_tok.lower() == "total":
            continue
        if any(ch.isalpha() for ch in size_tok):
            has_human_unit = True
        raw_rows.append((idx, size_tok, path_tok))
        if len(raw_rows) >= MAX_ENTRIES:
            warnings.append(
                _("du: entry limit (%d) reached; remaining lines ignored.") % MAX_ENTRIES
            )
            break

    default_mult = 1 if has_human_unit else KIB

    for idx, size_tok, path_tok in raw_rows:
        size_b = parse_size_bytes(size_tok, default_multiplier=default_mult)
        if size_b is None:
            warnings.append(
                _("du line %d: invalid size %r.") % (idx, sanitize_text(size_tok, max_len=32))
            )
            continue
        clean_path = sanitize_text(path_tok, max_len=256)
        if not clean_path:
            warnings.append(_("du line %d: empty path after sanitization.") % idx)
            continue
        entries.append(
            DuEntry(
                path=clean_path,
                size_bytes=size_b,
                category=classify_path(clean_path),
            )
        )

    entries.sort(key=lambda item: (-item.size_bytes, item.path))
    return entries, warnings


def _is_flatpak_runtime(app_id: str, name: str) -> bool:
    for token in _FLATPAK_RUNTIME_TOKENS:
        if token in app_id:
            return True
    low_name = name.lower()
    return "platform" in low_name or "runtime" in low_name or low_name.endswith(" sdk")


def parse_flatpak(text: str) -> tuple[list[FlatpakEntry], list[str]]:
    """Parse ``flatpak list`` output (tab-separated or aligned columns)."""
    entries: list[FlatpakEntry] = []
    warnings: list[str] = []
    header_map: dict[str, int] = {}

    for idx, raw_line in enumerate(text.splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        if "\t" in raw_line:
            cols = [c.strip() for c in raw_line.split("\t")]
        else:
            cols = [c.strip() for c in re.split(r"\s{2,}", stripped)]

        low_cols = [c.lower() for c in cols]
        if not header_map and (
            "application id" in low_cols
            or "application" in low_cols
            or ("name" in low_cols and ("size" in low_cols or "installed size" in low_cols))
        ):
            for pos, col_name in enumerate(low_cols):
                if col_name == "name":
                    header_map["name"] = pos
                elif col_name in {"application id", "application", "ref"}:
                    header_map["app_id"] = pos
                elif col_name in {"size", "installed size"}:
                    header_map["size"] = pos
                elif col_name == "installation":
                    header_map["installation"] = pos
            continue

        if len(cols) < 2:
            warnings.append(_("flatpak line %d: too few columns.") % idx)
            continue

        if header_map:
            name_i = header_map.get("name", 0)
            id_i = header_map.get("app_id", 1 if len(cols) > 1 else 0)
            size_i = header_map.get("size")
            inst_i = header_map.get("installation")
            name = sanitize_text(cols[name_i], max_len=128) if name_i < len(cols) else ""
            app_id = sanitize_text(cols[id_i], max_len=160) if id_i < len(cols) else ""
            size_raw = cols[size_i] if (size_i is not None and size_i < len(cols)) else ""
            inst = (
                sanitize_text(cols[inst_i], max_len=32)
                if (inst_i is not None and inst_i < len(cols))
                else None
            )
        else:
            name = sanitize_text(cols[0], max_len=128)
            app_id = sanitize_text(cols[1], max_len=160)
            size_raw = ""
            inst = None
            for col in cols[2:]:
                low_c = col.lower()
                if low_c in {"system", "user"}:
                    inst = low_c
                elif size_raw == "" and (parse_size_bytes(col) is not None or col in {"?", "-"}):
                    size_raw = col

        if not app_id:
            warnings.append(_("flatpak line %d: missing application ID.") % idx)
            continue

        size_b: int | None = None
        if size_raw and size_raw not in {"?", "-"}:
            size_b = parse_size_bytes(size_raw)
            if size_b is None:
                warnings.append(
                    _("flatpak line %d: invalid size %r for %s.")
                    % (idx, sanitize_text(size_raw, max_len=32), app_id)
                )

        entries.append(
            FlatpakEntry(
                name=name or app_id,
                app_id=app_id,
                size_bytes=size_b,
                installation=inst,
                is_runtime=_is_flatpak_runtime(app_id, name),
            )
        )
        if len(entries) >= MAX_ENTRIES:
            warnings.append(
                _("flatpak: entry limit (%d) reached; remaining lines ignored.") % MAX_ENTRIES
            )
            break

    entries.sort(key=lambda item: (-(item.size_bytes or 0), item.app_id))
    return entries, warnings


def parse_btrfs(text: str) -> BtrfsData:
    """Parse btrfs usage, btrfs df, qgroup, subvolume, and snapper list outputs."""
    data = BtrfsData()
    seen_snapshots: set[str] = set()
    qgroup_count = 0

    for idx, raw_line in enumerate(text.splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        if ":" in stripped and not _BTRFS_DF_LINE_RE.match(stripped):
            key, val = stripped.split(":", 1)
            k = key.strip().lower()
            v = val.strip()
            first_val = v.split("(")[0].strip()
            if k == "device size":
                parsed = parse_size_bytes(first_val)
                if parsed is not None:
                    data.device_size_bytes = parsed
                else:
                    data.parse_warnings.append(_("btrfs line %d: invalid Device size.") % idx)
                continue
            if k == "device allocated":
                parsed = parse_size_bytes(first_val)
                if parsed is not None:
                    data.device_allocated_bytes = parsed
                continue
            if k == "device unallocated":
                parsed = parse_size_bytes(first_val)
                if parsed is not None:
                    data.device_unallocated_bytes = parsed
                continue
            if k == "used":
                parsed = parse_size_bytes(first_val)
                if parsed is not None:
                    data.used_bytes = parsed
                continue
            if k.startswith("free (estimated)"):
                parsed = parse_size_bytes(first_val)
                if parsed is not None:
                    data.free_estimated_bytes = parsed
                continue

        df_match = _BTRFS_DF_LINE_RE.match(stripped)
        if df_match:
            kind = df_match.group(1).lower()
            tot = parse_size_bytes(df_match.group(3))
            usd = parse_size_bytes(df_match.group(4))
            if tot is None or usd is None:
                data.parse_warnings.append(_("btrfs line %d: invalid %s df sizes.") % (idx, kind))
                continue
            if kind == "data":
                data.data_total_bytes = tot
                data.data_used_bytes = usd
            elif kind == "metadata":
                data.metadata_total_bytes = tot
                data.metadata_used_bytes = usd
            continue

        sub_match = _BTRFS_SUBVOL_RE.match(stripped)
        if sub_match:
            sub_path = sub_match.group(2).strip()
            if ".snapshots" in sub_path or "snapshot" in sub_path.lower():
                seen_snapshots.add(sub_path)
            continue

        snap_match = _SNAPPER_LIST_RE.match(stripped)
        if snap_match:
            snap_id = snap_match.group(1)
            if snap_id != "0":
                seen_snapshots.add(f"snapper:{snap_id}")
            continue

        q_match = _BTRFS_QGROUP_RE.match(stripped)
        if q_match:
            qgroup_count += 1
            if qgroup_count > MAX_ENTRIES:
                data.parse_warnings.append(
                    _("btrfs: qgroup entry limit (%d) reached.") % MAX_ENTRIES
                )
                break
            rfer = parse_size_bytes(q_match.group(2))
            excl = parse_size_bytes(q_match.group(3))
            rest = (q_match.group(4) or "").strip()
            if rfer is None or excl is None:
                data.parse_warnings.append(_("btrfs line %d: invalid qgroup sizes.") % idx)
                continue
            if not rest or ".snapshots" in rest or "snapshot" in rest.lower():
                data.snapshot_referenced_bytes += rfer
                data.snapshot_exclusive_bytes += excl
                seen_snapshots.add(rest or q_match.group(1))

    data.snapshot_count = len(seen_snapshots)
    return data


def build_report(
    *,
    df_text: str | None = None,
    du_text: str | None = None,
    flatpak_text: str | None = None,
    btrfs_text: str | None = None,
    warn_pct: float = DEFAULT_WARN_PCT,
    crit_pct: float = DEFAULT_CRIT_PCT,
    min_free_gib: float = DEFAULT_MIN_FREE_GIB,
    top_n: int = DEFAULT_TOP,
) -> DiskSpaceReport:
    """Analyze parsed inputs into a plain-language, strictly read-only report."""
    sources = {
        "df": df_text is not None,
        "du": du_text is not None,
        "flatpak": flatpak_text is not None,
        "btrfs": btrfs_text is not None,
    }
    parse_warnings: list[str] = []
    findings: list[Finding] = []

    filesystems: list[FilesystemEntry] = []
    if df_text is not None:
        filesystems, df_warn = parse_df(
            df_text,
            warn_pct=warn_pct,
            crit_pct=crit_pct,
            min_free_gib=min_free_gib,
        )
        parse_warnings.extend(df_warn)
        for fs in filesystems:
            if fs.status == "critical":
                findings.append(
                    Finding(
                        code="FS_SPACE_CRITICAL",
                        severity="critical",
                        area="df",
                        message=_("Filesystem %s is critically full: %.1f%% used (%s free).")
                        % (fs.mountpoint, fs.used_pct, format_bytes(fs.avail_bytes)),
                        recommendation=_(
                            "Free up space immediately starting with safe items (Trash, caches, "
                            "unused Flatpak runtimes) before updates or logins fail."
                        ),
                    )
                )
            elif fs.status == "warn":
                findings.append(
                    Finding(
                        code="FS_SPACE_LOW",
                        severity="warn",
                        area="df",
                        message=_("Filesystem %s is running low on space: %.1f%% used (%s free).")
                        % (fs.mountpoint, fs.used_pct, format_bytes(fs.avail_bytes)),
                        recommendation=_(
                            "Review the safe cleanup suggestions below to keep headroom."
                        ),
                    )
                )
    else:
        findings.append(
            Finding(
                code="NO_DF_INPUT",
                severity="info",
                area="input",
                message=_("No df output was provided, so total free disk space is not shown."),
                recommendation=_(
                    "Pass --df FILE (from df -B1 or df -h) to check free-space thresholds."
                ),
            )
        )

    du_entries: list[DuEntry] = []
    if du_text is not None:
        du_entries, du_warn = parse_du(du_text)
        parse_warnings.extend(du_warn)

    dedup_du = deduplicate_du_for_totals(du_entries)
    cat_totals: dict[str, int] = {cat: 0 for cat in CATEGORY_ORDER}
    cat_counts: dict[str, int] = {cat: 0 for cat in CATEGORY_ORDER}
    for entry in dedup_du:
        cat_totals[entry.category] += entry.size_bytes
        cat_counts[entry.category] += 1

    flatpak_entries: list[FlatpakEntry] = []
    if flatpak_text is not None:
        flatpak_entries, fp_warn = parse_flatpak(flatpak_text)
        parse_warnings.extend(fp_warn)

    fp_apps = [e for e in flatpak_entries if not e.is_runtime]
    fp_runtimes = [e for e in flatpak_entries if e.is_runtime]
    fp_apps_bytes = sum(e.size_bytes or 0 for e in fp_apps)
    fp_runtimes_bytes = sum(e.size_bytes or 0 for e in fp_runtimes)
    fp_total_bytes = fp_apps_bytes + fp_runtimes_bytes

    if cat_totals["flatpak"] == 0 and fp_total_bytes > 0:
        cat_totals["flatpak"] = fp_total_bytes
        cat_counts["flatpak"] = len(flatpak_entries)

    btrfs_data = BtrfsData()
    if btrfs_text is not None:
        btrfs_data = parse_btrfs(btrfs_text)
        parse_warnings.extend(btrfs_data.parse_warnings)

        if cat_totals["snapshots"] == 0 and btrfs_data.snapshot_exclusive_bytes > 0:
            cat_totals["snapshots"] = btrfs_data.snapshot_exclusive_bytes
            cat_counts["snapshots"] = max(btrfs_data.snapshot_count, 1)

        if (
            btrfs_data.metadata_total_bytes
            and btrfs_data.metadata_used_bytes is not None
            and btrfs_data.metadata_total_bytes > 0
        ):
            meta_pct = btrfs_data.metadata_used_bytes / btrfs_data.metadata_total_bytes * 100.0
            unalloc = btrfs_data.device_unallocated_bytes
            if meta_pct >= 85.0 and (unalloc is None or unalloc < 2 * GIB):
                findings.append(
                    Finding(
                        code="BTRFS_METADATA_PRESSURE",
                        severity="critical" if meta_pct >= 92.0 else "warn",
                        area="btrfs",
                        message=_(
                            "Btrfs metadata is %.1f%% full (%s of %s) with low unallocated space."
                        )
                        % (
                            meta_pct,
                            format_bytes(btrfs_data.metadata_used_bytes),
                            format_bytes(btrfs_data.metadata_total_bytes),
                        ),
                        recommendation=_(
                            "Free space by removing old caches or old snapshots so btrfs can "
                            "allocate metadata safely."
                        ),
                    )
                )

        if btrfs_data.snapshot_exclusive_bytes >= 10 * GIB:
            findings.append(
                Finding(
                    code="BTRFS_SNAPSHOTS_LARGE",
                    severity="warn",
                    area="btrfs",
                    message=_("Btrfs snapshots exclusively hold %s across %d snapshot(s).")
                    % (
                        format_bytes(btrfs_data.snapshot_exclusive_bytes),
                        btrfs_data.snapshot_count,
                    ),
                    recommendation=_(
                        "Old snapshots keep deleted files on disk. Review older snapshots with "
                        "snapper list while keeping recent ones for rollback."
                    ),
                )
            )

    total_classified = sum(cat_totals.values())
    categories: list[dict[str, Any]] = []
    for cat in CATEGORY_ORDER:
        size_b = cat_totals[cat]
        if size_b <= 0 and cat_counts[cat] == 0:
            continue
        share = round((size_b / total_classified * 100.0), 1) if total_classified > 0 else 0.0
        categories.append(
            {
                "category": cat,
                "label": _(CATEGORY_LABELS[cat]),
                "size_bytes": size_b,
                "share_pct": share,
                "entries": cat_counts[cat],
            }
        )
    categories.sort(key=lambda c: (-c["size_bytes"], c["category"]))

    advice: list[CleanupAdvice] = []
    if cat_totals["caches"] >= 100 * MIB:
        advice.append(
            CleanupAdvice(
                category="caches",
                safety="safe",
                reclaimable_bytes=cat_totals["caches"],
                title=_("Empty Trash and clear application caches"),
                explanation=_(
                    "Caches, thumbnails, and Trash currently take %s. Apps recreate needed "
                    "caches automatically."
                )
                % format_bytes(cat_totals["caches"]),
                action=_(
                    "Empty Trash in Files and clear browser or app caches from their settings."
                ),
            )
        )

    if fp_runtimes_bytes >= 500 * MIB or len(fp_runtimes) >= 3:
        advice.append(
            CleanupAdvice(
                category="flatpak",
                safety="safe",
                reclaimable_bytes=fp_runtimes_bytes,
                title=_("Remove unused Flatpak runtimes"),
                explanation=_(
                    "Flatpak runtimes and extensions use %s across %d entries; older versions "
                    "sometimes remain after apps update."
                )
                % (format_bytes(fp_runtimes_bytes), len(fp_runtimes)),
                action=_(
                    "Check Software for unused apps, or inspect unused runtimes with "
                    "flatpak uninstall --unused (this report does not run it)."
                ),
            )
        )

    if cat_totals["logs"] >= 500 * MIB:
        advice.append(
            CleanupAdvice(
                category="logs",
                safety="safe",
                reclaimable_bytes=max(0, cat_totals["logs"] - 200 * MIB),
                title=_("Trim old system journal logs"),
                explanation=_(
                    "System logs occupy %s. Keeping the newest 200 MiB is usually plenty for "
                    "troubleshooting."
                )
                % format_bytes(cat_totals["logs"]),
                action=_(
                    "Limit old logs safely with journalctl --vacuum-size=200M if needed "
                    "(this report does not run it)."
                ),
            )
        )

    if cat_totals["snapshots"] >= 5 * GIB:
        advice.append(
            CleanupAdvice(
                category="snapshots",
                safety="caution",
                reclaimable_bytes=cat_totals["snapshots"],
                title=_("Review old system snapshots"),
                explanation=_(
                    "Snapshots currently hold %s. Deleting files does not free space until "
                    "older snapshots that reference them expire."
                )
                % format_bytes(cat_totals["snapshots"]),
                action=_(
                    "Inspect snapshot age with snapper list and remove only old snapshots; "
                    "always keep recent snapshots for rollback."
                ),
            )
        )

    if cat_totals["models"] >= 2 * GIB:
        advice.append(
            CleanupAdvice(
                category="models",
                safety="caution",
                reclaimable_bytes=cat_totals["models"],
                title=_("Remove unused local AI models"),
                explanation=_(
                    "Local AI models take %s. Unused models can be removed and re-downloaded "
                    "later if needed."
                )
                % format_bytes(cat_totals["models"]),
                action=_("Open Gloxi model settings and remove models you no longer use."),
            )
        )

    if cat_totals["user_files"] >= 5 * GIB:
        advice.append(
            CleanupAdvice(
                category="user_files",
                safety="caution",
                reclaimable_bytes=0,
                title=_("Review large personal files and Downloads"),
                explanation=_(
                    "Personal folders use %s. Installers in Downloads and large videos are "
                    "often easy to archive to an external drive."
                )
                % format_bytes(cat_totals["user_files"]),
                action=_("Review Downloads and media folders yourself; never auto-delete."),
            )
        )

    if cat_totals["system"] > 0:
        advice.append(
            CleanupAdvice(
                category="system",
                safety="do_not_touch",
                reclaimable_bytes=0,
                title=_("Leave operating system files alone"),
                explanation=_(
                    "System folders use %s and are managed automatically by openSUSE Aeon "
                    "transactional updates."
                )
                % format_bytes(cat_totals["system"]),
                action=_("Do not delete files under /usr, /boot, or /var/lib manually."),
            )
        )

    if any(f.severity == "critical" for f in findings):
        overall_status = "critical"
    elif any(f.severity == "warn" for f in findings):
        overall_status = "warn"
    else:
        overall_status = "ok"

    flatpak_summary = {
        "total_bytes": fp_total_bytes,
        "app_count": len(fp_apps),
        "apps_bytes": fp_apps_bytes,
        "runtime_count": len(fp_runtimes),
        "runtimes_bytes": fp_runtimes_bytes,
        "top_apps": [asdict(e) for e in fp_apps[:top_n]],
    }
    btrfs_summary = {
        "device_size_bytes": btrfs_data.device_size_bytes,
        "device_allocated_bytes": btrfs_data.device_allocated_bytes,
        "device_unallocated_bytes": btrfs_data.device_unallocated_bytes,
        "used_bytes": btrfs_data.used_bytes,
        "free_estimated_bytes": btrfs_data.free_estimated_bytes,
        "data_total_bytes": btrfs_data.data_total_bytes,
        "data_used_bytes": btrfs_data.data_used_bytes,
        "metadata_total_bytes": btrfs_data.metadata_total_bytes,
        "metadata_used_bytes": btrfs_data.metadata_used_bytes,
        "snapshot_count": btrfs_data.snapshot_count,
        "snapshot_exclusive_bytes": btrfs_data.snapshot_exclusive_bytes,
        "snapshot_referenced_bytes": btrfs_data.snapshot_referenced_bytes,
    }

    return DiskSpaceReport(
        schema_version=SCHEMA_VERSION,
        read_only=True,
        sources=sources,
        thresholds={
            "warn_pct": warn_pct,
            "crit_pct": crit_pct,
            "min_free_gib": min_free_gib,
        },
        overall_status=overall_status,
        filesystems=filesystems,
        categories=categories,
        top_consumers=du_entries[:top_n],
        flatpak=flatpak_summary,
        btrfs=btrfs_summary,
        advice=advice,
        findings=findings,
        parse_warnings=parse_warnings,
    )


def render_markdown(report: DiskSpaceReport) -> str:
    """Render a plain-language Markdown report with escaped untrusted fields."""
    lines: list[str] = [
        f"# {_('Disk Space Report')}",
        "",
        f"- **{_('Overall status')}:** `{report.overall_status}`",
        f"- **{_('Mode')}:** {_('Read-only analysis (no files were modified or deleted)')}",
        f"- **{_('Inputs loaded')}:** "
        + ", ".join(k for k, present in report.sources.items() if present),
        "",
    ]

    if report.filesystems:
        lines.extend(
            [
                f"## {_('Filesystems')}",
                "",
                f"| {_('Mount')} | {_('Type')} | {_('Total')} | {_('Used')} | "
                f"{_('Free')} | {_('Used %')} | {_('Status')} |",
                "|---|---|---:|---:|---:|---:|---|",
            ]
        )
        for fs in report.filesystems:
            lines.append(
                f"| {md_escape(fs.mountpoint)} | {md_escape(fs.fstype or '-')} | "
                f"{format_bytes(fs.total_bytes)} | {format_bytes(fs.used_bytes)} | "
                f"{format_bytes(fs.avail_bytes)} | {fs.used_pct:.1f}% | `{fs.status}` |"
            )
        lines.append("")

    if report.categories:
        lines.extend(
            [
                f"## {_('What Is Using Space')}",
                "",
                f"| {_('Category')} | {_('Size')} | {_('Share')} |",
                "|---|---:|---:|",
            ]
        )
        for cat in report.categories:
            lines.append(
                f"| {md_escape(str(cat['label']))} | {format_bytes(int(cat['size_bytes']))} | "
                f"{float(cat['share_pct']):.1f}% |"
            )
        lines.append("")

    if report.top_consumers:
        lines.extend(
            [
                f"## {_('Largest Folders and Paths')}",
                "",
                f"| {_('Path')} | {_('Category')} | {_('Size')} |",
                "|---|---|---:|",
            ]
        )
        for item in report.top_consumers:
            cat_label = _(CATEGORY_LABELS.get(item.category, item.category))
            lines.append(
                f"| {md_escape(item.path)} | {md_escape(cat_label)} | "
                f"{format_bytes(item.size_bytes)} |"
            )
        lines.append("")

    if report.sources.get("flatpak"):
        fp = report.flatpak
        lines.extend(
            [
                f"## {_('Flatpak Apps and Runtimes')}",
                "",
                f"- **{_('Total Flatpak size')}:** {format_bytes(fp['total_bytes'])}",
                f"- **{_('Apps')}:** {fp['app_count']} ({format_bytes(fp['apps_bytes'])})",
                f"- **{_('Runtimes and extensions')}:** "
                f"{fp['runtime_count']} ({format_bytes(fp['runtimes_bytes'])})",
                "",
            ]
        )
        top_apps = fp.get("top_apps") or []
        if top_apps:
            lines.extend(
                [
                    f"| {_('App')} | {_('Application ID')} | {_('Size')} |",
                    "|---|---|---:|",
                ]
            )
            for app in top_apps:
                lines.append(
                    f"| {md_escape(str(app['name']))} | {md_escape(str(app['app_id']))} | "
                    f"{format_bytes(app['size_bytes'])} |"
                )
            lines.append("")

    if report.sources.get("btrfs"):
        bt = report.btrfs
        lines.extend(
            [
                f"## {_('Btrfs and Snapshots')}",
                "",
                f"- **{_('Snapshots detected')}:** {bt['snapshot_count']}",
                f"- **{_('Snapshot exclusive space')}:** "
                f"{format_bytes(bt['snapshot_exclusive_bytes'])}",
            ]
        )
        if bt["device_unallocated_bytes"] is not None:
            lines.append(
                f"- **{_('Device unallocated')}:** {format_bytes(bt['device_unallocated_bytes'])}"
            )
        if bt["metadata_total_bytes"] is not None and bt["metadata_used_bytes"] is not None:
            lines.append(
                f"- **{_('Metadata used')}:** "
                f"{format_bytes(bt['metadata_used_bytes'])} / "
                f"{format_bytes(bt['metadata_total_bytes'])}"
            )
        lines.append("")

    if report.advice:
        lines.extend([f"## {_('What Is Safe to Clean Up')}", ""])
        for item in report.advice:
            badge = {
                "safe": _("SAFE"),
                "caution": _("CAUTION"),
                "do_not_touch": _("DO NOT TOUCH"),
            }.get(item.safety, item.safety.upper())
            reclaim = (
                f" ({_('up to')} {format_bytes(item.reclaimable_bytes)})"
                if item.reclaimable_bytes > 0
                else ""
            )
            lines.append(f"- **[{badge}] {md_escape(item.title)}**{reclaim}")
            lines.append(f"  - {md_escape(item.explanation)}")
            lines.append(f"  - *{_('Next step')}:* {md_escape(item.action)}")
        lines.append("")

    if report.findings:
        lines.extend([f"## {_('Findings')}", ""])
        for finding in report.findings:
            lines.append(
                f"- **[{finding.severity.upper()}] `{finding.code}`:** "
                f"{md_escape(finding.message)} {md_escape(finding.recommendation)}"
            )
        lines.append("")

    if report.parse_warnings:
        lines.extend([f"## {_('Parse Warnings')}", ""])
        for warn in report.parse_warnings:
            lines.append(f"- {md_escape(warn)}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="disk_space_report.py",
        description=_(
            "Read-only plain-language disk space report from du, df, flatpak list, "
            "and btrfs fixtures. Never modifies or deletes files."
        ),
    )
    parser.add_argument(
        "--enable",
        action="store_true",
        help=_("Enable the tool (alternative to VILNA_DISK_SPACE_REPORT=1)."),
    )
    parser.add_argument(
        "--dir",
        type=Path,
        default=None,
        help=_("Directory containing df.txt, du.txt, flatpak.txt, and/or btrfs.txt."),
    )
    parser.add_argument("--df", type=Path, default=None, help=_("Path to recorded df output."))
    parser.add_argument("--du", type=Path, default=None, help=_("Path to recorded du output."))
    parser.add_argument(
        "--flatpak",
        type=Path,
        default=None,
        help=_("Path to recorded flatpak list output."),
    )
    parser.add_argument(
        "--btrfs",
        type=Path,
        default=None,
        help=_("Path to recorded btrfs / snapper output."),
    )
    parser.add_argument(
        "--warn-pct",
        type=float,
        default=DEFAULT_WARN_PCT,
        help=_("Warning threshold for filesystem used percentage (default: 80)."),
    )
    parser.add_argument(
        "--crit-pct",
        type=float,
        default=DEFAULT_CRIT_PCT,
        help=_("Critical threshold for filesystem used percentage (default: 90)."),
    )
    parser.add_argument(
        "--min-free-gib",
        type=float,
        default=DEFAULT_MIN_FREE_GIB,
        help=_("Minimum comfortable free GiB on key mounts (default: 10)."),
    )
    parser.add_argument(
        "--top",
        type=int,
        default=DEFAULT_TOP,
        help=_("Maximum top folders/apps to list (1..100, default: 10)."),
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help=_("Output structured JSON instead of Markdown."),
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help=_("Exit with code 1 on warnings as well as critical findings."),
    )
    return parser


def _is_enabled(args: argparse.Namespace) -> bool:
    if args.enable:
        return True
    return os.environ.get(ENV_FLAG, "").strip().lower() in {"1", "true", "yes", "on"}


def _validate_args(args: argparse.Namespace) -> None:
    if not math.isfinite(args.warn_pct) or not (0.0 < args.warn_pct <= 100.0):
        raise InputError(_("--warn-pct must be a finite number in (0, 100]."))
    if not math.isfinite(args.crit_pct) or not (0.0 < args.crit_pct <= 100.0):
        raise InputError(_("--crit-pct must be a finite number in (0, 100]."))
    if args.warn_pct >= args.crit_pct:
        raise InputError(_("--warn-pct must be strictly less than --crit-pct."))
    if not math.isfinite(args.min_free_gib) or args.min_free_gib < 0.0:
        raise InputError(_("--min-free-gib must be a finite number >= 0."))
    if not (1 <= args.top <= MAX_TOP):
        raise InputError(_("--top must be between 1 and %d.") % MAX_TOP)


def _resolve_input_paths(args: argparse.Namespace) -> dict[str, Path]:
    paths: dict[str, Path] = {}
    if args.dir is not None:
        _check_regular_dir(args.dir)
        for key, filename in DEFAULT_DIR_FILENAMES.items():
            candidate = args.dir / filename
            try:
                os.lstat(os.fspath(candidate))
            except FileNotFoundError:
                continue
            except OSError as exc:
                raise InputError(
                    _("Cannot inspect %s: %s")
                    % (sanitize_text(str(candidate)), exc.strerror or exc)
                ) from exc
            paths[key] = candidate

    for key in ("df", "du", "flatpak", "btrfs"):
        explicit = getattr(args, key)
        if explicit is not None:
            paths[key] = explicit

    if not paths:
        raise InputError(
            _("No input fixtures provided. Use --dir or one of --df, --du, --flatpak, --btrfs.")
        )
    return paths


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2

    if not _is_enabled(args):
        print(
            _("disk_space_report is disabled by default. Set %s=1 or pass --enable.") % ENV_FLAG,
            file=sys.stderr,
        )
        return 2

    try:
        _validate_args(args)
        paths = _resolve_input_paths(args)
        budget = [0]
        texts: dict[str, str | None] = {k: None for k in ("df", "du", "flatpak", "btrfs")}
        for key, path in paths.items():
            texts[key] = read_fixture_text(path, budget)
    except InputError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    report = build_report(
        df_text=texts["df"],
        du_text=texts["du"],
        flatpak_text=texts["flatpak"],
        btrfs_text=texts["btrfs"],
        warn_pct=args.warn_pct,
        crit_pct=args.crit_pct,
        min_free_gib=args.min_free_gib,
        top_n=args.top,
    )

    if args.as_json:
        print(json.dumps(report.to_dict(), indent=2, ensure_ascii=False))
    else:
        print(render_markdown(report), end="")

    if report.overall_status == "critical":
        return 1
    if args.strict and report.overall_status == "warn":
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
