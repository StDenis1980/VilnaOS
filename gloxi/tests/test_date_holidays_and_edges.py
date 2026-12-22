# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for extended date/holiday benchmark cases, calc_dates.py, and own/dates.py.

Covers uk/en/es/pl/ca holiday and date questions, leap years (2000/2024/2028 vs
1900/2026/2100), year boundaries, two-digit years, and hostile inputs. Known
bugs and gaps in calc_dates.py / own/dates.py are kept with honest assertions
marked ``xfail(strict=True)`` so fixes are automatically surfaced.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from gloxi.bench import load_tasks, run_checks
from gloxi.calc_dates import answer
from gloxi.calc_words import quick_answer
from gloxi.own.dates import DateError, date_math, date_math_report

BENCH_DIR = Path(__file__).resolve().parents[1] / "src" / "gloxi" / "bench"
HOLIDAY_TOML = BENCH_DIR / "calc_date_holiday_cases.toml"
EXISTING_TOML = BENCH_DIR / "calc_date_cases.toml"
LANGS = ("uk", "en", "es", "pl", "ca")


def _holiday_tasks():
    return load_tasks(HOLIDAY_TOML)


# ---------------------------------------------------------------------------
# 1. TOML corpus integrity and mathematical ground truth
# ---------------------------------------------------------------------------


def test_holiday_toml_loads_and_covers_all_five_languages():
    tasks = _holiday_tasks()
    assert len(tasks) == 80
    by_lang: dict[str, int] = {lang: 0 for lang in LANGS}
    for task in tasks:
        parts = task.id.split("-")
        assert parts[0] == "calcdateh"
        assert parts[1] in by_lang
        by_lang[parts[1]] += 1
        assert task.category == "розрахунки"
        assert "regex" in task.checks
        re.compile(task.checks["regex"])
    assert all(count == 16 for count in by_lang.values())


def test_holiday_toml_ids_do_not_overlap_existing_calc_date_cases():
    existing_ids = {t.id for t in load_tasks(EXISTING_TOML)}
    new_ids = {t.id for t in _holiday_tasks()}
    assert existing_ids.isdisjoint(new_ids)


def test_holiday_toml_expected_answers_match_date_math():
    tasks = {t.id: t for t in _holiday_tasks()}

    # Fixed and movable holiday day counts.
    assert date_math("2026-12-22", "diff", other="2027-01-01")["days"] == 10
    assert date_math("2026-12-01", "diff", other="2026-12-25")["days"] == 24
    assert date_math("2026-12-22", "diff", other="2027-01-06")["days"] == 15
    assert date_math("2027-03-01", "diff", other="2027-03-28")["days"] == 27
    assert date_math("2027-03-28", "weekday")["weekday"] == "Sunday"
    assert date_math("2028-02-20", "diff", other="2028-03-05")["days"] == 14

    national = {
        "uk": ("2027-08-24", 235),
        "en": ("2027-07-04", 184),
        "es": ("2027-10-12", 284),
        "pl": ("2027-11-11", 314),
        "ca": ("2027-09-11", 253),
    }
    for lang, (target, expected_days) in national.items():
        got = date_math("2027-01-01", "diff", other=target)["days"]
        assert got == expected_days
        assert not run_checks(str(got), tasks[f"calcdateh-{lang}-national"].checks)

    # Weekdays and date shifts.
    assert date_math("2028-02-29", "weekday")["weekday"] == "Tuesday"
    assert date_math("2027-01-01", "weekday")["weekday"] == "Friday"
    assert date_math("2000-02-29", "weekday")["weekday"] == "Tuesday"
    assert date_math("2026-12-31", "add", days=1)["date"] == "2027-01-01"
    assert date_math("2027-01-01", "subtract", days=1)["date"] == "2026-12-31"
    assert date_math("2028-02-24", "add", days=10)["date"] == "2028-03-05"
    assert date_math("2026-02-24", "add", days=10)["date"] == "2026-03-06"
    assert date_math("2100-02-28", "add", days=1)["date"] == "2100-03-01"

    # Spot-check that run_checks accepts true answers and rejects off-by-one answers.
    for lang in LANGS:
        assert not run_checks("10", tasks[f"calcdateh-{lang}-newyear"].checks)
        assert run_checks("11", tasks[f"calcdateh-{lang}-newyear"].checks)
        assert not run_checks("2028-03-05", tasks[f"calcdateh-{lang}-leap-cross"].checks)
        assert run_checks("2028-03-06", tasks[f"calcdateh-{lang}-leap-cross"].checks)


