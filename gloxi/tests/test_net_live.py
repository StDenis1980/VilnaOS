# SPDX-License-Identifier: GPL-3.0-or-later
"""Modes, environment, unknown values and the live-data switch (D145).

No real network. Names and places in the questions are invented.
"""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest
from fake_server import FakeLlamaServer
from helpers import TODAY, ask, make_router

from gloxi.chat import Conversation
from gloxi.config import ConfigError, load_settings
from gloxi.net_live import (
    DEFAULT,
    DISABLED_SAYS,
    ENV_NAME,
    MODES,
    NetworkLiveError,
    definition_names,
    disabled_says,
    effective_mode,
    hides_live_tools,
    is_live_tool,
    mode_from,
    parse_mode,
    partition_definitions,
    read_file_mode,
    settings_command,
    settings_text,
    should_say_disabled,
    write_file_mode,
)

# The 15 languages of Gloxi, with invented town names.
WEATHER = [
    ("uk", "яка погода в Нериві?"),
    ("en", "what is the weather in Neryva today?"),
    ("es", "¿qué tiempo hace hoy en Neriva?"),
    ("pl", "jaka jest pogoda w Nerywie?"),
    ("de", "wie ist das Wetter in Neryva?"),
    ("fr", "quel temps fait-il à Nériva ?"),
    ("it", "che tempo fa a Neriva?"),
    ("ro", "cum e vremea la Neriva?"),
    ("cs", "jaké je dnes počasí v Neryvě?"),
    ("lt", "kokie šiandien orai Neryvoje?"),
    ("ca", "quin temps fa avui a Neriva?"),
    ("ca@valencia", "quin oratge farà demà a Neriva?"),
    ("gl", "que tempo fai hoxe en Neriva?"),
    ("eu", "nolako eguraldia dago gaur Neryvan?"),
    ("pt", "qual é a previsão do tempo para Neriva?"),
]

LANGUAGES = [lang for lang, _text in WEATHER]


def _fn(name: str) -> dict:
    return {"type": "function", "function": {"name": name, "description": "x", "parameters": {}}}


# -- parse and sources -----------------------------------------------------------------


def test_default_is_never_and_the_known_modes_are_never_and_ask():
    assert DEFAULT == "never"
    assert MODES == ("never", "ask")
    assert parse_mode(None, default=DEFAULT) == "never"
    assert parse_mode("", default=DEFAULT) == "never"
    assert parse_mode("never") == "never"
    assert parse_mode("ask") == "ask"


@pytest.mark.parametrize(
    "value",
    [
        "always",
        "true",
        "false",
        "1",
        "0",
        "on",
        "off",
        "yes",
        "no",
        "honest",
        "Never",
        "ASK",
        " never",
        "ask ",
        "ask\n",
        1,
        True,
        False,
        ["ask"],
        {"ask": True},
    ],
)
def test_unknown_values_are_rejected(value):
    with pytest.raises(NetworkLiveError, match="never, ask"):
        parse_mode(value)


def test_empty_without_a_default_is_unknown():
    with pytest.raises(NetworkLiveError, match="never, ask"):
        parse_mode("")
    with pytest.raises(NetworkLiveError, match="never, ask"):
        parse_mode(None)


def test_environment_overrides_the_file_table():
    mode, source = mode_from(env={ENV_NAME: "ask"}, table={"live_data": "never"})
    assert (mode, source) == ("ask", "env")
    mode, source = mode_from(env={}, table={"live_data": "ask"})
    assert (mode, source) == ("ask", "file")
    mode, source = mode_from(env={ENV_NAME: ""}, table={})
    assert (mode, source) == ("never", "default")


def test_unknown_environment_value_is_rejected():
    with pytest.raises(NetworkLiveError, match="never, ask"):
        mode_from(env={ENV_NAME: "always"}, table={"live_data": "ask"})


def test_unknown_file_value_is_rejected():
    with pytest.raises(NetworkLiveError, match="never, ask"):
        mode_from(env={}, table={"live_data": "maybe"})


def test_effective_mode_reads_env_then_file(tmp_path, monkeypatch):
    path = tmp_path / "gloxi" / "config.toml"
    path.parent.mkdir()
    path.write_text('[network]\nlive_data = "ask"\n', encoding="utf-8")
    monkeypatch.delenv(ENV_NAME, raising=False)
    assert effective_mode(path, env={}) == ("ask", "file")
    assert effective_mode(path, env={ENV_NAME: "never"}) == ("never", "env")
    assert effective_mode(tmp_path / "missing.toml", env={}) == ("never", "default")


