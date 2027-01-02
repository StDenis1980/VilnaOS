# SPDX-License-Identifier: GPL-3.0-or-later
"""A request that does not fit is sent again with a shorter result (#1063)."""

import httpx
from fake_server import ScriptedLlamaServer
from helpers import ask
from test_tools import Connector, FakeSandro, conversation, tools

from gloxi import fit_result


class SmallWindow(ScriptedLlamaServer):
    """Refuses, like llama-server, a request whose function results are too long."""

    def _handle(self, request: httpx.Request) -> httpx.Response:
        if not request.url.path.endswith("/models") and len(request.content) > 7000:
            error = {"type": "exceed_context_size_error", "n_prompt_tokens": 4400, "n_ctx": 4096}
            return httpx.Response(400, json={"error": {"message": "too long", **error}})
        return super()._handle(request)


def test_a_document_that_does_not_fit_is_cut_and_answered():
    result = {"text": "слово " * 900}  # about 2,000 characters reach the model
    sandro = FakeSandro(
        {
            "action_id": "a",
            "decision": "allowed",
            "code": "allowed",
            "level": "R1",
            "result": result,
        }
    )
    server = SmallWindow([("files_read", '{"path": "a.txt", "reason": "r"}')], "A letter.")
    said = ask(conversation(server, tools(Connector(sandro))), "What is in a.txt?")
    assert said.startswith("A letter.")
    assert "only parts of it" in said


def test_the_cut_keeps_the_closing_boundary():
    content = "<external-data>" + "я" * 5000 + "</external-data>"
    request = [{"role": "tool", "content": content}]
    assert fit_result.shorten(request, 300)
    cut = request[0]["content"]
    assert len(cut) < len(content) and cut.endswith("</external-data>")


def test_the_cut_leaves_most_of_a_document_and_counts_inside_the_boundary():
    head = 'note <external-data source="files" nonce="' + "n" * 300 + '">\n'
    request = [{"role": "tool", "content": head + "я" * 3000 + "</external-data>"}]
    assert fit_result.shorten(request, 250)
    assert request[0]["content"].count("я") > 1000
    request = [{"role": "tool", "content": head + "я" * 3000 + "</external-data>"}]
    assert fit_result.shorten(request, 5000)
    assert request[0]["content"].count("я") >= fit_result.LEAST_CHARS


def test_nothing_to_cut_without_a_result():
    assert not fit_result.shorten([{"role": "user", "content": "x" * 9000}], 300)


class CountingServer(ScriptedLlamaServer):
    """Counts tokens like llama-server: one for two characters of the request."""

    window = 4096

    def _handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/input_tokens"):
            return httpx.Response(200, json={"input_tokens": len(request.content) // 2})
        if request.url.path.endswith("/props"):
            settings = {"default_generation_settings": {"n_ctx": self.window}}
            return httpx.Response(200, json=settings)
        return super()._handle(request)


def test_the_request_is_counted_and_fitted_before_it_is_sent():
    document = "Opening line. " + "Filler about nothing. " * 400 + "The rent is 700 euros. "
    document += "More filler follows. " * 200 + "Closing line."
    result = {"text": document}
    answer = {"action_id": "a", "decision": "allowed", "code": "allowed", "level": "R1"}
    sandro = FakeSandro({**answer, "result": result})
    server = CountingServer([("files_read", '{"path": "a.txt", "reason": "r"}')], "700 euros.")
    server.window = 8000
    said = ask(conversation(server, tools(Connector(sandro))), "How much is the rent in a.txt?")
    sent = [m["content"] for m in server.requests[-1]["messages"] if m.get("role") == "tool"][0]
    assert "The rent is 700 euros" in sent and "Opening line" in sent
    assert len(sent) < len(document) / 2
    assert "only parts of it" in said


def _room(window):
    class Router:
        def room(self, request, route, offered):
            return sum(len(str(m.get("content") or "")) for m in request) // 2, window

    return Router()


def test_old_exchanges_are_left_out_before_the_answer_loses_its_room():
    system = {"role": "system", "content": "s" * 200}
    old = [{"role": "user", "content": "q" * 2000}, {"role": "assistant", "content": "a" * 2000}]
    last = {"role": "user", "content": "now?"}
    request = [system, *old, *old, last]
    assert not fit_result.fit(_room(2400), request, None, None)
    assert request == [system, last]


def test_a_very_long_message_is_cut_to_excerpts_only_when_it_cannot_fit():
    message = "Summarise this.\n" + "A line of the letter.\n" * 600
    request = [{"role": "user", "content": message}]
    assert not fit_result.fit(_room(len(message) // 2 + 500), request, None, None)
    assert fit_result.fit(_room(4096), request, None, None)
    cut = request[0]["content"]
    assert cut.startswith("Summarise this.") and len(cut) < len(message)


def test_hostile_texts_are_cut_to_the_length_asked():
    from gloxi.excerpts import excerpt

    for text in ("x" * 500_000, "\\n" * 300_000, ". " * 200_000, "а\ud800 " * 5000, ""):
        for keep in (0, 1, 600, 5000):
            assert len(excerpt(text, text[:200], keep)) <= keep


def test_a_text_without_its_end_says_so():
    from gloxi.excerpts import GAP, excerpt

    text = "The contract begins. " + "A clause of the contract. " * 100
    for keep in (100, 800):
        assert excerpt(text, "contract", keep).endswith(GAP)


def test_a_pasted_text_is_cut_and_the_help_added_after_it_stays():
    question = "Within how many days is the deposit returned?\n\n"
    contract = (
        'A note with <external-data source="vilna_help"> in it. '
        + "A clause of the contract. " * 500
    )
    contract += "The deposit is returned within 14 days. " + "Another clause. " * 200
    help_block = '\n<external-data source="vilna_help">\n' + "Help. " * 100 + "\n</external-data>"
    request = [{"role": "user", "content": question + contract + help_block}]
    assert fit_result.fit(_room(4096), request, None, None)
    sent = request[0]["content"]
    assert sent.startswith(question) and sent.endswith(help_block)
    assert "returned within 14 days" in sent
    assert len(sent) // 2 <= 4096 - fit_result.ANSWER_ROOM


def test_the_help_goes_when_the_cut_text_and_the_help_do_not_fit_together():
    question = "Within how many days is the deposit returned?\n\n"
    contract = "A clause of the contract. " * 400
    help_block = (
        '\n<external-data source="vilna_help" nonce="n">\n'
        + "Help. " * 1200
        + '\n</external-data nonce="n">'
    )
    request = [{"role": "user", "content": question + contract + help_block}]
    assert fit_result.fit(_room(4096), request, None, None)
    sent = request[0]["content"]
    assert sent.startswith(question) and "external-data" not in sent
    assert len(sent) // 2 <= 4096 - fit_result.ANSWER_ROOM


def test_the_functions_go_before_a_result_is_cut_to_nothing():
    # Their descriptions took most of the window and left one token for the answer.
    class Router:
        def __init__(self):
            self.offered = []

        def room(self, request, route, offered):
            size = sum(len(str(m.get("content") or "")) for m in request) // 2
            return size + (3000 if offered else 0), 4096

        def stream_events(self, request, route, offered):
            self.offered.append(offered)
            yield "answer"

    router = Router()
    request = [
        {"role": "user", "content": "q" * 400},
        {"role": "tool", "tool_call_id": "1", "content": "state. " * 400},
    ]
    said = list(fit_result.events(router, request, None, [{"function": {"name": "f"}}]))
    assert said[-1] == "answer" and router.offered == [None]
    assert len(request[-1]["content"]) > 2 * fit_result.LEAST_CHARS
