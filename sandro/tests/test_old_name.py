# SPDX-License-Identifier: GPL-3.0-or-later
"""A person's folders from before the rename Herkos -> Sandro move once."""

from pathlib import Path

from sandro.config import moved_from_old_name


def test_the_old_folder_becomes_the_new_one_with_its_content(tmp_path: Path) -> None:
    old = tmp_path / "herkos"
    old.mkdir()
    (old / "permissions.json").write_text("{}", encoding="utf-8")
    new = moved_from_old_name(tmp_path / "sandro")
    assert (new / "permissions.json").read_text(encoding="utf-8") == "{}"
    assert not old.exists()


def test_a_new_folder_that_exists_wins(tmp_path: Path) -> None:
    (tmp_path / "herkos").mkdir()
    (tmp_path / "sandro").mkdir()
    moved_from_old_name(tmp_path / "sandro")
    assert (tmp_path / "herkos").exists()


def test_a_symlink_with_the_old_name_is_not_followed(tmp_path: Path) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (tmp_path / "herkos").symlink_to(elsewhere)
    moved_from_old_name(tmp_path / "sandro")
    assert not (tmp_path / "sandro").exists()
    assert elsewhere.exists()
