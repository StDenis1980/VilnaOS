# SPDX-License-Identifier: GPL-3.0-or-later
"""Files dropped on the Gloxi window (roadmap 1.2, R-3)."""

from __future__ import annotations

from gloxi.dropping import MAX_DROPPED, drop_request, sort_drop


def test_only_files_are_taken_and_only_a_few(tmp_path):
    files = []
    for i in range(MAX_DROPPED + 1):
        f = tmp_path / f"{i}.txt"
        f.write_text("x")
        files.append(f)
    folder = tmp_path / "folder"
    folder.mkdir()
    drop = sort_drop([folder, None, *files, files[0], tmp_path / "gone.txt"])
    assert drop.files == tuple(files[:MAX_DROPPED])
    assert folder in drop.skipped and files[-1] in drop.skipped
    assert tmp_path / "gone.txt" in drop.skipped
    assert files[0] not in drop.skipped


def test_the_request_names_every_file(tmp_path):
    one, two = tmp_path / "a.txt", tmp_path / "b.md"
    assert str(one) in drop_request((one,))
    both = drop_request((one, two))
    assert str(one) in both and str(two) in both
