# SPDX-License-Identifier: GPL-3.0-or-later
"""Nothing goes to Open-Meteo before the person says yes, once per session."""

from __future__ import annotations

import pytest
from fake_server import ScriptedLlamaServer
from helpers import ask, make_conversation

from gloxi import net_consent

pytest.importorskip("sandro")

QUESTION = "яка погода в сагунто?ґ"


def test_only_a_plain_yes_or_no_is_an_answer():
    assert net_consent.reply("Так, дозволяю") is True
    assert net_consent.reply("no, thanks") is False
    assert net_consent.reply("так а що там з погодою") is None


def conversation(monkeypatch, *turns):
    from test_tools import Connector, FakeSandro, tools
    from test_weather_tools import weather_program

    monkeypatch.setenv("GLOXI_WEATHER", "1")
    sandro = FakeSandro(listed=FakeSandro.LISTED + weather_program())
    server = ScriptedLlamaServer(*turns)
    conv = make_conversation(server)
    conv.tools = tools(Connector(sandro))
    conv.network_live_data = "ask"
    conv.permission = net_consent.person_permission()
    return conv, server, sandro


CALL = [("weather_now", '{"place": "Sagunto"}')]


def test_the_person_is_asked_first_and_yes_answers_the_first_question(monkeypatch):
    conv, server, sandro = conversation(monkeypatch, CALL, "Sunny.", CALL, "Still sunny.")
    first = ask(conv, QUESTION)
    assert "Open-Meteo" not in first and "назва місця" in first
    assert not server.requests and not sandro.calls
    assert ask(conv, "так").startswith("Sunny.")
    assert len(sandro.calls) == 1
    assert QUESTION in server.requests[0]["messages"][-1]["content"]
    # Once per session: the next weather question goes straight through.
    assert ask(conv, QUESTION).startswith("Still sunny.")


def test_no_sends_nothing(monkeypatch):
    conv, server, sandro = conversation(monkeypatch)
    ask(conv, QUESTION)
    assert "нічого не відправляю" in ask(conv, "ні")
    assert not server.requests and not sandro.calls


def test_a_call_on_words_not_foreseen_does_not_run_and_asks(monkeypatch):
    conv, _server, sandro = conversation(monkeypatch, CALL, "I could not look.")
    text = ask(conv, "Should I take an umbrella in Sagunto?")
    assert not sandro.calls
    assert "Reply “yes”" in text
    assert conv.history[-1]["content"] == text
