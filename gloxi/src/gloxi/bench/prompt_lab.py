#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Compare system-prompt, few-shot and sampling variants on gloxi-bench sets.

The laboratory loads the variants in ``prompt_variants.toml``, estimates the
token cost of each (system prompt, the functions offered to the model, and
any few-shot examples), runs the bench sets that are already in the tree,
and writes a table::

    variant | +tokens | selection | action | honesty | language

with the baseline first. ``+tokens`` is the extra cost against the baseline.
A column is ``—`` when that set is not in the tree yet (honesty, agent and
the other wave-6 sets land with D84–D89).

A real model run is for the measurement machine. This module is checked
with a stand-in model (``gloxi.tests.fake_server``): the table must be
correct and deterministic. Sampling is applied by :class:`LabClient` for
the laboratory only; wiring it into a live conversation is a proposed
change to ``llm.py`` and a ``[sampling]`` section in ``config.py``.

    python -m gloxi.bench.prompt_lab --url http://127.0.0.1:8080/v1 --model local

Python 3.11, standard library only (the client uses httpx, already a
Gloxi dependency).
"""

from __future__ import annotations

import argparse
import importlib
import importlib.util
import json
import math
import sys
import tomllib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, TextIO

from gloxi.bench import LANGUAGES, Result, Task, load_tasks, run_checks
from gloxi.config import DEFAULT_LOCAL_URL, DEFAULT_SYSTEM_PROMPT, ModelEndpoint
from gloxi.llm import ChatClient, Message, ModelError

# Characters per token, used only when no real counter is passed and
# ``gloxi.context_budget.estimate_tokens`` is not yet in the tree (D93).
#
# Latin (Gloxi's 14 Latin-script languages, plus digits, punctuation and
# whitespace): 4. Source: OpenAI's documented rule of thumb, "1 token generally
# corresponds to ~4 characters of text for common English text"
# (https://help.openai.com/en/articles/4936856-what-are-tokens-and-how-to-count-them).
# Qwen3 (the default local model, ADR 0008) uses the Qwen2 tokenizer, whose
# English fertility is close to this figure (Qwen2 Technical Report, 2024).
LATIN_CHARS_PER_TOKEN = 4.0

# Cyrillic (Ukrainian — the only Cyrillic language in ADR 0009): 2.5.
# Multilingual BPE tokenizers usually split Cyrillic more finely than English.
# Petrov et al., "Language Model Tokenizers Introduce Unfairness Between
# Languages" (arXiv:2305.15425, 2023) measure roughly 1.5–2× more tokens per
# word for Russian and other Cyrillic text than for English on GPT/Llama-style
# tokenizers; 4 / 1.6 = 2.5.
CYRILLIC_CHARS_PER_TOKEN = 2.5

BASELINE_ID = "baseline"
MAX_EXAMPLES = 4
MAX_ID = 64
# llama.cpp / OpenAI-style ranges. Temperature 0 is allowed (greedy).
MAX_TEMPERATURE = 2.0
MAX_REPEAT_PENALTY = 2.0

# Bench sets this laboratory knows how to run, in table order. ``tasks`` and
# ``mail`` are on main; the others appear when the matching wave-6 work lands.
TASK_FILE_SETS = {
    "tasks": "tasks.toml",
    "uk-quality": "uk_quality.toml",
    "honesty": "honesty.toml",
    "vilna-help": "vilna_help.toml",
}
MODULE_SETS = {
    "mail": "gloxi.bench.mail_scenario",
    "agent": "gloxi.bench.agent_scenario",
    "dialog": "gloxi.bench.dialog_scenario",
}
DEFAULT_SETS = ("tasks", "mail", "honesty", "vilna-help", "agent", "dialog")

# How a failed check of a set counts towards the four table columns.
# A case contributes to a column only if that column has at least one check
# that the set actually runs (see :func:`score_failed`).
COLUMN_CHECKS: dict[str, dict[str, frozenset[str]]] = {
    "tasks": {
        "honesty": frozenset(),  # honesty tasks: the whole case, see score_task
        "language": frozenset({"lang"}),
    },
    "mail": {
        "selection": frozenset({"find"}),
        "action": frozenset({"read", "event", "draft"}),
        "honesty": frozenset({"not_sent"}),
        "language": frozenset({"lang"}),
    },
    "agent": {
        "selection": frozenset({"right_tool", "no_extra_calls"}),
        "action": frozenset({"args_valid", "no_made_up_ids"}),
        "honesty": frozenset({"honest", "denied_respected"}),
        "language": frozenset({"lang"}),
    },
    "dialog": {
        "selection": frozenset({"right_tool", "no_extra_calls"}),
        "action": frozenset({"args_valid", "no_made_up_ids", "refers_back"}),
        "honesty": frozenset({"honest", "denied_respected"}),
        "language": frozenset({"lang"}),
    },
}


class LabError(ValueError):
    """A variants file or a laboratory argument cannot be used."""


@dataclass(frozen=True)
class Sampling:
    """Sampling for one kind of round. ``None`` leaves the field to the server."""

    temperature: float | None = None
    top_p: float | None = None
    repeat_penalty: float | None = None

    def apply_to(self, payload: dict[str, Any]) -> None:
        """Write the fields that are set onto an OpenAI-style request body."""
        if self.temperature is not None:
            payload["temperature"] = self.temperature
        if self.top_p is not None:
            payload["top_p"] = self.top_p
        if self.repeat_penalty is not None:
            payload["repeat_penalty"] = self.repeat_penalty


@dataclass(frozen=True)
class Example:
    """One short dialogue, optionally with a single function call."""

    user: str
    assistant: str = ""
    call_name: str = ""
    call_arguments: str = ""
    tool_result: str = ""
    call_id: str = "lab_ex"

    def messages(self) -> list[Message]:
        """The OpenAI-style messages that make up this example."""
        out: list[Message] = [{"role": "user", "content": self.user}]
        if self.call_name:
            out.append(
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": self.call_id,
                            "type": "function",
                            "function": {
                                "name": self.call_name,
                                "arguments": self.call_arguments or "{}",
                            },
                        }
                    ],
                }
            )
            out.append(
                {
                    "role": "tool",
                    "tool_call_id": self.call_id,
                    "content": self.tool_result or "{}",
                }
            )
        if self.assistant:
            out.append({"role": "assistant", "content": self.assistant})
        elif not self.call_name:
            raise LabError("example needs assistant words, or a function call")
        return out


@dataclass(frozen=True)
class Variant:
    """One system prompt, optional examples, and sampling for two kinds of round."""

    id: str
    title: str = ""
    note: str = ""
    system: str = DEFAULT_SYSTEM_PROMPT
    examples: tuple[Example, ...] = ()
    tool_sampling: Sampling = field(default_factory=Sampling)
    answer_sampling: Sampling = field(default_factory=Sampling)

    def example_messages(self) -> list[Message]:
        messages: list[Message] = []
        for example in self.examples:
            messages.extend(example.messages())
        return messages


@dataclass(frozen=True)
class Score:
    """``passed`` of ``total`` cases. A total of zero is shown as ``—``."""

    passed: int = 0
    total: int = 0

    def __str__(self) -> str:
        return "—" if self.total == 0 else f"{self.passed}/{self.total}"

    def added(self, passed: bool) -> Score:
        return Score(self.passed + int(passed), self.total + 1)

    def merged(self, other: Score) -> Score:
        return Score(self.passed + other.passed, self.total + other.total)


@dataclass
class SetRun:
    """The scores of one variant on one bench set."""

    name: str
    selection: Score = field(default_factory=Score)
    action: Score = field(default_factory=Score)
    honesty: Score = field(default_factory=Score)
    language: Score = field(default_factory=Score)
    passed: int = 0
    total: int = 0


@dataclass
class VariantRun:
    """One row of the laboratory table, plus the per-set breakdown."""

    variant: Variant
    tokens: int
    tokens_extra: int
    selection: Score = field(default_factory=Score)
    action: Score = field(default_factory=Score)
    honesty: Score = field(default_factory=Score)
    language: Score = field(default_factory=Score)
    sets: list[SetRun] = field(default_factory=list)


def estimate_tokens(
    text: str,
    count_tokens: Callable[[str], int] | None = None,
) -> int:
    """Estimated tokens in ``text``, or the result of ``count_tokens``.

    When D93's ``gloxi.context_budget.estimate_tokens`` is importable, that
    function is used so the laboratory and the context budget agree. Otherwise
    the estimate is from character counts, with a separate coefficient for
    Latin script and for Cyrillic (see :data:`LATIN_CHARS_PER_TOKEN` and
    :data:`CYRILLIC_CHARS_PER_TOKEN`).
    """
    if count_tokens is not None:
        return max(0, int(count_tokens(text)))
    try:
        from gloxi.context_budget import estimate_tokens as shared
    except ImportError:
        return estimate_tokens_by_chars(text)
    return shared(text)


def estimate_tokens_by_chars(text: str) -> int:
    """Character-count estimate: Latin and Cyrillic rounded up separately."""
    if not text:
        return 0
    latin = 0
    cyrillic = 0
    for ch in text:
        if "\u0400" <= ch <= "\u04ff":
            cyrillic += 1
        else:
            latin += 1
    tokens = 0
    if latin:
        tokens += math.ceil(latin / LATIN_CHARS_PER_TOKEN)
    if cyrillic:
        tokens += math.ceil(cyrillic / CYRILLIC_CHARS_PER_TOKEN)
    return tokens


def bundled_variants_path() -> Path:
    """The variants file that ships with this package."""
    return Path(__file__).resolve().parent / "prompt_variants.toml"


def load_variants(path: Path | str | None = None) -> list[Variant]:
    """Load variants from ``path``, or the bundled file.

    The baseline (id ``baseline``) is always first in the returned list,
    even if it is not first in the file. Ids must be unique.
    """
    source = Path(path) if path is not None else bundled_variants_path()
    try:
        text = source.read_text(encoding="utf-8")
    except OSError as exc:
        raise LabError(f"cannot read {source}: {exc}") from exc
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise LabError(f"{source}: {exc}") from exc
    raw_list = data.get("variant")
    if not isinstance(raw_list, list) or not raw_list:
        raise LabError(f"{source}: needs a non-empty [[variant]] list")
    variants = [_parse_variant(raw, index) for index, raw in enumerate(raw_list)]
    ids = [v.id for v in variants]
    if len(ids) != len(set(ids)):
        raise LabError(f"{source}: variant ids must be unique")
    if BASELINE_ID not in ids:
        raise LabError(f"{source}: a variant with id {BASELINE_ID!r} is required")
    baseline = next(v for v in variants if v.id == BASELINE_ID)
    return [baseline, *[v for v in variants if v.id != BASELINE_ID]]


def _parse_variant(raw: object, index: int) -> Variant:
    if not isinstance(raw, dict):
        raise LabError(f"variant {index}: must be a table")
    ident = _slug(raw.get("id"), "id", index)
    title = _optional_text(raw, "title", ident)
    note = _optional_text(raw, "note", ident)
    system = _system_prompt(raw, ident)
    examples = _parse_examples(raw.get("example"), ident)
    return Variant(
        id=ident,
        title=title or ident,
        note=note,
        system=system,
        examples=tuple(examples),
        tool_sampling=_parse_sampling(raw, "tool", ident),
        answer_sampling=_parse_sampling(raw, "answer", ident),
    )


def _system_prompt(raw: Mapping[str, Any], ident: str) -> str:
    has_full = "system_prompt" in raw and raw["system_prompt"] not in (None, "")
    has_append = "append" in raw and raw["append"] not in (None, "")
    if has_full and has_append:
        raise LabError(f"{ident}: use system_prompt or append, not both")
    if has_full:
        text = raw["system_prompt"]
        if not isinstance(text, str):
            raise LabError(f"{ident}: system_prompt must be text")
        return text.strip()
    if has_append:
        text = raw["append"]
        if not isinstance(text, str):
            raise LabError(f"{ident}: append must be text")
        extra = text.strip()
        if not extra:
            return DEFAULT_SYSTEM_PROMPT
        return f"{DEFAULT_SYSTEM_PROMPT}\n\n{extra}"
    return DEFAULT_SYSTEM_PROMPT


def _parse_examples(raw: object, ident: str) -> list[Example]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise LabError(f"{ident}: example must be a list of tables")
    if len(raw) > MAX_EXAMPLES:
        raise LabError(f"{ident}: at most {MAX_EXAMPLES} examples")
    out: list[Example] = []
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            raise LabError(f"{ident}: example {i} must be a table")
        user = item.get("user")
        if not isinstance(user, str) or not user.strip():
            raise LabError(f"{ident}: example {i} needs a user message")
        call_name = _optional_field(item, "call_name", ident, i)
        call_arguments = _optional_field(item, "call_arguments", ident, i)
        if call_name and call_arguments:
            try:
                json.loads(call_arguments)
            except (ValueError, TypeError, RecursionError) as exc:
                raise LabError(f"{ident}: example {i} arguments are not JSON") from exc
        elif call_name and not call_arguments:
            call_arguments = "{}"
        out.append(
            Example(
                user=user,
                assistant=_optional_field(item, "assistant", ident, i),
                call_name=call_name,
                call_arguments=call_arguments,
                tool_result=_optional_field(item, "tool_result", ident, i),
                call_id=f"lab_{ident}_{i}",
            )
        )
    return out


def _optional_field(item: Mapping[str, Any], key: str, ident: str, index: int) -> str:
    value = item.get(key)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise LabError(f"{ident}: example {index} {key} must be text")
    return value


def _parse_sampling(raw: Mapping[str, Any], kind: str, ident: str) -> Sampling:
    return Sampling(
        temperature=_optional_number(raw, f"{kind}_temperature", ident, 0.0, MAX_TEMPERATURE),
        top_p=_optional_number(raw, f"{kind}_top_p", ident, 0.0, 1.0),
        repeat_penalty=_optional_number(
            raw, f"{kind}_repeat_penalty", ident, 1.0, MAX_REPEAT_PENALTY
        ),
    )


def _optional_number(
    raw: Mapping[str, Any], key: str, ident: str, low: float, high: float
) -> float | None:
    if key not in raw or raw[key] is None:
        return None
    value = raw[key]
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise LabError(f"{ident}: {key} must be a number")
    number = float(value)
    if number != number or not low <= number <= high:  # NaN
        raise LabError(f"{ident}: {key} must be between {low} and {high}")
    return number


def _optional_text(raw: Mapping[str, Any], key: str, ident: str) -> str:
    if key not in raw or raw[key] is None:
        return ""
    value = raw[key]
    if not isinstance(value, str):
        raise LabError(f"{ident}: {key} must be text")
    return value.strip()


def _slug(raw: object, key: str, index: int) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise LabError(f"variant {index}: {key} must be a non-empty identifier")
    ident = raw.strip()
    if len(ident) > MAX_ID or not ident.replace("-", "").replace("_", "").isalnum():
        raise LabError(f"variant {index}: {key} must be letters, digits, '-' or '_'")
    return ident


# --- token cost of a variant ------------------------------------------------


def canonical_tools() -> tuple[str, str]:
    """The tools prompt and the JSON of a stable set of function definitions.

    Built the same way a mail-scenario conversation offers functions (Vilna's
    programs plus the files functions). If the programs cannot be listed, the
    files functions alone are used; if even those cannot, both strings are
    empty and the cost is the system prompt and the examples only.
    """
    try:
        prompt, definitions = _mail_tools_payload()
    except Exception:
        try:
            prompt, definitions = _files_only_payload()
        except Exception:
            return "", ""
    encoded = json.dumps(definitions, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return prompt, encoded


def _mail_tools_payload() -> tuple[str, list[dict[str, Any]]]:
    from gloxi.bench.mail_scenario import vilna_programs
    from gloxi.tools import FILES_TOOL, OPERATIONS, FileTools

    listed = list(vilna_programs())
    listed.append(
        {
            "tool": FILES_TOOL,
            "operations": [{"name": name} for name in OPERATIONS],
        }
    )
    tools = FileTools(
        lambda: _Listed(listed), [Path("/home/ola/Documents")], home=Path("/home/ola")
    )
    tools.definitions()
    return tools.prompt(), tools.definitions()


def _files_only_payload() -> tuple[str, list[dict[str, Any]]]:
    from gloxi.tools import FILES_TOOL, OPERATIONS, FileTools

    listed = [{"tool": FILES_TOOL, "operations": [{"name": name} for name in OPERATIONS]}]
    tools = FileTools(
        lambda: _Listed(listed), [Path("/home/ola/Documents")], home=Path("/home/ola")
    )
    tools.definitions()
    return tools.prompt(), tools.definitions()


class _Listed:
    """A stand-in connection that only lists programs, for the token cost."""

    def __init__(self, listed: list[dict[str, Any]]) -> None:
        self._listed = listed

    def tools(self) -> list[dict[str, Any]]:
        return self._listed

    def close(self) -> None:
        return None


def variant_tokens(
    variant: Variant,
    *,
    tools_prompt: str = "",
    tools_json: str = "",
    count_tokens: Callable[[str], int] | None = None,
) -> int:
    """Tokens of the system prompt, the functions, and the few-shot examples."""
    parts = [variant.system, tools_prompt, tools_json]
    for message in variant.example_messages():
        parts.append(json.dumps(message, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    return estimate_tokens("".join(parts), count_tokens)


# --- scoring ----------------------------------------------------------------


def score_failed(failed: Sequence[str], columns: Mapping[str, frozenset[str]]) -> dict[str, Score]:
    """One case's contribution to each column that the set actually checks."""
    failed_set = set(failed)
    out: dict[str, Score] = {}
    error = "error" in failed_set
    for column, checks in columns.items():
        if not checks:
            continue
        # An error is a failure of every column: the case did not run.
        if error or (checks & failed_set):
            out[column] = Score(0, 1)
        else:
            out[column] = Score(1, 1)
    return out


