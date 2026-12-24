# SPDX-License-Identifier: GPL-3.0-or-later
"""gloxi-bench with GLOXI_BENCH_MEMORY set must not fail in chat.extras (#811).

`chat_options()` adds a `memory` entry for the conversation scenarios
(dialog, agent), which hand it to `Conversation(memory=...)`. The plain task
runner `run_task` passes the same dict on to `chat.extras()`, which has no
`memory` parameter, so every task of a plain set ends with
`TypeError: extras() got an unexpected keyword argument 'memory'`.
The advice set already drops `memory` before calling `extras()`.

No model and no network: a recording client answers every request. The real
bench memory is sealed with `cryptography`; where that does not load, the
same cases run with a stand-in object, because `run_task` only passes the
memory along. The real memory is also checked wherever it can be built.
"""

from __future__ import annotations

import inspect

import pytest

from gloxi.bench import Task, advice, chat_options, memory_fixture, run_task
from gloxi.chat import Conversation, extras

CRASH = "#811: run_task passes memory from chat_options() to extras(), which rejects it"

UK_TASK = Task("uk", "розмова", "Столиця Литви?", checks={"lang": "uk"})
EN_TASK = Task("en", "розмова", "What is the capital of Lithuania?", checks={"lang": "en"})


class Recorder:
    """A model stand-in that keeps every request and answers with a fixed text."""

    def __init__(self, text: str = "Vilnius.") -> None:
        self.text = text
        self.requests: list[list[dict]] = []

    def stream(self, messages):
        self.requests.append([dict(m) for m in messages])
        yield self.text


class FakeMemory:
    """Stands in for the made-up bench memory: run_task only passes it along."""


def _crypto_works() -> bool:
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # noqa: F401
    except Exception:  # not installed, or its compiled backend does not load
        return False
    return True


real_only = pytest.mark.skipif(
    not _crypto_works(), reason="the real bench memory is sealed with cryptography"
)

# "real": the invented memory of memory_fixture; "fake": a stand-in in its place.
SOURCES = [pytest.param("real", marks=real_only), "fake"]


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in (
        "GLOXI_BENCH_MEMORY",
        "GLOXI_CHAT_HELP",
        "GLOXI_CHAT_LANGUAGE_HINT",
        "GLOXI_RECIPES",
        "GLOXI_TOOLS_PICKER",
    ):
        monkeypatch.delenv(name, raising=False)


def _set_memory(monkeypatch, kind: str | None, source: str = "real") -> None:
    if kind is None:
        monkeypatch.delenv("GLOXI_BENCH_MEMORY", raising=False)
    else:
        monkeypatch.setenv("GLOXI_BENCH_MEMORY", kind)
    if source == "fake":
        monkeypatch.setattr(
            memory_fixture,
            "build",
            lambda k, folder=None: FakeMemory() if k.strip().lower() in ("few", "full") else None,
        )


def _sent(task: Task = UK_TASK) -> list[dict]:
    client = Recorder()
    result = run_task(client, task)
    assert result.error is None
    return client.requests[-1]


# --- the crash itself -------------------------------------------------------------


@pytest.mark.xfail(strict=True, reason=CRASH)
@pytest.mark.parametrize("source", SOURCES)
@pytest.mark.parametrize("kind", ["few", "full"])
def test_run_task_with_bench_memory_does_not_raise(monkeypatch, kind, source):
    _set_memory(monkeypatch, kind, source)
    assert chat_options()["memory"] is not None  # the memory itself is there
    messages = _sent()
    assert messages[-1]["role"] == "user"


@pytest.mark.xfail(strict=True, reason=CRASH)
@pytest.mark.parametrize("kind", ["maybe", "off", "0", "none"])
def test_run_task_with_an_unknown_or_off_value_does_not_raise(monkeypatch, kind):
    # Even a value that builds no memory puts "memory": None into chat_options().
    _set_memory(monkeypatch, kind)
    assert chat_options()["memory"] is None
    _sent()


@pytest.mark.xfail(strict=True, reason=CRASH)
@pytest.mark.parametrize("source", SOURCES)
@pytest.mark.parametrize("kind", [" FEW ", "Full", "\tfull\n"])
def test_run_task_accepts_the_value_as_chat_options_reads_it(monkeypatch, kind, source):
    _set_memory(monkeypatch, kind, source)
    assert chat_options()["memory"] is not None
    _sent()


