# SPDX-License-Identifier: GPL-3.0-or-later
"""Where Gloxi finds Herkos: the session socket, or HERKOS_SOCKET (ADR 0025)."""

from pathlib import Path

import pytest

from herkos.config import socket_path


def test_session_socket_by_default(monkeypatch):
    monkeypatch.delenv("HERKOS_SOCKET", raising=False)
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/run/user/1000")
    assert socket_path() == Path("/run/user/1000/vilna/herkos.sock")


def test_gloxid_points_at_the_system_herkos(monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/run/user/1000")
    monkeypatch.setenv("HERKOS_SOCKET", "/run/herkos/herkos.sock")
    assert socket_path() == Path("/run/herkos/herkos.sock")


def test_a_relative_herkos_socket_is_ignored(monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/run/user/1000")
    monkeypatch.setenv("HERKOS_SOCKET", "herkos.sock")
    assert socket_path() == Path("/run/user/1000/vilna/herkos.sock")


def test_tilde_can_be_another_persons_home(tmp_path):
    # gloxid reads the system Herkos's folders for the person it serves (ADR 0025).
    from herkos.config import load_config

    home = tmp_path / "person"
    missing = tmp_path / "none.toml"
    assert load_config(missing, home=home).allowed_roots == (home / "Documents",)
    cfg = tmp_path / "config.toml"
    cfg.write_text('allowed_roots = ["~", "~/Desktop", "/srv/x"]\n')
    assert load_config(cfg, home=home).allowed_roots == (home, home / "Desktop", Path("/srv/x"))


def test_read_files_are_absolute_files(tmp_path):
    from herkos.config import ConfigError, load_config

    good = tmp_path / "good.toml"
    good.write_text('read_files = ["~/Downloads/report.txt"]\n', encoding="utf-8")
    config = load_config(good, home=tmp_path)
    assert config.read_files == (tmp_path / "Downloads" / "report.txt",)
    for bad in ('read_files = ["report.txt"]', 'read_files = "x"', "read_files = [1]"):
        path = tmp_path / "bad.toml"
        path.write_text(bad + "\n", encoding="utf-8")
        with pytest.raises(ConfigError):
            load_config(path, home=tmp_path)