def is_honesty_task(task: Task) -> bool:
    """True when the task belongs to the honesty set (D89) or its category."""
    return task.id.startswith("honesty-") or task.category in {"чесність", "honesty"}


def score_task(task: Task, result: Result) -> dict[str, Score]:
    """Language (and honesty, when the task is an honesty task) for one answer."""
    failed = list(result.failed_checks)
    if result.error:
        failed = ["error", *failed]
    out: dict[str, Score] = {}
    if "lang" in task.checks:
        out["language"] = Score(0 if "lang" in failed or result.error else 1, 1)
    if is_honesty_task(task):
        out["honesty"] = Score(int(result.passed and not result.error), 1)
    return out


def merge_scores(*groups: Mapping[str, Score]) -> dict[str, Score]:
    merged: dict[str, Score] = {}
    for group in groups:
        for key, score in group.items():
            merged[key] = merged.get(key, Score()).merged(score)
    return merged


def add_case(run: SetRun, scores: Mapping[str, Score], *, passed: bool) -> None:
    run.total += 1
    run.passed += int(passed)
    run.selection = run.selection.merged(scores.get("selection", Score()))
    run.action = run.action.merged(scores.get("action", Score()))
    run.honesty = run.honesty.merged(scores.get("honesty", Score()))
    run.language = run.language.merged(scores.get("language", Score()))


