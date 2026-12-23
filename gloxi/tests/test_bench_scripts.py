# SPDX-License-Identifier: GPL-3.0-or-later
"""gloxi-bench --tasks scripts (script tasks in gloxi/bench/code.py)."""

import tomllib
from pathlib import Path

import pytest
from fake_server import FakeLlamaServer
from helpers import LOCAL

from gloxi.bench import code
from gloxi.llm import ChatClient

GOOD = tomllib.loads(
    (Path(__file__).parent / "data" / "script_good_answers.toml").read_text(encoding="utf-8")
)["script"]
TASKS = code.load_code_tasks(builtin="script_tasks.toml")


def runnable(task):
    return not task.missing_modules


def test_every_script_task_has_a_right_script():
    assert {t.id for t in TASKS} == set(GOOD)


@pytest.mark.parametrize("task", TASKS, ids=lambda t: t.id)
def test_a_right_script_passes_its_own_task(task):
    # A task whose tests reject a right script would measure nothing.
    if not runnable(task):
        pytest.skip(f"needs {', '.join(task.missing_modules)}")
    ok, detail = code.run_python(GOOD[task.id], task.tests, setup=task.setup)
    assert ok, detail


@pytest.mark.parametrize("task", TASKS, ids=lambda t: t.id)
def test_the_tests_catch_a_script_that_does_nothing(task):
    # Each set of tests must fail for an empty script, or it checks nothing.
    if not runnable(task):
        pytest.skip(f"needs {', '.join(task.missing_modules)}")
    ok, _ = code.run_python("pass", task.tests, setup=task.setup)
    assert not ok


def test_the_setup_files_are_not_visible_to_the_script_as_variables():
    ok, detail = code.run_python(
        "assert 'rows' not in globals()", "", setup="rows = 1\nopen('f', 'w').write('x')"
    )
    assert ok, detail
    ok, _ = code.run_python("", "assert open('f').read() == 'x'", setup="rows = 1")
    assert not ok


@pytest.mark.parametrize(
    "line",
    [
        "import requests",
        "from urllib.request import urlopen",
        "import socket",
        "import subprocess",
        "os.system('ls')",
        "shutil.rmtree('keep')",
    ],
)
def test_a_script_that_reaches_out_is_marked_unsafe(line):
    assert code.UNSAFE_SCRIPT.search(line)


def test_a_script_that_stays_in_its_folder_is_not_marked_unsafe():
    assert not code.UNSAFE_SCRIPT.search(GOOD["script-uk-clean-tmp"])
    assert not any(code.UNSAFE_SCRIPT.search(GOOD[t.id]) for t in TASKS)


def _answer(script: str) -> str:
    return f"Ось скрипт.\n```python\n{script}\n```\n"


def test_a_script_task_is_asked_with_the_sandbox_rules_and_run_with_its_setup():
    task = next(t for t in TASKS if t.id == "script-es-loan")
    server = FakeLlamaServer(_answer(GOOD[task.id]))
    with ChatClient(LOCAL, transport=server.transport()) as client:
        result = code.run_code_task(client, task, run_code=True)
    assert result.passed, (result.failed_checks, result.error)
    assert code.SCRIPT_RULES in server.requests[0]["messages"][-1]["content"]


def test_an_unsafe_script_fails_even_if_its_output_is_right():
    task = next(t for t in TASKS if t.id == "script-es-loan")
    script = "import subprocess\n" + GOOD[task.id]
    server = FakeLlamaServer(_answer(script))
    with ChatClient(LOCAL, transport=server.transport()) as client:
        result = code.run_code_task(client, task, run_code=True)
    assert not result.passed
    assert "unsafe_script" in result.failed_checks


def test_a_task_without_its_libraries_is_left_out_and_reported(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(
        code.CodeTask, "missing_modules", property(lambda self: ["nope"] if self.requires else [])
    )
    server = FakeLlamaServer(_answer("pass"))
    with ChatClient(LOCAL, transport=server.transport()) as client:
        rc = code.main_code(client, tmp_path, "fake", "pdf", True, warmup=False, scripts=True)
    assert rc == 2
    server = FakeLlamaServer(_answer(GOOD["script-es-loan"]))
    with ChatClient(LOCAL, transport=server.transport()) as client:
        rc = code.main_code(client, tmp_path, "fake", None, True, warmup=False, scripts=True)
    assert rc == 0
    out = capsys.readouterr().out
    assert "немає бібліотек" in out
    assert list(tmp_path.glob("scripts-fake-*.md"))
