# SPDX-License-Identifier: GPL-3.0-or-later
import json

import pytest
from helpers import FakeContainer, make_deb

from vilna_deb.service import DebApps, OpError

DESKTOP = b"[Desktop Entry]\nType=Application\nName=Example\nExec=/usr/bin/example\n"


@pytest.fixture
def env(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    return {"HOME": str(home), "PATH": "/nonexistent"}


@pytest.fixture
def box():
    c = FakeContainer({"/usr/share/applications/example.desktop": DESKTOP})

    def installs(deb):
        return (
            "example",
            "1.2-3",
            ["/usr/share/applications/example.desktop", "/usr/share/doc/example"],
            ["deb [arch=amd64] https://packages.example.org/apt stable main"],
        )

    c.on_install = installs
    return c


def apps(env, box, tmp_path):
    return DebApps(
        runner=box.runner,
        container=box,
        env=env,
        machine="x86_64",
        flatpak_roots=[tmp_path / "no-flatpak"],
    )


def test_the_first_install_prepares_debian_and_puts_the_program_in_the_menu(env, box, tmp_path):
    a = apps(env, box, tmp_path)
    p = a.prepare(str(make_deb(tmp_path / "example_1.2-3_amd64.deb")))
    assert p.first_time and p.installed_version is None
    steps = []
    result = a.install(p, lambda step, line: steps.append(step) if step else None)
    assert box.created == 1
    assert steps[0][0].startswith("Preparing Debian")
    assert result.launchers and result.update_hosts == ["packages.example.org"]
    record = a.installed()["example"]
    assert record["version"] == "1.2-3" and record["sha256"] == p.sha256
    assert not p.path.exists()  # the copy in the cache is gone
    log = (tmp_path / "home/.local/state/vilna-deb/log.jsonl").read_text().splitlines()
    assert json.loads(log[-1])["event"] == "installed"


def test_the_second_install_uses_the_same_container(env, box, tmp_path):
    a = apps(env, box, tmp_path)
    for _ in range(2):
        a.install(a.prepare(str(make_deb(tmp_path / "e.deb"))))
    assert box.created == 1


def test_what_is_installed_is_the_copy_the_person_saw(env, box, tmp_path):
    a = apps(env, box, tmp_path)
    deb = make_deb(tmp_path / "e.deb")
    p = a.prepare(str(deb))
    deb.write_bytes(b"changed after the question")
    seen = []
    box.on_install = lambda path: seen.append(path) or ("example", "1", [], [])
    a.install(p)
    assert seen == [str(p.path)] and p.sha256 in seen[0]


def test_a_blocked_package_is_not_installed(env, box, tmp_path):
    a = apps(env, box, tmp_path)
    p = a.prepare(str(make_deb(tmp_path / "e.deb", arch="arm64")))
    with pytest.raises(OpError):
        a.install(p)
    assert not box.made and not a.installed()


def test_a_failed_install_says_so_and_keeps_the_log(env, box, tmp_path):
    a = apps(env, box, tmp_path)
    box.fail_install = True
    with pytest.raises(OpError) as e:
        a.install(a.prepare(str(make_deb(tmp_path / "e.deb"))))
    assert "Unmet dependencies" in e.value.log
    assert e.value.args_ == {"name": "example"}
    assert not a.installed()


def test_a_damaged_file_is_an_error_not_a_crash(env, box, tmp_path):
    bad = tmp_path / "bad.deb"
    bad.write_bytes(b"nonsense")
    with pytest.raises(OpError):
        apps(env, box, tmp_path).prepare(str(bad))
    with pytest.raises(OpError):
        apps(env, box, tmp_path).prepare(str(tmp_path / "missing.deb"))


def test_one_change_at_a_time(env, box, tmp_path):
    a = apps(env, box, tmp_path)
    p = a.prepare(str(make_deb(tmp_path / "e.deb")))
    with a.records.locked() as mine:
        assert mine
        with pytest.raises(OpError):
            a.install(p)


def test_removing_takes_away_the_launchers_and_the_last_one_the_container(env, box, tmp_path):
    a = apps(env, box, tmp_path)
    a.install(a.prepare(str(make_deb(tmp_path / "e.deb"))))
    launcher = tmp_path / "home/.local/share/applications/vilna-deb-example.desktop"
    assert launcher.exists()
    a.remove("example", container_too=True)
    assert not launcher.exists() and not a.installed() and not box.made
    with pytest.raises(OpError):
        a.remove("example")


def test_the_weekly_update_follows_new_versions(env, box, tmp_path):
    a = apps(env, box, tmp_path)
    a.install(a.prepare(str(make_deb(tmp_path / "e.deb"))))
    assert a.update() == []
    box.upgrades = {"example": "2.0-1"}
    assert a.update() == ["example"]
    assert a.installed()["example"]["version"] == "2.0-1"


def test_the_update_does_nothing_without_programs(env, box, tmp_path):
    assert apps(env, box, tmp_path).update() == []
    assert not box.made


def test_a_broken_record_file_is_set_aside(env, box, tmp_path):
    a = apps(env, box, tmp_path)
    a.records.path.parent.mkdir(parents=True)
    a.records.path.write_text("{not json")
    assert a.installed() == {}
    assert a.records.path.with_suffix(".broken").exists()
