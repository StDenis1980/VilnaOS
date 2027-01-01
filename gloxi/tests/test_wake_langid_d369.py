# SPDX-License-Identifier: GPL-3.0-or-later
"""D369: near-miss words do not wake "Hey Gloxi" (W1), and Russian reaches the
interface language through langid.guess_for_hint without guess changing (F4).

Only text is tested; every sentence is invented. The phrases are not the ones of
test_voice_wake_corpus.py or test_langid_short_bench.py.
"""

from __future__ import annotations

import pytest
from gloxi.langid import details, guess
from gloxi.voice.wake import NAMES, match

from gloxi import lang_hint, langid

# --- W1: near-miss words must not wake ----------------------------------------------

NEAR_MISS_WITH_GREETING = [
    # English
    "Hey Glocks",
    "Hey, glocks are loud.",
    "Hey glocky, look here",
    "Hey glox",
    "Hey Glox, open the door",
    "Hey glossy",
    "Hey glockenspiel",
    "Hey flocks of birds",
    # Ukrainian
    "Гей, глоки!",
    "Гей, локсі, ти тут?",
    "Привіт, глокс",
    "Гей, глоксиніє",
    "Гей, глобус",
    "Гей, голос",
    "Гей, клокси",
    # Spanish
    "Hola, globos para la fiesta",
    "Hola glosa",
    "Hola, glucosa alta",
    "Hola gloria",
    "Oye, bloques nuevos",
]

NEAR_MISS_STANDALONE = ["Glocks", "Glocks!", "Glox", "Глокс", "Глоки", "Локсі", "Globos"]

# Held out: written after the rule, not used to choose it.
HELD_OUT_NEAR_MISS = [
    "Hey, glocks and rifles",
    "Hey gloxys",
    "Hey glocksis, open it",
    "Гей, глоксів не видно",
    "Гей, глоксик",
    "Привіт, глоксія",
    "Hola, glockenspiel antiguo",
    "Hey glocke",
    "Гей, глоси",
    "Hola, glotis",
    "Hey gloci",
    "Hey glocki",
]

TRUE_WAKE = [
    ("Hey Gloxi", ""),
    ("hey, glocksy", ""),
    ("Hey Gloksi, open mail", "open mail"),
    ("Hey Glocksi!", ""),
    ("Hey Glocsi", ""),
    ("Hey Gloxy, what time is it?", "what time is it?"),
    ("Hey Glocsy", ""),
    ("Hey Gloksy", ""),
    ("Hey Glocksy, set a timer", "set a timer"),
    ("Гей, Глокси!", ""),
    ("Гей, глоксі, котра година?", "котра година?"),
    ("Гей, глоксы", ""),
    ("Гей, глуксі", ""),
    ("Гей, глуксе!", ""),
    ("Гей, глукси", ""),
    ("Гей, глоксе, відкрий пошту", "відкрий пошту"),
    ("Hola Gloxi, abre el calendario", "abre el calendario"),
    ("Hola, Glocksy", ""),
    ("Gloxi", ""),
    ("Глоксі.", ""),
    ("Glóxi", ""),
    ("Hey Glo\u0301xi, play music", "play music"),
]

HELD_OUT_TRUE_WAKE = [
    ("Hey, Gloxi, remind me tomorrow", "remind me tomorrow"),
    ("Привіт, Глокси, покажи погоду", "покажи погоду"),
    ("Hola Glocksi, ¿qué hora es?", "¿qué hora es?"),
    ("Hej Gloxy", ""),
    ("Гей-гей, глоксі!", ""),
]


@pytest.mark.parametrize("text", NEAR_MISS_WITH_GREETING)
def test_a_near_miss_word_after_a_greeting_does_not_wake(text: str):
    assert match(text) is None, text


@pytest.mark.parametrize("text", NEAR_MISS_STANDALONE)
def test_a_near_miss_word_alone_does_not_wake(text: str):
    assert match(text) is None, text


@pytest.mark.parametrize("text", HELD_OUT_NEAR_MISS)
def test_held_out_near_miss_words_do_not_wake(text: str):
    assert match(text) is None, text


@pytest.mark.parametrize(("text", "expected"), TRUE_WAKE)
def test_real_wake_variants_still_wake(text: str, expected: str):
    assert match(text) == expected


@pytest.mark.parametrize(("text", "expected"), HELD_OUT_TRUE_WAKE)
def test_held_out_real_wake_variants_still_wake(text: str, expected: str):
    assert match(text) == expected


