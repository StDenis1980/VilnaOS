# SPDX-License-Identifier: GPL-3.0-or-later
"""Quiet hours, quiet weekends and the weekly check of disk and backups."""

import re
from datetime import date, datetime, time

import pytest
from test_morning_digest import GOOD_BACKUP, HEALTH, Tools
from test_schedule import Notes, service

from gloxi import schedule
from gloxi.service import deliver_schedule

# 21.12.2026 is a Monday.
MONDAY = datetime(2026, 12, 21, 12, 0)


def day(number: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, 21 + number, hour, minute)


@pytest.mark.parametrize(
    "text",
    [
        "Тихі години з 22:00 до 7:00",
        "Не турбуй мене з 10 вечора до 7 ранку",
        "Quiet hours from 22 to 7",
        "Do not disturb me from 10pm to 7am",
        "Horas de silencio de 22 a 7",
        "Ciche godziny od 22 do 7",
        "Ruhezeit von 22 bis 7 Uhr",
        "Heures calmes de 22h à 7h",
        "Ore di silenzio dalle 22 alle 7",
        "Horas de silêncio das 22 às 7",
        "Hores de silenci de 22 a 7",
    ],
)
def test_quiet_hours_are_read(text):
    assert schedule.parse(text) == schedule.Request("quiet", time(22, 0), time(7, 0))


@pytest.mark.parametrize(
    "text",
    [
        "Не надсилай сповіщень на вихідних",
        "На вихідних не турбуй",
        "Тихі вихідні",
        "No notifications on weekends",
        "Don't notify me on weekends",
        "No me avises el fin de semana",
        "Nie powiadamiaj mnie w weekendy",
        "Am Wochenende keine Benachrichtigungen",
        "Pas de notifications le week-end",
        "Niente notifiche nel fine settimana",
        "Sem notificações ao fim de semana",
        "Sense notificacions el cap de setmana",
        # Not "stop the daily digest": only the weekends go quiet.
        "Не показуй дайджест на вихідних",
    ],
)
def test_quiet_weekends_are_read(text):
    assert schedule.parse(text) == schedule.Request("weekend")


@pytest.mark.parametrize(
    ("text", "number", "at"),
    [
        ("Щопонеділка о 10 перевіряй диск і копії", 0, time(10, 0)),
        ("Перевіряй диск і резервні копії щотижня", 0, time(10, 0)),
        ("Every Friday at 18 check the disk and the backups", 4, time(18, 0)),
        ("Check my backups every week", 0, time(10, 0)),
        ("Cada martes a las 9 revisa el disco y las copias", 1, time(9, 0)),
        ("W każdą środę o 11 sprawdź dysk i kopie", 2, time(11, 0)),
        ("Jeden Donnerstag um 9 Festplatte und Sicherungen prüfen", 3, time(9, 0)),
        ("Chaque samedi à 10 vérifie le disque et les sauvegardes", 5, time(10, 0)),
    ],
)
def test_a_weekly_check_is_read(text, number, at):
    assert schedule.parse(text) == schedule.Request("check", at, day=number)


@pytest.mark.parametrize(
    "text",
    [
        "Увімкни не турбувати",
        "Turn on do not disturb",
        "Do not disturb me today from 14 to 15",
        "Are there quiet hours from 22 to 7?",
        "Нагадай на вихідних подзвонити мамі",
        "Які в мене плани на вихідні?",
        "Make backups weekly",
        "Роби копії щотижня",
        "Check the disk",
        "Every Monday at 10 check the mail",
        # Orders to the mail and the secretary, one-off wishes and questions (review of #1155).
        "I have no plans for the weekend, notify Ann",
        "на вихідних не буду вдома, напиши Олі що не турбувати",
        "не турбуй мене в ці вихідні",
        "Do not notify me this weekend",
        "Не надсилай сповіщень наступні вихідні",
        "не показуй дайджест у ці вихідні",
        "скільки сповіщень не прийшло на вихідних",
        "the meeting is from 10 to 12, do not disturb",
        "Do not disturb me from 14 to 15",
        "Tell Ann quiet hours are from 22 to 7",
        "Напиши Олі, що я щопонеділка перевіряю диск і копії",
    ],
)
def test_other_messages_are_left_to_the_rest(text):
    assert schedule.parse(text) is None


@pytest.mark.parametrize("lang", sorted(schedule.SAY))
def test_the_words_offered_to_undo_work(lang):
    """Each confirmation quotes what to say to turn the thing off again."""
    for key, action in (
        ("set", "off"),
        ("quiet_set", "quiet_off"),
        ("weekend_set", "weekend_off"),
        ("check_set", "check_off"),
    ):
        said = re.findall(r'[«„"]\s?(.+?)\s?[»”“"]', schedule.SAY[lang][key])[-1]
        assert schedule.parse(said) == schedule.Request(action), said


