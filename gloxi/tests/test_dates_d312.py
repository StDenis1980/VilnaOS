# SPDX-License-Identifier: GPL-3.0-or-later
"""New date and time phrases for the rules of ``gloxi.when_words`` (#883, D312).

589 phrases in Ukrainian, Spanish, Catalan and English, none of them used by the
date and time tests already in the repository (``test_dataset_is_new_and_large``
checks this). They follow the policy written in ``when_words``:

* a weekday, also with "next", is the nearest one still to come; said on that very
  day it is today while its time is ahead, else in a week; "... next week" is in the
  next ISO week (weeks start on Monday);
* a past weekday ("last Friday", "el viernes pasado") is left to the model, as the
  existing case "last Tuesday" is;
* numeric dates are day, month, year;
* an hour from 1 to 6 with no part of the day is asked about (``ask="hour"``);
* a day that does not exist is ``ask="invalid"``; a date already gone is ``ask="past"``;
* what turns a date round ("after Monday", "before Saturday") or names two days is
  left to the model, and so are sentences that only talk about a day in the past.

The reference moment is the one of ``data/when_phrases.json``: Thursday
2026-12-24, 10:00. Every phrase is checked as it is and inside a reminder request
("remind me ..." in its language). A phrase the rules miss or read wrongly is a
strict xfail, never a weakened expectation. All phrases are invented.
"""

from __future__ import annotations

import ast
import json
import re
import tomllib
import unicodedata
from datetime import datetime
from pathlib import Path

import pytest

from gloxi import when_words

HERE = Path(__file__).resolve().parent
DATA = json.loads((HERE / "data" / "when_phrases.json").read_text(encoding="utf-8"))
NOW = datetime.fromisoformat(DATA["now"])
LANGS = ("uk", "es", "ca", "en")
CATEGORIES = ("RELATIVE", "WEEKDAY", "DATES", "TIMES", "COMBINED", "REPEATS", "NEGATIVE")
REMIND = {
    "uk": "нагадай мені {phrase}",
    "es": "recuérdame {phrase}",
    "ca": "recorda'm {phrase}",
    "en": "remind me {phrase}",
}
# Phrases that already start with a request keep their own wording.
REQUEST_STARTS = ("нагадай", "recuérdame", "recorda'm", "remind me")

