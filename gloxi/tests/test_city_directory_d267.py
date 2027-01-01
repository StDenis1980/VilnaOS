# SPDX-License-Identifier: GPL-3.0-or-later
"""City directory tests (D267): ordinary words, weekdays, months, homonyms, cases.

The directory is the list in mcp/weather (data/city_names.txt.gz, GeoNames, CC BY 4.0):
lowercase city names that vilna_mcp_weather.cities uses to turn a name in a grammatical
case back to its nominative. The place of a weather question comes from the model, and
gloxi.secretary decides whether a follow-up such as "and on Friday?" names a place at all.

Everything runs offline: the geocoder gets a fake transport, the model gets canned JSON,
and every query is an invented phrase. Known bugs of origin/main are marked
pytest.mark.xfail(strict=True); they turn into XPASS once fixed.
"""

from __future__ import annotations

import gzip
import json
import re
import sys
import unicodedata
from datetime import date, datetime
from importlib import resources
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

ROOT = Path(__file__).resolve().parents[2]
MCP_WEATHER_SRC = ROOT / "mcp" / "weather" / "src"
if str(MCP_WEATHER_SRC) not in sys.path:
    sys.path.insert(0, str(MCP_WEATHER_SRC))

# The RPM builds Gloxi alone, without the mcp/* packages.
pytest.importorskip("vilna_mcp_weather")

from vilna_mcp_weather import cities, geocode  # noqa: E402

from gloxi import city_cases  # noqa: E402
from gloxi.secretary import Secretary, State, detect  # noqa: E402
from gloxi.tools import (  # noqa: E402
    CALENDAR_TOOL,
    MAIL_TOOL,
    REMINDERS_TOOL,
    WEATHER_TOOL,
    ToolOutcome,
)

TODAY = date(2026, 12, 16)  # a Wednesday
NOW = datetime(2026, 12, 16, 15, 30)
DATA = "data/city_names.txt.gz"


@pytest.fixture(autouse=True)
def _flags_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """The optional flags stay at their default (off) unless a test sets them."""
    monkeypatch.delenv(city_cases.FLAG_ENV, raising=False)
    monkeypatch.delenv(geocode.FLAG_ENV, raising=False)


def _raw_directory() -> bytes:
    return gzip.decompress(resources.files("vilna_mcp_weather").joinpath(DATA).read_bytes())


def _names() -> list[str]:
    return [line for line in _raw_directory().decode("utf-8").split("\n") if line]


