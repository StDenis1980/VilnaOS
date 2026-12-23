# SPDX-License-Identifier: GPL-3.0-or-later
"""The data of the weather card, and the day a question asks about."""

import json
from datetime import date

import pytest
from test_secretary import NOW, TODAY, Model, Tools

from gloxi import weather_card
from gloxi.secretary import Secretary, State, detect

DAYS = [
    {
        "date": f"2026-12-{16 + i}",
        "temperature_min_c": 5 + i % 3,
        "temperature_max_c": 12 + i,
        "feels_like_max_c": 10 + i,
        "wind_kmh": 20,
        "precipitation_mm": 1.5,
        "weather_code": 61,
        "rain_chance_percent": 40,
    }
    for i in range(16)
]
CURRENT = {
    "temperature_c": 9.4,
    "feels_like_c": 7.6,
    "wind_kmh": 18,
    "precipitation_mm": 0,
    "weather_code": 0,
    "humidity_percent": 68,
    "wind_direction": 315,
}


def ask(text, place="Valencia", days=0):
    tools = Tools({"weather_forecast": {"available": True, "days": DAYS, "current": CURRENT}})
    cards = []
    secretary = Secretary(
        tools,
        Model({"place": place, "days": days}),
        today=TODAY,
        user_turn=1,
        now=lambda: NOW,
        show_card=cards.append,
    )
    told = "".join(secretary.run(text))
    assert tools.calls == [("weather_weather_forecast", {"place": "Valencia", "days": 16})]
    return told, cards


def test_the_weather_now_comes_with_a_card_from_one_request():
    told, [card] = ask("What's the weather in Valencia?")
    assert "9" in told and "Valencia" in told
    assert card["date"] is None and card["now"]["temp"] == 9 and card["now"]["humidity"] == 68
    assert len(card["days"]) == 16 and card["days"][0]["date"] == "2026-12-16"
    assert json.dumps(card)


def test_a_date_puts_that_day_on_the_card_and_in_the_words():
    told, [card] = ask("What's the weather in Valencia on December 27?")
    assert "2026-12-27" in told and "2026-12-16" not in told
    assert card["date"] == "2026-12-27" and card["now"]["temp"] == card["days"][11]["high"]


def test_a_week_is_still_told_as_seven_days_at_most():
    told, [card] = ask("Weather in Valencia this week?", days=7)
    assert told.count("2026-12-") == 7 and card["date"] is None


@pytest.mark.parametrize(
    ("text", "ahead"),
    [
        ("яка погода в неділю?", 4),  # 16 December 2026 is a Wednesday
        ("погода 27 грудня", 11),
        ("погода 27-го у Валенсії", 11),
        ("weather on Friday", 2),
        ("tiempo el 20 de diciembre", 4),
        ("weather on December 2", 0),  # past the forecast
        ("weather in Valencia", 0),
        ("weather on 31 February", 0),
    ],
)
def test_the_asked_day_is_read_from_the_message(text, ahead):
    assert weather_card.days_until(text, date(2026, 12, 16)) == ahead


def test_a_forecast_with_nothing_usable_makes_no_card():
    assert weather_card.card({"days": []}, "x", 0) is None
    assert weather_card.card({"days": [{"date": "2026-12-16"}]}, "x", 0) is None
    assert weather_card.card({"days": DAYS}, "x", 0) is None  # no conditions now


@pytest.mark.parametrize(
    ("text", "asked"),
    [
        ("а 27 грудня?", "2026-12-27"),
        ("а 24-го?", "2026-12-24"),
        ("а в суботу?", "2026-12-19"),
        ("а на вихідних?", "2026-12-19"),
        ("а через тиждень?", "2026-12-23"),
        ("27 грудня?", "2026-12-27"),
    ],
)
def test_a_date_alone_follows_the_weather(text, asked):
    tools = Tools({"weather_forecast": {"available": True, "days": DAYS, "current": CURRENT}})
    state, cards = State(), []
    for turn, said in enumerate(("Яка погода в Мадриді?", text), 1):
        secretary = Secretary(
            tools,
            Model({"place": "Мадрид", "days": 0}),
            state=state,
            today=TODAY,
            user_turn=turn,
            now=lambda: NOW,
            show_card=cards.append,
        )
        assert detect(tools, said, state) == "weather"
        told = "".join(secretary.run(said))
        state.next_turn()
    assert asked in told and cards[-1]["date"] == asked and cards[-1]["place"] == "Мадрид"


def test_a_day_past_the_forecast_is_not_answered_with_another_day():
    tools = Tools({"weather_forecast": {"available": True, "days": DAYS, "current": CURRENT}})
    cards = []
    secretary = Secretary(
        tools,
        Model({"place": "Madrid", "days": 0}),
        today=TODAY,
        user_turn=1,
        now=lambda: NOW,
        show_card=cards.append,
    )
    told = "".join(secretary.run("Weather in Madrid on February 15?"))
    assert "2026-12-31" in told and not cards and not tools.calls


def test_next_week_after_the_weather_is_a_forecast_not_a_guess():
    tools = Tools({"weather_forecast": {"available": True, "days": DAYS, "current": CURRENT}})
    state = State()
    state.remember("weather", {"place": "Мадрид", "days": 0, "ahead": 0})
    said = "а на наступному тижні?"
    assert detect(tools, said, state) == "weather"
    secretary = Secretary(tools, Model({}), state=state, today=TODAY, user_turn=2, now=lambda: NOW)
    assert "".join(secretary.run(said)).count("2026-12-") == 7


@pytest.mark.parametrize(
    "text",
    [
        "Гарних вихідних!",
        "Happy weekend!",
        "See you Saturday",
        "Купити молоко завтра",
        "Що на завтра?",
        "Яке сьогодні число?",
    ],
)
def test_a_day_inside_other_words_is_not_about_the_weather(text):
    tools = Tools({"weather_forecast": {"available": True, "days": DAYS, "current": CURRENT}})
    state = State()
    state.remember("weather", {"place": "Мадрид", "days": 0, "ahead": 0})
    assert detect(tools, text, state) != "weather"


@pytest.mark.parametrize("text", ["27 грудня?", "в суботу?", "Завтра?", "на вихідних?"])
def test_a_day_alone_follows_the_weather(text):
    tools = Tools({"weather_forecast": {"available": True, "days": DAYS, "current": CURRENT}})
    state = State()
    state.remember("weather", {"place": "Мадрид", "days": 0, "ahead": 0})
    assert detect(tools, text, state) == "weather"
