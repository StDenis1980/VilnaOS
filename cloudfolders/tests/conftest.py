# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

import pytest

from vilna_cloudfolders.service import CloudFolders, Result


class FakeRunner:
    """Stands in for systemctl, onedrive, rclone, gio and journalctl; records every call."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.answers: dict[str, Result] = {}

    def __call__(self, cmd, timeout):
        cmd = list(cmd)
        self.calls.append(cmd)
        for key, result in self.answers.items():
            if key in " ".join(cmd):
                return result
        if cmd[:3] == ["systemctl", "--user", "is-active"]:
            return Result(3)
        if cmd[0] == "journalctl":
            return Result(0, "")
        return Result(0, "")

    def ran(self, *words: str) -> bool:
        return any(all(w in c for w in words) for c in self.calls)


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / ".config"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / ".cache"))
    return tmp_path


@pytest.fixture
def runner():
    return FakeRunner()


@pytest.fixture
def cf(home, runner):
    c = CloudFolders(run=runner)
    c.add_account("onedrive")
    return c
