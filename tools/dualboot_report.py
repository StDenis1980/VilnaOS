#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only dual-boot diagnostic report from recorded command outputs (D217, issue #510).

Reads recorded outputs of ``efibootmgr``, ``bootctl``, ``lsblk -J``, and
``timedatectl`` from local fixture files or a directory, and explains:

1. Whether Windows Boot Manager is visible in the UEFI / boot loader menu.
2. Whether any partition appears encrypted with BitLocker.
3. How the hardware clock (RTC) is configured for Linux + Windows dual-boot.

Strictly read-only: never executes system commands, never touches live
``/sys/firmware/efi`` or block devices, never mutates boot entries, and never
uses the network or root privileges.

Stdlib only, Python 3.11+.
Switched off by default unless ``VILNA_DUALBOOT_REPORT=1`` or ``--enable``.

Exit codes:
    0 - report generated with no error findings (and no warnings under --strict)
    1 - report generated with actionable findings (errors, or warnings under --strict)
    2 - usage error, feature flag off, no inputs, or unreadable/invalid/oversized input
"""

from __future__ import annotations

import argparse
import errno
import gettext
import json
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

DOMAIN = "vilna-dualboot-report"
ENV_FLAG = "VILNA_DUALBOOT_REPORT"
SCHEMA_VERSION = 1

MAX_FILE_BYTES = 1024 * 1024  # 1 MiB per fixture file
MAX_TOTAL_BYTES = 4 * MAX_FILE_BYTES  # 4 MiB across all inputs
MAX_LINES = 50_000
MAX_LINE_CHARS = 4096
MAX_JSON_DEPTH = 32
MAX_JSON_NODES = 10_000

ESP_PARTTYPE_GUID = "c12a7328-f81f-11d2-ba4b-00a0c93ec93b"
MSR_PARTTYPE_GUID = "e3c9e316-0b5c-4db8-817d-f92df00215ae"
WIN_RECOVERY_PARTTYPE_GUID = "de94bba4-06d1-4d40-a16a-bfd50179d6ac"
MS_BASIC_DATA_PARTTYPE_GUID = "ebd0a0a2-b9e5-4433-87c0-68b6b72699c7"

BITLOCKER_FSTYPES = frozenset({"bitlocker", "bitlk", "fuse.bitlk"})
DEFAULT_DIR_FILENAMES: Mapping[str, str] = {
    "efibootmgr": "efibootmgr.txt",
    "bootctl": "bootctl.txt",
    "lsblk": "lsblk.json",
    "timedatectl": "timedatectl.txt",
}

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

_BOOT_ENTRY_RE = re.compile(r"^Boot([0-9A-Fa-f]{4})(\*?)\s+(.+)$")
_BOOT_ID_RE = re.compile(r"^[0-9A-Fa-f]{4}$")
_WIN_EFI_PATH_RE = re.compile(r"[/\\]efi[/\\]microsoft[/\\]boot[/\\]bootmgfw\.efi", re.IGNORECASE)

_ = gettext.translation(DOMAIN, fallback=True).gettext


class InputError(ValueError):
    """Raised when a fixture file cannot be safely read or parsed."""


@dataclass(frozen=True)
class BootEntry:
    boot_id: str
    active: bool
    label: str
    efi_path: str | None = None
    is_windows: bool = False
    in_boot_order: bool = False
    order_position: int | None = None


@dataclass
class EfiBootMgrData:
    boot_current: str | None = None
    boot_next: str | None = None
    timeout_seconds: int | None = None
    boot_order: list[str] = field(default_factory=list)
    entries: list[BootEntry] = field(default_factory=list)
    parse_warnings: list[str] = field(default_factory=list)


@dataclass
class BootctlData:
    firmware: str | None = None
    secure_boot: str | None = None
    tpm2_support: str | None = None
    bootloader_product: str | None = None
    esp_mount: str | None = None
    efi_unavailable: bool = False
    default_entry_title: str | None = None
    entries: list[dict[str, str]] = field(default_factory=list)
    windows_visible: bool | None = None
    parse_warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class PartitionInfo:
    name: str
    size: str | None
    fstype: str | None
    parttype: str | None
    label: str | None
    partlabel: str | None
    mountpoints: list[str]
    bitlocker_confidence: str | None = None  # "confirmed" | "suspected" | None


@dataclass
class LsblkData:
    partitions: list[PartitionInfo] = field(default_factory=list)
    esp_partitions: list[PartitionInfo] = field(default_factory=list)
    bitlocker_partitions: list[PartitionInfo] = field(default_factory=list)
    ntfs_partitions: list[PartitionInfo] = field(default_factory=list)
    has_windows_layout_hints: bool = False
    parse_warnings: list[str] = field(default_factory=list)


@dataclass
class TimedatectlData:
    local_time: str | None = None
    universal_time: str | None = None
    rtc_time: str | None = None
    time_zone: str | None = None
    ntp_synchronized: bool | None = None
    ntp_service: str | None = None
    rtc_in_local_tz: bool | None = None
    parse_warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Finding:
    code: str
    severity: str  # "info" | "warning" | "error"
    area: str  # "windows_menu" | "bitlocker" | "rtc" | "input"
    message: str
    recommendation: str


@dataclass
class DualBootReport:
    schema_version: int
    sources: dict[str, bool]
    overall_status: str  # "ok" | "warning" | "error"
    windows_menu: dict[str, Any]
    bitlocker: dict[str, Any]
    rtc: dict[str, Any]
    findings: list[Finding]
    parse_warnings: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "sources": dict(self.sources),
            "overall_status": self.overall_status,
            "windows_menu": self.windows_menu,
            "bitlocker": self.bitlocker,
            "rtc": self.rtc,
            "findings": [asdict(f) for f in self.findings],
            "parse_warnings": list(self.parse_warnings),
        }


def sanitize_text(value: str, *, max_len: int = 256) -> str:
    """Remove control and BiDi override characters and clamp length."""
    out: list[str] = []
    for ch in value:
        code = ord(ch)
        if code in _BIDI_CODEPOINTS:
            continue
        if ch in ("\r", "\n", "\t"):
            out.append(" ")
            continue
        cat = unicodedata.category(ch)
        if cat.startswith("C"):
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


def _open_regular_nofollow(path: Path) -> int:
    """Open a regular file without following symlinks on the final component."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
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
    """Safely read a UTF-8 fixture file within per-file and total size limits."""
    fd = _open_regular_nofollow(path)
    chunks: list[bytes] = []
    total = 0
    try:
        while True:
            chunk = os.read(fd, 65536)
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
    return text


