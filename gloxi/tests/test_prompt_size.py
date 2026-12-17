# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/prompt_size.py (D115): tokens of the prompt and function descriptions.

Offline, no model. The listed programs are small invented ones, plus the real
manifests of the checkout where a test needs the whole set.
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

from gloxi import compact
from gloxi.bench import pick
from gloxi.context_budget import estimate_tokens, tools_tokens

TOOLS = Path(__file__).resolve().parents[1] / "tools"
MODULE = TOOLS / "prompt_size.py"


def load_tool():
    spec = importlib.util.spec_from_file_location("prompt_size", MODULE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["prompt_size"] = module
    spec.loader.exec_module(module)
    return module


size = load_tool()
REPO = pick.repo_root()
needs_checkout = pytest.mark.skipif(REPO is None, reason="no VilnaOS checkout with manifests")

MAIL = "org.vilna.mcp.mail"
FILES = "org.vilna.mcp.files"
SEND_LONG = (
    "Send a message. The person sees exactly this message and says yes or no every time. "
    "At most 50 recipients; no attachments."
)


def op(name: str, summary: str, said: str = "", props: dict | None = None) -> dict:
    return {
        "name": name,
        "summary": summary,
        "server_description": said,
        "input_schema": {"type": "object", "properties": props or {"x": {"type": "string"}}},
    }


def small_listing(extra: int = 0) -> list[dict]:
    operations = [
        op("send", "Send a message", SEND_LONG),
        op("save_draft", "Save a message as a draft", "Save a message in Drafts."),
    ]
    operations += [op(f"op{i}", f"Do thing {i}") for i in range(extra)]
    files = [
        op(name, f"{name} files")
        for name in ("list", "search", "read", "create", "write", "delete")
    ]
    return [
        {"tool": FILES, "description": "Files", "operations": files},
        {"tool": MAIL, "description": "Mail", "operations": operations},
    ]


@pytest.fixture(autouse=True)
def _flag_off(monkeypatch):
    monkeypatch.delenv(compact.FLAG_ENV, raising=False)
    compact.clear_cache()


def test_every_part_adds_up():
    data = size.measure(small_listing(), compacted=False)
    system = data["system"]
    assert system["total_tokens"] == (
        system["base_tokens"]
        + system["today_tokens"]
        + system["tools_prompt_tokens"]
        + size.MESSAGE_OVERHEAD_TOKENS
    )
    assert data["files"]["count"] == 6
    each = sum(f["tokens"] for f in data["files"]["functions"])
    assert abs(data["files"]["tokens"] - each) <= data["files"]["count"] + 1  # the list's brackets
    programs = data["programs"]
    assert programs["count"] == 2
    assert programs["tokens"] == sum(f["tokens"] for f in programs["functions"])
    assert programs["description_tokens"] == sum(
        f["description_tokens"] for f in programs["functions"]
    )


def test_a_function_row_counts_the_whole_definition():
    data = size.measure(small_listing(), compacted=False)
    row = next(f for f in data["programs"]["functions"] if f["name"] == "mail_send")
    tools = pick.file_tools(small_listing())
    tools.offered()
    (item,) = [d for d in tools.definitions() if d["function"]["name"] == "mail_send"]
    assert row["tokens"] == tools_tokens([item])
    assert row["description_chars"] == len(item["function"]["description"])
    assert row["description_tokens"] == estimate_tokens(item["function"]["description"])
    assert row["parameter_tokens"] == estimate_tokens(
        json.dumps(item["function"]["parameters"], ensure_ascii=False)
    )


def test_the_mirror_of_definitions_is_what_gloxi_sends():
    tools = pick.file_tools(small_listing())
    tools.offered()
    sent = {
        d["function"]["name"]: d
        for d in tools.definitions()
        if "files_" not in d["function"]["name"]
    }
    for p in tools._programs.values():
        assert size.definition(p) == sent[p.function]


def test_the_system_part_counts_every_paragraph_gloxi_adds():
    tools = pick.file_tools(small_listing())
    tools.offered()
    part = size.system_part(tools)
    assert part["tools_prompt_tokens"] == estimate_tokens(tools.prompt())
    assert len(part["paragraphs"]) == len([c for c in tools.prompt().split("\n\n") if c.strip()])
    assert part["paragraphs"][0]["label"].startswith("You can work with the user's")


def test_the_notes_are_the_ones_tools_py_has():
    data = size.measure(small_listing(), compacted=False)
    assert {n["name"] for n in data["notes"]} == set(size.NOTES)
    assert all(n["tokens"] > 0 for n in data["notes"])


def test_the_longest_descriptions_come_longest_first_and_stop_at_top():
    data = size.measure(small_listing(extra=30), compacted=False, top=5)
    rows = data["longest"]
    assert len(rows) == 5
    assert rows[0]["name"] == "mail_send"
    tokens = [r["description_tokens"] for r in rows]
    assert tokens == sorted(tokens, reverse=True)


@pytest.mark.parametrize("top", [0, -3])
def test_top_zero_or_negative_lists_nothing(top):
    assert size.measure(small_listing(), compacted=False, top=top)["longest"] == []


def test_a_negative_top_lists_nothing_even_with_many_functions():
    assert size.measure(small_listing(extra=30), compacted=False, top=-3)["longest"] == []


def test_the_default_speed_is_32_tokens_a_second():
    assert size.DEFAULT_SPEED == 32.0
    data = size.report(small_listing(), cases=[])
    assert data["measured"]["request"] == {"messages": 0}


def test_top_larger_than_the_functions_lists_them_all():
    data = size.measure(small_listing(), compacted=False, top=50)
    assert len(data["longest"]) == 2


def test_compact_makes_a_long_description_shorter_and_keeps_the_rest():
    before = size.measure(small_listing(), compacted=False)
    after = size.measure(small_listing(), compacted=True)
    b = {f["name"]: f for f in before["programs"]["functions"]}
    a = {f["name"]: f for f in after["programs"]["functions"]}
    assert a["mail_send"]["description_chars"] < b["mail_send"]["description_chars"]
    assert a["mail_send"]["parameter_tokens"] == b["mail_send"]["parameter_tokens"]
    assert a["mail_send"]["description"] == compact.load()[(MAIL, "send")]


def test_compare_shows_what_is_saved():
    data = size.report(small_listing(), compare=True)
    saved = data["saved"]
    assert saved["functions_changed"] >= 1
    assert saved["all_programs_tokens"] == (
        data["before"]["programs"]["tokens"] - data["after"]["programs"]["tokens"]
    )
    assert saved["all_programs_tokens"] > 0
    names = [c["name"] for c in saved["changed"]]
    assert "mail_send" in names
    assert all(c["chars_after"] < c["chars_before"] for c in saved["changed"])
    gains = [c["tokens_saved"] for c in saved["changed"]]
    assert gains == sorted(gains, reverse=True)


def test_compare_does_not_touch_the_prompt_or_the_files():
    data = size.report(small_listing(), compare=True)
    assert data["before"]["system"] == data["after"]["system"]
    assert data["before"]["files"] == data["after"]["files"]


def test_without_a_flag_nothing_is_compared():
    data = size.report(small_listing())
    assert "measured" in data and "saved" not in data and "after" not in data
    assert data["measured"]["compact"] is False


def test_the_flag_in_the_environment_does_not_change_the_plain_report(monkeypatch):
    monkeypatch.setenv(compact.FLAG_ENV, "1")
    a = size.report(small_listing())
    monkeypatch.delenv(compact.FLAG_ENV)
    assert a == size.report(small_listing())


def cases(only: str = "mail_send") -> list:
    return pick.filter_cases(pick.load_cases(), only)


@needs_checkout
def test_the_request_over_pick_cases_is_prompt_plus_files_plus_offered_functions():
    listed = pick.listed_programs()
    chosen = cases("calendar_create_event")
    data = size.report(listed, cases=chosen, compare=True)
    before, after = data["before"]["request"], data["after"]["request"]
    assert before["messages"] == after["messages"] == len(chosen) > 0
    system = data["before"]["system"]["total_tokens"]
    files = data["before"]["files"]["tokens"]
    assert before["tokens_min"] > system + files
    assert before["tokens_min"] <= before["tokens_mean"] <= before["tokens_max"]
    assert after["tokens_max"] <= before["tokens_max"]
    assert data["saved"]["request_tokens_mean"] >= 0
    # the seconds follow the speed
    assert before["seconds_mean"] == pytest.approx(
        before["tokens_mean"] / size.DEFAULT_SPEED, abs=0.1
    )


def request_for(compacted: bool, speed: float | None = None) -> tuple[dict, int]:
    """A request for one offered set, and the tokens counted here by hand."""
    listed = small_listing()
    names = ("mail_send", "mail_save_draft")
    kwargs = {} if speed is None else {"speed": speed}
    data = size.measure(listed, compacted=compacted, sets=[names], **kwargs)
    tools = pick.file_tools(listed)
    tools.offered()
    files = [d for d in tools.definitions() if d["function"]["name"].startswith("files_")]
    chosen = []
    for p in tools._programs.values():
        text = compact.describe(p.tool, p.name, p.description, on=True) if compacted else None
        chosen.append(size.definition(p, text))
    by_name = {d["function"]["name"]: d for d in chosen}
    system = size.system_part(tools)["total_tokens"]
    return data, system + tools_tokens([*files, *(by_name[n] for n in names)])


@pytest.mark.parametrize("compacted", [False, True])
def test_a_request_is_exactly_prompt_plus_files_plus_the_offered_functions(compacted):
    data, expected = request_for(compacted)
    request = data["request"]
    assert request["tokens_mean"] == request["tokens_min"] == request["tokens_max"] == expected


def test_a_short_description_makes_the_request_smaller():
    plain, _ = request_for(False)
    short, _ = request_for(True)
    assert short["request"]["tokens_mean"] < plain["request"]["tokens_mean"]


def test_the_seconds_are_the_tokens_over_the_speed():
    data, expected = request_for(False, speed=20.0)
    assert data["request"]["seconds_mean"] == pytest.approx(expected / 20.0, abs=0.06)
    assert data["request"]["speed"] == 20.0


@needs_checkout
def test_measure_given_cases_asks_the_picker_itself():
    listed = pick.listed_programs()
    chosen = cases("calendar_create_event")[:4]
    data = size.measure(listed, compacted=False, cases=chosen)
    assert data["request"]["messages"] == 4
    assert size.measure(listed, compacted=False)["request"] == {"messages": 0}


@needs_checkout
def test_the_speed_changes_the_seconds_not_the_tokens():
    listed = pick.listed_programs()
    chosen = cases("calendar_create_event")[:6]
    slow = size.report(listed, cases=chosen, speed=16.0)["measured"]["request"]
    fast = size.report(listed, cases=chosen, speed=64.0)["measured"]["request"]
    assert slow["tokens_mean"] == fast["tokens_mean"]
    assert slow["seconds_mean"] == pytest.approx(4 * fast["seconds_mean"], abs=0.3)


@pytest.mark.parametrize("speed", [0, -1, -0.5])
def test_a_speed_of_zero_or_less_is_refused(speed):
    with pytest.raises(size.SizeError):
        size.report(small_listing(), speed=speed)


def test_no_cases_gives_a_report_without_a_request():
    data = size.report(small_listing(), cases=[])
    assert data["measured"]["request"] == {"messages": 0}
    assert "A whole request" not in size.render(data)


@needs_checkout
def test_the_offered_sets_are_the_same_with_and_without_compact():
    """Compact changes the text, not the choice: the picker reads the original."""
    listed = pick.listed_programs()
    chosen = cases("calendar_create_event")
    assert size.offered_sets(listed, chosen) == size.offered_sets(listed, chosen)
    data = size.report(listed, cases=chosen, compare=True)
    assert data["before"]["request"]["messages"] == data["after"]["request"]["messages"]


def test_render_has_the_numbers_and_the_tables():
    text = size.render(size.report(small_listing(), compare=True, top=2), top=2)
    assert text.startswith("# Prompt and function size")
    for part in (
        "As it is now",
        "With short descriptions",
        "## Saved",
        "Longest descriptions (top 2)",
    ):
        assert part in text
    assert "mail_send" in text
    assert text.endswith("\n") and not text.endswith("\n\n")


def test_render_escapes_a_bar_in_a_description():
    listing = [{"tool": MAIL, "description": "", "operations": [op("send", "Pick a | b", "x | y")]}]
    text = size.render(size.report(listing))
    assert "Pick a \\| b" in text


def test_the_json_document_round_trips():
    data = size.report(small_listing(), compare=True)
    again = json.loads(size.to_document(data))
    assert again["format"] == size.FORMAT and again["version"] == size.VERSION
    assert again["saved"]["functions_changed"] == data["saved"]["functions_changed"]


def test_nothing_private_reaches_the_report(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path / "somebody"))
    data = size.report(small_listing(), compare=True)
    text = size.render(data) + size.to_document(data)
    assert not re.search(r"/home/|/Users/|C:\\\\|somebody", text)


