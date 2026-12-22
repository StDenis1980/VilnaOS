# SPDX-License-Identifier: GPL-3.0-or-later
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _environment(monkeypatch):
    """Source (English) strings whatever the developer's locale, and no real engine."""
    monkeypatch.setenv("LANGUAGE", "en")
    # Never start a real llama-server from the tests, even if one is installed.
    monkeypatch.setenv("GLOXI_START_SERVER", "0")
    # The tests are a "test build" too: nothing goes into the developer's own record.
    monkeypatch.setenv("GLOXI_USAGE_LOG", "0")


@pytest.fixture(autouse=True)
def _voice_stand_ins_count_as_pinned(monkeypatch):
    from voice_stand_ins import STAND_INS

    from gloxi.voice import store

    real = store.pinned
    monkeypatch.setattr(store, "pinned", lambda path, model: path in STAND_INS or real(path, model))
    yield
    STAND_INS.clear()
