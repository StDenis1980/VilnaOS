# SPDX-License-Identifier: GPL-3.0-or-later
"""Taking back the portal's access to a folder the person did not give (gloxi.portal)."""

from pathlib import Path

import pytest
from test_tidy_flow import Scripted
from test_tools import Connector

from gloxi import portal
from gloxi.tools import FileTools


@pytest.mark.parametrize(
    "path, doc",
    [
        ("/run/user/1000/doc/3f9a1c/Downloads", "3f9a1c"),
        ("/run/flatpak/doc/3f9a1c/Downloads/a.pdf", "3f9a1c"),
        ("/run/user/1000/doc/by-app/io.github.x/Zx_9-k/Downloads", "Zx_9-k"),
        ("/home/u/Downloads", None),
        ("/run/user/1000/bus", None),
        ("/run/user/1000/doc/3f9a1c", None),
    ],
)
def test_the_document_id_is_found_in_a_portal_path(path, doc):
    assert portal.document_id(path) == doc


def test_nothing_is_asked_of_the_portal_outside_a_sandbox_or_for_other_folders():
    assert not portal.revoke(Path("/home/u/Downloads"), {"FLATPAK_ID": "x.y"})
    assert not portal.revoke(Path("/run/user/1000/doc/3f9a1c/Downloads"), {})


@pytest.fixture
def unallowed(tmp_path):
    (tmp_path / "Downloads").mkdir()
    sandro = Scripted(tmp_path)
    t = FileTools(Connector(sandro), [], home=tmp_path)
    t.restart_sandro = lambda: None
    t.folder_picker = lambda wanted: tmp_path / "Downloads"
    taken = []
    t.folder_revoker = taken.append
    return sandro, t, tmp_path, taken


def test_a_no_in_sandros_window_takes_the_chooser_access_back(unallowed):
    sandro, t, home, taken = unallowed
    sandro.folder_answer = {"code": "denied_user", "restart_needed": False}
    assert t.ask_folder(home / "Downloads", "x", name="Downloads").code == "denied_user"
    assert taken == [home / "Downloads"]


def test_another_folder_than_asked_is_taken_back_too(unallowed):
    _, t, home, taken = unallowed
    (home / "Music").mkdir()
    t.folder_picker = lambda wanted: home / "Music"
    assert t.ask_folder(home / "Downloads", "x", name="Downloads").code == "other_folder"
    assert taken == [home / "Music"]


def test_a_yes_keeps_the_access(unallowed):
    _, t, home, taken = unallowed
    assert t.ask_folder(home / "Downloads", "x", name="Downloads").code == "done"
    assert taken == []
