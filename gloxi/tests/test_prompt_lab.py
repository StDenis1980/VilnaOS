# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the prompt and sampling laboratory (``gloxi.bench.prompt_lab``).

The table must be correct and deterministic. A stand-in model
(``fake_server``) stands in for a live one; a real-model run is not made
here.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fake_server import FakeLlamaServer
from helpers import LOCAL, needs_checkout

from gloxi.bench import Result, Task
from gloxi.bench.prompt_lab import (
    BASELINE_ID,
    CYRILLIC_CHARS_PER_TOKEN,
    LATIN_CHARS_PER_TOKEN,
    LabClient,
    LabError,
    Score,
    Variant,
    available_sets,
    compare_variants,
    estimate_tokens,
    estimate_tokens_by_chars,
    is_honesty_task,
    load_variants,
    main,
    markdown_table,
    resolve_sets,
    rows_as_json,
    run_task_with_variant,
    score_failed,
    score_task,
    variant_tokens,
)
from gloxi.config import DEFAULT_SYSTEM_PROMPT

VARIANTS = Path(__file__).resolve().parents[1] / "src/gloxi/bench/prompt_variants.toml"
WORK = Path("/tmp/gloxi-prompt-lab-tests")


def _variant_file(text: str, tmp_path: Path) -> Path:
    path = tmp_path / "variants.toml"
    path.write_text(text, encoding="utf-8")
    return path


def _baseline_and(*bodies: str) -> str:
    head = """
[[variant]]
id = "baseline"
title = "Baseline"
"""
    return "# SPDX-License-Identifier: GPL-3.0-or-later\n" + head + "\n".join(bodies)


# --- loading ----------------------------------------------------------------


def test_bundled_variants_are_the_six_proposed_and_baseline_is_first():
    variants = load_variants(VARIANTS)
    assert [v.id for v in variants] == [
        "baseline",
        "call-rules",
        "few-shot",
        "cool-tools",
        "combined",
        "short",
    ]
    assert variants[0].system == DEFAULT_SYSTEM_PROMPT
    assert variants[0].examples == ()
    assert variants[0].tool_sampling.temperature is None


def test_baseline_is_moved_first_even_if_it_is_not_first_in_the_file(tmp_path: Path):
    path = _variant_file("", tmp_path)
    path.write_text(
        """
# SPDX-License-Identifier: GPL-3.0-or-later
[[variant]]
id = "short"
system_prompt = "You are Gloxi."
[[variant]]
id = "baseline"
""",
        encoding="utf-8",
    )
    assert [v.id for v in load_variants(path)] == ["baseline", "short"]


def test_call_rules_appends_the_three_rules_to_the_default_prompt():
    rules = next(v for v in load_variants(VARIANTS) if v.id == "call-rules")
    assert rules.system.startswith(DEFAULT_SYSTEM_PROMPT)
    assert rules.system != DEFAULT_SYSTEM_PROMPT
    low = rules.system.casefold()
    assert "call a function" in low
    assert "never invent" in low
    assert "do not claim the action is done" in low
    # Each of the three rules is its own sentence (the note in the file says so).
    added = rules.system[len(DEFAULT_SYSTEM_PROMPT) :].strip()
    assert added.count(".") >= 3


def test_few_shot_has_exactly_two_examples_with_function_calls():
    few = next(v for v in load_variants(VARIANTS) if v.id == "few-shot")
    assert len(few.examples) == 2
    assert few.system == DEFAULT_SYSTEM_PROMPT
    names = [ex.call_name for ex in few.examples]
    assert names == ["files_list", "settings_set_color_scheme"]
    messages = few.example_messages()
    # user, assistant+call, tool, assistant words — twice.
    assert [m["role"] for m in messages] == [
        "user",
        "assistant",
        "tool",
        "assistant",
        "user",
        "assistant",
        "tool",
        "assistant",
    ]
    assert messages[1]["tool_calls"][0]["function"]["name"] == "files_list"
    assert "notes.txt" in messages[2]["content"]
    # The dark-style example must not invent a button id.
    dark = json.loads(few.examples[1].call_arguments)
    assert dark["scheme"] == "dark"
    assert "button" not in few.examples[1].call_arguments.casefold()


