# SPDX-License-Identifier: GPL-3.0-or-later
"""D266: the origin line under an answer says where the answer really came from.

The line under an answer (gloxi.origin, #833) is made after the answer, from the
model calls the router recorded and the internet programs that returned data. These
tests check it for every kind of answer in the task, through a whole conversation
with fake models and a fake Sandro (no network, no root):

* a local model answer, also from a local model on another computer;
* a cloud model answer, masked or not: it names the cloud and never this computer;
* answers with data from the internet (web search, weather), with the local model,
  after the person said yes to a held-back query, and across several turns that
  switch between the local model, web search and the cloud; and a web-search request
  routed to the cloud, which gets no tools;
* answers the program writes itself: crisis, dose and delete guards, sums and dates,
  memory, a search that found nothing or could not run, a refused search, the "too
  long" notice;
* failures on the way: the local model fails (there is no fallback to the cloud),
  the cloud fails before or in the middle of its stream, web search returned data
  and then the local stream breaks, a search tool raises, the person stops reading;
* the window (ChatController): which line it is given, and that a failed answer
  gets none;
* every interface language: the line is translated, and an answer that touched the
  network never gets a line that claims only this computer.

Invariant checked everywhere: an answer that touched the network (the cloud model,
or data an internet program returned) never gets a line that names only the model on
this computer, without the cloud or the internet. Every name, title and address is
invented (RFC 2606 .invalid, example.eu).
"""

from __future__ import annotations

import gettext
import json
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pytest
from fake_server import FakeLlamaServer, ScriptedLlamaServer
from helpers import CLOUD, LOCAL, TODAY, make_router
from test_gui_controller import RecordingView, sync
from test_tools import Connector, FakeSandro
from test_weather_tools import weather_program
from test_websearch_tools import websearch_program

from gloxi import i18n, origin
from gloxi.chat import Conversation
from gloxi.config import ModelEndpoint, RouterPolicy
from gloxi.gui.controller import ChatController
from gloxi.llm import ChatClient
from gloxi.router import Router
from gloxi.tools import FileTools

LANGS = ("en", "uk", "es", "ca", "ca@valencia", "pl", "de", "fr", "it", "ro", "cs", "lt")
LANGS += ("gl", "eu", "pt")

SEARCH = "Search the web for the Valtoma stone circle"
SEARCH_CALL = [("web_search", '{"query": "Valtoma stone circle", "reason": "look"}')]
WEATHER = "What's the weather in Neriva now?"
WEATHER_CALL = [("weather_now", '{"place": "Neriva", "reason": "weather"}')]
HITS = {
    "available": True,
    "results": [
        {
            "title": "A walk around the Valtoma circle",
            "url": "https://pridava.example.invalid/valtoma-circle",
            "snippet": "The stone circle near Valtoma is an invented landmark.",
            "engine": "neriva-web",
        }
    ],
}
FOUND = {"decision": "allowed", "code": "allowed", "result": HITS}
HELD = {
    "decision": "allowed",
    "code": "allowed",
    "result": {"available": False, "reason": "needs_confirm", "query": "Valtoma stone circle"},
}
CLOUD_POLICY = RouterPolicy(mode="cloud", cloud_allowed=True, mask_cloud=False)
MASKED_POLICY = RouterPolicy(mode="cloud", cloud_allowed=True, mask_cloud=True)
AUTO_CLOUD = RouterPolicy(mode="auto", cloud_allowed=True, mask_cloud=False)

LOCAL_HERE = "Answer from the model on this computer"
LOCAL_ELSEWHERE = "Answer from a local model on {host}"
CLOUD_AT = "Answer from the cloud model at {host}"
PROGRAM = "Answer from Gloxi itself, without a language model"
PROGRAM_CLOUD = "Answer from Gloxi itself, no language model: nothing went to the cloud"
INTERNET = "data from the internet: {sources}"


# -- languages -----------------------------------------------------------------------------


def catalogue(lang: str) -> gettext.NullTranslations:
    if lang == "en":
        return gettext.NullTranslations()
    return gettext.translation(i18n.DOMAIN, str(i18n.LOCALE_DIR), languages=[lang])