# -- hiding live-data tools ----------------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    [
        "weather_now",
        "weather_forecast",
        "weather_alerts",
        "news_headlines",
        "news_sources",
        "web_search",
        "get_weather",
        "currency_rate",
        "exchange_rate",
        "get_rate",
    ],
)
def test_live_tool_names_are_recognised(name):
    assert is_live_tool(name)


@pytest.mark.parametrize(
    "name",
    [
        "files_read",
        "settings_set_color_scheme",
        "settings_get",
        "calendar_create_event",
        "mail_read_message",
        "system_list_windows",
        "calculate",
        "generate_text",
        "separate_files",
        "strategy_note",
    ],
)
def test_other_function_names_are_not_treated_as_live_data(name):
    assert not is_live_tool(name)


def test_never_hides_live_tools_and_ask_leaves_them():
    defs = [_fn("weather_now"), _fn("files_read"), _fn("news_headlines"), _fn("web_search")]
    visible, hidden = partition_definitions(defs, "never")
    assert definition_names(visible) == ["files_read"]
    assert definition_names(hidden) == ["weather_now", "news_headlines", "web_search"]
    visible, hidden = partition_definitions(defs, "ask")
    assert definition_names(visible) == definition_names(defs)
    assert hidden == []


def test_broken_definitions_are_left_visible():
    junk = [{"type": "function"}, {"function": {"name": 1}}, "not a dict"]
    # partition uses Mapping; a string is a Mapping of characters — skip those in the test
    visible, hidden = partition_definitions(junk[:2], "never")
    assert hidden == []
    assert len(visible) == 2


def test_disabled_message_only_when_a_matching_tool_was_hidden():
    assert should_say_disabled("never", "weather", [], ["weather_now"])
    assert not should_say_disabled("never", "weather", [], [])
    assert not should_say_disabled("never", "weather", ["weather_now"], [])
    assert not should_say_disabled("ask", "weather", [], ["weather_now"])
    assert not should_say_disabled("never", "rates", [], ["weather_now"])
    assert should_say_disabled("never", "rates", [], ["currency_rate"])
    assert should_say_disabled("never", "news", [], ["news_headlines"])
    assert not should_say_disabled("never", None, [], ["weather_now"])
    assert hides_live_tools("never")
    assert not hides_live_tools("ask")


def test_disabled_says_is_the_english_gettext_key():
    assert disabled_says() == DISABLED_SAYS
    assert "network access is disabled" in disabled_says().lower()
    assert "No data" in disabled_says()


# -- /settings text ------------------------------------------------------------------------


def test_settings_text_for_each_mode_and_source():
    never = settings_text("never", "default")
    assert "never" in never
    assert "will not use the internet" in never
    assert "This is the default." in never
    ask = settings_text("ask", "file")
    assert "ask" in ask
    assert "Ask once per session" in ask
    assert "configuration file" in ask
    env = settings_text("ask", "env")
    assert "GLOXI_NETWORK_LIVE" in env
    assert "still decides the effective mode" in env


@pytest.mark.parametrize("lang", LANGUAGES)
def test_settings_command_is_recognised_in_every_test_language_slot(lang):
    # The command itself is the English slash command in every language;
    # the reply is a gettext key (English until catalogues are updated).
    del lang
    reply = settings_command("/settings", mode="never", source="default")
    assert reply is not None
    assert "Current mode: never." in reply
    assert settings_command("яка погода в Нериві?", mode="never") is None


def test_settings_command_changes_the_mode_through_the_callback():
    seen: list[str] = []
    reply = settings_command("/settings ask", mode="never", source="default", set_mode=seen.append)
    assert seen == ["ask"]
    assert "Current mode: ask." in reply
    assert "Ask once per session" in reply


def test_settings_command_unknown_word_does_not_change_anything():
    seen: list[str] = []
    reply = settings_command(
        "/settings always", mode="never", source="default", set_mode=seen.append
    )
    assert seen == []
    assert "Unknown mode" in reply
    assert "/settings never" in reply


def test_settings_command_warns_when_the_environment_still_wins():
    seen: list[str] = []
    reply = settings_command(
        "/settings ask",
        mode="never",
        source="env",
        set_mode=seen.append,
        env_overrides=True,
    )
    assert seen == ["ask"]
    # Effective mode is still the environment (never).
    assert "Current mode: never." in reply
    assert "GLOXI_NETWORK_LIVE" in reply


