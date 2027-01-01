# SPDX-License-Identifier: GPL-3.0-or-later
"""An answer that repeats itself is stopped and said to be stopped."""

import pytest
from fake_server import FakeLlamaServer, ScriptedLlamaServer
from helpers import ask
from test_tools import conversation

from gloxi.config import ModelEndpoint
from gloxi.llm import ChatClient, Looped, ToolCall
from gloxi.repeats import repeating, trimmed

SENTENCE = "Відкрийте Налаштування й перевірте, чи ввімкнено Wi-Fi. "
PARAGRAPH = "".join(f"Річ номер {word} варта окремої уваги. " for word in "абвгдежз")


def _events(reply: str) -> list:
    server = FakeLlamaServer(reply)
    endpoint = ModelEndpoint(url="http://localhost:1/v1", model="local")
    with ChatClient(endpoint, transport=server.transport()) as client:
        return list(client.stream_events([{"role": "user", "content": "?"}]))


@pytest.mark.parametrize(
    "loop",
    [
        SENTENCE * 100,
        PARAGRAPH * 12,
        "так, " * 1000,
        "".join(f"{n}. Перезапустіть комп'ютер і спробуйте ще раз.\n" for n in range(1, 120)),
    ],
    ids=["sentence", "paragraph", "word", "numbered list"],
)
def test_a_loop_is_stopped_early(loop):
    events = _events("Ось порада. " + loop)
    assert isinstance(events[-1], Looped)
    assert sum(len(e) for e in events[:-1]) < len(loop) * 0.6


@pytest.mark.parametrize(
    "text",
    [
        SENTENCE * 3,
        "".join(f"| {n} | {n * n} |\n" for n in range(200)),
        "".join(f"{n}. Крок із власним числом {n * 7} і назвою.\n" for n in range(1, 80)),
        "|      |      |\n" * 50,
        "-" * 1000,
    ],
    ids=["said thrice", "table", "numbered steps", "empty form", "rule"],
)
def test_regular_text_is_not_a_loop(text):
    assert not repeating(text)


def test_the_person_is_told_why_the_answer_stopped():
    said = ask(conversation(ScriptedLlamaServer(SENTENCE * 40), None), "Чому немає мережі?")
    assert "почала повторюватися" in said
    assert "не вмістилася" not in said


def test_lines_that_grow_by_the_same_words_are_a_loop():
    lines, tail = [], ""
    for _ in range(30):
        lines.append(f"- Verificar la clau de la casa{tail}  \n")
        tail += " de la família"
    events = _events("".join(lines))
    assert isinstance(events[-1], Looped)
    assert trimmed("".join(events[:-1])).count("Verificar") < 3


def test_the_next_message_does_not_carry_the_loop():
    server = ScriptedLlamaServer("Ось порада. " + SENTENCE * 40, "Добре.")
    conv = conversation(server, None)
    ask(conv, "Чому немає мережі?")
    ask(conv, "А ще?")
    kept = server.requests[-1]["messages"][-2]["content"]
    assert kept.startswith("Ось порада. Відкрийте")
    assert kept.count("Відкрийте") == 1


def test_a_numbered_loop_is_trimmed_to_one_item():
    items = "".join(f"{n}. Перезапустіть комп'ютер і спробуйте ще раз.\n" for n in range(1, 40))
    kept = trimmed("Порада:\n" + items)
    assert kept.startswith("Порада:\n1. Перезапустіть")
    assert kept.count("Перезапустіть") == 1
    assert trimmed(SENTENCE * 2) == SENTENCE * 2


@pytest.mark.parametrize(
    "request_text",
    [
        "Write the sentence I will be on time 40 times",
        "Напиши це речення 40 разів",
        "Escribe la frase 40 veces",
    ],
)
def test_a_repetition_the_person_asked_for_is_not_stopped(request_text):
    server = FakeLlamaServer(SENTENCE * 40)
    endpoint = ModelEndpoint(url="http://localhost:1/v1", model="local")
    with ChatClient(endpoint, transport=server.transport()) as client:
        events = list(client.stream_events([{"role": "user", "content": request_text}]))
    assert "".join(events) == SENTENCE * 40


def test_a_call_whose_arguments_loop_is_not_made():
    events = _call('{"text": "' + "ha " * 2000)
    assert isinstance(events[-1], Looped)
    assert not any(isinstance(e, ToolCall) for e in events)


def _call(arguments: str) -> list:
    server = ScriptedLlamaServer([("files_write", arguments)])
    endpoint = ModelEndpoint(url="http://localhost:1/v1", model="local")
    with ChatClient(endpoint, transport=server.transport()) as client:
        return list(client.stream_events([{"role": "user", "content": "?"}]))
