# SPDX-License-Identifier: GPL-3.0-or-later
"""The terminal command, as Gloxi and scripts use it."""

from __future__ import annotations

import json
import os

from conftest import CLOUD_FILE, CLOUD_FOLDER

from vilna_windisk import scan as scan_mod
from vilna_windisk.cli import main


def test_check_json_lists_unreadable_cloud_folders(disk, capsys):
    disk.folder("Users/Usrio/Documents")
    disk.link("Users/Usrio/OneDrive", "unsupported reparse tag 0x9000701a")
    assert main(["check", "--json", str(disk.root)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert [r["folder"].rsplit("/", 1)[1] for r in out] == ["OneDrive"]
    assert out[0]["unreadable"] is True


def test_check_says_when_all_files_are_here(disk, capsys):
    folder = disk.folder("Users/Usrio/OneDrive", CLOUD_FOLDER)
    disk.file("Users/Usrio/OneDrive/a.txt")
    assert main(["check", str(folder)]) == 0
    assert "all 1 files" in capsys.readouterr().out


def test_check_refuses_a_missing_path(tmp_path, capsys):
    assert main(["check", str(tmp_path / "nope")]) == 2


def test_names_that_are_not_utf8_do_not_break_the_json(disk):
    # Windows names are UTF-16 and may hold lone surrogates; Linux shows them as bytes.
    folder = disk.folder("Users/Usrio/OneDrive", CLOUD_FOLDER)
    (folder / os.fsdecode(b"bad\xff\nname.txt")).write_bytes(b"x")
    report = scan_mod.scan(folder, attributes=lambda _p: CLOUD_FILE)
    text = json.dumps(report.as_dict(), ensure_ascii=False)
    text.encode("utf-8")
    assert "\ufffd" in text
