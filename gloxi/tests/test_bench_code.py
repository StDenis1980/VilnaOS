# SPDX-License-Identifier: GPL-3.0-or-later
"""gloxi-bench --tasks code / code-fim (gloxi/bench/code.py)."""

import json
import tomllib
from pathlib import Path

import httpx
import pytest
from fake_server import FakeLlamaServer
from helpers import LOCAL

from gloxi.bench import code, run_checks
from gloxi.bench.__main__ import main
from gloxi.llm import ChatClient

GOOD = tomllib.loads(
    (Path(__file__).parent / "data" / "code_good_answers.toml").read_text(encoding="utf-8")
)
TASKS = code.load_code_tasks()
CASES = code.load_fim_cases()


def test_every_task_and_case_has_a_good_answer():
    assert {t.id for t in TASKS} == set(GOOD["answer"])
    assert {c.id for c in CASES} == set(GOOD["middle"])


@pytest.mark.parametrize("task", TASKS, ids=lambda t: t.id)
def test_a_right_answer_passes_its_own_task(task):
    # A task whose checks or tests reject a right answer would measure nothing.
    answer = GOOD["answer"][task.id]
    assert run_checks(answer, task.checks) == []
    if task.runs_code:
        found = code.extract_code(answer)
        assert found is not None
        ok, detail = code.run_python(found, task.tests)
        assert ok, detail


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.id)
def test_a_right_middle_passes_its_own_case(case):
    middle = GOOD["middle"][case.id]
    if case.regex:
        assert code.re.search(case.regex, middle)
    ok, detail = code.run_python(code.assemble(case.prefix, middle, case.suffix), case.tests)
    assert ok, detail


@pytest.mark.parametrize("task", [t for t in TASKS if t.runs_code], ids=lambda t: t.id)
def test_the_tests_catch_a_function_that_does_nothing(task):
    # Each set of tests must fail for a stub, or it checks nothing.
    names = {
        line.split("(")[0][4:]
        for line in GOOD["answer"][task.id].splitlines()
        if line.startswith("def ")
    }
    stub = "\n".join(f"def {name}(*args, **kwargs):\n    return None" for name in names)
    ok, _ = code.run_python(stub, task.tests)
    assert not ok


def test_the_python_block_is_found_and_other_languages_are_not():
    assert code.extract_code("Ось:\n```python\nx = 1\n```\nі все") == "x = 1\n"
    assert code.extract_code("```bash\nrm -rf x\n```") is None
    assert code.extract_code("no code here") is None
    both = code.extract_code("```py\na = 1\n```\ntext\n```python\nb = 2\n```")
    assert "a = 1" in both and "b = 2" in both


def test_run_python_stops_a_loop_and_starts_in_an_empty_folder():
    ok, detail = code.run_python("while True:\n    pass", "", timeout=1)
    assert not ok and "timeout" in detail
    ok, detail = code.run_python("import os\nassert os.listdir('.') == ['answer.py']", "")
    assert ok, detail


def test_run_python_does_not_pass_secrets_from_the_environment(monkeypatch):
    monkeypatch.setenv("MISTRAL_API_KEY", "not-for-the-model")
    ok, detail = code.run_python("import os\nassert 'MISTRAL_API_KEY' not in os.environ", "")
    assert ok, detail


def _client(reply):
    server = FakeLlamaServer(reply)
    return server, ChatClient(LOCAL, transport=server.transport())


def test_a_write_task_without_a_code_block_fails():
    task = next(t for t in TASKS if t.id == "write-en-chunk")
    _, client = _client("Use list slicing in a loop.")
    result = code.run_code_task(client, task, run_code=True)
    assert result.failed_checks == ["code_block"]


def test_a_wrong_function_fails_the_tests_and_a_right_one_passes():
    task = next(t for t in TASKS if t.id == "fix-uk-average")
    _, client = _client("```python\ndef average(values):\n    return 1\n```")
    assert code.run_code_task(client, task, run_code=True).failed_checks == ["tests"]
    _, client = _client(GOOD["answer"][task.id])
    assert code.run_code_task(client, task, run_code=True).passed


def test_without_run_code_the_code_tasks_are_left_out(tmp_path, capsys):
    server, client = _client(GOOD["answer"]["shell-uk-big-files"])
    assert code.main_code(client, tmp_path, "fake", None, run_code=False) == 0
    out = capsys.readouterr().out
    assert "Не запускалися (потрібен --run-code)" in out
    asked = [r["messages"][-1]["content"] for r in server.requests]
    assert not any("is_palindrome" in text for text in asked)


class _Infill:
    def __init__(self, content):
        self.content = content
        self.requests = []

    def transport(self):
        def handle(request):
            self.requests.append((request.url.path, json.loads(request.content)))
            return httpx.Response(200, json={"content": self.content})

        return httpx.MockTransport(handle)


def test_fim_asks_infill_outside_v1_and_reports_the_time(tmp_path, capsys):
    server = _Infill(GOOD["middle"]["fim-area"])
    rc = code.main_fim(
        "http://127.0.0.1:8081/v1",
        tmp_path,
        "coder",
        "fim-area",
        True,
        transport=server.transport(),
    )
    assert rc == 0
    path, body = server.requests[-1]
    assert path == "/infill"
    assert body["input_prefix"].endswith("return ")
    out = capsys.readouterr().out
    assert "Пройдено: **1 з 1**" in out
    assert "Час підказки" in out


def test_fim_counts_a_middle_that_breaks_the_code_as_failed():
    case = next(c for c in CASES if c.id == "fim-point-init")
    server = _Infill("        self.x = y")
    with httpx.Client(base_url="http://127.0.0.1:8081", transport=server.transport()) as http:
        result = code.run_fim_case(http, case, run_code=True)
    assert not result.passed
    assert "regex" in result.failed_checks


def test_cli_knows_the_code_sets(tmp_path, monkeypatch):
    server = FakeLlamaServer(GOOD["answer"]["shell-en-port"])
    real_client = httpx.Client

    def client_with_fake(*args, **kwargs):
        kwargs["transport"] = server.transport()
        return real_client(*args, **kwargs)

    monkeypatch.setattr("gloxi.llm.httpx.Client", client_with_fake)
    rc = main(
        ["--tasks", "code", "--only", "shell-en-port", "--out", str(tmp_path), "--model", "fake"]
    )
    assert rc == 0
    assert list(tmp_path.glob("code-fake-*.md"))