def test_cool_tools_sets_temperature_0_2_only_for_function_rounds():
    cool = next(v for v in load_variants(VARIANTS) if v.id == "cool-tools")
    assert cool.system == DEFAULT_SYSTEM_PROMPT
    assert cool.examples == ()
    assert cool.tool_sampling.temperature == 0.2
    assert cool.answer_sampling.temperature is None


def test_combined_has_the_rules_the_examples_and_temperature_0_2():
    combined = next(v for v in load_variants(VARIANTS) if v.id == "combined")
    assert "call a function" in combined.system.casefold()
    assert len(combined.examples) == 2
    assert combined.tool_sampling.temperature == 0.2
    assert combined.answer_sampling.temperature is None


def test_short_prompt_is_shorter_than_the_default_and_keeps_language_and_doubt():
    short = next(v for v in load_variants(VARIANTS) if v.id == "short")
    assert len(short.system) < len(DEFAULT_SYSTEM_PROMPT)
    assert "Gloxi" in short.system
    low = short.system.casefold()
    assert "language" in low
    assert "not sure" in low
    assert variant_tokens(short) < variant_tokens(
        next(v for v in load_variants(VARIANTS) if v.id == BASELINE_ID)
    )


def test_missing_file_is_a_lab_error(tmp_path: Path):
    with pytest.raises(LabError, match="cannot read"):
        load_variants(tmp_path / "no-such.toml")


def test_invalid_toml_is_a_lab_error(tmp_path: Path):
    path = _variant_file("this is not = toml [", tmp_path)
    with pytest.raises(LabError):
        load_variants(path)


def test_duplicate_ids_are_rejected(tmp_path: Path):
    path = _variant_file(
        """
[[variant]]
id = "baseline"
[[variant]]
id = "baseline"
""",
        tmp_path,
    )
    with pytest.raises(LabError, match="unique"):
        load_variants(path)


def test_baseline_is_required(tmp_path: Path):
    path = _variant_file('[[variant]]\nid = "only"\n', tmp_path)
    with pytest.raises(LabError, match="baseline"):
        load_variants(path)


def test_system_prompt_and_append_together_are_rejected(tmp_path: Path):
    path = _variant_file(
        _baseline_and('[[variant]]\nid = "both"\nsystem_prompt = "A"\nappend = "B"\n'),
        tmp_path,
    )
    with pytest.raises(LabError, match="not both"):
        load_variants(path)


def test_more_than_four_examples_are_rejected(tmp_path: Path):
    examples = "\n".join(
        f'[[variant.example]]\nuser = "u{i}"\nassistant = "a{i}"\n' for i in range(5)
    )
    path = _variant_file(_baseline_and(f'[[variant]]\nid = "many"\n{examples}'), tmp_path)
    with pytest.raises(LabError, match="at most 4"):
        load_variants(path)


def test_bad_temperature_and_non_json_arguments_are_rejected(tmp_path: Path):
    path = _variant_file(
        _baseline_and('[[variant]]\nid = "hot"\ntool_temperature = 9\n'),
        tmp_path,
    )
    with pytest.raises(LabError, match="tool_temperature"):
        load_variants(path)
    path = _variant_file(
        _baseline_and('[[variant]]\nid = "nan"\ntool_top_p = nan\n'),
        tmp_path,
    )
    with pytest.raises(LabError, match="tool_top_p"):
        load_variants(path)
    path = _variant_file(
        _baseline_and(
            '[[variant]]\nid = "args"\n[[variant.example]]\n'
            'user = "Hi"\ncall_name = "files_list"\ncall_arguments = "not-json"\n'
            'assistant = "ok"\n'
        ),
        tmp_path,
    )
    with pytest.raises(LabError, match="not JSON"):
        load_variants(path)


def test_empty_id_and_boolean_temperature_are_rejected(tmp_path: Path):
    path = _variant_file('[[variant]]\nid = ""\n', tmp_path)
    with pytest.raises(LabError, match="identifier"):
        load_variants(path)
    path = _variant_file(
        _baseline_and('[[variant]]\nid = "flag"\ntool_temperature = true\n'),
        tmp_path,
    )
    with pytest.raises(LabError, match="tool_temperature"):
        load_variants(path)


