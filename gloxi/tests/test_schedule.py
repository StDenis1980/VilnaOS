# SPDX-License-Identifier: GPL-3.0-or-later
"""The daily digest at a chosen time: what is read as a request, when it is due, who tells it."""

from datetime import date, datetime, time

import pytest
from test_morning_digest import EVENTS, GOOD_BACKUP, Tools

from gloxi import schedule
from gloxi.service import EventView, deliver_schedule


@pytest.mark.parametrize(
    ("text", "at"),
    [
        ("Щоранку о 8:00 показуй мені дайджест", time(8, 0)),
        ("Every morning at 8 give me the briefing", time(8, 0)),
        ("Cada mañana a las 8:30 el resumen de hoy", time(8, 30)),
        ("Codziennie rano o 7.45 podsumowanie dnia", time(7, 45)),
        ("Every day at 7pm the daily digest", time(19, 0)),
    ],
)
def test_a_daily_time_is_read(text, at):
    assert schedule.parse(text) == schedule.Request("set", at)


@pytest.mark.parametrize(
    "text",
    ["скасуй щоденний дайджест", "Stop the daily digest", "не показуй більше дайджест"],
)
def test_turning_it_off_is_read(text):
    assert schedule.parse(text) == schedule.Request("off")


@pytest.mark.parametrize(
    "text",
    [
        "Що на сьогодні?",
        "Morning digest",
        "Every morning at 8 call mum",
        "Remind me every day at 8",
    ],
)
def test_other_messages_are_left_to_the_rest(text):
    assert schedule.parse(text) is None


def test_set_keeps_the_time_and_off_forgets_it(tmp_path):
    store = schedule.Store(tmp_path / "s" / "schedule.json")
    now = datetime(2026, 12, 21, 18, 0)
    assert "08:00" in schedule.handle(store, "Every morning at 8 the digest", "en", now)
    kept = store.load()
    assert kept["at"] == time(8, 0)
    # Asked after 8:00: today's is not told at once.
    assert kept["last"] == now.date()
    assert (store.path.stat().st_mode & 0o777) == 0o600
    assert schedule.handle(store, "stop the daily digest", "en") == schedule.SAY["en"]["off"]
    assert store.load() is None
    assert schedule.handle(store, "stop the daily digest", "en") == schedule.SAY["en"]["none"]


def test_asked_before_its_time_the_first_one_is_today(tmp_path):
    store = schedule.Store(tmp_path / "schedule.json")
    schedule.handle(store, "Every morning at 8 the digest", "en", datetime(2026, 12, 21, 6, 0))
    assert store.load()["last"] is None


def test_a_broken_file_means_no_schedule(tmp_path):
    path = tmp_path / "schedule.json"
    path.write_text("{not json")
    assert schedule.Store(path).load() is None


def test_due_once_a_day_after_its_time_and_not_much_later():
    at = time(8, 0)
    assert not schedule.due(at, None, datetime(2026, 12, 21, 7, 59))
    assert schedule.due(at, None, datetime(2026, 12, 21, 8, 0))
    assert schedule.due(at, date(2026, 12, 20), datetime(2026, 12, 21, 9, 30))
    assert not schedule.due(at, date(2026, 12, 21), datetime(2026, 12, 21, 9, 30))
    # The computer was off all morning: no "good morning" at night.
    assert not schedule.due(at, None, datetime(2026, 12, 21, 22, 0))


class Controller:
    busy = False

    def __init__(self, tools):
        self.conversation = type("C", (), {"tools": tools, "ui_lang": "en", "user_turn": 1})()


class Notes(EventView):
    def __init__(self, clients=True):
        super().__init__()
        self.notes: list[str] = []
        self.clients = clients

    def has_clients(self):
        return self.clients

    def append_answer(self, piece):
        self.notes.append(piece)

    def start_answer(self, label):
        pass

    def finish_answer(self, quiet=False):
        assert quiet  # what the schedule tells is never read aloud


def service(tools, view):
    import threading

    return type(
        "S", (), {"controller": Controller(tools), "view": view, "_submit_lock": threading.Lock()}
    )()


def test_the_digest_is_told_once_to_an_open_window(tmp_path):
    store = schedule.Store(tmp_path / "schedule.json")
    store.save(time(8, 0), date(2026, 12, 20))
    view = Notes()
    svc = service(
        Tools({"list_events": EVENTS, "status": GOOD_BACKUP, "hardware_health": {}}), view
    )
    morning = datetime(2026, 12, 21, 8, 5)
    assert deliver_schedule(svc, store, morning)
    assert "Dentist" in view.notes[0] and "08:00" in view.notes[0]
    assert not deliver_schedule(svc, store, morning.replace(minute=40))
    assert len(view.notes) == 1


def test_no_open_window_or_a_busy_turn_waits(tmp_path):
    store = schedule.Store(tmp_path / "schedule.json")
    store.save(time(8, 0), None)
    morning = datetime(2026, 12, 21, 8, 5)
    tools = Tools({"list_events": EVENTS})
    assert not deliver_schedule(service(tools, Notes(clients=False)), store, morning)
    busy = service(tools, Notes())
    busy.controller.busy = True
    assert not deliver_schedule(busy, store, morning)
    assert store.load()["last"] is None and not tools.calls
