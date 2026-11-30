# SPDX-License-Identifier: GPL-3.0-or-later
import json

from helpers import make_deb

from vilna_deb import cli
from vilna_deb.service import DebApps


class Args:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def fake_apps(tmp_path):
    from helpers import FakeContainer

    box = FakeContainer()
    env = {"HOME": str(tmp_path), "PATH": "/nonexistent"}
    return DebApps(
        runner=box.runner,
        container=box,
        env=env,
        machine="x86_64",
        flatpak_roots=[tmp_path / "none"],
    )


def test_inspect_tells_what_the_package_is_without_installing(tmp_path, capsys):
    a = fake_apps(tmp_path)
    code = cli.cmd_inspect(a, Args(file=str(make_deb(tmp_path / "e.deb")), json=True))
    out = json.loads(capsys.readouterr().out)
    assert code == 0 and out["package"] == "example" and out["first_time"]
    assert not a.container.made and not list((tmp_path / ".cache/vilna-deb").glob("*.deb"))


def test_install_without_a_terminal_asks_for_yes(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    a = fake_apps(tmp_path)
    code = cli.cmd_install(
        a, Args(file=str(make_deb(tmp_path / "e.deb")), yes=False, verbose=False)
    )
    assert code == 1 and not a.container.made
    assert "--yes" in capsys.readouterr().err


def test_a_damaged_file_is_a_message_and_exit_code_1(tmp_path, monkeypatch, capsys):
    bad = tmp_path / "bad.deb"
    bad.write_bytes(b"nonsense")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.delenv("DISPLAY", raising=False)
    assert cli.main(["inspect", str(bad)]) == 1
    assert "not a Debian package" in capsys.readouterr().err
