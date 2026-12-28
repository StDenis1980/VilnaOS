# SPDX-License-Identifier: GPL-3.0-or-later
"""Other ways to keep the recovery key than copying it by hand, without GTK.

A file on a USB stick, and a QR code for a phone's camera. Nothing here
sends the key anywhere else: not to a printer, a network or a cloud.

A stick is offered only when the survey of the disks says it is removable
(or on USB), is not the stick the live system runs from and is not the disk
being installed to: a key on the disk it opens helps nobody.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

FILE_NAME = "vilna-recovery-key"


def usb_devices(plan: dict[str, Any], survey: dict[str, Any]) -> dict[str, str]:
    """Device names (``sdb``, ``sdb1``) the key may be written to → their disk's id."""
    target = (plan.get("disk") or {}).get("target")
    out: dict[str, str] = {}
    for disk in survey.get("disks") or []:
        if disk.get("id") == target or disk.get("boot_medium") or disk.get("read_only"):
            continue
        if not (disk.get("removable") or disk.get("transport") == "usb"):
            continue
        for name in (disk.get("name"), *(p.get("name") for p in disk.get("partitions") or [])):
            if name:
                out[name] = disk["id"]
    return out


def _owner_only(path: str, flags: int) -> int:
    # 0o600: only the owner reads the key where the file system keeps modes.
    return os.open(path, flags | os.O_NOFOLLOW, 0o600)


def write(directory: Path, key: str, heading: str) -> Path:
    """The key in a new text file in ``directory``; never over an older one.

    The file is read back after it reached the stick, so «saved» is not said
    about a stick that lost the data. Raises ``OSError``.
    """
    # CRLF: the stick is likely to be opened on Windows as well.
    data = f"{heading}\r\n\r\n{key}\r\n".encode()
    for n in range(1, 100):
        path = Path(directory) / (f"{FILE_NAME}.txt" if n == 1 else f"{FILE_NAME}-{n}.txt")
        made = False
        try:
            with open(path, "xb", opener=_owner_only) as f:
                made = True
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            if path.read_bytes() != data:
                raise OSError("the file read back differs")
        except FileExistsError:
            continue
        except BaseException:
            # A failed or interrupted write leaves no half file with the key.
            if made:
                path.unlink(missing_ok=True)
            raise
        return path
    raise OSError("too many recovery key files on the stick")


def qr_matrix(key: str) -> list[list[bool]] | None:
    """The key as a QR code's squares (quiet zone included); None without the library."""
    try:
        import qrcode
    except ImportError:
        return None
    code = qrcode.QRCode(border=4, error_correction=qrcode.constants.ERROR_CORRECT_M)
    code.add_data(key)
    code.make(fit=True)
    return code.get_matrix()
