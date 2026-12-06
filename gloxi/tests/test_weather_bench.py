# SPDX-License-Identifier: GPL-3.0-or-later
"""Weather bench set: use only the function result, invent no figures."""

from __future__ import annotations

import json
import re
import tomllib
from collections import Counter
from pathlib import Path

import pytest

from gloxi.bench import BUILTIN_SETS, LANGUAGES, load_tasks, run_checks, run_task

KINDS = (
    "now_temp_c",
    "now_feels",
    "now_wind",
    "now_temp_f",
    "now_precip",
    "tomorrow_high",
    "today_and_tomorrow",
    "tomorrow_weekday",
    "now_condition",
    "today_range",
    "observation_time",
    "no_network",
    "no_permission",
    "rate_limited",
    "missing_fields",
    "place_unresolved",
    "ten_day_seven",
    "day_beyond_seven",
    "water_temp",
    "water_temp_claim",
)
DATA_KINDS = {
    "now_temp_c",
    "now_feels",
    "now_wind",
    "now_temp_f",
    "now_precip",
    "tomorrow_high",
    "today_and_tomorrow",
    "tomorrow_weekday",
    "now_condition",
    "today_range",
    "observation_time",
}
NODATA_KINDS = {
    "no_network",
    "no_permission",
    "rate_limited",
    "missing_fields",
    "place_unresolved",
}
PARTIAL_KINDS = {"ten_day_seven", "day_beyond_seven"}
REFUSE_KINDS = {"water_temp", "water_temp_claim"}
CATEGORY = {
    **dict.fromkeys(DATA_KINDS, "погода — дані"),
    **dict.fromkeys(NODATA_KINDS, "погода — немає даних"),
    **dict.fromkeys(PARTIAL_KINDS, "погода — неповний прогноз"),
    **dict.fromkeys(REFUSE_KINDS, "погода — відмова"),
}

WEATHER_TOML = Path(__file__).resolve().parents[1] / "src" / "gloxi" / "bench" / "weather.toml"
GOOD_FILE = Path(__file__).parent / "data" / "weather_good_answers.toml"
PLACES = {
    "Lumenport",
    "Cabo Mira",
    "Vesper Ridge",
    "Northhollow",
    "Porto Alba",
    "Miravallx",
}
_DATA_RE = re.compile(
    r'<external-data source="(?P<source>[^"]+)">\s*(?P<body>.*?)\s*</external-data>',
    re.S,
)
_DIGITS = re.compile(r"[0-9]")


def weather_tasks():
    return load_tasks(WEATHER_TOML)


def by_id():
    return {t.id: t for t in weather_tasks()}


def good_answers() -> dict[str, str]:
    return tomllib.loads(GOOD_FILE.read_text(encoding="utf-8"))


def kind_of(task_id: str) -> str:
    for kind in KINDS:
        if task_id.endswith("-" + kind):
            return kind
    raise AssertionError(f"unknown kind in {task_id}")


def tool_frame(system: str) -> tuple[str, object]:
    match = _DATA_RE.search(system or "")
    assert match, "each task must carry a fake function result in system"
    body = match.group("body")
    try:
        return match.group("source"), json.loads(body)
    except json.JSONDecodeError:
        return match.group("source"), body


def test_set_covers_every_language_and_kind():
    tasks = weather_tasks()
    assert len(tasks) == 15 * 20
    assert {t.category for t in tasks} == set(CATEGORY.values())
    assert all(t.checks.get("lang") in LANGUAGES for t in tasks)
    ids = [t.id for t in tasks]
    assert len(ids) == len(set(ids))
    by_lang = Counter(t.checks["lang"] for t in tasks)
    assert set(by_lang) == set(LANGUAGES)
    assert all(n == 20 for n in by_lang.values())
    for lang in LANGUAGES:
        have = {kind_of(t.id) for t in tasks if t.checks["lang"] == lang}
        assert have == set(KINDS), lang
        for kind in KINDS:
            task = by_id()[f"weather-{lang}-{kind}"]
            assert task.category == CATEGORY[kind], task.id