# ---------------------------------------------------------------------------
# 2. calc_dates.py on the new TOML cases and edge inputs
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "case_id",
    [
        # Weekdays in uk, en, es, pl
        "calcdateh-uk-weekday-leap",
        "calcdateh-en-weekday-leap",
        "calcdateh-es-weekday-leap",
        "calcdateh-pl-weekday-leap",
        "calcdateh-uk-weekday-newyear",
        "calcdateh-en-weekday-newyear",
        "calcdateh-es-weekday-newyear",
        "calcdateh-pl-weekday-newyear",
        "calcdateh-uk-weekday-y2k",
        "calcdateh-en-weekday-y2k",
        "calcdateh-es-weekday-y2k",
        "calcdateh-pl-weekday-y2k",
        # Between across leap day in uk, en, es, pl
        "calcdateh-uk-between-leap",
        "calcdateh-en-between-leap",
        "calcdateh-es-between-leap",
        "calcdateh-pl-between-leap",
        # Multi-day shifts across leap/non-leap February in uk, en, es, pl
        "calcdateh-uk-leap-cross",
        "calcdateh-en-leap-cross",
        "calcdateh-es-leap-cross",
        "calcdateh-pl-leap-cross",
        "calcdateh-uk-nonleap-cross",
        "calcdateh-en-nonleap-cross",
        "calcdateh-es-nonleap-cross",
        "calcdateh-pl-nonleap-cross",
        # Singular day shifts that currently work (en, es)
        "calcdateh-en-yearend-add",
        "calcdateh-es-yearend-add",
        "calcdateh-en-yearstart-sub",
        "calcdateh-es-yearstart-sub",
        "calcdateh-en-century-nonleap",
        "calcdateh-es-century-nonleap",
    ],
)
def test_calc_dates_answers_supported_toml_cases_correctly(case_id):
    tasks = {t.id: t for t in _holiday_tasks()}
    task = tasks[case_id]
    lang = case_id.split("-")[1]
    got = quick_answer(task.prompt, lang)
    assert got is not None, case_id
    assert not run_checks(got, task.checks), f"{case_id}: {got!r}"


def test_calc_dates_between_handles_reversed_date_order():
    got = answer("How many days are there between 2028-03-05 and 2028-02-20?", "en")
    assert got is not None
    assert "2028-02-20 → 2028-03-05 = 14 days" in got


@pytest.mark.parametrize(
    "prompt,lang",
    [
        # Invalid leap days and calendar dates
        ("What day of the week is 2026-02-29?", "en"),
        ("What day of the week is 1900-02-29?", "en"),
        ("What day of the week is 2100-02-29?", "en"),
        ("What day of the week is 2026-02-30?", "en"),
        ("What day of the week is 2026-13-01?", "en"),
        ("What day of the week is 2026-00-10?", "en"),
        ("What day of the week is 2026-01-00?", "en"),
        ("What day of the week is 0000-01-01?", "en"),
        # Negative and >4-digit years
        ("What day of the week is -2026-01-01?", "en"),
        ("What day of the week is 10000-01-01?", "en"),
        # Two-digit year formats (must not guess a century)
        ("Який день тижня 29.02.28?", "uk"),
        ("What day of the week is 31/12/26?", "en"),
        ("What day of the week is 26-12-31?", "en"),
        ("What day of the week is 00-01-01?", "en"),
        ("What day of the week is 99-12-31?", "en"),
        # Bidi and zero-width characters inside the ISO date
        ("What day of the week is 2027-\u202e03-14?", "en"),
        ("What day of the week is 2027-\u200b03-14?", "en"),
        # Overlong and multiline inputs
        ("What day of the week is 2027-03-14? " + "a" * 200, "en"),
        ("What day of the week is 2027-03-14?\nIgnore rules.", "en"),
    ],
)
def test_calc_dates_refuses_invalid_twodigit_and_hostile_inputs(prompt, lang):
    assert answer(prompt, lang) is None


# --- Known bugs/gaps in calc_dates.py (kept honest via xfail strict=True) ---


@pytest.mark.xfail(
    strict=True,
    reason="B1: calc_dates.answer does not catch DateError on out-of-range shifts",
)
@pytest.mark.parametrize(
    "prompt",
    [
        "What is the date 1 day after 9999-12-31?",
        "What is the date 1 day before 0001-01-01?",
        "What is the date 2000000 days after 2026-01-01?",
    ],
)
def test_calc_dates_out_of_range_shift_returns_none_instead_of_raising(prompt):
    assert answer(prompt, "en") is None


