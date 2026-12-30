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
    assert "only its beginning" in said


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
