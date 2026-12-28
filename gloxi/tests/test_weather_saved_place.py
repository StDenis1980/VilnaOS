# SPDX-License-Identifier: GPL-3.0-or-later
"""The model's weather call with no place uses the place picked for the widget."""

import json

from gloxi import saved_place
from gloxi.tools import _with_saved_place


def test_only_a_call_with_no_place_gets_the_saved_one(monkeypatch):
    monkeypatch.setattr(saved_place, "read", lambda: ("Lviv", 49.84, 24.03))
    for raw in ("", "{}", '{"place": ""}'):
        assert json.loads(_with_saved_place(raw)) == {"latitude": 49.84, "longitude": 24.03}
    for raw in ('{"place": "Sagunto"}', '{"latitude": 1, "longitude": 2}', "[", "[1]"):
        assert _with_saved_place(raw) == raw

    monkeypatch.setattr(saved_place, "read", lambda: None)
    assert _with_saved_place("{}") == "{}"