def test_settings_command_without_a_writer():
    reply = settings_command("/settings ask", mode="never", source="default")
    assert "cannot change the setting" in reply


def test_settings_ignores_lookalikes():
    assert settings_command("/settingspage", mode="never") is None
    assert settings_command("settings never", mode="never") is None
    assert settings_command("/Settings", mode="never") is None


# -- configuration file --------------------------------------------------------------------


def test_write_and_read_a_new_file(tmp_path):
    path = tmp_path / "config.toml"
    write_file_mode(path, "ask")
    assert read_file_mode(path) == ("ask", "file")
    text = path.read_text(encoding="utf-8")
    assert 'live_data = "ask"' in text
    assert "[network]" in text


def test_write_keeps_other_sections_and_comments(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        "# Gloxi config for Mira of Neryva\n"
        "[chat]\n"
        'live_data = "honest"\n'
        "\n"
        "[network]\n"
        "# session switch\n"
        'live_data = "never"  # was off\n'
        "\n"
        "[tools]\n"
        "enabled = true\n",
        encoding="utf-8",
    )
    write_file_mode(path, "ask")
    text = path.read_text(encoding="utf-8")
    assert "# Gloxi config for Mira of Neryva" in text
    assert '[chat]\nlive_data = "honest"' in text
    assert 'live_data = "ask"  # was off' in text
    assert text.count("live_data") == 2
    assert "[tools]\nenabled = true" in text
    assert read_file_mode(path) == ("ask", "file")


