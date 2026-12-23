#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline systemd ``.service`` unit hardening evaluator and report generator.

Evaluates sandboxing and privilege-reduction directives in systemd service units
(and optional ``<unit>.d/*.conf`` drop-ins) without invoking ``systemd-analyze``,
without root privileges, and without network access.

This tool complements ``tools/check_systemd.py`` (which checks unit syntax,
``Exec*`` paths, specifiers, partners, and ``[Install]`` targets) and does not
duplicate its structural checks.

Feature flag (disabled by default):
  Set ``VILNA_UNIT_HARDENING=1`` in the environment or pass ``--enable``.

Exit codes:
  0  Report generated and all configured policy thresholds passed (or disabled).
  1  Policy threshold failed (``--min-score`` or ``--fail-on-unjustified``).
  2  Invalid invocation, unsafe/unreadable input, or malformed exceptions file.
"""

from __future__ import annotations

import argparse
import errno
import json
import os
import re
import stat
import sys
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

sys.dont_write_bytecode = True

ENV_FLAG = "VILNA_UNIT_HARDENING"
TRUE_WORDS = frozenset({"1", "true", "yes", "on"})
FALSE_WORDS = frozenset({"0", "false", "no", "off", ""})

MAX_UNIT_BYTES = 1 * 1024 * 1024  # 1 MiB per unit or drop-in file
MAX_EXCEPTIONS_BYTES = 512 * 1024  # 512 KiB per exceptions TOML file
MAX_UNIT_FILES = 1000
MAX_DROPIN_FILES = 64
MAX_LINES = 20_000

SKIP_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        "__pycache__",
        "node_modules",
        "target",
        "build",
        "dist",
    }
)

# Directives that accumulate values across duplicate lines/drop-ins (an empty
# assignment Key= resets the accumulated list and records explicit emptiness).
LIST_KEYS = frozenset(
    {
        "RestrictAddressFamilies",
        "CapabilityBoundingSet",
        "AmbientCapabilities",
        "SystemCallFilter",
        "IPAddressDeny",
        "IPAddressAllow",
        "ReadWritePaths",
        "ReadOnlyPaths",
        "InaccessiblePaths",
        "BindPaths",
        "BindReadOnlyPaths",
        "TemporaryFileSystem",
    }
)

# BiDi overrides/isolates, zero-width characters, and C0/C1 control characters.
_UNSAFE_CHARS_RE = re.compile(
    r"[\x00-\x1f\x7f-\x9f\u061c\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]"
)
_WS_RE = re.compile(r"\s+")
_SECTION_RE = re.compile(r"^\[([^\[\]\x00-\x1f]+)\]$")
_KEY_RE = re.compile(r"^([A-Za-z][A-Za-z0-9_-]*)\s*=(.*)$")
_OCTAL_UMASK_RE = re.compile(r"^0?([0-7]{3,4})$")


class UnitHardeningError(Exception):
    """Raised when input files or configuration cannot be safely processed."""


@dataclass(frozen=True)
class CheckSpec:
    """Definition of a single systemd hardening check."""

    check_id: str
    directive: str
    domain: str
    weight: int
    recommendation: str


CHECKS: tuple[CheckSpec, ...] = (
    # Privilege & Identity (20)
    CheckSpec(
        "NoNewPrivileges",
        "NoNewPrivileges",
        "Privilege & Identity",
        8,
        "Set NoNewPrivileges=yes",
    ),
    CheckSpec(
        "NonRootUser",
        "User / DynamicUser",
        "Privilege & Identity",
        6,
        "Set User=<non-root> or DynamicUser=yes",
    ),
    CheckSpec(
        "CapabilityBoundingSet",
        "CapabilityBoundingSet",
        "Privilege & Identity",
        4,
        "Set CapabilityBoundingSet= (empty) or minimal capabilities",
    ),
    CheckSpec(
        "UMask",
        "UMask",
        "Privilege & Identity",
        2,
        "Set UMask=0077 or 0027",
    ),
    # Filesystem Isolation (24)
    CheckSpec(
        "ProtectSystem",
        "ProtectSystem",
        "Filesystem Isolation",
        8,
        "Set ProtectSystem=strict",
    ),
    CheckSpec(
        "ProtectHome",
        "ProtectHome",
        "Filesystem Isolation",
        6,
        "Set ProtectHome=yes (or read-only if home read access is needed)",
    ),
    CheckSpec(
        "PrivateTmp",
        "PrivateTmp",
        "Filesystem Isolation",
        5,
        "Set PrivateTmp=yes",
    ),
    CheckSpec(
        "PrivateDevices",
        "PrivateDevices",
        "Filesystem Isolation",
        5,
        "Set PrivateDevices=yes",
    ),
    # Kernel & Hardware Surface (18)
    CheckSpec(
        "ProtectKernelTunables",
        "ProtectKernelTunables",
        "Kernel Surface",
        4,
        "Set ProtectKernelTunables=yes",
    ),
    CheckSpec(
        "ProtectKernelModules",
        "ProtectKernelModules",
        "Kernel Surface",
        4,
        "Set ProtectKernelModules=yes",
    ),
    CheckSpec(
        "ProtectControlGroups",
        "ProtectControlGroups",
        "Kernel Surface",
        4,
        "Set ProtectControlGroups=yes",
    ),
    CheckSpec(
        "ProtectKernelLogs",
        "ProtectKernelLogs",
        "Kernel Surface",
        2,
        "Set ProtectKernelLogs=yes",
    ),
    CheckSpec(
        "ProtectClock",
        "ProtectClock",
        "Kernel Surface",
        2,
        "Set ProtectClock=yes",
    ),
    CheckSpec(
        "ProtectHostname",
        "ProtectHostname",
        "Kernel Surface",
        2,
        "Set ProtectHostname=yes",
    ),
    # Process & Syscall Hardening (24)
    CheckSpec(
        "RestrictNamespaces",
        "RestrictNamespaces",
        "Process & Syscalls",
        4,
        "Set RestrictNamespaces=yes",
    ),
    CheckSpec(
        "RestrictSUIDSGID",
        "RestrictSUIDSGID",
        "Process & Syscalls",
        4,
        "Set RestrictSUIDSGID=yes",
    ),
    CheckSpec(
        "RestrictRealtime",
        "RestrictRealtime",
        "Process & Syscalls",
        3,
        "Set RestrictRealtime=yes",
    ),
    CheckSpec(
        "LockPersonality",
        "LockPersonality",
        "Process & Syscalls",
        3,
        "Set LockPersonality=yes",
    ),
    CheckSpec(
        "MemoryDenyWriteExecute",
        "MemoryDenyWriteExecute",
        "Process & Syscalls",
        3,
        "Set MemoryDenyWriteExecute=yes",
    ),
    CheckSpec(
        "SystemCallFilter",
        "SystemCallFilter",
        "Process & Syscalls",
        4,
        "Set SystemCallFilter=@system-service (and ~@privileged @resources)",
    ),
    CheckSpec(
        "SystemCallArchitectures",
        "SystemCallArchitectures",
        "Process & Syscalls",
        3,
        "Set SystemCallArchitectures=native",
    ),
    # Network Isolation (14)
    CheckSpec(
        "RestrictAddressFamilies",
        "RestrictAddressFamilies",
        "Network Isolation",
        8,
        "Set RestrictAddressFamilies=none or AF_UNIX (minimal set)",
    ),
    CheckSpec(
        "NetworkIsolation",
        "PrivateNetwork / IPAddressDeny",
        "Network Isolation",
        6,
        "Set PrivateNetwork=yes or IPAddressDeny=any",
    ),
)

CHECK_IDS: frozenset[str] = frozenset(spec.check_id for spec in CHECKS)
TOTAL_WEIGHT: int = sum(spec.weight for spec in CHECKS)


@dataclass
class ParsedService:
    """Parsed systemd ``.service`` directives after applying drop-ins."""

    path: str
    scalars: dict[str, str] = field(default_factory=dict)
    lists: dict[str, list[str]] = field(default_factory=dict)
    explicitly_empty: set[str] = field(default_factory=set)
    unit_meta: dict[str, list[str]] = field(default_factory=dict)
    install_meta: dict[str, list[str]] = field(default_factory=dict)
    dropins: list[str] = field(default_factory=list)
    has_service_section: bool = False

    @property
    def is_user_session_unit(self) -> bool:
        """Heuristic: true if the unit targets a user graphical/default session."""
        targets = (
            self.unit_meta.get("PartOf", [])
            + self.unit_meta.get("After", [])
            + self.install_meta.get("WantedBy", [])
            + self.install_meta.get("RequiredBy", [])
        )
        for item in targets:
            tokens = item.split()
            if any(t in ("graphical-session.target", "default.target") for t in tokens):
                return True
        return "ConditionUser" in self.unit_meta


@dataclass(frozen=True)
class CheckResult:
    """Evaluation outcome for one check on one service unit."""

    check_id: str
    directive: str
    domain: str
    weight: int
    earned: int
    status: str  # "pass" | "partial" | "fail" | "waived"
    observed: str
    detail: str
    justification: str = ""


@dataclass(frozen=True)
class UnitReport:
    """Hardening evaluation summary for a single ``.service`` unit."""

    path: str
    scope: str  # "system" | "user-session"
    service_type: str
    dropins: tuple[str, ...]
    checks: tuple[CheckResult, ...]
    raw_score: int
    effective_score: int
    grade: str
    effective_grade: str
    passed: int
    partial: int
    failed: int
    waived: int
    read_write_paths: tuple[str, ...]
    inaccessible_paths: tuple[str, ...]
    protect_proc: str


def sanitize_text(text: str, *, max_len: int = 240) -> str:
    """Remove BiDi/control/zero-width characters and normalize whitespace."""
    cleaned = _UNSAFE_CHARS_RE.sub("", text)
    cleaned = _WS_RE.sub(" ", cleaned).strip()
    if len(cleaned) > max_len:
        return cleaned[: max_len - 1] + "..."
    return cleaned


def sanitize_md(text: str, *, max_len: int = 240) -> str:
    """Sanitize untrusted text for safe inclusion inside Markdown tables/inline text."""
    cleaned = sanitize_text(text, max_len=max_len)
    for ch in ("\\", "|", "`", "<", ">", "[", "]"):
        cleaned = cleaned.replace(ch, "\\" + ch)
    return cleaned


def is_flag_enabled(env: Mapping[str, str] | None = None) -> bool:
    """Return True if ``VILNA_UNIT_HARDENING`` is set to a truthy value."""
    source = os.environ if env is None else env
    raw = source.get(ENV_FLAG, "").strip().lower()
    return raw in TRUE_WORDS


def read_regular_utf8(path: Path, *, max_bytes: int) -> str:
    """Safely read a regular UTF-8 file without following symlinks and within size limits."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(path), flags)
    except OSError as err:
        if err.errno == errno.ELOOP:
            raise UnitHardeningError(f"refusing to follow symlink: {path}") from err
        raise UnitHardeningError(f"cannot open {path}: {err.strerror or err}") from err
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise UnitHardeningError(f"not a regular file: {path}")
        if st.st_size > max_bytes:
            raise UnitHardeningError(
                f"file exceeds size limit ({st.st_size} > {max_bytes} bytes): {path}"
            )
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, min(65536, max_bytes - total + 1))
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise UnitHardeningError(f"file exceeds size limit ({max_bytes} bytes): {path}")
            chunks.append(chunk)
        raw = b"".join(chunks)
    finally:
        os.close(fd)
    if b"\x00" in raw:
        raise UnitHardeningError(f"binary NUL byte in text file: {path}")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as err:
        raise UnitHardeningError(f"invalid UTF-8 in {path}: {err}") from err


def _logical_lines(text: str, *, source: str) -> list[str]:
    """Join systemd backslash line continuations and strip comments/blank lines."""
    raw_lines = text.removeprefix("\ufeff").splitlines()
    if len(raw_lines) > MAX_LINES:
        raise UnitHardeningError(
            f"file exceeds line limit ({len(raw_lines)} > {MAX_LINES}): {source}"
        )
    out: list[str] = []
    pending: str | None = None
    for raw in raw_lines:
        stripped = raw.strip()
        if pending is None:
            if not stripped or stripped[0] in "#;":
                continue
            current = stripped
        else:
            if stripped.startswith(("#", ";")):
                # systemd ignores comment lines inside a backslash continuation
                continue
            if not stripped:
                out.append(pending)
                pending = None
                continue
            current = pending[:-1].rstrip() + " " + stripped
        if current.endswith("\\"):
            pending = current
        else:
            out.append(current)
            pending = None
    if pending is not None:
        out.append(pending[:-1].rstrip())
    return out


def apply_unit_text(parsed: ParsedService, text: str, *, source: str) -> None:
    """Parse one unit or drop-in file text and merge into ``parsed`` per systemd semantics."""
    section: str | None = None
    for line in _logical_lines(text, source=source):
        sec_match = _SECTION_RE.match(line)
        if sec_match:
            section = sec_match.group(1).strip()
            if section == "Service":
                parsed.has_service_section = True
            continue
        key_match = _KEY_RE.match(line)
        if not key_match or section is None:
            continue
        key = key_match.group(1)
        val = key_match.group(2).strip()
        if section == "Unit":
            parsed.unit_meta.setdefault(key, []).append(val)
            continue
        if section == "Install":
            parsed.install_meta.setdefault(key, []).append(val)
            continue
        if section != "Service":
            continue
        if key in LIST_KEYS:
            if val == "":
                parsed.lists[key] = []
                parsed.explicitly_empty.add(key)
            else:
                parsed.explicitly_empty.discard(key)
                parsed.lists.setdefault(key, []).append(val)
        else:
            if val == "":
                parsed.scalars.pop(key, None)
            else:
                parsed.scalars[key] = val


def parse_unit_text(path: str, text: str) -> ParsedService:
    """Parse a standalone ``.service`` unit from text."""
    parsed = ParsedService(path=path)
    apply_unit_text(parsed, text, source=path)
    return parsed


def load_service_unit(unit_path: Path, *, root: Path | None = None) -> ParsedService:
    """Load a ``.service`` file and any lexicographical ``<unit>.d/*.conf`` drop-ins."""
    if root is not None:
        try:
            rel_path = unit_path.resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            rel_path = unit_path.as_posix()
    else:
        rel_path = unit_path.as_posix()

    text = read_regular_utf8(unit_path, max_bytes=MAX_UNIT_BYTES)
    parsed = ParsedService(path=rel_path)
    apply_unit_text(parsed, text, source=rel_path)

    dropin_dir = unit_path.parent / f"{unit_path.name}.d"
    try:
        dir_st = os.lstat(dropin_dir)
    except OSError:
        dir_st = None
    if dir_st is not None and stat.S_ISDIR(dir_st.st_mode) and not stat.S_ISLNK(dir_st.st_mode):
        conf_files = sorted(p for p in dropin_dir.iterdir() if p.name.endswith(".conf"))
        if len(conf_files) > MAX_DROPIN_FILES:
            raise UnitHardeningError(
                f"too many drop-in files ({len(conf_files)} > {MAX_DROPIN_FILES}): {dropin_dir}"
            )
        for conf in conf_files:
            conf_text = read_regular_utf8(conf, max_bytes=MAX_UNIT_BYTES)
            conf_rel = (
                conf.resolve().relative_to(root.resolve()).as_posix()
                if root is not None
                else conf.as_posix()
            )
            apply_unit_text(parsed, conf_text, source=conf_rel)
            parsed.dropins.append(conf.name)
    return parsed


def discover_service_units(root: Path, *, max_files: int = MAX_UNIT_FILES) -> list[Path]:
    """Recursively discover regular ``*.service`` files under ``root`` (no symlinks)."""
    if not root.exists():
        raise UnitHardeningError(f"root directory does not exist: {root}")
    if root.is_symlink() or not root.is_dir():
        raise UnitHardeningError(f"root path is not a regular directory: {root}")

    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(
            d
            for d in dirnames
            if d not in SKIP_DIRS and not os.path.islink(os.path.join(dirpath, d))
        )
        for name in sorted(filenames):
            if not name.endswith(".service"):
                continue
            full = Path(dirpath) / name
            try:
                st = os.lstat(full)
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            found.append(full)
            if len(found) > max_files:
                raise UnitHardeningError(
                    f"unit file count exceeds limit ({max_files}) under {root}"
                )
    return found


def load_exceptions(path: Path) -> dict[str, dict[str, str]]:
    """Load and validate an exceptions TOML file.

    Schema::

        [exceptions."path/to/unit.service"]
        PrivateDevices = "Needs /dev/dri/renderD* for Vulkan."
    """
    text = read_regular_utf8(path, max_bytes=MAX_EXCEPTIONS_BYTES)
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as err:
        raise UnitHardeningError(f"invalid TOML in exceptions file {path}: {err}") from err
    if not isinstance(data, dict):
        raise UnitHardeningError(f"exceptions file must contain a TOML table: {path}")
    raw_exc = data.get("exceptions", {})
    if not isinstance(raw_exc, dict):
        raise UnitHardeningError(f"[exceptions] must be a table in {path}")
    result: dict[str, dict[str, str]] = {}
    for unit_key, checks in raw_exc.items():
        if not isinstance(unit_key, str) or not unit_key.strip():
            raise UnitHardeningError(f"invalid unit key in exceptions file: {unit_key!r}")
        if not isinstance(checks, dict):
            raise UnitHardeningError(f"exceptions for {unit_key!r} must be a table")
        unit_map: dict[str, str] = {}
        for check_id, reason in checks.items():
            if check_id not in CHECK_IDS:
                raise UnitHardeningError(
                    f"unknown check_id {check_id!r} in exceptions for {unit_key!r}"
                )
            if not isinstance(reason, str) or not sanitize_text(reason):
                raise UnitHardeningError(
                    f"justification for {unit_key!r}.{check_id} must be a non-empty string"
                )
            unit_map[check_id] = sanitize_text(reason, max_len=240)
        result[unit_key.replace("\\", "/")] = unit_map
    return result


def _is_true(value: str | None) -> bool:
    return value is not None and value.strip().lower() in TRUE_WORDS


def _grade(score: int) -> str:
    if score >= 90:
        return "A"
    if score >= 75:
        return "B"
    if score >= 55:
        return "C"
    if score >= 35:
        return "D"
    return "F"


def _eval_bool(spec: CheckSpec, value: str | None) -> CheckResult:
    if _is_true(value):
        return CheckResult(
            spec.check_id,
            spec.directive,
            spec.domain,
            spec.weight,
            spec.weight,
            "pass",
            sanitize_text(value or ""),
            "enabled",
        )
    obs = sanitize_text(value) if value is not None else "unset"
    return CheckResult(
        spec.check_id,
        spec.directive,
        spec.domain,
        spec.weight,
        0,
        "fail",
        obs,
        spec.recommendation,
    )


def _eval_non_root(spec: CheckSpec, parsed: ParsedService) -> CheckResult:
    dyn = parsed.scalars.get("DynamicUser")
    user = parsed.scalars.get("User")
    if _is_true(dyn):
        return CheckResult(
            spec.check_id,
            spec.directive,
            spec.domain,
            spec.weight,
            spec.weight,
            "pass",
            f"DynamicUser={sanitize_text(dyn or '')}",
            "ephemeral unprivileged user",
        )
    if user is not None:
        clean_user = sanitize_text(user)
        if clean_user.lower() not in ("root", "0", ""):
            return CheckResult(
                spec.check_id,
                spec.directive,
                spec.domain,
                spec.weight,
                spec.weight,
                "pass",
                f"User={clean_user}",
                "dedicated non-root user",
            )
        return CheckResult(
            spec.check_id,
            spec.directive,
            spec.domain,
            spec.weight,
            0,
            "fail",
            f"User={clean_user}",
            spec.recommendation,
        )
    return CheckResult(
        spec.check_id,
        spec.directive,
        spec.domain,
        spec.weight,
        0,
        "fail",
        "unset (defaults to root for system units)",
        spec.recommendation,
    )


def _eval_capabilities(spec: CheckSpec, parsed: ParsedService) -> CheckResult:
    key = "CapabilityBoundingSet"
    if key in parsed.explicitly_empty:
        return CheckResult(
            spec.check_id,
            spec.directive,
            spec.domain,
            spec.weight,
            spec.weight,
            "pass",
            "(empty)",
            "all capabilities dropped",
        )
    vals = parsed.lists.get(key, [])
    if vals:
        joined = sanitize_text(" ".join(vals))
        return CheckResult(
            spec.check_id,
            spec.directive,
            spec.domain,
            spec.weight,
            spec.weight // 2,
            "partial",
            joined,
            "capabilities restricted but not empty",
        )
    return CheckResult(
        spec.check_id,
        spec.directive,
        spec.domain,
        spec.weight,
        0,
        "fail",
        "unset",
        spec.recommendation,
    )


def _eval_umask(spec: CheckSpec, parsed: ParsedService) -> CheckResult:
    raw = parsed.scalars.get("UMask")
    if raw is None:
        return CheckResult(
            spec.check_id,
            spec.directive,
            spec.domain,
            spec.weight,
            0,
            "fail",
            "unset",
            spec.recommendation,
        )
    clean = sanitize_text(raw)
    match = _OCTAL_UMASK_RE.match(clean)
    if not match:
        return CheckResult(
            spec.check_id,
            spec.directive,
            spec.domain,
            spec.weight,
            0,
            "fail",
            clean,
            "invalid octal UMask; set UMask=0077 or 0027",
        )
    mode = int(match.group(1), 8)
    world_bits = mode & 0o007
    group_write = bool(mode & 0o020)
    if world_bits == 0o007 and group_write:
        return CheckResult(
            spec.check_id,
            spec.directive,
            spec.domain,
            spec.weight,
            spec.weight,
            "pass",
            clean,
            "denies world access and group write",
        )
    if world_bits >= 0o002:
        return CheckResult(
            spec.check_id,
            spec.directive,
            spec.domain,
            spec.weight,
            1,
            "partial",
            clean,
            "restrictive but allows world read/exec; prefer 0077 or 0027",
        )
    return CheckResult(
        spec.check_id,
        spec.directive,
        spec.domain,
        spec.weight,
        0,
        "fail",
        clean,
        spec.recommendation,
    )


def _eval_protect_system(spec: CheckSpec, parsed: ParsedService) -> CheckResult:
    raw = parsed.scalars.get("ProtectSystem")
    if raw is None:
        return CheckResult(
            spec.check_id,
            spec.directive,
            spec.domain,
            spec.weight,
            0,
            "fail",
            "unset",
            spec.recommendation,
        )
    low = raw.strip().lower()
    if low == "strict":
        return CheckResult(
            spec.check_id,
            spec.directive,
            spec.domain,
            spec.weight,
            spec.weight,
            "pass",
            "strict",
            "entire filesystem mounted read-only except explicit paths",
        )
    if low == "full":
        return CheckResult(
            spec.check_id,
            spec.directive,
            spec.domain,
            spec.weight,
            5,
            "partial",
            "full",
            "consider upgrading ProtectSystem=full to strict",
        )
    if low in TRUE_WORDS:
        return CheckResult(
            spec.check_id,
            spec.directive,
            spec.domain,
            spec.weight,
            3,
            "partial",
            sanitize_text(raw),
            "consider upgrading ProtectSystem=yes to strict",
        )
    return CheckResult(
        spec.check_id,
        spec.directive,
        spec.domain,
        spec.weight,
        0,
        "fail",
        sanitize_text(raw),
        spec.recommendation,
    )


def _eval_protect_home(spec: CheckSpec, parsed: ParsedService) -> CheckResult:
    raw = parsed.scalars.get("ProtectHome")
    if raw is None:
        return CheckResult(
            spec.check_id,
            spec.directive,
            spec.domain,
            spec.weight,
            0,
            "fail",
            "unset",
            spec.recommendation,
        )
    low = raw.strip().lower()
    if low in TRUE_WORDS or low == "tmpfs":
        return CheckResult(
            spec.check_id,
            spec.directive,
            spec.domain,
            spec.weight,
            spec.weight,
            "pass",
            sanitize_text(raw),
            "home directories inaccessible",
        )
    if low == "read-only":
        return CheckResult(
            spec.check_id,
            spec.directive,
            spec.domain,
            spec.weight,
            4,
            "partial",
            "read-only",
            "home directories mounted read-only",
        )
    return CheckResult(
        spec.check_id,
        spec.directive,
        spec.domain,
        spec.weight,
        0,
        "fail",
        sanitize_text(raw),
        spec.recommendation,
    )


def _eval_restrict_namespaces(spec: CheckSpec, parsed: ParsedService) -> CheckResult:
    raw = parsed.scalars.get("RestrictNamespaces")
    if raw is None:
        return CheckResult(
            spec.check_id,
            spec.directive,
            spec.domain,
            spec.weight,
            0,
            "fail",
            "unset",
            spec.recommendation,
        )
    low = raw.strip().lower()
    if low in TRUE_WORDS:
        return CheckResult(
            spec.check_id,
            spec.directive,
            spec.domain,
            spec.weight,
            spec.weight,
            "pass",
            sanitize_text(raw),
            "all namespace creation blocked",
        )
    if low in FALSE_WORDS:
        return CheckResult(
            spec.check_id,
            spec.directive,
            spec.domain,
            spec.weight,
            0,
            "fail",
            sanitize_text(raw),
            spec.recommendation,
        )
    return CheckResult(
        spec.check_id,
        spec.directive,
        spec.domain,
        spec.weight,
        spec.weight // 2,
        "partial",
        sanitize_text(raw),
        "partial namespace restriction",
    )


def _eval_syscall_filter(spec: CheckSpec, parsed: ParsedService) -> CheckResult:
    vals = parsed.lists.get("SystemCallFilter", [])
    if not vals:
        return CheckResult(
            spec.check_id,
            spec.directive,
            spec.domain,
            spec.weight,
            0,
            "fail",
            "unset",
            spec.recommendation,
        )
    joined = sanitize_text(" ".join(vals))
    tokens = set(joined.split())
    if "@system-service" in tokens:
        return CheckResult(
            spec.check_id,
            spec.directive,
            spec.domain,
            spec.weight,
            spec.weight,
            "pass",
            joined,
            "seccomp allowlist with @system-service",
        )
    return CheckResult(
        spec.check_id,
        spec.directive,
        spec.domain,
        spec.weight,
        spec.weight // 2,
        "partial",
        joined,
        "custom seccomp filter without @system-service allowlist",
    )


def _eval_syscall_arch(spec: CheckSpec, parsed: ParsedService) -> CheckResult:
    raw = parsed.scalars.get("SystemCallArchitectures")
    if raw is None:
        return CheckResult(
            spec.check_id,
            spec.directive,
            spec.domain,
            spec.weight,
            0,
            "fail",
            "unset",
            spec.recommendation,
        )
    clean = sanitize_text(raw)
    if clean.lower() == "native":
        return CheckResult(
            spec.check_id,
            spec.directive,
            spec.domain,
            spec.weight,
            spec.weight,
            "pass",
            "native",
            "restricted to native syscall ABI",
        )
    return CheckResult(
        spec.check_id,
        spec.directive,
        spec.domain,
        spec.weight,
        1,
        "partial",
        clean,
        "prefer SystemCallArchitectures=native",
    )


def _eval_address_families(spec: CheckSpec, parsed: ParsedService) -> CheckResult:
    vals = parsed.lists.get("RestrictAddressFamilies", [])
    if not vals:
        return CheckResult(
            spec.check_id,
            spec.directive,
            spec.domain,
            spec.weight,
            0,
            "fail",
            "unset",
            spec.recommendation,
        )
    joined = sanitize_text(" ".join(vals))
    tokens = [t.upper() for t in joined.split()]
    if tokens == ["NONE"]:
        return CheckResult(
            spec.check_id,
            spec.directive,
            spec.domain,
            spec.weight,
            spec.weight,
            "pass",
            "none",
            "all socket address families blocked",
        )
    if any(t.startswith("~") for t in tokens):
        return CheckResult(
            spec.check_id,
            spec.directive,
            spec.domain,
            spec.weight,
            4,
            "partial",
            joined,
            "denylist used; prefer explicit allowlist",
        )
    local_only = {"AF_UNIX", "AF_NETLINK"}
    if set(tokens).issubset(local_only):
        return CheckResult(
            spec.check_id,
            spec.directive,
            spec.domain,
            spec.weight,
            spec.weight,
            "pass",
            joined,
            "local-only address families",
        )
    return CheckResult(
        spec.check_id,
        spec.directive,
        spec.domain,
        spec.weight,
        5,
        "partial",
        joined,
        "network address families allowed (verify necessity)",
    )


def _eval_network_isolation(spec: CheckSpec, parsed: ParsedService) -> CheckResult:
    priv_net = parsed.scalars.get("PrivateNetwork")
    if _is_true(priv_net):
        return CheckResult(
            spec.check_id,
            spec.directive,
            spec.domain,
            spec.weight,
            spec.weight,
            "pass",
            f"PrivateNetwork={sanitize_text(priv_net or '')}",
            "isolated network namespace",
        )
    deny_vals = parsed.lists.get("IPAddressDeny", [])
    if deny_vals:
        joined = sanitize_text(" ".join(deny_vals))
        tokens = [t.lower() for t in joined.split()]
        if "any" in tokens:
            allow_vals = parsed.lists.get("IPAddressAllow", [])
            obs = f"IPAddressDeny={joined}"
            if allow_vals:
                obs += f"; IPAddressAllow={sanitize_text(' '.join(allow_vals))}"
            return CheckResult(
                spec.check_id,
                spec.directive,
                spec.domain,
                spec.weight,
                spec.weight,
                "pass",
                obs,
                "default-deny IP firewall",
            )
        return CheckResult(
            spec.check_id,
            spec.directive,
            spec.domain,
            spec.weight,
            spec.weight // 2,
            "partial",
            f"IPAddressDeny={joined}",
            "partial IP deny list; prefer PrivateNetwork=yes or IPAddressDeny=any",
        )
    return CheckResult(
        spec.check_id,
        spec.directive,
        spec.domain,
        spec.weight,
        0,
        "fail",
        "unset",
        spec.recommendation,
    )


def evaluate_unit(
    parsed: ParsedService,
    exceptions: Mapping[str, Mapping[str, str]] | None = None,
) -> UnitReport:
    """Evaluate all hardening checks for ``parsed`` and apply any matching exceptions."""
    exc_map: dict[str, str] = {}
    if exceptions:
        base = os.path.basename(parsed.path)
        if base in exceptions:
            exc_map.update(exceptions[base])
        if parsed.path in exceptions:
            exc_map.update(exceptions[parsed.path])

    results: list[CheckResult] = []
    for spec in CHECKS:
        cid = spec.check_id
        if cid == "NonRootUser":
            res = _eval_non_root(spec, parsed)
        elif cid == "CapabilityBoundingSet":
            res = _eval_capabilities(spec, parsed)
        elif cid == "UMask":
            res = _eval_umask(spec, parsed)
        elif cid == "ProtectSystem":
            res = _eval_protect_system(spec, parsed)
        elif cid == "ProtectHome":
            res = _eval_protect_home(spec, parsed)
        elif cid == "RestrictNamespaces":
            res = _eval_restrict_namespaces(spec, parsed)
        elif cid == "SystemCallFilter":
            res = _eval_syscall_filter(spec, parsed)
        elif cid == "SystemCallArchitectures":
            res = _eval_syscall_arch(spec, parsed)
        elif cid == "RestrictAddressFamilies":
            res = _eval_address_families(spec, parsed)
        elif cid == "NetworkIsolation":
            res = _eval_network_isolation(spec, parsed)
        else:
            res = _eval_bool(spec, parsed.scalars.get(cid))

        if res.status in ("fail", "partial") and cid in exc_map:
            res = CheckResult(
                check_id=res.check_id,
                directive=res.directive,
                domain=res.domain,
                weight=res.weight,
                earned=res.earned,
                status="waived",
                observed=res.observed,
                detail=res.detail,
                justification=exc_map[cid],
            )
        results.append(res)

    raw_score = sum(r.earned for r in results)
    effective_score = sum(r.weight if r.status == "waived" else r.earned for r in results)
    passed = sum(1 for r in results if r.status == "pass")
    partial = sum(1 for r in results if r.status == "partial")
    failed = sum(1 for r in results if r.status == "fail")
    waived = sum(1 for r in results if r.status == "waived")

    rw_paths = tuple(
        sanitize_text(p) for item in parsed.lists.get("ReadWritePaths", []) for p in item.split()
    )
    inacc_paths = tuple(
        sanitize_text(p) for item in parsed.lists.get("InaccessiblePaths", []) for p in item.split()
    )
    protect_proc = sanitize_text(parsed.scalars.get("ProtectProc", ""))

    return UnitReport(
        path=sanitize_text(parsed.path),
        scope="user-session" if parsed.is_user_session_unit else "system",
        service_type=sanitize_text(parsed.scalars.get("Type", "simple")),
        dropins=tuple(sanitize_text(d) for d in parsed.dropins),
        checks=tuple(results),
        raw_score=raw_score,
        effective_score=effective_score,
        grade=_grade(raw_score),
        effective_grade=_grade(effective_score),
        passed=passed,
        partial=partial,
        failed=failed,
        waived=waived,
        read_write_paths=rw_paths,
        inaccessible_paths=inacc_paths,
        protect_proc=protect_proc,
    )


def render_markdown(reports: Sequence[UnitReport]) -> str:
    """Render a sanitized Markdown hardening report for ``reports``."""
    total = len(reports)
    avg_raw = sum(r.raw_score for r in reports) / total if total else 0.0
    avg_eff = sum(r.effective_score for r in reports) / total if total else 0.0
    grade_counts: dict[str, int] = {g: 0 for g in ("A", "B", "C", "D", "F")}
    for rep in reports:
        grade_counts[rep.effective_grade] += 1
    total_failed = sum(r.failed for r in reports)
    total_waived = sum(r.waived for r in reports)

    lines: list[str] = [
        "# Systemd Service Unit Hardening Report",
        "",
        f"- **Units analysed:** {total}",
        f"- **Average raw score:** {avg_raw:.1f} / {TOTAL_WEIGHT}",
        f"- **Average effective score (with exceptions):** {avg_eff:.1f} / {TOTAL_WEIGHT}",
        (
            "- **Effective grade distribution:** "
            + ", ".join(f"{g}: {grade_counts[g]}" for g in ("A", "B", "C", "D", "F"))
        ),
        f"- **Unjustified failed checks:** {total_failed}",
        f"- **Justified exceptions (waived):** {total_waived}",
        "",
        "## Summary Table",
        "",
        "| Unit | Scope | Raw | Effective | Grade | Pass | Partial | Fail | Waived |",
        "| --- | --- | ---: | ---: | :---: | ---: | ---: | ---: | ---: |",
    ]
    for rep in sorted(reports, key=lambda r: (r.effective_score, r.raw_score, r.path)):
        lines.append(
            f"| `{sanitize_md(rep.path)}` | {rep.scope} | {rep.raw_score} | "
            f"{rep.effective_score} | {rep.effective_grade} | {rep.passed} | "
            f"{rep.partial} | {rep.failed} | {rep.waived} |"
        )

    lines.extend(["", "## Per-Unit Gaps & Justifications", ""])
    for rep in sorted(reports, key=lambda r: (r.effective_score, r.raw_score, r.path)):
        gaps = [c for c in rep.checks if c.status in ("fail", "partial")]
        waivers = [c for c in rep.checks if c.status == "waived"]
        if not gaps and not waivers:
            continue
        lines.append(
            f"### `{sanitize_md(rep.path)}` "
            f"(raw {rep.raw_score}/{TOTAL_WEIGHT} [{rep.grade}], "
            f"effective {rep.effective_score}/{TOTAL_WEIGHT} [{rep.effective_grade}], "
            f"scope: {rep.scope}, Type={sanitize_md(rep.service_type)})"
        )
        if rep.dropins:
            lines.append(f"- Drop-ins applied: {', '.join(sanitize_md(d) for d in rep.dropins)}")
        if rep.read_write_paths:
            lines.append(
                f"- `ReadWritePaths`: {', '.join(sanitize_md(p) for p in rep.read_write_paths)}"
            )
        if gaps:
            lines.append("- **Unjustified gaps:**")
            for c in gaps:
                tag = "FAIL" if c.status == "fail" else "PARTIAL"
                lines.append(
                    f"  - [{tag}] `{sanitize_md(c.check_id)}` "
                    f"(observed: `{sanitize_md(c.observed)}`, {c.earned}/{c.weight} pts) "
                    f"— {sanitize_md(c.detail)}"
                )
        if waivers:
            lines.append("- **Justified exceptions:**")
            for c in waivers:
                lines.append(
                    f"  - [WAIVED] `{sanitize_md(c.check_id)}` "
                    f"(observed: `{sanitize_md(c.observed)}`) "
                    f"— {sanitize_md(c.justification)}"
                )
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def render_json(reports: Sequence[UnitReport]) -> str:
    """Render a structured JSON hardening report."""
    total = len(reports)
    payload = {
        "schema_version": 1,
        "max_score": TOTAL_WEIGHT,
        "summary": {
            "units": total,
            "average_raw_score": round(sum(r.raw_score for r in reports) / total, 2)
            if total
            else 0.0,
            "average_effective_score": round(sum(r.effective_score for r in reports) / total, 2)
            if total
            else 0.0,
            "unjustified_failures": sum(r.failed for r in reports),
            "waived": sum(r.waived for r in reports),
        },
        "units": [
            {
                "path": rep.path,
                "scope": rep.scope,
                "service_type": rep.service_type,
                "dropins": list(rep.dropins),
                "raw_score": rep.raw_score,
                "effective_score": rep.effective_score,
                "grade": rep.grade,
                "effective_grade": rep.effective_grade,
                "passed": rep.passed,
                "partial": rep.partial,
                "failed": rep.failed,
                "waived": rep.waived,
                "read_write_paths": list(rep.read_write_paths),
                "inaccessible_paths": list(rep.inaccessible_paths),
                "protect_proc": rep.protect_proc,
                "checks": [
                    {
                        "check_id": c.check_id,
                        "directive": c.directive,
                        "domain": c.domain,
                        "weight": c.weight,
                        "earned": c.earned,
                        "status": c.status,
                        "observed": c.observed,
                        "detail": c.detail,
                        "justification": c.justification,
                    }
                    for c in rep.checks
                ],
            }
            for rep in sorted(reports, key=lambda r: (r.effective_score, r.raw_score, r.path))
        ],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="unit_hardening.py",
        description=(
            "Offline systemd .service unit hardening evaluator and report generator. "
            f"Disabled by default; pass --enable or set {ENV_FLAG}=1."
        ),
    )
    parser.add_argument(
        "--enable",
        action="store_true",
        help=f"Enable execution (alternative to setting {ENV_FLAG}=1).",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parent.parent,
        help="Repository root directory to scan when no explicit unit paths are given.",
    )
    parser.add_argument(
        "--exceptions",
        type=Path,
        default=None,
        help="Optional TOML file with justified hardening exceptions per unit.",
    )
    parser.add_argument(
        "--format",
        choices=("markdown", "json"),
        default="markdown",
        help="Output report format (default: markdown).",
    )
    parser.add_argument(
        "--min-score",
        type=int,
        default=None,
        help=f"Fail with exit code 1 if any unit's effective score is below N (0..{TOTAL_WEIGHT}).",
    )
    parser.add_argument(
        "--fail-on-unjustified",
        action="store_true",
        help="Fail with exit code 1 if any unit has an unjustified failed check.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Write the report to this file instead of stdout.",
    )
    parser.add_argument(
        "units",
        nargs="*",
        type=Path,
        help="Optional explicit .service unit file paths (otherwise scans --root).",
    )
    return parser


def main(argv: Sequence[str] | None = None, *, env: Mapping[str, str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.min_score is not None and not (0 <= args.min_score <= TOTAL_WEIGHT):
        print(
            f"error: --min-score must be between 0 and {TOTAL_WEIGHT}",
            file=sys.stderr,
        )
        return 2

    if not args.enable and not is_flag_enabled(env):
        print(
            f"unit_hardening: disabled by default (set {ENV_FLAG}=1 or pass --enable)",
            file=sys.stderr,
        )
        return 0

    try:
        exceptions = load_exceptions(args.exceptions) if args.exceptions is not None else {}
        if args.units:
            if len(args.units) > MAX_UNIT_FILES:
                raise UnitHardeningError(f"too many unit arguments (> {MAX_UNIT_FILES})")
            unit_paths = list(args.units)
            root_for_rel = args.root if args.root.is_dir() else None
        else:
            unit_paths = discover_service_units(args.root)
            root_for_rel = args.root
        if not unit_paths:
            raise UnitHardeningError("no .service unit files found")
        reports = [
            evaluate_unit(load_service_unit(p, root=root_for_rel), exceptions) for p in unit_paths
        ]
    except UnitHardeningError as err:
        print(f"error: {sanitize_text(str(err))}", file=sys.stderr)
        return 2

    output_text = render_json(reports) if args.format == "json" else render_markdown(reports)

    if args.output is not None:
        try:
            flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
            fd = os.open(str(args.output), flags, 0o644)
            try:
                st = os.fstat(fd)
                if not stat.S_ISREG(st.st_mode):
                    raise UnitHardeningError(f"output path is not a regular file: {args.output}")
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    fd = -1
                    handle.write(output_text)
            finally:
                if fd >= 0:
                    os.close(fd)
        except OSError as err:
            if err.errno == errno.ELOOP:
                msg = f"refusing to write through symlink: {args.output}"
            else:
                msg = f"cannot write output: {err.strerror or err}"
            print(f"error: {sanitize_text(msg)}", file=sys.stderr)
            return 2
        except UnitHardeningError as err:
            print(f"error: {sanitize_text(str(err))}", file=sys.stderr)
            return 2
    else:
        sys.stdout.write(output_text)

    policy_failed = False
    if args.min_score is not None and any(r.effective_score < args.min_score for r in reports):
        policy_failed = True
    if args.fail_on_unjustified and any(r.failed > 0 for r in reports):
        policy_failed = True
    return 1 if policy_failed else 0


if __name__ == "__main__":
    sys.exit(main())