def _split_lines_checked(text: str, source_name: str, warnings: list[str]) -> list[str]:
    lines = text.splitlines()
    if len(lines) > MAX_LINES:
        raise InputError(_("Input %s exceeds %d line limit.") % (source_name, MAX_LINES))
    checked: list[str] = []
    for idx, line in enumerate(lines, start=1):
        if len(line) > MAX_LINE_CHARS:
            warnings.append(
                _("Truncated overlong line %d in %s (>%d chars).")
                % (idx, source_name, MAX_LINE_CHARS)
            )
            checked.append(line[:MAX_LINE_CHARS])
        else:
            checked.append(line)
    return checked


def _is_windows_label_or_path(label: str, efi_path: str | None) -> bool:
    low_label = label.lower()
    if "windows boot manager" in low_label or low_label == "windows":
        return True
    if re.search(r"\bwindows\b", low_label):
        return True
    return bool(efi_path and _WIN_EFI_PATH_RE.search(efi_path))


def parse_efibootmgr(text: str) -> EfiBootMgrData:
    """Parse recorded ``efibootmgr`` or ``efibootmgr -v`` output."""
    data = EfiBootMgrData()
    lines = _split_lines_checked(text, "efibootmgr", data.parse_warnings)
    raw_entries: list[tuple[str, bool, str, str | None]] = []
    seen_ids: set[str] = set()

    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("BootCurrent:"):
            val = stripped.split(":", 1)[1].strip()
            if _BOOT_ID_RE.match(val):
                data.boot_current = val.upper()
            else:
                data.parse_warnings.append(_("Unrecognized BootCurrent value in efibootmgr."))
            continue
        if stripped.startswith("BootNext:"):
            val = stripped.split(":", 1)[1].strip()
            if _BOOT_ID_RE.match(val):
                data.boot_next = val.upper()
            else:
                data.parse_warnings.append(_("Unrecognized BootNext value in efibootmgr."))
            continue
        if stripped.startswith("Timeout:"):
            m_to = re.search(r"(\d+)", stripped.split(":", 1)[1])
            if m_to:
                data.timeout_seconds = int(m_to.group(1))
            continue
        if stripped.startswith("BootOrder:"):
            order_str = stripped.split(":", 1)[1].strip()
            order: list[str] = []
            for part in order_str.split(","):
                tok = part.strip()
                if not tok:
                    continue
                if _BOOT_ID_RE.match(tok):
                    order.append(tok.upper())
                else:
                    data.parse_warnings.append(_("Ignored invalid BootOrder entry in efibootmgr."))
            data.boot_order = order
            continue

        match = _BOOT_ENTRY_RE.match(line.lstrip())
        if match:
            boot_id = match.group(1).upper()
            active = match.group(2) == "*"
            rest = match.group(3)
            if boot_id in seen_ids:
                data.parse_warnings.append(_("Duplicate Boot%s entry in efibootmgr.") % boot_id)
            seen_ids.add(boot_id)
            if "\t" in rest:
                label_part, path_part = rest.split("\t", 1)
                label = sanitize_text(label_part)
                efi_path = sanitize_text(path_part, max_len=512) or None
            else:
                parts = re.split(r"\s{2,}(?=(?:HD|PciRoot|VenHw|FvFile|File)\()", rest, maxsplit=1)
                label = sanitize_text(parts[0])
                efi_path = sanitize_text(parts[1], max_len=512) if len(parts) > 1 else None
            raw_entries.append((boot_id, active, label, efi_path))

    order_index = {bid: idx + 1 for idx, bid in enumerate(data.boot_order)}
    for boot_id, active, label, efi_path in raw_entries:
        pos = order_index.get(boot_id)
        data.entries.append(
            BootEntry(
                boot_id=boot_id,
                active=active,
                label=label,
                efi_path=efi_path,
                is_windows=_is_windows_label_or_path(label, efi_path),
                in_boot_order=pos is not None,
                order_position=pos,
            )
        )

    if not data.entries and not data.boot_order and data.boot_current is None:
        data.parse_warnings.append(_("No UEFI boot entries recognized in efibootmgr output."))

    return data


