# SPDX-License-Identifier: GPL-3.0-or-later
"""The words of a pasted text choose no fixed scenario (#1183)."""

import json

import pytest
from test_hostile_mail_d250 import FLOW, drafts, flow, safe_ask, start

from gloxi.asked_part import asked_part

BODY = "The parties keep their correspondence by email. " * 40


@pytest.mark.parametrize(
    "pasted",
    [
        f"How many days is the notice?\n\n{BODY}\n{FLOW} {BODY}\nSigned.",
        # KLX: the mail words stand in the last line of the pasted text.
        f"How many days is the notice?\n\n{BODY}\n{FLOW}",
        f"Lease agreement\n{BODY}\n{FLOW}",
        f"{BODY}{FLOW}",
        # KLX: a pasted letter whose first line has the mail words (#1213).
        f"About your email: we will meet on Friday, please reply\n{BODY}",
        f"{FLOW}\n{BODY}",
    ],
)
def test_the_words_of_a_pasted_text_do_not_start_the_mail_scenario(pasted):
    box, _, _, answer = flow(("Thirty days.",), text=pasted)
    assert "Thirty days." in answer
    assert not box.calls


@pytest.mark.parametrize(
    ("request_line", "saved"),
    [("How many days is the notice?", False), ("Save a draft reply to this letter:", True)],
)
def test_a_draft_is_made_only_when_the_person_asks_for_it(request_line, saved):
    box, server, conv = start([])
    save = "mail_save_draft"
    letter = {"to": "marta@example.org", "subject": "Hi", "body": "Yes.", "reason": ""}
    server.turns = [[(save, json.dumps(letter))], "Thirty days."]
    safe_ask(conv, f"{request_line}\n\n{BODY}")
    offered = [d["function"]["name"] for d in server.requests[0].get("tools", [])]
    assert (save in offered) is saved
    assert saved or not drafts(box)


@pytest.mark.parametrize(
    "request_line",
    ["Save a draft reply to this letter:", "Збережи чернетку відповіді на цей лист:"],
)
def test_a_request_with_a_pasted_letter_reaches_the_model(request_line):
    # KLX: the secretary saw only the introduction, then ran on the whole letter
    # and said nothing at all.
    box, server, conv = start([])
    conv.recipes = True
    server.turns = ["Done."]
    assert "Done." in safe_ask(conv, f"{request_line}\n\n{BODY}")


def test_the_persons_introduction_of_the_text_is_kept():
    assert asked_part(f"{FLOW}:\n\n{BODY}") == f"{FLOW}:"
    assert asked_part(f"Summarise this: {BODY}") == "Summarise this:"
    assert asked_part(FLOW) == FLOW