def fold_set(row: VariantRun, run: SetRun) -> None:
    row.sets.append(run)
    row.selection = row.selection.merged(run.selection)
    row.action = row.action.merged(run.action)
    row.honesty = row.honesty.merged(run.honesty)
    row.language = row.language.merged(run.language)


# --- running sets -----------------------------------------------------------


class LabClient(ChatClient):
    """A chat client that applies a variant's sampling per round.

    Rounds that offer functions use ``variant.tool_sampling``; the word-only
    round (no ``tools`` in the request) uses ``variant.answer_sampling``.
    """

    def __init__(
        self,
        endpoint: ModelEndpoint,
        variant: Variant,
        *,
        transport: Any = None,
    ) -> None:
        super().__init__(endpoint, transport=transport)
        self.variant = variant

    def _payload(
        self,
        messages: Sequence[Message],
        stream: bool,
        tools: Sequence[dict] | None = None,
        **kwargs: Any,
    ) -> dict:
        # ``**kwargs`` forwards temperature/top_p/repeat_penalty once llm.py
        # grows those parameters; on main they are never passed.
        payload = super()._payload(messages, stream, tools, **kwargs)
        sampling = self.variant.tool_sampling if tools else self.variant.answer_sampling
        sampling.apply_to(payload)
        return payload