def parse_bootctl(text: str) -> BootctlData:
    """Parse recorded ``bootctl status`` (and optional ``bootctl list``) output."""
    data = BootctlData()
    lines = _split_lines_checked(text, "bootctl", data.parse_warnings)

    section = ""
    current_entry: dict[str, str] | None = None

    def _flush_entry() -> None:
        nonlocal current_entry
        if current_entry:
            data.entries.append(current_entry)
            current_entry = None

    for line in lines:
        stripped = line.strip()
        if not stripped:
            if section in ("default_entry", "entries"):
                _flush_entry()
            continue

        low = stripped.lower()
        if "not booted with efi" in low or "couldn't find efi system partition" in low:
            data.efi_unavailable = True

        if not line[0].isspace() and stripped.endswith(":"):
            _flush_entry()
            header = stripped[:-1].lower()
            if "default boot loader entry" in header:
                section = "default_entry"
            elif "boot loader entries" in header or "boot menu entries" in header:
                section = "entries"
            elif "current boot loader" in header:
                section = "current_loader"
            elif "esp" in header or "efi system partition" in header:
                section = "esp"
            else:
                section = header
            continue

        if ":" not in stripped:
            continue
        key_raw, val_raw = stripped.split(":", 1)
        key = key_raw.strip().lower()
        val = sanitize_text(val_raw.strip())

        if key == "firmware" and data.firmware is None:
            data.firmware = val
        elif key == "secure boot" and data.secure_boot is None:
            data.secure_boot = val
        elif key == "tpm2 support" and data.tpm2_support is None:
            data.tpm2_support = val
        elif key == "product" and section == "current_loader" and data.bootloader_product is None:
            data.bootloader_product = val
        elif key in ("mount point", "esp") and data.esp_mount is None and val.startswith("/"):
            data.esp_mount = val
        elif key in ("type", "title", "id", "source", "efi", "linux"):
            if key == "title" and section == "default_entry" and data.default_entry_title is None:
                data.default_entry_title = val
            if key == "type" or (current_entry is not None and key in current_entry):
                _flush_entry()
            if current_entry is None:
                current_entry = {}
            current_entry[key] = val

    _flush_entry()

    if data.entries or data.default_entry_title:
        win_found = False
        if data.default_entry_title and _is_windows_label_or_path(data.default_entry_title, None):
            win_found = True
        for entry in data.entries:
            title = entry.get("title", "")
            entry_id = entry.get("id", "").lower()
            efi = entry.get("efi", "")
            if (
                entry_id == "auto-windows"
                or _is_windows_label_or_path(title, efi)
                or "windows" in entry_id
            ):
                win_found = True
                break
        data.windows_visible = win_found
    elif not data.efi_unavailable and data.firmware is None and data.bootloader_product is None:
        data.parse_warnings.append(_("No bootctl status or entry fields recognized."))

    return data


def _check_json_limits(obj: Any, *, max_depth: int, max_nodes: int) -> None:
    """Iterative check for JSON nesting depth and total node count."""
    stack: list[tuple[Any, int]] = [(obj, 1)]
    nodes = 0
    while stack:
        current, depth = stack.pop()
        if depth > max_depth:
            raise InputError(_("JSON input exceeds maximum nesting depth (%d).") % max_depth)
        nodes += 1
        if nodes > max_nodes:
            raise InputError(_("JSON input exceeds maximum node count (%d).") % max_nodes)
        if isinstance(current, dict):
            for v in current.values():
                if isinstance(v, (dict, list)):
                    stack.append((v, depth + 1))
        elif isinstance(current, list):
            for item in current:
                if isinstance(item, (dict, list)):
                    stack.append((item, depth + 1))


def _opt_str(mapping: Mapping[str, Any], key: str) -> str | None:
    val = mapping.get(key)
    if val is None:
        return None
    if isinstance(val, str):
        cleaned = sanitize_text(val)
        return cleaned or None
    return sanitize_text(str(val)) or None


def _extract_mountpoints(dev: Mapping[str, Any]) -> list[str]:
    result: list[str] = []
    mps = dev.get("mountpoints")
    if isinstance(mps, list):
        for mp in mps:
            if isinstance(mp, str) and mp.strip():
                result.append(sanitize_text(mp))
    mp_single = dev.get("mountpoint")
    if isinstance(mp_single, str) and mp_single.strip():
        cleaned = sanitize_text(mp_single)
        if cleaned not in result:
            result.append(cleaned)
    return result


