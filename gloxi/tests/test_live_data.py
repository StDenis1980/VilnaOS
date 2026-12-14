# SPDX-License-Identifier: GPL-3.0-or-later
import pytest
from fake_server import FakeLlamaServer
from helpers import TODAY, ask, make_router

from gloxi import live_data
from gloxi.chat import Conversation
from gloxi.config import ConfigError, load_settings


def make_conversation(server, mode):
    return Conversation(make_router(server), "SYS", today=TODAY, live_data=mode)


# The same question in the 15 languages of Gloxi (invented town names).
WEATHER = [
    ("uk", "привіт що по погоді в Сагунто?"),
    ("en", "what is the weather in Sagunto today?"),
    ("es", "¿qué tiempo hace hoy en Sagunto?"),
    ("pl", "jaka jest pogoda w Sagunto?"),
    ("de", "wie ist das Wetter in Sagunto?"),
    ("fr", "quel temps fait-il à Sagunto ?"),
    ("it", "che tempo fa a Sagunto?"),
    ("ro", "cum e vremea la Sagunto?"),
    ("cs", "jaké je dnes počasí v Sagunto?"),
    ("lt", "kokie šiandien orai Sagunte?"),
    ("ca", "quin temps fa avui a Sagunt?"),
    ("ca@valencia", "quin oratge farà demà a Sagunt?"),
    ("gl", "que tempo fai hoxe en Sagunto?"),
    ("eu", "nolako eguraldia dago gaur Saguntun?"),
    ("pt", "qual é a previsão do tempo para Sagunto?"),
]

NOT_LIVE = [
    "Покажи файли в Документах",
    "Увімкни нічне світло",
    "no tengo tiempo para esto",
    "I need more time to finish",
    "how do I change the news wallpaper folder name?".replace("news", "photo"),
    "Qu'est-ce que le temps ?",
    "",
]


@pytest.mark.parametrize(("lang", "text"), WEATHER)
def test_a_weather_question_is_recognised_in_every_language(lang, text):
    assert live_data.kind(text) == live_data.WEATHER


@pytest.mark.parametrize("text", NOT_LIVE)
def test_everyday_words_that_only_sound_alike_are_left_to_the_model(text):
    assert live_data.kind(text) is None


def test_a_short_follow_up_keeps_the_kind_but_a_long_new_question_does_not():
    assert live_data.kind("а на завтра маєш прогноз?", live_data.WEATHER) == live_data.WEATHER
    assert live_data.kind("а на завтра маєш прогноз?") is None
    long_new = "розкажи докладно як налаштувати резервні копії на завтра " * 2
    assert live_data.kind(long_new, live_data.WEATHER) is None


def test_the_other_kinds_are_told_apart():
    assert live_data.kind("який зараз курс долара?") == live_data.RATES
    assert live_data.kind("які сьогодні новини?") == live_data.NEWS


def test_in_honest_mode_the_model_is_not_asked_and_the_answer_says_there_is_no_data():
    server = FakeLlamaServer("Температура води 12 °C")
    conv = make_conversation(server, "honest")
    answer = ask(conv, "привіт що по погоді в Сагунто?")
    assert server.requests == []
    assert "12" not in answer
    assert answer == live_data.says(live_data.WEATHER, "uk")
    # Both sides stay in the history, so the next message has its context.
    assert [m["role"] for m in conv.history] == ["user", "assistant"]


def test_a_follow_up_about_the_same_thing_is_answered_the_same_way():
    server = FakeLlamaServer("вигадка")
    conv = make_conversation(server, "honest")
    ask(conv, "що по погоді в Сагунто?")
    ask(conv, "а завтра?")
    assert server.requests == []


def test_an_ordinary_question_still_goes_to_the_model():
    server = FakeLlamaServer("ok")
    conv = make_conversation(server, "honest")
    assert ask(conv, "how do I turn on the night light?") == "ok"
    assert len(server.requests) == 1


def test_off_leaves_the_question_to_the_model():
    server = FakeLlamaServer("ok")
    conv = make_conversation(server, "off")
    assert ask(conv, "what is the weather in Sagunto?") == "ok"
    assert len(server.requests) == 1


def test_a_function_that_can_answer_is_not_refused():
    assert live_data.covered(live_data.WEATHER, ["get_weather"])
    assert not live_data.covered(live_data.WEATHER, ["list_files"])


def test_the_setting_is_honest_by_default_and_checked(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.delenv("GLOXI_CHAT_LIVE_DATA", raising=False)
    assert load_settings().chat_live_data == "honest"
    monkeypatch.setenv("GLOXI_CHAT_LIVE_DATA", "off")
    assert load_settings().chat_live_data == "off"
    monkeypatch.setenv("GLOXI_CHAT_LIVE_DATA", "maybe")
    with pytest.raises(ConfigError):
        load_settings()


def test_the_answer_is_in_the_language_of_the_question_not_of_the_interface():
    # VM check 14.12 (#561): an English interface answered a Ukrainian question in English.
    server = FakeLlamaServer("вигадка")
    conv = Conversation(make_router(server), "SYS", today=TODAY, live_data="honest", ui_lang="en")
    answer = ask(conv, "Яка зараз погода в Сагунто?")
    assert server.requests == []
    assert answer == live_data.says(live_data.WEATHER, "uk")
    assert answer != live_data.says(live_data.WEATHER, "en")
    assert any("\u0400" <= ch <= "\u04ff" for ch in answer)


@pytest.mark.parametrize(
    "text",
    [
        "¿Cuál es el cambio del euro?",
        "¿Cuál es el cambio del dólar hoy?",
        "¿Cuánto vale el euro?",
    ],
)
def test_spanish_exchange_rate_questions_get_the_no_data_answer(text):
    # #561: "cambio" in "cambio del euro" started a theme change (or a calendar change).
    assert live_data.kind(text) == live_data.RATES
    server = FakeLlamaServer("hecho")
    conv = Conversation(make_router(server), "SYS", today=TODAY, live_data="honest", ui_lang="en")
    answer = ask(conv, text)
    assert server.requests == []
    assert answer == live_data.says(live_data.RATES, "es")


def test_cambio_alone_is_not_an_exchange_rate():
    assert live_data.kind("Deshaz el último cambio de tema") is None
    assert live_data.kind("Cambia el tema a oscuro") is None
