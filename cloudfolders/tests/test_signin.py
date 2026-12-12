# SPDX-License-Identifier: GPL-3.0-or-later
"""Signing in through the two programs' own sign-in, with stand-in programs on PATH."""

import os
import stat

import pytest

from vilna_cloudfolders import signin
from vilna_cloudfolders.settings import Account

GOOD = "https://login.microsoftonline.com/common/oauth2/nativeclient?code=M.abc123"

FAKE_ONEDRIVE = """#!/bin/sh
# Stands in for `onedrive --confdir C --auth-files A:R ...`.
while [ $# -gt 0 ]; do
  case "$1" in
    --confdir) conf="$2"; shift ;;
    --auth-files) files="$2"; shift ;;
  esac
  shift
done
auth="${files%%:*}"; response="${files#*:}"
echo "https://login.microsoftonline.com/common/oauth2/v2.0/authorize?client_id=x" > "$auth"
i=0
while [ ! -s "$response" ] && [ $i -lt 100 ]; do sleep 0.05; i=$((i+1)); done
grep -q "code=" "$response" 2>/dev/null || exit 1
echo token > "$conf/refresh_token"
# The real client goes on to walk the whole account after signing in.
sleep 30
"""

FAKE_RCLONE = """#!/bin/sh
echo "If your browser doesn't open automatically go to the following link: http://127.0.0.1:53682/auth?state=Ab-1_x"
echo "Waiting for code..."
exit 0
"""


@pytest.fixture
def programs(home, tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, text in (("onedrive", FAKE_ONEDRIVE), ("rclone", FAKE_RCLONE)):
        path = bin_dir / name
        path.write_text(text)
        path.chmod(path.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    return Account(id="onedrive")


def test_rclone_link_is_opened(programs):
    opened = []
    signin.sign_in_rclone(programs, opened.append)
    assert opened == ["http://127.0.0.1:53682/auth?state=Ab-1_x"]


def test_pasted_address_finishes_the_sign_in(programs):
    opened = []
    signin.sign_in_onedrive(programs, opened.append, lambda: f"  {GOOD}\n", wait=10)
    assert opened[0].startswith(signin.AUTH_PREFIX)
    assert (programs.confdir() / "refresh_token").is_file()


@pytest.mark.parametrize(
    "answer",
    [
        None,
        "",
        "https://evil.example/nativeclient?code=1",
        "https://login.microsoftonline.com/common/oauth2/nativeclient?error=denied",
        GOOD + " extra",
    ],
)
def test_wrong_or_no_address_is_refused_and_nothing_is_signed_in(programs, answer):
    with pytest.raises(signin.SignInError):
        signin.sign_in_onedrive(programs, lambda _u: None, lambda: answer, wait=10)
    assert not (programs.confdir() / "refresh_token").exists()


def test_missing_program_is_an_error_not_a_crash(home, monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path / "nothing"))
    with pytest.raises(signin.SignInError, match="not installed"):
        signin.sign_in_rclone(Account(id="onedrive"), lambda _u: None)
