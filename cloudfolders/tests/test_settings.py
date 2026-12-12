# SPDX-License-Identifier: GPL-3.0-or-later
import json

import pytest

from vilna_cloudfolders.settings import (
    Account,
    Settings,
    SettingsError,
    check_account,
    clean_folder,
    from_json,
    load,
    save,
)


@pytest.mark.parametrize(
    "bad", ["", "/", "../etc", "a/../b", "a/./b", "Docs/*", "x\ny", " lead", "a" * 2000, 5, None]
)
def test_bad_folder_paths_are_refused(bad):
    with pytest.raises(SettingsError):
        clean_folder(bad)


def test_folder_paths_have_one_spelling():
    assert clean_folder("/Documents//Work/") == "Documents/Work"
    assert clean_folder("Документи/Робота") == "Документи/Робота"


def test_overlapping_places_are_refused():
    with pytest.raises(SettingsError):
        check_account(Account(id="x", sync_dir="~/Cloud", mount_dir="~/Cloud/on-demand"))


def test_later_kind_says_not_yet():
    with pytest.raises(SettingsError, match="not available yet"):
        check_account(Account(id="x", kind="vilna"))


def test_damaged_file_is_an_error_not_a_crash(home):
    path = home / "s.json"
    for text in ["{", "[]", '{"accounts": [1]}', '{"accounts": [{"id": "UP"}]}', "[" * 5000]:
        path.write_text(text)
        with pytest.raises(SettingsError):
            load(path)


def test_saved_settings_are_private_and_read_back(home):
    path = home / "c" / "s.json"
    s = Settings([Account(id="onedrive", folders={"Docs": "local"})])
    save(s, path)
    assert path.stat().st_mode & 0o077 == 0
    assert from_json(json.loads(path.read_text())).accounts[0].folders == {"Docs": "local"}
