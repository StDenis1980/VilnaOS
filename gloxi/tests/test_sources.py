# SPDX-License-Identifier: GPL-3.0-or-later
"""Addresses come from the program, and an empty search is said (#774)."""

from __future__ import annotations

import json

import pytest
from fake_server import FakeLlamaServer
from helpers import ask
from test_news_injection import FakeNewsTools, conversation, item

from gloxi import sources

REAL = "https://news.example.invalid/hall"
MADE_UP = "https://invented.example.invalid/page"
FOUND = sources.from_result(
    "news_headlines",
    {"headlines": [{"title": "Hall opens", "source": "Gazette", "link": REAL}]},
)


def stream(answer: str, size: int = 3) -> str:
    cleaner = sources.Cleaner(FOUND)
    pieces = [cleaner.feed(answer[i : i + size]) for i in range(0, len(answer), size)]
    return "".join(pieces) + cleaner.flush()


@pytest.mark.parametrize(
    "answer",
    [
        f"It opened, see {MADE_UP}.",
        f"See [the long story here]({MADE_UP}) for more.",
        f"It opened ({MADE_UP}) today.",
        "It opened, see www.invented.example.invalid or invented.invalid/page [7].",
    ],
)
def test_an_address_the_model_writes_never_reaches_the_person(answer):
    shown = stream(answer)
    assert "invented" not in shown and "[7]" not in shown


def test_the_list_has_the_programs_address_and_says_the_date_is_unknown():
    shown = stream(f"It opened [1], see {REAL}.")
    assert REAL not in shown and shown.count("[1]") == 2
    listed = sources.block(shown, FOUND, "en")
    assert REAL in listed and "date unknown" in listed
    kept = sources.block(shown, FOUND, "en", history=True)
    assert REAL not in kept and "Hall opens" not in kept


class Searching(FakeLlamaServer):
    """Calls the headlines function, then would write a guess."""

    def _handle(self, request):
        import httpx

        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "local"}]})
        if request.url.path.endswith("/input_tokens"):
            return httpx.Response(404)
        self.turns = getattr(self, "turns", 0) + 1
        head = (
            '{"index":0,"id":"c0","type":"function",'
            '"function":{"name":"news_headlines","arguments":"{}"}}'
        )
        delta = f'{{"tool_calls":[{head}]}}' if self.turns == 1 else '{"content":"A guess."}'
        body = f'data: {{"choices":[{{"delta":{delta}}}]}}\n\ndata: [DONE]\n\n'
        return httpx.Response(
            200, content=body.encode(), headers={"content-type": "text/event-stream"}
        )


@pytest.mark.parametrize(
    ("result", "told"),
    [
        ({"available": False, "reason": "no_network"}, sources.NO_NETWORK),
        ({"available": True, "headlines": []}, sources.NOT_FOUND),
        ({"available": False, "reason": "bad_response"}, sources.SEARCH_FAILED),
    ],
)
def test_nothing_found_is_said_and_the_model_does_not_guess(result, told):
    class Empty(FakeNewsTools):
        def call(self, name, arguments, *, user_turn):
            outcome = super().call(name, arguments, user_turn=user_turn)
            return type(outcome)(
                name, None, "done", "allowed", "", "{}", label="news", result=result
            )

    server = Searching()
    out = ask(conversation(server, Empty(headlines=[item("x")])), "Any headlines today?")
    assert out == told and server.turns == 1


def test_a_search_that_named_no_subject_goes_back_to_the_model():
    class NoSubject(FakeNewsTools):
        def call(self, name, arguments, *, user_turn):
            outcome = super().call(name, arguments, user_turn=user_turn)
            result = {"available": False, "reason": "no_subject"}
            return type(outcome)(
                name, None, "done", "allowed", "", "{}", label="news", result=result
            )

    server = Searching()
    out = ask(conversation(server, NoSubject(headlines=[item("x")])), "Any headlines today?")
    assert server.turns == 2 and sources.SEARCH_FAILED not in out


def test_a_search_held_back_for_consent_is_not_called_a_failed_search():
    class Held(FakeNewsTools):
        def call(self, name, arguments, *, user_turn):
            outcome = super().call(name, arguments, user_turn=user_turn)
            self.permission_wanted = "news"
            return type(outcome)(name, None, "error", "error", "", "{}", label="news")

    out = ask(conversation(Searching(), Held(headlines=[item("x")])), "Any headlines today?")
    assert sources.SEARCH_FAILED not in out


class FollowUp(FakeLlamaServer):
    """Searches, answers, and then answers a follow-up without searching."""

    def __init__(self, follow_up: str) -> None:
        super().__init__()
        self.answers = ["Opened [1].", follow_up]

    def _handle(self, request):
        import httpx

        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "local"}]})
        if request.url.path.endswith("/input_tokens"):
            return httpx.Response(404)
        self.turns = getattr(self, "turns", 0) + 1
        if self.turns == 1:
            head = {"index": 0, "id": "c0", "type": "function"}
            head["function"] = {"name": "news_headlines", "arguments": "{}"}
            delta = {"tool_calls": [head]}
        else:
            delta = {"content": self.answers.pop(0)}
        body = f"data: {json.dumps({'choices': [{'delta': delta}]})}\n\ndata: [DONE]\n\n"
        return httpx.Response(
            200, content=body.encode(), headers={"content-type": "text/event-stream"}
        )


@pytest.mark.parametrize("follow_up", [f"Here: [the story]({MADE_UP}).", "[1] Gazette"])
def test_a_link_asked_for_in_the_next_message_is_the_programs(follow_up):
    tools = FakeNewsTools(headlines=[item("Hall opens", link=REAL)])
    conv = conversation(FollowUp(follow_up), tools)
    ask(conv, "Any headlines today?")
    out = ask(conv, "Give me the link.")
    assert REAL in out and "invented" not in out


def test_with_no_number_only_the_best_offline_article_stands_under_the_answer():
    found = sources.from_result(
        "reference_search", {"articles": [{"title": "Фотосинтез"}, {"title": "Вавилов"}]}
    )
    assert "Вавилов" not in sources.block("Відповідь.", found, "uk")
    assert "Вавилов" in sources.block("Відповідь [1][2].", found, "uk")


def test_an_english_who_was_question_is_not_taken_for_german():
    from gloxi import helpdocs

    assert helpdocs.guess_language("Who was Ada Lovelace?") == "en"
    assert helpdocs.guess_language("Was ist eine Lovelace?") == "de"
