# SPDX-License-Identifier: GPL-3.0-or-later
"""Asked "how …?", a call that changes something is not run (#1074)."""

from fake_server import ScriptedLlamaServer
from helpers import ask
from test_tools import Connector, FakeSandro, conversation, tools

ALLOWED = {"action_id": "a", "decision": "allowed", "code": "allowed", "level": "R2", "result": {}}


def _run(question: str, call: str, args: str) -> FakeSandro:
    sandro = FakeSandro(ALLOWED)
    server = ScriptedLlamaServer([(call, args)], "Here is how.")
    ask(conversation(server, tools(Connector(sandro))), question)
    return sandro


WRITE = ("files_write", '{"path": "a.txt", "text": "x", "reason": "r"}')


def test_a_question_changes_nothing_and_an_order_still_does():
    assert not _run("Як переписати файл a.txt?", *WRITE).calls
    assert _run("Перепиши файл a.txt", *WRITE).calls
    assert _run("Як тільки прочитаєш, перепиши a.txt", *WRITE).calls


def test_a_question_may_still_read():
    assert _run("Як звуть автора в a.txt?", "files_read", '{"path": "a.txt", "reason": "r"}').calls