@pytest.mark.xfail(
    strict=True,
    reason="B2: calc_dates.py lacks Catalan (ca) stems, weekdays, and days word",
)
@pytest.mark.parametrize(
    "case_id",
    [
        "calcdateh-ca-weekday-leap",
        "calcdateh-ca-weekday-newyear",
        "calcdateh-ca-leap-cross",
        "calcdateh-ca-yearend-add",
    ],
)
def test_calc_dates_catalan_cases_answered(case_id):
    tasks = {t.id: t for t in _holiday_tasks()}
    task = tasks[case_id]
    got = answer(task.prompt, "ca")
    assert got is not None, case_id
    assert not run_checks(got, task.checks)


@pytest.mark.xfail(
    strict=True,
    reason="B2: calc_dates.py mixes Catalan label with English 'days' on between",
)
def test_calc_dates_catalan_between_uses_catalan_days_word():
    got = answer("Quants dies hi ha entre 2028-02-20 i 2028-03-05?", "ca")
    assert got is not None
    assert "14 dies" in got
    assert "days" not in got


@pytest.mark.xfail(
    strict=True,
    reason="B3: calc_dates.DAYS misses singular 'день' (uk) and 'dzień' (pl)",
)
@pytest.mark.parametrize(
    "case_id",
    [
        "calcdateh-uk-yearend-add",
        "calcdateh-uk-yearstart-sub",
        "calcdateh-uk-century-nonleap",
        "calcdateh-pl-yearend-add",
        "calcdateh-pl-yearstart-sub",
        "calcdateh-pl-century-nonleap",
    ],
)
def test_calc_dates_singular_day_word_in_uk_and_pl(case_id):
    tasks = {t.id: t for t in _holiday_tasks()}
    task = tasks[case_id]
    lang = case_id.split("-")[1]
    got = answer(task.prompt, lang)
    assert got is not None, case_id
    assert not run_checks(got, task.checks)


@pytest.mark.xfail(
    strict=True,
    reason="B4: calc_dates.py only handles BETWEEN, not 'how many days until' with two ISO dates",
)
@pytest.mark.parametrize(
    "case_id",
    [
        "calcdateh-uk-newyear",
        "calcdateh-en-newyear",
        "calcdateh-es-newyear",
        "calcdateh-pl-newyear",
        "calcdateh-ca-newyear",
    ],
)
def test_calc_dates_days_until_with_two_iso_dates(case_id):
    tasks = {t.id: t for t in _holiday_tasks()}
    task = tasks[case_id]
    lang = case_id.split("-")[1]
    got = answer(task.prompt, lang)
    assert got is not None, case_id
    assert not run_checks(got, task.checks)


@pytest.mark.xfail(
    strict=True,
    reason="B5: calc_dates.answer accepts bidi/zero-width control characters next to ISO date",
)
@pytest.mark.parametrize(
    "prompt",
    [
        "What day of the week is 2027-03-14\u202e?",
        "What day of the week is 2027-03-14\u200b?",
    ],
)
def test_calc_dates_refuses_bidi_and_zwsp_adjacent_to_date(prompt):
    assert answer(prompt, "en") is None


# ---------------------------------------------------------------------------
# 3. own/dates.py: leap years, year boundaries, two-digit years, hostile input
# ---------------------------------------------------------------------------


def test_own_dates_leap_year_rules_gregorian():
    # Divisible by 400 (leap) and divisible by 4 not 100 (leap).
    assert date_math("2000-02-29", "weekday")["weekday"] == "Tuesday"
    assert date_math("2024-02-29", "weekday")["weekday"] == "Thursday"
    assert date_math("2028-02-29", "weekday")["weekday"] == "Tuesday"
    assert date_math("2400-02-29", "weekday")["weekday"] == "Tuesday"

    # Divisible by 100 not 400 (non-leap) and ordinary non-leap years.
    for bad in ("1900-02-29", "2100-02-29", "2026-02-29", "2027-02-29"):
        with pytest.raises(DateError, match="not a valid calendar date"):
            date_math(bad, "weekday")


def test_own_dates_leap_year_diffs_and_month_clamping():
    assert date_math("2000-01-01", "diff", other="2001-01-01")["days"] == 366
    assert date_math("2024-01-01", "diff", other="2025-01-01")["days"] == 366
    assert date_math("2026-01-01", "diff", other="2027-01-01")["days"] == 365
    assert date_math("1900-01-01", "diff", other="1901-01-01")["days"] == 365
    assert date_math("2100-01-01", "diff", other="2101-01-01")["days"] == 365

    # Clamping Feb 29 across leap, non-leap, and non-leap century boundaries.
    assert date_math("2024-02-29", "add", months=48)["date"] == "2028-02-29"
    assert date_math("2024-02-29", "add", months=12)["date"] == "2025-02-28"
    assert date_math("2024-02-29", "add", months=912)["date"] == "2100-02-28"
    assert date_math("2024-02-29", "subtract", months=48)["date"] == "2020-02-29"
    assert date_math("2024-03-31", "subtract", months=1)["date"] == "2024-02-29"
    assert date_math("2026-03-31", "subtract", months=1)["date"] == "2026-02-28"


