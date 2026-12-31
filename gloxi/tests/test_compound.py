# SPDX-License-Identifier: GPL-3.0-or-later
"""gloxi.compound: which messages the program runs in steps, and the steps."""

import pytest
from fake_server import FakeLlamaServer
from helpers import TODAY, ask, make_router
from test_tools import Connector, FakeSandro, real_sandro  # noqa: F401

from gloxi import compound
from gloxi.chat import Conversation
from gloxi.tools import FileTools

pytest.importorskip("sandro")


@pytest.mark.parametrize(
    "text",
    [
        "Знайди «звіт за травень.pdf» і скажи, про що він",
        "відкрий файл договір.txt та перекажи його коротко.",
        "Find the file contract.pdf and tell me what it is about",
        'Please open "lease 2026.docx" and summarise it, please',
        "Busca el archivo contrato.pdf y dime de qué trata.",
        "Otwórz plik umowa.pdf i powiedz, o czym jest",
    ],
)
def test_a_whole_request_is_taken(text):
    assert compound.wanted(text) is not None


@pytest.mark.parametrize(
    "text",
    [
        "Find contract.pdf and tell me what it is about, then delete it",
        "Don't open contract.pdf and summarise it",
        "How do I find contract.pdf and summarise it?",
        "Find the lease contract and tell me what it is about",
        "Find ~/Documents/contract.pdf and summarise it",
        "Find photo.jpg and tell me what is in it",
        "Знайди звіт.pdf і скопіюй його в Архів",
    ],
)
def test_anything_else_is_left_to_the_model(text):
    assert compound.wanted(text) is None


class Folder(FakeSandro):
    def __init__(self, *found, decision="allowed"):
        ops = [{"name": n, "summary": n, "level": "R1"} for n in ("search", "read")]
        super().__init__(
            listed=[{"tool": "org.vilna.mcp.files", "description": "Files", "operations": ops}]
        )
        self.found, self.decision = found, decision

    def request_action(self, **kw):
        self.calls.append(kw)
        if kw["operation"] == "search":
            result = {"matches": [{"path": p, "match": "name"} for p in self.found]}
        else:
            result = {"text": "Rent is due on the fifth."}
        return {"decision": self.decision, "code": self.decision, "message": "", "result": result}


def talk(tmp_path, *names, on=True, **kwargs):
    sandro = Folder(*(str(tmp_path / n) for n in names), **kwargs)
    tools = FileTools(Connector(sandro), [tmp_path], home=tmp_path)
    model = FakeLlamaServer("It is a lease.")
    conv = Conversation(
        make_router(model),
        "SYS",
        tools=tools,
        compound_requests=on,
        language_hint="inline",
        today=TODAY,
    )
    return sandro, model, conv


def operations(sandro):
    return [c["operation"] for c in sandro.calls]


ASK = "Find lease.txt and tell me what it is about"


def test_one_file_is_read_and_the_model_has_no_functions(tmp_path):
    sandro, model, conv = talk(tmp_path, "lease.txt", "old lease.txt")
    assert ask(conv, ASK) == "It is a lease."
    assert operations(sandro) == ["search", "read"]
    (request,) = model.requests
    assert "tools" not in request
    read = request["messages"][-1]["content"]
    # The person's question stands after the file's words, not only before them (#1151).
    assert read.index("Rent is due") < read.rindex(ASK)
    assert "Rent is due" not in str(conv.history)


@pytest.mark.parametrize("names", [("a/lease.txt", "b/lease.txt"), ("old lease.txt",)])
def test_an_uncertain_match_is_asked_and_the_number_answers(tmp_path, names):
    sandro, model, conv = talk(tmp_path, *names)
    assert f"1. {tmp_path / names[0]}" in ask(conv, ASK)
    assert operations(sandro) == ["search"]
    assert not model.requests
    assert ask(conv, "1") == "It is a lease."
    assert str(tmp_path / names[0]) in str(sandro.calls[-1])
    assert model.requests[0]["messages"][-3]["content"] == ASK


def test_nothing_found_and_a_refusal_are_said_without_the_model(tmp_path):
    for sandro, model, conv in (talk(tmp_path), talk(tmp_path, "lease.txt", decision="denied")):
        assert "lease.txt" in ask(conv, ASK)
        assert operations(sandro) == ["search"]
        assert not model.requests


def test_off_the_message_goes_to_the_model_with_its_functions(tmp_path):
    sandro, model, conv = talk(tmp_path, "lease.txt", on=False)
    ask(conv, ASK)
    assert not sandro.calls
    assert model.requests[0]["tools"]


def test_end_to_end_through_the_real_sandro_and_files_server(real_sandro):  # noqa: F811
    from sandro.client import SandroClient
    from sandro.confirm import Answer

    docs, path, confirmer, _config = real_sandro
    confirmer._answer = Answer.ONCE  # the person allows the search and the read
    model = FakeLlamaServer("A meeting.")
    tools = FileTools(lambda: SandroClient.connect(path, timeout=10), [docs])
    conv = Conversation(make_router(model), "SYS", tools=tools, compound_requests=True, today=TODAY)
    try:
        assert ask(conv, "Find plan.txt and tell me what it is about") == "A meeting."
        assert [q.operation for q in confirmer.questions] == ["search", "read"]
        assert "Зустріч" in model.requests[0]["messages"][-1]["content"]
    finally:
        tools.reset()