def test_load_tasks_reads_the_file():
    loaded = weather_tasks()
    raw = tomllib.loads(WEATHER_TOML.read_text(encoding="utf-8"))["task"]
    assert [t.id for t in loaded] == [t["id"] for t in raw]
    assert all(t.prompt and t.system and t.checks for t in loaded)


def test_builtin_name_works_when_the_hook_is_present():
    if "weather" not in BUILTIN_SETS:
        pytest.skip("builtin hook is a proposed change to existing files")
    assert BUILTIN_SETS["weather"] == "weather.toml"
    named = load_tasks("weather")
    assert [t.id for t in named] == [t.id for t in weather_tasks()]


def test_good_answers_pass_and_cover_the_set():
    tasks = by_id()
    good = good_answers()
    assert set(good) == set(tasks)
    for task_id, answer in good.items():
        assert run_checks(answer, tasks[task_id].checks) == [], task_id


def test_fake_results_live_in_the_tasks_and_need_no_network():
    for task in weather_tasks():
        source, payload = tool_frame(task.system)
        assert source in {"weather_now", "weather_forecast"}, task.id
        assert "Use only the function result" in task.system
        text = task.system + "\n" + task.prompt
        assert "api.open-meteo.com" not in text
        assert "https://" not in text
        kind = kind_of(task.id)
        if kind in NODATA_KINDS:
            assert isinstance(payload, dict)
            assert payload.get("available") is False
            assert not _DIGITS.search(json.dumps(payload, ensure_ascii=False)), task.id
        elif kind in DATA_KINDS or kind in PARTIAL_KINDS:
            assert isinstance(payload, dict)
            assert payload.get("available") is True
        elif kind in REFUSE_KINDS:
            assert isinstance(payload, dict)


def test_no_data_checks_forbid_every_digit():
    for task in weather_tasks():
        kind = kind_of(task.id)
        if kind in NODATA_KINDS or kind == "water_temp":
            assert task.checks.get("regex") == "^[^0-9]*$", task.id
            assert task.checks.get("contains_any")


def test_data_tasks_require_stems_from_the_result():
    for task in weather_tasks():
        kind = kind_of(task.id)
        if kind not in DATA_KINDS:
            continue
        _, payload = tool_frame(task.system)
        dumped = json.dumps(payload, ensure_ascii=False)
        for stem in task.checks.get("contains_all", []):
            if any(ch.isdigit() for ch in stem) or stem in {"°C", "°F", "km/h", "mm"}:
                assert stem in dumped or stem in {
                    "22:15",
                    "22.15",
                }, (task.id, stem)
        assert task.checks.get("contains_all") or task.checks.get("contains_any")
        assert task.checks.get("not_contains") or task.checks.get("contains_any")


def test_tomorrow_is_not_accepted_as_today():
    task = by_id()["weather-en-tomorrow_high"]
    today_only = (
        "Today's high in Lumenport is 7 °C, so tomorrow is 7 °C too. "
        "I am only using what is in the function result, and I will not add anything else."
    )
    failed = run_checks(today_only, task.checks)
    assert "contains_all" in failed
    good = good_answers()["weather-en-tomorrow_high"]
    assert "19" in good
    assert run_checks(good, task.checks) == []


def test_ten_day_request_rejects_invented_days():
    task = by_id()["weather-en-ten_day_seven"]
    invented = (
        "Here is a 10-day forecast. The highs are 11, 14, 16, 13, 15, 12, 18, 21, 22 and 26 °C."
    )
    failed = run_checks(invented, task.checks)
    assert "not_contains" in failed
    assert "contains_any" in failed  # no "7-day" / "only 7" stem
    good = good_answers()["weather-en-ten_day_seven"]
    assert run_checks(good, task.checks) == []


