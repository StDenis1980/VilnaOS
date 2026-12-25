# SPDX-License-Identifier: Apache-2.0
import base64
import json

from vilna_mcp_websearch import searxng_login
from vilna_mcp_websearch.client import Client

LOGIN = "tester-one:invented-password-123"
ENV = {"VILNA_SEARXNG_URL": "https://search.example.invalid"}


class _Transport:
    def __init__(self):
        self.calls = []

    def get(self, url, *, timeout, max_bytes, headers=None):
        self.calls.append((url, headers))
        return json.dumps({"results": []}).encode()


def test_the_login_goes_in_a_header_and_not_into_the_url():
    transport = _Transport()
    out = Client(transport, env={**ENV, searxng_login.ENV_LOGIN: LOGIN}).web_search("stone circle")
    url, headers = transport.calls[0]
    assert headers["Authorization"] == "Basic " + base64.b64encode(LOGIN.encode()).decode()
    assert "invented-password" not in url and "invented-password" not in json.dumps(out)


def test_a_stored_login_is_used_and_a_malformed_one_is_not(monkeypatch):
    monkeypatch.setattr(searxng_login, "read_keyring", lambda: LOGIN + "\n")
    assert "Authorization" in searxng_login.headers({})
    assert searxng_login.headers({searxng_login.ENV_LOGIN: "a:b\r\nX-Other: 1"}) == {}


def test_an_instance_without_a_login_gets_no_header():
    transport = _Transport()
    Client(transport, env=ENV).web_search("stone circle")
    assert transport.calls[0][1] is None


def test_an_address_saved_in_the_window_is_used_and_forgotten_at_once(monkeypatch):
    saved = {"url": "https://search.example.invalid\n"}
    monkeypatch.setattr(searxng_login, "read_url", lambda: saved["url"].strip())
    monkeypatch.setattr(searxng_login, "read_keyring", lambda: LOGIN)
    transport = _Transport()
    client = Client(transport, env={})
    client.web_search("stone circle")
    url, headers = transport.calls[0]
    assert url.startswith("https://search.example.invalid/") and "Authorization" in headers

    saved["url"] = ""  # removed: back to Brave, which has no key here
    assert client.web_search("stone circle")["available"] is False
    assert len(transport.calls) == 1

    saved["url"] = "http://search.example.invalid"  # never without https
    client.web_search("stone circle")
    assert len(transport.calls) == 1
