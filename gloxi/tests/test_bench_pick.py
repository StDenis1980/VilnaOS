# SPDX-License-Identifier: GPL-3.0-or-later
"""The offline function-pick measurer (gloxi.bench.pick): it counts correctly.

These tests do not require a particular hit rate on the built-in cases. The
report itself shows how the current picker does; the tests check the
measurer, the case file, and that the fake program list matches the MCP
sources and the security-layer manifests.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from helpers import needs_checkout

from gloxi.bench import pick
from gloxi.tools import FILES_TOOL, MAX_PROGRAM_FUNCTIONS


@pytest.fixture(autouse=True)
def _stems_picker(monkeypatch):
    # These tests check the measurer with made-up programs described by word
    # stems, so they pin the stems picker; the real picker is what the report
    # measures.
    monkeypatch.setenv("GLOXI_TOOLS_PICKER", "stems")


REPO = Path(__file__).resolve().parents[2]
REQUIRED_INTENTS = {
    "settings_dark_theme",
    "settings_night_light",
    "settings_volume_set",
    "system_rollback",
    "calendar_list_events",
    "mail_search_messages",
    "apps_install",
    "apps_uninstall",
    "backup_run_now",
    "atspi_read_window",
    "launcher_launch",
    "vpn_status",
    "files_list",
    "files_read",
    "chat_hello",
    "chat_thanks",
    "chat_joke",
}


def test_builtin_cases_cover_the_required_intents_and_languages():
    cases = pick.load_cases()
    intents = list(dict.fromkeys(c.intent for c in cases))
    assert len(intents) >= 25
    assert len(cases) >= 375
    assert set(intents) >= REQUIRED_INTENTS
    by_intent = {intent: [c for c in cases if c.intent == intent] for intent in intents}
    for intent, rows in by_intent.items():
        langs = {c.lang for c in rows}
        assert langs == set(pick.LANGUAGES), intent
        for lang in pick.LANGUAGES:
            wordings = [c.text for c in rows if c.lang == lang]
            assert len(wordings) >= 2, f"{intent}/{lang}"
            assert len(set(wordings)) == len(wordings), f"{intent}/{lang} has a repeated wording"
    none = {c.intent for c in cases if not c.accept}
    assert none >= {"chat_hello", "chat_thanks", "chat_joke"}
    for c in cases:
        if c.intent in {"chat_hello", "chat_thanks", "chat_joke"}:
            assert c.accept == ()
        else:
            assert c.accept


def test_load_cases_rejects_a_bad_file(tmp_path):
    bad = tmp_path / "bad.toml"
    bad.write_text('[[intent]]\nid = "x"\nnone = true\n', encoding="utf-8")
    with pytest.raises(ValueError, match="messages"):
        pick.load_cases(bad)
    bad.write_text(
        '[[intent]]\nid = "x"\nnone = true\n[intent.messages.uk]\ntexts = ["a"]\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="two"):
        pick.load_cases(bad)
    bad.write_text(
        '[[intent]]\nid = "x"\ntool = "t"\noperation = "op"\nnone = true\n'
        '[intent.messages.uk]\ntexts = ["a", "b"]\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="both none"):
        pick.load_cases(bad)


@needs_checkout
def test_listed_programs_match_manifests_and_mcp_sources():
    root = pick.repo_root(REPO)
    assert root is not None
    listed = pick.listed_programs(root=root)
    tools = {t["tool"]: t for t in listed}
    assert "org.vilna.mcp.settings" in tools
    assert "org.vilna.mcp.backup" in tools  # listed, but not offered as a generic function
    assert "org.vilna.mcp.files" in tools
    # Forbidden operations stay off the list the picker sees.
    apps = {op["name"] for op in tools["org.vilna.mcp.apps"]["operations"]}
    assert "install" in apps and "uninstall" in apps
    assert "add_remote" not in apps and "install_from_file" not in apps

    mcp = pick.mcp_operations(root)
    manifests = pick.manifests_dir(root)
    for path in sorted(manifests.glob("*.toml")):
        import tomllib

        manifest = tomllib.loads(path.read_text(encoding="utf-8"))
        tool = manifest["tool"]
        allowed = {
            name
            for name, op in manifest.get("operations", {}).items()
            if isinstance(op, dict) and op.get("level") != "forbidden"
        }
        if tool in mcp:
            allowed &= set(mcp[tool])
        got = {op["name"] for op in tools[tool]["operations"]} if tool in tools else set()
        assert got == allowed, tool
        if tool in mcp:
            for op in tools[tool]["operations"]:
                assert op["server_description"] == mcp[tool][op["name"]]["description"]


@needs_checkout
def test_every_mcp_tools_file_is_mapped_or_documented_as_unlisted():
    root = pick.repo_root(REPO)
    assert root is not None
    mapped = {root / rel for rels in pick.MCP_OPERATION_SOURCES.values() for rel in rels}
    unlisted = {root / rel for rel in pick.MCP_UNLISTED}
    found = set(pick.mcp_tool_files(root))
    leftover = found - mapped - unlisted
    assert not leftover, (
        f"add these TOOLS files to MCP_OPERATION_SOURCES or MCP_UNLISTED: {leftover}"
    )
    missing = (mapped | unlisted) - found
    assert not missing, f"mapped TOOLS file is gone: {missing}"
    # The installer has operations, but no security-layer manifest, so it is not listed.
    listed_tools = {t["tool"] for t in pick.listed_programs(root=root)}
    assert "org.vilna.mcp.installer" not in listed_tools
    assert pick.parse_mcp_tools(root / pick.MCP_UNLISTED[0])


def _schema(word: str) -> dict:
    return {
        "type": "object",
        "properties": {"item": {"type": "string", "description": f"does the {word} action"}},
    }


def _program(tool: str, operation: str, word: str) -> dict:
    return {
        "tool": tool,
        "description": f"The {word} program",
        "operations": [
            {
                "name": operation,
                "summary": f"Run the {word} action",
                "level": "R1",
                "returns_external": False,
                "input_schema": _schema(word),
                "server_description": f"Performs {word} for the person",
            }
        ],
    }


def _files() -> dict:
    return {
        "tool": FILES_TOOL,
        "description": "Files",
        "operations": [
            {
                "name": name,
                "summary": name,
                "level": "R1",
                "returns_external": name in {"list", "search", "read"},
                "input_schema": {"type": "object", "properties": {"path": {"type": "string"}}},
            }
            for name in ("list", "search", "read", "create", "write")
        ],
    }


def _listing():
    """Ten one-operation programs plus files: more than eight generic functions."""
    words = [
        "alphaone",
        "betatwo",
        "gammatri",
        "deltavi",
        "epsilonx",
        "zetasev",
        "etatype",
        "thetane",
        "iotanine",
        "kappaten",
    ]
    programs = [_program(f"org.example.{word}", "run", word) for word in words]
    return [_files(), *programs], words


def _case(intent, text, tool, operation, lang="en", variant=0):
    return pick.Case(
        intent=intent,
        lang=lang,
        variant=variant,
        text=text,
        accept=((tool, operation),) if tool else (),
    )


def test_measurer_counts_a_hit_only_when_the_needed_function_is_offered():
    listed, words = _listing()
    # The ninth program is outside the warm set of eight. Naming it must bring it in.
    needed = _case("do_iotanine", "please do iotanine now", "org.example.iotanine", "run")
    isolated = pick.run_isolated([needed], listed)
    assert isolated[0].hit
    assert "iotanine_run" in isolated[0].offered
    assert isolated[0].set_changed  # it was not in the warm set
    assert (
        sum(1 for n in isolated[0].offered if not n.startswith("files_")) == MAX_PROGRAM_FUNCTIONS
    )

    # A word no program has: the needed ninth function stays out, and that is a miss.
    miss = _case("do_iotanine", "please do nothing particular", "org.example.iotanine", "run")
    isolated_miss = pick.run_isolated([miss], listed)
    assert not isolated_miss[0].hit
    assert "iotanine_run" not in isolated_miss[0].offered
    assert isolated_miss[0].expected == ("iotanine_run",)


def test_none_needed_is_always_a_hit_and_accept_lists_are_honoured():
    listed, _words = _listing()
    hello = _case("chat_hello", "hello there", "", "")
    hello = pick.Case("chat_hello", "en", 0, "hello there", ())
    turns = pick.run_isolated([hello], listed)
    assert turns[0].hit and turns[0].expected == ()
    # No program word in the message: the set stays the warm-up set.
    assert turns[0].set_changed is False

    either = pick.Case(
        "either",
        "en",
        0,
        "please do iotanine now",
        (("org.example.kappaten", "run"), ("org.example.iotanine", "run")),
    )
    hit = pick.run_isolated([either], listed)[0]
    assert hit.hit
    assert "iotanine_run" in hit.offered
    assert "kappaten_run" not in hit.offered or "iotanine_run" in hit.offered


def test_isolated_conversations_do_not_keep_the_previous_set():
    listed, _words = _listing()
    first = _case("do_iotanine", "please do iotanine now", "org.example.iotanine", "run")
    # A message that names nothing should see the warm set, not the leftover iotanine function.
    second = _case("do_kappaten", "please do nothing particular", "org.example.kappaten", "run")
    isolated = pick.run_isolated([first, second], listed)
    assert isolated[0].hit and "iotanine_run" in isolated[0].offered
    assert "iotanine_run" not in isolated[1].offered
    assert not isolated[1].hit

    sequential = pick.run_sequential([first, second], listed)
    # In one conversation the set stays sticky, so iotanine can remain after the second message.
    assert sequential[0].hit
    assert "iotanine_run" in sequential[1].offered
    assert sequential[1].set_changed is False or "iotanine_run" in sequential[1].offered


def test_sequential_counts_each_change_of_the_offered_set():
    listed, _words = _listing()
    first = _case("do_iotanine", "please do iotanine now", "org.example.iotanine", "run")
    second = _case("do_kappaten", "please do kappaten now", "org.example.kappaten", "run")
    turns = pick.run_sequential([first, second], listed)
    assert turns[0].hit and turns[1].hit
    assert turns[0].set_changed
    assert turns[1].set_changed
    assert "iotanine_run" in turns[0].offered
    assert "kappaten_run" in turns[1].offered
    summary = pick.summarise(turns)
    assert summary["overall"]["hit"] == 2
    assert summary["overall"]["total"] == 2
    assert summary["overall"]["set_changes"] == 2
    assert summary["overall"]["rate"] == 1.0
    hello = pick.Case("chat_hello", "en", 0, "hello there", ())
    only_hello = pick.run_sequential([hello], listed)
    assert only_hello[0].hit
    assert only_hello[0].set_changed is False


def test_files_functions_are_always_offered_when_a_folder_is_allowed():
    listed, _words = _listing()
    case = pick.Case(
        "files_list",
        "en",
        0,
        "what's in the Documents folder?",
        ((FILES_TOOL, "list"),),
    )
    turn = pick.run_isolated([case], listed)[0]
    assert turn.hit
    assert turn.expected == ("files_list",)
    assert "files_list" in turn.offered
    assert "files_read" in turn.offered


def test_a_backup_operation_the_model_does_not_see_is_a_miss():
    # Of the backup program the model sees only status and run_now
    # (gloxi.tools.MODEL_OPERATIONS); the measurer still records a miss when
    # a case asks for another operation, such as restore.
    listed, _words = _listing()

    def op(name: str, summary: str) -> dict:
        return {
            "name": name,
            "summary": summary,
            "level": "R2",
            "returns_external": False,
            "input_schema": pick.EMPTY_SCHEMA,
        }

    listed = [
        *listed,
        {
            "tool": "org.vilna.mcp.backup",
            "description": "Encrypted backups",
            "operations": [op("run_now", "Make a backup now"), op("restore", "Restore files")],
        },
    ]
    tools = pick.file_tools(listed)
    tools.offered()
    assert tools.function_for("org.vilna.mcp.backup", "run_now") == "backup_run_now"
    assert tools.function_for("org.vilna.mcp.backup", "restore") is None
    case = _case("backup_restore", "restore my backup", "org.vilna.mcp.backup", "restore")
    turn = pick.run_isolated([case], listed)[0]
    assert turn.expected == ("backup_restore",)
    assert not turn.hit
    assert "backup_restore" not in turn.offered


def test_report_and_markdown_are_deterministic(tmp_path):
    listed, _words = _listing()
    cases = [
        _case("do_iotanine", "please do iotanine now", "org.example.iotanine", "run"),
        pick.Case("chat_hello", "en", 0, "hello", ()),
    ]
    first = pick.report(
        cases=cases,
        listed=listed,
        isolated=pick.run_isolated(cases, listed),
        sequential=pick.run_sequential(cases, listed),
    )
    second = pick.report(
        cases=cases,
        listed=listed,
        isolated=pick.run_isolated(cases, listed),
        sequential=pick.run_sequential(cases, listed),
    )
    assert first == second
    text = pick.markdown(first)
    assert text == pick.markdown(second)
    assert text.startswith("# Gloxi function pick (offline)\n")
    assert "do_iotanine" in text and "chat_hello" in text
    json_path, md_path = pick.write_results(tmp_path, first, text)
    loaded = json.loads(json_path.read_text(encoding="utf-8"))
    assert loaded == json.loads(json.dumps(first, ensure_ascii=False, indent=2, sort_keys=True))
    assert md_path.read_text(encoding="utf-8") == text


def test_summarise_groups_misses_by_language_and_intent():
    listed, _words = _listing()
    cases = [
        pick.Case(
            "do_iotanine",
            lang,
            0,
            "please do nothing particular",
            (("org.example.iotanine", "run"),),
        )
        for lang in ("uk", "en")
    ]
    summary = pick.summarise(pick.run_isolated(cases, listed))
    assert summary["overall"]["hit"] == 0
    assert summary["overall"]["rate"] == 0.0
    assert summary["by_intent"]["do_iotanine"]["misses_by_language"] == {"uk": 1, "en": 1}
    assert {row["lang"] for row in summary["misses"]} == {"uk", "en"}


def test_filter_cases_by_language_or_intent():
    cases = pick.load_cases()
    only_uk = pick.filter_cases(cases, "uk")
    assert only_uk and all(c.lang == "uk" for c in only_uk)
    only_hello = pick.filter_cases(cases, "chat_hello")
    assert only_hello and {c.intent for c in only_hello} == {"chat_hello"}
    both = pick.filter_cases(cases, "uk,chat_hello")
    # A case is kept if its language or its intent matches.
    assert both and all(c.lang == "uk" or c.intent == "chat_hello" for c in both)
    assert any(c.lang != "uk" and c.intent == "chat_hello" for c in both)
    assert any(c.lang == "uk" and c.intent != "chat_hello" for c in both)


@needs_checkout
def test_main_writes_markdown_and_json(tmp_path):
    cases = tmp_path / "cases.toml"
    cases.write_text(
        "\n".join(
            [
                "[[intent]]",
                'id = "chat_hello"',
                "none = true",
                *[
                    f"[intent.messages.{lang if '@' not in lang else chr(34) + lang + chr(34)}]\n"
                    f'texts = ["hello {lang}", "hi {lang}"]'
                    for lang in pick.LANGUAGES
                ],
            ]
        ),
        encoding="utf-8",
    )
    listed, _words = _listing()
    # Point --root at this checkout so listed programs can load, then override
    # by running through pick.run directly is easier: exercise main() with a
    # tiny cases file and the real manifests (hello needs no function).
    out = tmp_path / "out"
    code = pick.main(["--cases", str(cases), "--root", str(REPO), "--out", str(out)])
    assert code == 0
    data = json.loads((out / "pick.json").read_text(encoding="utf-8"))
    assert data["isolated"]["overall"]["hit"] == data["isolated"]["overall"]["total"]
    assert (out / "pick.md").is_file()
    assert pick.main(["--cases", str(tmp_path / "missing.toml")]) == 1
    bad = tmp_path / "empty.toml"
    bad.write_text('[[intent]]\nid = "z"\n', encoding="utf-8")
    assert pick.main(["--cases", str(bad)]) == 2


@needs_checkout
def test_builtin_run_returns_counts_for_all_cases():
    # A live run on the built-in set: totals must match, but the hit rate is
    # not asserted — that is what the report is for.
    data = pick.run(root=REPO)
    assert data["cases"] == len(pick.load_cases())
    assert data["intents"] >= 25
    for mode in ("isolated", "sequential"):
        overall = data[mode]["overall"]
        assert overall["total"] == data["cases"]
        assert 0 <= overall["hit"] <= overall["total"]
        by_lang = data[mode]["by_language"]
        assert set(by_lang) == set(pick.LANGUAGES)
        assert sum(row["total"] for row in by_lang.values()) == data["cases"]
        by_intent = data[mode]["by_intent"]
        assert sum(row["total"] for row in by_intent.values()) == data["cases"]
