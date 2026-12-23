# SPDX-License-Identifier: GPL-3.0-or-later
from fake_server import FakeLlamaServer
from helpers import TODAY, ask, make_router

from gloxi import letter_changes
from gloxi.chat import Conversation
from gloxi.engine import LARGE_MODEL
from gloxi.gui.cards import starter_prompts
from gloxi.starters import (
    BILL_AS_WRITTEN,
    BILL_SHORT,
    carries_material,
    material_requests,
    note_for,
    offered,
    with_material,
)


class Untouchable:
    """Tools that fail the test if the conversation reaches for them."""

    own = False


def test_household_starts_put_a_request_in_the_field_and_the_others_send_their_words(monkeypatch):
    monkeypatch.setenv("LANGUAGE", "en")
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
    assert ask(conv, text).startswith("corrected")
    assert "tools" not in server.requests[0]
    assert not carries_material("Remind me to call on Friday at 15:00.")


def test_the_request_goes_above_what_is_typed_and_replaces_another_one():
    fix, translate, _bill = material_requests()
    typed = with_material(fix, "Dear sir")
    assert typed == f"{fix}\nDear sir"
    assert with_material(translate, typed) == f"{translate}\nDear sir"
    assert with_material(fix, "").startswith(fix)


def test_the_sum_of_a_pasted_bill_comes_from_the_program():
    bill = "212 kWh at 4.32. Total due: 1095.84 EUR. Pay by 20.12.2026."
    server = FakeLlamaServer("For electricity in November 2026. You owe 1095.84 EUR.")
    conv = Conversation(make_router(server), "SYS", today=TODAY, ui_lang="en")
    answer = ask(conv, f"{material_requests()[2]}\n{bill} A late fee of 5 EUR applies.")
    assert answer.startswith("For electricity in November 2026.\n")
    assert "You owe" not in answer
    assert "«A late fee of 5 EUR applies.»" in answer
    assert "1095.84 EUR" in answer and "20.12.2026" in answer
    sent = server.requests[0]["messages"][-1]["content"]
    assert BILL_SHORT in sent


def test_a_bill_without_a_clear_sum_is_quoted_not_calculated():
    server = FakeLlamaServer("electricity")
    conv = Conversation(make_router(server), "SYS", today=TODAY, ui_lang="en")
    assert ask(conv, f"{material_requests()[2]}\n212 kWh at 4.32") == "electricity"
    assert BILL_AS_WRITTEN in server.requests[0]["messages"][-1]["content"]


def test_translation_is_not_offered_where_the_model_translates_badly():
    assert len(offered("uk")) < len(offered("en"))
    assert offered("uk", LARGE_MODEL) == offered("en")


def test_the_words_the_model_changed_are_listed_under_the_letter(monkeypatch):
    monkeypatch.setenv("LANGUAGE", "en")
    server = FakeLlamaServer("The boiler has not worked. Please send a plumber.")
    conv = Conversation(make_router(server), "SYS", today=TODAY)
    letter = "The boiler have not worked. Please send a plumber."
    answer = ask(conv, f"{material_requests()[0]}\n{letter}")
    assert answer.endswith("«have» → «has»")
    assert "«" not in letter_changes.block(letter, letter.replace(".", "!"))


def test_a_ukrainian_bill_is_answered_by_the_program_alone(monkeypatch):
    monkeypatch.setenv("LANGUAGE", "en")  # the request's words; the answer follows ui_lang
    server = FakeLlamaServer("Надо виплатити")
    conv = Conversation(make_router(server), "SYS", today=TODAY, ui_lang="uk")
    bill = "Разом до сплати: 1095,84 грн. Сплатити до 20.12.2026. Далі нараховується пеня."
    answer = ask(conv, f"{material_requests()[2]}\n{bill}")
    assert server.requests == []
    assert "1095,84" in answer and "20.12.2026" in answer and "пеня" in answer


def test_a_letter_and_a_document_tell_the_model_to_add_nothing():
    fix, translate, _bill = material_requests()
    assert note_for(f"{fix}\nx") != note_for(f"{translate}\nx")
    assert note_for("Remind me to call.") == ""
