# SPDX-License-Identifier: GPL-3.0-or-later
"""D279: city_cases and the weather follow-up, after the strict xfails of D267.

Two groups of known bugs of origin/main are covered:

- gloxi.city_cases (behind GLOXI_CITY_CASES, off by default) cuts or rewrites the
  ending of ordinary Ukrainian time words ("сьогодні" -> "сьогодн", "вранці" ->
  "вранка"), and reads "Кам'янському" written with a typographic apostrophe as
  "Кам'янський" instead of "Кам'янське";
- the weather recipe in gloxi.secretary takes Polish and Czech weekday names
  ("a w piątek?", "a v pátek?") for a place, so a follow-up loses the previous
  town, and sends a weekday that the model echoed as the place to the weather tool.

Everything runs offline with a fake weather program and canned model answers; every
phrase is invented. The tests that need the proposed change are marked
pytest.mark.xfail(strict=True) while the behaviour of origin/main is still there, so
they pass as xfail on origin/main and as xpass (a failure) once the change is applied
without --runxfail; with --runxfail they must pass.
"""

from __future__ import annotations

import json
import unicodedata
from datetime import date, datetime
from typing import Any

import pytest

from gloxi import city_cases
from gloxi.secretary import Secretary, State, detect
from gloxi.tools import (
    CALENDAR_TOOL,
    MAIL_TOOL,
    REMINDERS_TOOL,
    WEATHER_TOOL,
    ToolOutcome,
)

TODAY = date(2026, 12, 16)  # a Wednesday
NOW = datetime(2026, 12, 16, 15, 30)