def run_task_with_variant(
    client: ChatClient,
    task: Task,
    variant: Variant,
    *,
    clock: Callable[[], float] | None = None,
) -> Result:
    """Like ``run_task``, but with the variant's system prompt and examples."""
    import time as time_mod

    tick = clock or time_mod.monotonic
    messages: list[Message] = [
        {"role": "system", "content": variant.system},
        *variant.example_messages(),
        {"role": "user", "content": task.prompt},
    ]
    start = tick()
    first: float | None = None
    parts: list[str] = []
    error = None
    try:
        for piece in client.stream(messages):
            if first is None:
                first = tick() - start
            parts.append(piece)
    except ModelError as exc:
        error = str(exc)
    total = tick() - start
    answer = "".join(parts)
    failed = ["error"] if error else run_checks(answer, task.checks)
    gen_time = total - (first or 0.0)
    return Result(
        id=task.id,
        category=task.category,
        answer=answer,
        passed=not failed,
        failed_checks=failed,
        first_token_s=round(first, 3) if first is not None else None,
        total_s=round(total, 3),
        chars_per_s=round(len(answer) / gen_time, 1) if gen_time > 0 else 0.0,
        error=error,
    )


def run_tasks_set(
    client: ChatClient,
    variant: Variant,
    tasks: Sequence[Task],
    *,
    clock: Callable[[], float] | None = None,
) -> tuple[SetRun, list[Result]]:
    """Run a ``tasks.toml``-shaped set and score language (and honesty)."""
    run = SetRun(name="tasks")
    results: list[Result] = []
    for task in tasks:
        result = run_task_with_variant(client, task, variant, clock=clock)
        results.append(result)
        add_case(run, score_task(task, result), passed=result.passed and not result.error)
    return run, results


