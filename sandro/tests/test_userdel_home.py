# SPDX-License-Identifier: GPL-3.0-or-later
"""vilna-userdel-home: a removed person's files really go (userdel hook).

The script reads its flags from the command line of its parent (userdel),
so here a shell with those flags on its own command line starts it. btrfs and
stat are stand-ins on PATH, /proc is a scratch folder.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "systemd" / "vilna-userdel-home"

STUBS = {
    "btrfs": 'test ! -e "$STUB_DIR/btrfs-fails" && for last; do :; done && rm -rf -- "$last"',
    "stat": '[ "$2" = %i ] && { echo 256; exit 0; }; exec /usr/bin/stat "$@"',
    "restorecon": "exit 0",
    "systemctl": 'echo "$*" >>"$STUB_DIR/systemctl.log"',
    "loginctl": 'echo "$*" >>"$STUB_DIR/loginctl.log"',
    "cancel": 'echo "$*" >>"$STUB_DIR/cancel.log"',
    "journalctl": "exit 0",
    "chown": 'echo "$*" >>"$STUB_DIR/chown.log"',
}

SERVICES = ("gloxi", "sandro", "vilna-mcp-calendar", "vilna-mcp-reminders")


@pytest.fixture
def machine(tmp_path: Path):
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    for name, body in STUBS.items():
        p = stubs / name
        p.write_text("#!/bin/sh\n" + body + "\n")
        p.chmod(0o755)
    home = tmp_path / "home" / "olena"
    (home / ".snapshots").mkdir(parents=True)
    (home / "secret.txt").write_text("secret")
    uid = os.getuid() if os.getuid() >= 1000 else 1000
    if os.getuid() != uid:
        os.chown(home, uid, uid)
    passwd = tmp_path / "passwd"
    passwd.write_text(f"olena:x:{uid}:{uid}:Olena:{home}:/bin/bash\n")
    configs = tmp_path / "configs"
    configs.mkdir()
    (configs / f"mitos-{uid}").write_text(f'SUBVOLUME="{home}"\n')
    sysconfig = tmp_path / "snapper"
    sysconfig.write_text(f'SNAPPER_CONFIGS="root mitos-{uid} mitos-{uid}0"\n')

    subuid = tmp_path / "subuid"
    subuid.write_text("olena:100000:65536\n")
    (tmp_path / "proc").mkdir()
    for service in SERVICES:
        kept = tmp_path / "lib" / service / str(uid)
        kept.mkdir(parents=True)
        (kept / "data.json").write_text("private")

    def userdel(*flags: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["sh", "-c", '"$0"; exit $?', str(SCRIPT), *flags, "--", "olena"],
            env={
                **os.environ,
                "PATH": f"{stubs}:{os.environ['PATH']}",
                "STUB_DIR": str(stubs),
                "ACTION": "userdel",
                "SUBJECT": "olena",
                "VILNA_PASSWD": str(passwd),
                "VILNA_HOME_ROOT": str(tmp_path / "home"),
                "VILNA_SNAPPER_CONFIGS": str(configs),
                "VILNA_SNAPPER_SYSCONFIG": str(sysconfig),
                "VILNA_SUBUID": str(subuid),
                "VILNA_PROC": str(tmp_path / "proc"),
                "VILNA_STATE_ROOT": str(tmp_path / "lib"),
                "VILNA_VAR_ROOT": str(tmp_path / "var"),
                "VILNA_TMP_DIRS": str(tmp_path / "tmpdir"),
            },
            capture_output=True,
            text=True,
            check=False,
        )

    return stubs, home, configs / f"mitos-{uid}", sysconfig, userdel


@pytest.mark.parametrize("flags", [("-f", "-r"), ("-fr",), ("--remove",)])
def test_removing_with_files_empties_the_home(machine, flags) -> None:
    _, home, config, sysconfig, userdel = machine
    result = userdel(*flags)
    assert result.returncode == 0, result.stderr
    assert home.is_dir() and not list(home.iterdir())
    assert not config.exists()
    uid = config.name.removeprefix("mitos-")
    assert sysconfig.read_text() == f'SNAPPER_CONFIGS="root mitos-{uid}0"\n'


def test_kept_files_are_set_aside_for_the_administrator(machine) -> None:
    stubs, home, config, _, userdel = machine
    result = userdel("-f")
    assert result.returncode == 0, result.stderr
    assert not config.exists()
    # The old path is free for a new person of the same name.
    assert not home.exists()
    (kept,) = home.parent.iterdir()
    assert (kept / "secret.txt").read_text() == "secret"
    assert kept.stat().st_mode & 0o777 == 0o700
    assert f"root:root {home}" in (stubs / "chown.log").read_text()


def test_settings_may_write_where_the_hook_does() -> None:
    # accounts-daemon runs the hook with /var read-only (seen in a VM).
    folder = SCRIPT.parent / "accounts-daemon.service.d"
    unit = (folder / "50-vilna-userdel.conf").read_text()
    (line,) = [x for x in unit.splitlines() if x.startswith("ReadWritePaths=")]
    assert {f"-/var/lib/{s}" for s in SERVICES} <= set(line.split("=", 1)[1].split())


@pytest.mark.parametrize("flags", [("-f",), ("-fr",)])
def test_a_new_person_with_the_uid_finds_nothing(machine, flags) -> None:
    stubs, _, config, _, userdel = machine
    uid = config.name.removeprefix("mitos-")
    result = userdel(*flags)
    assert result.returncode == 0, result.stderr
    for service in SERVICES:
        folder = stubs.parent / "lib" / service
        assert not (folder / uid).exists(), service
        left = list(folder.iterdir())
        if "r" in flags[0]:
            assert not left, service
        else:
            (kept,) = left
            assert kept.stat().st_mode & 0o777 == 0o700
            assert (kept / "data.json").read_text() == "private"
    assert f"gloxi@{uid}.service" in (stubs / "systemctl.log").read_text()


def test_state_stays_when_userdel_is_stopped(machine) -> None:
    stubs, _, config, _, userdel = machine
    (stubs / "btrfs-fails").touch()
    assert userdel("-r").returncode != 0
    uid = config.name.removeprefix("mitos-")
    assert (stubs.parent / "lib" / "gloxi" / uid / "data.json").exists()


@pytest.mark.parametrize("running_as", ["own", 100999])
def test_running_processes_without_force_change_nothing(machine, running_as) -> None:
    stubs, home, config, _, userdel = machine
    uid = config.name.removeprefix("mitos-") if running_as == "own" else running_as
    status = stubs.parent / "proc" / "42" / "status"
    status.parent.mkdir()
    status.write_text(f"Uid:\t{uid}\t{uid}\t{uid}\t{uid}\n")
    assert userdel("-r").returncode == 0
    assert (home / "secret.txt").exists()
    assert config.exists()


def test_failed_removal_stops_userdel(machine) -> None:
    stubs, home, _, _, userdel = machine
    (stubs / "btrfs-fails").touch()
    assert userdel("-r").returncode != 0
    assert (home / "secret.txt").exists()


def test_locked_user_database_stops_userdel(machine) -> None:
    stubs, home, config, _, userdel = machine
    (stubs.parent / "proc" / "7").mkdir()
    (stubs.parent / "passwd.lock").write_text("7\0")
    assert userdel("-f", "-r").returncode != 0
    assert (home / "secret.txt").exists()
    assert config.exists()
    # A lock left by a process that is gone does not matter.
    (stubs.parent / "proc" / "7").rmdir()
    assert userdel("-f", "-r").returncode == 0
    assert not (home / "secret.txt").exists()


def test_a_home_that_cannot_be_set_aside_stays_the_persons(machine) -> None:
    stubs, home, _, _, userdel = machine
    mv = stubs / "mv"
    mv.write_text("#!/bin/sh\nexit 1\n")
    mv.chmod(0o755)
    home.chmod(0o750)
    assert userdel("-f").returncode != 0
    assert home.stat().st_mode & 0o777 == 0o750
    owner = (stubs / "chown.log").read_text().splitlines()[-1]
    assert owner.endswith(str(home)) and not owner.startswith("root:")


BY_NAME = (
    "lib/systemd/linger/{name}",
    "lib/fprint/{name}/driver/print",
    "lib/AccountsService/users/{name}",
    "lib/AccountsService/icons/{name}",
    "spool/cron/tabs/{name}",
)
BY_UID = (
    "spool/atjobs/a0000101",
    "log/journal/abc/user-{uid}.journal",
    "log/journal/abc/user-{uid}@0001-0002.journal",
    "lib/systemd/coredump/core.app.{uid}." + "0" * 32 + ".42.1000000.zst",
)


def leave_traces(root: Path, name: str, uid: int) -> list[Path]:
    made = []
    for pattern in BY_NAME + BY_UID:
        path = root / "var" / pattern.format(name=name, uid=uid)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("private")
        made.append(path)
    scratch = root / "tmpdir" / f"{name}-scratch" / "note"
    scratch.parent.mkdir(parents=True, exist_ok=True)
    scratch.write_text("private")
    made.append(scratch)
    if os.getuid() == 0:
        for path in (*made, scratch.parent):
            os.chown(path, uid, uid)
    return made


@pytest.mark.parametrize("flags", [("-f",), ("-fr",)])
def test_nothing_is_left_for_the_next_holder_of_the_name_or_uid(machine, flags) -> None:
    stubs, _, config, _, userdel = machine
    uid = int(config.name.removeprefix("mitos-"))
    mine = leave_traces(stubs.parent, "olena", uid)
    # Another person's, with a name and uid that start the same.
    (stubs.parent / "other").mkdir()
    others = [
        stubs.parent / "var" / p.format(name="olena2", uid=uid * 10) for p in BY_NAME + BY_UID[1:]
    ]
    for path in others:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("theirs")
    result = userdel(*flags)
    assert result.returncode == 0, result.stderr
    assert [p for p in mine if p.exists()] == []
    assert all(p.exists() for p in others)
    assert (stubs / "cancel.log").read_text() == "-u olena -a -x\n"
    assert f"terminate-user {uid}" in (stubs / "loginctl.log").read_text()


@pytest.mark.parametrize("flags", [("-f",), ("-fr",)])
def test_the_mailbox_goes_or_is_set_aside(machine, flags) -> None:
    stubs, _, config, _, userdel = machine
    uid = int(config.name.removeprefix("mitos-"))
    mail = stubs.parent / "var" / "mail" / "olena"
    mail.parent.mkdir(parents=True)
    mail.write_text("letter")
    if os.getuid() == 0:
        os.chown(mail, uid, uid)
    assert userdel(*flags).returncode == 0
    if "r" in flags[0]:
        assert not mail.exists()
    else:
        (kept,) = mail.parent.iterdir()
        assert kept != mail and kept.read_text() == "letter"
        assert kept.stat().st_mode & 0o777 == 0o600


@pytest.mark.skipif(os.getuid() != 0, reason="needs a file of another owner")
def test_a_mailbox_of_somebody_else_is_not_deleted(machine) -> None:
    stubs, _, _, _, userdel = machine
    mail = stubs.parent / "var" / "mail" / "olena"
    mail.parent.mkdir(parents=True)
    mail.write_text("theirs")
    os.chown(mail, 4242, 4242)
    assert userdel("-fr").returncode == 0
    assert mail.exists()


def test_a_stopped_removal_leaves_the_traces(machine) -> None:
    stubs, _, config, _, userdel = machine
    mine = leave_traces(stubs.parent, "olena", int(config.name.removeprefix("mitos-")))
    (stubs / "btrfs-fails").touch()
    assert userdel("-r").returncode != 0
    assert all(p.exists() for p in mine)


def test_settings_may_write_where_the_traces_are() -> None:
    folder = SCRIPT.parent / "accounts-daemon.service.d"
    unit = (folder / "50-vilna-userdel.conf").read_text()
    (line,) = [x for x in unit.splitlines() if x.startswith("ReadWritePaths=")]
    opened = line.split("=", 1)[1].split()
    # AccountsService and /var/mail are opened by the unit openSUSE ships.
    for pattern in BY_NAME + BY_UID:
        if "AccountsService" not in pattern:
            where = "/var/" + pattern
            assert any(where.startswith(p.lstrip("-") + "/") for p in opened), pattern


@pytest.mark.skipif(os.getuid() != 0, reason="needs chown to a subordinate uid")
def test_temporary_files_of_their_containers_go_too(machine) -> None:
    stubs, _, _, _, userdel = machine
    scratch = stubs.parent / "tmpdir"
    scratch.mkdir()
    theirs, next_range = scratch / "container", scratch / "neighbour"
    for path, owner in ((theirs, 100999), (next_range, 100000 + 65536)):
        path.write_text("x")
        os.chown(path, owner, owner)
    assert userdel("-f").returncode == 0
    assert not theirs.exists()
    assert next_range.exists()
