# SPDX-License-Identifier: GPL-3.0-or-later
"""The volume, installed programs and open windows as fixed steps (gloxi.secretary_quick)."""

from __future__ import annotations

import pytest
from test_secretary import PROGRAMS, Tools, run

from gloxi import secretary, secretary_quick
from gloxi.secretary import SETTINGS_TOOL, State, detect

QUICK_PROGRAMS = {
    **PROGRAMS,
    (SETTINGS_TOOL, "get"): "settings_get",
    (SETTINGS_TOOL, "set_volume"): "settings_set_volume",
    (secretary.APPS_TOOL, "list_installed"): "apps_list_installed",
    (secretary.LAUNCHER_TOOL, "launch"): "launcher_launch",
    (secretary.ATSPI_TOOL, "list_windows"): "atspi_list_windows",
    (secretary.ATSPI_TOOL, "read_window"): "atspi_read_window",
    (secretary.ATSPI_TOOL, "activate"): "atspi_activate",
}
APPS = {
    "apps": [{"app_id": "org.x.lumen", "name": "Lumen"}, {"app_id": "org.x.notes", "name": "Notes"}]
}
WINDOWS = {"windows": [{"id": "w-1", "title": "Letter", "app": "Writer"}]}
ELEMENTS = {
    "elements": [
        {"id": "e-1", "name": "Close", "role": "button"},
        {"id": "e-2", "name": "Save", "role": "button"},
    ]
}


def tools(**results):
    return Tools(results, programs=QUICK_PROGRAMS)


def said(tools_, text, state=None):
    return run(tools_, text, state=state or State())[0]


def test_the_volume_goes_down_a_step_from_what_the_program_reports():
    t = tools(get={"values": {"volume": 60}}, set_volume={"changed": {"volume": 50}})
    state = State()
    state.remember("volume", 60)
    answer = said(t, "quieter", state)
    assert ("settings_set_volume", {"percent": 50}) in t.calls
    assert "50" in answer


def test_a_bare_comparative_is_not_a_volume_request_without_a_volume_before_it():
    assert detect(tools(), "quieter", State()) is None
    assert detect(tools(), "turn the volume down", State()) == "volume"


@pytest.mark.parametrize("text", ["mute the volume", "Вимкни звук", "set the volume"])
def test_mute_and_a_missing_amount_do_not_change_the_volume(text):
    t = tools(get={"values": {"volume": 60}})
    said(t, text)
    assert not [c for c in t.calls if c[0] == "settings_set_volume"]


def test_a_number_with_percent_sets_the_volume():
    t = tools(get={"values": {"volume": 60}}, set_volume={})
    said(t, "set the volume to 30%")
    assert ("settings_set_volume", {"percent": 30}) in t.calls


def test_the_volume_stays_between_0_and_100():
    t = tools(get={"values": {"volume": 3}}, set_volume={})
    said(t, "turn the volume down")
    assert ("settings_set_volume", {"percent": 0}) in t.calls


def test_the_first_program_is_opened_by_the_id_the_list_gave():
    t = tools(list_installed=APPS, launch={"launched": "org.x.lumen"})
    state = State()
    said(t, "What apps do I have installed?", state)
    state.next_turn()
    said(t, "open the first one", state)
    assert ("launcher_launch", {"app_id": "org.x.lumen"}) in t.calls


def test_a_program_is_opened_by_its_name_from_the_list():
    t = tools(list_installed=APPS, launch={})
    state = State()
    said(t, "What apps do I have installed?", state)
    said(t, "open Notes", state)
    assert ("launcher_launch", {"app_id": "org.x.notes"}) in t.calls


def test_opening_the_first_needs_a_list_before_it():
    assert detect(tools(), "open the first one", State()) is None


def test_windows_are_listed_read_and_pressed_one_after_the_other():
    t = tools(list_windows=WINDOWS, read_window=ELEMENTS, activate={"pressed": "Save"})
    state = State()
    said(t, "What windows are open?", state)
    state.next_turn()
    said(t, "read the first one", state)
    state.next_turn()
    answer = said(t, "press the second button", state)
    assert ("atspi_read_window", {"window": "w-1"}) in t.calls
    assert ("atspi_activate", {"element": "e-2", "name": "Save"}) in t.calls
    assert "Save" in answer


def test_a_list_older_than_a_few_messages_is_forgotten():
    state = State()
    said(tools(list_installed=APPS), "What apps do I have installed?", state)
    for _ in range(secretary.FRESH_TURNS + 1):
        state.next_turn()
    assert detect(tools(), "open the first one", state) is None


@pytest.mark.parametrize("garbage", [None, "text", 7, [], {"apps": "x"}, {"apps": [None, 3, {}]}])
def test_a_strange_answer_from_the_program_is_said_not_acted_on(garbage):
    t = tools(list_installed=garbage, launch={})
    state = State()
    said(t, "What apps do I have installed?", state)
    said(t, "open the first one", state)
    assert not [c for c in t.calls if c[0] == "launcher_launch"]


@pytest.mark.parametrize(
    ("text", "language"),
    [
        ("Koks garsumas?", "lt"),
        ("Jakie okna są otwarte?", "pl"),
        ("abre la primera", "es"),
        ("Які вікна відкриті?", "uk"),
    ],
)
def test_a_short_request_is_answered_in_its_own_language(text, language):
    assert secretary_quick.hinted_language(text) == language


def test_the_sentences_of_every_language_have_the_same_placeholders():
    import re

    def holes(text):
        return set(re.findall(r"\{(\w+)\}", text))

    for key in secretary_quick._KEYS:
        reference = holes(secretary_quick.SAY["en"][key])
        assert all(holes(say[key]) == reference for say in secretary_quick.SAY.values()), key


@pytest.mark.parametrize("text", ["Make a copy of Documents", "make a copy of Downloads"])
def test_one_letter_word_does_not_make_english_galician(text: str) -> None:
    assert secretary_quick.hinted_language(text) is None
    assert secretary.language(text, "en") == "en"