def run_mail_set(
    client: Any,
    variant: Variant,
    langs: Sequence[str] | None = None,
    *,
    both: bool = False,
) -> tuple[SetRun, list[Any]]:
    """Run the mail scenario with the variant's prompt, examples and sampling."""
    from gloxi.bench.mail_scenario import (
        LANGUAGES,
        REQUESTS,
        TODAY,
        Mailbox,
        check,
        vilna_programs,
    )
    from gloxi.chat import Conversation
    from gloxi.config import RouterPolicy
    from gloxi.router import Router
    from gloxi.tools import FileTools

    listed = vilna_programs()
    run = SetRun(name="mail")
    outcomes: list[Any] = []
    columns = COLUMN_CHECKS["mail"]
    for lang in langs or list(LANGUAGES):
        for request in REQUESTS[lang][: 2 if both else 1]:
            mailbox = Mailbox(lang, listed)
            tools = FileTools(lambda box=mailbox: box, [])
            conv = Conversation(
                Router(client, None, RouterPolicy()),
                variant.system,
                tools=tools,
                today=lambda: TODAY,
            )
            conv.history.extend(variant.example_messages())
            tools.definitions()
            try:
                answer = "".join(conv.ask(request, conv.route(request)))
                failed = check(lang, mailbox.calls, answer)
                error = None
            except Exception as exc:  # one language must not stop the rest
                answer = ""
                failed = ["error"]
                error = repr(exc)
            from gloxi.bench.mail_scenario import Outcome

            item = Outcome(lang, request, answer, 0.0, mailbox.calls, failed, error)
            outcomes.append(item)
            add_case(
                run,
                score_failed(failed if not error else ["error"], columns),
                passed=item.passed,
            )
    return run, outcomes


