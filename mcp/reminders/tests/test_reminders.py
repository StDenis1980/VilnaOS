# SPDX-License-Identifier: Apache-2.0
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from vilna_mcp_reminders import notify
from vilna_mcp_reminders.server import Reminders, Server
from vilna_mcp_reminders.store import MAX_REMINDERS, ReminderError, Store

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=timezone(timedelta(hours=1)))


@pytest.fixture
def reminders(tmp_path):
    return Reminders(Store(tmp_path / "reminders.json"), clock=lambda: NOW)


def test_in_minutes_rings_later_and_is_listed_nearest_first(reminders):
    far = reminders.set("зателефонувати мамі", at="2026-12-10T09:00+01:00")
    near = reminders.set("вимкнути плиту", in_minutes=20)
    assert datetime.fromisoformat(near["due"]) > NOW
    ids = [r["id"] for r in reminders.list()["reminders"]]
    assert ids == [near["id"], far["id"]]


def test_a_moment_in_the_past_or_a_bad_choice_of_time_is_refused(reminders):
    with pytest.raises(ReminderError):
        reminders.set("x", at="2026-12-09T11:00+01:00")
    with pytest.raises(ReminderError):
        reminders.set("x")
    with pytest.raises(ReminderError):
        reminders.set("x", in_minutes=5, at="2026-12-10T09:00+01:00")
    with pytest.raises(ReminderError):
        reminders.set("x", at="завтра ввечері")


def test_undo_of_set_and_of_cancel_brings_the_old_state_back(reminders):
    made = reminders.set("купити хліб", in_minutes=60)
    reminders.restore(made["undo_arguments"]["values"])
    assert reminders.list()["reminders"] == []
    again = reminders.set("купити хліб", in_minutes=60)
    gone = reminders.cancel(again["id"])
    assert reminders.list()["reminders"] == []
    reminders.restore(gone["undo_arguments"]["values"])
    assert [r["id"] for r in reminders.list()["reminders"]] == [again["id"]]


def test_there_is_a_limit_and_ids_are_not_reused(reminders):
    first = reminders.set("a", in_minutes=1)
    reminders.cancel(first["id"])
    assert reminders.set("b", in_minutes=1)["id"] != first["id"]
    for _ in range(MAX_REMINDERS - 1):
        reminders.set("c", in_minutes=1)
    with pytest.raises(ReminderError):
        reminders.set("d", in_minutes=1)


def test_a_damaged_file_does_not_stop_the_server(tmp_path):
    path = tmp_path / "reminders.json"
    path.write_text('{"items": [1, {"id": "r1"}, "x"], "next_id": "?"}')
    r = Reminders(Store(path), clock=lambda: NOW)
    assert r.list()["reminders"] == []
    assert r.set("ok", in_minutes=3)["id"] == "r1"
    assert path.stat().st_mode & 0o077 == 0


def test_the_server_checks_arguments_and_hides_nothing_in_errors(reminders):
    server = Server(reminders)
    bad = server.call("set", {"text": "x", "in_minutes": True})
    assert bad["isError"] is True
    assert server.call("set", {"text": "x", "danger": 1})["isError"] is True
    ok = server.call("set", {"text": "x", "in_minutes": 5})
    assert ok["isError"] is False and ok["structuredContent"]["id"] == "r1"


def test_the_notifier_shows_what_is_due_once_and_keeps_what_the_bus_refused(reminders):
    reminders.set("раз", in_minutes=1)
    reminders.set("пізніше", in_minutes=600)
    seen: list[str] = []
    later = NOW + timedelta(minutes=2)
    assert notify.check(reminders.store, later, lambda t, b: seen.append(t) or False) == 0
    assert [i["text"] for i in reminders.store.items()][0] == "раз"  # refused: kept
    assert notify.check(reminders.store, later, lambda t, b: seen.append(t) or True) == 1
    assert notify.check(reminders.store, later, lambda t, b: seen.append(t) or True) == 0
    assert seen == ["раз", "раз"]
    assert [i["text"] for i in reminders.store.items()] == ["пізніше"]


def test_a_reminder_missed_for_a_long_time_is_marked_late(reminders):
    reminders.set("минуле", in_minutes=1)
    bodies: list[str] = []
    notify.check(reminders.store, NOW + timedelta(hours=3), lambda t, b: bodies.append(b) or True)
    assert "late" in bodies[0]


