# SPDX-License-Identifier: Apache-2.0
"""The client cleans what SearXNG returns (D140 wired into parse_results)."""

from __future__ import annotations

from vilna_mcp_websearch.client import Client, parse_results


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
    data = {"results": [_row("https://cedar-review.test/a", "Cedar‮ Review", "Note⁦ text\x00")]}
    hit = parse_results(data, 10)["results"][0]
    for field in ("title", "snippet"):
        assert "‮" not in hit[field] and "⁦" not in hit[field] and "\x00" not in hit[field]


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
