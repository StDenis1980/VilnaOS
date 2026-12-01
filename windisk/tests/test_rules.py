# SPDX-License-Identifier: GPL-3.0-or-later
"""The udev rule keeps internal Windows partitions read-only and leaves USB disks alone.

There is no udevd in CI, so this reads the rule: every line that sets a
property comes after the checks that skip removable disks.
"""

from pathlib import Path

RULES = Path(__file__).parent.parent / "data" / "61-vilna-windows-ntfs.rules"


def test_ntfs3_is_only_chosen_together_with_read_only():
    lines = [line for line in RULES.read_text().splitlines() if line and line[0] != "#"]
    sets = [line for line in lines if line.startswith("ENV{UDISKS_")]
    assert 'ENV{UDISKS_MOUNT_OPTIONS_NTFS_DRIVERS}="ntfs3,ntfs"' in sets
    assert 'ENV{UDISKS_MOUNT_OPTIONS_DEFAULTS}="ro"' in sets
    first_set = lines.index(sets[0])
    skips = [i for i, line in enumerate(lines) if "GOTO=" in line]
    assert any("usb" in lines[i] for i in skips)
    assert any('ATTRS{removable}=="1"' in lines[i] for i in skips)
    assert max(skips) < first_set
