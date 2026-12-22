# SPDX-License-Identifier: GPL-3.0-or-later
from fake_server import FakeLlamaServer
from helpers import TODAY, ask, make_router

from gloxi.chat import Conversation
from gloxi.gui.cards import starter_prompts
from gloxi.starters import carries_material, material_requests, with_material


class Untouchable:
    """Tools that fail the test if the conversation reaches for them."""

    own = False


def test_household_starts_put_a_request_in_the_field_and_the_others_send_their_words():
    starts = starter_prompts()
    assert [request for _label, request in starts if request] == material_requests()
    assert any(request is None for _label, request in starts)


def test_a_pasted_letter_goes_to_the_model_alone():
    # The date and "remind me" are the letter's words, not the person's request.
    letter = "Remind me to call on Friday at 15:00. What is the dollar exchange rate today?"
    text = f"{material_requests()[0]}\n{letter}"
    server = FakeLlamaServer("corrected")
    conv = Conversation(
        make_router(server),
        "SYS",
        today=TODAY,
        tools=Untouchable(),
        live_data="honest",
        recipes=True,
    )
    assert ask(conv, text) == "corrected"
    assert "tools" not in server.requests[0]
    assert not carries_material("Remind me to call on Friday at 15:00.")


def test_the_request_goes_above_what_is_typed_and_replaces_another_one():
    fix, translate, _bill = material_requests()
    typed = with_material(fix, "Dear sir")
    assert typed == f"{fix}\nDear sir"
    assert with_material(translate, typed) == f"{translate}\nDear sir"
    assert with_material(fix, "").startswith(fix)
