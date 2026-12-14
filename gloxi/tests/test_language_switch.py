# SPDX-License-Identifier: GPL-3.0-or-later
"""A change of language is reminded to the model again (VM check 2026-12-10)."""

from fake_server import FakeLlamaServer
from helpers import TODAY, ask, make_router

from gloxi.chat import Conversation


def last_user(server):
    return [m for m in server.requests[-1]["messages"] if m["role"] == "user"][-1]["content"]


def test_a_switch_to_another_language_gets_the_reminder_again_and_staying_does_not():
    server = FakeLlamaServer("Vale.")
    conv = Conversation(make_router(server), "SYS", today=TODAY, language_hint="inline")
    ask(conv, "¿Qué sabes hacer con los archivos de mi carpeta?")
    assert "(Answer in Spanish.)" in last_user(server)
    ask(conv, "¿Y qué más sabes hacer por mí en el ordenador?")
    assert "(Answer in" not in last_user(server)  # same language, history: no reminder
    ask(conv, "What else can you do for me on this computer, please?")
    assert "(Answer in English.)" in last_user(server)  # a switch: reminded again
    ask(conv, "And can you also tell me what the weather is like?")
    assert "(Answer in" not in last_user(server)
    conv.reset()
    ask(conv, "¿Qué sabes hacer con los archivos de mi carpeta?")
    assert "(Answer in Spanish.)" in last_user(server)  # a new conversation starts again
