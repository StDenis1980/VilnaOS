# SPDX-License-Identifier: GPL-3.0-or-later
import json
import os
import shutil
import socket
import stat
import subprocess

import pytest

from vilna_erase import messages, wipe
from vilna_erase.plan import NOT_ENCRYPTED, Plan, Volume


class Runner:
    def __init__(self, keyslots=None, fail=False):
        self.calls, self.keyslots, self.fail = [], keyslots or {}, fail

    def __call__(self, cmd, **_kwargs):
        self.calls.append(tuple(cmd))
        if self.fail and cmd[:2] == ("cryptsetup", "erase"):
            raise subprocess.CalledProcessError(1, cmd)
        return subprocess.CompletedProcess(cmd, 0, json.dumps({"keyslots": self.keyslots}), "")


PLAN = Plan(erase=(Volume("/dev/x2", 1),))


def as_named(path):
    """For made-up devices and image files: the real check wants a disk in /dev."""
    return path


def helper(run, plan=PLAN, args=("pc",), uid=0, target=as_named):
    return wipe.main(
        args, run=run, plan=lambda: plan, hostname=lambda: "pc", euid=lambda: uid, target=target
    )


def test_erases_then_switches_off():
    run = Runner()
    assert helper(run) == wipe.OK
    assert run.calls[0] == ("cryptsetup", "erase", "--batch-mode", "/dev/x2")
    assert run.calls[-1] == ("systemctl", "poweroff", "--force")


@pytest.mark.parametrize(
    "kwargs",
    [{"args": ()}, {"args": ("other",)}, {"args": ("pc", "/dev/x")}, {"uid": 1000}]
    + [{"plan": Plan(blockers=(NOT_ENCRYPTED,))}, {"plan": Plan()}],
)
def test_refusals_touch_nothing(kwargs):
    run = Runner()
    assert helper(run, **kwargs) == wipe.REFUSED
    assert run.calls == []


@pytest.mark.parametrize("run", [Runner(fail=True), Runner(keyslots={"1": {}})])
def test_a_failed_erase_keeps_the_computer_on(run):
    assert helper(run) == wipe.FAILED
    assert ("systemctl", "poweroff", "--force") not in run.calls


@pytest.mark.parametrize("path", ["image", "/dev/null", "/dev/no-such-disk", "/dev/.."])
def test_only_a_disk_in_dev_is_erased(tmp_path, path):
    if path == "image":
        (tmp_path / path).write_bytes(b"x")
        path = str(tmp_path / path)
    run = Runner()
    assert helper(run, Plan(erase=(Volume(path, 1),)), target=wipe.block_device) == wipe.FAILED
    assert run.calls == []


def test_a_link_to_a_disk_is_followed_and_the_disk_itself_is_erased(monkeypatch):
    # /dev/mapper/… (LUKS on LVM) is a link to /dev/dm-N.
    monkeypatch.setattr(wipe.os.path, "realpath", lambda _p: "/dev/dm-3")
    monkeypatch.setattr(wipe.os, "stat", lambda _p: os.stat_result((stat.S_IFBLK, *[0] * 9)))
    run = Runner()
    plan = Plan(erase=(Volume("/dev/mapper/vg-data", 1),))
    assert helper(run, plan, target=wipe.block_device) == wipe.OK
    assert run.calls[0][-1] == run.calls[1][-1] == "/dev/dm-3"


@pytest.mark.parametrize("slot", ["ENABLED", "DISABLED"])
def test_luks1_is_reported_erased_only_with_every_slot_empty(slot):
    def run(cmd, **_kwargs):
        if "--dump-json-metadata" in cmd:
            raise subprocess.CalledProcessError(1, cmd)
        slots = [f"Key Slot {n}: DISABLED" for n in range(7)] + [f"Key Slot 7: {slot}"]
        return subprocess.CompletedProcess(cmd, 0, "\n".join(slots), "")

    assert wipe.erase(PLAN, run, target=as_named) == ([] if slot == "DISABLED" else ["/dev/x2"])


def test_wrong_name_never_reaches_pkexec():
    run = Runner()
    assert messages.run_helper(socket.gethostname() + "x", run) == messages.MISMATCH
    assert run.calls == []


@pytest.mark.skipif(not shutil.which("cryptsetup"), reason="needs cryptsetup")
@pytest.mark.parametrize("version", ["luks1", "luks2"])
def test_real_volume_cannot_be_opened_afterwards(tmp_path, version):
    """On a file, without root: the password worked before and nothing works after."""
    image = tmp_path / "disk.img"
    with image.open("wb") as f:
        f.truncate(32 * 1024 * 1024)
    key = tmp_path / "key"
    key.write_text("a test passphrase")
    cheap = ["--pbkdf", "pbkdf2", "--pbkdf-force-iterations", "1000"]
    quiet = ["--batch-mode", "--disable-locks"]
    subprocess.run(
        ["cryptsetup", "luksFormat", "--type", version, *cheap, *quiet, str(image), str(key)],
        check=True,
    )
    opens = ["cryptsetup", "open", "--test-passphrase", "--disable-locks", "--key-file", str(key)]
    assert subprocess.run([*opens, str(image)]).returncode == 0

    def run(cmd, **kwargs):
        return subprocess.run([*cmd, "--disable-locks"], **kwargs)

    plan = Plan(erase=(Volume(str(image), 0),))
    assert wipe.erase(plan, run, target=as_named) == []
    assert subprocess.run([*opens, str(image)], capture_output=True).returncode != 0
