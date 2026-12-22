# SPDX-License-Identifier: GPL-3.0-or-later
"""Flipping [memory] enabled keeps the rest of the config and always leaves valid TOML."""

from __future__ import annotations

import tomllib

import pytest

from gloxi.config import ConfigError, load_settings
from gloxi.config_edit import set_flag


def flip(tmp_path, text, value=True):
    path = tmp_path / "gloxi" / "config.toml"
    if text is not None:
        path.parent.mkdir(parents=True)
        path.write_text(text, encoding="utf-8")
    set_flag("memory", "enabled", value, path)
    return path


def test_creates_the_file(tmp_path):
    path = flip(tmp_path, None)
    assert load_settings(path, env={}).memory_enabled is True


def test_changes_only_the_switch_and_keeps_comments(tmp_path):
    text = (
        "# mine\n[chat]\nhelp = true\n\n[memory]\nenabled = false  # off\n"
        "share_with_cloud = false\n\n[tools]\nenabled = true\n"
    )
    path = flip(tmp_path, text)
    new = path.read_text(encoding="utf-8")
    assert "# mine" in new and "# off" in new
    data = tomllib.loads(new)
    assert data["memory"] == {"enabled": True, "share_with_cloud": False}
    assert data["tools"] == {"enabled": True} and data["chat"] == {"help": True}


def test_adds_the_key_or_the_table(tmp_path):
    assert (
        tomllib.loads(flip(tmp_path, "[memory]\nshare_with_cloud = false\n").read_text())["memory"][
            "enabled"
        ]
        is True
    )
    other = tmp_path / "other"
    other.mkdir()
    path = flip(other, "[chat]\nhelp = true")
    data = tomllib.loads(path.read_text())
    assert data["memory"]["enabled"] is True and data["chat"]["help"] is True


def test_off_again(tmp_path):
    path = flip(tmp_path, "[memory]\nenabled = true\n", value=False)
    assert load_settings(path, env={}).memory_enabled is False


def test_a_broken_file_is_not_made_worse(tmp_path):
    path = tmp_path / "gloxi" / "config.toml"
    path.parent.mkdir(parents=True)
    path.write_text("[memory\nenabled = ", encoding="utf-8")
    before = path.read_text()
    with pytest.raises(ConfigError):
        set_flag("memory", "enabled", True, path)
    assert path.read_text() == before