def tools(**more):
    return Tools(
        {"list_events": {"events": []}, "status": GOOD_BACKUP, "hardware_health": HEALTH, **more}
    )


def test_quiet_hours_move_the_digest_to_their_end(tmp_path):
    store = schedule.Store(tmp_path / "schedule.json")
    schedule.handle(store, "Every morning at 6 the digest", "en", day(0, 12))
    told = schedule.handle(store, "Quiet hours from 22 to 8", "en", day(0, 12))
    assert "08:00" in told
    view = Notes()
    svc = service(tools(), view)
    assert not deliver_schedule(svc, store, day(1, 6, 5))
    assert deliver_schedule(svc, store, day(1, 8, 0))
    assert not deliver_schedule(svc, store, day(1, 9, 0))
    assert len(view.notes) == 1


def test_nothing_is_told_in_quiet_hours_even_within_the_grace(tmp_path):
    store = schedule.Store(tmp_path / "schedule.json")
    schedule.handle(store, "Every day at 20:00 the daily digest", "en", day(0, 12))
    schedule.handle(store, "Quiet hours from 22 to 7", "en", day(0, 12))
    svc = service(tools(), Notes())
    assert not deliver_schedule(svc, store, day(0, 22, 30))


def test_a_quiet_weekend_skips_the_digest_and_postpones_the_check(tmp_path):
    store = schedule.Store(tmp_path / "schedule.json")
    schedule.handle(store, "Every morning at 8 the digest", "en", day(4, 12))
    schedule.handle(store, "Every Saturday at 10 check the disk and backups", "en", day(4, 12))
    schedule.handle(store, "No notifications on weekends", "en", day(4, 12))
    view = Notes()
    svc = service(tools(), view)
    assert not deliver_schedule(svc, store, day(5, 10, 30))
    assert not deliver_schedule(svc, store, day(6, 8, 30))
    # Monday: the digest, then the check that waited.
    assert deliver_schedule(svc, store, day(7, 10, 30))
    assert deliver_schedule(svc, store, day(7, 10, 31))
    assert not deliver_schedule(svc, store, day(7, 10, 32))
    assert "disk" in view.notes[1]
    assert schedule.handle(store, "notify me on weekends too", "en") and not store.weekends_off()


def test_the_weekly_check_tells_disk_and_backups_once_a_week(tmp_path):
    store = schedule.Store(tmp_path / "schedule.json")
    schedule.handle(store, "Every Monday at 10 check the disk and backups", "en", MONDAY)
    programs = tools()
    view = Notes()
    svc = service(programs, view)
    assert not deliver_schedule(svc, store, day(0, 13))
    assert deliver_schedule(svc, store, day(7, 10))
    assert not deliver_schedule(svc, store, day(8, 10))
    assert [name for name, _ in programs.calls] == [
        programs.function_for("org.vilna.mcp.backup", "status"),
        programs.function_for("org.vilna.mcp.hardware", "hardware_health"),
    ]
    # Low space is said; the battery of the same answer is the digest's business.
    assert "3.2" in view.notes[0] and "battery" not in view.notes[0].lower()


def test_turning_one_thing_off_keeps_the_others(tmp_path):
    store = schedule.Store(tmp_path / "schedule.json")
    for text in (
        "Every morning at 8 the digest",
        "Quiet hours from 22 to 7",
        "Every Monday at 10 check the disk and backups",
    ):
        schedule.handle(store, text, "en", MONDAY)
    schedule.handle(store, "stop the daily digest", "en")
    assert store.load() is None and store.quiet() and store.check()
    schedule.handle(store, "turn off quiet hours", "en")
    schedule.handle(store, "stop the weekly check", "en")
    assert not store.path.exists()


@pytest.mark.parametrize(
    "body", ['{"quiet": "22"}', '{"quiet": [1, 2]}', '{"check": {"day": 9}}', "[]"]
)
def test_a_broken_file_is_no_setting(tmp_path, body):
    path = tmp_path / "schedule.json"
    path.write_text(body)
    store = schedule.Store(path)
    assert store.quiet() is None and store.check() is None and not schedule.muted(store, MONDAY)
    assert store.load() is None


def test_the_check_is_not_told_on_the_day_it_is_set(tmp_path):
    store = schedule.Store(tmp_path / "schedule.json")
    schedule.handle(store, "Every Monday at 10 check the disk and backups", "en", MONDAY)
    assert store.check()["last"] == date(2026, 12, 21)