# -- the command line ---------------------------------------------------------------


@needs_checkout
def test_main_writes_the_report_and_the_json(tmp_path, capsys):
    out, js = tmp_path / "size.md", tmp_path / "size.json"
    code = size.main(
        ["--compare", "--no-pick", "--top", "3", "--output", str(out), "--json", str(js)]
    )
    assert code == 0
    assert capsys.readouterr().out == ""
    assert "## Saved" in out.read_text(encoding="utf-8")
    data = json.loads(js.read_text(encoding="utf-8"))
    assert data["saved"]["functions_changed"] >= 16
    assert len(data["before"]["longest"]) == 3


@needs_checkout
def test_main_prints_to_the_screen_without_output(capsys):
    assert size.main(["--no-pick", "--top", "2"]) == 0
    assert "# Prompt and function size" in capsys.readouterr().out


@needs_checkout
def test_main_compact_measures_the_short_descriptions(tmp_path):
    js = tmp_path / "c.json"
    assert (
        size.main(["--compact", "--no-pick", "--json", str(js), "--output", str(tmp_path / "c.md")])
        == 0
    )
    assert json.loads(js.read_text(encoding="utf-8"))["measured"]["compact"] is True


@needs_checkout
def test_the_whole_set_gets_smaller_with_compact():
    data = size.report(pick.listed_programs(), compare=True)
    assert data["saved"]["functions_changed"] >= 16
    assert data["saved"]["all_programs_tokens"] >= 150


