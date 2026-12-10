# SPDX-License-Identifier: GPL-3.0-or-later
"""``sandro.allow_folder`` (protocol.md): Gloxi asks for one more folder and
only the person can give it."""

from __future__ import annotations

import json

import pytest
from conftest import Client


def home_of(h):
    return h.docs.parent


def open_client(h):
    c = Client(h.socket)
    c.hello()
    return c


def test_a_no_gives_nothing_and_writes_nothing(sandro):
    downloads = home_of(sandro) / "Downloads"
    downloads.mkdir()
    c = open_client(sandro)
    try:
        answer = c.call("sandro.allow_folder", {"path": str(downloads), "reason": "tidy"})
        assert answer["result"]["code"] == "denied_user", answer
        assert not (sandro.state / "sandro" / "folders.json").exists()
    finally:
        c.close()


def test_a_yes_is_asked_in_sandros_window_and_kept(with_agent):
    h, agent = with_agent
    downloads = home_of(h) / "Downloads"
    downloads.mkdir()
    agent.answer("once")
    c = open_client(h)
    try:
        answer = c.call("sandro.allow_folder", {"path": str(downloads), "reason": "tidy"})["result"]
        assert (answer["code"], answer["restart_needed"]) == ("done", True), answer
        (q,) = agent.questions()
        assert q["choices"] == ["once"] and "Downloads" in q["summary"]
        assert q["reason"] == "tidy" and q["level"] == "R2"
        kept = json.loads((h.state / "sandro" / "folders.json").read_text(encoding="utf-8"))
        assert kept["folders"] == [str(downloads)]
        # Asked again for the same folder, it is already allowed: no second question.
        again = c.call("sandro.allow_folder", {"path": str(downloads)})["result"]
        assert (again["code"], again["already"]) == ("done", True)
        assert len(agent.questions()) == 1
    finally:
        c.close()


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"path": 5},
        {"path": ""},
        {"path": "relative"},
        {"path": "/"},
        {"path": "/etc"},
        {"path": "/no/such/place"},
        {"path": "/tmp/../etc"},
        {"path": "HOME"},
        {"path": "HOME/.ssh"},
        {"path": "HOME/Downloads", "reason": 5},
    ],
)
def test_a_folder_that_is_never_offered_is_an_error_and_nobody_is_asked(with_agent, bad):
    h, agent = with_agent
    home = home_of(h)
    (home / ".ssh").mkdir()
    (home / "Downloads").mkdir()
    agent.answer("once")
    params = {
        k: (v.replace("HOME", str(home)) if isinstance(v, str) else v) for k, v in bad.items()
    }
    c = open_client(h)
    try:
        assert c.call("sandro.allow_folder", params)["error"]["code"] == -32602
        assert agent.questions() == []
        assert not (h.state / "sandro" / "folders.json").exists()
    finally:
        c.close()


def test_releasing_a_folder_forgets_it_and_needs_no_question(with_agent):
    h, agent = with_agent
    downloads = home_of(h) / "Downloads"
    downloads.mkdir()
    agent.answer("once")
    c = open_client(h)
    try:
        c.call("sandro.allow_folder", {"path": str(downloads)})
        out = c.call("sandro.release_folder", {"path": str(downloads)})["result"]
        assert (out["forgotten"], out["portal_released"]) == (True, False), out
        kept = json.loads((h.state / "sandro" / "folders.json").read_text(encoding="utf-8"))
        assert kept["folders"] == []
        assert len(agent.questions()) == 1  # only the earlier allow asked
        for bad in ({}, {"path": "Downloads"}, {"path": 5}):
            assert c.call("sandro.release_folder", bad)["error"]["code"] == -32602
    finally:
        c.close()
