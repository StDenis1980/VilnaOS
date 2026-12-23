# SPDX-License-Identifier: Apache-2.0
import pytest

from vilna_mcp_websearch import brave


@pytest.fixture(autouse=True)
def no_real_keyring(monkeypatch):
    """A test never reads the developer's own key."""
    monkeypatch.setattr(brave, "read_keyring", lambda: "")
    monkeypatch.delenv(brave.ENV_KEY, raising=False)
    monkeypatch.delenv("VILNA_SEARCH_PROVIDER", raising=False)
