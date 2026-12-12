# SPDX-License-Identifier: GPL-3.0-or-later
"""Which folders on a Windows disk are cloud folders, and which files are only in the cloud."""

from __future__ import annotations

from pathlib import Path

from conftest import CLOUD_FILE, CLOUD_FOLDER, LOCAL_FILE

from vilna_windisk.scan import check_volume, cloud_folders, mount_type, scan


def test_cloud_folders_are_found_by_the_reparse_point_not_by_name(disk):
    disk.folder("Users/Usrio/OneDrive", CLOUD_FOLDER)
    disk.folder("Users/Usrio/Sync", CLOUD_FOLDER)  # a client with another folder name
    disk.folder("Users/Usrio/OneDrive Notes", 0x10)  # a plain folder with a cloud-like name
    disk.folder("Users/Usrio/Documents", 0x10)
    found = {p.name for p in cloud_folders(disk.root, attributes=disk.attributes)}
    assert found == {"OneDrive", "Sync"}


def test_names_count_only_when_the_attributes_cannot_be_read(disk):
    disk.folder("Users/Usrio/Dropbox")
    disk.folder("Users/Usrio/Documents")
    found = {p.name for p in cloud_folders(disk.root, attributes=lambda _p: None)}
    assert found == {"Dropbox"}


def test_junctions_are_skipped_and_ntfs3g_unreadable_folders_are_kept(disk):
    disk.folder("Users/Usrio/Documents", 0x10)
    disk.link("Users/All Users", "/ProgramData")
    disk.link("Users/Usrio/Application Data", "AppData/Roaming")
    disk.link("Users/Usrio/OneDrive", "unsupported reparse tag 0x9000701a")
    found = cloud_folders(disk.root, attributes=disk.attributes)
    assert [p.name for p in found] == ["OneDrive"]
    report = scan(found[0], attributes=disk.attributes)
    assert report.unreadable and report.needs_attention


def test_cloud_only_files_are_told_apart_from_files_on_the_disk(disk):
    folder = disk.folder("Users/Usrio/OneDrive", CLOUD_FOLDER)
    disk.file("Users/Usrio/OneDrive/kept.docx", LOCAL_FILE)
    disk.file("Users/Usrio/OneDrive/Photos/2026/cloud.jpg", CLOUD_FILE)
    disk.file("Users/Usrio/OneDrive/plain.txt")
    report = scan(folder, attributes=disk.attributes)
    assert (report.cloud_only, report.local) == (1, 2)
    assert report.examples == ["Photos/2026/cloud.jpg"]
    assert report.complete and report.needs_attention


def test_a_folder_with_every_file_on_the_disk_needs_nothing(disk):
    disk.folder("Users/Usrio/OneDrive", CLOUD_FOLDER)
    disk.file("Users/Usrio/OneDrive/a.txt", LOCAL_FILE)
    reports = check_volume(disk.root, attributes=disk.attributes)
    assert len(reports) == 1 and not reports[0].needs_attention


def test_links_inside_are_not_followed(disk):
    folder = disk.folder("Users/Usrio/OneDrive", CLOUD_FOLDER)
    disk.file("outside/cloud.bin", CLOUD_FILE)
    disk.link("Users/Usrio/OneDrive/loop", str(folder))
    disk.link("Users/Usrio/OneDrive/out", str(disk.root / "outside"))
    disk.link("Users/Usrio/OneDrive/Team", "unsupported reparse point")
    report = scan(folder, attributes=disk.attributes)
    assert report.cloud_only == 0
    assert report.unreadable_inside == 1


def test_a_big_folder_stops_early_and_says_so(disk):
    folder = disk.folder("Users/Usrio/OneDrive", CLOUD_FOLDER)
    for i in range(30):
        disk.file(f"Users/Usrio/OneDrive/f{i}.txt", CLOUD_FILE)
    report = scan(folder, attributes=disk.attributes, max_entries=10)
    assert not report.complete
    assert 0 < report.cloud_only < 30


def test_a_slow_disk_stops_at_the_deadline(disk):
    folder = disk.folder("Users/Usrio/OneDrive", CLOUD_FOLDER)
    for i in range(5):
        disk.file(f"Users/Usrio/OneDrive/f{i}.txt", CLOUD_FILE)
    ticks = iter(range(0, 1000, 100))
    report = scan(folder, attributes=disk.attributes, max_seconds=150, clock=lambda: next(ticks))
    assert not report.complete


def test_a_disk_without_users_has_no_cloud_folders(tmp_path: Path):
    assert check_volume(tmp_path) == []


def test_mount_type_reads_the_last_mount_on_an_escaped_path():
    info = (
        "36 25 0:32 / /run/media/denys/BC90\\040Win rw - fuseblk /dev/nvme0n1p3 ro\n"
        "37 25 0:33 / /run/media/denys/BC90\\040Win ro - ntfs3 /dev/nvme0n1p3 ro\n"
        "38 25 0:34 / /home rw - btrfs /dev/nvme0n1p5 rw\n"
    )
    assert mount_type("/run/media/denys/BC90 Win", info) == "ntfs3"
    assert mount_type("/home", info) == "btrfs"
    assert mount_type("/nowhere", info) is None