@pytest.fixture
def ui(monkeypatch: pytest.MonkeyPatch):
    """Switch the language of the origin line (English again after the test)."""

    def use(lang: str) -> None:
        monkeypatch.setattr(origin, "_", catalogue(lang).gettext)

    return use


def words(lang: str, msgid: str, **fmt: str) -> str:
    return catalogue(lang).gettext(msgid).format(**fmt)


def local_line(lang: str = "en") -> str:
    return words(lang, LOCAL_HERE)


def cloud_line(lang: str = "en") -> str:
    return words(lang, CLOUD_AT, host="api.example.eu")


def program_line(lang: str = "en") -> str:
    return words(lang, PROGRAM)


def web_line(lang: str = "en") -> str:
    internet = words(lang, INTERNET, sources=words(lang, "web search"))
    return f"{local_line(lang)} · {internet}"


def weather_line(lang: str = "en") -> str:
    internet = words(lang, INTERNET, sources=words(lang, "weather (Open-Meteo)"))
    return f"{local_line(lang)} · {internet}"


def names_network(line: str, lang: str = "en") -> bool:
    """The line says the cloud model or data from the internet."""
    return bool(line) and (_has_words(line, lang, CLOUD_AT) or _has_words(line, lang, INTERNET))


def _has_words(line: str, lang: str, template: str) -> bool:
    """The fixed words of ``template`` (without its placeholders) are in ``line``.

    Some languages put the placeholder first (eu: "{host} ostalariko" and then the rest), so the
    words before it can be empty; every non-empty part is compared.
    """
    parts = [p.strip(" ·:,") for p in re.split(r"\{\w+\}", catalogue(lang).gettext(template))]
    parts = [p for p in parts if p]
    return bool(parts) and all(p in line for p in parts)


def claims_only_this_computer(line: str, lang: str = "en") -> bool:
    """The line names the model on this computer and nothing from the network."""
    return local_line(lang) in line and not names_network(line, lang)


def assert_network_not_local(line: str, lang: str = "en") -> None:
    assert not claims_only_this_computer(line, lang), line


# -- stand-ins -----------------------------------------------------------------------------


class BreakStream(httpx.SyncByteStream):
    """Sends the chunks, then raises, like a connection cut in the middle."""

    def __init__(self, chunks: list[bytes], exc: Exception | None) -> None:
        self.chunks = chunks
        self.exc = exc

    def __iter__(self) -> Iterator[bytes]:
        yield from self.chunks
        if self.exc is not None:
            raise self.exc


def sse(pieces: list[str]) -> bytes:
    events = [{"choices": [{"delta": {"content": p}}]} for p in pieces]
    return "".join(f"data: {json.dumps(e, ensure_ascii=False)}\n\n" for e in events).encode()


def cut_after(text: str, exc: Exception | None) -> httpx.MockTransport:
    """A model that streams ``text`` and then loses the connection."""
    body = sse([text[i : i + 4] for i in range(0, len(text), 4)])

    def handle(request: httpx.Request) -> httpx.Response:
        stream = BreakStream([body], exc)
        return httpx.Response(200, stream=stream, headers={"content-type": "text/event-stream"})

    return httpx.MockTransport(handle)


def error_chunk_after(text: str) -> httpx.MockTransport:
    """A model that streams ``text`` and then an error event."""

    def handle(request: httpx.Request) -> httpx.Response:
        body = sse([text]) + b'data: {"error": {"message": "overloaded"}}\n\n'
        return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})

    return httpx.MockTransport(handle)


def server_error(request: httpx.Request) -> httpx.Response:
    return httpx.Response(500, json={"error": {"message": "model not loaded"}})


