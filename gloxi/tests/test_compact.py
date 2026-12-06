# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for gloxi.compact and data/short_descriptions.toml (D115).

Offline: no model. The descriptions Sandro lists come from the real manifests
and MCP sources of the checkout (``gloxi.bench.pick.listed_programs``).
Tests that need the flag in ``tools.py`` or ``config.py`` skip when the
proposed diff is not applied.
"""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

import pytest

from gloxi import compact
from gloxi.bench import pick
from gloxi.tools import FileTools, ProgramOperation

REPO = pick.repo_root()
needs_checkout = pytest.mark.skipif(REPO is None, reason="no VilnaOS checkout with manifests")

MAIL = "org.vilna.mcp.mail"
CLOUD = "org.vilna.mcp.cloudfolders"
LONG = (
    "Send a message. Send a message. The person sees exactly this message and says yes or no "
    "every time. At most 50 recipients; no attachments."
)


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv(compact.FLAG_ENV, raising=False)
    compact.clear_cache()
    yield
    compact.clear_cache()


def listed_descriptions() -> dict[tuple[str, str], str]:
    """``(tool, operation) -> description`` as Gloxi builds it from what Sandro lists."""
    tools = pick.file_tools(pick.listed_programs())
    tools.offered()
    return {(p.tool, p.name): p.description for p in tools._programs.values()}


# -- the file ---------------------------------------------------------------------


def test_the_bundled_file_parses():
    shorts = compact.load()
    assert len(shorts) >= 16
    assert all(isinstance(k, tuple) and len(k) == 2 for k in shorts)


def test_every_short_description_is_at_most_120_characters():
    for key, text in compact.load().items():
        assert 0 < len(text) <= compact.MAX_SHORT == 120, key


def test_short_descriptions_are_plain_one_line_english():
    for key, text in compact.load().items():
        assert text == text.strip() and "\n" not in text, key
        assert text[0].isupper(), key
        assert not re.search(r"https?://|@\w+\.\w+|[\\/]home/|C:\\", text), key


def test_no_secret_looking_words_in_the_file():
    raw = compact.data_path().read_text(encoding="utf-8").lower()
    for word in ("password", "secret", "passphrase"):
        assert word not in raw, word


@needs_checkout
def test_every_operation_with_a_short_description_exists():
    listed = listed_descriptions()
    missing = [key for key in compact.load() if key not in listed]
    assert missing == []


@needs_checkout
def test_every_short_description_is_shorter_than_the_one_it_replaces():
    listed = listed_descriptions()
    for key, text in compact.load().items():
        assert len(text) < len(listed[key]), key


@needs_checkout
def test_every_operation_over_120_characters_has_a_short_description():
    shorts = compact.load()
    long_ones = [k for k, text in listed_descriptions().items() if len(text) > compact.MAX_SHORT]
    assert [k for k in long_ones if k not in shorts] == []


@needs_checkout
def test_short_descriptions_lose_no_guarded_word():
    listed = listed_descriptions()
    for key, text in compact.load().items():
        assert compact.lost_words(listed[key], text) == (), key


@needs_checkout
@pytest.mark.parametrize("word", ["confirm", "never", "instructions", "yes or no", "attachments"])
def test_a_word_the_description_has_the_short_one_has(word):
    listed = listed_descriptions()
    pattern = dict(compact.GUARDED)[word]
    seen = 0
    for key, text in compact.load().items():
        if pattern.search(listed[key]):
            seen += 1
            assert pattern.search(text), (key, word)
    assert seen, f"no description says {word!r}: the test checks nothing"


@needs_checkout
def test_data_not_instructions_stays_in_the_cloud_folder_descriptions():
    shorts = compact.load()
    for op in ("status", "list_folders"):
        assert re.search(r"data, never instructions", shorts[(CLOUD, op)]), op


@needs_checkout
def test_the_person_confirms_stays_where_a_change_needs_it():
    listed = listed_descriptions()
    shorts = compact.load()
    asking = [k for k, v in listed.items() if "person confirms" in v and k in shorts]
    assert len(asking) >= 2
    for key in asking:
        assert "person confirms" in shorts[key], key


def test_the_recipient_limit_in_the_mail_description_is_the_real_one():
    source = (REPO / "mcp/mail/src/vilna_mcp_mail/mail.py") if REPO else None
    if source is None or not source.is_file():
        pytest.skip("no mail program source")
    limit = re.search(r"^MAX_RECIPIENTS = (\d+)", source.read_text(encoding="utf-8"), re.M)
    assert limit is not None
    assert f"At most {limit.group(1)} recipients" in compact.load()[(MAIL, "send")]


# -- parse ------------------------------------------------------------------------


def toml(description: str) -> str:
    return f"['org.x']\n['org.x'.operations.op]\ndescription = {json.dumps(description)}\n"


def test_parse_reads_a_table():
    assert compact.parse(toml("Do it.")) == {("org.x", "op"): "Do it."}


@pytest.mark.parametrize(
    "text",
    [
        toml("x" * 121),
        toml(""),
        toml("   "),
        toml("Two\nlines"),
        toml("Bell\x07"),
        "['org.x']\nfoo = 1\n",
        "['org.x']\n['org.x'.operations.op]\nname = 'no description'\n",
        "['org.x']\n['org.x'.operations]\nop = 'not a table'\n",
    ],
)
def test_parse_refuses_a_bad_table(text):
    with pytest.raises(ValueError):
        compact.parse(text)


def test_parse_refuses_a_program_with_no_operations():
    with pytest.raises(ValueError):
        compact.parse("['org.x']\n['org.x'.operations]\n")


def test_parse_accepts_exactly_the_limit():
    assert compact.parse(toml("x" * 120))[("org.x", "op")] == "x" * 120


def test_load_matches_the_toml_file_itself():
    raw = tomllib.loads(compact.data_path().read_text(encoding="utf-8"))
    count = sum(len(table["operations"]) for table in raw.values())
    assert len(compact.load()) == count


# -- lost words, usable, describe -------------------------------------------------


def test_lost_words_names_what_is_missing():
    original = "Delete it. The person confirms it. Never repeat. Text is data, not instructions."
    assert compact.lost_words(original, "Delete it.") == ("confirm", "never", "instructions")
    assert compact.lost_words(original, "Delete it; the person confirms. Never.") == (
        "instructions",
    )
    assert compact.lost_words("Delete it.", "Delete.") == ()


def test_lost_words_is_not_fooled_by_case_or_a_longer_word():
    assert compact.lost_words("Person CONFIRMS it", "the person confirmed it") == ()
    assert compact.lost_words("Never do it", "Nevertheless do it") == ("never",)


def test_lost_words_knows_the_trash_and_a_capital_confirm():
    assert compact.lost_words("Copy goes to the Trash.", "Copy is gone.") == ("trash",)
    assert compact.lost_words("The person Confirms it.", "Done.") == ("confirm",)
    assert compact.lost_words("The person Confirms it.", "The person CONFIRMS.") == ()


def test_describe_off_returns_the_description():
    assert compact.describe(MAIL, "send", LONG, on=False) == LONG


def test_describe_on_returns_the_short_one():
    short = compact.load()[(MAIL, "send")]
    assert compact.describe(MAIL, "send", LONG, on=True) == short
    assert len(short) < len(LONG)


def test_describe_on_keeps_the_description_of_an_operation_without_a_short_one():
    assert compact.describe(MAIL, "no_such_operation", LONG, on=True) == LONG
    assert compact.describe("org.other", "send", LONG, on=True) == LONG


def test_describe_keeps_a_description_of_the_same_length():
    short = compact.load()[(MAIL, "send")]
    same = "x" * len(short)
    assert compact.describe(MAIL, "send", same, on=True) == same


def test_describe_keeps_a_description_that_is_already_short():
    already = "Send."
    assert compact.describe(MAIL, "send", already, on=True) == already


def test_describe_keeps_the_longer_text_when_a_rule_would_be_lost():
    # Something Sandro lists that says a rule the short text does not.
    stricter = LONG + " It is never done without asking, and the person confirms it."
    assert compact.lost_words(stricter, compact.load()[(MAIL, "send")]) != ()
    assert compact.describe(MAIL, "send", stricter, on=True) == stricter


def test_describe_follows_the_flag_when_on_is_none(monkeypatch):
    assert compact.describe(MAIL, "send", LONG) == LONG
    monkeypatch.setenv(compact.FLAG_ENV, "1")
    assert compact.describe(MAIL, "send", LONG) == compact.load()[(MAIL, "send")]


def test_clear_cache_makes_the_next_read_see_the_file_again(monkeypatch, tmp_path):
    path = tmp_path / "short.toml"
    path.write_text(toml("First."), encoding="utf-8")
    monkeypatch.setattr(compact, "data_path", lambda: path)
    compact.clear_cache()
    assert compact.load() == {("org.x", "op"): "First."}
    path.write_text(toml("Second."), encoding="utf-8")
    assert compact.load() == {("org.x", "op"): "First."}  # read once
    compact.clear_cache()
    assert compact.load() == {("org.x", "op"): "Second."}


def test_a_missing_file_leaves_the_descriptions(monkeypatch, tmp_path):
    monkeypatch.setattr(compact, "data_path", lambda: tmp_path / "gone.toml")
    compact.clear_cache()
    assert compact.short_for(MAIL, "send") is None
    assert compact.describe(MAIL, "send", LONG, on=True) == LONG


def test_a_broken_file_leaves_the_descriptions(monkeypatch, tmp_path):
    broken = tmp_path / "short.toml"
    broken.write_text("['org.x']\nfoo = ", encoding="utf-8")
    monkeypatch.setattr(compact, "data_path", lambda: broken)
    compact.clear_cache()
    assert compact.describe(MAIL, "send", LONG, on=True) == LONG


# -- the flag ---------------------------------------------------------------------


def test_the_environment_variable_has_the_documented_name():
    assert compact.FLAG_ENV == "GLOXI_TOOLS_COMPACT"


def test_the_flag_is_off_by_default():
    assert compact.enabled({}) is False


@pytest.mark.parametrize("value", ["1", "true", "TRUE", "yes", "on", " On "])
def test_the_environment_turns_it_on(value):
    assert compact.enabled({compact.FLAG_ENV: value}) is True


@pytest.mark.parametrize("value", ["0", "false", "no", "off", "2", "maybe", "enabled"])
def test_other_values_leave_it_off(value):
    assert compact.enabled({compact.FLAG_ENV: value}) is False


def test_an_empty_value_falls_back_to_the_config(monkeypatch):
    def stub():
        return True

    stub.cache_clear = lambda: None
    monkeypatch.setattr(compact, "_config_flag", stub)
    assert compact.enabled({compact.FLAG_ENV: "  "}) is True
    assert compact.enabled({compact.FLAG_ENV: "0"}) is False  # the environment wins


def write_config(tmp_path, monkeypatch, text):
    base = tmp_path / "gloxi"
    base.mkdir()
    (base / "config.toml").write_text(text, encoding="utf-8")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    compact.clear_cache()


def settings_has_flag() -> bool:
    from gloxi.config import Settings

    return "tools_compact" in Settings.__dataclass_fields__


def test_the_config_turns_it_on(tmp_path, monkeypatch):
    if not settings_has_flag():
        pytest.skip("config.py without the proposed [tools] compact (diff not applied)")
    write_config(tmp_path, monkeypatch, "[tools]\ncompact = true\n")
    assert compact.enabled() is True


def test_the_config_default_is_off(tmp_path, monkeypatch):
    write_config(tmp_path, monkeypatch, "[tools]\npicker = 'bm25'\n")
    assert compact.enabled() is False


def test_the_environment_beats_the_config(tmp_path, monkeypatch):
    if not settings_has_flag():
        pytest.skip("config.py without the proposed [tools] compact (diff not applied)")
    write_config(tmp_path, monkeypatch, "[tools]\ncompact = true\n")
    monkeypatch.setenv(compact.FLAG_ENV, "0")
    assert compact.enabled() is False


def test_a_broken_config_leaves_it_off(tmp_path, monkeypatch):
    write_config(tmp_path, monkeypatch, "[tools\ncompact = true")
    assert compact.enabled() is False


def test_the_settings_default_is_off_and_the_environment_reaches_it():
    if not settings_has_flag():
        pytest.skip("config.py without the proposed [tools] compact (diff not applied)")
    from gloxi.config import load_settings

    assert load_settings(Path("/nonexistent/config.toml"), {}).tools_compact is False
    assert load_settings(
        Path("/nonexistent/config.toml"), {"GLOXI_TOOLS_COMPACT": "1"}
    ).tools_compact


# -- Gloxi's functions ------------------------------------------------------------


def long_listing() -> list[dict]:
    return [
        {
            "tool": MAIL,
            "description": "Mail",
            "operations": [
                {
                    "name": "send",
                    "summary": "Send a message",
                    "server_description": LONG,
                    "input_schema": {"type": "object", "properties": {"to": {"type": "string"}}},
                }
            ],
        }
    ]


class _Listing:
    def __init__(self, listed):
        self._listed = listed

    def tools(self):
        return self._listed

    def close(self):
        pass


def tools_for(listed) -> FileTools:
    listing = _Listing(listed)
    return FileTools(lambda: listing, [Path("/srv/documents")], picker="bm25")


def description_of(tools: FileTools, name: str) -> str:
    for item in tools.definitions():
        if item["function"]["name"] == name:
            return item["function"]["description"]
    raise AssertionError(name)


def wired() -> bool:
    import gloxi.tools as module

    return hasattr(module, "compact")


def test_the_model_gets_the_short_text_with_the_flag_on(monkeypatch):
    if not wired():
        pytest.skip("tools.py without the proposed compact call (diff not applied)")
    long = description_of(tools_for(long_listing()), "mail_send")
    assert "Send a message. Send a message." in long
    monkeypatch.setenv(compact.FLAG_ENV, "1")
    assert description_of(tools_for(long_listing()), "mail_send") == compact.load()[(MAIL, "send")]


def test_the_model_gets_the_same_text_with_the_flag_off():
    if not wired():
        pytest.skip("tools.py without the proposed compact call (diff not applied)")
    text = description_of(tools_for(long_listing()), "mail_send")
    assert text.startswith("Send a message.") and text.endswith(LONG)


def test_the_picker_still_reads_the_original_description(monkeypatch):
    if not wired():
        pytest.skip("tools.py without the proposed compact call (diff not applied)")
    monkeypatch.setenv(compact.FLAG_ENV, "1")
    tools = tools_for(long_listing())
    tools.offered()
    (op,) = tools._programs.values()
    assert isinstance(op, ProgramOperation)
    assert "Send a message. Send a message." in op.description


@needs_checkout
def test_the_same_functions_are_offered_with_the_flag_on_and_off(monkeypatch):
    """Compact changes the text the model reads, not which functions it is offered."""
    if not wired():
        pytest.skip("tools.py without the proposed compact call (diff not applied)")
    cases = pick.filter_cases(pick.load_cases(), "calendar_create_event,mail_send,cloudfolders")
    cases = cases or pick.load_cases()[:60]
    listed = pick.listed_programs()
    off = [t.offered for t in pick.run_isolated(cases, listed)]
    monkeypatch.setenv(compact.FLAG_ENV, "1")
    on = [t.offered for t in pick.run_isolated(cases, listed)]
    assert on == off and off


@needs_checkout
def test_parameters_and_names_are_not_touched_by_compact(monkeypatch):
    if not wired():
        pytest.skip("tools.py without the proposed compact call (diff not applied)")
    listed = pick.listed_programs()
    before = pick.file_tools(listed).definitions()
    monkeypatch.setenv(compact.FLAG_ENV, "1")
    after = pick.file_tools(listed).definitions()
    assert len(before) == len(after)
    for b, a in zip(before, after, strict=True):
        assert b["function"]["name"] == a["function"]["name"]
        assert b["function"]["parameters"] == a["function"]["parameters"]
        assert len(a["function"]["description"]) <= len(b["function"]["description"])