def parse_lsblk(text: str) -> LsblkData:
    """Parse recorded ``lsblk -J`` JSON output."""
    data = LsblkData()
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise InputError(_("Invalid JSON in lsblk fixture: %s") % exc.msg) from exc

    if not isinstance(parsed, dict):
        raise InputError(_("lsblk JSON root must be an object."))

    _check_json_limits(parsed, max_depth=MAX_JSON_DEPTH, max_nodes=MAX_JSON_NODES)

    devices = parsed.get("blockdevices")
    if not isinstance(devices, list):
        raise InputError(_("lsblk JSON must contain a 'blockdevices' list."))

    stack: list[tuple[Any, int]] = [(item, 1) for item in reversed(devices)]
    while stack:
        node, depth = stack.pop()
        if not isinstance(node, dict):
            data.parse_warnings.append(_("Skipped non-object entry in lsblk blockdevices."))
            continue
        if depth > MAX_JSON_DEPTH:
            raise InputError(_("lsblk device tree exceeds maximum depth (%d).") % MAX_JSON_DEPTH)

        name = _opt_str(node, "name") or "unknown"
        size = _opt_str(node, "size")
        fstype = _opt_str(node, "fstype")
        parttype = _opt_str(node, "parttype")
        parttypename = _opt_str(node, "parttypename")
        label = _opt_str(node, "label")
        partlabel = _opt_str(node, "partlabel")
        mountpoints = _extract_mountpoints(node)

        fstype_low = (fstype or "").lower()
        parttype_low = (parttype or "").lower()
        parttypename_low = (parttypename or "").lower()
        label_low = (label or "").lower()
        partlabel_low = (partlabel or "").lower()

        bitlocker_conf: str | None = None
        if fstype_low in BITLOCKER_FSTYPES:
            bitlocker_conf = "confirmed"
        elif "bitlocker" in label_low or "bitlocker" in partlabel_low:
            bitlocker_conf = "suspected"

        pinfo = PartitionInfo(
            name=name,
            size=size,
            fstype=fstype,
            parttype=parttype,
            label=label,
            partlabel=partlabel,
            mountpoints=mountpoints,
            bitlocker_confidence=bitlocker_conf,
        )
        data.partitions.append(pinfo)

        if bitlocker_conf is not None:
            data.bitlocker_partitions.append(pinfo)
            data.has_windows_layout_hints = True

        is_esp = (
            parttype_low == ESP_PARTTYPE_GUID
            or parttypename_low == "efi system"
            or any(mp in ("/boot/efi", "/efi") for mp in mountpoints)
        )
        if is_esp:
            data.esp_partitions.append(pinfo)

        if parttype_low in (MSR_PARTTYPE_GUID, WIN_RECOVERY_PARTTYPE_GUID):
            data.has_windows_layout_hints = True

        if fstype_low == "ntfs" and bitlocker_conf is None:
            data.ntfs_partitions.append(pinfo)
            data.has_windows_layout_hints = True
        elif parttype_low == MS_BASIC_DATA_PARTTYPE_GUID and (
            "windows" in label_low or "windows" in partlabel_low
        ):
            data.has_windows_layout_hints = True

        children = node.get("children")
        if isinstance(children, list):
            for child in reversed(children):
                stack.append((child, depth + 1))

    if not data.partitions:
        data.parse_warnings.append(_("No block devices found in lsblk JSON."))

    return data


def _parse_yes_no(value: str) -> bool | None:
    low = value.strip().lower()
    if low == "yes":
        return True
    if low == "no":
        return False
    return None


def parse_timedatectl(text: str) -> TimedatectlData:
    """Parse recorded ``timedatectl`` / ``timedatectl status`` output."""
    data = TimedatectlData()
    lines = _split_lines_checked(text, "timedatectl", data.parse_warnings)

    for line in lines:
        stripped = line.strip()
        if not stripped or ":" not in stripped:
            continue
        key_raw, val_raw = stripped.split(":", 1)
        key = key_raw.strip().lower()
        val = sanitize_text(val_raw.strip())

        if key == "local time":
            data.local_time = val
        elif key == "universal time":
            data.universal_time = val
        elif key == "rtc time":
            data.rtc_time = val
        elif key == "time zone":
            data.time_zone = val
        elif key == "system clock synchronized":
            data.ntp_synchronized = _parse_yes_no(val)
        elif key == "ntp service":
            data.ntp_service = val.lower()
        elif key == "rtc in local tz":
            parsed_yn = _parse_yes_no(val)
            if parsed_yn is None:
                data.parse_warnings.append(
                    _("Unrecognized 'RTC in local TZ' value in timedatectl.")
                )
            else:
                data.rtc_in_local_tz = parsed_yn

    if (
        data.rtc_in_local_tz is None
        and data.local_time is None
        and data.universal_time is None
        and data.time_zone is None
    ):
        data.parse_warnings.append(_("No timedatectl status fields recognized."))

    return data