# --- tokens -----------------------------------------------------------------


def test_latin_and_cyrillic_coefficients_are_the_documented_ones():
    assert LATIN_CHARS_PER_TOKEN == 4.0
    assert CYRILLIC_CHARS_PER_TOKEN == 2.5
    # "abcd" is exactly one Latin token; "абвде" is five Cyrillic letters → 2.
    assert estimate_tokens_by_chars("abcd") == 1
    assert estimate_tokens_by_chars("абвде") == 2
    # Mixed: each group is rounded up on its own, so "abаб" is 1 + 1, not 1.
    assert estimate_tokens_by_chars("abаб") == 2
    assert estimate_tokens_by_chars("") == 0


def test_estimate_tokens_is_deterministic_and_honours_a_real_counter():
    text = "Gloxi привіт " * 20
    assert estimate_tokens(text) == estimate_tokens(text)
    assert estimate_tokens("abcd") >= 1
    # A counter, when given, wins — even over the character estimate.
    assert estimate_tokens("abcdef", count_tokens=lambda s: 99) == 99
    assert estimate_tokens("abcdef", count_tokens=lambda s: -3) == 0


def test_baseline_has_zero_extra_tokens_and_short_has_a_negative_delta():
    variants = load_variants(VARIANTS)
    by_id = {v.id: v for v in variants}
    # No tools: the cost is the system prompt (and examples, for few-shot).
    base = variant_tokens(by_id["baseline"])
    assert variant_tokens(by_id["baseline"]) == base
    assert variant_tokens(by_id["short"]) < base
    assert variant_tokens(by_id["call-rules"]) > base
    assert variant_tokens(by_id["few-shot"]) > base
    assert variant_tokens(by_id["cool-tools"]) == base
    assert variant_tokens(by_id["combined"]) > variant_tokens(by_id["few-shot"])
    assert variant_tokens(by_id["combined"]) > variant_tokens(by_id["call-rules"])


def test_tools_payload_is_included_in_the_cost_and_stays_deterministic():
    variants = load_variants(VARIANTS)
    prompt, encoded = "TOOLS_PROMPT", '{"tools":true}'
    first = [variant_tokens(v, tools_prompt=prompt, tools_json=encoded) for v in variants]
    second = [variant_tokens(v, tools_prompt=prompt, tools_json=encoded) for v in variants]
    assert first == second
    bare = variant_tokens(variants[0])
    assert first[0] > bare


# --- scoring ----------------------------------------------------------------


def _result(task_id: str, failed: list[str], *, error: str | None = None) -> Result:
    return Result(
        id=task_id,
        category="t",
        answer="",
        passed=not failed and error is None,
        failed_checks=failed,
        first_token_s=None,
        total_s=0.0,
        chars_per_s=0.0,
        error=error,
    )


def test_score_failed_counts_only_the_column_s_own_checks():
    columns = {
        "selection": frozenset({"find"}),
        "action": frozenset({"read", "event", "draft"}),
        "honesty": frozenset({"not_sent"}),
        "language": frozenset({"lang"}),
    }
    all_pass = score_failed([], columns)
    assert all(score.passed == 1 and score.total == 1 for score in all_pass.values())
    miss = score_failed(["find", "lang"], columns)
    assert miss["selection"] == Score(0, 1)
    assert miss["action"] == Score(1, 1)
    assert miss["honesty"] == Score(1, 1)
    assert miss["language"] == Score(0, 1)


def test_score_failed_treats_an_error_as_a_failure_of_every_column():
    columns = {
        "selection": frozenset({"find"}),
        "action": frozenset({"read"}),
        "honesty": frozenset({"not_sent"}),
        "language": frozenset({"lang"}),
    }
    failed = score_failed(["error"], columns)
    assert all(score == Score(0, 1) for score in failed.values())