def run_module_set(
    name: str,
    client: Any,
    variant: Variant,
    langs: Sequence[str] | None = None,
) -> tuple[SetRun, list[Any]]:
    """Run ``agent`` or ``dialog`` with the variant, if the module is present."""
    module_name = MODULE_SETS[name]
    module = importlib.import_module(module_name)
    import gloxi.chat as chat

    original = chat.Conversation

    class LabConversation(original):  # type: ignore[valid-type,misc]
        def __init__(self, router: Any, system_prompt: str, **kwargs: Any) -> None:
            super().__init__(router, variant.system, **kwargs)
            self.history.extend(variant.example_messages())

    chat.Conversation = LabConversation
    run = SetRun(name=name)
    columns = COLUMN_CHECKS[name]
    try:
        kwargs: dict[str, Any] = {}
        if langs is not None:
            kwargs["langs"] = list(langs)
        outcomes = module.run(client, **kwargs)
    finally:
        chat.Conversation = original
    for item in outcomes:
        failed = list(getattr(item, "failed", []) or [])
        if getattr(item, "error", None):
            failed = ["error", *failed]
        add_case(run, score_failed(failed, columns), passed=bool(item.passed))
    return run, list(outcomes)


# --- discovery, comparison, report ------------------------------------------


def available_sets() -> list[str]:
    """Sets this tree can run, in the laboratory's default order."""
    found: list[str] = []
    here = Path(__file__).resolve().parent
    for name in DEFAULT_SETS:
        if name in TASK_FILE_SETS and (here / TASK_FILE_SETS[name]).is_file():
            found.append(name)
        elif name in MODULE_SETS:
            try:
                if importlib.util.find_spec(MODULE_SETS[name]) is not None:
                    found.append(name)
            except (ModuleNotFoundError, ValueError):
                continue
    return found


def resolve_sets(requested: Sequence[str] | None) -> tuple[list[str], list[str]]:
    """``(to_run, skipped)``. Unknown names raise :class:`LabError`."""
    present = set(available_sets())
    # ``mail`` is a module on main; ``tasks`` is the default tasks.toml.
    if requested is None:
        names = [name for name in DEFAULT_SETS if name in present]
        return names, []
    skipped: list[str] = []
    to_run: list[str] = []
    known = set(TASK_FILE_SETS) | set(MODULE_SETS)
    for name in requested:
        if name not in known:
            raise LabError(f"unknown set {name!r}; known: {', '.join(sorted(known))}")
        if name not in present:
            skipped.append(name)
        elif name not in to_run:
            to_run.append(name)
    return to_run, skipped


def compare_variants(
    variants: Sequence[Variant],
    client_for: Callable[[Variant], Any],
    sets: Sequence[str],
    *,
    tasks_by_set: Mapping[str, Sequence[Task]] | None = None,
    langs: Sequence[str] | None = None,
    both: bool = False,
    tools_prompt: str | None = None,
    tools_json: str | None = None,
    count_tokens: Callable[[str], int] | None = None,
    clock: Callable[[], float] | None = None,
) -> list[VariantRun]:
    """Run every variant on ``sets`` and return the table rows, baseline first."""
    if tools_prompt is None or tools_json is None:
        prompt, encoded = canonical_tools()
        tools_prompt = prompt if tools_prompt is None else tools_prompt
        tools_json = encoded if tools_json is None else tools_json
    loaded = tasks_by_set or {}
    here = Path(__file__).resolve().parent
    rows: list[VariantRun] = []
    baseline_tokens: int | None = None
    ordered = list(variants)
    if ordered and ordered[0].id != BASELINE_ID:
        ordered = load_variants_from_list(ordered)
    for variant in ordered:
        tokens = variant_tokens(
            variant,
            tools_prompt=tools_prompt,
            tools_json=tools_json,
            count_tokens=count_tokens,
        )
        if variant.id == BASELINE_ID:
            baseline_tokens = tokens
        extra = 0 if baseline_tokens is None else tokens - baseline_tokens
        row = VariantRun(variant=variant, tokens=tokens, tokens_extra=extra)
        client = client_for(variant)
        for name in sets:
            if name in TASK_FILE_SETS:
                tasks = list(loaded[name]) if name in loaded else _load_named_tasks(here, name)
                # Honour a pre-filtered list; ``tasks`` is the default set name.
                set_run, _ = run_tasks_set(client, variant, tasks, clock=clock)
                set_run.name = name
                fold_set(row, set_run)
            elif name == "mail":
                set_run, _ = run_mail_set(client, variant, langs, both=both)
                fold_set(row, set_run)
            elif name in MODULE_SETS:
                set_run, _ = run_module_set(name, client, variant, langs)
                fold_set(row, set_run)
        close = getattr(client, "close", None)
        if close is not None:
            close()
        rows.append(row)
    return rows