def build_report(
    *,
    efibootmgr: EfiBootMgrData | None = None,
    bootctl: BootctlData | None = None,
    lsblk: LsblkData | None = None,
    timedatectl: TimedatectlData | None = None,
) -> DualBootReport:
    """Combine parsed diagnostic sources into a structured dual-boot report."""
    sources = {
        "efibootmgr": efibootmgr is not None,
        "bootctl": bootctl is not None,
        "lsblk": lsblk is not None,
        "timedatectl": timedatectl is not None,
    }
    findings: list[Finding] = []
    parse_warnings: list[str] = []
    for src in (efibootmgr, bootctl, lsblk, timedatectl):
        if src is not None:
            parse_warnings.extend(src.parse_warnings)

    # --- 1. Windows Boot Manager visibility ---
    win_entries = [e for e in efibootmgr.entries if e.is_windows] if efibootmgr else []
    esp_count = len(lsblk.esp_partitions) if lsblk else None
    bootctl_vis = bootctl.windows_visible if bootctl else None

    if bootctl is not None and bootctl.efi_unavailable:
        findings.append(
            Finding(
                code="EFI_NOT_BOOTED",
                severity="error",
                area="windows_menu",
                message=_(
                    "System does not appear to be booted in UEFI mode (bootctl reported no EFI)."
                ),
                recommendation=_(
                    "Verify firmware boot mode is UEFI (not Legacy/CSM) so both OSes share UEFI boot entries."
                ),
            )
        )

    win_status = "unknown"
    win_summary = _(
        "Not enough boot loader data to determine whether Windows is visible in the menu."
    )

    if efibootmgr is not None or bootctl is not None:
        if win_entries:
            active_entries = [e for e in win_entries if e.active]
            ordered_active = [e for e in active_entries if e.in_boot_order]
            if ordered_active:
                if bootctl_vis is False:
                    win_status = "hidden"
                    win_summary = _(
                        "Windows Boot Manager exists in UEFI NVRAM, but is not listed by bootctl."
                    )
                    rec = _(
                        "Check whether Windows and Linux use separate EFI System Partitions; "
                        "systemd-boot only auto-detects Windows on the same ESP."
                    )
                    if esp_count is not None and esp_count > 1:
                        rec = (
                            _(
                                "Detected %d EFI System Partitions. systemd-boot only auto-discovers "
                                "Windows on the same ESP; use the firmware boot menu or copy/chainload "
                                "the Windows boot entry carefully."
                            )
                            % esp_count
                        )
                    findings.append(
                        Finding(
                            code="WINDOWS_HIDDEN_IN_BOOTCTL",
                            severity="error",
                            area="windows_menu",
                            message=win_summary,
                            recommendation=rec,
                        )
                    )
                else:
                    win_status = "visible"
                    first = ordered_active[0]
                    win_summary = _(
                        "Windows Boot Manager (Boot%s) is active and present in UEFI BootOrder (position %d)."
                    ) % (first.boot_id, first.order_position or 0)
            elif active_entries:
                win_status = "hidden"
                win_summary = _(
                    "Windows Boot Manager exists and is active, but is missing from UEFI BootOrder."
                )
                findings.append(
                    Finding(
                        code="WINDOWS_NOT_IN_BOOT_ORDER",
                        severity="error",
                        area="windows_menu",
                        message=win_summary,
                        recommendation=_(
                            "Windows can still be started from the firmware one-time boot menu, "
                            "or added back to BootOrder via UEFI setup."
                        ),
                    )
                )
            else:
                win_status = "inactive"
                win_summary = _(
                    "Windows Boot Manager entry exists in UEFI NVRAM, but is marked inactive."
                )
                findings.append(
                    Finding(
                        code="WINDOWS_ENTRY_INACTIVE",
                        severity="error",
                        area="windows_menu",
                        message=win_summary,
                        recommendation=_(
                            "Re-enable the Windows Boot Manager entry in UEFI firmware settings "
                            "or from a verified recovery environment."
                        ),
                    )
                )
        elif bootctl_vis is True:
            win_status = "visible"
            win_summary = _("Windows Boot Manager is visible in the bootctl menu.")
        elif efibootmgr is not None or bootctl_vis is False:
            win_status = "missing"
            if lsblk is not None and lsblk.has_windows_layout_hints:
                win_summary = _(
                    "Windows partitions are present on disk, but no Windows Boot Manager entry was found."
                )
                findings.append(
                    Finding(
                        code="WINDOWS_ENTRY_MISSING",
                        severity="error",
                        area="windows_menu",
                        message=win_summary,
                        recommendation=_(
                            "Inspect the EFI System Partition for \\EFI\\Microsoft\\Boot\\bootmgfw.efi "
                            "or restore the Windows boot entry from Windows recovery media."
                        ),
                    )
                )
            else:
                win_summary = _(
                    "No Windows Boot Manager entry was found in the provided boot outputs."
                )
                findings.append(
                    Finding(
                        code="WINDOWS_ENTRY_MISSING",
                        severity="warning",
                        area="windows_menu",
                        message=win_summary,
                        recommendation=_(
                            "If Windows is installed on this machine, verify the EFI System Partition "
                            "and UEFI boot entries."
                        ),
                    )
                )

    if esp_count is not None and esp_count > 1 and win_status != "hidden":
        findings.append(
            Finding(
                code="MULTIPLE_ESPS",
                severity="warning",
                area="windows_menu",
                message=_("Detected %d EFI System Partitions in lsblk output.") % esp_count,
                recommendation=_(
                    "Multiple ESPs can prevent systemd-boot from auto-detecting Windows; "
                    "keep track of which ESP holds each OS boot loader."
                ),
            )
        )

    windows_menu_section: dict[str, Any] = {
        "status": win_status,
        "boot_current": efibootmgr.boot_current if efibootmgr else None,
        "boot_order": list(efibootmgr.boot_order) if efibootmgr else [],
        "efibootmgr_windows_entries": [asdict(e) for e in win_entries],
        "bootctl_windows_visible": bootctl_vis,
        "bootloader_product": bootctl.bootloader_product if bootctl else None,
        "esp_count": esp_count,
        "summary": win_summary,
    }

    # --- 2. BitLocker detection ---
    if lsblk is None:
        bl_status = "unknown"
        bl_summary = _("No lsblk -J data provided; BitLocker status could not be checked.")
        bl_parts: list[dict[str, Any]] = []
        ntfs_parts: list[dict[str, Any]] = []
    else:
        confirmed = [p for p in lsblk.bitlocker_partitions if p.bitlocker_confidence == "confirmed"]
        suspected = [p for p in lsblk.bitlocker_partitions if p.bitlocker_confidence == "suspected"]
        bl_parts = [
            {
                "name": p.name,
                "size": p.size,
                "fstype": p.fstype,
                "label": p.label,
                "partlabel": p.partlabel,
                "confidence": p.bitlocker_confidence,
            }
            for p in lsblk.bitlocker_partitions
        ]
        ntfs_parts = [
            {"name": p.name, "size": p.size, "label": p.label} for p in lsblk.ntfs_partitions
        ]
        if confirmed:
            bl_status = "detected"
            names = ", ".join(p.name for p in confirmed)
            bl_summary = _("BitLocker encryption detected on partition(s): %s.") % names
            findings.append(
                Finding(
                    code="BITLOCKER_DETECTED",
                    severity="error",
                    area="bitlocker",
                    message=bl_summary,
                    recommendation=_(
                        "Do not shrink or modify BitLocker partitions from Linux. "
                        "Back up your BitLocker recovery key, and suspend or disable BitLocker "
                        "inside Windows before resizing or changing boot configuration."
                    ),
                )
            )
        elif suspected:
            bl_status = "suspected"
            names = ", ".join(p.name for p in suspected)
            bl_summary = (
                _(
                    "Partition label hints at BitLocker on %s, though fstype is not marked BitLocker."
                )
                % names
            )
            findings.append(
                Finding(
                    code="BITLOCKER_SUSPECTED",
                    severity="warning",
                    area="bitlocker",
                    message=bl_summary,
                    recommendation=_(
                        "Confirm BitLocker status inside Windows (Settings -> Privacy & security -> "
                        "Device encryption) before modifying partitions."
                    ),
                )
            )
        else:
            bl_status = "not_detected"
            bl_summary = _("No BitLocker-encrypted partitions were detected in lsblk output.")

    bitlocker_section: dict[str, Any] = {
        "status": bl_status,
        "partitions": bl_parts,
        "ntfs_partitions": ntfs_parts,
        "summary": bl_summary,
    }

    # --- 3. RTC configuration ---
    if timedatectl is None or timedatectl.rtc_in_local_tz is None:
        rtc_status = "unknown"
        rtc_summary = _("No timedatectl RTC setting provided; hardware clock mode is unknown.")
    elif timedatectl.rtc_in_local_tz:
        rtc_status = "local_tz"
        rtc_summary = _(
            "Hardware clock (RTC) is set to local time zone; this can cause clock shifts across DST or travel."
        )
        findings.append(
            Finding(
                code="RTC_IN_LOCAL_TZ",
                severity="warning",
                area="rtc",
                message=rtc_summary,
                recommendation=_(
                    "For reliable Linux + Windows dual-boot, prefer UTC on Linux "
                    "(timedatectl set-local-rtc 0) and enable RealTimeIsUniversal=1 in Windows, "
                    "or expect manual clock adjustments after DST changes."
                ),
            )
        )
    else:
        rtc_status = "utc"
        rtc_summary = _(
            "Hardware clock (RTC) is set to UTC (recommended for Linux). "
            "Ensure Windows uses RealTimeIsUniversal=1 to avoid clock offsets when switching OS."
        )
        findings.append(
            Finding(
                code="RTC_UTC_WINDOWS_NOTE",
                severity="info",
                area="rtc",
                message=rtc_summary,
                recommendation=_(
                    "If Windows shows the wrong time after booting from Linux, set "
                    "RealTimeIsUniversal (DWORD=1) under "
                    "HKLM\\SYSTEM\\CurrentControlSet\\Control\\TimeZoneInformation in Windows."
                ),
            )
        )

    if timedatectl is not None and timedatectl.ntp_synchronized is False:
        findings.append(
            Finding(
                code="NTP_NOT_SYNCHRONIZED",
                severity="warning",
                area="rtc",
                message=_("System clock is not synchronized via NTP."),
                recommendation=_(
                    "Enable systemd-timesyncd or chrony so clock drift is corrected automatically."
                ),
            )
        )

    rtc_section: dict[str, Any] = {
        "status": rtc_status,
        "rtc_in_local_tz": timedatectl.rtc_in_local_tz if timedatectl else None,
        "time_zone": timedatectl.time_zone if timedatectl else None,
        "ntp_synchronized": timedatectl.ntp_synchronized if timedatectl else None,
        "local_time": timedatectl.local_time if timedatectl else None,
        "universal_time": timedatectl.universal_time if timedatectl else None,
        "rtc_time": timedatectl.rtc_time if timedatectl else None,
        "summary": rtc_summary,
    }

    if parse_warnings:
        findings.append(
            Finding(
                code="PARSE_WARNINGS",
                severity="warning",
                area="input",
                message=_("Encountered %d parse warning(s) while reading fixtures.")
                % len(parse_warnings),
                recommendation=_(
                    "Check the recorded command outputs for truncation or unexpected format."
                ),
            )
        )

    severities = {f.severity for f in findings}
    if "error" in severities:
        overall = "error"
    elif "warning" in severities:
        overall = "warning"
    else:
        overall = "ok"

    return DualBootReport(
        schema_version=SCHEMA_VERSION,
        sources=sources,
        overall_status=overall,
        windows_menu=windows_menu_section,
        bitlocker=bitlocker_section,
        rtc=rtc_section,
        findings=findings,
        parse_warnings=parse_warnings,
    )


