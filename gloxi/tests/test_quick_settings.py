# SPDX-License-Identifier: GPL-3.0-or-later
"""Quick settings: a clear command is done without the model; anything else is left to it."""

from __future__ import annotations

import json

import pytest

from gloxi.quick_settings import SAY, QuickSettings, understand, wants
from gloxi.tools import SETTINGS_TOOL, ToolOutcome

CLEAR = [
    ("Увімкни темну тему", "set_color_scheme", {"scheme": "dark"}),
    ("Постав світлу тему", "set_color_scheme", {"scheme": "light"}),
    ("Switch to dark mode", "set_color_scheme", {"scheme": "dark"}),
    ("Pon el tema oscuro", "set_color_scheme", {"scheme": "dark"}),
    ("Włącz ciemny motyw", "set_color_scheme", {"scheme": "dark"}),
    ("Schalte das helle Design ein", "set_color_scheme", {"scheme": "light"}),
    ("Mets le thème sombre", "set_color_scheme", {"scheme": "dark"}),
    ("Attiva il tema scuro", "set_color_scheme", {"scheme": "dark"}),
    ("Pon o tema escuro", "set_color_scheme", {"scheme": "dark"}),
    ("Гучність 30%", "set_volume", {"percent": 30}),
    ("Set the volume to 45 percent", "set_volume", {"percent": 45}),
    ("Volumen al 20 %", "set_volume", {"percent": 20}),
    ("Увімкни нічне світло", "set_night_light", {"enabled": True}),
    ("Turn night light off", "set_night_light", {"enabled": False}),
    ("Desactiva la luz nocturna", "set_night_light", {"enabled": False}),
    ("Увімкни режим не турбувати", "set_do_not_disturb", {"enabled": True}),
    ("Turn Do Not Disturb on", "set_do_not_disturb", {"enabled": True}),
    ("Mute", "set_mute", {"muted": True}),
    ("Unmute", "set_mute", {"muted": False}),
]

# Questions, talk about the thing, two requests, relative changes and other
# surprises: the model answers these, as before.
LEFT_TO_THE_MODEL = [
    "Увімкни світлу тему і встанови гучність 20%",
    "Turn on the light theme and set the volume to 20%",
    "Вимкни звук і зроби темну тему",
    "Як змінити тему на темну?",
    "How do I switch to the dark theme?",
    "Мені подобається темна тема",
    "Не вмикай темну тему",
    "Don't turn the dark theme on",
    "Зроби темну тему і вимкни wifi, а потім ще напиши листа Марті",
    "Зроби тихіше на 10%",
    "Make it louder by 10 percent",
    "Гучність",
    "Гучність 300%",
    "Turn night light",
    "Увімкни і вимкни нічне світло",
    "Привіт",
    "",
]


class SettingsTools:
    def __init__(self, status: str = "done", code: str = "") -> None:
        self.status, self.code = status, code
        self.calls: list[tuple[str, dict]] = []

    def function_for(self, tool: str, operation: str) -> str | None:
        return f"settings_{operation}" if tool == SETTINGS_TOOL else None

    def call(self, name: str, raw: str, *, user_turn: int) -> ToolOutcome:
        args = json.loads(raw)
        assert args.pop("reason")  # the window always shows why
        self.calls.append((name, args))
        return ToolOutcome(
            operation=name,
            path=None,
            status=self.status,
            code=self.code,
            message="",
            for_model="",
            label="settings",
        )


@pytest.mark.parametrize(("text", "operation", "arguments"), CLEAR)
def test_clear_command_is_understood(text, operation, arguments):
    command = understand(text)
    assert command is not None, text
    assert (command.operation, command.arguments) == (operation, arguments)


@pytest.mark.parametrize("text", LEFT_TO_THE_MODEL)
def test_everything_else_is_left_to_the_model(text):
    assert understand(text) is None, text


def test_does_nothing_when_the_program_is_not_offered():
    class NoSettings(SettingsTools):
        def function_for(self, tool, operation):
            return None

    assert not wants(NoSettings(), "Увімкни темну тему")
    assert wants(SettingsTools(), "Увімкни темну тему")


def test_call_goes_through_the_tools_and_is_told_in_the_language_of_the_message():
    tools = SettingsTools()
    told = "".join(QuickSettings(tools, user_turn=1).run("Pon el tema oscuro"))
    assert tools.calls == [("settings_set_color_scheme", {"scheme": "dark"})]
    assert told == SAY["es"]["dark"]


def test_a_no_in_the_window_is_not_told_as_done():
    tools = SettingsTools(status="denied", code="denied_user")
    told = "".join(QuickSettings(tools, user_turn=1).run("Увімкни темну тему"))
    assert told and told != SAY["uk"]["dark"]


def test_volume_is_told_with_the_number():
    told = "".join(QuickSettings(SettingsTools(), user_turn=1).run("Гучність 30%"))
    assert "30" in told


def test_every_language_says_every_result():
    keys = set(SAY["en"])
    assert all(set(says) == keys for says in SAY.values())
    assert len(SAY) == 15


def test_a_short_command_without_english_words_is_answered_in_the_interface_language():
    from gloxi.quick_settings import language

    assert language("Silencia el sonido", "es") == "es"
    assert language("Mute the sound", "es") == "en"


def test_put_it_back_is_left_to_the_model_and_uk_sound_off_is_understood():
    assert understand("Поверни тему як було") is None
    assert understand("Вимкни звук").arguments == {"muted": True}
    assert understand("Увімкни звук").arguments == {"muted": False}


def test_an_earlier_no_stops_the_call_and_a_new_no_is_remembered():
    remembered: list[tuple[str, str]] = []
    tools = SettingsTools(status="denied", code="denied_user")
    told = "".join(
        QuickSettings(tools, user_turn=1, remember_no=lambda n, r: remembered.append((n, r))).run(
            "Увімкни темну тему"
        )
    )
    assert told and remembered and remembered[0][0] == "settings_set_color_scheme"
    tools = SettingsTools()
    told = "".join(
        QuickSettings(tools, user_turn=2, blocked=lambda n, r: "fixed words").run(
            "Увімкни темну тему"
        )
    )
    assert told == "fixed words" and not tools.calls


def test_a_quick_command_is_kept_in_the_action_log_so_undo_finds_it():
    from fake_server import FakeLlamaServer
    from helpers import ask, make_conversation

    class Logged(SettingsTools):
        actions = None

        def available(self):
            return True

        def prompt(self):
            return ""

        def definitions(self, query=None):
            return []

        def heard(self, text):
            return None

    tools = Logged()
    conv = make_conversation(FakeLlamaServer("ok"))
    conv.tools = tools
    conv.quick_settings = True
    conv.action_log = True
    ask(conv, "Увімкни темну тему")
    assert tools.calls
    assert tools.actions is not None