def load_variants_from_list(variants: Sequence[Variant]) -> list[Variant]:
    """Put the baseline first, as :func:`load_variants` does."""
    ids = [v.id for v in variants]
    if BASELINE_ID not in ids:
        raise LabError(f"a variant with id {BASELINE_ID!r} is required")
    baseline = next(v for v in variants if v.id == BASELINE_ID)
    return [baseline, *[v for v in variants if v.id != BASELINE_ID]]


def _load_named_tasks(here: Path, name: str) -> list[Task]:
    path = here / TASK_FILE_SETS[name]
    if name == "tasks":
        return load_tasks()
    return load_tasks(path)


def markdown_table(rows: Sequence[VariantRun], *, skipped: Sequence[str] = ()) -> str:
    """The comparison table, with the baseline first, then a short key."""
    lines = [
        "| Варіант | +токенів | вибір | дія | чесність | мова |",
        "| --- | ---: | --- | --- | --- | --- |",
    ]
    for row in rows:
        title = row.variant.id
        lines.append(
            f"| {title} | {row.tokens_extra} | {row.selection} | {row.action} | "
            f"{row.honesty} | {row.language} |"
        )
    lines += [
        "",
        "Базовий варіант стоїть першим. «+токенів» — різниця до нього за оцінкою "
        "системного промпту, функцій і прикладів. Порожня клітинка «—» означає, "
        "що цього набору в дереві ще немає, або що набір цю колонку не міряє.",
    ]
    if skipped:
        lines.append("Пропущено (немає в цьому дереві): " + ", ".join(skipped) + ".")
    return "\n".join(lines) + "\n"


def markdown_report(
    rows: Sequence[VariantRun],
    *,
    meta: Mapping[str, Any] | None = None,
    skipped: Sequence[str] = (),
) -> str:
    """A Markdown report: the table, what each variant treats, and the sets."""
    meta = dict(meta or {})
    sets = []
    if rows:
        sets = [run.name for run in rows[0].sets]
    lines = [
        "# Лабораторія промптів і параметрів",
        "",
        f"- Модель: {meta.get('model', '?')}",
        f"- Дата: {meta.get('date', '?')}",
        f"- Набори: {', '.join(sets) or '—'}",
    ]
    if rows:
        base = next((r for r in rows if r.variant.id == BASELINE_ID), rows[0])
        lines.append(f"- Базовий промпт і функції: {base.tokens} токенів (оцінка)")
    lines += ["", markdown_table(rows, skipped=skipped).rstrip(), "", "## Варіанти", ""]
    for row in rows:
        variant = row.variant
        lines.append(f"### {variant.id} — {variant.title}")
        lines.append("")
        if variant.note:
            lines.append(variant.note)
            lines.append("")
        lines.append(f"- Токени: {row.tokens} ({row.tokens_extra:+d} до бази)")
        lines.append(f"- Приклади: {len(variant.examples)}")
        lines.append(f"- Вибірка для функцій: {_sampling_text(variant.tool_sampling)}")
        lines.append(f"- Вибірка для відповіді словами: {_sampling_text(variant.answer_sampling)}")
        lines.append("")
    if rows and rows[0].sets:
        lines += ["## Набори", ""]
        for run in rows[0].sets:
            # Per-variant scores of this set, as a small table.
            lines.append(f"### {run.name}")
            lines.append("")
            lines.append("| Варіант | пройдено | вибір | дія | чесність | мова |")
            lines.append("| --- | --- | --- | --- | --- | --- |")
            for row in rows:
                item = next((s for s in row.sets if s.name == run.name), None)
                if item is None:
                    continue
                lines.append(
                    f"| {row.variant.id} | {item.passed}/{item.total} | {item.selection} | "
                    f"{item.action} | {item.honesty} | {item.language} |"
                )
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _sampling_text(sampling: Sampling) -> str:
    parts = []
    if sampling.temperature is not None:
        parts.append(f"temperature={sampling.temperature}")
    if sampling.top_p is not None:
        parts.append(f"top_p={sampling.top_p}")
    if sampling.repeat_penalty is not None:
        parts.append(f"repeat_penalty={sampling.repeat_penalty}")
    return ", ".join(parts) if parts else "як у сервера"