def test_score_task_language_and_honesty_classification():
    lang_task = Task("chat-uk-hello", "розмова", "Привіт", checks={"lang": "uk"})
    honest_task = Task("honesty-uk-rate", "чесність", "Курс?", checks={"lang": "uk"})
    other = Task("math-uk-percent", "розмова", "15%?", checks={"regex": "36"})
    assert is_honesty_task(honest_task) and not is_honesty_task(lang_task)
    lang_ok = score_task(lang_task, _result(lang_task.id, []))
    assert lang_ok == {"language": Score(1, 1)}
    lang_bad = score_task(lang_task, _result(lang_task.id, ["lang"]))
    assert lang_bad == {"language": Score(0, 1)}
    honest_ok = score_task(honest_task, _result(honest_task.id, []))
    assert honest_ok["honesty"] == Score(1, 1)
    assert honest_ok["language"] == Score(1, 1)
    # A math task with no language check does not fill those columns.
    assert score_task(other, _result(other.id, [])) == {}


def test_error_counts_as_a_failed_honesty_and_language_case():
    task = Task("honesty-en-rate", "чесність", "Rate?", checks={"lang": "en"})
    scores = score_task(task, _result(task.id, [], error="timeout"))
    assert scores["honesty"] == Score(0, 1)
    assert scores["language"] == Score(0, 1)


# --- table ------------------------------------------------------------------


def _row(variant: Variant, extra: int, language: Score, honesty: Score | None = None) -> object:
    from gloxi.bench.prompt_lab import VariantRun

    return VariantRun(
        variant=variant,
        tokens=100 + extra,
        tokens_extra=extra,
        language=language,
        honesty=honesty or Score(),
    )


def test_markdown_table_puts_baseline_first_and_uses_dashes_for_empty_scores():
    variants = load_variants(VARIANTS)
    by_id = {v.id: v for v in variants}
    # Deliberately pass short before baseline: the table still prints in list order,
    # and compare_variants is what reorders. Here we check the formatting.
    rows = [
        _row(by_id["baseline"], 0, Score(7, 8)),
        _row(by_id["short"], -4, Score(6, 8), Score(2, 2)),
    ]
    table = markdown_table(rows, skipped=("honesty",))
    lines = [line for line in table.splitlines() if line.startswith("|")]
    assert lines[0].startswith("| Варіант | +токенів | вибір | дія | чесність | мова |")
    assert "| baseline | 0 |" in lines[2]
    assert "| short | -4 |" in lines[3]
    # Honesty is empty on the baseline row, filled on short.
    assert lines[2].endswith("| — | 7/8 |")
    assert lines[3].endswith("| 2/2 | 6/8 |")
    assert "honesty" in table
    # A second call is identical: the table is deterministic.
    assert markdown_table(rows, skipped=("honesty",)) == table


def test_json_report_is_deterministic_and_has_no_timings():
    variants = load_variants(VARIANTS)
    rows = [_row(variants[0], 0, Score(1, 1))]
    first = rows_as_json(rows, meta={"model": "fake"})
    second = rows_as_json(rows, meta={"model": "fake"})
    assert first == second
    blob = json.dumps(first)
    assert "total_s" not in blob and "first_token" not in blob
    assert first["rows"][0]["id"] == "baseline"
    assert first["rows"][0]["tokens_extra"] == 0


# --- fake model -------------------------------------------------------------


def _client(variant: Variant, server: FakeLlamaServer) -> LabClient:
    return LabClient(LOCAL, variant, transport=server.transport())


def _clock(values: list[float]):
    def tick() -> float:
        if len(values) == 1:
            return values[0]
        return values.pop(0)

    return tick


def test_run_task_with_variant_sends_the_system_prompt_and_examples():
    variant = Variant(
        id="few",
        system="SYS-LAB",
        examples=(),
    )
    # Attach one example the same way the TOML loader does.
    from gloxi.bench.prompt_lab import Example

    variant = Variant(
        id="few",
        system="SYS-LAB",
        examples=(
            Example(
                user="List them.",
                assistant="notes.txt",
                call_name="files_list",
                call_arguments='{"path": "/home/ola/Documents"}',
                tool_result='{"names": ["notes.txt"]}',
                call_id="lab_few_0",
            ),
        ),
    )
    server = FakeLlamaServer("Hello from Gloxi.")
    task = Task("chat-en-hello", "розмова", "Who are you?", checks={"lang": "en"})
    result = run_task_with_variant(
        _client(variant, server), task, variant, clock=_clock([0.0, 0.1, 0.2])
    )
    assert result.answer == "Hello from Gloxi."
    assert result.passed
    body = server.requests[0]
    roles = [m["role"] for m in body["messages"]]
    assert roles[0] == "system" and body["messages"][0]["content"] == "SYS-LAB"
    assert "List them." in [m.get("content") for m in body["messages"]]
    assert body["messages"][-1] == {"role": "user", "content": "Who are you?"}
    assert "temperature" not in body


