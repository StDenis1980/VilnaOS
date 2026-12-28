# SPDX-License-Identifier: Apache-2.0
import pytest

from vilna_mcp_websearch import brave, searxng_login


@pytest.fixture(autouse=True)
def no_real_keyring(monkeypatch):
    """A test never reads the developer's own key."""
    monkeypatch.setattr(brave, "read_keyring", lambda: "")
    monkeypatch.delenv(brave.ENV_KEY, raising=False)
    monkeypatch.setattr(searxng_login, "read_keyring", lambda: "")
    monkeypatch.setattr(searxng_login, "read_url", lambda: "")
    monkeypatch.delenv("VILNA_SEARXNG_URL", raising=False)
    monkeypatch.delenv(searxng_login.ENV_LOGIN, raising=False)
    monkeypatch.delenv("VILNA_SEARCH_PROVIDER", raising=False)
