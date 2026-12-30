# SPDX-License-Identifier: GPL-3.0-or-later
"""Spoken punctuation in dictation (gloxi.voice.punctuation)."""

from __future__ import annotations

import pytest

from gloxi.voice.punctuation import apply, join


@pytest.mark.parametrize(
    ("lang", "heard", "written"),
    [
        ("uk", "Купи молоко, кома, хліб і сир, крапка.", "Купи молоко, хліб і сир."),
        ("uk", "Перший рядок, новий рядок, другий рядок.", "Перший рядок\nДругий рядок."),
        ("uk", "Увага. Двокрапка. Квитки.", "Увага: квитки."),
        ("uk", "Як твої справи? Знак питання.", "Як твої справи?"),
        ("en", "Hello. Comma. How are you, question mark.", "Hello, how are you?"),
        ("en", "First line. New paragraph. second line.", "First line.\n\nSecond line."),
        ("es", "Qué tal. Signo de interrogación.", "¿Qué tal?"),
        ("es", "Ya está. Nos vemos, signo de exclamación.", "Ya está. ¡Nos vemos!"),
        ("pl", "Kup mleko. Przecinek. I chleb, kropka.", "Kup mleko, i chleb."),
        ("de", "Danke, Komma, Herr Weber.", "Danke, Herr Weber."),
        ("fr", "Bonjour, virgule, merci, point.", "Bonjour, merci."),
    ],
)
def test_a_command_said_on_its_own_becomes_a_mark(lang, heard, written):
    assert apply(heard, (lang,)) == written


@pytest.mark.parametrize(
    ("lang", "said"),
    [
        ("uk", "Він лежав у комі цілий тиждень."),
        ("uk", "На екрані з'явилася крапка."),
        ("es", "Coma, por favor."),
        ("en", "We launched a new line of products."),
        ("en", "The trial period ends in May, at 3.5 percent."),
        ("es", "Desde mi punto de vista, quiero que coma más fruta."),
        ("pl", "Na ekranie pojawiła się kropka."),
        ("fr", "À ce point, je ne sais pas."),
    ],
)
def test_the_same_words_inside_a_phrase_stay_words(lang, said):
    assert apply(said, (lang,)) == said


def test_only_the_languages_asked_for():
    assert apply("Привіт, кома, друже.", ("en",)) == "Привіт, кома, друже."
    assert apply("Привіт, кома, друже.", ("en", "uk")) == "Привіт, друже."


def test_a_command_alone():
    assert apply("Новий рядок.", ("uk",)) == "\n"
    assert apply("Кома.", ("uk",)) == ","


def test_a_spoken_period_keeps_the_question_mark():
    assert apply("Як справи? Крапка.", ("uk",)) == "Як справи?"


def test_the_next_phrase_keeps_the_new_line_and_glues_marks():
    assert join("Перший рядок\n", "Другий.") == "Перший рядок\nДругий."
    assert join("Перший", "\nДругий.") == "Перший\nДругий."
    assert join("Привіт ", ",") == "Привіт,"
    assert join("Привіт", "друже.") == "Привіт друже."