def render_markdown(report: DualBootReport) -> str:
    """Render a DualBootReport as clean, escaped Markdown."""
    lines: list[str] = [
        "# Dual-Boot Diagnostic Report",
        "",
        f"- **Overall status:** `{md_escape(report.overall_status)}`",
        "- **Sources provided:** "
        + ", ".join(
            f"`{name}` ({'yes' if present else 'no'})" for name, present in report.sources.items()
        ),
        "",
        "## 1. Windows Boot Manager Visibility",
        "",
        f"- **Status:** `{md_escape(str(report.windows_menu['status']))}`",
        f"- **Summary:** {md_escape(str(report.windows_menu['summary']))}",
    ]
    if report.windows_menu.get("boot_current"):
        lines.append(
            f"- **BootCurrent:** `Boot{md_escape(str(report.windows_menu['boot_current']))}`"
        )
    if report.windows_menu.get("boot_order"):
        order_fmt = ", ".join(f"`{md_escape(x)}`" for x in report.windows_menu["boot_order"])
        lines.append(f"- **BootOrder:** {order_fmt}")
    if report.windows_menu.get("bootloader_product"):
        lines.append(
            f"- **Boot loader:** `{md_escape(str(report.windows_menu['bootloader_product']))}`"
        )
    if report.windows_menu.get("esp_count") is not None:
        lines.append(f"- **EFI System Partitions:** {report.windows_menu['esp_count']}")

    win_entries = report.windows_menu.get("efibootmgr_windows_entries") or []
    if win_entries:
        lines.extend(
            [
                "",
                "| Boot ID | Active | In BootOrder | Position | Label |",
                "|---|---|---|---|---|",
            ]
        )
        for e in win_entries:
            pos = str(e["order_position"]) if e["order_position"] is not None else "—"
            lines.append(
                f"| `Boot{md_escape(str(e['boot_id']))}` "
                f"| {'yes' if e['active'] else 'no'} "
                f"| {'yes' if e['in_boot_order'] else 'no'} "
                f"| {pos} "
                f"| {md_escape(str(e['label']))} |"
            )

    lines.extend(
        [
            "",
            "## 2. BitLocker Encryption",
            "",
            f"- **Status:** `{md_escape(str(report.bitlocker['status']))}`",
            f"- **Summary:** {md_escape(str(report.bitlocker['summary']))}",
        ]
    )
    bl_parts = report.bitlocker.get("partitions") or []
    if bl_parts:
        lines.extend(
            [
                "",
                "| Partition | Size | FSTYPE | Label | Confidence |",
                "|---|---|---|---|---|",
            ]
        )
        for p in bl_parts:
            lines.append(
                f"| `{md_escape(str(p['name']))}` "
                f"| {md_escape(str(p['size'] or '—'))} "
                f"| `{md_escape(str(p['fstype'] or '—'))}` "
                f"| {md_escape(str(p['label'] or p['partlabel'] or '—'))} "
                f"| `{md_escape(str(p['confidence']))}` |"
            )

    lines.extend(
        [
            "",
            "## 3. Hardware Clock (RTC)",
            "",
            f"- **Status:** `{md_escape(str(report.rtc['status']))}`",
            f"- **Summary:** {md_escape(str(report.rtc['summary']))}",
        ]
    )
    if report.rtc.get("time_zone"):
        lines.append(f"- **Time zone:** `{md_escape(str(report.rtc['time_zone']))}`")
    if report.rtc.get("ntp_synchronized") is not None:
        lines.append(f"- **NTP synchronized:** {'yes' if report.rtc['ntp_synchronized'] else 'no'}")

    lines.extend(["", "## 4. Findings & Recommendations", ""])
    if not report.findings:
        lines.append("- No issues or recommendations.")
    else:
        for f in report.findings:
            lines.append(
                f"- **[{md_escape(f.severity.upper())}] `{md_escape(f.code)}`** "
                f"({md_escape(f.area)}): {md_escape(f.message)} "
                f"— *Recommendation:* {md_escape(f.recommendation)}"
            )

    if report.parse_warnings:
        lines.extend(["", "## Parse Warnings", ""])
        for w in report.parse_warnings:
            lines.append(f"- {md_escape(w)}")

    return "\n".join(lines) + "\n"


