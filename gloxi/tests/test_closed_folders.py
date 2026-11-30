# SPDX-License-Identifier: GPL-3.0-or-later
"""A folder Gloxi cannot look into gives a plain answer, never a traceback."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from gloxi.check import free_space
from gloxi.config import ConfigError, load_settings
from gloxi.engine import MODELS, verified

pytestmark = pytest.mark.skipif(
    not hasattr(os, "geteuid") or os.geteuid() == 0,
    reason="root looks into any folder",
)


@pytest.fixture
def closed(tmp_path: Path):
    folder = tmp_path / "closed"
    folder.mkdir()
    folder.chmod(0)
    yield folder
    folder.chmod(0o700)


def test_a_model_in_a_closed_folder_is_not_there(closed):
    assert verified(MODELS[0], closed) is None


def test_free_space_under_a_closed_folder_is_unknown(closed):
    assert free_space(closed / "gloxi" / "models") is None


def test_settings_in_a_closed_folder_are_a_config_error(closed):
    with pytest.raises(ConfigError):
        load_settings(closed / "config.toml", env={})