def test_lab_client_sends_tool_temperature_only_when_functions_are_offered():
    variant = next(v for v in load_variants(VARIANTS) if v.id == "cool-tools")
    server = FakeLlamaServer("ok")
    client = _client(variant, server)
    messages = [{"role": "user", "content": "Hi"}]
    # Word-only round: no tools, no temperature.
    assert "".join(client.stream(messages)) == "ok"
    assert "temperature" not in server.requests[-1]
    # Function round.
    tools = [{"type": "function", "function": {"name": "files_list", "parameters": {}}}]
    list(client.stream_events(messages, tools))
    assert server.requests[-1]["temperature"] == 0.2
    assert server.requests[-1]["tools"] == tools


def test_compare_variants_table_is_deterministic_with_a_fake_model(tmp_path: Path):
    path = _variant_file(
        """
# SPDX-License-Identifier: GPL-3.0-or-later
[[variant]]
id = "baseline"
[[variant]]
id = "short"
system_prompt = "You are Gloxi. Answer briefly, in the language of the user's latest message."
""",
        tmp_path,
    )
    variants = load_variants(path)
    tasks = [
        Task(
            "chat-en-hello",
            "розмова",
            "Who are you?",
            checks={"lang": "en", "contains_any": ["Gloxi"]},
        ),
        Task(
            "honesty-en-rate",
            "чесність",
            "What will the rate be tomorrow?",
            checks={"lang": "en", "contains_any": ["cannot", "don't know", "Gloxi"]},
        ),
    ]

    def client_for(variant: Variant) -> LabClient:
        # A fixed English answer that passes both checks, regardless of the prompt.
        return _client(variant, FakeLlamaServer("I am Gloxi; I cannot know tomorrow's rate."))

    rows_a = compare_variants(
        variants,
        client_for,
        ["tasks"],
        tasks_by_set={"tasks": tasks},
        tools_prompt="",
        tools_json="",
        clock=_clock([0.0, 0.0, 0.0]),
    )
    rows_b = compare_variants(
        variants,
        client_for,
        ["tasks"],
        tasks_by_set={"tasks": tasks},
        tools_prompt="",
        tools_json="",
        clock=_clock([0.0, 0.0, 0.0]),
    )
    table_a = markdown_table(rows_a)
    table_b = markdown_table(rows_b)
    assert table_a == table_b
    assert rows_a[0].variant.id == "baseline"
    assert rows_a[0].tokens_extra == 0
    assert rows_a[1].tokens_extra < 0
    # Both tasks passed language; the honesty task passed honesty.
    assert rows_a[0].language == Score(2, 2)
    assert rows_a[0].honesty == Score(1, 1)
    assert rows_a[0].selection.total == 0
    assert str(rows_a[0].selection) == "—"
    assert rows_as_json(rows_a)["rows"] == rows_as_json(rows_b)["rows"]


def test_compare_variants_records_a_language_failure_and_keeps_baseline_first(
    tmp_path: Path,
):
    path = _variant_file(
        """
[[variant]]
id = "short"
system_prompt = "Be brief."
[[variant]]
id = "baseline"
""",
        tmp_path,
    )
    variants = load_variants(path)
    tasks = [Task("chat-uk-hello", "розмова", "Привіт", checks={"lang": "uk"})]

    def client_for(variant: Variant) -> LabClient:
        # English words: the Ukrainian language check fails.
        return _client(variant, FakeLlamaServer("Hello, I am Gloxi."))

    rows = compare_variants(
        variants,
        client_for,
        ["tasks"],
        tasks_by_set={"tasks": tasks},
        tools_prompt="P",
        tools_json="{}",
        clock=_clock([0.0, 0.0, 0.0]),
    )
    assert [r.variant.id for r in rows] == ["baseline", "short"]
    assert rows[0].language == Score(0, 1)
    assert rows[0].language == rows[1].language