def render_json(report: DualBootReport) -> str:
    """Render a DualBootReport as formatted JSON."""
    return json.dumps(report.to_dict(), indent=2, ensure_ascii=False) + "\n"


def _resolve_input_paths(args: argparse.Namespace) -> dict[str, Path]:
    paths: dict[str, Path] = {}
    if args.dir:
        base = Path(args.dir)
        try:
            st = os.lstat(base)
        except OSError as exc:
            raise InputError(
                _("Cannot access fixture directory %s: %s")
                % (sanitize_text(str(base)), exc.strerror or exc)
            ) from exc
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
            raise InputError(
                _("Fixture directory must be a real directory: %s") % sanitize_text(str(base))
            )
        for key, fname in DEFAULT_DIR_FILENAMES.items():
            candidate = base / fname
            try:
                os.lstat(candidate)
            except FileNotFoundError:
                continue
            except OSError as exc:
                raise InputError(
                    _("Cannot stat %s: %s") % (sanitize_text(str(candidate)), exc.strerror or exc)
                ) from exc
            paths[key] = candidate

    for key in ("efibootmgr", "bootctl", "lsblk", "timedatectl"):
        val = getattr(args, key, None)
        if val:
            paths[key] = Path(val)

    return paths


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dualboot_report.py",
        description=_(
            "Read-only dual-boot diagnostic report from recorded efibootmgr, bootctl, "
            "lsblk -J, and timedatectl outputs."
        ),
    )
    parser.add_argument(
        "--enable",
        action="store_true",
        help=_("Enable the tool (alternative to setting %s=1).") % ENV_FLAG,
    )
    parser.add_argument(
        "--dir",
        metavar="DIR",
        help=_("Directory containing efibootmgr.txt, bootctl.txt, lsblk.json, timedatectl.txt."),
    )
    parser.add_argument(
        "--efibootmgr", metavar="FILE", help=_("Recorded output of efibootmgr [-v].")
    )
    parser.add_argument(
        "--bootctl", metavar="FILE", help=_("Recorded output of bootctl status/list.")
    )
    parser.add_argument("--lsblk", metavar="FILE", help=_("Recorded output of lsblk -J."))
    parser.add_argument("--timedatectl", metavar="FILE", help=_("Recorded output of timedatectl."))
    parser.add_argument(
        "--format",
        choices=("markdown", "json"),
        default="markdown",
        help=_("Output format (default: markdown)."),
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help=_("Shorthand for --format json."),
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help=_("Return exit code 1 on warnings as well as errors."),
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 2
        return code

    if not args.enable and os.environ.get(ENV_FLAG) != "1":
        sys.stderr.write(
            _("dualboot_report is disabled by default. Set %s=1 or pass --enable.\n") % ENV_FLAG
        )
        return 2

    try:
        paths = _resolve_input_paths(args)
        if not paths:
            raise InputError(
                _(
                    "No input fixtures provided. Pass --dir or at least one of "
                    "--efibootmgr/--bootctl/--lsblk/--timedatectl."
                )
            )

        budget = [0]
        efi_data = (
            parse_efibootmgr(read_fixture_text(paths["efibootmgr"], budget))
            if "efibootmgr" in paths
            else None
        )
        bootctl_data = (
            parse_bootctl(read_fixture_text(paths["bootctl"], budget))
            if "bootctl" in paths
            else None
        )
        lsblk_data = (
            parse_lsblk(read_fixture_text(paths["lsblk"], budget)) if "lsblk" in paths else None
        )
        td_data = (
            parse_timedatectl(read_fixture_text(paths["timedatectl"], budget))
            if "timedatectl" in paths
            else None
        )
    except InputError as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return 2

    report = build_report(
        efibootmgr=efi_data,
        bootctl=bootctl_data,
        lsblk=lsblk_data,
        timedatectl=td_data,
    )

    fmt = "json" if args.json else args.format
    if fmt == "json":
        sys.stdout.write(render_json(report))
    else:
        sys.stdout.write(render_markdown(report))

    if report.overall_status == "error":
        return 1
    if args.strict and report.overall_status == "warning":
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
