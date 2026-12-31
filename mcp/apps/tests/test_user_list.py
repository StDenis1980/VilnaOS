# SPDX-License-Identifier: Apache-2.0
"""The list of the person's own apps passed to the tool through /run (#943)."""

from __future__ import annotations

import socket
import threading

import pytest

from vilna_mcp_apps import user_installs as ui
from vilna_mcp_apps.apps import Apps, AppsError, Installed

OWN = "org.example.Own"


def deploy(user_dir, app_id):
    d = user_dir / "app" / app_id
    (d / "x86_64").mkdir(parents=True)
    (d / "current").symlink_to("x86_64")


def listening(path):
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(path))
    server.listen()
    return server


def test_app_installed_while_the_tool_runs_is_in_the_next_answer(tmp_path):
    """The tool lives long; the list must not be the one from its start (#943)."""
    user_dir = tmp_path / "flatpak"
    path = tmp_path / "s"
    env = {ui.USER_SOCKET_ENV: str(path)}
    with listening(path) as server:
        t = threading.Thread(target=ui.serve_user_list, args=(server, user_dir, 1.0))
        t.start()
        assert ui.person_app_ids(env) == set()
        deploy(user_dir, OWN)
        assert ui.person_app_ids(env) == {OWN}
        t.join(10)
    assert not t.is_alive()  # idle: the unit stops by itself


def test_answer_is_untrusted(tmp_path):
    path = tmp_path / "s"

    def answer(server):
        conn, _ = server.accept()
        with conn:
            conn.sendall(b"\xff\x00\n../etc\norg.gnome.Platform\n" + OWN.encode() + b"\n")

    with listening(path) as server:
        t = threading.Thread(target=answer, args=(server,))
        t.start()
        assert ui.ask_user_list(path) == {OWN}
        t.join(10)
    assert ui.ask_user_list(tmp_path / "missing") == set()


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
