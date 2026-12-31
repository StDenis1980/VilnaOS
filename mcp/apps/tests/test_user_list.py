# SPDX-License-Identifier: Apache-2.0
"""The list of the person's own apps passed to the tool through /run (#943)."""

from __future__ import annotations

import os

import pytest

from vilna_mcp_apps import user_installs as ui
from vilna_mcp_apps.apps import Apps, AppsError, Installed
from vilna_mcp_apps.server import main

OWN = "org.example.Own"


def deploy(user_dir, app_id):
    d = user_dir / "app" / app_id
    (d / "x86_64").mkdir(parents=True)
    (d / "current").symlink_to("x86_64")


def test_person_writes_tool_reads_without_home(tmp_path, monkeypatch):
    """The two units: one sees the home folder, the other only the list."""
    home = tmp_path / "home"
    deploy(home / ".local/share/flatpak", OWN)
    run = tmp_path / "run"
    run.mkdir()
    monkeypatch.setenv(ui.USER_DIR_ENV, str(home / ".local/share/flatpak"))
    assert main(["--write-user-apps", str(run / "apps")]) == 0
    home.rename(tmp_path / "hidden")  # ProtectHome=yes
    assert ui.person_app_ids({ui.USER_LIST_ENV: str(run / "apps")}) == {OWN}
    assert not (run / "apps").stat().st_mode & 0o007


def test_list_is_untrusted(tmp_path):
    path = tmp_path / "apps"
    path.write_bytes(b"\xff\x00\n../etc\norg.gnome.Platform\n" + OWN.encode() + b"\n")
    assert ui.read_user_list(path) == {OWN}
    link = tmp_path / "link"
    link.symlink_to(path)
    assert ui.read_user_list(link) == set()
    os.mkfifo(tmp_path / "fifo")
    assert ui.read_user_list(tmp_path / "fifo") == set()
    assert ui.read_user_list(tmp_path / "missing") == set()


class OwnOnly:
    """A backend with one app the person installed for themselves."""

    def installed(self):
        return [Installed(id=OWN, origin="", commit="", user_only=True)]

    def remotes(self):
        return ["flathub"]


@pytest.mark.parametrize("call", ["install", "update", "uninstall"])
def test_own_app_is_not_changed_and_the_answer_says_why(call):
    with pytest.raises(AppsError, match="only for you"):
        getattr(Apps(OwnOnly()), call)(OWN)