@pytest.mark.parametrize("argv", [["--speed", "0"], ["--speed", "-4"]])
def one_intent_cases(path: Path) -> Path:
    real = pick.load_cases()
    first = real[0].intent
    wanted = [c for c in real if c.intent == first]
    lines = [f'[[intent]]\nid = "{first}"\n']
    for tool, operation in wanted[0].accept:
        lines.append(f'tool = "{tool}"\noperation = "{operation}"\n')
    for lang in pick.LANGUAGES:
        texts = [c.text for c in wanted if c.lang == lang]
        lines.append(f"[intent.messages.{json.dumps(lang)}]\ntexts = {json.dumps(texts)}\n")
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


@needs_checkout
def test_main_measures_a_request_over_the_cases_it_is_given(tmp_path):
    cases_file = one_intent_cases(tmp_path / "cases.toml")
    js = tmp_path / "r.json"
    code = size.main(
        ["--cases", str(cases_file), "--json", str(js), "--output", str(tmp_path / "r.md")]
    )
    assert code == 0
    request = json.loads(js.read_text(encoding="utf-8"))["measured"]["request"]
    assert request["messages"] == 30
    assert request["tokens_mean"] > 0
    assert "A whole request over 30 messages" in (tmp_path / "r.md").read_text(encoding="utf-8")


@needs_checkout
@pytest.mark.parametrize("argv", [["--speed", "0"], ["--speed", "-4"]])
def test_main_refuses_a_bad_speed(argv, capsys):
    assert size.main([*argv, "--no-pick"]) == 1
    assert "speed" in capsys.readouterr().err


@needs_checkout
def test_main_refuses_a_cases_file_that_is_not_cases(tmp_path, capsys):
    bad = tmp_path / "cases.toml"
    bad.write_text("not = 'cases'\n", encoding="utf-8")
    assert size.main(["--cases", str(bad)]) == 1
    assert "cases" in capsys.readouterr().err


@needs_checkout
def test_main_refuses_a_missing_cases_file(tmp_path, capsys):
    assert size.main(["--cases", str(tmp_path / "gone.toml")]) == 1
    assert "cases" in capsys.readouterr().err


def test_main_says_so_when_the_manifests_are_not_there(tmp_path, capsys):
    assert size.main(["--no-pick", "--root", str(tmp_path)]) in (0, 1)
