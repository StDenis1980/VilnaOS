# SPDX-License-Identifier: GPL-3.0-or-later
"""Settings for the weather cache flag (D128). Skips if the config diff is not applied."""

from __future__ import annotations

from pathlib import Path

import pytest

from gloxi import config

pytestmark = pytest.mark.skipif(
    "weather_cache" not in getattr(config.Settings, "__dataclass_fields__", {}),
    reason="config.py without the proposed [weather] cache (diff not applied)",
)


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def test_weather_cache_flag_is_off_by_default(tmp_path: Path):
    path = _write(tmp_path / "config.toml", "")
    settings = config.load_settings(path, env={})
    assert settings.weather_cache is False
    assert settings.weather_daily_limit == 1000


def test_weather_cache_flag_from_config_and_env(tmp_path: Path):
    path = _write(tmp_path / "config.toml", "[weather]\ncache = true\ndaily_limit = 25\n")
    settings = config.load_settings(path, env={})
    assert settings.weather_cache is True
    assert settings.weather_daily_limit == 25
    off = config.load_settings(path, env={"GLOXI_WEATHER_CACHE": "0"})
    assert off.weather_cache is False
    assert (
        config.load_settings(path, env={"GLOXI_WEATHER_DAILY_LIMIT": "7"}).weather_daily_limit == 7
    )


def test_weather_cache_broken_flag_is_an_error(tmp_path: Path):
    path = _write(tmp_path / "config.toml", "[weather]\ncache = maybe\n")
    with pytest.raises(config.ConfigError):
        config.load_settings(path, env={})


def test_weather_daily_limit_rejects_a_fraction_and_a_boolean(tmp_path: Path):
    path = _write(tmp_path / "config.toml", "[weather]\ndaily_limit = 1.5\n")
    with pytest.raises(config.ConfigError):
        config.load_settings(path, env={})
    path = _write(tmp_path / "config.toml", "[weather]\ndaily_limit = true\n")
    with pytest.raises(config.ConfigError):
        config.load_settings(path, env={})


def test_weather_daily_limit_zero_is_allowed(tmp_path: Path):
    path = _write(tmp_path / "config.toml", "[weather]\ndaily_limit = 0\n")
    assert config.load_settings(path, env={}).weather_daily_limit == 0
