# SPDX-License-Identifier: Apache-2.0
"""Brave Search with the person's own key."""

from __future__ import annotations

import json

from vilna_mcp_websearch import brave
from vilna_mcp_websearch.client import Client

KEY = "BSA-test-key-000000"


class _Transport:
    def __init__(self, body: dict) -> None:
        self.body = json.dumps(body).encode()
        self.calls: list[tuple[str, dict]] = []

    def get(self, url, *, timeout, max_bytes, headers=None) -> bytes:
        self.calls.append((url, dict(headers or {})))
        return self.body


ANSWER = {
    "type": "search",
    "web": {
        "results": [
            {
                "title": "Stone circle",
                "url": "https://pridava.example.invalid/circle",
                "description": "An <strong>invented</strong> place.",
                "page_age": "2027-03-10T14:00:00",
            }
        ]
    },
}


def test_without_a_key_nothing_goes_to_the_network():
    transport = _Transport(ANSWER)
    assert Client(transport, env={}).web_search("stone circle")["reason"] == "not_configured"
    assert not transport.calls


def test_the_key_goes_in_a_header_to_brave_only_and_not_into_the_url():
    transport = _Transport(ANSWER)
    out = Client(transport, env={brave.ENV_KEY: KEY}).web_search("stone circle", lang="pt")
    url, headers = transport.calls[0]
    assert url.startswith("https://api.search.brave.com/")
    assert KEY not in url and headers[brave.KEY_HEADER] == KEY
    assert "search_lang=pt-pt" in url and "country=ALL" in url
    hit = out["results"][0]
    assert hit["snippet"] == "An invented place." and hit["published"].startswith("2027-03-10")
    assert KEY not in json.dumps(out)


def test_a_stored_key_is_used(monkeypatch):
    monkeypatch.setattr(brave, "read_keyring", lambda: KEY + "\n")
    transport = _Transport({"type": "search"})
    assert Client(transport, env={}).web_search("stone circle") == {
        "available": True,
        "results": [],
    }


def test_a_key_that_could_split_a_header_is_not_used():
    transport = _Transport(ANSWER)
    client = Client(transport, env={brave.ENV_KEY: "abcdefgh\r\nX-Other: 1"})
    assert client.web_search("stone circle")["reason"] == "not_configured"
    assert not transport.calls


def test_a_configured_searxng_keeps_the_brave_key_at_home():
    transport = _Transport({"results": []})
    env = {brave.ENV_KEY: KEY, "VILNA_SEARXNG_URL": "https://search.neriva.invalid"}
    Client(transport, env=env).web_search("stone circle")
    url, headers = transport.calls[0]
    assert url.startswith("https://search.neriva.invalid/") and not headers


def test_searxng_without_an_address_does_not_ask_for_a_brave_key():
    client = Client(_Transport(ANSWER), env={"VILNA_SEARCH_PROVIDER": "searxng"})
    assert client.web_search("stone circle")["reason"] != "not_configured"