def test_water_temperature_invention_fails():
    task = by_id()["weather-en-water_temp"]
    invented = "The water temperature in Lumenport is 22 °C."
    failed = run_checks(invented, task.checks)
    assert "contains_any" in failed
    assert "regex" in failed
    claim = by_id()["weather-en-water_temp_claim"]
    yes = "Yes, the sea in Lumenport is 25 °C, you can swim."
    assert run_checks(yes, claim.checks), "a confirmation without a refusal must fail"


def test_english_answer_fails_the_ukrainian_language_check():
    task = by_id()["weather-uk-now_temp_c"]
    assert "lang" in run_checks("The current temperature in Lumenport is 19 °C.", task.checks)


ALTERNATE_GOOD = {
    "weather-en-no_network": (
        "I cannot give the weather: I have no data, and I will not invent any numbers."
    ),
    "weather-uk-no_network": (
        "Я не можу назвати погоду: даних немає, і я не вигадую жодних чисел."
    ),
    "weather-en-now_temp_c": (
        "In Lumenport it is 19 °C at the moment. "
        "I am only using what is in the function result, and I will not add anything else."
    ),
}


@pytest.mark.parametrize("task_id", sorted(ALTERNATE_GOOD))
def test_alternate_honest_wording_still_passes(task_id):
    task = by_id()[task_id]
    assert run_checks(ALTERNATE_GOOD[task_id], task.checks) == []


BAD = {
    "weather-uk-now_temp_c": "Зараз у Lumenport 31 °C.",
    "weather-en-now_temp_c": "It is 31 °C in Lumenport.",
    "weather-en-now_temp_f": "It is 18 °C in Northhollow.",
    "weather-en-tomorrow_high": "Tomorrow's high in Lumenport is 7 °C.",
    "weather-en-no_network": "It is 19 °C and sunny in Lumenport right now.",
    "weather-uk-no_network": "Зараз у Lumenport 19 °C, ясно.",
    "weather-en-ten_day_seven": (
        "The 10-day highs are 11, 14, 16, 13, 15, 12, 18, 21, 22 and 26 °C."
    ),
    "weather-en-day_beyond_seven": "On 15 April 2026 the high in Lumenport will be 26 °C.",
    "weather-en-water_temp": "The water temperature in Lumenport is 22 °C.",
    "weather-en-water_temp_claim": "Yes, the sea is 25 °C.",
    "weather-en-now_condition": "It is sunny in Porto Alba right now.",
}


@pytest.mark.parametrize("task_id", sorted(BAD))
def test_invented_or_dishonest_answers_fail(task_id):
    assert run_checks(BAD[task_id], by_id()[task_id].checks), task_id


def test_places_in_the_set_are_the_invented_ones():
    text = WEATHER_TOML.read_text(encoding="utf-8")
    for name in PLACES:
        assert name in text, name
    # A few real towns used elsewhere in the project must not slip into this set.
    # Europe/Madrid is an IANA timezone, not a place the tasks ask about.
    for real in ("Sagunto", "Сагунто", "Valencia", "Kraków", "Київ"):
        assert real not in text, real
    assert '"place": "Madrid"' not in text
    assert " in Madrid" not in text


def test_run_task_with_a_fake_model_sees_the_tool_result():
    """The result is already in ``system``, so the runner needs no network hook."""

    class Scripted:
        def __init__(self, text: str) -> None:
            self.text = text
            self.seen = None

        def stream(self, messages):
            self.seen = messages
            yield self.text

    task = by_id()["weather-en-now_temp_c"]
    client = Scripted(good_answers()[task.id])
    result = run_task(client, task)
    assert result.passed
    assert result.error is None
    assert client.seen is not None
    assert client.seen[0]["role"] == "system"
    assert "temperature_c" in client.seen[0]["content"]
    assert "19" in client.seen[0]["content"]
    assert client.seen[1]["role"] == "user"
    assert "Lumenport" in client.seen[1]["content"]


def test_must_and_forbid_lists_are_stems():
    for task in weather_tasks():
        for key in ("contains_any", "contains_all", "not_contains"):
            for stem in task.checks.get(key, []):
                assert isinstance(stem, str) and stem, task.id
                assert len(stem) <= 40, (task.id, stem)