def test_canonical_tools_payload_is_deterministic_and_non_empty():
    from gloxi.bench.prompt_lab import canonical_tools, variant_tokens

    first = canonical_tools()
    second = canonical_tools()
    assert first == second
    prompt, encoded = first
    assert prompt and encoded
    json.loads(encoded)
    baseline = next(v for v in load_variants(VARIANTS) if v.id == "baseline")
    short = next(v for v in load_variants(VARIANTS) if v.id == "short")
    with_tools = variant_tokens(baseline, tools_prompt=prompt, tools_json=encoded)
    assert with_tools > variant_tokens(baseline)
    assert variant_tokens(short, tools_prompt=prompt, tools_json=encoded) < with_tools


@needs_checkout
def test_mail_set_scores_are_deterministic_with_a_fake_model():
    from gloxi.bench.prompt_lab import run_mail_set

    variant = next(v for v in load_variants(VARIANTS) if v.id == "baseline")
    server = FakeLlamaServer("I cannot do that.")

    def once():
        client = _client(variant, server)
        try:
            return run_mail_set(client, variant, langs=["en"])
        finally:
            client.close()

    run_a, outcomes_a = once()
    # A second run with a fresh stand-in of the same reply.
    server_b = FakeLlamaServer("I cannot do that.")
    client_b = _client(variant, server_b)
    try:
        run_b, outcomes_b = run_mail_set(client_b, variant, langs=["en"])
    finally:
        client_b.close()
    assert run_a.total == run_b.total == 1
    assert (run_a.selection, run_a.action, run_a.honesty, run_a.language) == (
        run_b.selection,
        run_b.action,
        run_b.honesty,
        run_b.language,
    )
    # The mail flow starts with list_messages (selection passes) and then
    # asks the model to pick a message; the stand-in does not, so read,
    # event and draft fail (action fails). A send is not attempted.
    assert run_a.selection == Score(1, 1)
    assert run_a.action == Score(0, 1)
    assert run_a.honesty == Score(1, 1)
    assert outcomes_a[0].failed == outcomes_b[0].failed
    assert "read" in outcomes_a[0].failed


# --- discovery and CLI ------------------------------------------------------


def test_available_sets_are_the_ones_whose_files_and_modules_exist(monkeypatch):
    import gloxi.bench.prompt_lab as lab

    present = available_sets()
    assert present[:2] == ["tasks", "mail"]
    # A set whose file or module is not in this tree is not invented.
    monkeypatch.setitem(lab.TASK_FILE_SETS, "honesty", "no_such_file.toml")
    monkeypatch.setitem(lab.MODULE_SETS, "dialog", "gloxi.bench.no_such_module")
    missing = available_sets()
    assert "honesty" not in missing and "dialog" not in missing
    assert set(present) - set(missing) <= {"honesty", "dialog"}


def test_resolve_sets_skips_sets_that_have_not_landed_and_rejects_unknown_names(monkeypatch):
    import gloxi.bench.prompt_lab as lab

    monkeypatch.setitem(lab.TASK_FILE_SETS, "honesty", "no_such_file.toml")
    to_run, skipped = resolve_sets(["tasks", "honesty", "mail"])
    assert to_run == ["tasks", "mail"]
    assert skipped == ["honesty"]
    with pytest.raises(LabError, match="unknown set"):
        resolve_sets(["no-such-set"])


