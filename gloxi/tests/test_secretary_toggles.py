# SPDX-License-Identifier: GPL-3.0-or-later
"""Do Not Disturb, night light, text size, "roll back to the last one" (secretary_toggles)."""

from __future__ import annotations

import pytest
from test_secretary import PROGRAMS, Tools, run

from gloxi.secretary import SETTINGS_TOOL, State, detect, note_outcome
from gloxi.secretary_quick import hinted_language
from gloxi.tools import SYSTEM_TOOL, ToolOutcome

PROGS = {
    **PROGRAMS,
    (SETTINGS_TOOL, "get"): "settings_get",
    (SETTINGS_TOOL, "set_do_not_disturb"): "settings_set_do_not_disturb",
    (SETTINGS_TOOL, "set_night_light"): "settings_set_night_light",
    (SETTINGS_TOOL, "set_text_scale"): "settings_set_text_scale",
    (SYSTEM_TOOL, "rollback"): "system_rollback",
}
DND = {
    "uk": ("Увімкни «не турбувати»", "тепер вимкни"),
    "en": ("Turn on Do Not Disturb", "now turn it off"),
    "es": ("Activa No molestar", "ahora desactívalo"),
    "pl": ("Włącz Nie przeszkadzać", "teraz wyłącz"),
    "lt": ("Įjunk Netrukdyti", "dabar išjunk"),
}
NIGHT = {
    "uk": ("Увімкни нічне світло", "а тепер вимкни його"),
    "en": ("Turn on night light", "now turn it off"),
    "es": ("Activa la luz nocturna", "ahora apágala"),
    "pl": ("Włącz światło nocne", "teraz je wyłącz"),
    "lt": ("Įjunk naktinį apšvietimą", "dabar jį išjunk"),
}
TEXT = {
    "uk": ("Збільши текст", "ще більше"),
    "en": ("Make the text larger", "even larger"),
    "es": ("Haz el texto más grande", "aún más grande"),
    "pl": ("Powiększ tekst", "jeszcze większy"),
    "lt": ("Padidink tekstą", "dar didesnį"),
}
LAST = {
    "uk": "відкоти до останнього",
    "en": "roll back to the last one",
    "es": "vuelve a la última",
    "pl": "wróć do ostatniego",
    "lt": "grąžink į paskutinę",
}


def tools(**results):
    return Tools(results, programs=PROGS)


def args(t, function):
    return [a for name, a in t.calls if name == function]


@pytest.mark.parametrize("cases,function", [(DND, "do_not_disturb"), (NIGHT, "night_light")])
@pytest.mark.parametrize("lang", list(DND))
def test_a_switch_goes_on_and_then_off(cases, function, lang):
    t = tools()
    state = State()
    first, second = cases[lang]
    for text in (first, second):
        state.next_turn()
        answer, _ = run(t, text, state=state)
        assert answer
    assert args(t, f"settings_set_{function}") == [{"enabled": True}, {"enabled": False}]


@pytest.mark.parametrize("lang", list(TEXT))
def test_the_text_grows_and_grows_again(lang):
    t = tools(get={"values": {"text_scale": 1.0}})
    state = State()
    first, second = TEXT[lang]
    run(t, first, state=state)
    t.results["get"] = {"values": {"text_scale": 1.25}}
    state.next_turn()
    run(t, second, state=state)
    sizes = [a["scale"] for a in args(t, "settings_set_text_scale")]
    assert len(sizes) == 2 and 1.0 < sizes[0] < sizes[1]


@pytest.mark.parametrize("lang", list(LAST))
def test_the_last_saved_state_is_the_newest_that_is_not_running(lang):
    state = State()
    listed = [
        {"snapshot": 5, "date": "2026-11-10"},
        {"snapshot": 9, "date": "2026-11-12"},
        {"snapshot": 11, "date": "2026-11-13", "current": True},
    ]
    outcome = ToolOutcome(
        "list_snapshots", None, "done", "", "", "", label="system", result={"snapshots": listed}
    )
    note_outcome(state, outcome)
    state.next_turn()
    t = tools()
    run(t, LAST[lang], state=state)
    assert args(t, "system_rollback") == [{"snapshot": 9}]


@pytest.mark.parametrize(
    "text",
    [
        "turn off Wi-Fi",
        "turn off the computer",
        "how do I turn on night light?",
        "turn on night light at 22",
        "what is Do Not Disturb",
    ],
)
def test_other_requests_stay_with_the_model(text):
    state = State()
    state.remember("switch", "dnd")
    state.next_turn()
    assert detect(tools(), text, state) is None


def test_no_saved_states_were_shown_so_the_model_decides():
    assert detect(tools(), LAST["en"], State()) is None


@pytest.mark.parametrize(
    "cases",
    [DND, NIGHT, {lang: (text,) for lang, text in LAST.items()}],
    ids=["dnd", "night", "last"],
)
def test_the_answer_is_in_the_language_of_the_request(cases):
    for lang, texts in cases.items():
        assert hinted_language(texts[0]) == lang, texts[0]