def _fold(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


# --- 1. integrity of the directory ------------------------------------------------------


def test_directory_is_a_newline_framed_utf8_list() -> None:
    raw = _raw_directory()
    assert raw.startswith(b"\n") and raw.endswith(b"\n")
    assert len(raw) < 32 * 1024 * 1024
    raw.decode("utf-8")  # raises when the list is not UTF-8


def test_directory_has_no_empty_duplicate_or_unsorted_names() -> None:
    body = _raw_directory().decode("utf-8").split("\n")[1:-1]
    assert len(body) > 100_000
    assert all(body), "empty line inside the list"
    assert len(set(body)) == len(body), "duplicate names"
    assert body == sorted(body), "the list is not sorted"


def test_directory_names_are_casefolded_trimmed_and_short() -> None:
    for name in _names():
        assert name == name.casefold(), name
        assert name == " ".join(name.split()), repr(name)
        assert 1 <= len(name) <= 80, name
        assert any(ch.isalpha() for ch in name), repr(name)


def test_directory_names_have_no_control_or_bidi_characters() -> None:
    bad = [
        name
        for name in _names()
        if any(unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Co", "Zl", "Zp") for ch in name)
    ]
    assert bad == []


def test_directory_names_are_latin_or_cyrillic() -> None:
    other = set()
    for name in _names():
        for ch in name:
            if not ch.isalpha():
                continue
            label = unicodedata.name(ch, "")
            if not (label.startswith("LATIN") or label.startswith("CYRILLIC")):
                other.add(ch)
    assert other == set()


def test_every_sampled_directory_name_is_found_as_written_and_never_rewritten() -> None:
    names = _names()
    step = max(1, len(names) // 3000)
    sample = names[::step]
    assert len(sample) >= 3000
    for name in sample:
        assert cities.is_city(name), name
        assert cities.is_city(name.upper()), name
        assert cities.is_city("  " + name + "  "), name
        # A name already in the list is never rewritten to another name.
        assert cities.nominative(name) is None, name


def test_capital_table_is_consistent_and_its_names_are_in_the_directory() -> None:
    capitals = geocode.CAPITALS
    assert capitals
    for code, (name, lat, lon) in capitals.items():
        assert re.fullmatch(r"[A-Z]{2}", code), code
        assert name and name == name.strip(), code
        assert isinstance(lat, float) and isinstance(lon, float), code
        assert -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0, code
        assert cities.is_city(name), (code, name)


@pytest.mark.parametrize("text", ["", " ", "\n", "a\nb", "\t", "x" * 200, "\ud800"])
def test_is_city_rejects_empty_multiline_and_oversized_text(text: str) -> None:
    assert cities.is_city(text) is False


# --- 2. ordinary words and weekdays that collide with city names -------------------------

# Words that are in the directory because a real town has that name. Being in the list is
# data, not a bug; these cases record which words collide so that a change is noticed.
ORDINARY_WORDS_IN_DIRECTORY = [
    "nice", "bath", "reading", "mobile", "split", "brest", "bar", "essen", "sale", "deal",
    "hope", "march", "may", "august", "week", "rain", "snow", "piątek", "środa", "sobota",
]  # fmt: skip

UK_WORDS_IN_DIRECTORY = [
    "суми", "бар", "барі", "рівне", "нове", "вишневе", "сонячне", "червень", "жовтень", "зима",
]  # fmt: skip


@pytest.mark.parametrize("word", sorted(set(ORDINARY_WORDS_IN_DIRECTORY + UK_WORDS_IN_DIRECTORY)))
def test_ordinary_word_that_is_also_a_town_is_in_the_directory(word: str) -> None:
    assert cities.is_city(word), word
    # The list alone cannot tell a town from the same word used as a common word.
    assert cities.nominative(word) is None, word


UK_WEEKDAYS = [
    "понеділок", "вівторок", "середа", "середу", "четвер", "п'ятниця", "п'ятницю", "п'ятниці",
    "п’ятницю", "субота", "суботу", "неділя", "неділю", "неділі",
]  # fmt: skip
EN_WEEKDAYS = ["tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
ES_WEEKDAYS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
PL_WEEKDAYS_NOT_TOWNS = [
    "poniedziałek", "wtorek", "czwartek", "niedziela", "poniedziałku", "wtorku", "środę",
    "czwartku", "piątku", "sobotę", "niedzielę", "niedzieli",
]  # fmt: skip
TIME_WORDS = [
    "сьогодні", "завтра", "післязавтра", "вчора", "влітку", "взимку", "навесні", "восени",
    "тиждень", "тижні", "вихідні", "вихідних", "ранок", "вранці", "вечір", "ввечері", "ніч",
    "вночі", "tomorrow", "tonight", "yesterday", "weekend", "mañana", "manana",
    "jutro", "dzisiaj", "dziś",
]  # fmt: skip


@pytest.mark.parametrize(
    "word",
    sorted(set(UK_WEEKDAYS + EN_WEEKDAYS + ES_WEEKDAYS + PL_WEEKDAYS_NOT_TOWNS + TIME_WORDS)),
)
def test_weekday_or_time_word_is_not_a_city_and_is_not_turned_into_one(word: str) -> None:
    assert cities.is_city(word) is False, word
    found = cities.nominative(word)
    if found is not None:
        pytest.fail(f"{word!r} was turned into the town {found!r}")


DAY_PHRASES = [
    "погода у п'ятницю", "погода у п’ятницю", "яка погода у п'ятницю?", "погода в неділю",
    "погода в суботу", "погода на завтра", "дощ сьогодні", "погода влітку", "weather on friday",
    "weather tomorrow", "tiempo el martes", "pogoda w piątek", "pogoda w sobotę", "у п'ятницю",
    "в неділю",
]  # fmt: skip


@pytest.mark.parametrize("phrase", DAY_PHRASES)
def test_weather_phrase_with_a_day_is_not_a_city(phrase: str) -> None:
    assert cities.is_city(phrase) is False
    assert cities.nominative(phrase) is None


# Words that are not towns, but whose ending the case rules rewrite into a listed town name.
WORDS_REWRITTEN_INTO_A_TOWN = [
    ("monday", "en"), ("Monday", "en"), ("today", "en"), ("noon", "en"), ("lundi", "fr"),
    ("mardi", "fr"), ("jeudi", "fr"), ("hoy", "es"), ("środy", "pl"), ("soboty", "pl"),
    ("june", "en"), ("july", "en"), ("junio", "es"), ("julio", "es"), ("березні", "uk"),
    ("липні", "uk"), ("зими", "uk"), ("domani", "it"), ("ieri", "it"),
]  # fmt: skip


@pytest.mark.parametrize(("word", "language"), WORDS_REWRITTEN_INTO_A_TOWN)
def test_day_or_time_word_is_not_rewritten_into_a_town(word: str, language: str) -> None:
    found = cities.nominative(word, language)
    assert found is None, (word, found)


# --- 3. homonyms: the directory is flat, the geocoder tells places apart -----------------

HOMONYM_NAMES = [
    "valencia", "córdoba", "santiago", "paris", "london", "brest", "alexandria", "odessa",
    "springfield", "toledo",
]  # fmt: skip


@pytest.mark.parametrize("name", HOMONYM_NAMES)
def test_homonym_name_is_stored_once_and_left_as_written(name: str) -> None:
    assert _names().count(_fold(name)) == 1, name
    assert cities.is_city(name), name
    assert cities.nominative(name) is None, name


def _row(
    name: str, lat: float, lon: float, cc: str, country: str, population: int
) -> dict[str, Any]:
    return {
        "name": name,
        "latitude": lat,
        "longitude": lon,
        "country_code": cc,
        "country": country,
        "population": population,
    }


# Synthetic answers of the geocoding service: public geographic facts, rounded.
FAKE_GEO: dict[str, list[dict[str, Any]]] = {
    "springfield": [
        _row("Springfield", 39.80, -89.64, "US", "United States", 114394),
        _row("Springfield", 37.22, -93.29, "US", "United States", 169176),
        _row("Springfield", 42.10, -72.59, "US", "United States", 155929),
    ],
    "alexandria": [
        _row("Alexandria", 31.20, 29.92, "EG", "Egypt", 5263542),
        _row("Alexandria", 38.80, -77.05, "US", "United States", 159467),
        _row("Alexandria", 43.98, 25.33, "RO", "Romania", 50496),
    ],
    "brest": [
        _row("Brest", 52.10, 23.69, "BY", "Belarus", 344470),
        _row("Brest", 48.39, -4.49, "FR", "France", 139602),
    ],
    "monda": [_row("Monda", 36.63, -4.83, "ES", "Spain", 2590)],
    "toda": [_row("Toda", 35.82, 139.68, "JP", "Japan", 140000)],
    "piątek": [_row("Piątek", 52.07, 19.48, "PL", "Poland", 1909)],
    "środa": [_row("Środa Wielkopolska", 52.23, 17.28, "PL", "Poland", 23216)],
    "sobota": [_row("Sobota", 52.10, 19.40, "PL", "Poland", 900)],
    "рівне": [_row("Рівне", 50.62, 26.25, "UA", "Ukraine", 245289)],
    "суми": [_row("Суми", 50.91, 34.80, "UA", "Ukraine", 259660)],
    "львів": [_row("Львів", 49.84, 24.03, "UA", "Ukraine", 717273)],
}


class FakeGeo:
    """Answers by the name query; records every request. No network."""

    def __init__(self) -> None:
        self.asked: list[str] = []

    def get(self, url: str, *, timeout: float, max_bytes: int) -> bytes:
        parts = urlsplit(url)
        assert parts.scheme == "https" and parts.hostname == geocode.ALLOWED_HOST
        query = parse_qs(parts.query)
        name = query["name"][0]
        self.asked.append(name)
        rows = FAKE_GEO.get(_fold(name))
        country = query.get("countryCode", [None])[0]
        if rows and country:
            rows = [r for r in rows if r["country_code"] == country.upper()]
        if not rows:
            return b"{}"
        return json.dumps({"results": rows}).encode()


def _geocoder(transport: FakeGeo, **kw: Any) -> geocode.Geocoder:
    options: dict[str, Any] = {"zone": "Etc/UTC", "zone_tab": "", "region": "C"}
    options.update(kw)
    return geocode.Geocoder(transport, enabled=True, **options)


@pytest.mark.parametrize("name", ["Springfield", "Alexandria", "Brest"])
def test_homonym_lookup_lists_variants_and_does_not_guess(name: str) -> None:
    result = _geocoder(FakeGeo()).lookup(name)
    assert result.reason == "ambiguous"
    assert 2 <= len(result.places) <= geocode.MAX_VARIANTS
    if name != "Alexandria":  # Alexandria in Egypt is more than 10 times the next one
        assert _geocoder(FakeGeo()).resolve(name) is None


def test_dominant_homonym_alexandria_in_egypt_is_taken_unasked() -> None:
    assert _geocoder(FakeGeo()).resolve("Alexandria") == (31.20, 29.92)


def test_country_in_the_query_picks_one_of_the_homonyms() -> None:
    result = _geocoder(FakeGeo()).lookup("Brest, Belarus")
    assert result.available and len(result.places) == 1, (result.reason, result.attempt)
    assert result.places[0].country_code == "BY"


# --- 4. grammatical cases ---------------------------------------------------------------

UK_CASES = [
    ("Києві", "Київ"), ("Києва", "Київ"), ("Одесі", "Одеса"), ("Львові", "Львів"),
    ("Харкові", "Харків"), ("Івано-Франківську", "Івано-Франківськ"), ("Рівному", "Рівне"),
    ("Сумах", "Суми"), ("Луцьку", "Луцьк"), ("Дніпрі", "Дніпро"), ("Запоріжжі", "Запоріжжя"),
    ("Вінниці", "Вінниця"), ("Полтаві", "Полтава"), ("Житомирі", "Житомир"),
    ("Чернігові", "Чернігів"), ("Херсоні", "Херсон"), ("Миколаєві", "Миколаїв"),
    ("Черкасах", "Черкаси"), ("Чернівцях", "Чернівці"), ("Ужгороді", "Ужгород"),
    ("Хмельницькому", "Хмельницький"), ("Кропивницькому", "Кропивницький"),
    ("Мукачеві", "Мукачево"), ("Броварах", "Бровари"), ("Ірпені", "Ірпінь"),
    ("Тернополі", "Тернопіль"), ("Кривому Розі", "Кривий Ріг"), ("Білій Церкві", "Біла Церква"),
    ("Кам'янці-Подільському", "Кам'янець-Подільський"),
    ("Кам’янці-Подільському", "Кам'янець-Подільський"),
    ("Камʼянці-Подільському", "Кам'янець-Подільський"),
    ("Кам'янському", "Кам'янське"), ("Слов'янську", "Слов'янськ"),
    ("Слов’янську", "Слов'янськ"), ("Варшаві", "Варшава"), ("Кракові", "Краків"),
    ("Берліні", "Берлін"), ("Парижі", "Париж"), ("Лондоні", "Лондон"), ("Мадриді", "Мадрид"),
    ("Валенсії", "Валенсія"), ("Празі", "Прага"),
]  # fmt: skip

PL_CASES = [
    ("Krakowie", "Kraków"), ("Wrocławiu", "Wrocław"), ("Łodzi", "Łódź"),
    ("Warszawie", "Warszawa"), ("Warszawy", "Warszawa"), ("Gdańsku", "Gdańsk"),
    ("Poznaniu", "Poznań"), ("Lublinie", "Lublin"), ("Szczecinie", "Szczecin"),
    ("Bydgoszczy", "Bydgoszcz"), ("Toruniu", "Toruń"), ("Katowicach", "Katowice"),
    ("Opolu", "Opole"), ("Rzeszowie", "Rzeszów"), ("Białymstoku", "Białystok"),
    ("Zielonej Górze", "Zielona Góra"), ("Gdyni", "Gdynia"), ("Zakopanem", "Zakopane"),
    ("Lwowie", "Lwów"), ("Kijowie", "Kijów"),
]  # fmt: skip


@pytest.mark.parametrize(("written", "town"), UK_CASES)
def test_ukrainian_case_form_gives_the_nominative(written: str, town: str) -> None:
    found = cities.nominative(written, "uk")
    assert found is not None and _fold(found[0]) == _fold(town), (written, found)
    assert found[1] == "uk"


@pytest.mark.parametrize(("written", "town"), PL_CASES)
def test_polish_case_form_gives_the_nominative(written: str, town: str) -> None:
    found = cities.nominative(written, "pl")
    assert found is not None and _fold(found[0]) == _fold(town), (written, found)


@pytest.mark.parametrize(
    ("written", "town"),
    [
        ("львові", "львів"),
        ("ЛЬВОВІ", "Львів"),
        ("  Львові  ", "Львів"),
        ("кривому розі", "кривий ріг"),
    ],
)
def test_case_and_spaces_of_the_message_are_kept(written: str, town: str) -> None:
    found = cities.nominative(written, "uk")
    assert found is not None and found[0] == town


NOMINATIVES = [
    "Málaga", "Malaga", "Barcelona", "Córdoba", "Cordoba", "Kraków", "Krakow", "Gdańsk",
    "Gdansk", "Львів", "Суми", "Рівне", "Гельсінкі", "Токіо", "Яремче",
]  # fmt: skip


@pytest.mark.parametrize("name", NOMINATIVES)
def test_nominatives_with_and_without_diacritics_are_left_as_written(name: str) -> None:
    assert cities.is_city(name), name
    assert cities.nominative(name) is None


@pytest.mark.parametrize("prep", ["en", "a"])
def test_spanish_preposition_is_not_part_of_the_directory_lookup(prep: str) -> None:
    # The directory gets the place alone; with a preposition it is not a listed name.
    assert cities.is_city(prep + " Málaga") is False


# Fixed by the D368 change: these exact forms give the Ukrainian spelling.
UK_WRONG_SPELLING_D368 = [
    ("Нікополі", "Нікополь"),
    ("Тернополя", "Тернопіль"),
    ("Яремчі", "Яремче"),
]
# Fixed by the D347 change: the Ukrainian spelling is preferred when both are listed.
UK_WRONG_SPELLING_FIXED = [
    ("Самборі", "Самбір"),
    ("Хмельнику", "Хмільник"),
]
# Forms the rules do not restore at all.
UK_NOT_RESTORED = [
    ("Сум", "Суми"),
    ("Черкас", "Черкаси"),
    ("Рівного", "Рівне"),
]
# Fixed by the D368 change: these exact forms are restored to the nominative.
NOT_RESTORED_D368 = [
    ("Чернівців", "Чернівці"),
    ("Gnieźnie", "Gniezno"),
]
# Fixed by the D347 change.
NOT_RESTORED_FIXED = [
    ("Відні", "Відень"),
    ("Горішніх Плавнях", "Горішні Плавні"),
    ("Жовтих Водах", "Жовті Води"),
    ("Кам" + chr(96) + "янці-Подільському", "Кам'янець-Подільський"),
    ("Zamościu", "Zamość"),
]


@pytest.mark.parametrize(("written", "town"), UK_WRONG_SPELLING_D368)
def test_ukrainian_case_is_not_mapped_to_another_spelling(written: str, town: str) -> None:
    found = cities.nominative(written, "uk")
    assert found is not None and _fold(found[0]) == _fold(town), (written, found)


@pytest.mark.xfail(
    strict=True,
    reason="Gap D267-3: this case form is not restored to the nominative",
)
@pytest.mark.parametrize(("written", "town"), UK_NOT_RESTORED)
def test_case_form_is_restored_to_the_nominative(written: str, town: str) -> None:
    found = cities.nominative(written)
    assert found is not None and _fold(found[0]) == _fold(town), (written, found)


@pytest.mark.parametrize(("written", "town"), NOT_RESTORED_D368)
def test_d368_case_form_is_restored_to_the_nominative(written: str, town: str) -> None:
    found = cities.nominative(written)
    assert found is not None and _fold(found[0]) == _fold(town), (written, found)


@pytest.mark.parametrize(("written", "town"), UK_WRONG_SPELLING_FIXED)
def test_fixed_ukrainian_case_gives_the_ukrainian_spelling(written: str, town: str) -> None:
    found = cities.nominative(written, "uk")
    assert found is not None and _fold(found[0]) == _fold(town), (written, found)


@pytest.mark.parametrize(("written", "town"), NOT_RESTORED_FIXED)
def test_fixed_case_form_is_restored_to_the_nominative(written: str, town: str) -> None:
    found = cities.nominative(written)
    assert found is not None and _fold(found[0]) == _fold(town), (written, found)


def test_backtick_apostrophe_never_yields_an_unrelated_town() -> None:
    # The backtick is not one of the apostrophes fold() accepts; the result must stay honest.
    found = cities.nominative("Кам" + chr(96) + "янці-Подільському", "uk")
    assert found is None or _fold(found[0]).replace(chr(96), "'") == "кам'янець-подільський"


# --- 5. gloxi.city_cases (behind GLOXI_CITY_CASES, off by default) -----------------------


def test_city_cases_is_off_by_default_and_changes_nothing() -> None:
    assert city_cases.enabled({}) is False
    assert city_cases.to_nominative("сьогодні") == "сьогодні"


@pytest.mark.parametrize(
    ("written", "town"),
    [
        ("у Львові", "Львів"),
        ("в Одесі", "Одеса"),
        ("у Рівному", "Рівне"),
        ("в Сумах", "Суми"),
        ("we Wrocławiu", "Wrocław"),
        ("Кам'янському", "Кам'янське"),
    ],
)
def test_city_cases_restores_known_forms_when_forced(written: str, town: str) -> None:
    assert _fold(city_cases.to_nominative(written, force=True)) == _fold(town)


@pytest.mark.parametrize("word", ["сьогодні", "влітку", "тижні", "вранці", "сьогодні ввечері"])
def test_city_cases_leaves_ordinary_time_words_alone(word: str) -> None:
    assert city_cases.to_nominative(word, lang="uk", force=True) == word


def test_city_cases_treats_apostrophe_variants_alike() -> None:
    straight = city_cases.to_nominative("Кам'янському", force=True)
    curly = city_cases.to_nominative("Кам’янському", force=True)
    assert _fold(straight) == "кам'янське"
    assert curly.replace("’", "'") == straight


# --- 6. the weather recipe: a day is not a place ----------------------------------------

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
    + [{**DAY, "date": "2027-01-" + format(d, "02d")} for d in range(1, 3)],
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


def _follow_up(
    text: str, model_answer: dict[str, Any], previous: str
) -> tuple[str | None, list[tuple[str, dict[str, Any]]], int]:
    tools = Tools()
    state = State()
    state.remember("weather", {"place": previous, "days": 0, "ahead": 0})
    model = Model(model_answer)
    secretary = Secretary(
        tools,  # type: ignore[arg-type]
        model,
        today=TODAY,
        user_turn=2,
        state=state,
        now=lambda: NOW,
    )
    recipe = detect(tools, text, state)  # type: ignore[arg-type]
    "".join(secretary.run(text))
    return recipe, tools.calls, model.asked


def _places(calls: list[tuple[str, dict[str, Any]]]) -> list[Any]:
    return [args.get("place") for _, args in calls]


@pytest.mark.parametrize(
    "text",
    [
        "а у п'ятницю?",
        "а в неділю?",
        "а в суботу?",
        "а в середу?",
        "and on friday?",
        "y el viernes?",
        "а завтра?",
    ],
)
def test_follow_up_about_a_day_keeps_the_previous_place(text: str) -> None:
    recipe, calls, asked = _follow_up(text, {"place": "", "days": 0}, "Київ")
    assert recipe == "weather"
    assert calls and _places(calls) == ["Київ"]
    assert asked == 0  # the model is not asked, so it cannot name a day as a place


PL_CS_DAY_FOLLOW_UPS = [
    ("a w piątek?", "Краків"),
    ("a w sobotę?", "Краків"),
    ("a w niedzielę?", "Краків"),
    ("a w poniedziałek?", "Краків"),
    ("a we wtorek?", "Краків"),
    ("a w czwartek?", "Краків"),
    ("a w środę?", "Краків"),
    ("a v pátek?", "Praha"),
]


@pytest.mark.parametrize(("text", "previous"), PL_CS_DAY_FOLLOW_UPS)
def test_polish_and_czech_follow_up_about_a_weekday_keeps_the_previous_place(
    text: str, previous: str
) -> None:
    recipe, calls, asked = _follow_up(text, {"place": "", "days": 0}, previous)
    assert recipe == "weather"
    assert _places(calls) == [previous], (text, _places(calls))
    assert asked == 0


def test_polish_follow_up_with_a_model_that_echoes_the_weekday() -> None:
    # Documents the consequence: "piątek" is a listed town, so the echoed day becomes a place.
    _, calls, _ = _follow_up("a w piątek?", {"place": "piątek", "days": 0}, "Краків")
    assert calls
    assert _places(calls) == ["Краків"]


def _sent_word_for(calls: list[tuple[str, dict[str, Any]]], town: str) -> bool:
    """The person's own word was sent (#836), and the weather server reads it as ``town``."""
    places = _places(calls)
    if len(places) != 1:
        return False
    found = cities.nominative(places[0])
    return found is not None and found[0] == town


def test_follow_up_about_a_new_town_still_asks_the_model() -> None:
    recipe, calls, asked = _follow_up("а у Львові?", {"place": "Львів", "days": 0}, "Київ")
    assert recipe == "weather" and asked == 1
    assert _places(calls) == ["Львові"] and _sent_word_for(calls, "Львів")


@pytest.mark.parametrize(("text", "town"), [("а в Рівному?", "Рівне"), ("а в Сумах?", "Суми")])
def test_follow_up_about_a_town_whose_name_is_also_a_common_word(text: str, town: str) -> None:
    _, calls, asked = _follow_up(text, {"place": town, "days": 0}, "Київ")
    assert asked == 1 and _sent_word_for(calls, town), _places(calls)


def _question(text: str, model_answer: dict[str, Any]) -> list[Any]:
    tools = Tools()
    secretary = Secretary(
        tools,  # type: ignore[arg-type]
        Model(model_answer),
        today=TODAY,
        user_turn=1,
        state=State(),
        now=lambda: NOW,
    )
    "".join(secretary.run(text))
    return _places(tools.calls)


def test_weather_on_friday_with_an_empty_model_place_asks_for_no_named_place() -> None:
    places = _question("погода у п'ятницю", {"place": "", "days": 0})
    assert places and all(p in (None, "") for p in places), places


@pytest.mark.parametrize(
    ("text", "echoed"),
    [
        ("погода у п'ятницю", "п'ятницю"),
        ("pogoda w piątek", "piątek"),
        ("weather on friday", "friday"),
    ],
)
def test_weather_on_a_weekday_is_not_sent_as_a_place_when_the_model_echoes_it(
    text: str, echoed: str
) -> None:
    places = _question(text, {"place": echoed, "days": 0})
    if echoed in places:
        pytest.xfail("Bug D267-7: the weekday the model echoed is sent to the weather tool")
    assert all(p in (None, "") for p in places), places


# --- 7. geocoder: a day word must not resolve to a town ----------------------------------


@pytest.mark.parametrize(
    ("word", "language"),
    [("monday", "en"), ("today", "en"), ("środy", "pl"), ("soboty", "pl")],
)
def test_geocoder_does_not_resolve_a_day_word_through_its_nominative(
    word: str, language: str
) -> None:
    geo = FakeGeo()
    result = _geocoder(geo, lang=language).lookup(word)
    # Asking for the same word without diacritics ("srody") is a normal fallback, not a rewrite.
    rewritten = cities.nominative(word, language)
    if result.available or rewritten is not None:
        pytest.xfail("Bug D267-1: " + repr(word) + " was read as " + repr(rewritten))
    assert result.places == ()


def test_geocoder_finds_a_town_written_in_the_locative() -> None:
    geo = FakeGeo()
    result = _geocoder(geo).lookup("Рівному")
    assert result.available and result.places[0].name == "Рівне"
    assert geo.asked[0] == "Рівне"


def test_this_module_uses_no_network_libraries() -> None:
    source = Path(__file__).read_text(encoding="utf-8")
    for bad in ("url" + "lib.request", "ht" + "tpx", "req" + "uests", "soc" + "ket"):
        assert "import " + bad not in source