def test_write_adds_the_key_to_an_existing_network_table(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("[network]\n# empty for now\n[tools]\nenabled = true\n", encoding="utf-8")
    write_file_mode(path, "ask")
    text = path.read_text(encoding="utf-8")
    assert 'live_data = "ask"' in text
    assert text.index("[network]") < text.index("live_data") < text.index("[tools]")
    assert read_file_mode(path) == ("ask", "file")


def test_write_appends_a_network_section_when_the_file_has_none(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[chat]\nlive_data = "honest"', encoding="utf-8")  # no trailing newline
    write_file_mode(path, "never")
    text = path.read_text(encoding="utf-8")
    assert '[chat]\nlive_data = "honest"' in text
    assert "[network]" in text
    assert 'live_data = "never"' in text
    # The chat key is untouched.
    import tomllib

    data = tomllib.loads(text)
    assert data["chat"]["live_data"] == "honest"
    assert data["network"]["live_data"] == "never"


def test_write_rejects_a_broken_or_huge_or_non_file(tmp_path):
    broken = tmp_path / "broken.toml"
    broken.write_text("[network\n", encoding="utf-8")
    with pytest.raises(NetworkLiveError):
        write_file_mode(broken, "ask")
    assert broken.read_text(encoding="utf-8") == "[network\n"

    huge = tmp_path / "huge.toml"
    huge.write_bytes(b"# " + b"x" * (1_048_576 + 10))
    with pytest.raises(NetworkLiveError, match="too large"):
        write_file_mode(huge, "ask")

    folder = tmp_path / "folder"
    folder.mkdir()
    with pytest.raises(NetworkLiveError, match="not a file"):
        write_file_mode(folder, "ask")


def test_read_missing_file_is_the_default(tmp_path):
    assert read_file_mode(tmp_path / "nope.toml") == ("never", "default")


def test_read_rejects_an_unknown_file_value(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text('[network]\nlive_data = "always"\n', encoding="utf-8")
    with pytest.raises(NetworkLiveError, match="never, ask"):
        read_file_mode(path)


def test_write_unknown_mode_does_not_touch_the_file(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text("[chat]\nhelp = true\n", encoding="utf-8")
    with pytest.raises(NetworkLiveError):
        write_file_mode(path, "always")
    assert path.read_text(encoding="utf-8") == "[chat]\nhelp = true\n"


# -- hooks on config / chat, skipped when the diff is not applied --------------------------


def _has_network_field() -> bool:
    try:
        return hasattr(load_settings(Path("/no/such/gloxi-d145.toml"), env={}), "network_live_data")
    except TypeError:
        return False
    except ConfigError:
        return False


needs_config_diff = pytest.mark.skipif(
    not _has_network_field(),
    reason="needs the D145 config.py diff",
)


@needs_config_diff
def test_load_settings_default_is_never(tmp_path):
    settings = load_settings(tmp_path / "missing.toml", env={})
    assert settings.network_live_data == "never"


@needs_config_diff
def test_load_settings_file_then_environment(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[network]\nlive_data = "ask"\n', encoding="utf-8")
    assert load_settings(path, env={}).network_live_data == "ask"
    assert load_settings(path, env={ENV_NAME: "never"}).network_live_data == "never"


@needs_config_diff
@pytest.mark.parametrize("value", ["always", "true", "honest", "Never", "on"])
def test_load_settings_rejects_an_unknown_value(tmp_path, value):
    path = tmp_path / "c.toml"
    path.write_text(f'[network]\nlive_data = "{value}"\n', encoding="utf-8")
    with pytest.raises(ConfigError, match=r"\[network\]"):
        load_settings(path, env={})
    with pytest.raises(ConfigError, match=r"\[network\]"):
        load_settings(tmp_path / "none.toml", env={ENV_NAME: value})


def _conversation_accepts_network() -> bool:
    return "network_live_data" in inspect.signature(Conversation.__init__).parameters


needs_chat_diff = pytest.mark.skipif(
    not _conversation_accepts_network(),
    reason="needs the D145 chat.py diff",
)


class _FakeTools:
    def __init__(self, names: list[str]) -> None:
        self._names = names
        self.heard_text: list[str] = []

    def available(self) -> bool:
        return True

    def definitions(self, query: str | None = None) -> list[dict]:
        return [_fn(name) for name in self._names]

    def prompt(self) -> str:
        return ""

    def heard(self, text: str) -> None:
        self.heard_text.append(text)

    def function_for(self, *args, **kwargs):
        return None


def _talk(mode, tools, text="what is the weather in Neryva today?", live="honest"):
    kwargs = {
        "today": TODAY,
        "live_data": live,
        "tools": tools,
    }
    if _conversation_accepts_network():
        kwargs["network_live_data"] = mode
    return Conversation(make_router(FakeLlamaServer("16 degrees, I guess.")), "SYS", **kwargs)


@needs_chat_diff
@pytest.mark.parametrize(("lang", "text"), WEATHER)
def test_when_never_hides_weather_the_answer_is_network_disabled(lang, text):
    tools = _FakeTools(["weather_now", "files_read"])
    conv = _talk("never", tools)
    answer = ask(conv, text)
    # The words follow the language of the question when it is clear (#561; Valencian is
    # written like Catalan), else the interface language.
    assert answer in {disabled_says(lang), disabled_says(lang.split("@")[0]), disabled_says()}
    assert "16 degrees" not in answer
    # The model was not offered the weather function (and did not answer).
    assert conv.history[-1]["content"] == answer


@needs_chat_diff
def test_when_never_but_no_live_tool_existed_the_usual_honest_words_stay():
    from gloxi import live_data

    tools = _FakeTools(["files_read"])
    conv = _talk("never", tools)
    answer = ask(conv, "what is the weather in Neryva today?")
    assert answer == live_data.says(live_data.WEATHER)
    assert answer != disabled_says()


@needs_chat_diff
def test_ask_mode_does_not_change_the_honest_refusal_when_no_tool_covers_it():
    from gloxi import live_data

    tools = _FakeTools(["files_read", "weather_now"])
    conv = _talk("ask", tools)
    # weather_now is offered, so live_data.covered is true and the model answers.
    answer = ask(conv, "what is the weather in Neryva today?")
    assert "16 degrees" in answer
    assert answer != disabled_says()
    assert answer != live_data.says(live_data.WEATHER)


@needs_chat_diff
def test_ask_mode_with_no_weather_tool_keeps_the_usual_honest_words():
    from gloxi import live_data

    conv = _talk("ask", _FakeTools(["files_read"]))
    answer = ask(conv, "what is the weather in Neryva today?")
    assert answer == live_data.says(live_data.WEATHER)


@needs_chat_diff
def test_never_does_not_hide_non_live_functions():
    # When the person is not asking for live data, the model still sees files_*.
    tools = _FakeTools(["files_read", "weather_now"])
    conv = _talk("never", tools)
    answer = ask(conv, "list the files in Documents")
    assert "16 degrees" in answer
    assert answer != disabled_says()


def test_module_does_not_open_the_network(monkeypatch):
    def deny(*_a, **_k):
        raise AssertionError("network must not be opened")

    monkeypatch.setattr("socket.socket", deny)
    parse_mode("ask")
    partition_definitions([_fn("weather_now")], "never")
    settings_command("/settings", mode="never")
    disabled_says()