@pytest.mark.xfail(strict=True, reason=CRASH)
@pytest.mark.parametrize("source", SOURCES)
@pytest.mark.parametrize(
    ("help_mode", "hint"),
    [("off", "off"), ("inline", "off"), ("off", "inline"), ("inline", "inline")],
)
def test_run_task_with_memory_works_for_every_chat_setting(monkeypatch, help_mode, hint, source):
    monkeypatch.setenv("GLOXI_CHAT_HELP", help_mode)
    monkeypatch.setenv("GLOXI_CHAT_LANGUAGE_HINT", hint)
    _set_memory(monkeypatch, "few", source)
    _sent()
    _sent(EN_TASK)


@pytest.mark.xfail(strict=True, reason=CRASH)
def test_the_error_is_not_hidden_as_a_model_error(monkeypatch):
    # The TypeError escapes run_task instead of becoming Result.error, so the
    # whole run stops at the first task.
    _set_memory(monkeypatch, "full", "fake")
    result = run_task(Recorder(), UK_TASK)
    assert result.error is None


# --- what the fix must keep -------------------------------------------------------


@pytest.mark.xfail(strict=True, reason=CRASH)
@pytest.mark.parametrize("source", SOURCES)
@pytest.mark.parametrize("kind", ["few", "full", "maybe", "off"])
@pytest.mark.parametrize(
    ("help_mode", "hint"),
    [(None, None), ("off", "off"), ("inline", "off"), ("off", "inline")],
)
def test_memory_does_not_change_what_a_plain_task_sends(monkeypatch, kind, help_mode, hint, source):
    """A plain task has no Conversation, so the memory block has nowhere to go:
    with the variable set, the request must be the same as without it."""
    if help_mode is not None:
        monkeypatch.setenv("GLOXI_CHAT_HELP", help_mode)
        monkeypatch.setenv("GLOXI_CHAT_LANGUAGE_HINT", hint)
    for task in (UK_TASK, EN_TASK):
        without = _sent(task)
        _set_memory(monkeypatch, kind, source)
        with_memory = _sent(task)
        _set_memory(monkeypatch, None)
        assert with_memory == without


@pytest.mark.xfail(strict=True, reason=CRASH)
def test_a_task_system_prompt_is_kept_with_memory(monkeypatch):
    _set_memory(monkeypatch, "few", "fake")
    task = Task("j", "структура", "анекдот", system="JSON only", checks={"json_keys": ["tool"]})
    messages = _sent(task)
    assert messages[0] == {"role": "system", "content": "JSON only"}


def test_without_the_variable_the_request_is_unchanged():
    messages = _sent()
    assert messages[1]["content"].startswith("Столиця Литви?")
    assert "memory" not in chat_options()


def test_without_the_variable_and_chat_off_the_prompt_goes_as_it_is(monkeypatch):
    monkeypatch.setenv("GLOXI_CHAT_HELP", "off")
    monkeypatch.setenv("GLOXI_CHAT_LANGUAGE_HINT", "off")
    assert _sent()[1]["content"] == "Столиця Литви?"


def test_an_empty_value_counts_as_unset(monkeypatch):
    monkeypatch.setenv("GLOXI_BENCH_MEMORY", "")
    assert "memory" not in chat_options()
    _sent()


def test_a_blank_value_counts_as_unset(monkeypatch):
    monkeypatch.setenv("GLOXI_BENCH_MEMORY", "   ")
    assert "memory" not in chat_options()
    _sent()


# --- the other call sites of chat_options() ---------------------------------------


@pytest.mark.parametrize("source", SOURCES)
@pytest.mark.parametrize("kind", ["few", "full", "maybe"])
def test_advice_already_runs_with_bench_memory(monkeypatch, kind, source):
    _set_memory(monkeypatch, kind, source)
    case = advice.load_cases()[0]
    answer = advice.ask(Recorder("Відпочиньте."), case)
    assert answer.error is None and answer.answers


def test_extras_has_no_memory_parameter():
    assert "memory" not in inspect.signature(extras).parameters


def test_conversation_takes_memory_for_the_scenarios():
    assert "memory" in inspect.signature(Conversation.__init__).parameters


@pytest.mark.parametrize("source", SOURCES)
@pytest.mark.parametrize("kind", [None, "few", "full", "maybe"])
def test_chat_options_keys_fit_conversation(monkeypatch, kind, source):
    _set_memory(monkeypatch, kind, source)
    accepted = inspect.signature(Conversation.__init__).parameters
    assert set(chat_options()) <= set(accepted)


@real_only
def test_the_real_bench_memory_holds_the_invented_facts():
    memory = chat_options({"GLOXI_BENCH_MEMORY": "few"})["memory"]
    assert memory is not None and len(memory.facts()) > 0