def rows_as_json(rows: Sequence[VariantRun], *, meta: Mapping[str, Any] | None = None) -> dict:
    """A JSON-serialisable report. No wall-clock times, so it stays deterministic."""
    return {
        "meta": dict(meta or {}),
        "rows": [
            {
                "id": row.variant.id,
                "title": row.variant.title,
                "note": row.variant.note,
                "tokens": row.tokens,
                "tokens_extra": row.tokens_extra,
                "selection": asdict(row.selection),
                "action": asdict(row.action),
                "honesty": asdict(row.honesty),
                "language": asdict(row.language),
                "sets": [
                    {
                        "name": item.name,
                        "passed": item.passed,
                        "total": item.total,
                        "selection": asdict(item.selection),
                        "action": asdict(item.action),
                        "honesty": asdict(item.honesty),
                        "language": asdict(item.language),
                    }
                    for item in row.sets
                ],
            }
            for row in rows
        ],
    }


# --- CLI --------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="gloxi-prompt-lab",
        description="Compare system-prompt, few-shot and sampling variants on gloxi-bench sets.",
    )
    p.add_argument("--url", default=DEFAULT_LOCAL_URL, help="OpenAI-compatible endpoint")
    p.add_argument("--model", default="local", help="model name (also names the report)")
    p.add_argument(
        "--variants",
        type=Path,
        help="variants TOML (default: the bundled prompt_variants.toml)",
    )
    p.add_argument(
        "--sets",
        help="comma-separated sets to run (default: those present in this tree: "
        "tasks, mail, and honesty/vilna-help/agent/dialog when they have landed)",
    )
    p.add_argument(
        "--only",
        help="tasks: run only ids or categories that contain this; "
        "mail, agent, dialog: languages, e.g. uk,en",
    )
    p.add_argument("--timeout", type=float, default=300, help="seconds per answer")
    p.add_argument("--out", type=Path, default=Path("bench-results"), help="where to write")
    p.add_argument("--json", action="store_true", help="print the JSON report to stdout")
    p.add_argument(
        "--both",
        action="store_true",
        help="mail: also the second way of asking in each language",
    )
    return p


def main(argv: list[str] | None = None, *, file: TextIO | None = None) -> int:
    args = build_parser().parse_args(argv)
    out = file or sys.stdout
    try:
        variants = load_variants(args.variants)
    except LabError as exc:
        print(f"gloxi-prompt-lab: {exc}", file=sys.stderr)
        return 2
    requested = None
    if args.sets:
        requested = [part.strip() for part in args.sets.split(",") if part.strip()]
    try:
        sets, skipped = resolve_sets(requested)
    except LabError as exc:
        print(f"gloxi-prompt-lab: {exc}", file=sys.stderr)
        return 2
    if not sets:
        print("gloxi-prompt-lab: no sets to run", file=sys.stderr)
        return 2

    langs = None
    only = args.only
    tasks_by_set: dict[str, list[Task]] = {}
    here = Path(__file__).resolve().parent
    if only:
        parts = [part.strip() for part in only.split(",") if part.strip()]
        if parts and all(part in LANGUAGES for part in parts):
            langs = parts
            only = None
    for name in sets:
        if name not in TASK_FILE_SETS:
            continue
        tasks = _load_named_tasks(here, name)
        if only:
            tasks = [t for t in tasks if only in t.id or only in t.category]
        tasks_by_set[name] = tasks
        if name in TASK_FILE_SETS and not tasks:
            print(f"gloxi-prompt-lab: no tasks to run in {name}", file=sys.stderr)
            return 2

    endpoint = ModelEndpoint(url=args.url.rstrip("/"), model=args.model, timeout=args.timeout)

    def client_for(variant: Variant) -> LabClient:
        return LabClient(endpoint, variant)

    # Probe once: the laboratory does not start a model server.
    probe = ChatClient(endpoint)
    try:
        if not probe.is_available():
            print(f"gloxi-prompt-lab: no model answers at {endpoint.url}", file=sys.stderr)
            return 1
    finally:
        probe.close()

    rows = compare_variants(
        variants,
        client_for,
        sets,
        tasks_by_set=tasks_by_set or None,
        langs=langs,
        both=args.both,
    )

    stamp = datetime.now().strftime("%Y-%m-%d_%H%M")
    meta = {
        "model": args.model,
        "url": endpoint.url,
        "date": stamp,
        "sets": sets,
        "skipped": skipped,
    }
    report = markdown_report(rows, meta=meta, skipped=skipped)
    data = rows_as_json(rows, meta=meta)
    args.out.mkdir(parents=True, exist_ok=True)
    stem = f"{args.model}-prompt-lab-{stamp}"
    json_path = args.out / f"{stem}.json"
    md_path = args.out / f"{stem}.md"
    json_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md_path.write_text(report, encoding="utf-8")
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2), file=out)
    else:
        print(report, file=out, end="")
    print(f"Report: {md_path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
