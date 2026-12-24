# SPDX-License-Identifier: Apache-2.0
"""The client cleans what SearXNG returns (D140 wired into parse_results)."""

from __future__ import annotations

import pytest

from vilna_mcp_websearch import query_guard
from vilna_mcp_websearch.client import Client, WebSearchError, parse_results


def _row(url: str, title: str = "Cedar Review", snippet: str = "A short note.") -> dict:
    return {"title": title, "url": url, "content": snippet, "engine": "test"}


def test_internal_addresses_are_dropped_from_the_results():
    data = {
        "results": [
            _row("https://127.0.0.1/secret"),
            _row("https://localhost/admin"),
            _row("https://10.0.0.5/x"),
            _row("https://cedar-review.test/page"),
        ]
    }
    out = parse_results(data, 10)
    assert out["available"] is True
    assert [r["url"] for r in out["results"]] == ["https://cedar-review.test/page"]


def test_bidi_and_control_characters_are_removed_from_the_text():
    data = {
        "results": [
            _row("https://cedar-review.test/a", "Cedar\u202e Review", "Note\u2066 text\x00")
        ]
    }
    hit = parse_results(data, 10)["results"][0]
    for field in ("title", "snippet"):
        assert (
            "\u202e" not in hit[field] and "\u2066" not in hit[field] and "\x00" not in hit[field]
        )


class _Transport:
    def __init__(self) -> None:
        self.urls: list[str] = []

    def get(self, url: str, *, timeout: float, max_bytes: int) -> bytes:
        self.urls.append(url)
        return b'{"results": []}'


def test_personal_data_waits_for_a_yes_and_identifiers_never_leave():
    transport = _Transport()
    client = Client(transport, base_url="https://search.neriva.invalid")
    query = "mail of Ivan Petrenko ivan.p@example.org"
    held = client.web_search(query)
    assert held["reason"] == "needs_confirm"
    assert "example.org" not in held["query"]
    assert not transport.urls
    client.web_search(query, confirmed=True)
    assert "Petrenko" in transport.urls[0]
    assert "example.org" not in transport.urls[0]


@pytest.mark.parametrize(
    "secret",
    [
        "IBAN ES00 2100 0418 4502 0005",
        "IBAN ES00 2100 0418 4502",
        "UA003223130000026007233566001",
    ],
)
def test_account_numbers_never_leave_even_after_a_yes(secret):
    transport = _Transport()
    client = Client(transport, base_url="https://search.neriva.invalid")
    client.web_search(f"bank {secret}", confirmed=True)
    sent = transport.urls[0]
    assert not any(part in sent for part in ("2100", "0418", "4502", "2231", "3566001"))


@pytest.mark.parametrize("broken", [None, lambda text: 1 / 0])
def test_without_the_privacy_gateway_nothing_is_sent(monkeypatch, broken):
    monkeypatch.setattr(query_guard, "_gateway_detect", lambda: broken)
    transport = _Transport()
    client = Client(transport, base_url="https://search.neriva.invalid")
    with pytest.raises(WebSearchError):
        client.web_search("card 4111 1111 1111 1111", confirmed=True)
    assert not transport.urls


def test_the_language_tag_cannot_carry_other_text():
    transport = _Transport()
    client = Client(transport, base_url="https://search.neriva.invalid")
    with pytest.raises(WebSearchError):
        client.web_search("weather", lang="Petrenko-Ivan1985-secret")
    assert not transport.urls
    client.web_search("weather", lang="ca@valencia")
    assert transport.urls
