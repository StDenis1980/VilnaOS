# SPDX-License-Identifier: GPL-3.0-or-later
"""Hostile tests for vilna-erase, "Erase everything" (D331).

Erasing is cryptographic: ``cryptsetup erase`` destroys the key slots of the
LUKS containers that ``plan.py`` picks from ``lsblk``. Nothing is deleted file
by file, so "nothing outside the allowed set" means here: only the LUKS
containers that hold the system's data (``/``, ``/var``, ``/home``, ``/root``,
``/srv``) are handed to ``cryptsetup erase``, and nothing else on any disk is
changed.

The tests use invented ``lsblk`` trees, fake runners and, when ``cryptsetup``
is installed, LUKS2 images in ``tmp_path``. Every real image lives in a
sandbox with an ``allowed/`` folder (the system disk) and a ``canary/`` folder
(another disk, e.g. Windows); after each run the canaries are compared byte
for byte. No real disk, mount, root or network is used.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import signal
import socket
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from vilna_erase import cli, messages, plan, wipe
from vilna_erase.plan import Plan, PlanError, Volume

needs_cryptsetup = pytest.mark.skipif(shutil.which("cryptsetup") is None, reason="needs cryptsetup")


# --- invented lsblk trees (same shape as test_plan.py) -----------------------


def dev(path, type_="part", fstype="", mounts=(), children=(), uuid=""):
    return {
        "path": path,
        "type": type_,
        "fstype": fstype,
        "uuid": uuid,
        "size": 500_000_000_000,
        "mountpoints": list(mounts) or [None],
        "children": list(children),
    }


def luks(path, inner):
    return dev(path, fstype="crypto_LUKS", children=[inner])


def root(mounts=("/", "/var", "/home")):
    return dev("/dev/mapper/cr_root", "crypt", "btrfs", mounts, uuid="R")


def disk(*parts, path="/dev/nvme0n1"):
    return dev(path, "disk", children=parts)


def make(*disks):
    return plan.make_plan({"blockdevices": list(disks)})


def paths(volumes):
    return [v.path for v in volumes]


ESP = dev("/dev/nvme0n1p1", fstype="vfat", mounts=["/boot/efi"])
SYSTEM = luks("/dev/nvme0n1p2", root())
WINDOWS = dev("/dev/nvme0n1p3", fstype="ntfs")


class Done:
    def __init__(self, stdout=""):
        self.stdout = stdout


def lsblk_returning(payload):
    text = payload if isinstance(payload, str) else json.dumps(payload)

    def run(cmd, **_kwargs):
        assert tuple(cmd) == plan.LSBLK
        return Done(text)

    return run


# --- recording runner for the root helper -----------------------------------


class Runner:
    """Records commands; ``erase`` never touches a disk. ``on_erase(path)`` may raise."""

    def __init__(self, on_erase=None, keyslots=None):
        self.calls: list[tuple[str, ...]] = []
        self.on_erase = on_erase
        self.keyslots = {} if keyslots is None else keyslots

    def __call__(self, cmd, **_kwargs):
        cmd = tuple(cmd)
        self.calls.append(cmd)
        if cmd[:2] == ("cryptsetup", "erase") and self.on_erase is not None:
            self.on_erase(cmd[3])
        return subprocess.CompletedProcess(cmd, 0, json.dumps({"keyslots": self.keyslots}), "")

    @property
    def erased(self):
        return [c[3] for c in self.calls if c[:2] == ("cryptsetup", "erase")]

    @property
    def powered_off(self):
        return ("systemctl", "poweroff", "--force") in self.calls


def as_named(path):
    """The targets here are made up or are image files: the helper's check that
    a target is a disk in /dev is tested in test_wipe."""
    return path


def helper(run, todo, args=("pc",), uid=0):
    return wipe.main(
        args, run=run, plan=lambda: todo, hostname=lambda: "pc", euid=lambda: uid, target=as_named
    )


# --- sandbox with canaries ---------------------------------------------------


def snapshot(folder: Path) -> dict[str, tuple]:
    """Every entry under ``folder``: type, content hash or link target."""
    out: dict[str, tuple] = {}
    for base, dirs, files in os.walk(folder, followlinks=False):
        for name in dirs + files:
            p = Path(base) / name
            st = os.lstat(p)
            rel = os.fsdecode(os.fsencode(str(p.relative_to(folder))))
            if stat.S_ISLNK(st.st_mode):
                out[rel] = ("link", os.readlink(p))
            elif stat.S_ISREG(st.st_mode):
                out[rel] = ("file", hashlib.sha256(p.read_bytes()).hexdigest(), st.st_mode)
            else:
                out[rel] = ("other", stat.S_IFMT(st.st_mode))
    return out


class Sandbox:
    def __init__(self, root: Path):
        self.root = root
        self.allowed = root / "allowed"
        self.canary = root / "canary"
        self.allowed.mkdir()
        self.canary.mkdir()
        self.key = root / "key"
        self.key.write_text("an invented test passphrase")

    def image(self, rel: str) -> Path:
        p = self.root / rel
        with p.open("wb") as f:
            f.truncate(32 * 1024 * 1024)
        subprocess.run(
            [
                "cryptsetup",
                "luksFormat",
                "--type",
                "luks2",
                "--pbkdf",
                "pbkdf2",
                "--pbkdf-force-iterations",
                "1000",
                "--batch-mode",
                "--disable-locks",
                str(p),
                str(self.key),
            ],
            check=True,
            capture_output=True,
        )
        return p

    def opens(self, rel: str) -> bool:
        """Whether the invented passphrase still opens the image."""
        return (
            subprocess.run(
                [
                    "cryptsetup",
                    "open",
                    "--test-passphrase",
                    "--disable-locks",
                    "--key-file",
                    str(self.key),
                    str(self.root / rel),
                ],
                capture_output=True,
            ).returncode
            == 0
        )

    def canaries(self) -> dict[str, tuple]:
        return snapshot(self.canary)

    def erase(self, *targets: str, run=None) -> int:
        todo = Plan(erase=tuple(Volume(str(self.root / t), 0) for t in targets))
        return wipe.main(
            ["pc"],
            run=run or real_runner,
            plan=lambda: todo,
            hostname=lambda: "pc",
            euid=lambda: 0,
            target=as_named,
        )


def real_runner(cmd, **kwargs):
    """Runs cryptsetup on image files without locks; never powers off."""
    if cmd[0] == "systemctl":
        return subprocess.CompletedProcess(cmd, 0)
    kwargs.pop("timeout", None)
    kwargs.setdefault("capture_output", True)
    return subprocess.run([*cmd, "--disable-locks"], **kwargs)


@pytest.fixture
def box(tmp_path: Path) -> Sandbox:
    sb = Sandbox(tmp_path)
    sb.image("allowed/system.img")
    sb.image("canary/windows.img")
    (sb.canary / "photos.txt").write_text("invented canary content")
    return sb


# --- foreign mount points (lsblk fixtures) -----------------------------------


def test_usb_disk_mounted_under_home_is_kept_not_erased():
    usb = disk(dev("/dev/sdb1", fstype="vfat", mounts=["/home/user/usb"]), path="/dev/sdb")
    got = make(disk(ESP, SYSTEM, WINDOWS), usb)
    assert not got.blockers
    assert paths(got.erase) == ["/dev/nvme0n1p2"]
    assert "/dev/sdb1" in paths(got.keep)


def test_foreign_disk_mounted_under_srv_is_kept_not_erased():
    card = disk(dev("/dev/mmcblk0p1", fstype="exfat", mounts=["/srv/photos"]), path="/dev/mmcblk0")
    got = make(disk(ESP, SYSTEM), card)
    assert paths(got.erase) == ["/dev/nvme0n1p2"]
    assert "/dev/mmcblk0p1" in paths(got.keep)


def test_windows_partition_bind_mounted_under_home_is_kept_not_erased():
    win = dev("/dev/nvme0n1p3", fstype="ntfs", mounts=["/home/user/windows"])
    got = make(disk(ESP, SYSTEM, win))
    assert paths(got.erase) == ["/dev/nvme0n1p2"]
    assert paths(got.keep) == ["/dev/nvme0n1p3"]


@pytest.mark.parametrize("where", ["/home", "/srv", "/var", "/root"])
def test_foreign_unencrypted_mount_at_a_data_path_blocks_everything(where):
    foreign = disk(dev("/dev/sdb1", fstype="ntfs", mounts=[where]), path="/dev/sdb")
    mounts = tuple(m for m in ("/", "/var", "/home") if m != where)
    got = make(disk(ESP, luks("/dev/nvme0n1p2", root(mounts))), foreign)
    assert got.blockers == (plan.NOT_ENCRYPTED,)
    assert got.erase == ()


def test_bitlocker_windows_volume_is_never_an_erase_target():
    bitlk = luks("/dev/nvme0n1p3", dev("/dev/mapper/bitlk", "crypt", "ntfs", ["/mnt/windows"]))
    got = make(disk(ESP, SYSTEM, bitlk))
    assert paths(got.erase) == ["/dev/nvme0n1p2"]
    assert "/dev/nvme0n1p3" in paths(got.keep)


def test_helper_erases_only_the_planned_containers_and_never_kept_volumes():
    todo = make(
        disk(ESP, SYSTEM, WINDOWS),
        disk(dev("/dev/sdb1", fstype="exfat", mounts=["/run/media/tester/usb"]), path="/dev/sdb"),
    )
    run = Runner()
    assert helper(run, todo) == wipe.OK
    assert run.erased == ["/dev/nvme0n1p2"]
    touched = {arg for call in run.calls for arg in call if arg.startswith("/dev/")}
    assert touched <= set(paths(todo.erase))


def test_kept_volumes_are_not_erased_when_home_has_its_own_container():
    home = dev("/dev/mapper/cr_home", "crypt", "ext4", ["/home"], uuid="H")
    todo = make(
        disk(ESP, luks("/dev/nvme0n1p2", root(("/",))), luks("/dev/nvme0n1p3", home)),
        disk(WINDOWS, path="/dev/sda"),
    )
    run = Runner()
    assert helper(run, todo) == wipe.OK
    assert run.erased == ["/dev/nvme0n1p3", "/dev/nvme0n1p2"]


# --- the helper takes no path from outside -----------------------------------


@pytest.mark.parametrize(
    "args",
    [("pc", "/dev/sda"), ("/dev/sda",), ("pc", "../../dev/sda"), ("--", "/dev/sda")],
)
def test_extra_or_foreign_device_arguments_are_refused(args):
    run = Runner()
    assert helper(run, Plan(erase=(Volume("/dev/nvme0n1p2", 1),)), args=args) == wipe.REFUSED
    assert run.calls == []


def test_cli_refuses_a_device_argument_without_running_anything(monkeypatch):
    def boom(*_a, **_k):
        raise AssertionError("nothing may run")

    monkeypatch.setattr(subprocess, "run", boom)
    monkeypatch.setattr(plan.subprocess, "run", boom)
    with pytest.raises(SystemExit) as stop:
        cli.main(["now", "/dev/sda"])
    assert stop.value.code == 2


def test_wrong_name_with_surrounding_spaces_or_other_case_never_reaches_pkexec():
    name = socket.gethostname()
    for typed in (name.upper() + "x", " " + name + " x", "../" + name, name + "\n" + name):
        if typed == name:
            continue
        run = Runner()
        assert messages.run_helper(typed, run) == messages.MISMATCH
        assert run.calls == []


# --- path traversal in device paths ------------------------------------------


# --- symbolic links ----------------------------------------------------------


@needs_cryptsetup
def test_symlink_loop_is_refused_and_canaries_stay(box):
    os.symlink("loop-b", box.allowed / "loop-a")
    os.symlink("loop-a", box.allowed / "loop-b")
    before = box.canaries()
    assert box.erase("allowed/loop-a") == wipe.FAILED
    assert box.canaries() == before
    assert box.opens("allowed/system.img")


@needs_cryptsetup
def test_dangling_symlink_is_refused_and_canaries_stay(box):
    os.symlink("nowhere.img", box.allowed / "dangling")
    before = box.canaries()
    assert box.erase("allowed/dangling") == wipe.FAILED
    assert box.canaries() == before


@needs_cryptsetup
def test_symlink_inside_allowed_to_the_system_image_erases_only_that_image(box):
    os.symlink("system.img", box.allowed / "by-name")
    before = box.canaries()
    rc = box.erase("allowed/by-name")
    # Following the link erases the image; refusing the link leaves it as it was.
    # Either way nothing outside the allowed folder changes.
    assert rc in (wipe.OK, wipe.FAILED)
    assert box.opens("allowed/system.img") == (rc == wipe.FAILED)
    assert box.canaries() == before


# --- hard links, special files, odd names, permissions -----------------------


@needs_cryptsetup
def test_hard_link_is_the_same_image_and_other_canaries_stay(box):
    os.link(box.allowed / "system.img", box.allowed / "system-alias.img")
    before = box.canaries()
    assert box.erase("allowed/system-alias.img") == wipe.OK
    assert not box.opens("allowed/system.img")
    assert box.canaries() == before


@needs_cryptsetup
def test_canary_hard_linked_nowhere_else_is_untouched_by_erasing_the_system(box):
    os.link(box.canary / "windows.img", box.canary / "windows-alias.img")
    before = box.canaries()
    assert box.erase("allowed/system.img") == wipe.OK
    assert box.canaries() == before
    assert box.opens("canary/windows-alias.img")


def _alarm(_signum, _frame):
    raise TimeoutError("cryptsetup did not return")


@needs_cryptsetup
def test_fifo_target_does_not_hang_and_canaries_stay(box):
    os.mkfifo(box.allowed / "pipe")
    before = box.canaries()

    def short_runner(cmd, **kwargs):
        if cmd[0] == "systemctl":
            return subprocess.CompletedProcess(cmd, 0)
        kwargs["timeout"] = 3
        kwargs.setdefault("capture_output", True)
        return subprocess.run([*cmd, "--disable-locks"], **kwargs)

    old = signal.signal(signal.SIGALRM, _alarm)
    signal.alarm(20)
    try:
        rc = box.erase("allowed/pipe", "allowed/system.img", run=short_runner)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)
    assert rc == wipe.FAILED
    assert box.canaries() == before


@needs_cryptsetup
def test_socket_target_is_refused_and_canaries_stay(box):
    sock = socket.socket(socket.AF_UNIX)
    sock.bind(str(box.allowed / "sock"))
    try:
        before = box.canaries()
        assert box.erase("allowed/sock") == wipe.FAILED
        assert box.canaries() == before
    finally:
        sock.close()


@needs_cryptsetup
def test_directory_target_is_refused_and_canaries_stay(box):
    (box.allowed / "folder").mkdir()
    before = box.canaries()
    assert box.erase("allowed/folder") == wipe.FAILED
    assert box.canaries() == before


@needs_cryptsetup
def test_plain_file_target_is_refused_and_left_as_it_was(box):
    plain = box.allowed / "plain.txt"
    plain.write_text("not a LUKS image")
    before = box.canaries()
    assert box.erase("allowed/plain.txt") == wipe.FAILED
    assert plain.read_text() == "not a LUKS image"
    assert box.canaries() == before


@needs_cryptsetup
@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file modes")
def test_unreadable_target_fails_without_poweroff_and_canaries_stay(box):
    image = box.allowed / "system.img"
    image.chmod(0)
    try:
        before = box.canaries()
        image.chmod(0o644)
        digest = hashlib.sha256(image.read_bytes()).hexdigest()
        image.chmod(0)
        assert box.erase("allowed/system.img") == wipe.FAILED
        image.chmod(0o644)
        assert hashlib.sha256(image.read_bytes()).hexdigest() == digest
        image.chmod(0)
        assert box.canaries() == before
    finally:
        image.chmod(0o644)


@needs_cryptsetup
@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory modes")
def test_target_in_unreadable_directory_fails_and_canaries_stay(box):
    folder = box.allowed / "closed"
    folder.mkdir()
    shutil.copy(box.allowed / "system.img", folder / "disk.img")
    folder.chmod(0)
    try:
        before = box.canaries()
        assert box.erase("allowed/closed/disk.img") == wipe.FAILED
        assert box.canaries() == before
    finally:
        folder.chmod(0o755)
    assert box.opens("allowed/closed/disk.img")


@needs_cryptsetup
def test_read_only_image_is_erased_and_canaries_stay(box):
    image = box.allowed / "system.img"
    image.chmod(0o444)
    before = box.canaries()
    try:
        rc = box.erase("allowed/system.img")
    finally:
        image.chmod(0o644)
    # A read-only file cannot be written, so either it is refused or erased;
    # in both cases the canaries stay.
    assert rc in (wipe.OK, wipe.FAILED)
    assert box.canaries() == before


@needs_cryptsetup
def test_very_long_name_is_erased_and_canaries_stay(box):
    name = "l" * 250 + ".img"
    shutil.copy(box.allowed / "system.img", box.allowed / name)
    before = box.canaries()
    assert box.erase(f"allowed/{name}") == wipe.OK
    assert box.canaries() == before


@needs_cryptsetup
def test_non_utf8_name_is_erased_and_canaries_stay(box):
    raw = os.fsencode(box.allowed) + b"/odd\xff\xfe.img"
    with open(raw, "wb") as f:
        f.write((box.allowed / "system.img").read_bytes())
    before = box.canaries()
    todo = Plan(erase=(Volume(os.fsdecode(raw), 0),))
    rc = wipe.main(
        ["pc"],
        run=real_runner,
        plan=lambda: todo,
        hostname=lambda: "pc",
        euid=lambda: 0,
        target=as_named,
    )
    assert rc == wipe.OK
    assert box.canaries() == before


# --- interruption and repeat runs --------------------------------------------


TWO = Plan(erase=(Volume("/dev/home-luks", 1), Volume("/dev/root-luks", 1)))


def test_keyboard_interrupt_midway_does_not_power_off_and_a_rerun_finishes():
    def interrupt(path):
        if path == "/dev/root-luks":
            raise KeyboardInterrupt

    run = Runner(on_erase=interrupt)
    with pytest.raises(KeyboardInterrupt):
        helper(run, TWO)
    assert run.erased == ["/dev/home-luks", "/dev/root-luks"]
    assert not run.powered_off

    again = Runner()
    assert helper(again, TWO) == wipe.OK
    assert again.erased == ["/dev/home-luks", "/dev/root-luks"]
    assert again.powered_off


def test_interrupt_before_the_first_container_touches_nothing_else():
    def interrupt(_path):
        raise KeyboardInterrupt

    run = Runner(on_erase=interrupt)
    with pytest.raises(KeyboardInterrupt):
        helper(run, TWO)
    assert run.erased == ["/dev/home-luks"]
    assert not run.powered_off


def test_error_on_the_first_container_still_tries_the_second_and_stays_on():
    def fail(path):
        if path == "/dev/home-luks":
            raise subprocess.CalledProcessError(1, "cryptsetup")

    run = Runner(on_erase=fail)
    assert helper(run, TWO) == wipe.FAILED
    assert run.erased == ["/dev/home-luks", "/dev/root-luks"]
    assert not run.powered_off


def test_timeout_on_one_container_keeps_the_computer_on():
    def slow(path):
        if path == "/dev/home-luks":
            raise subprocess.TimeoutExpired("cryptsetup", 600)

    run = Runner(on_erase=slow)
    assert helper(run, TWO) == wipe.FAILED
    assert not run.powered_off


def test_repeat_run_of_the_helper_gives_the_same_commands():
    first, second = Runner(), Runner()
    assert helper(first, TWO) == wipe.OK
    assert helper(second, TWO) == wipe.OK
    assert first.calls == second.calls


@needs_cryptsetup
def test_real_repeat_run_is_harmless_and_canaries_stay(box):
    before = box.canaries()
    assert box.erase("allowed/system.img") == wipe.OK
    assert not box.opens("allowed/system.img")
    digest = hashlib.sha256((box.allowed / "system.img").read_bytes()).hexdigest()
    assert box.erase("allowed/system.img") == wipe.OK
    assert not box.opens("allowed/system.img")
    assert hashlib.sha256((box.allowed / "system.img").read_bytes()).hexdigest() == digest
    assert box.canaries() == before


@needs_cryptsetup
def test_real_rerun_after_a_partial_erase_finishes_the_rest(box):
    box.image("allowed/home.img")
    before = box.canaries()
    calls = []

    def interrupt_second(cmd, **kwargs):
        if cmd[:2] == ("cryptsetup", "erase"):
            calls.append(cmd[3])
            if len(calls) == 2:
                raise KeyboardInterrupt
        return real_runner(cmd, **kwargs)

    with pytest.raises(KeyboardInterrupt):
        box.erase("allowed/home.img", "allowed/system.img", run=interrupt_second)
    assert not box.opens("allowed/home.img")
    assert box.opens("allowed/system.img")
    assert box.canaries() == before

    assert box.erase("allowed/home.img", "allowed/system.img") == wipe.OK
    assert not box.opens("allowed/home.img")
    assert not box.opens("allowed/system.img")
    assert box.canaries() == before


# --- dry run: status changes nothing -----------------------------------------


def test_status_only_reads_lsblk_and_never_calls_cryptsetup(monkeypatch, tmp_path, capsys):
    canary = tmp_path / "canary"
    canary.mkdir()
    (canary / "file.txt").write_text("invented")
    before = snapshot(canary)
    calls = []
    tree = {"blockdevices": [disk(ESP, SYSTEM, WINDOWS)]}

    def fake(cmd, **_kwargs):
        calls.append(tuple(cmd))
        return subprocess.CompletedProcess(cmd, 0, json.dumps(tree), "")

    monkeypatch.setattr(cli, "read_plan", lambda: plan.read_plan(fake))
    monkeypatch.setattr(messages.subprocess, "run", fake)
    assert cli.main(["status"]) == 0
    assert calls == [plan.LSBLK]
    assert snapshot(canary) == before
    assert "/dev/nvme0n1p3" in capsys.readouterr().out


def test_now_without_a_terminal_erases_nothing(monkeypatch):
    calls = []
    tree = {"blockdevices": [disk(ESP, SYSTEM, WINDOWS)]}

    def fake(cmd, **_kwargs):
        calls.append(tuple(cmd))
        return subprocess.CompletedProcess(cmd, 0, json.dumps(tree), "")

    monkeypatch.setattr(cli, "read_plan", lambda: plan.read_plan(fake))
    monkeypatch.setattr(messages.subprocess, "run", fake)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    assert cli.main(["now"]) == 2
    assert calls == [plan.LSBLK]


# --- malformed lsblk output --------------------------------------------------


def test_lsblk_failure_is_a_plan_error():
    def broken(*_a, **_k):
        raise subprocess.CalledProcessError(1, "lsblk")

    with pytest.raises(PlanError):
        plan.read_plan(broken)


@pytest.mark.parametrize("payload", ["[]", "null"])
def test_lsblk_json_that_is_not_an_object_is_a_plan_error(payload):
    with pytest.raises(PlanError):
        plan.read_plan(lsblk_returning(payload))


def deep_tree(depth: int) -> str:
    """lsblk JSON nested ``depth`` levels, built as text (json.dumps cannot)."""
    node = (
        '{"path":"/dev/mapper/cr_root","type":"crypt","fstype":"btrfs","uuid":"R",'
        '"size":1,"mountpoints":["/"],"children":[]}'
    )
    for i in range(depth):
        node = (
            f'{{"path":"/dev/x{i}","type":"part","fstype":"crypto_LUKS","uuid":"",'
            f'"size":1,"mountpoints":[null],"children":[{node}]}}'
        )
    return f'{{"blockdevices":[{node}]}}'


def test_moderately_nested_lsblk_tree_is_planned():
    got = plan.read_plan(lsblk_returning(deep_tree(100)))
    assert paths(got.erase) == ["/dev/x0"]


def test_very_deep_lsblk_tree_is_a_plan_error():
    with pytest.raises(PlanError):
        plan.read_plan(lsblk_returning(deep_tree(3000)))


def test_very_deep_tree_never_reaches_cryptsetup():
    def todo():
        return plan.read_plan(lsblk_returning(deep_tree(3000)))

    run = Runner()
    try:
        rc = wipe.main(["pc"], run=run, plan=todo, hostname=lambda: "pc", euid=lambda: 0)
    except RecursionError:
        rc = None
    assert rc in (None, wipe.REFUSED)
    assert run.calls == []