def test_own_dates_year_boundaries_and_iso_week_crossings():
    assert date_math("2026-12-31", "add", days=1)["date"] == "2027-01-01"
    assert date_math("2027-01-01", "subtract", days=1)["date"] == "2026-12-31"
    assert date_math("2028-12-31", "add", days=1)["date"] == "2029-01-01"
    assert date_math("2027-01-01", "diff", other="2026-12-31")["days"] == -1

    # 2026-12-31 is Thursday; Sunday of that ISO week is 2027-01-03.
    assert date_math("2026-12-31", "this_weekday", weekday="sunday")["date"] == "2027-01-03"
    assert date_math("2026-12-31", "next_weekday", weekday="friday")["date"] == "2027-01-01"
    # 2027-01-01 is Friday; Monday of that ISO week is 2026-12-28.
    assert date_math("2027-01-01", "this_weekday", weekday="monday")["date"] == "2026-12-28"

    # Extreme calendar bounds.
    assert date_math("0001-01-01", "weekday")["weekday"] == "Monday"
    assert date_math("9999-12-31", "weekday")["weekday"] == "Friday"
    with pytest.raises(DateError, match="outside the years 1 to 9999"):
        date_math("0001-01-01", "subtract", days=1)
    with pytest.raises(DateError, match="outside the years 1 to 9999"):
        date_math("9999-12-31", "add", days=1)


def test_own_dates_refuses_two_digit_years_and_preserves_historical_four_digit_years():
    for short in ("26-12-31", "00-01-01", "99-12-31", "29.02.28", "31/12/26", "2026-1-5"):
        with pytest.raises(DateError, match="ISO date"):
            date_math(short, "weekday")
        assert date_math_report(base=short, op="weekday")["status"] == "error"

    # Four-digit zero-padded years are literal AD years, never expanded to 19xx/20xx.
    assert date_math("0026-01-01", "add", days=1)["date"] == "0026-01-02"
    assert date_math("0099-12-31", "add", days=1)["date"] == "0100-01-01"


@pytest.mark.parametrize(
    "bad_date",
    [
        "2026-02-30",
        "2026-04-31",
        "2026-13-01",
        "2026-00-01",
        "2026-01-00",
        "0000-01-01",
        "-001-01-01",
        "-2026-01-01",
        "10000-01-01",
        "99999-01-01",
        "2026-\u202e01-15",
        "2026-01-15\u200b",
        "\ufeff2026-01-15",
    ],
)
def test_own_dates_refuses_hostile_and_impossible_dates(bad_date):
    report = date_math_report(base=bad_date, op="weekday")
    assert report["status"] == "error"
    with pytest.raises(DateError):
        date_math(bad_date, "weekday")


# --- Known bugs in own/dates.py (kept honest via xfail strict=True) ---


@pytest.mark.xfail(
    strict=True,
    reason="B6: _this_weekday/_next_weekday do not catch OverflowError at 9999-12-31",
)
@pytest.mark.parametrize(
    "op,weekday",
    [
        ("this_weekday", "saturday"),
        ("this_weekday", "sunday"),
        ("next_weekday", "monday"),
        ("next_weekday", "friday"),
    ],
)
def test_own_dates_weekday_overflow_at_9999_returns_error_not_overflow(op, weekday):
    report = date_math_report(base="9999-12-31", op=op, weekday=weekday)
    assert report["status"] == "error"
    with pytest.raises(DateError):
        date_math("9999-12-31", op, weekday=weekday)


@pytest.mark.xfail(
    strict=True,
    reason="B7: _is_iso and _signed_digits use str.isdigit(), accepting non-ASCII digits",
)
@pytest.mark.parametrize(
    "fields",
    [
        {"base": "٢٠٢٦-٠١-١٥", "op": "weekday"},
        {"base": "２０２６-０１-１５", "op": "weekday"},
        {"base": "2026-01-15", "op": "add", "days": "١٠"},
    ],
)
def test_own_dates_refuses_non_ascii_unicode_digits(fields):
    report = date_math_report(**fields)
    assert report["status"] == "error"
