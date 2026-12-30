# SPDX-License-Identifier: GPL-3.0-or-later
"""D346: gloxi.langid keeps the Catalan middle dot and does not let Basque or
German word pieces alone beat Iberian frequent words.

The phrases here are not the ones of test_langid_short_bench.py.
"""

from __future__ import annotations

import pytest

from gloxi import lang_hint, langid
from gloxi.langid import details, guess

# --- Catalan ela geminada -----------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    ["novel\u00b7la", "paral\u00b7lel", "cel\u00b7la nova", "aquarel\u00b7la", "SOL\u00b7LICITUD"],
)
def test_a_catalan_word_with_a_middle_dot_is_one_word(text: str):
    tokens = [t.text for t in langid._tokens(text)]
    assert len(tokens) == len(text.split()), tokens


@pytest.mark.parametrize("text", ["novel\u00b7la", "paral\u00b7lel", "cel\u00b7la nova"])
def test_the_middle_dot_scores_catalan(text: str):
    found = details(text)
    assert found.scores["ca"] > 0.0
    assert found.lang == "ca"


def test_a_middle_dot_between_catalan_words_does_not_join_them():
    # A middle dot with spaces around it is a separator, not part of a word.
    tokens = [t.text for t in langid._tokens("dilluns \u00b7 dimarts")]
    assert tokens == ["dilluns", "dimarts"]


def test_a_middle_dot_does_not_change_other_languages():
    assert details("Wie sp\u00e4t ist es jetzt in Berlin?").lang == "de"
    assert details("The meeting is on Monday morning.").lang == "en"


# --- Basque and German pieces against Iberian frequent words ------------------------


@pytest.mark.parametrize(
    ("text", "ui_lang"),
    [
        ("obre la carpeta", "ca"),
        ("tanca la finestra", "ca"),
        ("abre la carpeta nueva", "es"),
        ("fecha a janela", "pt"),
        ("pecha a xanela", "gl"),
        ("garda a carpeta", "gl"),
    ],
)
def test_iberian_commands_with_shared_articles_keep_the_interface_language(text: str, ui_lang: str):
    guessed = guess(lang_hint.prose(text))
    assert guessed not in ("eu", "de"), (text, guessed)
    assert lang_hint.choose(guessed, ui_lang) == ui_lang


@pytest.mark.parametrize(
    "text",
    [
        "non dago geltokia",
        "eskerrik asko, bihar arte",
        "zein da zure izena",
    ],
)
def test_basque_with_its_own_words_stays_basque(text: str):
    assert details(text).lang == "eu"


@pytest.mark.parametrize(
    "text",
    [
        "ich habe die Datei nicht gefunden",
        "kannst du das Fenster schlie\u00dfen",
        "wo ist der Drucker",
    ],
)
def test_german_with_its_own_words_stays_german(text: str):
    assert details(text).lang == "de"


def test_a_spanish_sentence_whose_lead_comes_from_its_own_pieces_stays_spanish():
    # "ue" is a Spanish piece; the shared "o" must not pull it to Galician.
    assert details("Bloquea uno perdido o robado.").lang == "es"


# --- Russian ------------------------------------------------------------------------


def test_guess_still_returns_ukrainian_for_russian_as_its_contract_says():
    # guess() has no interface language; its documented contract is "uk".
    assert guess("\u043f\u0440\u0438\u0432\u0435\u0442") == "uk"
    assert details("\u043f\u0440\u0438\u0432\u0435\u0442", ui_lang="es").lang == "es"
    assert details("\u043f\u0440\u0438\u0432\u0435\u0442", ui_lang="de").lang == "de"


# --- odd input ----------------------------------------------------------------------


@pytest.mark.parametrize("text", ["\u00b7", "\u00b7\u00b7", "a\u00b7", "\u00b7a", "\u00b7 \u00b7"])
def test_a_lone_middle_dot_does_not_raise(text: str):
    lang, confidence = langid.detect(text)
    assert lang in langid.LANGUAGES
    assert 0.0 <= confidence <= 1.0
