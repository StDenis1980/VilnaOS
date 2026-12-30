# SPDX-License-Identifier: GPL-3.0-or-later
"""The "mute the sound" recipe: which messages it takes, and the call it makes."""

from __future__ import annotations

import tomllib
from importlib import resources

import pytest
from test_secretary import Tools, run

from gloxi import secretary_mute
from gloxi.secretary import SETTINGS_TOOL, State, detect

_CASES = tomllib.loads(
    resources.files("gloxi.bench").joinpath("agent_cases.toml").read_text(encoding="utf-8")
)["case"]
_MUTE = next(case for case in _CASES if case["id"] == "mute")["messages"]


@pytest.mark.parametrize("lang", sorted(_MUTE))
def test_every_language_of_the_bench_case_is_answered_in_it(lang: str) -> None:
    said = secretary_mute.language(_MUTE[lang])
    assert said == lang.split("@")[0]


@pytest.mark.parametrize(
    "text",
    [
        "Do not mute the sound.",
        "How do I mute the sound?",
        "Mute the notifications",
        "Turn off event sounds",
        "вимкни звук подій",
        "išjunk mikrofoną",
        "Silencia el sonido de Firefox",
    ],
)
def test_other_requests_are_left_to_the_model(text: str) -> None:
    assert secretary_mute.language(text) is None


def test_the_recipe_mutes_without_asking_the_model() -> None:
    tools = Tools(programs={(SETTINGS_TOOL, "set_mute"): "settings_set_mute"})
    assert detect(tools, "Išjunk garsą.", State()) == "mute"
    answer, model = run(tools, "Išjunk garsą.", ui_lang="lt")
    assert tools.calls == [("settings_set_mute", {"muted": True})]
    assert answer == secretary_mute.SAY["lt"]["muted"]
    assert not model.asked
