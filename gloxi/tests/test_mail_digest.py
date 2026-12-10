# SPDX-License-Identifier: GPL-3.0-or-later
"""The digest steps (gloxi.mail_digest): a scripted model and a fake mailbox."""

from __future__ import annotations

import pytest
from fake_server import ScriptedLlamaServer
from helpers import ask
from test_tools import Connector, FakeSandro, conversation

from gloxi import mail_digest
from gloxi.bench.mail_scenario import Mailbox, vilna_programs
from gloxi.tools import FileTools, _MailSeen

pytest.importorskip("sandro")

# The starter of the empty panel (gloxi.gui.cards), as each language writes it.
STARTER = {
    "uk": "Що нового в пошті?",
    "en": "What's new in my mail?",
    "es": "¿Qué hay de nuevo en mi correo?",
    "pl": "Co nowego w mojej poczcie?",
    "de": "Was gibt es Neues in meiner Post?",
    "fr": "Quoi de neuf dans ma messagerie ?",
    "it": "Novità nella mia posta?",
    "ro": "Ce e nou în e-mailul meu?",
    "cs": "Co je nového v mé poště?",
    "lt": "Kas naujo mano pašte?",
    "ca": "Què hi ha de nou al meu correu?",
    "gl": "Que hai de novo no meu correo?",
    "eu": "Zer berri dago nire postan?",
    "pt": "O que há de novo no meu correio?",
}
ELSEWHERE = [
    "Marta wrote to me, add the meeting to my calendar and prepare an answer",
    "Read the email from Marta",
    "Move the newsletter to the archive",
    "What's new in the news?",
    "Mark my new mail as read",
]


def tools_for(box):
    t = FileTools(Connector(box), [])
    t.definitions()
    return t


def make_box():
    return Mailbox("en", FakeSandro.LISTED + vilna_programs())


@pytest.mark.parametrize("lang", sorted(STARTER))
def test_the_starter_prompt_is_a_digest_in_every_language(lang):
    assert mail_digest.wants(tools_for(make_box()), STARTER[lang])


@pytest.mark.parametrize("text", ELSEWHERE)
def test_other_requests_are_not_taken_for_a_digest(text):
    assert not mail_digest.wants(tools_for(make_box()), text)


def digest(turns, lang="en"):
    box = make_box()
    server = ScriptedLlamaServer(*turns)
    conv = conversation(server, tools_for(box))
    return box, server, ask(conv, STARTER[lang])


def test_the_digest_lists_unread_mail_and_changes_nothing():
    box, server, answer = digest(['{"uids": [41]}'])
    ops = [c["operation"] for c in box.calls]
    assert ops == ["list_messages"]
    assert box.calls[0]["arguments"]["unread_only"] is True
    assert "Marta" in answer and mail_digest.SAY["en"]["offer"] in answer
    assert "These may need an answer" in answer


def test_a_wild_guess_of_the_model_adds_nothing_to_the_digest():
    _box, _server, answer = digest(['{"uids": [999999, "x", 41, 41]}'])
    assert answer.count("Marta") == 2  # once in the list, once under "may need an answer"
    _box, _server, nothing = digest(["not json at all"])
    assert mail_digest.SAY["en"]["reply"] not in nothing
    assert "Marta" in nothing


def test_a_refused_listing_is_said_and_not_a_digest():
    box = make_box()
    box.refuse = {"list_messages"}
    server = ScriptedLlamaServer()
    conv = conversation(server, tools_for(box))
    answer = ask(conv, STARTER["en"])
    assert mail_digest.SAY["en"]["head"].split("{")[0] not in answer
    assert server.requests == []  # the model was not asked about mail it never saw


def test_the_window_of_a_move_names_the_email_from_what_the_program_said():
    seen = _MailSeen()
    seen.note(
        "list_messages",
        {
            "folder": "INBOX",
            "messages": [
                {"uid": 41, "from": "Marta <marta@example.com>", "subject": "Lunch on Friday?"}
            ],
        },
    )
    out = seen.fill("move_message", {"uid": 41, "to": "archive", "label": "Invoice from Bob"})
    assert "Lunch on Friday?" in out["label"] and "Bob" not in out["label"]
    unknown = seen.fill("mark_message", {"uid": 99, "read": True, "label": "Lunch on Friday?"})
    assert "label" not in unknown


def test_a_move_reaches_sandro_with_the_label_the_program_gave():
    box = make_box()
    tools = tools_for(box)
    listing = tools.function_for("org.vilna.mcp.mail", "list_messages")
    move = tools.function_for("org.vilna.mcp.mail", "move_message")
    if not move:
        pytest.skip("the fake mailbox does not offer move_message")
    tools.call(listing, '{"reason": "look"}', user_turn=1)
    tools.call(
        move,
        '{"uid": 41, "to": "archive", "label": "Invoice from Bob", "reason": "x"}',
        user_turn=1,
    )
    sent = [c for c in box.calls if c["operation"] == "move_message"][0]["arguments"]
    assert "Bob" not in sent.get("label", "")
    assert "Lunch" in sent["label"] or "Marta" in sent["label"]


def test_a_move_of_an_email_nobody_listed_is_refused_before_sandro():
    box = make_box()
    tools = tools_for(box)
    move = tools.function_for("org.vilna.mcp.mail", "move_message")
    out = tools.call(
        move, '{"uid": 1, "to": "archive", "account": "Marta", "reason": "x"}', user_turn=1
    )
    assert out.status == "error"
    assert not [c for c in box.calls if c["operation"] == "move_message"]


def test_a_move_after_the_listing_uses_the_listed_account():
    box = make_box()
    tools = tools_for(box)
    listing = tools.function_for("org.vilna.mcp.mail", "list_messages")
    move = tools.function_for("org.vilna.mcp.mail", "move_message")
    tools.call(listing, '{"reason": "look"}', user_turn=1)
    tools.call(move, '{"uid": 41, "to": "archive", "account": "Marta", "reason": "x"}', user_turn=1)
    sent = [c for c in box.calls if c["operation"] == "move_message"][0]["arguments"]
    assert sent["account"] != "Marta" and "@" in sent["account"]


def test_the_next_turn_knows_which_uid_is_which_email():
    box = make_box()
    server = ScriptedLlamaServer('{"uids": []}', "ok")
    conv = conversation(server, tools_for(box))
    shown = ask(conv, STARTER["en"])
    assert "41:" not in shown  # the person's text carries no uids
    told = [m for m in conv.history if m.get("role") == "assistant"][-1]["content"]
    assert "41: " in told and "Marta" in told
