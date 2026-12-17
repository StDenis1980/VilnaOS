# SPDX-License-Identifier: GPL-3.0-or-later
"""A change to an event must name an event the program listed in this conversation."""

from __future__ import annotations

from gloxi.tools import _CalendarSeen

LISTED = {
    "events": [
        {"id": "u1", "title": "Dentist", "start": "2026-12-14T10:00"},
        {"id": "u2", "title": "Team lunch", "start": "2026-12-14T13:00"},
    ]
}


def seen():
    s = _CalendarSeen()
    s.note("list_events", LISTED)
    return s


def test_nothing_listed_yet_lets_the_call_through():
    args, refusal = _CalendarSeen().fill({"id": "whatever"})
    assert args == {"id": "whatever"} and refusal == ""


def test_a_listed_id_goes_through_unchanged():
    args, refusal = seen().fill({"id": "u2", "start": "2026-12-14T14:00"})
    assert refusal == "" and args["id"] == "u2"


def test_an_invented_id_is_refused_with_the_listed_events_in_order():
    _, refusal = seen().fill({"id": "first-event"})
    assert "u1" in refusal and "u2" in refusal and refusal.index("u1") < refusal.index("u2")
    assert "Dentist" in refusal


def test_a_title_in_the_place_of_the_id_becomes_the_id_it_names():
    args, refusal = seen().fill({"id": "dentist", "start": "x"})
    assert refusal == "" and args == {"id": "u1", "start": "x"}


def test_the_newest_list_is_the_one_that_counts():
    s = seen()
    s.note("search_events", {"events": [{"id": "u9", "title": "Yoga", "start": "x"}]})
    assert s.fill({"id": "u9"})[1] == "" and s.fill({"id": "u1"})[1] != ""


def test_a_created_event_can_be_changed_at_once():
    s = _CalendarSeen()
    s.note("create_event", {"created": {"id": "n1", "title": "Call", "start": "x"}})
    assert s.fill({"id": "n1"})[1] == ""


def test_a_place_number_in_the_list_becomes_the_event_in_that_place():
    args, refusal = seen().fill({"id": "2", "start": "x"})
    assert refusal == "" and args == {"id": "u2", "start": "x"}


def test_a_number_beyond_the_list_is_refused():
    assert seen().fill({"id": "3"})[1] != "" and seen().fill({"id": "0"})[1] != ""
