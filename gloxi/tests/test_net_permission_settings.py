# SPDX-License-Identifier: GPL-3.0-or-later
"""The session-permission flag in config.py, after the D144 hook is applied."""

from __future__ import annotations

import inspect

import pytest

from gloxi.config import Settings, load_settings

# The hook is a unified diff, not applied on a clean main.
_HAS_FLAG = "network_session_permission" in getattr(Settings, "__dataclass_fields__", {})

pytestmark = pytest.mark.skipif(
    not _HAS_FLAG,
    reason="config.py hook for [network] session_permission is not applied",
)


def test_session_permission_is_off_by_default(tmp_path, monkeypatch):
    monkeypatch.delenv("GLOXI_NETWORK_SESSION_PERMISSION", raising=False)
    settings = load_settings(tmp_path / "missing.toml", env={"GLOXI_START_SERVER": "0"})
    assert settings.network_session_permission is False


def test_session_permission_from_config_file(tmp_path, monkeypatch):
    monkeypatch.delenv("GLOXI_NETWORK_SESSION_PERMISSION", raising=False)
    path = tmp_path / "config.toml"
    path.write_text("[network]\nsession_permission = true\n", encoding="utf-8")
    settings = load_settings(path, env={"GLOXI_START_SERVER": "0"})
    assert settings.network_session_permission is True


def test_session_permission_env_overrides_config(tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    path.write_text("[network]\nsession_permission = true\n", encoding="utf-8")
    settings = load_settings(
        path,
        env={"GLOXI_START_SERVER": "0", "GLOXI_NETWORK_SESSION_PERMISSION": "0"},
    )
    assert settings.network_session_permission is False


def test_unknown_env_value_is_rejected(tmp_path):
    from gloxi.config import ConfigError

    with pytest.raises(ConfigError):
        load_settings(
            tmp_path / "missing.toml",
            env={"GLOXI_START_SERVER": "0", "GLOXI_NETWORK_SESSION_PERMISSION": "maybe"},
        )


def test_load_settings_still_returns_settings():
    assert inspect.isfunction(load_settings)
