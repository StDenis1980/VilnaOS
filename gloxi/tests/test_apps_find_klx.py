# SPDX-License-Identifier: GPL-3.0-or-later
"""Requests for an app that failed on a real computer (#619)."""

import pytest

from gloxi import langid, secretary_find


@pytest.mark.parametrize(
    "asked",
    [
        "find me a password manager",
        "find me a browser",
        "знайди браузер",
        "яка програма відкриває pdf?",
        "which app opens pdf?",
    ],
)
def test_asks_for_an_app(asked):
    assert secretary_find.with_what(asked) or secretary_find.query(asked)


@pytest.mark.parametrize(
    "asked",
    [
        "find the browser history",
        "find the page I had open in the browser",
        "find my manager's letter",
        "which app is playing music?",
    ],
)
def test_asks_for_no_app(asked):
    assert secretary_find.with_what(asked) is None
    assert secretary_find.query(asked) is None


@pytest.mark.parametrize(
    ("asked", "language"),
    [
        ("busca un programa para editar vídeo", "es"),
        ("quiero un programa para dibujar", "es"),
        ("busco un programa para guardar contraseñas", "es"),
        ("recommend a chess game", "en"),
    ],
)
def test_language(asked, language):
    assert langid.detect(asked, ui_lang="uk")[0] == language
