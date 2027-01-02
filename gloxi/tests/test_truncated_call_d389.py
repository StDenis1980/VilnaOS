# SPDX-License-Identifier: GPL-3.0-or-later
"""Issue #1221: the model cuts off tool call arguments, llama-server answers HTTP 500."""

import json

import httpx
import pytest
from fake_server import ScriptedLlamaServer
from helpers import TODAY, ask, make_router
from test_tools import Connector, FakeSandro

from gloxi import truncated_call
from gloxi.chat import Conversation
from gloxi.llm import ModelError
from gloxi.tools import FileTools

pytest.importorskip("sandro")

# The error as llama-server sent it (issue #1221), inside its JSON error body.
CUT_ERROR = (
    "Failed to parse tool call arguments as JSON: parse_error.101 while parsing a string "
    "at line 1 column 1834: missing closing quote"
)
ASK = "Save a draft of a reply to this letter please, it is long and I want it kept"


class FailingServer(ScriptedLlamaServer):
    """Answers the turns in order; a turn ``("http", status, message)`` is an error reply,
    ``("stream_error", message)`` an error inside a 200 stream."""

    def _handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/chat/completions"):
            body = json.loads(request.content)
            if self.turns and isinstance(self.turns[0], tuple):
                self.requests.append(body)
                turn = self.turns.pop(0)
                if turn[0] == "http":
                    return httpx.Response(turn[1], json={"error": {"message": turn[2]}})
                events = [
                    {"choices": [{"delta": {"content": "Here is "}}]},
                    {"error": {"code": 500, "message": turn[1]}},
                ]
                text = "".join(f"data: {json.dumps(e)}\n\n" for e in events)
                return httpx.Response(
                    200, content=text.encode(), headers={"content-type": "text/event-stream"}
                )
        return super()._handle(request)


def talk(tmp_path, *turns):
    sandro = FakeSandro()
    tools = FileTools(Connector(sandro), [tmp_path], home=tmp_path)
    model = FailingServer(*turns)
    conv = Conversation(make_router(model), "SYS", tools=tools, language_hint="inline", today=TODAY)
    return sandro, model, conv


def test_http_500_cut_arguments_gives_plain_words_and_no_action(tmp_path):
    sandro, model, conv = talk(tmp_path, ("http", 500, CUT_ERROR))
    answer = ask(conv, ASK)
    assert answer == truncated_call.says("en")
    assert "HTTP" not in answer and "500" not in answer and "JSON" not in answer
    assert sandro.calls == []
    assert len(model.requests) == 1


def test_the_words_are_in_the_language_of_the_message(tmp_path):
    sandro, _, conv = talk(tmp_path, ("http", 500, CUT_ERROR))
    answer = ask(conv, "Збережи чернетку відповіді на цей лист, будь ласка, він довгий")
    assert answer == truncated_call.says("uk")
    assert sandro.calls == []


def test_an_error_inside_the_stream_is_said_the_same_way(tmp_path):
    sandro, _, conv = talk(tmp_path, ("stream_error", CUT_ERROR))
    answer = ask(conv, ASK)
    assert answer.startswith("Here is ")
    assert answer.endswith(truncated_call.says("en"))
    assert sandro.calls == []


def test_after_an_earlier_call_ran_the_words_do_not_say_nothing_was_done(tmp_path):
    path = tmp_path / "note.txt"
    sandro, _, conv = talk(
        tmp_path,
        [("files_read", json.dumps({"path": str(path)}))],
        ("http", 500, CUT_ERROR),
    )
    answer = ask(conv, "Read note.txt and then summarise it please")
    assert [c["operation"] for c in sandro.calls] == ["read"]
    assert answer.endswith(truncated_call.says("en", earlier=True))
    assert "nothing was done" not in answer


def test_another_model_error_is_still_raised(tmp_path):
    _, _, conv = talk(tmp_path, ("http", 500, "context is broken"))
    with pytest.raises(ModelError):
        ask(conv, ASK)


def test_a_whole_call_still_runs(tmp_path):
    path = tmp_path / "note.txt"
    sandro, _, conv = talk(tmp_path, [("files_read", json.dumps({"path": str(path)}))], "Read.")
    assert ask(conv, "Read note.txt please") == "Read."
    assert [c["operation"] for c in sandro.calls] == ["read"]


def test_the_failed_exchange_is_kept_with_the_plain_words(tmp_path):
    _, _, conv = talk(tmp_path, ("http", 500, CUT_ERROR))
    ask(conv, ASK)
    assert conv.history[-1] == {"role": "assistant", "content": truncated_call.says("en")}
    assert conv.history[-2]["content"] == ASK


TEXT = f"model endpoint returned HTTP 500: {CUT_ERROR}"


@pytest.mark.parametrize("error", [TEXT, ModelError(TEXT), CUT_ERROR, CUT_ERROR.upper()])
def test_the_cut_error_is_recognised(error):
    assert truncated_call.is_cut_arguments(error)


@pytest.mark.parametrize(
    "error",
    [
        "model endpoint returned HTTP 500: internal error",
        "model endpoint returned HTTP 400: Failed to parse request body as JSON",
        "cannot reach the model at http://127.0.0.1:8080",
        "",
    ],
)
def test_other_errors_are_not_taken_for_it(error):
    assert not truncated_call.is_cut_arguments(error)


def test_every_language_has_both_texts_and_unknown_is_english():
    for lang, pair in truncated_call._SAYS.items():
        assert len(pair) == 2 and all(pair), lang
        assert truncated_call.says(lang) == pair[0]
        assert truncated_call.says(lang, earlier=True) == pair[1]
    assert truncated_call.says(None) == truncated_call.says("en")
    assert truncated_call.says("xx") == truncated_call.says("en")
    assert len(truncated_call._SAYS) == 14


def test_words_after_an_already_shown_answer_start_a_new_paragraph(tmp_path):
    _, _, conv = talk(tmp_path, ("stream_error", CUT_ERROR))
    answer = ask(conv, ASK)
    assert answer.startswith("Here is")
    assert "\n\n" + truncated_call.says("en") in answer
    assert "\\n" not in answer
