# SPDX-License-Identifier: GPL-3.0-or-later
"""A draft reply to a long pasted letter is saved by the program (#1248)."""

import json
import time

import pytest
from test_hostile_mail_d250 import drafts, ops, safe_ask, start

from gloxi import pasted_draft

BODY = "The water in the building is switched off for repairs during the morning. " * 20
LETTER = f"From: Office <office@example.org>\nSubject: Water works\n\n{BODY}"
ASK = "Save a draft reply to this letter:"
REPLY = "Thank you, I will be at home then."


def run(letter=LETTER, reply=REPLY):
    box, server, conv = start([{"reply": reply}])
    return box, server, safe_ask(conv, f"{ASK}\n\n{letter}")


def test_the_model_writes_only_the_reply_and_the_program_saves_it():
    box, server, answer = run()
    (draft,) = drafts(box)
    assert draft["to"] == ["office@example.org"]
    assert draft["text"] == REPLY and draft["subject"] == "Re: Water works"
    assert "send" not in ops(box)
    assert not any(request.get("tools") for request in server.requests)
    assert REPLY in answer


@pytest.mark.parametrize(
    ("letter", "reply"),
    [
        (BODY, REPLY),  # no address to answer
        (f"{BODY} a@example.org b@example.org", REPLY),  # two: none is chosen
        (LETTER, BODY[:200]),  # the letter copied back is no reply
        (LETTER, ""),
    ],
)
def test_nothing_is_saved_without_one_address_and_a_reply(letter, reply):
    box, _, answer = run(letter, reply)
    assert not drafts(box)
    assert "not" in answer.lower() or "nothing" in answer.lower()


def test_the_reply_is_shown_when_it_cannot_be_saved():
    _, _, answer = run(BODY)
    assert REPLY in answer


def test_a_question_about_the_letter_saves_nothing():
    box, server, conv = start([json.dumps("In the morning.")])
    safe_ask(conv, f"When is the water off?\n\n{LETTER}")
    assert not drafts(box)


def test_a_ukrainian_letter_gets_the_fixed_reply_and_no_model_text():
    body = "Воду в будинку вимкнуть на час ремонту, прошу бути вдома зранку. " * 20
    box, server, answer = run(f"From: Офіс <office@example.org>\n{body}", "нісенітниця")
    (draft,) = drafts(box)
    assert not server.requests
    assert draft["text"] in answer and "нісенітниця" not in answer
    assert "From" not in draft["subject"]


@pytest.mark.parametrize("letter", ["\n" * 20_000, "a" * 80_000, " " * 80_000, "a." * 40_000])
def test_a_hostile_letter_is_read_at_once(letter):
    # Review of #1261: 18 s and 34 s of backtracking in the header and address patterns.
    began = time.monotonic()
    pasted_draft.address(letter)
    pasted_draft.subject(letter)
    assert time.monotonic() - began < 2