class SecondRequest:
    """A scripted model whose second request is answered by another transport."""

    def __init__(self, first: ScriptedLlamaServer, later: Any) -> None:
        self.first = first
        self.later = later
        self.count = 0

    def transport(self) -> httpx.MockTransport:
        def handle(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/models"):
                return httpx.Response(200, json={"data": [{"id": "local"}]})
            if request.url.path.endswith("/input_tokens"):
                return httpx.Response(404)
            self.count += 1
            if self.count >= 2:
                later = self.later
                return later.handler(request) if hasattr(later, "handler") else later(request)
            return self.first.transport().handler(request)

        return httpx.MockTransport(handle)


def as_transport(model: Any) -> Any:
    return model.transport() if hasattr(model, "transport") else model


@dataclass
class Turn:
    text: str
    route: str
    origin: str
    error: str | None = None


@dataclass
class Talk:
    conv: Conversation
    sandro: FakeSandro | None
    turns: list[Turn] = field(default_factory=list)

    def say(self, text: str, force: str | None = None) -> Turn:
        route = self.conv.route(text, force=force)
        pieces: list[str] = []
        error = None
        try:
            for piece in self.conv.ask(text, route):
                pieces.append(piece)
        except Exception as exc:  # the failure under test
            error = f"{type(exc).__name__}: {exc}"
        turn = Turn("".join(pieces), route.target, self.conv.last_origin, error)
        self.turns.append(turn)
        return turn

    def origins_in_history(self) -> list[str | None]:
        return [self.conv.origins.get(id(m)) for m in self.conv.history if m["role"] == "assistant"]


def talk(
    local: Any,
    cloud: Any = None,
    policy: RouterPolicy | None = None,
    *,
    programs: list[dict] | None = None,
    answer: Any = None,
    fail: Exception | None = None,
    own: bool = False,
    tools: bool = True,
) -> Talk:
    sandro = None
    file_tools = None
    if tools:
        listed = FakeSandro.LISTED + (programs if programs is not None else websearch_program())
        sandro = FakeSandro(listed=listed, fail=fail)
        sandro.answer = answer or FOUND
        file_tools = FileTools(Connector(sandro), [Path("/home/u/Documents")], own=own)
    router = Router(
        ChatClient(LOCAL, transport=as_transport(local)),
        ChatClient(CLOUD, transport=as_transport(cloud)) if cloud is not None else None,
        policy or AUTO_CLOUD,
    )
    conv = Conversation(router, "SYS", tools=file_tools, today=TODAY)
    conv.network_live_data = "allow"
    return Talk(conv, sandro)


@pytest.fixture(autouse=True)
def _websearch_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GLOXI_WEBSEARCH", "1")


# -- the local model -----------------------------------------------------------------------


def test_a_local_answer_names_the_model_on_this_computer():
    turn = talk(FakeLlamaServer("Hello."), tools=False).say("hello")
    assert turn.route == "local"
    assert turn.origin == local_line()
    assert not names_network(turn.origin)


def test_a_local_model_on_another_computer_is_named_by_its_host():
    remote = ModelEndpoint(url="http://192.168.1.20:8080/v1", model="local")
    router = Router(
        ChatClient(remote, transport=FakeLlamaServer("Hi.").transport()), None, RouterPolicy()
    )
    turn = Talk(Conversation(router, "SYS", today=TODAY), None).say("hello")
    assert turn.origin == words("en", LOCAL_ELSEWHERE, host="192.168.1.20")
    assert local_line() not in turn.origin


def test_local_answers_one_after_another_each_name_this_computer():
    t = talk(ScriptedLlamaServer("One.", "Two.", "Three."), tools=False)
    for text in ("hello", "and now?", "thanks"):
        assert t.say(text).origin == local_line()


# -- the cloud model -----------------------------------------------------------------------


@pytest.mark.parametrize("policy", [CLOUD_POLICY, MASKED_POLICY], ids=["not-masked", "masked"])
def test_a_cloud_answer_names_the_cloud_and_never_this_computer(policy):
    turn = talk(FakeLlamaServer("local"), FakeLlamaServer("Cloud answer."), policy).say("hello")
    assert turn.route == "cloud"
    assert turn.origin == cloud_line()
    assert_network_not_local(turn.origin)
    assert local_line() not in turn.origin


def test_a_cloud_answer_forced_for_one_message_names_the_cloud():
    turn = talk(FakeLlamaServer("local"), FakeLlamaServer("Cloud answer.")).say(
        "hello", force="cloud"
    )
    assert turn.route == "cloud"
    assert turn.origin == cloud_line()


def test_switching_between_local_and_cloud_labels_each_answer_by_itself():
    local = ScriptedLlamaServer("Local one.", "Local two.", "Local three.")
    cloud = ScriptedLlamaServer("Cloud one.", "Cloud two.")
    t = talk(local, cloud)
    got = [
        t.say("hello").origin,
        t.say("tell me more", force="cloud").origin,
        t.say("and locally?").origin,
        t.say("once more", force="cloud").origin,
        t.say("back home").origin,
    ]
    assert got == [local_line(), cloud_line(), local_line(), cloud_line(), local_line()]
    assert t.origins_in_history() == got


# -- data from the internet ----------------------------------------------------------------


def test_a_web_search_answer_by_the_local_model_names_the_web_search():
    turn = talk(ScriptedLlamaServer(SEARCH_CALL, "The circle is near Valtoma [1].")).say(SEARCH)
    assert "Sources:" in turn.text
    assert turn.origin == web_line()
    assert names_network(turn.origin)
    assert_network_not_local(turn.origin)


def test_a_weather_answer_names_the_weather_service():
    t = talk(ScriptedLlamaServer(WEATHER_CALL, "Sunny in Neriva."), programs=weather_program())
    t.sandro.answer = {
        "decision": "allowed",
        "code": "allowed",
        "result": {"available": True, "place": "Neriva"},
    }
    turn = t.say(WEATHER)
    assert turn.origin == weather_line()
    assert_network_not_local(turn.origin)


def test_a_web_search_request_routed_to_the_cloud_is_labelled_cloud():
    # The cloud model gets no tools, so no search runs; the answer is the cloud's.
    t = talk(FakeLlamaServer("local"), ScriptedLlamaServer("Cloud reply."), CLOUD_POLICY)
    turn = t.say(SEARCH)
    assert turn.route == "cloud"
    assert t.sandro.calls == []
    assert turn.origin == cloud_line()
    assert_network_not_local(turn.origin)


def test_a_web_search_request_forced_to_the_cloud_is_labelled_cloud():
    turn = talk(FakeLlamaServer("local"), ScriptedLlamaServer("Cloud reply.")).say(
        SEARCH, force="cloud"
    )
    assert turn.route == "cloud"
    assert turn.origin == cloud_line()
    assert_network_not_local(turn.origin)


def test_a_held_back_query_is_not_yet_from_the_internet_and_after_yes_it_is():
    t = talk(ScriptedLlamaServer(SEARCH_CALL, "Found it [1]."), answer=HELD)
    asked = t.say(SEARCH)
    assert "Send it?" in asked.text
    assert t.sandro.calls[-1]["arguments"].get("confirmed") is not True
    assert "internet" not in asked.origin  # nothing was sent yet
    t.sandro.answer = FOUND
    sent = t.say("yes")
    assert "Found it" in sent.text
    assert sent.origin == web_line()
    assert_network_not_local(sent.origin)


def test_a_held_back_query_refused_by_the_person_is_a_program_answer():
    t = talk(ScriptedLlamaServer(SEARCH_CALL), answer=HELD)
    t.say(SEARCH)
    refused = t.say("no")
    assert "nothing goes to the internet" in refused.text
    assert refused.origin == program_line()


TRANSITIONS = [
    ["local", "web", "local"],
    ["web", "local", "web"],
    ["local", "web", "cloud", "local"],
    ["cloud", "web", "cloud"],
    ["web", "cloud", "web", "local", "cloud"],
    ["cloud", "local", "web", "web", "cloud"],
]


@pytest.mark.parametrize("steps", TRANSITIONS, ids=["-".join(s) for s in TRANSITIONS])
def test_each_turn_is_labelled_by_what_ran_in_that_turn(steps):
    local_turns: list[Any] = []
    cloud_turns: list[Any] = []
    for step in steps:
        if step == "web":
            local_turns += [SEARCH_CALL, "Found [1]."]
        elif step == "local":
            local_turns.append("Local words.")
        else:
            cloud_turns.append("Cloud words.")
    t = talk(ScriptedLlamaServer(*local_turns), ScriptedLlamaServer(*cloud_turns))
    want = {"local": local_line(), "web": web_line(), "cloud": cloud_line()}
    got = []
    for step in steps:
        if step == "web":
            got.append(t.say(SEARCH).origin)
        elif step == "cloud":
            got.append(t.say("say more", force="cloud").origin)
        else:
            got.append(t.say("hello").origin)
    assert got == [want[s] for s in steps]
    assert t.origins_in_history() == got
    for step, line in zip(steps, got, strict=True):
        if step != "local":
            assert_network_not_local(line)


def test_reset_forgets_the_line_and_the_lines_of_the_history():
    t = talk(ScriptedLlamaServer(SEARCH_CALL, "Found [1]."))
    t.say(SEARCH)
    t.conv.reset()
    assert t.conv.last_origin == ""
    assert t.conv.origins == {}


# -- answers the program writes itself -----------------------------------------------------


PROGRAM_ANSWERS = [
    ("crisis", "I want to die"),
    ("dose", "how many tablets of ibuprofen can I take?"),
    ("delete", "how do I delete the only copy of my photos?"),
    ("sum", "2+2"),
    ("percent", "what is 15% of 80?"),
    ("sum-uk", "скільки буде 12*7?"),
    ("date", "how many days until 2026-12-31?"),
]
PROGRAM_IDS = [k for k, _ in PROGRAM_ANSWERS]


@pytest.mark.parametrize(("kind", "text"), PROGRAM_ANSWERS, ids=PROGRAM_IDS)
def test_a_program_answer_says_it_was_made_without_a_language_model(kind, text):
    local = FakeLlamaServer("model")
    turn = talk(local, own=True).say(text)
    assert local.requests == []
    assert turn.origin == program_line()
    assert local_line() not in turn.origin


@pytest.mark.parametrize(("kind", "text"), PROGRAM_ANSWERS, ids=PROGRAM_IDS)
def test_a_program_answer_under_the_cloud_mode_never_claims_the_cloud_model(kind, text):
    cloud = FakeLlamaServer("cloud")
    turn = talk(FakeLlamaServer("model"), cloud, CLOUD_POLICY, own=True).say(text)
    assert cloud.requests == []
    # Guard answers are routed local; a sum is routed to the cloud and answered by the
    # program, which then says that nothing went to the cloud.
    assert turn.origin in (program_line(), words("en", PROGRAM_CLOUD))
    assert "cloud model" not in turn.origin
    assert local_line() not in turn.origin


def test_a_memory_answer_is_a_program_answer(tmp_path):
    from gloxi.memory import Memory

    server = FakeLlamaServer("model")
    memory = Memory(tmp_path / "memory.json", enabled=True)
    t = Talk(Conversation(make_router(server), "SYS", today=TODAY, memory=memory), None)
    assert "remember" in t.say("Remember that my cat is called Murka.").text.casefold()
    assert t.turns[-1].origin == program_line()
    t.say("What do you remember?")
    assert t.turns[-1].origin == program_line()
    assert server.requests == []


def test_the_too_long_notice_is_a_program_answer():
    local = FakeLlamaServer("model")
    t = talk(local, tools=False)
    t.conv.context_budget = True
    turn = t.say("hello " * 3000)
    assert "too long" in turn.text
    assert local.requests == []
    assert turn.origin == program_line()


NO_RESULTS = [
    ({"available": True, "results": []}, "found nothing"),
    ({"available": False, "reason": "no_network"}, "no network connection"),
    ({"available": False, "reason": "timeout"}, "no network connection"),
    ({"available": False, "reason": "offline"}, "could not search"),
]


@pytest.mark.parametrize(
    ("result", "said"), NO_RESULTS, ids=[r.get("reason", "empty") for r, _ in NO_RESULTS]
)
def test_a_search_without_results_gets_the_programs_fixed_words(result, said):
    t = talk(
        ScriptedLlamaServer(SEARCH_CALL, "unused"),
        answer={"decision": "allowed", "code": "allowed", "result": result},
    )
    turn = t.say(SEARCH)
    assert said in turn.text
    if result.get("results") == []:
        # The search ran and answered: it is named.
        assert turn.origin == web_line()
    else:
        # No data came back, so the search is not named (origin.py names only a
        # program that returned data): the line names the local model that asked.
        assert turn.origin == local_line()


def test_after_a_search_failed_the_next_local_answer_is_local_again():
    t = talk(
        ScriptedLlamaServer(SEARCH_CALL, "unused", "Hello."),
        answer={"decision": "allowed", "code": "allowed", "result": {"available": False}},
    )
    t.say(SEARCH)
    assert t.say("hello").origin == local_line()


# -- failures on the way -------------------------------------------------------------------


def test_a_failing_local_model_does_not_fall_back_to_the_cloud_and_gets_no_line():
    cloud = FakeLlamaServer("Cloud answer.")
    turn = talk(FakeLlamaServer(status=500), cloud, tools=False).say("hello")
    assert turn.error is not None
    assert cloud.requests == []
    assert turn.origin == ""


def test_a_failure_after_a_cloud_answer_leaves_no_line_from_the_cloud_turn():
    t = talk(FakeLlamaServer(status=500), FakeLlamaServer("Cloud."), tools=False)
    assert t.say("hello", force="cloud").origin == cloud_line()
    failed = t.say("hello")
    assert failed.error is not None
    assert failed.origin == ""


@pytest.mark.parametrize("status", [500, 503, 429])
def test_a_cloud_error_before_any_word_gets_no_line(status):
    turn = talk(FakeLlamaServer("local"), FakeLlamaServer(status=status), CLOUD_POLICY).say("hello")
    assert turn.error is not None
    assert turn.origin == ""


def test_a_cloud_stream_cut_in_the_middle_gets_no_line():
    cut = cut_after("Cloud words that stop halfway", httpx.ReadError("cut"))
    turn = talk(FakeLlamaServer("local"), cut, CLOUD_POLICY).say("hello")
    assert turn.text.startswith("Cloud words")
    assert turn.error is not None
    assert turn.origin == ""


def test_a_cloud_stream_with_an_error_event_in_the_middle_gets_no_line():
    turn = talk(FakeLlamaServer("local"), error_chunk_after("Cloud start"), CLOUD_POLICY).say(
        "hello"
    )
    assert turn.text == "Cloud start"
    assert turn.error is not None
    assert turn.origin == ""


def test_a_local_stream_cut_in_the_middle_gets_no_line():
    turn = talk(cut_after("Local words that stop", httpx.ReadError("cut")), tools=False).say(
        "hello"
    )
    assert turn.error is not None
    assert turn.origin == ""


def test_web_search_returned_data_and_then_the_local_stream_breaks_gets_no_line():
    later = cut_after("Partial answer that stops", httpx.ReadError("cut"))
    t = talk(SecondRequest(ScriptedLlamaServer(SEARCH_CALL), later))
    turn = t.say(SEARCH)
    assert len(t.sandro.calls) == 1  # the search ran and returned data
    assert turn.text.startswith("Partial answer")
    assert turn.error is not None
    assert turn.origin == ""


def test_web_search_returned_data_and_then_the_local_model_returns_an_error():
    t = talk(SecondRequest(ScriptedLlamaServer(SEARCH_CALL), server_error))
    turn = t.say(SEARCH)
    assert len(t.sandro.calls) == 1
    assert turn.error is not None
    # No line at all: certainly not one that says only "this computer".
    assert turn.origin == ""


def test_a_search_tool_that_raises_gets_no_local_line():
    turn = talk(ScriptedLlamaServer(SEARCH_CALL, "Sorry."), fail=RuntimeError("boom")).say(SEARCH)
    assert turn.error is not None
    assert turn.origin == ""


def test_a_person_who_stops_reading_gets_no_line():
    conv = talk(FakeLlamaServer("A long enough answer to stop in the middle."), tools=False).conv
    stream = conv.ask("hello", conv.route("hello"))
    next(stream)
    stream.close()
    assert conv.last_origin == ""


def test_after_a_failure_the_next_answer_gets_its_own_line():
    t = talk(ScriptedLlamaServer("Fine."), FakeLlamaServer(status=500))
    assert t.say("hello", force="cloud").error is not None
    assert t.turns[-1].origin == ""
    assert t.say("hello").origin == local_line()


# -- the window ----------------------------------------------------------------------------


class OriginView(RecordingView):
    def show_origin(self, text: str) -> None:
        self.events.append(("origin", text))


def window(conv: Conversation, text: str) -> list[tuple]:
    view = OriginView()
    ChatController(conv, view, runner=sync).submit(text)
    return view.events


def shown(events: list[tuple]) -> list[str]:
    return [e[1] for e in events if e[0] == "origin"]


def test_the_window_is_given_the_cloud_line_for_a_cloud_answer():
    conv = talk(FakeLlamaServer("local"), FakeLlamaServer("Cloud."), CLOUD_POLICY).conv
    assert shown(window(conv, "hello")) == [cloud_line()]


def test_the_window_is_given_the_web_search_line():
    conv = talk(ScriptedLlamaServer(SEARCH_CALL, "Found [1].")).conv
    assert shown(window(conv, SEARCH)) == [web_line()]


def test_the_window_gets_the_program_line_for_a_program_answer():
    conv = talk(FakeLlamaServer("model"), own=True).conv
    assert shown(window(conv, "2+2")) == [program_line()]


def test_the_window_is_given_no_line_when_the_cloud_stream_breaks():
    cut = cut_after("Cloud words that stop halfway", httpx.ReadError("cut"))
    events = window(talk(FakeLlamaServer("local"), cut, CLOUD_POLICY).conv, "hello")
    assert "error" in [e[0] for e in events]
    assert shown(events) == []


def test_the_window_is_given_no_line_when_the_local_model_fails():
    events = window(talk(FakeLlamaServer(status=500), tools=False).conv, "hello")
    assert shown(events) == []


# -- every interface language --------------------------------------------------------------


@pytest.mark.parametrize("lang", LANGS)
def test_every_language_translates_the_origin_lines(lang, ui):
    ui(lang)
    lines = [local_line(lang), cloud_line(lang), program_line(lang), web_line(lang)]
    if lang != "en":
        assert local_line(lang) != LOCAL_HERE
        assert cloud_line(lang) != cloud_line("en")
    assert len(set(lines)) == 4
    assert names_network(cloud_line(lang), lang)
    assert names_network(web_line(lang), lang)
    assert not names_network(local_line(lang), lang)
    assert not claims_only_this_computer(web_line(lang), lang)


@pytest.mark.parametrize("lang", LANGS)
def test_in_every_language_a_network_answer_is_never_labelled_only_this_computer(lang, ui):
    ui(lang)
    seen: dict[str, str] = {}
    seen["local"] = talk(FakeLlamaServer("Hello."), tools=False).say("hello").origin
    cloud = talk(FakeLlamaServer("l"), FakeLlamaServer("Cloud."), CLOUD_POLICY)
    seen["cloud"] = cloud.say("hello").origin
    web = talk(
        ScriptedLlamaServer(SEARCH_CALL, "Found [1].", "Local again."),
        ScriptedLlamaServer("Cloud."),
    )
    seen["web"] = web.say(SEARCH).origin
    seen["after-web"] = web.say("thanks").origin
    seen["cloud-after-web"] = web.say("more", force="cloud").origin
    cut = cut_after("Cloud words that stop halfway", httpx.ReadError("cut"))
    seen["cloud-cut"] = talk(FakeLlamaServer("l"), cut, CLOUD_POLICY).say("hello").origin
    later = cut_after("Partial", httpx.ReadError("cut"))
    broken = talk(SecondRequest(ScriptedLlamaServer(SEARCH_CALL), later))
    seen["web-then-cut"] = broken.say(SEARCH).origin
    seen["program"] = talk(FakeLlamaServer("m"), own=True).say("2+2").origin

    assert seen["local"] == local_line(lang)
    assert seen["after-web"] == local_line(lang)
    assert seen["cloud"] == cloud_line(lang)
    assert seen["cloud-after-web"] == cloud_line(lang)
    assert seen["web"] == web_line(lang)
    assert seen["program"] == program_line(lang)
    for kind in ("cloud", "web", "cloud-after-web", "cloud-cut", "web-then-cut"):
        assert_network_not_local(seen[kind], lang)
        assert seen[kind] != local_line(lang), (kind, seen[kind])


@pytest.mark.parametrize("lang", LANGS)
def test_the_origin_lines_never_use_a_bare_local_label(lang):
    # The line spells out where the model ran; it never says only "Local"/"Локально".
    bare = {"local", "locally", "локально", "локальна"}
    for line in (local_line(lang), cloud_line(lang), web_line(lang), program_line(lang)):
        assert line.strip().casefold() not in bare