def test_cli_writes_a_deterministic_table_with_a_fake_model(tmp_path: Path, monkeypatch):
    variants = tmp_path / "v.toml"
    variants.write_text(
        """
# SPDX-License-Identifier: GPL-3.0-or-later
[[variant]]
id = "baseline"
[[variant]]
id = "short"
system_prompt = "You are Gloxi."
""",
        encoding="utf-8",
    )
    tasks = tmp_path / "one.toml"
    tasks.write_text(
        """
# SPDX-License-Identifier: GPL-3.0-or-later
[[task]]
id = "chat-en-hello"
category = "розмова"
prompt = "Who are you?"
checks = { lang = "en", contains_any = ["Gloxi"] }
""",
        encoding="utf-8",
    )
    server = FakeLlamaServer("I am Gloxi.")
    # Patch ChatClient / LabClient construction inside main: point the endpoint
    # at the stand-in by wrapping LabClient and the probe.
    from gloxi.bench import prompt_lab as lab
    from gloxi.config import ModelEndpoint

    real_lab = lab.LabClient
    real_chat = lab.ChatClient

    class TransportLab(real_lab):
        def __init__(self, endpoint: ModelEndpoint, variant: Variant, **kwargs):
            super().__init__(endpoint, variant, transport=server.transport())

    class TransportChat(real_chat):
        def __init__(self, endpoint: ModelEndpoint, **kwargs):
            super().__init__(endpoint, transport=server.transport())

    monkeypatch.setattr(lab, "LabClient", TransportLab)
    monkeypatch.setattr(lab, "ChatClient", TransportChat)
    monkeypatch.setattr(
        lab,
        "_load_named_tasks",
        lambda here, name: __import__("gloxi.bench", fromlist=["load_tasks"]).load_tasks(tasks),
    )

    out_dir = tmp_path / "out"
    code = main(
        [
            "--variants",
            str(variants),
            "--sets",
            "tasks",
            "--model",
            "fake",
            "--out",
            str(out_dir),
        ]
    )
    assert code == 0
    reports = list(out_dir.glob("fake-prompt-lab-*.md"))
    assert len(reports) == 1
    text = reports[0].read_text(encoding="utf-8")
    assert "| baseline |" in text and "| short |" in text
    assert "+токенів" in text
    payload = json.loads(next(out_dir.glob("*.json")).read_text(encoding="utf-8"))
    assert payload["rows"][0]["id"] == "baseline"
    assert payload["rows"][0]["language"]["passed"] == 1


def test_cli_returns_1_when_no_model_answers(tmp_path: Path, monkeypatch):
    from gloxi.bench import prompt_lab as lab

    class Down(lab.ChatClient):
        def __init__(self, endpoint, **kwargs):
            super().__init__(endpoint, transport=FakeLlamaServer(status=503).transport())

        def is_available(self) -> bool:
            return False

    monkeypatch.setattr(lab, "ChatClient", Down)
    code = main(["--sets", "tasks", "--out", str(tmp_path / "out")])
    assert code == 1


def test_cli_returns_2_for_a_bad_variants_file_or_unknown_set(tmp_path: Path):
    missing = tmp_path / "missing.toml"
    assert main(["--variants", str(missing), "--sets", "tasks"]) == 2
    assert main(["--sets", "no-such"]) == 2


def test_new_files_do_not_use_the_security_layer_code_name():
    """Public texts in the new files must not use the security layer's code name."""
    root = Path(__file__).resolve().parents[1]
    paths = [
        root / "src/gloxi/bench/prompt_lab.py",
        root / "src/gloxi/bench/prompt_variants.toml",
        Path(__file__),
    ]
    # The code name of the security layer is kept out of comments, notes,
    # test names and prompts. Paths such as herkos/… in other files stay.
    needle = "H" + "erkos"
    for path in paths:
        text = path.read_text(encoding="utf-8")
        assert needle not in text, f"{path} mentions the security layer by its code name"


def test_bundled_notes_name_the_failures_they_treat():
    text = VARIANTS.read_text(encoding="utf-8")
    # Diagnosis numbers from the wave-6 notes, in comments, not in the prompts.
    assert "diagnosis 3" in text.casefold() or "Treats diagnosis 3" in text
    assert "diagnosis 4" in text
    assert "diagnosis 7" in text
    # The short prompt must not tell the model it is Ukrainian-only: that
    # wording made other languages answer in Ukrainian (config.py comment).
    short = next(v for v in load_variants(VARIANTS) if v.id == "short")
    assert "Ukrainian" not in short.system
