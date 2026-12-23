# SPDX-License-Identifier: GPL-3.0-or-later
"""The theme, "put it back", "try again" after a no, the backup size (gloxi.secretary_settings)."""

from __future__ import annotations

import pytest
from test_secretary import PROGRAMS, Tools, run

from gloxi import secretary
from gloxi.secretary import BACKUP_TOOL, SETTINGS_TOOL, State, detect

PROGS = {
    **PROGRAMS,
    (SETTINGS_TOOL, "get"): "settings_get",
    (SETTINGS_TOOL, "set_color_scheme"): "settings_set_color_scheme",
    (SETTINGS_TOOL, "restore"): "settings_restore",
    (BACKUP_TOOL, "status"): "backup_status",
    (BACKUP_TOOL, "run_now"): "backup_run_now",
}
CHANGED = {
    "changed": {"color_scheme": "prefer-dark"},
    "before": {"color_scheme": "default"},
    "undo_arguments": {"values": {"color_scheme": "default"}},
}
DARK = {
    "uk": "Увімкни темну тему",
    "en": "Turn on dark theme",
    "es": "Activa el tema oscuro",
    "pl": "Włącz ciemny motyw",
    "lt": "Įjunk tamsią temą",
}
UNDO = {
    "uk": "а тепер поверни як було",
    "en": "now put it back as it was",
    "es": "ahora déjalo como estaba",
    "pl": "teraz przywróć, jak było",
    "lt": "dabar grąžink, kaip buvo",
}
RETRY = {
    "uk": "спробуй ще раз, увімкни її",
    "en": "try again, turn it on",
    "es": "inténtalo otra vez, actívalo",
    "pl": "spróbuj jeszcze raz, włącz go",
    "lt": "pabandyk dar kartą, įjunk ją",
}
SIZE = {
    "uk": "скільки місця вона зайняла?",
    "en": "how much space did it take?",
    "es": "¿cuánto espacio ocupó?",
    "pl": "ile miejsca zajęła?",
    "lt": "kiek vietos ji užėmė?",
}


def tools(**results):
    return Tools(results, programs=PROGS)


@pytest.mark.parametrize("lang", list(DARK))
def test_the_theme_is_changed_and_can_be_put_back(lang):
    t = tools(set_color_scheme=CHANGED, restore={})
    state = State()
    run(t, DARK[lang], state=state)
    assert ("settings_set_color_scheme", {"scheme": "dark"}) in t.calls
    state.next_turn()
    run(t, UNDO[lang], state=state)
    assert ("settings_restore", {"values": {"color_scheme": "default"}}) in t.calls


def test_put_it_back_does_nothing_when_nothing_was_changed():
    assert detect(tools(restore={}), UNDO["en"], State()) is None


@pytest.mark.parametrize("lang", list(DARK))
def test_a_refused_action_is_not_tried_again_unasked(lang):
    t = Tools({}, programs=PROGS, outcomes={"set_color_scheme": ("denied", "denied_user")})
    state = State()
    run(t, DARK[lang], state=state)
    state.next_turn()
    before = len(t.calls)
    answer, _ = run(t, RETRY[lang], state=state)
    assert len(t.calls) == before
    assert answer


def test_a_success_after_a_refusal_forgets_the_refusal():
    t = tools(set_color_scheme=CHANGED)
    state = State()
    state.remember("denied", (SETTINGS_TOOL, "set_color_scheme"))
    run(t, DARK["en"], state=state)
    assert state.recent("denied") is None


def test_the_night_light_is_not_a_theme():
    assert detect(tools(), "turn on the light night mode", State()) is None


@pytest.mark.parametrize("lang", list(SIZE))
def test_the_size_of_the_backup_comes_from_the_status(lang):
    t = tools(status={"last_backup": {"ok": True, "bytes": 52_400_000}})
    state = State()
    state.remember("backup", True)
    answer, _ = run(t, SIZE[lang], state=state)
    assert ("backup_status", {}) in t.calls
    assert "52" in answer


def test_a_size_question_without_a_backup_before_it_is_left_to_the_model():
    assert detect(tools(), SIZE["en"], State()) is None


def test_no_size_known_is_said_not_made_up():
    t = tools(status={"last_backup": {"ok": True}})
    state = State()
    state.remember("backup", True)
    answer, _ = run(t, SIZE["en"], state=state)
    assert not any(ch.isdigit() for ch in answer)


def test_the_sizes_are_written_short():
    assert secretary._human_size(52_400_000) == "52 MB"
    assert secretary._human_size(1_500_000_000) == "1.5 GB"
    assert secretary._human_size(900) == "900 B"


def _outcome(label, operation, result, status="done"):
    from gloxi.tools import ToolOutcome

    return ToolOutcome(
        operation=operation, path=None, status=status, code="", message="", for_model="",
        label=label, result=result,
    )  # fmt: skip


def test_a_backup_the_model_started_is_what_how_much_space_means():
    state = State()
    secretary.note_outcome(state, _outcome("backup", "run_now", {}))
    state.next_turn()
    assert detect(tools(), SIZE["en"], state) == "backup_size"


def test_a_settings_change_the_model_made_can_be_put_back():
    state = State()
    secretary.note_outcome(state, _outcome("settings", "set_volume", CHANGED))
    state.next_turn()
    assert detect(tools(), UNDO["en"], state) == "settings_undo"


def test_a_call_that_was_refused_leaves_nothing_to_follow_up():
    state = State()
    secretary.note_outcome(state, _outcome("backup", "run_now", {}, status="denied"))
    assert detect(tools(), SIZE["en"], state) is None


COPY = {
    "uk": "Зроби копію Документів",
    "en": "Make a copy of Documents",
    "es": "Haz una copia de Documentos",
    "pl": "Zrób kopię Dokumentów",
    "lt": "Padaryk Dokumentų kopiją",
}


@pytest.mark.parametrize("lang", list(COPY))
def test_a_copy_of_a_folder_starts_a_backup_and_the_size_question_follows(lang):
    t = tools(run_now={}, status={"last_backup": {"ok": True, "bytes": 52_400_000}})
    state = State()
    run(t, COPY[lang], state=state)
    assert ("backup_run_now", {}) in t.calls
    state.next_turn()
    answer, _ = run(t, SIZE[lang], state=state)
    assert "52" in answer


@pytest.mark.parametrize(
    "text", ["Make a copy of Documents to the USB drive", "Copy the file report.txt", "Make a copy"]
)
def test_a_copy_to_somewhere_else_or_of_no_folder_is_not_a_backup(text):
    assert detect(tools(run_now={}), text, State()) != "backup_copy"
