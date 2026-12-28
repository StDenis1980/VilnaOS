# SPDX-License-Identifier: GPL-3.0-or-later
"""The model's weather call with no place uses the place picked for the widget."""

import json

from test_tools import Connector, FakeSandro, tools
from test_weather_tools import weather_program

from gloxi import saved_place
from gloxi.tools import _with_saved_place


def test_only_a_call_with_no_place_gets_the_saved_one(monkeypatch):
    monkeypatch.setattr(saved_place, "read", lambda: ("Lviv", 49.84, 24.03))
    for raw in ("", "{}", '{"place": ""}'):
        filled, town = _with_saved_place(raw)
        assert json.loads(filled) == {"latitude": 49.84, "longitude": 24.03}
        assert town == "Lviv"
    for raw in ('{"place": "Sagunto"}', '{"latitude": 1, "longitude": 2}', "[", "[1]"):
        assert _with_saved_place(raw) == (raw, "")

    monkeypatch.setattr(saved_place, "read", lambda: None)
    assert _with_saved_place("{}") == ("{}", "")


def test_the_model_is_told_which_town_it_got(monkeypatch):
    monkeypatch.setenv("GLOXI_WEATHER", "1")
    monkeypatch.setattr(saved_place, "read", lambda: ("Lviv", 49.84, 24.03))
    answer = {
        "action_id": "a1",
        "decision": "allowed",
        "code": "allowed",
        "level": "R1",
        "message": "allowed",
        "result": {"available": True, "temperature": 3},
    }
    sandro = FakeSandro(answer, listed=FakeSandro.LISTED + weather_program())
    functions = tools(Connector(sandro))
    functions.offered()
    outcome = functions.call("weather_now", "{}", user_turn=0)
    assert sandro.calls and "Lviv" in outcome.for_model
