# SPDX-License-Identifier: GPL-3.0-or-later
"""The "Web search" window's storage: what it writes, the search program reads."""

import subprocess

import pytest

from gloxi import search_access


class Keyring:
    """``secret-tool`` as a dictionary by provider."""

    def __init__(self):
        self.items = {}
        self.commands = []

    def __call__(self, command, *, input=None, **_kwargs):  # noqa: A002
        self.commands.append(command)
        action, provider = command[1], command[-1]
        if action == "store":
            self.items[provider] = input
        elif action == "clear":
            self.items.pop(provider, None)
        found = provider in self.items
        return subprocess.CompletedProcess(
            command, 0 if found or action != "lookup" else 1, self.items.get(provider, ""), ""
        )


def test_secrets_never_reach_the_command_line_and_choosing_brave_drops_the_address():
    ring = Keyring()
    password, key = "invented-password-123", "invented-key-456789"
    search_access.save_searxng(search_access.TESTERS_URL, "tester-1", password, run=ring)
    assert ring.items["searxng"] == f"tester-1:{password}"
    assert search_access.saved(run=ring) == ("searxng", search_access.TESTERS_URL)

    search_access.save_brave(key, run=ring)
    assert search_access.saved(run=ring) == ("brave", "")
    assert not any(password in part or key in part for c in ring.commands for part in c)

    search_access.forget(run=ring)
    assert ring.items == {} and search_access.saved(run=ring) == ("", "")


@pytest.mark.parametrize(
    "url, name, password",
    [
        ("http://search.example.invalid", "", ""),
        ("https://user@search.example.invalid", "", ""),
        ("https://search.example.invalid", "tester-1", ""),
        ("https://search.example.invalid", "tester 1", "invented-password-123"),
    ],
)
def test_a_wrong_address_or_login_stores_nothing(url, name, password):
    ring = Keyring()
    with pytest.raises(search_access.SearchAccessError):
        search_access.save_searxng(url, name, password, run=ring)
    assert ring.items == {}


def test_saving_with_empty_fields_never_erases_the_login_or_moves_it_elsewhere():
    ring = Keyring()
    search_access.save_searxng(search_access.TESTERS_URL, "tester-1", "invented-password-123", ring)
    before = dict(ring.items)
    search_access.save_searxng(search_access.TESTERS_URL, "", "", run=ring)
    assert ring.items == before
    with pytest.raises(search_access.SearchAccessError):
        search_access.save_searxng("https://other.example.invalid", "", "", run=ring)
    assert ring.items == before