def test_every_listed_spelling_of_the_name_still_wakes():
    for name in NAMES:
        assert match(name) == "", name
        assert match(f"Hey {name}, stop") == "stop", name


def test_the_known_w1_phrase_does_not_wake():
    assert match("Hey, Glocks are not allowed in the park.") is None


# --- F4: Russian through the hint path ----------------------------------------------


def test_guess_keeps_answering_uk_for_russian():
    for text in ("привет", "Привет, это не проблема.", "спасибо", "что это"):
        assert guess(text) == "uk", text


def test_russian_greeting_reaches_the_spanish_interface():
    guessed = langid.guess_for_hint(lang_hint.prose("привет"), "es")
    assert lang_hint.choose(guessed, "es") == "es"


@pytest.mark.parametrize(
    "text",
    ["спасибо", "пожалуйста", "хорошо", "открой почту", "сколько времени?", "да, конечно"],
)
@pytest.mark.parametrize("ui_lang", ["es", "en", "de", "pl", "ca"])
def test_russian_short_phrases_reach_a_non_uk_interface(text: str, ui_lang: str):
    guessed = langid.guess_for_hint(lang_hint.prose(text), ui_lang)
    assert lang_hint.choose(guessed, ui_lang) == ui_lang


@pytest.mark.parametrize("ui_lang", [None, "uk", "uk_UA.UTF-8"])
def test_russian_keeps_ukrainian_when_the_interface_is_ukrainian_or_unknown(ui_lang):
    assert langid.guess_for_hint("привет", ui_lang) == "uk"


# Must not trigger: Ukrainian, surzhyk and mixed text stay what guess() says.
STAYS_UKRAINIAN = [
    "привіт",
    "дякую",
    "що це",
    "як справи",
    "будь ласка",
    "добре, відкрий пошту",
    "це не проблема",
    "скільки коштує квиток?",
    "шо там",
    "шо це таке",
    "треба зробить",
    "я не знаю шо робить",
    "ну шо, пішли",
    "спасіба",
    "пожалуйста допоможи",
    "привет, як справи?",
    "что нового, друже?",
    "открой файл будь ласка",
    "где мій файл",
    "сейчас подивлюсь",
    "хорошо, дякую",
    "спасибо, друже",
    "мне треба йти",
    "не треба, спасибо",
    "добрий день, что нового",
    "это мій файл",
    "п'ять хвилин",
]

HELD_OUT_STAYS_UKRAINIAN = [
    "дякую, все добре",
    "закрий вікно, пожалуйста",
    "спасибо, друзі",
    "что ты робиш?",
    "добрий вечір, как дела?",
    "файно, спасибо",
    "канєшно, зроблю",
    "да ладно, нічого",
    "привіт всім, спасибо",
    "покажи мої файли",
    "котра година?",
    "зв'язок пропав",
]


@pytest.mark.parametrize("text", STAYS_UKRAINIAN)
@pytest.mark.parametrize("ui_lang", ["es", "en"])
def test_ukrainian_surzhyk_and_mixed_text_do_not_flip(text: str, ui_lang: str):
    assert langid.guess_for_hint(text, ui_lang) == guess(text) == "uk"


@pytest.mark.parametrize("text", HELD_OUT_STAYS_UKRAINIAN)
@pytest.mark.parametrize("ui_lang", ["es", "en"])
def test_held_out_ukrainian_surzhyk_and_mixed_text_do_not_flip(text: str, ui_lang: str):
    assert langid.guess_for_hint(text, ui_lang) == guess(text) == "uk"


@pytest.mark.parametrize(
    "text",
    [
        "What is the weather today?",
        "¿Qué hora es?",
        "Hola, abre el calendario",
        "dzięki",
        "Gloxi 2026",
        "ok",
        "",
        "Instala Telegram desde Flathub, por favor.",
    ],
)
def test_text_that_is_not_cyrillic_gets_the_same_answer_as_guess(text: str):
    assert langid.guess_for_hint(text, "es") == guess(text)


@pytest.mark.parametrize("text", [None, 42, b"\xd0", "\u00b7", "   "])
def test_odd_input_does_not_raise(text: object):
    assert langid.guess_for_hint(text, "es") == guess(text)


def test_details_still_reports_russian():
    assert details("привет", ui_lang="es").lang == "es"
    assert details("привет").source == "russian"
