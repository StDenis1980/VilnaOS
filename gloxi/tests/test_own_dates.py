# SPDX-License-Identifier: GPL-3.0-or-later
"""Gloxi's own date_math function: calendar arithmetic from structured fields."""

from __future__ import annotations

import pytest

from gloxi.own.dates import DateError, date_math, date_math_report

# A Tuesday, the same weekday as the "if today is Tuesday" bench task.
TUESDAY = "2026-11-17"


def test_add_three_days_from_a_tuesday_is_friday():
    out = date_math(TUESDAY, "add", days=3)
    assert out["date"] == "2026-11-20"
    assert out["weekday"] == "Friday"
    # The number as a string, as a model may send it.
    assert date_math(TUESDAY, "add", days="3")["date"] == "2026-11-20"


def test_add_and_subtract_days_weeks_and_months():
    assert date_math("2026-01-15", "add", weeks=2)["date"] == "2026-01-29"
    assert date_math("2026-01-15", "subtract", days=15)["date"] == "2025-12-31"
    assert date_math("2026-01-15", "add", months=1)["date"] == "2026-02-15"
    assert date_math("2026-01-15", "add", months=1, days=1)["date"] == "2026-02-16"
    assert date_math("2026-03-10", "subtract", weeks=1, days=1)["date"] == "2026-03-02"


def test_end_of_month_lands_on_the_last_day():
    assert date_math("2024-01-31", "add", months=1)["date"] == "2024-02-29"
    assert date_math("2023-01-31", "add", months=1)["date"] == "2023-02-28"
    assert date_math("2024-03-31", "add", months=1)["date"] == "2024-04-30"
    assert date_math("2024-12-31", "add", months=1)["date"] == "2025-01-31"
    assert date_math("2024-12-31", "add", days=1)["date"] == "2025-01-01"
    assert date_math("2024-02-29", "add", months=12)["date"] == "2025-02-28"
    assert date_math("2024-02-29", "subtract", months=1)["date"] == "2024-01-29"


def test_february_twenty_ninth_is_only_in_a_leap_year():
    assert date_math("2024-02-29", "weekday")["weekday"] == "Thursday"
    with pytest.raises(DateError, match="not a valid calendar date"):
        date_math("2023-02-29", "weekday")
    with pytest.raises(DateError, match="not a valid calendar date"):
        date_math("2025-02-29", "add", days=1)


def test_this_and_next_weekday():
    # ISO week of 2026-11-17 (Tuesday): Mon 16 .. Sun 22.
    assert date_math(TUESDAY, "this_weekday", weekday="monday")["date"] == "2026-11-16"
    assert date_math(TUESDAY, "this_weekday", weekday="Tuesday")["date"] == TUESDAY
    assert date_math(TUESDAY, "this_weekday", weekday="friday")["date"] == "2026-11-20"
    assert date_math(TUESDAY, "this_weekday", weekday="sunday")["date"] == "2026-11-22"
    assert date_math(TUESDAY, "next_weekday", weekday="friday")["date"] == "2026-11-20"
    assert date_math(TUESDAY, "next_weekday", weekday="tuesday")["date"] == "2026-11-24"
    assert date_math("2026-11-20", "next_weekday", weekday="friday")["date"] == "2026-11-27"


def test_difference_and_weekday():
    out = date_math(TUESDAY, "diff", other="2026-11-20")
    assert out["days"] == 3 and out["start"] == TUESDAY and out["end"] == "2026-11-20"
    assert date_math("2026-11-20", "diff", other=TUESDAY)["days"] == -3
    assert date_math(TUESDAY, "weekday")["weekday"] == "Tuesday"
    assert date_math("2026-11-20", "weekday")["message"].startswith("2026-11-20")


def test_negative_counts_reverse_the_direction():
    assert date_math(TUESDAY, "add", days=-3)["date"] == "2026-11-14"
    assert date_math(TUESDAY, "subtract", days=-3)["date"] == "2026-11-20"
    assert date_math("2026-03-31", "add", months=-1)["date"] == "2026-02-28"


def test_limits_and_bad_input_are_clear_errors():
    with pytest.raises(DateError, match="outside the years"):
        date_math("9999-12-31", "add", days=1)
    with pytest.raises(DateError, match="outside the years"):
        date_math("0001-01-01", "subtract", days=1)
    with pytest.raises(DateError, match="too large"):
        date_math(TUESDAY, "add", months=2_000_000)
    with pytest.raises(DateError, match="ISO date"):
        date_math("17 November 2026", "weekday")
    with pytest.raises(DateError, match="ISO date"):
        date_math("2026-11-17T00:00", "weekday")
    with pytest.raises(DateError, match="ISO date"):
        date_math("2026/11/17", "weekday")
    with pytest.raises(DateError, match="op must be one of"):
        date_math(TUESDAY, "plus")
    with pytest.raises(DateError, match="monday..sunday"):
        date_math(TUESDAY, "next_weekday", weekday="viernes")
    with pytest.raises(DateError, match="days, weeks or months"):
        date_math(TUESDAY, "add")
    with pytest.raises(DateError, match="needs 'other'"):
        date_math(TUESDAY, "diff")
    with pytest.raises(DateError, match="not used"):
        date_math(TUESDAY, "weekday", days=1)
    with pytest.raises(DateError, match="whole number"):
        date_math(TUESDAY, "add", days="three")
    with pytest.raises(DateError, match="whole number"):
        date_math(TUESDAY, "add", days=True)
    with pytest.raises(DateError, match="whole number"):
        date_math(TUESDAY, "add", days=1.5)


def test_report_never_raises_and_has_no_traceback():
    ok = date_math_report(base=TUESDAY, op="add", days=3)
    assert ok["status"] == "done" and ok["date"] == "2026-11-20"
    err = date_math_report(base="2023-02-29", op="weekday")
    assert err["status"] == "error"
    assert "Traceback" not in err["message"] and "File " not in err["message"]
    missing = date_math_report(op="weekday")
    assert missing["status"] == "error" and "required" in missing["message"]
    extra = date_math_report(base=TUESDAY, op="weekday", colour="blue")
    assert extra["status"] == "error" and "unknown field" in extra["message"]