def _fold(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


def _needs_fix(still_broken: bool, reason: str) -> tuple[pytest.MarkDecorator, ...]:
    """A strict xfail while the bug is present, no mark once it is fixed."""
    if still_broken:
        return (pytest.mark.xfail(strict=True, reason=reason),)
    return ()


def _nominative(word: str, lang: str | None = "uk") -> str:
    return city_cases.to_nominative(word, lang=lang, force=True)


# --- 1. city_cases: ordinary time words are not clipped ---------------------------------

ORDINARY_TIME_WORDS = [
    "сьогодні",
    "влітку",
    "тижні",
    "вранці",
    "сьогодні ввечері",
    "ввечері",
    "взимку",
    "навесні",
    "вночі",
    "завтра ввечері",
    "увечері",
    "уранці",
    "вихідні",
    "березні",
    "липні",
    "пополудні",
    "опівночі",
    "СЬОГОДНІ",
    "Влітку",
]  # fmt: skip


def _clipped(word: str) -> bool:
    return _nominative(word) != word


@pytest.mark.parametrize(
    "word",
    [
        pytest.param(
            word,
            marks=_needs_fix(
                _clipped(word), "Bug D267-4: city_cases cuts the ending of an ordinary time word"
            ),
        )
        for word in ORDINARY_TIME_WORDS
    ],
)
def test_city_cases_leaves_ordinary_time_words_alone(word: str) -> None:
    assert _nominative(word) == word
    assert _nominative(word, None) == word


# Real town forms that must keep being restored (no regression, no new false negatives).
UK_TOWNS = [
    ("Києві", "Київ"),
    ("у Львові", "Львів"),
    ("Одесі", "Одеса"),
    ("Харкові", "Харків"),
    ("Рівному", "Рівне"),
    ("Сумах", "Суми"),
    ("Вінниці", "Вінниця"),
    ("Тернополі", "Тернопіль"),
    ("Дніпрі", "Дніпро"),
    ("Ужгороді", "Ужгород"),
    ("Кривому Розі", "Кривий Ріг"),
    ("Білій Церкві", "Біла Церква"),
    ("Хмельницькому", "Хмельницький"),
    ("Кам'янському", "Кам'янське"),
    ("Кам'янці-Подільському", "Кам'янець-Подільський"),
    ("Слов'янську", "Слов'янськ"),
    ("Валенсії", "Валенсія"),
    ("Празі", "Прага"),
]  # fmt: skip


@pytest.mark.parametrize(("written", "town"), UK_TOWNS)
def test_city_cases_still_restores_ukrainian_towns(written: str, town: str) -> None:
    assert _fold(_nominative(written)) == _fold(town)


LATIN_TOWNS = [
    ("we Wrocławiu", "Wrocław"),
    ("Krakowie", "Kraków"),
    ("w Gdańsku", "Gdańsk"),
    ("v Praze", "Praha"),
    ("Vilniuje", "Vilnius"),
]  # fmt: skip


@pytest.mark.parametrize(("written", "town"), LATIN_TOWNS)
def test_city_cases_still_restores_latin_towns(written: str, town: str) -> None:
    assert _fold(_nominative(written, None)) == _fold(town)


def test_city_cases_stays_off_by_default() -> None:
    assert city_cases.enabled({}) is False
    assert city_cases.to_nominative("сьогодні", env={}) == "сьогодні"
    assert city_cases.to_nominative("Львові", env={}) == "Львові"


# --- 2. city_cases: apostrophe variants ---------------------------------------------------

APOSTROPHE_FORMS = [
    ("Кам'янському", "Кам'янське"),
    ("Кам\u2019янському", "Кам\u2019янське"),
    ("Кам\u02bcянському", "Кам\u02bcянське"),
    ("у Кам\u2019янському", "Кам\u2019янське"),
    ("Кам\u2019янському?", "Кам\u2019янське"),
    ("КАМ\u2019ЯНСЬКОМУ", "КАМ\u2019ЯНСЬКЕ"),
    ("Кам\u2019янці-Подільському", "Кам\u2019янець-Подільський"),
    ("Кам\u02bcянці-Подільському", "Кам\u02bcянець-Подільський"),
]  # fmt: skip


def _apostrophe_wrong(written: str, expected: str) -> bool:
    got = _nominative(written, None)
    return got.replace("\u2019", "'").replace("\u02bc", "'") != expected.replace(
        "\u2019", "'"
    ).replace("\u02bc", "'")


@pytest.mark.parametrize(
    ("written", "expected"),
    [
        pytest.param(
            written,
            expected,
            marks=_needs_fix(
                _apostrophe_wrong(written, expected),
                "Bug D267-5: a typographic apostrophe makes city_cases misread the ending",
            ),
        )
        for written, expected in APOSTROPHE_FORMS
    ],
)
def test_city_cases_reads_apostrophe_variants_alike(written: str, expected: str) -> None:
    got = _nominative(written, None)
    assert got.replace("\u2019", "'").replace("\u02bc", "'") == expected.replace(
        "\u2019", "'"
    ).replace("\u02bc", "'")
    # The apostrophe the person typed is kept.
    for mark in ("\u2019", "\u02bc"):
        if mark in written:
            assert "'" not in got


# --- 3. the weather recipe ----------------------------------------------------------------

PROGRAMS = {
    (CALENDAR_TOOL, "list_events"): "calendar_list_events",
    (REMINDERS_TOOL, "set"): "reminders_set",
    (MAIL_TOOL, "list_messages"): "mail_list_messages",
    (WEATHER_TOOL, "weather_now"): "weather_weather_now",
    (WEATHER_TOOL, "weather_forecast"): "weather_weather_forecast",
}
DAY = {
    "date": "2026-12-17",
    "temperature_min_c": 8,
    "temperature_max_c": 15.5,
    "wind_kmh": 12,
    "precipitation_mm": 1.2,
    "weather_code": 2,
}
FORECAST: dict[str, Any] = {
    "available": True,
    "current": {
        "temperature_c": 1.0,
        "feels_like_c": 0.0,
        "weather_code": 2,
        "wind_kmh": 5,
        "precipitation_mm": 0,
        "is_day": 1,
    },
    "days": [{**DAY, "date": "2026-12-" + str(d)} for d in range(16, 32)]
    + [{**DAY, "date": "2027-01-" + format(d, "02")} for d in range(1, 3)],
}


class Tools:
    """Fake programs: records calls, answers with one canned forecast."""

    roots = ("/home/example/Documents",)

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def function_for(self, tool: str, operation: str) -> str | None:
        return PROGRAMS.get((tool, operation))

    def offered(self) -> tuple[str, ...]:
        return ("list", "search", "read")

    def call(self, name: str, raw: str, *, user_turn: int) -> ToolOutcome:
        args = json.loads(raw)
        args.pop("reason", None)
        self.calls.append((name, args))
        return ToolOutcome(
            operation="x",
            path=None,
            status="done",
            code="",
            message="",
            for_model=json.dumps(FORECAST),
            label="x",
            result=FORECAST,
        )


class Model:
    def __init__(self, answer: dict[str, Any]) -> None:
        self.answer = answer
        self.asked = 0

    def __call__(self, messages: list[Any], schema: dict[str, Any]) -> str:
        self.asked += 1
        return json.dumps(self.answer)


def _run(
    text: str, model_answer: dict[str, Any], previous: str | None
) -> tuple[str | None, list[Any], int]:
    tools = Tools()
    state = State()
    if previous is not None:
        state.remember("weather", {"place": previous, "days": 0, "ahead": 0})
    model = Model(model_answer)
    secretary = Secretary(
        tools,  # type: ignore[arg-type]
        model,
        today=TODAY,
        user_turn=2 if previous is not None else 1,
        state=state,
        now=lambda: NOW,
    )
    recipe = detect(tools, text, state)  # type: ignore[arg-type]
    "".join(secretary.run(text))
    return recipe, [args.get("place") for _, args in tools.calls], model.asked


def _follow_up_broken(text: str, previous: str) -> bool:
    recipe, places, asked = _run(text, {"place": "", "days": 0}, previous)
    return not (recipe == "weather" and places == [previous] and asked == 0)


PL_CS_DAY_FOLLOW_UPS = [
    ("a w piątek?", "Краків"),
    ("a w sobotę?", "Краків"),
    ("a w niedzielę?", "Краків"),
    ("a w poniedziałek?", "Краків"),
    ("a we wtorek?", "Краків"),
    ("a w czwartek?", "Краків"),
    ("a w środę?", "Краків"),
    ("a v pátek?", "Praha"),
    ("a v sobotu?", "Praha"),
    ("a v neděli?", "Praha"),
    ("a v pondělí?", "Praha"),
    ("a ve středu?", "Praha"),
    ("a w sobote?", "Краків"),
    ("a w niedziele?", "Краків"),
]  # fmt: skip


@pytest.mark.parametrize(
    ("text", "previous"),
    [
        pytest.param(
            text,
            previous,
            marks=_needs_fix(
                _follow_up_broken(text, previous),
                "Bug D267-6: a Polish or Czech weekday is taken for a place",
            ),
        )
        for text, previous in PL_CS_DAY_FOLLOW_UPS
    ],
)
def test_polish_or_czech_follow_up_about_a_weekday_keeps_the_previous_town(
    text: str, previous: str
) -> None:
    recipe, places, asked = _run(text, {"place": "", "days": 0}, previous)
    assert recipe == "weather"
    assert places == [previous], (text, places)
    assert asked == 0


def _echo_follow_up_broken(text: str, echoed: str, previous: str) -> bool:
    _, places, asked = _run(text, {"place": echoed, "days": 0}, previous)
    return not (places == [previous] and asked == 0)


@pytest.mark.parametrize(
    ("text", "echoed", "previous"),
    [
        pytest.param(
            text,
            echoed,
            previous,
            marks=_needs_fix(
                _echo_follow_up_broken(text, echoed, previous),
                "Bug D267-6: the echoed weekday is sent as the place",
            ),
        )
        for text, echoed, previous in [
            ("a w piątek?", "piątek", "Краків"),
            ("a w sobotę?", "sobotę", "Краків"),
            ("a v pátek?", "pátek", "Praha"),
        ]
    ],
)
def test_follow_up_keeps_the_previous_town_when_the_model_echoes_the_weekday(
    text: str, echoed: str, previous: str
) -> None:
    _, places, asked = _run(text, {"place": echoed, "days": 0}, previous)
    assert places == [previous], (text, places)
    assert asked == 0


def _echo_question_broken(text: str, echoed: str) -> bool:
    _, places, _ = _run(text, {"place": echoed, "days": 0}, None)
    return not all(p in (None, "") for p in places)


ECHOED_QUESTIONS = [
    ("погода у п'ятницю", "п'ятницю"),
    ("погода у п\u2019ятницю", "п\u2019ятницю"),
    ("pogoda w piątek", "piątek"),
    ("pogoda w sobotę", "sobotę"),
    ("weather on friday", "friday"),
    ("jaké počasí v pátek", "pátek"),
    ("tiempo el martes", "martes"),
    ("wetter am montag", "montag"),
]  # fmt: skip


@pytest.mark.parametrize(
    ("text", "echoed"),
    [
        pytest.param(
            text,
            echoed,
            marks=_needs_fix(
                _echo_question_broken(text, echoed),
                "Bug D267-7: the weekday the model echoed is sent to the weather tool",
            ),
        )
        for text, echoed in ECHOED_QUESTIONS
    ],
)
def test_weekday_echoed_by_the_model_is_not_sent_as_a_place(text: str, echoed: str) -> None:
    _, places, _ = _run(text, {"place": echoed, "days": 0}, None)
    assert all(p in (None, "") for p in places), places
    assert echoed not in places


# Follow-ups and questions that name a town keep working as on origin/main.


@pytest.mark.parametrize(
    "text",
    ["а у п'ятницю?", "а в неділю?", "а в суботу?", "and on friday?", "y el viernes?", "а завтра?"],
)
def test_ukrainian_english_spanish_day_follow_up_still_keeps_the_previous_town(text: str) -> None:
    recipe, places, asked = _run(text, {"place": "", "days": 0}, "Київ")
    assert recipe == "weather"
    assert places == ["Київ"]
    assert asked == 0


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("а у Львові?", "Львові"),
        ("а в Рівному?", "Рівному"),
        ("а в Сумах?", "Сумах"),
        ("a w Krakowie?", "Krakowie"),
        ("a we Wrocławiu?", "Wrocławiu"),
        ("a v Praze?", "Praze"),
        ("a w Łodzi?", "Łodzi"),
        ("a w Sopocie?", "Sopocie"),
        ("and in Valencia?", "Valencia"),
    ],
)
def test_follow_up_about_a_town_still_asks_the_model_and_uses_the_town(
    text: str, said: str
) -> None:
    # Since #862 the person's own form of the town is sent, not the model's rewrite.
    recipe, places, asked = _run(text, {"place": said, "days": 0}, "Київ")
    assert recipe == "weather"
    assert asked == 1
    assert places == [said], (text, places)


@pytest.mark.parametrize(
    ("text", "place"),
    [
        ("погода в Сумах", "Сумах"),
        ("погода в Рівному", "Рівному"),
        ("pogoda w Krakowie", "Krakowie"),
        ("weather in Nice", "Nice"),
        ("weather in Reading", "Reading"),
        ("погода у Львові у п'ятницю", "Львові"),
        ("pogoda w Krakowie w piątek", "Krakowie"),
    ],
)
def test_question_about_a_town_still_sends_the_town(text: str, place: str) -> None:
    _, places, _ = _run(text, {"place": place, "days": 0}, None)
    assert places == [place], (text, places)


def test_this_module_uses_no_network_libraries() -> None:
    from pathlib import Path

    source = Path(__file__).read_text(encoding="utf-8")
    for bad in ("url" + "lib.request", "ht" + "tpx", "req" + "uests", "soc" + "ket"):
        assert "import " + bad not in source