def test_a_repeating_reminder_rings_again_on_the_next_allowed_day(reminders):
    # Friday 2026-12-11 at 07:00 local, weekdays only: after it rings, Monday is next.
    local = NOW.astimezone()
    friday = datetime(2026, 12, 11, 7, 0).astimezone()
    item = reminders.store.add("прокинутися", friday, local, "weekdays")
    shown = []
    after = datetime(2026, 12, 11, 7, 1).astimezone()
    assert notify.check(reminders.store, after, lambda t, b: shown.append(t) or True) == 1
    left = reminders.store.items()
    assert [i["id"] for i in left] == [item["id"]]
    nxt = datetime.fromisoformat(left[0]["due"])
    assert nxt > after and nxt.weekday() == 0 and (nxt.hour, nxt.minute) == (7, 0)


def test_a_repeat_that_the_bus_refused_keeps_its_old_moment(reminders):
    local = NOW.astimezone()
    due = datetime(2026, 12, 10, 7, 0).astimezone()
    item = reminders.store.add("щодня", due, local, "daily")
    after = datetime(2026, 12, 10, 7, 1).astimezone()
    assert notify.check(reminders.store, after, lambda t, b: False) == 0
    assert reminders.store.items()[0]["due"] == item["due"]


def test_an_unknown_repeat_is_refused_and_the_repeat_survives_cancel_and_undo(reminders):
    with pytest.raises(ReminderError):
        reminders.store.add("x", NOW + timedelta(hours=1), NOW, "hourly")
    made = reminders.set("зарядка", at="2026-12-10T07:00+01:00", repeat="weekdays")
    gone = reminders.cancel(made["id"])
    reminders.restore(gone["undo_arguments"]["values"])
    assert reminders.list()["reminders"][0]["repeat"] == "weekdays"


@pytest.mark.parametrize(
    ("first", "repeat", "rings"),
    [
        ("2026-12-14T09:00", "weekly", ["2026-12-21", "2026-12-28", "2027-01-04"]),
        ("2026-12-14T09:00", "fortnightly", ["2026-12-28", "2027-01-11", "2027-01-25"]),
        ("2027-01-31T09:00", "monthly", ["2027-02-28", "2027-03-31", "2027-04-30"]),
        ("2028-02-29T09:00", "yearly", ["2029-02-28", "2030-02-28", "2031-02-28"]),
    ],
)
def test_a_calendar_repeat_keeps_its_day_and_time(reminders, first, repeat, rings):
    due = datetime.fromisoformat(first).astimezone()
    reminders.store.add("звіт", due, due - timedelta(days=1), repeat)
    seen = []
    for _ in rings:
        now = datetime.fromisoformat(reminders.store.items()[0]["due"]) + timedelta(minutes=1)
        assert reminders.store.take_due(now)
        seen.append(datetime.fromisoformat(reminders.store.items()[0]["due"]))
    assert [(f"{d:%Y-%m-%d}", d.hour) for d in seen] == [(day, 9) for day in rings]


def test_rings_missed_while_off_are_shown_once_and_the_rhythm_stays(reminders):
    due = datetime(2026, 12, 14, 9, 0).astimezone()
    reminders.store.add("звіт", due, due - timedelta(days=1), "fortnightly")
    much_later = datetime(2027, 1, 20, 12, 0).astimezone()
    assert len(reminders.store.take_due(much_later)) == 1
    assert reminders.store.items()[0]["due"].startswith("2027-01-25T09:00")


def test_cancel_and_undo_keep_the_day_of_a_monthly_reminder(reminders):
    made = reminders.set("оренда", at="2027-01-31T09:00", repeat="monthly")
    due = datetime.fromisoformat(made["due"])
    reminders.store.take_due(due + timedelta(minutes=1))  # now on 28 February
    gone = reminders.cancel(made["id"])
    reminders.restore(gone["undo_arguments"]["values"])
    reminders.store.take_due(datetime(2027, 2, 28, 9, 1).astimezone())
    assert reminders.store.items()[0]["due"].startswith("2027-03-31")


def test_the_folder_the_notifier_needs_writable_exists_from_boot():
    """systemd does not start a unit whose ReadWritePaths is missing (VM, Build20.19)."""
    data = Path(__file__).resolve().parents[1] / "data"
    unit = (data / "vilna-reminders.service").read_text()
    made = [
        line.split()[1]
        for line in (data / "vilna-reminders.tmpfiles").read_text().splitlines()
        if line.startswith("d ")
    ]
    needed = [x.split("=", 1)[1] for x in unit.splitlines() if x.startswith("ReadWritePaths=")]
    assert needed and set(needed) <= set(made)
