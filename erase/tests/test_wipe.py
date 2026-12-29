# SPDX-License-Identifier: GPL-3.0-or-later
import json
import shutil
import socket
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


def helper(run, plan=PLAN, args=("pc",), uid=0):
    return wipe.main(args, run=run, plan=lambda: plan, hostname=lambda: "pc", euid=lambda: uid)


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


def test_wrong_name_never_reaches_pkexec():
    run = Runner()
    assert messages.run_helper(socket.gethostname() + "x", run) == messages.MISMATCH
    assert run.calls == []


@pytest.mark.skipif(not shutil.which("cryptsetup"), reason="needs cryptsetup")
def test_real_luks2_volume_cannot_be_opened_afterwards(tmp_path):
    """On a file, without root: the password worked before and nothing works after."""
    image = tmp_path / "disk.img"
    with image.open("wb") as f:
        f.truncate(32 * 1024 * 1024)
    key = tmp_path / "key"
    key.write_text("a test passphrase")
    cheap = ["--pbkdf", "pbkdf2", "--pbkdf-force-iterations", "1000"]
    quiet = ["--batch-mode", "--disable-locks"]
    subprocess.run(
        ["cryptsetup", "luksFormat", "--type", "luks2", *cheap, *quiet, str(image), str(key)],
        check=True,
    )
    opens = ["cryptsetup", "open", "--test-passphrase", "--disable-locks", "--key-file", str(key)]
    assert subprocess.run([*opens, str(image)]).returncode == 0

    def run(cmd, **kwargs):
        return subprocess.run([*cmd, "--disable-locks"], **kwargs)

    assert wipe.erase(Plan(erase=(Volume(str(image), 0),)), run) == []
    assert subprocess.run([*opens, str(image)], capture_output=True).returncode != 0
