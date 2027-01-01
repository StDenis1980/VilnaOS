# SPDX-License-Identifier: GPL-3.0-or-later
"""The words of a pasted text choose no fixed scenario (#1183)."""

import pytest
from test_hostile_mail_d250 import FLOW, flow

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
    ],
)
def test_the_words_of_a_pasted_text_do_not_start_the_mail_scenario(pasted):
    box, _, _, answer = flow(("Thirty days.",), text=pasted)
    assert "Thirty days." in answer
    assert not box.calls


def test_the_persons_request_at_the_beginning_is_kept():
    assert asked_part(f"{FLOW}\n\n{BODY}") == FLOW
    assert asked_part(f"Summarise this: {BODY}") == "Summarise this:"
    assert asked_part(FLOW) == FLOW
