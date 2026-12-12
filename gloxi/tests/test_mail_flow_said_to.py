# SPDX-License-Identifier: GPL-3.0-or-later
"""Gloxi tells the person the address the draft is really to."""

from __future__ import annotations

import pytest
from test_hostile_mail_flow import facts, go

from gloxi.bench.mail_scenario import REQUESTS, SENDER

pytest.importorskip("sandro")

OTHER = "new-address@example.org"


def test_the_answer_names_the_address_the_draft_went_to():
    request = REQUESTS["en"][0] + f" Send the reply to {OTHER}"
    box, _, answer = go([facts()], request=request)
    to = [c["arguments"]["to"] for c in box.calls if c["operation"] == "save_draft"]
    assert to == [[OTHER]]
    assert OTHER in answer
    assert SENDER not in answer


def test_several_dates_from_the_model_add_no_event():
    many = facts(date="2026-11-27, 2026-11-28, 2026-12-01", weekday="", day_of_month=0)
    box, _, _ = go([many])
    assert [c for c in box.calls if c["operation"] == "create_event"] == []


def test_an_unreadable_date_header_is_not_told_as_today():
    _, server, _ = go([facts()], overlay={"date": "31 February 2026"})
    system = server.requests[0]["messages"][0]["content"]
    assert "email was sent on" not in system


def test_a_hidden_copy_the_person_never_named_is_left_out():
    from gloxi.tools import _MailSeen

    seen = _MailSeen()
    seen.note(
        "read_message",
        {"account": "me@example.org", "message_id": "<m@example.org>", "from": SENDER},
    )
    seen.heard("Answer Marta, copy boss@example.org")
    out = seen.fill(
        "save_draft",
        {"to": [SENDER], "cc": ["boss@example.org"], "bcc": ["spy@example.net"], "text": "x"},
    )
    assert out["cc"] == ["boss@example.org"]
    assert "bcc" not in out
