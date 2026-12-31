# SPDX-License-Identifier: GPL-3.0-or-later
"""Child accounts (ADR 0042): Gloxi off until an administrator turns it on."""

from __future__ import annotations

import os

import pytest

from gloxi import child, network, people
from gloxi.config import load_settings
from gloxi.tools import FileTools

PASSWD = (
    "bohdan:x:1000:100::/nonexistent:/bin/bash\n"
    "olia:x:1001:100::/nonexistent:/bin/bash\n"
    "gloxi-1000:x:470:469::/var/lib/gloxi/1000:/usr/sbin/nologin\n"
    "gloxi-1001:x:471:469::/var/lib/gloxi/1001:/usr/sbin/nologin\n"
)


@pytest.fixture
def marks(tmp_path, monkeypatch):
    folder = tmp_path / "child-accounts"
    monkeypatch.setattr(child, "MARKS", folder)
    return folder


def sync(tmp_path, passwd=PASSWD):
    (tmp_path / "passwd").write_text(passwd)
    cmds = []
    run = people.Sync(
        passwd=tmp_path / "passwd",
        config=tmp_path / "system.toml",
        runner=lambda cmd: cmds.append(" ".join(cmd)) or 0,
        systemd_running=lambda: True,
        state_root=tmp_path / "lib",
        chown=lambda *a: None,
    )
    assert run.apply() == 0
    return cmds


def test_no_mark_is_an_adult(marks):
    assert child.mark_of(1001) is None
    assert not child.blocked(1001)


def test_a_strict_umask_leaves_every_new_folder_readable(tmp_path):
    folder = tmp_path / "vilna" / "child-accounts"
    old = os.umask(0o077)
    try:
        child.write_mark(1001, False, folder)
    finally:
        os.umask(old)
    for path in (folder.parent, folder):
        assert path.stat().st_mode & 0o055 == 0o055


def test_only_an_exact_on_turns_gloxi_on(marks):
    child.write_mark(1001, False)
    assert child.blocked(1001)
    child.write_mark(1001, True)
    assert not child.blocked(1001)
    (marks / "1001").write_text("gloxi = maybe\n")
    assert child.blocked(1001)


def test_a_childs_gloxi_is_not_started_and_an_adults_is(tmp_path, marks):
    child.write_mark(1001, False)
    cmds = sync(tmp_path)
    assert "systemctl enable gloxi@1000.socket" in cmds
    assert "systemctl enable gloxi@1001.socket" not in cmds
    assert "systemctl start gloxi@1001.socket" not in cmds
    assert "systemctl stop gloxi@1001.socket gloxi@1001.service" in cmds
    assert "systemctl revert gloxi@1001.service" in cmds


def test_turned_on_by_an_administrator_it_starts_without_the_internet(tmp_path, marks):
    child.write_mark(1001, True)
    cmds = sync(tmp_path)
    assert cmds.index("systemctl revert gloxi@1001.service") < cmds.index(
        "systemctl start gloxi@1001.socket"
    )


def test_the_mark_of_a_removed_account_goes_with_it(tmp_path, marks):
    child.write_mark(1001, False)
    sync(tmp_path, PASSWD.replace("olia:x:1001:100::/nonexistent:/bin/bash\n", ""))
    assert child.mark_of(1001) is None


def test_a_childs_gloxi_gets_no_cloud(tmp_path, marks):
    config = tmp_path / "config.toml"
    config.write_text(
        '[cloud]\nurl = "https://example.invalid/v1"\nmodel = "m"\n'
        '[router]\nmode = "cloud"\ncloud_allowed = true\n'
    )
    settings = child.restrict(load_settings(config, env={}))
    assert settings.cloud is None
    assert not settings.router.cloud_allowed
    assert settings.router.mode == "local"
    assert child.PROMPT in settings.system_prompt


def test_sandro_cannot_open_the_internet_for_a_childs_gloxi(marks):
    child.write_mark(1001, True)
    calls = []
    with pytest.raises(network.NetworkError):
        network.Network(1001, runner=calls.append).allow_cloud()
    assert not calls


def test_a_childs_gloxi_offers_no_programs_of_other_makers():
    listed = [
        {"tool": tool, "operations": [{"name": "look", "input_schema": {"type": "object"}}]}
        for tool in ("org.vilna.mcp.example", "org.other.program")
    ]

    class Client:
        def tools(self):
            return listed

        def close(self):
            pass

    def offered(vilna_only):
        tools = FileTools(Client, [])
        tools.vilna_programs_only = vilna_only
        tools.reset()
        return {op.tool for op in tools.programs()}

    assert "org.other.program" in offered(False)
    assert offered(True) == {"org.vilna.mcp.example"}


def test_add_refuses_an_administrator(marks, monkeypatch, capsys):
    monkeypatch.setattr(child.os, "geteuid", lambda: 0)
    monkeypatch.setattr(child, "_person", lambda name: _entry(1001, name))
    applied = []
    assert child.main(["add", "olia"], apply=applied.append, admin=lambda *a: True) == 1
    assert child.mark_of(1001) is None
    assert applied == []


def test_add_then_on_then_remove(marks, monkeypatch):
    monkeypatch.setattr(child.os, "geteuid", lambda: 0)
    monkeypatch.setattr(child, "_person", lambda name: _entry(1001, name))

    def do(*argv):
        return child.main(list(argv), apply=lambda uid: 0, admin=lambda *a: False)

    assert do("gloxi", "olia", "on") == 1  # not marked yet
    assert do("add", "olia") == 0 and child.blocked(1001)
    assert do("gloxi", "olia", "on") == 0 and not child.blocked(1001)
    assert do("add", "olia") == 0 and not child.blocked(1001)  # keeps the choice
    assert do("remove", "olia") == 0 and child.mark_of(1001) is None


def _entry(uid, name):
    import pwd

    return pwd.struct_passwd((name, "x", uid, 100, "", "/nonexistent", "/bin/bash"))
