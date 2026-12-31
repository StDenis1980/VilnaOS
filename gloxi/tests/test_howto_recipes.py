# SPDX-License-Identifier: GPL-3.0-or-later
"""A question about how to do something starts no recipe that acts (#1074)."""

from __future__ import annotations

import pytest

from gloxi import secretary
from gloxi.howto import asks_how_to


class Everything:
    """Every function is offered."""

    roots = ("/home/u",)

    def function_for(self, *_: object) -> str:
        return "f"


@pytest.fixture(autouse=True)
def offered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(secretary, "_available", lambda *_: True)


# (order, the same asked as "how ...?")
PAIRS = [
    ("Увімкни темну тему", "Як увімкнути темну тему?"),
    ("Увімкни світлу тему", "А як увімкнути світлу тему?"),
    ("Activa el tema oscuro", "¿Cómo activo el tema oscuro?"),
    ("Włącz ciemny motyw", "Jak włączyć ciemny motyw?"),
    ("Aktiviere das dunkle Design", "Wie aktiviere ich das dunkle Design?"),
    ("Active le thème sombre", "Comment activer le thème sombre ?"),
    ("Attiva il tema scuro", "Come attivo il tema scuro?"),
    ("Ativa o tema escuro", "Como ativo o tema escuro?"),
    ("Зроби звук тихіше", "Як зробити звук тихіше?"),
    ("Зроби резервну копію", "Як зробити резервну копію?"),
    ("Зроби резервну копію", "Підкажи, як зробити резервну копію"),
]


@pytest.mark.parametrize(("order", "question"), PAIRS)
def test_how_explains_and_the_order_still_acts(order: str, question: str) -> None:
    assert secretary.detect(Everything(), order) is not None
    assert secretary.detect(Everything(), question) is None


def test_asking_about_the_last_copy_still_reads_it() -> None:
    assert secretary.detect(Everything(), "Як там резервна копія?") == "backup"


def test_asking_how_loud_it_is_still_reads_it() -> None:
    assert secretary.detect(Everything(), "Як там звук?") == "volume"


@pytest.mark.parametrize(
    "text",
    [
        "Підкажіть, будь ласка, як увімкнути темну тему",
        "Proszę, jak włączyć ciemny motyw?",
        "Please tell me how to turn on the dark theme",
        "Por favor, ¿cómo activo el tema oscuro?",
    ],
)
def test_a_polite_how_question_is_still_a_question(text: str) -> None:
    assert asks_how_to(text)


@pytest.mark.parametrize(
    "text",
    ["Як можна швидше видали a.txt", "Jak najszybciej usuń a.txt", "Wie gesagt, lösche a.txt",
     "Come on, delete a.txt"],
)  # fmt: skip
def test_an_order_that_opens_with_a_how_word_is_an_order(text: str) -> None:
    assert not asks_how_to(text)
