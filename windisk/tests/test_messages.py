# SPDX-License-Identifier: GPL-3.0-or-later
"""What the person is told, in each case."""

from __future__ import annotations

from pathlib import Path

from vilna_windisk import i18n
from vilna_windisk.messages import message
from vilna_windisk.scan import Report


def test_nothing_is_said_when_every_file_is_on_the_disk():
    assert message(Report(folder=Path("/d/Users/u/OneDrive"), local=12)) is None


def test_cloud_only_files_get_the_advice_with_the_count():
    msg = message(Report(folder=Path("/d/Users/u/OneDrive"), cloud_only=7, local=3))
    assert msg is not None
    assert "OneDrive" in msg.title
    assert "7" in msg.body and "Always keep on this device" in msg.body


def test_an_unfinished_scan_says_at_least():
    msg = message(Report(folder=Path("/d/Users/u/OneDrive"), cloud_only=7, complete=False))
    assert msg is not None and "7+" in msg.body


def test_an_unreadable_folder_is_not_told_to_keep_files_on_the_device():
    # Keeping files on the device does not help ntfs-3g: the folder stays a link.
    msg = message(Report(folder=Path("/d/Users/u/Dropbox"), unreadable=True))
    assert msg is not None
    assert "Dropbox" in msg.title and "Always keep" not in msg.body


def test_the_message_follows_the_language():
    i18n.use(["uk"])
    msg = message(Report(folder=Path("/d/Users/u/OneDrive"), cloud_only=2))
    assert msg is not None
    assert "Завжди зберігати на цьому пристрої" in msg.body


def test_cloud_only_and_unreadable_notifications_look_different(tmp_path):
    from vilna_windisk.messages import ICON_CLOUD_ONLY

    cloud = message(Report(folder=tmp_path / "OneDrive", cloud_only=3, complete=True))
    broken = message(Report(folder=tmp_path / "Dropbox", unreadable=True))
    assert cloud.icon == ICON_CLOUD_ONLY
    assert broken.icon != cloud.icon
