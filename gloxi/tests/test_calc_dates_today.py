# SPDX-License-Identifier: GPL-3.0-or-later
"""The date N days from today is put together by the program (calc_dates.from_today)."""

from __future__ import annotations

from datetime import date

import pytest

from gloxi.calc_dates import from_today

TODAY = date(2026, 12, 22)  # a Tuesday


@pytest.mark.parametrize(
    ("message", "lang"),
    [
        ("Яка дата буде через 45 днів?", "uk"),
        ("Який день буде через 45 днів?", "uk"),
        ("What date will it be in 45 days?", "en"),
        ("What day is it 45 days from today?", "en"),
        ("¿Qué fecha será dentro de 45 días?", "es"),
        ("Jaka data będzie za 45 dni?", "pl"),
        ("Welches Datum haben wir in 45 Tagen?", "de"),
        ("Quelle date serons-nous dans 45 jours ?", "fr"),
        ("Che data sarà tra 45 giorni?", "it"),
        ("Ce dată va fi peste 45 de zile?", "ro"),
        ("Jaké datum bude za 45 dní?", "cs"),
        ("Kokia data bus po 45 dienų?", "lt"),
    ],
)
def test_days_from_today_give_the_date_and_its_weekday(message: str, lang: str) -> None:
    said = from_today(message, TODAY, lang)
    assert said is not None
    assert "2027-02-05" in said
    friday = from_today("What date is it in 3 days?", TODAY, lang)
    assert friday is not None
    # 5 February 2027 and 25 December 2026 are both Fridays.
    assert said.rsplit("(", 1)[1] == friday.rsplit("(", 1)[1]


@pytest.mark.parametrize(
    ("message", "result"),
    [
        ("Яка дата була 10 днів тому?", "2026-12-12"),
        ("What date was it 2 weeks ago?", "2026-12-08"),
        ("Quelle date était-il il y a 10 jours ?", "2026-12-12"),
        ("Ce dată a fost acum 10 zile?", "2026-12-12"),
        ("Яка дата буде через сорок п'ять днів?", "2027-02-05"),
        ("What date is it in 3 weeks?", "2027-01-12"),
    ],
)
def test_back_in_weeks_and_in_words(message: str, result: str) -> None:
    said = from_today(message, TODAY)
    assert said is not None and result in said


@pytest.mark.parametrize(
    "message",
    [
        "Нагадай мені через 45 днів про паспорт",
        "Яка погода буде через 3 дні?",
        "What date is it in 45 working days?",
        "What is in my calendar in 3 days?",
        "What date is it 45 days after the meeting?",
        "What date is 10 days before today?",
        "Яка дата буде через 45 днів і 2 години?",
        "Через 45 днів",
        "Яка дата буде через 45?",
        "How many days are there in 6 weeks?",
    ],
)
def test_anything_else_goes_to_the_model(message: str) -> None:
    assert from_today(message, TODAY) is None
