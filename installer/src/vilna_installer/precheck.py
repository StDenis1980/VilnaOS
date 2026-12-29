# SPDX-License-Identifier: GPL-3.0-or-later
"""What the computer is like, in words, while nothing on its disks is changed yet.

Secure Boot, Windows on the disks and BitLocker: the conversation says it with its
question about the disk, the wizard shows it on the disk step and the Sandro screen
once more before «Erase and install». Everything here only reads what
``Machine.hardware()`` and the survey of the disks already found.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from vilna_installer import summary
from vilna_installer.start import Texts

HEAD = "This computer"
LEAD = "Nothing on the disks has been changed yet."
SECURE_BOOT_OK = "Secure Boot is on, and this computer trusts the certificate Vilna starts with."
SECURE_BOOT_ON = "Secure Boot is on. The certificates this computer trusts could not be read."
SECURE_BOOT_UNKNOWN = "Vilna could not tell whether Secure Boot is on."
DISKS_UNREAD = "Vilna could not look at the disks, so it cannot say whether Windows is on them."
NO_WINDOWS = "No Windows was found on the disks."
WINDOWS = "Windows is on {disk}. It is erased only if you choose to erase it."
WINDOWS_ERASED = "Windows is on {disk} and will be erased, with all its files."
WINDOWS_STAYS = "Windows is on {disk}. Vilna does not change that disk."
WINDOWS_PARTITIONS = (
    "Windows is on {disk}, where Vilna goes. The list of changes says which partitions are "
    "erased and which stay."
)
BITLOCKER = (
    "Windows on {disk} is encrypted with BitLocker. Before you go on, make sure you have its "
    "recovery key: Windows may ask for it after Vilna is installed. It is usually in your "
    "Microsoft account (account.microsoft.com/devices/recoverykey); on a work computer, ask "
    "your administrator."
)
NO_BITLOCKER = "Windows on {disk} is not encrypted with BitLocker."
WINDOWS_FILES = (
    "{disk} has Windows files (NTFS or BitLocker). Vilna could not tell whether Windows "
    "itself is installed there."
)
BITLOCKER_FILES = (
    "A partition on {disk} is locked with BitLocker. Before you go on, make sure you have its "
    "password or recovery key."
)

TEXTS = (
    HEAD,
    LEAD,
    SECURE_BOOT_OK,
    SECURE_BOOT_ON,
    SECURE_BOOT_UNKNOWN,
    DISKS_UNREAD,
    NO_WINDOWS,
    WINDOWS,
    WINDOWS_ERASED,
    WINDOWS_STAYS,
    WINDOWS_PARTITIONS,
    BITLOCKER,
    NO_BITLOCKER,
    WINDOWS_FILES,
    BITLOCKER_FILES,
)


@dataclass(frozen=True)
class Item:
    text: str
    warning: bool = False  # something to act on or to know before going on


def _secure_boot(hardware: dict[str, Any], _: Texts) -> list[Item]:
    if "uefi" not in hardware:
        return []  # the computer could not be asked: better silent than a guess
    if not hardware["uefi"]:
        return [Item(_(summary.PROBLEMS["no_uefi"]), warning=True)]
    found = [
        Item(summary.problem_text(w, _), warning=True)
        for w in summary.secure_boot_warnings(hardware)
    ]
    if found:
        return found
    if hardware.get("secure_boot") is None:
        return [Item(_(SECURE_BOOT_UNKNOWN))]
    certs = hardware.get("secure_boot_certs")
    return [Item(_(SECURE_BOOT_OK if isinstance(certs, dict) else SECURE_BOOT_ON))]


def _has_system(disk: dict[str, Any]) -> bool:
    """Whether Windows itself is on the disk, not only files it wrote.

    A data disk or a USB stick is NTFS too, and Windows gives such a GPT disk a reserved
    partition: neither tells. A recovery partition or an EFI partition beside the files does.
    """
    return any(p.get("kind") in ("recovery", "efi") for p in disk.get("partitions") or [])


def _disk_name(disk: dict[str, Any], _: Texts) -> str | None:
    """The sentences already say «disk»: a disk without a model is just «vda (40 GiB)»."""
    if summary.visible(disk.get("model")):
        return summary.disk_name(disk, _)
    return f"{summary.visible(disk.get('name'))} ({summary.size(disk.get('size'), _)})"


def _windows(survey: dict[str, Any], plan: dict[str, Any], _: Texts) -> list[Item]:
    disks = [d for d in survey.get("disks") or [] if not d.get("boot_medium")]
    if not disks:
        return [Item(_(DISKS_UNREAD), warning=True)]
    chosen = plan.get("disk") or {}
    target, layout = chosen.get("target"), chosen.get("layout")
    formatted = {
        p.get("partition") for p in chosen.get("partitions") or [] if p.get("format") is True
    }
    out = []
    for disk in disks:
        parts = [p for p in disk.get("partitions") or [] if p.get("system") == "Windows"]
        if not parts:
            continue
        name = _disk_name(disk, _)
        if not _has_system(disk):
            if not any(p.get("fstype") in ("ntfs", "BitLocker") for p in parts):
                continue  # only a reserved partition: nothing to say
            out.append(Item(_(WINDOWS_FILES).format(disk=name)))
            if any(
                p.get("encrypted") == "bitlocker"
                and not (disk.get("id") == target and p.get("id") in formatted)
                and not (disk.get("id") == target and layout == "replace")
                for p in parts
            ):
                out.append(Item(_(BITLOCKER_FILES).format(disk=name), warning=True))
            continue
        here = target is not None and disk.get("id") == target
        if here and layout == "replace":
            out.append(Item(_(WINDOWS_ERASED).format(disk=name), warning=True))
            continue
        if here and layout == "manual":
            text = WINDOWS_PARTITIONS
        elif target is not None and not here:
            text = WINDOWS_STAYS
        else:
            text = WINDOWS
        out.append(Item(_(text).format(disk=name)))
        locked = [p for p in parts if p.get("encrypted") == "bitlocker"]
        kept = [p for p in locked if not (here and p.get("id") in formatted)]
        if kept:
            out.append(Item(_(BITLOCKER).format(disk=name), warning=True))
        elif not locked:
            out.append(Item(_(NO_BITLOCKER).format(disk=name)))
    return out or [Item(_(NO_WINDOWS))]


def check(
    hardware: dict[str, Any], survey: dict[str, Any], plan: dict[str, Any], _: Texts
) -> list[Item]:
    """Secure Boot first, then each disk with Windows; ``plan`` says what was chosen so far."""
    return _secure_boot(hardware, _) + _windows(survey, plan, _)
