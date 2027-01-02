# SPDX-License-Identifier: GPL-3.0-or-later
"""Are the latest updates installed: checked through the system tool, in fixed words."""

import tomllib
from pathlib import Path

import pytest

from gloxi import cut_note, update_check


@pytest.mark.parametrize(
    "text",
    [
        "перевір чи встановлені останні оновлення системи",
        "Чи є оновлення?",
        "Any updates?",
        "Check for updates",
        "Чи є якісь нові оновлення?",
        "¿Hay actualizaciones?",
        "Gibt es Updates?",
        "Any updates on my computer?",
        "Чи моя система оновлена?",
        "Check for system updates",
        "Is my computer up to date with the latest updates?",
        "¿Hay actualizaciones del sistema?",
        "Czy są nowe aktualizacje systemu?",
        "Gibt es neue Updates für das System?",
        "Y a-t-il des mises à jour du système ?",
        "Ci sono aggiornamenti di sistema?",
    ],
)
def test_the_question_is_recognised(text):
    assert update_check.asks(text)


@pytest.mark.parametrize(
    "text",
    [
        "Поверни систему, як було до оновлення",
        "Після оновлення не працює звук, перевір",
        "Чи є оновлення для Firefox?",
        "Як вимкнути оновлення системи?",
        "Нагадай перевірити оновлення системи",
        "Чи є оновлення в моїй пошті?",
        "Is there an update on the project from Anna?",
        "Czy mój komputer pokazuje aktualną godzinę?",
        "Welche aktuelle Uhrzeit zeigt der Computer?",
        "Jaka jest aktualna temperatura komputera?",
        "Is the clock on my computer up to date?",
        "Які останні оновлення в новинах?",
        "Чи є оновлення в чаті?",
        "Any update on the system project?",
        "Any update on Anna?",
        "Покажи знімки системи",
        "Чи є вільне місце на диску?",
    ],
)
def test_other_questions_go_their_own_way(text):
    assert not update_check.asks(text)


def test_the_examples_of_the_operation_are_recognised():
    path = Path(update_check.__file__).parent / "data" / "program_examples.toml"
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    examples = data["org.vilna.mcp.system"]["operations"]["check_updates"]
    missed = [t for texts in examples.values() for t in texts if not update_check.asks(t)]
    assert not missed


def test_every_answer_has_words_in_every_language():
    results = [
        None,
        {"check": "done", "packages": 0, "bytes": 0},
        {"check": "done", "packages": 12, "bytes": 41_000_000, "version": "20261228"},
        {"check": "restart"},
        {"check": "running"},
        {"check": "unavailable"},
        {"check": "failed"},
        {"check": "done", "packages": "12"},
    ]
    assert set(update_check.SAY) == set(cut_note._NOTES) | {"ca@valencia"}
    for lang in update_check.SAY:
        assert all(update_check.say(r, lang).strip() for r in results)
        assert cut_note.no_answer(lang).strip()
    told = update_check.say(results[2], "uk")
    assert "12" in told and "41" in told and "20261228" in told
    assert update_check.say(results[-1], "en") == update_check.say(None, "en")