# uk: Relative days and offsets
UK_RELATIVE: list[tuple[str, dict | None]] = [
    pytest.param(
        "позавчора вранці",
        {"day": "2026-12-22", "ask": "past"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    pytest.param(
        "нагадай позавчора",
        {"day": "2026-12-22", "ask": "past"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    ("через 4 дні", {"day": "2026-12-28"}),
    ("через 10 днів", {"day": "2027-01-03"}),
    ("через один день", {"day": "2026-12-25"}),
    ("через три тижні", {"day": "2027-01-14"}),
    ("через 2 місяці", {"day": "2027-02-24"}),
    ("через місяць", {"day": "2027-01-24"}),
    ("через тиждень", {"day": "2026-12-31"}),
    ("через добу", {"day": "2026-12-25"}),
    pytest.param(
        "через 5 діб",
        {"day": "2026-12-29"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    ("через чотири дні", {"day": "2026-12-28"}),
    ("через п'ять днів", {"day": "2026-12-29"}),
    ("нагадай мені через 6 днів полити квіти", {"day": "2026-12-30"}),
    ("через 2 тижні", {"day": "2027-01-07"}),
    ("через три місяці", {"day": "2027-03-24"}),
]

# uk: Weekdays with modifiers
UK_WEEKDAY: list[tuple[str, dict | None]] = [
    ("наступного понеділка", {"day": "2026-12-28"}),
    ("наступної середи", {"day": "2026-12-30"}),
    ("наступної суботи", {"day": "2026-12-26"}),
    ("наступної неділі", {"day": "2026-12-27"}),
    ("цієї п'ятниці", {"day": "2026-12-25"}),
    ("у цю п'ятницю", {"day": "2026-12-25"}),
    ("у цю суботу", {"day": "2026-12-26"}),
    ("в цю неділю", {"day": "2026-12-27"}),
    ("минулої п'ятниці", None),
    ("минулої середи", None),
    ("зустрінемось у п'ятницю", {"day": "2026-12-25"}),
    ("у суботу", {"day": "2026-12-26"}),
    ("у неділю", {"day": "2026-12-27"}),
    ("у четвер", {"day": "2026-12-31"}),
    ("в середу", {"day": "2026-12-30"}),
    ("у четвер наступного тижня", {"day": "2026-12-31"}),
    ("у середу наступного тижня", {"day": "2026-12-30"}),
    ("в суботу наступного тижня", {"day": "2027-01-02"}),
    ("у п'ятницю наступного тижня", {"day": "2027-01-01"}),
    ("наступного четверга", {"day": "2026-12-31"}),
]

# uk: Explicit dates and months
UK_DATES: list[tuple[str, dict | None]] = [
    ("31 грудня", {"day": "2026-12-31"}),
    ("1 січня 2027", {"day": "2027-01-01"}),
    ("20 січня", {"day": "2027-01-20"}),
    ("3 лютого", {"day": "2027-02-03"}),
    ("8 березня 2027", {"day": "2027-03-08"}),
    ("12 квітня", {"day": "2027-04-12"}),
    ("9 травня", {"day": "2027-05-09"}),
    ("21 червня", {"day": "2027-06-21"}),
    ("7 липня", {"day": "2027-07-07"}),
    ("24 серпня", {"day": "2027-08-24"}),
    ("1 вересня", {"day": "2027-09-01"}),
    ("14 жовтня", {"day": "2027-10-14"}),
    ("11 листопада", {"day": "2027-11-11"}),
    ("25 грудня", {"day": "2026-12-25"}),
    ("26 грудня", {"day": "2026-12-26"}),
    ("24 грудня", {"day": "2026-12-24"}),
    ("5-го січня", {"day": "2027-01-05"}),
    ("15-го лютого 2027", {"day": "2027-02-15"}),
    ("2 січня 2027 року", {"day": "2027-01-02"}),
    ("28 лютого 2027", {"day": "2027-02-28"}),
    ("29 лютого 2028", {"day": "2028-02-29"}),
    ("2027-01-16", {"day": "2027-01-16"}),
    ("21.01.2027", {"day": "2027-01-21"}),
    ("21/01/2027", {"day": "2027-01-21"}),
    ("04.05.2027", {"day": "2027-05-04"}),
    ("2.2.2027", {"day": "2027-02-02"}),
    ("21.01.27", {"day": "2027-01-21"}),
    ("10 грудня 2026", {"day": "2026-12-10", "ask": "past"}),
    ("1 січня 2026", {"day": "2026-01-01", "ask": "past"}),
]

# uk: Times of day and clock expressions
UK_TIMES: list[tuple[str, dict | None]] = [
    pytest.param(
        "о пів на п'яту",
        {"time": "04:30", "ask": "hour"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    pytest.param(
        "о пів на сьому",
        {"time": "06:30"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    pytest.param(
        "пів на десяту",
        {"time": "09:30"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    pytest.param(
        "о пів на дванадцяту",
        {"time": "11:30"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    pytest.param(
        "за чверть шоста",
        {"time": "05:45", "ask": "hour"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    pytest.param(
        "чверть на сьому",
        {"time": "06:15"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    ("о 9 ранку", {"time": "09:00"}),
    ("о 8 вечора", {"time": "20:00"}),
    ("о 7 ранку", {"time": "07:00"}),
    ("о 10 вечора", {"time": "22:00"}),
    ("о 6 вечора", {"time": "18:00"}),
    ("о 11 ночі", {"time": "23:00"}),
    ("о 12 ночі", {"time": "00:00"}),
    pytest.param(
        "рівно опівночі",
        {"time": "00:00"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    ("о 12 дня", {"time": "12:00"}),
    ("о 15:45", {"time": "15:45"}),
    ("о 18 годині", {"time": "18:00"}),
    ("об 11", {"time": "11:00"}),
    ("о 4", {"time": "04:00", "ask": "hour"}),
    ("о 6", {"time": "06:00", "ask": "hour"}),
    ("о 04:00", {"time": "04:00"}),
    ("о 20:15", {"time": "20:15"}),
    ("через 45 хвилин", {"minutes": 45}),
    pytest.param(
        "через півтори години",
        {"minutes": 90},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    pytest.param(
        "через пів години",
        {"minutes": 30},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    ("через годину", {"minutes": 60}),
    ("через 2 години", {"minutes": 120}),
    ("через 10 хвилин", {"minutes": 10}),
    ("через три години", {"minutes": 180}),
    ("о 9:05", {"time": "09:05"}),
]

# uk: Date and time together
UK_COMBINED: list[tuple[str, dict | None]] = [
    ("післязавтра о 7 ранку", {"day": "2026-12-26", "time": "07:00"}),
    ("післязавтра о 18:30", {"day": "2026-12-26", "time": "18:30"}),
    ("сьогодні о 19:00", {"day": "2026-12-24", "time": "19:00"}),
    ("сьогодні о 8 ранку", {"day": "2026-12-24", "time": "08:00"}),
    ("завтра опівдні", {"day": "2026-12-25", "time": "12:00"}),
    ("завтра о 6 вечора", {"day": "2026-12-25", "time": "18:00"}),
    ("у п'ятницю о 10 ранку", {"day": "2026-12-25", "time": "10:00"}),
    ("наступної п'ятниці о 9", {"day": "2026-12-25", "time": "09:00"}),
    ("31 грудня о 23:00", {"day": "2026-12-31", "time": "23:00"}),
    ("1 січня 2027 о 12:00", {"day": "2027-01-01", "time": "12:00"}),
    ("через 3 дні о 9 ранку", {"day": "2026-12-27", "time": "09:00"}),
    ("у суботу о 11", {"day": "2026-12-26", "time": "11:00"}),
    ("15 березня о 14:30", {"day": "2027-03-15", "time": "14:30"}),
    pytest.param(
        "завтра о пів на сьому",
        {"day": "2026-12-25", "time": "06:30"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
]

# uk: Repeats, end of month, leap day
UK_REPEATS: list[tuple[str, dict | None]] = [
    ("щосереди", {"day": "2026-12-30", "rrule": "FREQ=WEEKLY;BYDAY=WE"}),
    ("щоп'ятниці о 18", {"day": "2026-12-25", "rrule": "FREQ=WEEKLY;BYDAY=FR", "time": "18:00"}),
    ("по п'ятницях", {"day": "2026-12-25", "rrule": "FREQ=WEEKLY;BYDAY=FR"}),
    ("щомісяця 1-го", {"day": "2027-01-01", "rrule": "FREQ=MONTHLY"}),
    ("щороку 1 січня", {"day": "2027-01-01", "rrule": "FREQ=YEARLY"}),
    ("щодня о 7 ранку", {"repeat": "daily", "rrule": "FREQ=DAILY", "time": "07:00"}),
    ("щосуботи о 10", {"day": "2026-12-26", "rrule": "FREQ=WEEKLY;BYDAY=SA", "time": "10:00"}),
    ("щомісяця 30-го", {"day": "2026-12-30", "rrule": "FREQ=MONTHLY"}),
    ("щодня до кінця місяця", {"rrule": "FREQ=DAILY", "need": "no_end"}),
    ("щонеділі", {"day": "2026-12-27", "rrule": "FREQ=WEEKLY;BYDAY=SU"}),
]

# uk: Invalid, non-date, hostile and ambiguous phrases
UK_NEGATIVE: list[tuple[str, dict | None]] = [
    ("30 лютого", {"ask": "invalid"}),
    ("31 вересня", {"ask": "invalid"}),
    ("29 лютого 2027", {"ask": "invalid"}),
    ("31 червня", {"ask": "invalid"}),
    ("32 січня", {"ask": "invalid"}),
    ("0 березня", {"ask": "invalid"}),
    ("31.06.2027", {"ask": "invalid"}),
    ("2027-02-31", {"ask": "invalid"}),
    ("29.02.2026", {"ask": "invalid"}),
    ("версія 2.14.3", None),
    ("ціна 15,50 євро", None),
    ("купи 2.5 кг борошна", None),
    ("мені 42 роки", None),
    ("кімната 305", None),
    ("рахунок 3:1", None),
    ("у вівторок чи в середу", None),
    ("не в п'ятницю", None),
    ("після понеділка", None),
    ("перед суботою", None),
    ("до середи", None),
    ("завтра або післязавтра", None),
    ("десь через кілька днів", None),
    ("колись у березні", None),
    ("на Великдень", None),
    ("привіт, як твої справи", None),
    ("розкажи мені анекдот", None),
    ("травень — гарний місяць", None),
    pytest.param(
        "середа — це канал",
        None,
        marks=pytest.mark.xfail(
            strict=True, reason="wrong date: a phrase that must be left to the model gets a day"
        ),
    ),
]

# es: Relative days and offsets
ES_RELATIVE: list[tuple[str, dict | None]] = [
    pytest.param(
        "anteayer",
        {"day": "2026-12-22", "ask": "past"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    pytest.param(
        "antes de ayer por la tarde",
        {"day": "2026-12-22", "ask": "past"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    ("dentro de 4 días", {"day": "2026-12-28"}),
    ("dentro de 10 días", {"day": "2027-01-03"}),
    ("dentro de un día", {"day": "2026-12-25"}),
    ("dentro de tres semanas", {"day": "2027-01-14"}),
    ("dentro de 2 meses", {"day": "2027-02-24"}),
    ("dentro de un mes", {"day": "2027-01-24"}),
    ("dentro de una semana", {"day": "2026-12-31"}),
    ("en 4 días", {"day": "2026-12-28"}),
    ("en una semana", {"day": "2026-12-31"}),
    ("en cinco días", {"day": "2026-12-29"}),
    ("en tres meses", {"day": "2027-03-24"}),
    ("recuérdame dentro de 6 días regar las plantas", {"day": "2026-12-30"}),
    ("dentro de dos semanas", {"day": "2027-01-07"}),
    ("pasado mañana por la mañana", {"day": "2026-12-26"}),
]

# es: Weekdays with modifiers
ES_WEEKDAY: list[tuple[str, dict | None]] = [
    ("el próximo lunes", {"day": "2026-12-28"}),
    ("el próximo miércoles", {"day": "2026-12-30"}),
    ("el próximo sábado", {"day": "2026-12-26"}),
    ("el próximo domingo", {"day": "2026-12-27"}),
    ("este viernes", {"day": "2026-12-25"}),
    ("este sábado", {"day": "2026-12-26"}),
    ("este domingo", {"day": "2026-12-27"}),
    ("este jueves", {"day": "2026-12-31"}),
    pytest.param(
        "el viernes pasado",
        None,
        marks=pytest.mark.xfail(
            strict=True, reason="wrong date: a phrase that must be left to the model gets a day"
        ),
    ),
    pytest.param(
        "el miércoles pasado",
        None,
        marks=pytest.mark.xfail(
            strict=True, reason="wrong date: a phrase that must be left to the model gets a day"
        ),
    ),
    ("el viernes", {"day": "2026-12-25"}),
    ("el sábado", {"day": "2026-12-26"}),
    ("el domingo", {"day": "2026-12-27"}),
    ("el jueves", {"day": "2026-12-31"}),
    ("el lunes", {"day": "2026-12-28"}),
    ("el jueves de la semana que viene", {"day": "2026-12-31"}),
    ("el miércoles de la próxima semana", {"day": "2026-12-30"}),
    ("el sábado de la semana que viene", {"day": "2027-01-02"}),
    ("el viernes que viene", {"day": "2026-12-25"}),
    ("el lunes que viene", {"day": "2026-12-28"}),
]

# es: Explicit dates and months
ES_DATES: list[tuple[str, dict | None]] = [
    ("31 de diciembre", {"day": "2026-12-31"}),
    ("1 de enero del año 2027", {"day": "2027-01-01"}),
    ("20 de enero", {"day": "2027-01-20"}),
    ("3 de febrero", {"day": "2027-02-03"}),
    ("8 de marzo de 2027", {"day": "2027-03-08"}),
    ("12 de abril", {"day": "2027-04-12"}),
    ("9 de mayo", {"day": "2027-05-09"}),
    ("21 de junio", {"day": "2027-06-21"}),
    ("7 de julio", {"day": "2027-07-07"}),
    ("24 de agosto", {"day": "2027-08-24"}),
    ("1 de septiembre", {"day": "2027-09-01"}),
    ("14 de octubre", {"day": "2027-10-14"}),
    ("11 de noviembre", {"day": "2027-11-11"}),
    ("25 de diciembre", {"day": "2026-12-25"}),
    ("26 de diciembre", {"day": "2026-12-26"}),
    ("el 24 de diciembre", {"day": "2026-12-24"}),
    pytest.param(
        "el primero de enero",
        {"day": "2027-01-01"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    ("15 de febrero de 2027", {"day": "2027-02-15"}),
    ("2 de enero del 2027", {"day": "2027-01-02"}),
    ("28 de febrero de 2027", {"day": "2027-02-28"}),
    ("29 de febrero de 2028", {"day": "2028-02-29"}),
    ("2027-01-17", {"day": "2027-01-17"}),
    ("22.01.2027", {"day": "2027-01-22"}),
    ("22/01/2027", {"day": "2027-01-22"}),
    ("05/06/2027", {"day": "2027-06-05"}),
    ("3/3/2027", {"day": "2027-03-03"}),
    ("22/01/27", {"day": "2027-01-22"}),
    ("10 de diciembre de 2026", {"day": "2026-12-10", "ask": "past"}),
    ("1 de enero de 2026", {"day": "2026-01-01", "ask": "past"}),
]

# es: Times of day and clock expressions
ES_TIMES: list[tuple[str, dict | None]] = [
    pytest.param(
        "a las cuatro y media",
        {"time": "04:30", "ask": "hour"},
        marks=pytest.mark.xfail(strict=True, reason="wrong time"),
    ),
    pytest.param(
        "a las seis y media",
        {"time": "06:30"},
        marks=pytest.mark.xfail(strict=True, reason="wrong time"),
    ),
    pytest.param(
        "a las nueve y media",
        {"time": "09:30"},
        marks=pytest.mark.xfail(strict=True, reason="wrong time"),
    ),
    pytest.param(
        "a las once y media",
        {"time": "11:30"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    pytest.param(
        "a las seis menos cuarto",
        {"time": "05:45", "ask": "hour"},
        marks=pytest.mark.xfail(strict=True, reason="wrong time"),
    ),
    pytest.param(
        "a las siete y cuarto",
        {"time": "07:15"},
        marks=pytest.mark.xfail(strict=True, reason="wrong time"),
    ),
    ("a las nueve de la mañana", {"time": "09:00"}),
    ("a las ocho de la tarde", {"time": "20:00"}),
    ("a las siete de la mañana", {"time": "07:00"}),
    ("a las diez de la noche", {"time": "22:00"}),
    ("a las seis de la tarde", {"time": "18:00"}),
    pytest.param(
        "a las once de la noche",
        {"time": "23:00"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    pytest.param(
        "a las doce de la noche",
        {"time": "00:00"},
        marks=pytest.mark.xfail(strict=True, reason="wrong time"),
    ),
    pytest.param(
        "a medianoche",
        {"time": "00:00"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    ("a las doce del mediodía", {"time": "12:00"}),
    ("a las 15:45", {"time": "15:45"}),
    ("a las 18 horas", {"time": "18:00"}),
    ("a las 11", {"time": "11:00"}),
    ("a las 4", {"time": "04:00", "ask": "hour"}),
    ("a las 6", {"time": "06:00", "ask": "hour"}),
    ("a las 04:00", {"time": "04:00"}),
    ("a las 20:15", {"time": "20:15"}),
    ("en 45 minutos", {"minutes": 45}),
    pytest.param(
        "dentro de hora y media",
        {"minutes": 90},
        marks=pytest.mark.xfail(strict=True, reason="wrong duration: the half hour is dropped"),
    ),
    pytest.param(
        "en media hora",
        {"minutes": 30},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    ("dentro de una hora", {"minutes": 60}),
    ("en 2 horas", {"minutes": 120}),
    ("dentro de 10 minutos", {"minutes": 10}),
    ("en tres horas", {"minutes": 180}),
    ("a las 9:05", {"time": "09:05"}),
]

# es: Date and time together
ES_COMBINED: list[tuple[str, dict | None]] = [
    ("pasado mañana a las 7 de la mañana", {"day": "2026-12-26", "time": "07:00"}),
    ("pasado mañana a las 18:30", {"day": "2026-12-26", "time": "18:30"}),
    ("hoy a las 19:00", {"day": "2026-12-24", "time": "19:00"}),
    ("hoy a las 8 de la mañana", {"day": "2026-12-24", "time": "08:00"}),
    ("mañana al mediodía", {"day": "2026-12-25", "time": "12:00"}),
    ("mañana a las 6 de la tarde", {"day": "2026-12-25", "time": "18:00"}),
    ("el viernes a las 10 de la mañana", {"day": "2026-12-25", "time": "10:00"}),
    ("el próximo viernes a las 9", {"day": "2026-12-25", "time": "09:00"}),
    ("el 31 de diciembre a las 23:00", {"day": "2026-12-31", "time": "23:00"}),
    ("el 1 de enero de 2027 a las 12:00", {"day": "2027-01-01", "time": "12:00"}),
    ("dentro de 3 días a las 9 de la mañana", {"day": "2026-12-27", "time": "09:00"}),
    ("el sábado a las 11", {"day": "2026-12-26", "time": "11:00"}),
    ("el 15 de marzo a las 14:30", {"day": "2027-03-15", "time": "14:30"}),
    pytest.param(
        "mañana a las seis y media",
        {"day": "2026-12-25", "time": "06:30"},
        marks=pytest.mark.xfail(strict=True, reason="wrong time"),
    ),
]

# es: Repeats, end of month, leap day
ES_REPEATS: list[tuple[str, dict | None]] = [
    ("cada miércoles", {"day": "2026-12-30", "rrule": "FREQ=WEEKLY;BYDAY=WE"}),
    (
        "cada viernes a las 18",
        {"day": "2026-12-25", "rrule": "FREQ=WEEKLY;BYDAY=FR", "time": "18:00"},
    ),
    ("los viernes", {"day": "2026-12-25", "rrule": "FREQ=WEEKLY;BYDAY=FR"}),
    ("el día 1 de cada mes", {"day": "2027-01-01", "rrule": "FREQ=MONTHLY"}),
    ("cada año el 1 de enero", {"day": "2027-01-01", "rrule": "FREQ=YEARLY"}),
    (
        "todos los días a las 7 de la mañana",
        {"repeat": "daily", "rrule": "FREQ=DAILY", "time": "07:00"},
    ),
    (
        "cada sábado a las 10",
        {"day": "2026-12-26", "rrule": "FREQ=WEEKLY;BYDAY=SA", "time": "10:00"},
    ),
    ("el día 30 de cada mes", {"day": "2026-12-30", "rrule": "FREQ=MONTHLY"}),
    ("cada día hasta fin de mes", {"rrule": "FREQ=DAILY", "need": "no_end"}),
    ("cada domingo", {"day": "2026-12-27", "rrule": "FREQ=WEEKLY;BYDAY=SU"}),
]

# es: Invalid, non-date, hostile and ambiguous phrases
ES_NEGATIVE: list[tuple[str, dict | None]] = [
    ("30 de febrero", {"ask": "invalid"}),
    ("31 de abril", {"ask": "invalid"}),
    ("29 de febrero de 2027", {"ask": "invalid"}),
    ("31 de junio", {"ask": "invalid"}),
    ("32 de enero", {"ask": "invalid"}),
    ("0 de marzo", {"ask": "invalid"}),
    ("31/06/2027", {"ask": "invalid"}),
    ("2027-11-31", {"ask": "invalid"}),
    ("29/02/2026", {"ask": "invalid"}),
    ("versión 2.14.3", None),
    ("precio 15,50 euros", None),
    ("compra 2,5 kg de harina", None),
    ("tengo 42 años", None),
    ("habitación 305", None),
    ("el partido acabó 3:1", None),
    ("el martes o el miércoles", None),
    ("no el viernes", None),
    pytest.param(
        "después del lunes",
        None,
        marks=pytest.mark.xfail(
            strict=True, reason="wrong date: a phrase that must be left to the model gets a day"
        ),
    ),
    pytest.param(
        "antes del sábado",
        None,
        marks=pytest.mark.xfail(
            strict=True, reason="wrong date: a phrase that must be left to the model gets a day"
        ),
    ),
    ("hasta el miércoles", None),
    ("mañana o pasado mañana", None),
    ("dentro de unos días", None),
    ("algún día de marzo", None),
    pytest.param(
        "en Semana Santa",
        None,
        marks=pytest.mark.xfail(
            strict=True, reason="wrong date: a phrase that must be left to the model gets a day"
        ),
    ),
    ("hola, ¿cómo estás?", None),
    ("cuéntame un chiste corto, por favor", None),
    ("mayo es un mes bonito", None),
    pytest.param(
        "el domingo hice la compra",
        None,
        marks=pytest.mark.xfail(
            strict=True, reason="wrong date: a phrase that must be left to the model gets a day"
        ),
    ),
]

# ca: Relative days and offsets
CA_RELATIVE: list[tuple[str, dict | None]] = [
    pytest.param(
        "abans-d'ahir",
        {"day": "2026-12-22", "ask": "past"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    pytest.param(
        "despús-ahir",
        {"day": "2026-12-22", "ask": "past"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    ("d'aquí a 4 dies", {"day": "2026-12-28"}),
    ("d'aquí a 10 dies", {"day": "2027-01-03"}),
    ("d'aquí a un dia", {"day": "2026-12-25"}),
    ("d'aquí a tres setmanes", {"day": "2027-01-14"}),
    ("d'aquí a 2 mesos", {"day": "2027-02-24"}),
    ("d'aquí a un mes", {"day": "2027-01-24"}),
    ("d'aquí a una setmana", {"day": "2026-12-31"}),
    ("en 4 dies", {"day": "2026-12-28"}),
    ("en una setmana", {"day": "2026-12-31"}),
    pytest.param(
        "en cinc dies",
        {"day": "2026-12-29"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    ("en tres mesos", {"day": "2027-03-24"}),
    ("recorda'm d'aquí a 6 dies regar les plantes", {"day": "2026-12-30"}),
    pytest.param(
        "d'aquí a dues setmanes",
        {"day": "2027-01-07"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    ("demà passat al matí", {"day": "2026-12-26"}),
]

# ca: Weekdays with modifiers
CA_WEEKDAY: list[tuple[str, dict | None]] = [
    ("dilluns que ve", {"day": "2026-12-28"}),
    ("dimecres que ve", {"day": "2026-12-30"}),
    ("dissabte que ve", {"day": "2026-12-26"}),
    ("diumenge que ve", {"day": "2026-12-27"}),
    ("aquest divendres", {"day": "2026-12-25"}),
    ("aquest dissabte", {"day": "2026-12-26"}),
    ("aquest diumenge", {"day": "2026-12-27"}),
    ("aquest dijous", {"day": "2026-12-31"}),
    pytest.param(
        "divendres passat",
        None,
        marks=pytest.mark.xfail(
            strict=True, reason="wrong date: a phrase that must be left to the model gets a day"
        ),
    ),
    pytest.param(
        "dimecres passat",
        None,
        marks=pytest.mark.xfail(
            strict=True, reason="wrong date: a phrase that must be left to the model gets a day"
        ),
    ),
    ("el divendres", {"day": "2026-12-25"}),
    ("el dissabte", {"day": "2026-12-26"}),
    ("el diumenge", {"day": "2026-12-27"}),
    ("el dijous", {"day": "2026-12-31"}),
    ("el dilluns", {"day": "2026-12-28"}),
    ("dijous de la setmana que ve", {"day": "2026-12-31"}),
    ("dimecres de la setmana vinent", {"day": "2026-12-30"}),
    ("dissabte de la setmana que ve", {"day": "2027-01-02"}),
    ("el divendres vinent", {"day": "2026-12-25"}),
    ("el dilluns vinent", {"day": "2026-12-28"}),
]

# ca: Explicit dates and months
CA_DATES: list[tuple[str, dict | None]] = [
    ("31 de desembre", {"day": "2026-12-31"}),
    ("1 de gener de 2027", {"day": "2027-01-01"}),
    ("20 de gener", {"day": "2027-01-20"}),
    ("3 de febrer", {"day": "2027-02-03"}),
    ("8 de març de 2027", {"day": "2027-03-08"}),
    ("12 d'abril", {"day": "2027-04-12"}),
    ("9 de maig", {"day": "2027-05-09"}),
    ("21 de juny", {"day": "2027-06-21"}),
    ("7 de juliol", {"day": "2027-07-07"}),
    ("24 d'agost", {"day": "2027-08-24"}),
    ("1 de setembre", {"day": "2027-09-01"}),
    ("14 d'octubre", {"day": "2027-10-14"}),
    ("11 de novembre", {"day": "2027-11-11"}),
    ("25 de desembre", {"day": "2026-12-25"}),
    ("26 de desembre", {"day": "2026-12-26"}),
    ("el 24 de desembre", {"day": "2026-12-24"}),
    pytest.param(
        "el primer de gener",
        {"day": "2027-01-01"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    ("15 de febrer de 2027", {"day": "2027-02-15"}),
    ("2 de gener del 2027", {"day": "2027-01-02"}),
    ("28 de febrer de 2027", {"day": "2027-02-28"}),
    ("29 de febrer de 2028", {"day": "2028-02-29"}),
    ("2027-01-18", {"day": "2027-01-18"}),
    ("23.01.2027", {"day": "2027-01-23"}),
    ("23/01/2027", {"day": "2027-01-23"}),
    ("06/07/2027", {"day": "2027-07-06"}),
    ("4/4/2027", {"day": "2027-04-04"}),
    ("23/01/27", {"day": "2027-01-23"}),
    ("10 de desembre de 2026", {"day": "2026-12-10", "ask": "past"}),
    ("1 de gener de 2026", {"day": "2026-01-01", "ask": "past"}),
]

# ca: Times of day and clock expressions
CA_TIMES: list[tuple[str, dict | None]] = [
    pytest.param(
        "dos quarts de cinc",
        {"time": "04:30", "ask": "hour"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    pytest.param(
        "dos quarts de set",
        {"time": "06:30"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    pytest.param(
        "dos quarts de deu",
        {"time": "09:30"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    pytest.param(
        "dos quarts de dotze",
        {"time": "11:30"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    pytest.param(
        "tres quarts de sis",
        {"time": "05:45", "ask": "hour"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    pytest.param(
        "un quart de vuit",
        {"time": "07:15"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    pytest.param(
        "a les nou del matí",
        {"time": "09:00"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    pytest.param(
        "a les vuit del vespre",
        {"time": "20:00"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    pytest.param(
        "a les set del matí",
        {"time": "07:00"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    pytest.param(
        "a les deu de la nit",
        {"time": "22:00"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    pytest.param(
        "a les sis de la tarda",
        {"time": "18:00"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    ("a les onze de la nit", {"time": "23:00"}),
    pytest.param(
        "a les dotze de la nit",
        {"time": "00:00"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    pytest.param(
        "a mitjanit",
        {"time": "00:00"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    pytest.param(
        "al migdia",
        {"time": "12:00"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    ("a les 15:45", {"time": "15:45"}),
    ("a les 18 hores", {"time": "18:00"}),
    ("a les 11", {"time": "11:00"}),
    ("a les 4", {"time": "04:00", "ask": "hour"}),
    ("a les 6", {"time": "06:00", "ask": "hour"}),
    ("a les 04:00", {"time": "04:00"}),
    ("a les 20:15", {"time": "20:15"}),
    ("d'aquí a 45 minuts", {"minutes": 45}),
    pytest.param(
        "d'aquí a una hora i mitja",
        {"minutes": 90},
        marks=pytest.mark.xfail(strict=True, reason="wrong duration: the half hour is dropped"),
    ),
    pytest.param(
        "d'aquí a mitja hora",
        {"minutes": 30},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    ("d'aquí a una hora", {"minutes": 60}),
    ("d'aquí a 2 hores", {"minutes": 120}),
    ("d'aquí a 10 minuts", {"minutes": 10}),
    ("en tres hores", {"minutes": 180}),
    ("a les 9:05", {"time": "09:05"}),
]

# ca: Date and time together
CA_COMBINED: list[tuple[str, dict | None]] = [
    ("demà passat a les 7 del matí", {"day": "2026-12-26", "time": "07:00"}),
    ("demà passat a les 18:30", {"day": "2026-12-26", "time": "18:30"}),
    ("avui a les 19:00", {"day": "2026-12-24", "time": "19:00"}),
    ("avui a les 8 del matí", {"day": "2026-12-24", "time": "08:00"}),
    pytest.param(
        "demà al migdia",
        {"day": "2026-12-25", "time": "12:00"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the day is read but the time is lost"),
    ),
    ("demà a les 6 de la tarda", {"day": "2026-12-25", "time": "18:00"}),
    ("divendres a les 10 del matí", {"day": "2026-12-25", "time": "10:00"}),
    ("divendres que ve a les 9", {"day": "2026-12-25", "time": "09:00"}),
    ("el 31 de desembre a les 23:00", {"day": "2026-12-31", "time": "23:00"}),
    ("l'1 de gener de 2027 a les 12:00", {"day": "2027-01-01", "time": "12:00"}),
    ("d'aquí a 3 dies a les 9 del matí", {"day": "2026-12-27", "time": "09:00"}),
    ("dissabte a les 11", {"day": "2026-12-26", "time": "11:00"}),
    ("el 15 de març a les 14:30", {"day": "2027-03-15", "time": "14:30"}),
    pytest.param(
        "demà a dos quarts de set",
        {"day": "2026-12-25", "time": "06:30"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the day is read but the time is lost"),
    ),
]

# ca: Repeats, end of month, leap day
CA_REPEATS: list[tuple[str, dict | None]] = [
    ("cada dimecres", {"day": "2026-12-30", "rrule": "FREQ=WEEKLY;BYDAY=WE"}),
    (
        "cada divendres a les 18",
        {"day": "2026-12-25", "rrule": "FREQ=WEEKLY;BYDAY=FR", "time": "18:00"},
    ),
    pytest.param(
        "els divendres",
        {"day": "2026-12-25", "rrule": "FREQ=WEEKLY;BYDAY=FR"},
        marks=pytest.mark.xfail(
            strict=True, reason="miss: the weekday is read but the weekly repeat is lost"
        ),
    ),
    ("el dia 1 de cada mes", {"day": "2027-01-01", "rrule": "FREQ=MONTHLY"}),
    ("cada any l'1 de gener", {"day": "2027-01-01", "rrule": "FREQ=YEARLY"}),
    ("cada dia a les 7 del matí", {"repeat": "daily", "rrule": "FREQ=DAILY", "time": "07:00"}),
    (
        "cada dissabte a les 10",
        {"day": "2026-12-26", "rrule": "FREQ=WEEKLY;BYDAY=SA", "time": "10:00"},
    ),
    ("el dia 30 de cada mes", {"day": "2026-12-30", "rrule": "FREQ=MONTHLY"}),
    ("cada dia fins a final de mes", {"rrule": "FREQ=DAILY", "need": "no_end"}),
    ("cada diumenge", {"day": "2026-12-27", "rrule": "FREQ=WEEKLY;BYDAY=SU"}),
]

# ca: Invalid, non-date, hostile and ambiguous phrases
CA_NEGATIVE: list[tuple[str, dict | None]] = [
    ("30 de febrer", {"ask": "invalid"}),
    ("31 d'abril", {"ask": "invalid"}),
    ("29 de febrer de 2027", {"ask": "invalid"}),
    ("31 de juny", {"ask": "invalid"}),
    ("32 de gener", {"ask": "invalid"}),
    ("0 de març", {"ask": "invalid"}),
    ("31/09/2027", {"ask": "invalid"}),
    ("2027-06-31", {"ask": "invalid"}),
    ("29/02/2025", {"ask": "invalid"}),
    ("versió 2.14.3", None),
    ("preu 15,50 euros", None),
    ("compra 2,5 kg de farina", None),
    ("tinc 42 anys", None),
    ("habitació 305", None),
    ("el partit va acabar 3:1", None),
    ("dimarts o dimecres", None),
    ("no divendres", None),
    ("després de dilluns", None),
    ("abans de dissabte", None),
    ("fins dimecres", None),
    ("demà o demà passat", None),
    ("d'aquí a uns dies", None),
    ("algun dia de març", None),
    ("per Setmana Santa", None),
    ("hola, com va?", None),
    ("explica'm un acudit molt curt", None),
    ("el maig és un mes bonic", None),
    pytest.param(
        "diumenge vaig fer la compra",
        None,
        marks=pytest.mark.xfail(
            strict=True, reason="wrong date: a phrase that must be left to the model gets a day"
        ),
    ),
]

# en: Relative days and offsets
EN_RELATIVE: list[tuple[str, dict | None]] = [
    pytest.param(
        "the day before yesterday",
        {"day": "2026-12-22", "ask": "past"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    pytest.param(
        "yesterday evening",
        {"day": "2026-12-23", "ask": "past"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    ("in 4 days", {"day": "2026-12-28"}),
    ("in 10 days", {"day": "2027-01-03"}),
    ("in one day", {"day": "2026-12-25"}),
    ("in three weeks", {"day": "2027-01-14"}),
    ("in 2 months", {"day": "2027-02-24"}),
    ("in two months", {"day": "2027-02-24"}),
    ("in a week", {"day": "2026-12-31"}),
    ("in four days", {"day": "2026-12-28"}),
    ("in five days", {"day": "2026-12-29"}),
    ("in 6 days", {"day": "2026-12-30"}),
    ("in three months", {"day": "2027-03-24"}),
    ("remind me in 7 days to water the plants", {"day": "2026-12-31"}),
    pytest.param(
        "two weeks from now",
        {"day": "2027-01-07"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    pytest.param(
        "a fortnight from Friday",
        {"day": "2027-01-08"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    pytest.param(
        "three days from now",
        {"day": "2026-12-27"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    pytest.param(
        "a week from tomorrow",
        {"day": "2027-01-01"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
]

# en: Weekdays with modifiers
EN_WEEKDAY: list[tuple[str, dict | None]] = [
    ("next Monday", {"day": "2026-12-28"}),
    ("next Wednesday", {"day": "2026-12-30"}),
    ("next Saturday", {"day": "2026-12-26"}),
    ("next Sunday", {"day": "2026-12-27"}),
    ("this Friday", {"day": "2026-12-25"}),
    ("this Saturday", {"day": "2026-12-26"}),
    ("this Sunday", {"day": "2026-12-27"}),
    ("this Thursday", {"day": "2026-12-31"}),
    ("last Friday", None),
    ("last Wednesday", None),
    ("on Friday", {"day": "2026-12-25"}),
    ("on Saturday", {"day": "2026-12-26"}),
    ("on Sunday", {"day": "2026-12-27"}),
    ("on Thursday", {"day": "2026-12-31"}),
    ("on Monday", {"day": "2026-12-28"}),
    ("Thursday next week", {"day": "2026-12-31"}),
    ("Wednesday next week", {"day": "2026-12-30"}),
    ("Saturday next week", {"day": "2027-01-02"}),
    ("Monday next week", {"day": "2026-12-28"}),
    ("coming Friday", {"day": "2026-12-25"}),
]

# en: Explicit dates and months
EN_DATES: list[tuple[str, dict | None]] = [
    ("31 December", {"day": "2026-12-31"}),
    ("1 January 2027", {"day": "2027-01-01"}),
    ("20 January", {"day": "2027-01-20"}),
    ("3 February", {"day": "2027-02-03"}),
    ("8 March 2027", {"day": "2027-03-08"}),
    ("12 April", {"day": "2027-04-12"}),
    ("9 May", {"day": "2027-05-09"}),
    ("21 June", {"day": "2027-06-21"}),
    ("7 July", {"day": "2027-07-07"}),
    ("24 August", {"day": "2027-08-24"}),
    ("1 September", {"day": "2027-09-01"}),
    ("14 October", {"day": "2027-10-14"}),
    ("11 November", {"day": "2027-11-11"}),
    ("25 December", {"day": "2026-12-25"}),
    ("26 December", {"day": "2026-12-26"}),
    ("December 24", {"day": "2026-12-24"}),
    ("January 1st", {"day": "2027-01-01"}),
    ("February 15th, 2027", {"day": "2027-02-15"}),
    pytest.param(
        "the 2nd of January 2027",
        {"day": "2027-01-02"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    ("28 February 2027", {"day": "2027-02-28"}),
    ("29 February 2028", {"day": "2028-02-29"}),
    ("2027-03-30", {"day": "2027-03-30"}),
    ("24.01.2027", {"day": "2027-01-24"}),
    ("24/01/2027", {"day": "2027-01-24"}),
    ("March 3rd", {"day": "2027-03-03"}),
    ("10 December 2026", {"day": "2026-12-10", "ask": "past"}),
    ("1 January 2026", {"day": "2026-01-01", "ask": "past"}),
    pytest.param(
        "15th of March",
        {"day": "2027-03-15"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
]

# en: Times of day and clock expressions
EN_TIMES: list[tuple[str, dict | None]] = [
    pytest.param(
        "half past four",
        {"time": "04:30", "ask": "hour"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    pytest.param(
        "half past six",
        {"time": "06:30"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    pytest.param(
        "half past nine",
        {"time": "09:30"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    pytest.param(
        "half past eleven",
        {"time": "11:30"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    pytest.param(
        "quarter to six",
        {"time": "05:45", "ask": "hour"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    pytest.param(
        "quarter past seven",
        {"time": "07:15"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    pytest.param(
        "9 in the morning",
        {"time": "09:00"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    pytest.param(
        "8 in the evening",
        {"time": "20:00"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    ("7 am", {"time": "07:00"}),
    ("10 pm", {"time": "22:00"}),
    ("6 pm", {"time": "18:00"}),
    pytest.param(
        "11 at night",
        {"time": "23:00"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    pytest.param(
        "12 at night",
        {"time": "00:00"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    pytest.param(
        "at midnight",
        {"time": "00:00"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    ("12 noon", {"time": "12:00"}),
    ("at 15:45", {"time": "15:45"}),
    ("at 6 o'clock", {"time": "06:00", "ask": "hour"}),
    ("at 11", {"time": "11:00"}),
    ("at 4", {"time": "04:00", "ask": "hour"}),
    ("at 5", {"time": "05:00", "ask": "hour"}),
    ("at 04:00", {"time": "04:00"}),
    ("at 20:15", {"time": "20:15"}),
    ("in 45 minutes", {"minutes": 45}),
    pytest.param(
        "in an hour and a half",
        {"minutes": 90},
        marks=pytest.mark.xfail(strict=True, reason="wrong duration: the half hour is dropped"),
    ),
    pytest.param(
        "in half an hour",
        {"minutes": 30},
        marks=pytest.mark.xfail(strict=True, reason="miss: the phrase is not read"),
    ),
    ("in an hour", {"minutes": 60}),
    ("in 2 hours", {"minutes": 120}),
    ("in 10 minutes", {"minutes": 10}),
    ("in three hours", {"minutes": 180}),
    ("at 9:05", {"time": "09:05"}),
]

# en: Date and time together
EN_COMBINED: list[tuple[str, dict | None]] = [
    ("the day after tomorrow at 7 am", {"day": "2026-12-26", "time": "07:00"}),
    ("the day after tomorrow at 18:30", {"day": "2026-12-26", "time": "18:30"}),
    ("today at 19:00", {"day": "2026-12-24", "time": "19:00"}),
    ("today at 8 am", {"day": "2026-12-24", "time": "08:00"}),
    ("tomorrow at noon", {"day": "2026-12-25", "time": "12:00"}),
    ("tomorrow at 6 pm", {"day": "2026-12-25", "time": "18:00"}),
    ("on Friday at 10 am", {"day": "2026-12-25", "time": "10:00"}),
    ("next Friday at 9", {"day": "2026-12-25", "time": "09:00"}),
    ("31 December at 23:00", {"day": "2026-12-31", "time": "23:00"}),
    ("1 January 2027 at 12:00", {"day": "2027-01-01", "time": "12:00"}),
    ("in 3 days at 9 am", {"day": "2026-12-27", "time": "09:00"}),
    ("on Saturday at 11", {"day": "2026-12-26", "time": "11:00"}),
    ("15 March at 14:30", {"day": "2027-03-15", "time": "14:30"}),
    pytest.param(
        "tomorrow at half past six",
        {"day": "2026-12-25", "time": "06:30"},
        marks=pytest.mark.xfail(strict=True, reason="miss: the day is read but the time is lost"),
    ),
]

# en: Repeats, end of month, leap day
EN_REPEATS: list[tuple[str, dict | None]] = [
    ("every Wednesday", {"day": "2026-12-30", "rrule": "FREQ=WEEKLY;BYDAY=WE"}),
    ("every Friday at 18", {"day": "2026-12-25", "rrule": "FREQ=WEEKLY;BYDAY=FR", "time": "18:00"}),
    ("on Fridays", {"day": "2026-12-25", "rrule": "FREQ=WEEKLY;BYDAY=FR"}),
    ("on the 1st of every month", {"day": "2027-01-01", "rrule": "FREQ=MONTHLY"}),
    ("every year on 1 January", {"day": "2027-01-01", "rrule": "FREQ=YEARLY"}),
    ("every day at 7 am", {"repeat": "daily", "rrule": "FREQ=DAILY", "time": "07:00"}),
    (
        "every Saturday at 10",
        {"day": "2026-12-26", "rrule": "FREQ=WEEKLY;BYDAY=SA", "time": "10:00"},
    ),
    ("on the 30th of every month", {"day": "2026-12-30", "rrule": "FREQ=MONTHLY"}),
    ("every day until the end of the month", {"rrule": "FREQ=DAILY", "need": "no_end"}),
    ("every Sunday", {"day": "2026-12-27", "rrule": "FREQ=WEEKLY;BYDAY=SU"}),
]

# en: Invalid, non-date, hostile and ambiguous phrases
EN_NEGATIVE: list[tuple[str, dict | None]] = [
    ("February 30", {"ask": "invalid"}),
    ("31 April", {"ask": "invalid"}),
    ("29 February 2027", {"ask": "invalid"}),
    ("31 June", {"ask": "invalid"}),
    ("32 January", {"ask": "invalid"}),
    ("0 March", {"ask": "invalid"}),
    ("31/04/2027", {"ask": "invalid"}),
    ("2027-09-31", {"ask": "invalid"}),
    ("29/02/2027", {"ask": "invalid"}),
    ("version 2.14.3", None),
    ("price 15.50 euros", None),
    ("buy 2.5 kg of sugar", None),
    ("I am 42 years old", None),
    ("room 305", None),
    ("the match ended 3:1", None),
    ("Tuesday or Wednesday", None),
    ("not on Friday", None),
    ("after Monday", None),
    ("by Saturday", None),
    ("until Wednesday", None),
    ("tomorrow or the day after tomorrow", None),
    ("in a few days", None),
    ("some day in March", None),
    ("at Easter", None),
    ("hello, how are you?", None),
    ("please tell me a short joke", None),
    ("May is a nice month", None),
    pytest.param(
        "on Sunday I did the shopping",
        None,
        marks=pytest.mark.xfail(
            strict=True, reason="wrong date: a phrase that must be left to the model gets a day"
        ),
    ),
]


def _tables() -> list[tuple[str, str, list]]:
    found = []
    for lang in LANGS:
        for category in CATEGORIES:
            table = globals().get(f"{lang.upper()}_{category}")
            if table:
                found.append((lang, category, table))
    return found


def _cases() -> list:
    cases = []
    for lang, category, table in _tables():
        for item in table:
            if isinstance(item, tuple) and not hasattr(item, "marks"):
                cases.append(pytest.param(lang, category, item[0], item[1], id=f"{lang}-{item[0]}"))
            else:
                phrase, expect = item.values
                cases.append(
                    pytest.param(
                        lang, category, phrase, expect, id=f"{lang}-{phrase}", marks=item.marks
                    )
                )
    return cases


def _plain(item) -> tuple[str, dict | None]:
    return item if isinstance(item, tuple) and not hasattr(item, "marks") else tuple(item.values)


def _seen(found: when_words.When | None) -> dict | None:
    if found is None:
        return None
    seen = {
        "day": found.day.isoformat() if found.day else "",
        "time": f"{found.clock:%H:%M}" if found.clock else "",
        "minutes": found.minutes,
        "repeat": found.repeat,
        "rrule": found.rrule,
        "ask": found.ask,
        "need": found.need,
    }
    return {k: v for k, v in seen.items() if v not in ("", None)}


def _matches(expect: dict | None, got: dict | None) -> bool:
    """Every expected field is read as expected, and no day, time or question is added."""
    if expect is None:
        return got is None
    if got is None:
        return False
    if any(got.get(key) != value for key, value in expect.items()):
        return False
    return all(key in expect or key not in got for key in ("day", "time", "minutes", "ask"))


def _request(lang: str, phrase: str) -> str:
    if phrase.lower().startswith(REQUEST_STARTS):
        return phrase
    return REMIND[lang].format(phrase=phrase)


@pytest.mark.parametrize(("lang", "category", "phrase", "expect"), _cases())
def test_phrase(lang, category, phrase, expect):
    assert _matches(expect, _seen(when_words.read(phrase, NOW, lang)))


@pytest.mark.parametrize(("lang", "category", "phrase", "expect"), _cases())
def test_phrase_inside_a_reminder_request(lang, category, phrase, expect):
    """The same phrase as a reminder request is read the same way."""
    assert _matches(expect, _seen(when_words.read(_request(lang, phrase), NOW, lang)))


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).lower().replace("’", "'").replace("ʼ", "'")
    return re.sub(r"\s+", " ", text).strip().strip(" .?!¿¡,")


def _strings_of(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".py":
        return [
            node.value
            for node in ast.walk(ast.parse(text))
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
        ]
    loaded = json.loads(text) if path.suffix == ".json" else tomllib.loads(text)
    found: list[str] = []

    def walk(value: object) -> None:
        if isinstance(value, str):
            found.append(value)
        elif isinstance(value, dict):
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(loaded)
    return found


def _existing_phrases() -> set[str]:
    """Every string literal of the other date, time, reminder and secretary tests."""
    words = re.compile(r"date|when|remind|secret|calc|time|calendar", re.IGNORECASE)
    files = {
        path
        for path in HERE.rglob("*")
        if path.suffix in (".py", ".json", ".toml") and words.search(path.name)
    }
    bench = HERE.parent / "src" / "gloxi" / "bench"
    files |= {path for path in bench.glob("calc*") if path.suffix in (".toml", ".json")}
    files.discard(Path(__file__).resolve())
    return {_norm(s) for path in files for s in _strings_of(path)}


def test_dataset_is_new_and_large():
    phrases = [_plain(item)[0] for _, _, table in _tables() for item in table]
    normalized = [_norm(p) for p in phrases]
    assert len(normalized) == len(set(normalized)), "a phrase is repeated"
    assert len(set(normalized)) >= 300
    for lang in LANGS:
        mine = [_plain(item)[0] for lg, _, table in _tables() if lg == lang for item in table]
        assert len(mine) >= 75, lang
    existing = _existing_phrases()
    repeated = sorted(p for p in normalized if p in existing)
    assert repeated == [], repeated
    for phrase in phrases:
        assert len(phrase) <= when_words.MAX_CHARS


def test_reference_moment_is_thursday_morning():
    assert datetime(2026, 12, 24, 10, 0) == NOW
    assert NOW.weekday() == 3
