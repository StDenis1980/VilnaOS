# SPDX-License-Identifier: GPL-3.0-or-later
"""What copying the usual folders would miss, and that nothing is called complete
when it was not checked."""

from __future__ import annotations

import json
import os

from conftest import CLOUD_FILE, CLOUD_FOLDER

from vilna_windisk import scan as scan_mod
from vilna_windisk.cli import main
from vilna_windisk.messages import disk_message


def test_documents_moved_into_onedrive_are_named(disk):
    disk.file("Users/u/OneDrive/Документи/a.txt")
    disk.file("Users/u/Documents/desktop.ini")
    assert scan_mod.disk_notes(disk.root).moved == ["OneDrive/Документи"]


def test_a_documents_folder_still_in_use_is_not_called_moved(disk):
    # A new OneDrive account has its own Documents folder without moving anything.
    disk.file("Users/u/OneDrive/Documents/a.txt")
    disk.file("Users/u/Documents/mine.txt")
    assert not scan_mod.disk_notes(disk.root)


def test_google_links_and_streaming_are_reported(disk):
    disk.file("Users/u/My Drive/plan.gdoc")
    disk.file("Users/u/Desktop/budget.GSHEET")
    disk.file("Users/u/AppData/Local/Google/DriveFS/cache.gdoc")
    notes = scan_mod.disk_notes(disk.root)
    assert notes.google_links == 2 and notes.google_drive
    msg = disk_message(notes)
    assert msg is not None and "drive.google.com" in msg.body


def test_links_out_of_the_disk_are_not_followed(disk, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside")
    (outside / "x.gdoc").write_bytes(b"x")
    disk.folder("Users/u")
    disk.link("Users/u/Google Drive", str(outside))
    assert not scan_mod.disk_notes(disk.root)


def test_icloud_photos_under_pictures_is_checked(disk):
    disk.file("Users/u/Pictures/iCloud Photos/a.jpg")
    assert [f.name for f in scan_mod.cloud_folders(disk.root)] == ["iCloud Photos"]


def test_a_scan_cut_short_never_says_all_files_are_here(disk, capsys, monkeypatch):
    folder = disk.folder("Users/u/OneDrive", CLOUD_FOLDER)
    for name in ("a", "b", "c"):
        disk.file(f"Users/u/OneDrive/{name}")
    monkeypatch.setitem(scan_mod.scan.__kwdefaults__, "max_entries", 2)
    assert main(["check", str(folder)]) == 0
    out = capsys.readouterr().out
    assert "not fully checked" in out and "all " not in out


def test_check_all_lists_every_file_that_would_be_missed(disk, capsys, monkeypatch):
    folder = disk.folder("Users/u/OneDrive", CLOUD_FOLDER)
    names = [f"f{i}.docx" for i in range(scan_mod.EXAMPLES + 3)]
    for name in names:
        disk.file(f"Users/u/OneDrive/{name}")
    monkeypatch.setitem(scan_mod.scan.__kwdefaults__, "attributes", lambda _p: CLOUD_FILE)
    assert main(["check", "--all", "--json", str(folder)]) == 0
    assert sorted(json.loads(capsys.readouterr().out)[0]["examples"]) == sorted(names)


def test_a_folder_name_that_is_not_utf8_can_still_be_sent_as_a_notification(disk):
    drive = os.fsdecode(b"OneDrive - \xff")
    disk.file(f"Users/u/{drive}/Documents/a.txt")
    msg = disk_message(scan_mod.disk_notes(disk.root))
    assert msg is not None
    msg.body.encode("utf-8")
