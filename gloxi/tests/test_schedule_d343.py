# SPDX-License-Identifier: GPL-3.0-or-later
"""D343: the daily digest's grace hours past midnight, and times that carry a zone.

Fixed clocks only: no sleeping, no wall time. A moving clock is simulated as UTC
instants turned into naive local wall time with zoneinfo, as the service hands
`schedule.due` a naive local `datetime.now()`. All names and data are invented.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pytest
from test_morning_digest import EVENTS, GOOD_BACKUP, Tools
from test_schedule import Notes, service

from gloxi import schedule
from gloxi.service import deliver_schedule

TICK = timedelta(seconds=30)


def zone(name):
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError:
        pytest.skip(f"no zone data for {name}")


def wall(instant, name):
    return instant.astimezone(zone(name)).replace(tzinfo=None)


def make_service():
    return service(
        Tools({"list_events": EVENTS, "status": GOOD_BACKUP, "hardware_health": {}}), Notes()
    )


def run_clock(store, walls, svc=None):
    svc = svc or make_service()
    return [now for now in walls if deliver_schedule(svc, store, now)]


def ticks(start_utc, hours, name, *, asleep=()):
    """Naive wall times every 30 s; `asleep` = UTC (from, to) spans with no tick."""
    out, t, end = [], start_utc, start_utc + timedelta(hours=hours)
    while t < end:
        if not any(a <= t < b for a, b in asleep):
            out.append(wall(t, name))
        t += TICK
    return out


def store_at(tmp_path, at, last=None):
    store = schedule.Store(tmp_path / "gloxi" / "schedule.json")
    store.save(at, last)
    return store


# --- grace hours past midnight ---------------------------------------------


@pytest.mark.parametrize(
    ("at", "now", "expected"),
    [
        (time(23, 30), datetime(2026, 12, 22, 0, 30), True),
        (time(23, 30), datetime(2026, 12, 22, 4, 30), True),  # exactly 5 h
        (time(23, 30), datetime(2026, 12, 22, 4, 30, 1), False),
        (time(23, 59), datetime(2026, 12, 22, 0, 0), True),
        (time(22, 0), datetime(2026, 12, 22, 3, 0), True),
        (time(22, 0), datetime(2026, 12, 22, 3, 0, 1), False),
        (time(19, 0), datetime(2026, 12, 22, 0, 0), True),  # exactly 5 h after, inclusive
        (time(19, 0), datetime(2026, 12, 22, 0, 0, 1), False),
        (time(19, 30), datetime(2026, 12, 22, 0, 0), True),
        (time(18, 0), datetime(2026, 12, 22, 0, 30), False),
        (time(23, 30), datetime(2026, 12, 21, 23, 0), False),  # before its time, same day
        (time(8, 0), datetime(2026, 12, 22, 0, 30), False),  # a morning time has no grace at night
    ],
)
def test_grace_past_midnight_boundaries(at, now, expected):
    assert schedule.due(at, now.date() - timedelta(days=2), now) is expected
    assert schedule.due(at, None, now) is expected


@pytest.mark.parametrize(
    ("at", "now"),
    [
        (time(23, 30), datetime(2026, 12, 22, 0, 30)),
        (time(22, 0), datetime(2026, 12, 22, 2, 0)),
    ],
)
def test_yesterdays_digest_already_told_is_not_told_again_after_midnight(at, now):
    assert not schedule.due(at, now.date() - timedelta(days=1), now)
    assert not schedule.due(at, now.date(), now)


def test_missed_late_digest_is_told_after_midnight_and_again_that_evening(tmp_path):
    # Asleep 23:00-00:30 (UTC = wall here): the 23:30 digest is missed, told on waking,
    # and the next evening's one is still told at 23:30.
    store = store_at(tmp_path, time(23, 30), date(2026, 12, 20))
    asleep = [
        (datetime(2026, 12, 21, 23, 0, tzinfo=UTC), datetime(2026, 12, 22, 0, 30, tzinfo=UTC))
    ]
    walls = ticks(datetime(2026, 12, 21, 12, 0, tzinfo=UTC), 40, "UTC", asleep=asleep)
    told = run_clock(store, walls)
    assert told == [datetime(2026, 12, 22, 0, 30), datetime(2026, 12, 22, 23, 30)]
    assert store.load()["last"] == date(2026, 12, 22)


def test_told_late_digest_is_not_repeated_after_midnight(tmp_path):
    store = store_at(tmp_path, time(23, 30), date(2026, 12, 20))
    walls = ticks(datetime(2026, 12, 21, 20, 0, tzinfo=UTC), 30, "UTC")
    told = run_clock(store, walls)
    assert told == [datetime(2026, 12, 21, 23, 30), datetime(2026, 12, 22, 23, 30)]


def test_late_digest_across_new_year_and_leap_day(tmp_path):
    store = store_at(tmp_path, time(23, 30), date(2026, 12, 30))
    asleep = [(datetime(2026, 12, 31, 23, 0, tzinfo=UTC), datetime(2027, 1, 1, 1, 0, tzinfo=UTC))]
    walls = ticks(datetime(2026, 12, 31, 12, 0, tzinfo=UTC), 14, "UTC", asleep=asleep)
    assert run_clock(store, walls) == [datetime(2027, 1, 1, 1, 0)]
    assert store.load()["last"] == date(2026, 12, 31)

    leap = store_at(tmp_path / "leap", time(23, 30), date(2028, 2, 27))
    asleep = [(datetime(2028, 2, 28, 23, 0, tzinfo=UTC), datetime(2028, 2, 29, 1, 0, tzinfo=UTC))]
    walls = ticks(datetime(2028, 2, 28, 12, 0, tzinfo=UTC), 14, "UTC", asleep=asleep)
    assert run_clock(leap, walls) == [datetime(2028, 2, 29, 1, 0)]
    assert leap.load()["last"] == date(2028, 2, 28)


@pytest.mark.parametrize(
    ("text", "now"),
    [
        ("Every day at 23:30 the daily digest", datetime(2026, 12, 22, 0, 30)),
        ("Every day at 22:00 the daily digest", datetime(2026, 12, 22, 2, 59)),
        ("Щодня о 23:30 дайджест", datetime(2026, 12, 22, 4, 30)),
    ],
)
def test_set_after_midnight_within_the_grace_is_not_told_at_once(tmp_path, text, now):
    store = schedule.Store(tmp_path / "schedule.json")
    assert schedule.handle(store, text, None, now) is not None
    kept = store.load()
    assert kept["last"] == now.date() - timedelta(days=1)
    assert not run_clock(store, [now, now + timedelta(minutes=30)])
    assert run_clock(store, [datetime.combine(now.date(), kept["at"])]) == [
        datetime.combine(now.date(), kept["at"])
    ]


def test_set_after_midnight_past_the_grace_keeps_the_old_rule(tmp_path):
    store = schedule.Store(tmp_path / "schedule.json")
    schedule.handle(
        store, "Every day at 22:00 the daily digest", "en", datetime(2026, 12, 22, 3, 1)
    )
    assert store.load()["last"] is None


def test_set_in_the_morning_is_unchanged(tmp_path):
    store = schedule.Store(tmp_path / "schedule.json")
    schedule.handle(store, "Every morning at 8 the digest", "en", datetime(2026, 12, 22, 6, 0))
    assert store.load()["last"] is None
    schedule.handle(store, "Every morning at 8 the digest", "en", datetime(2026, 12, 22, 9, 0))
    assert store.load()["last"] == date(2026, 12, 22)


# --- DST --------------------------------------------------------------------


def test_late_digest_missed_on_the_night_clocks_go_back(tmp_path):
    # Europe/Madrid, 25.10.2026: 03:00 -> 02:00. Asleep 23:00-01:00 UTC (01:00-02:00 CEST,
    # then the repeated hour); waking at 02:30 CET is 4 h of wall clock after 23:30.
    store = store_at(tmp_path, time(23, 30), date(2026, 10, 23))
    asleep = [
        (datetime(2026, 10, 24, 21, 0, tzinfo=UTC), datetime(2026, 10, 25, 1, 30, tzinfo=UTC))
    ]
    walls = ticks(datetime(2026, 10, 24, 12, 0, tzinfo=UTC), 40, "Europe/Madrid", asleep=asleep)
    told = run_clock(store, walls)
    assert told[0] == datetime(2026, 10, 25, 2, 30)
    # Yesterday's missed digest after midnight and today's own one fall on the same date.
    assert told == [datetime(2026, 10, 25, 2, 30), datetime(2026, 10, 25, 23, 30)]


def test_late_digest_missed_on_the_night_clocks_go_forward(tmp_path):
    # Europe/Madrid, 28.03.2027: 02:00 -> 03:00. Asleep 22:30-01:30 UTC; waking 03:30 CEST.
    store = store_at(tmp_path, time(23, 30), date(2027, 3, 26))
    asleep = [(datetime(2027, 3, 27, 22, 30, tzinfo=UTC), datetime(2027, 3, 28, 1, 30, tzinfo=UTC))]
    walls = ticks(datetime(2027, 3, 27, 12, 0, tzinfo=UTC), 40, "Europe/Madrid", asleep=asleep)
    told = run_clock(store, walls)
    assert told == [datetime(2027, 3, 28, 3, 30), datetime(2027, 3, 28, 23, 30)]


def test_late_digest_told_on_the_night_clocks_go_back_is_told_once(tmp_path):
    store = store_at(tmp_path, time(23, 30), date(2026, 10, 23))
    walls = ticks(datetime(2026, 10, 24, 12, 0, tzinfo=UTC), 40, "Europe/Madrid")
    assert run_clock(store, walls) == [
        datetime(2026, 10, 24, 23, 30),
        datetime(2026, 10, 25, 23, 30),
    ]


@pytest.mark.parametrize("name", ["Europe/Madrid", "America/New_York", "Australia/Lord_Howe"])
@pytest.mark.parametrize(
    "start", [datetime(2027, 3, 1, 12, tzinfo=UTC), datetime(2026, 10, 20, 12, tzinfo=UTC)]
)
@pytest.mark.parametrize("hour", [0, 2, 8, 19, 21, 23])
def test_never_twice_on_one_local_day_around_dst(tmp_path, name, start, hour):
    zone(name)
    store = store_at(tmp_path, time(hour, 30), (start - timedelta(days=2)).date())
    told = run_clock(store, ticks(start, 24 * 40, name))
    days = [t.date() for t in told]
    assert len(days) == len(set(days))
    assert 39 <= len(told) <= 41


# --- times that carry a zone ------------------------------------------------


@pytest.mark.parametrize("name", ["Europe/Madrid", "America/New_York", "Pacific/Kiritimati", "UTC"])
def test_due_reads_an_aware_clock_by_its_own_wall_time(name):
    tz = zone(name)
    assert schedule.due(time(8, 0), None, datetime(2026, 12, 21, 8, 5, tzinfo=tz))
    assert not schedule.due(time(8, 0), None, datetime(2026, 12, 21, 7, 55, tzinfo=tz))
    assert not schedule.due(time(8, 0), date(2026, 12, 21), datetime(2026, 12, 21, 9, 0, tzinfo=tz))
    assert schedule.due(time(23, 30), None, datetime(2026, 12, 22, 0, 30, tzinfo=tz))


def test_due_accepts_a_time_with_a_zone():
    assert schedule.due(
        time(8, 0, tzinfo=zone("Europe/Madrid")), None, datetime(2026, 12, 21, 8, 5)
    )


@pytest.mark.parametrize("stored", ["08:00+02:00", "08:00Z", "08:00:00-05:00", "08:00+00:00"])
def test_a_time_with_an_offset_in_the_file_is_that_wall_time(tmp_path, stored):
    path = tmp_path / "schedule.json"
    path.write_text(json.dumps({"at": stored, "last": "2026-12-20"}))
    store = schedule.Store(path)
    kept = store.load()
    assert kept == {"at": time(8, 0), "last": date(2026, 12, 20)}
    assert kept["at"].tzinfo is None
    told = run_clock(store, [datetime(2026, 12, 21, 7, 55), datetime(2026, 12, 21, 8, 5)])
    assert told == [datetime(2026, 12, 21, 8, 5)]
    assert json.loads(path.read_text())["at"] == "08:00"


def test_told_day_for_a_morning_digest_is_today():
    assert schedule.told_day(time(8, 0), datetime(2026, 12, 21, 8, 5)) == date(2026, 12, 21)
    assert schedule.told_day(time(8, 0), datetime(2026, 12, 21, 13, 0)) == date(2026, 12, 21)
    assert schedule.told_day(time(23, 30), datetime(2026, 12, 22, 0, 30)) == date(2026, 12, 21)
    assert schedule.told_day(time(23, 30), datetime(2026, 12, 21, 23, 30)) == date(2026, 12, 21)


# --- a store that cannot be written, and broken files -----------------------


class FlakyStore(schedule.Store):
    failing = True

    def save(self, at, last):
        if self.failing:
            raise PermissionError("read-only")
        super().save(at, last)


def calendar_calls(svc):
    return [c for c in svc.controller.conversation.tools.calls if c[0] == "calendar_list_events"]


def test_failed_save_tells_the_same_digest_once_writing_works(tmp_path, monkeypatch):
    good = store_at(tmp_path, time(8, 0), date(2026, 12, 20))
    monkeypatch.setattr(schedule, "schedule_path", lambda env=None: good.path)
    built = []

    class DefaultFlaky(FlakyStore):
        def __init__(self, path=None):
            super().__init__(path)
            built.append(self)

    monkeypatch.setattr(schedule, "Store", DefaultFlaky)
    svc = make_service()
    morning = datetime(2026, 12, 21, 8, 0)
    for i in range(4):
        with pytest.raises(PermissionError):
            deliver_schedule(svc, now=morning + TICK * i)
    assert len(built) == 4  # the service makes a new store every tick
    assert len(calendar_calls(svc)) == 1
    assert len(svc.view.notes) == 1  # told, once; only the mark could not be written
    assert good.load()["last"] == date(2026, 12, 20)

    DefaultFlaky.failing = False
    assert deliver_schedule(svc, now=morning + TICK * 4)
    assert len(calendar_calls(svc)) == 1
    assert len(svc.view.notes) == 1
    assert "Dentist" in svc.view.notes[0]
    assert good.load()["last"] == date(2026, 12, 21)
    assert getattr(svc, "_schedule_pending", None) is None
    assert not deliver_schedule(svc, now=morning + TICK * 5)
    assert len(svc.view.notes) == 1


@pytest.mark.parametrize("end", ["off", "expired"])
def test_pending_digest_is_dropped_when_it_is_no_longer_due(tmp_path, end):
    good = store_at(tmp_path, time(8, 0), date(2026, 12, 20))
    store = FlakyStore(good.path)
    svc = make_service()
    with pytest.raises(PermissionError):
        deliver_schedule(svc, store, datetime(2026, 12, 21, 8, 0))
    assert getattr(svc, "_schedule_pending", None) is not None
    if end == "off":
        good.clear()
        assert not deliver_schedule(svc, store, datetime(2026, 12, 21, 8, 1))
    else:
        assert not deliver_schedule(svc, store, datetime(2026, 12, 21, 13, 1))
    assert getattr(svc, "_schedule_pending", None) is None
    assert len(svc.view.notes) == 1


def test_pending_digest_is_not_reused_on_another_day_or_for_another_time(tmp_path):
    good = store_at(tmp_path, time(8, 0), date(2026, 12, 20))
    store = FlakyStore(good.path)
    svc = make_service()
    with pytest.raises(PermissionError):
        deliver_schedule(svc, store, datetime(2026, 12, 21, 8, 0))
    # Next day, with no look in between.
    with pytest.raises(PermissionError):
        deliver_schedule(svc, store, datetime(2026, 12, 22, 8, 0))
    assert len(calendar_calls(svc)) == 2
    good.save(time(9, 0), None)
    store.failing = False
    assert deliver_schedule(svc, store, datetime(2026, 12, 22, 9, 0))
    assert len(calendar_calls(svc)) == 3
    assert len(svc.view.notes) == 3  # each day's and the new time's, none twice


@pytest.mark.parametrize(
    "body",
    ["[" * 200_000, '{"at": ' * 100_000, "[" * 5 + "]" * 5],
    ids=["deep-list", "deep-object", "list"],
)
def test_deeply_nested_file_is_no_crash(tmp_path, body):
    path = tmp_path / "schedule.json"
    path.write_text(body)
    store = schedule.Store(path)
    assert store.load() is None
    assert not deliver_schedule(make_service(), store, datetime(2026, 12, 21, 8, 5))


@pytest.mark.parametrize(
    "stored",
    ["08:00\x00", "08\x00", "08:00:00\x00", "08:00+02:00\x00", "\x0008:00"],
)
def test_a_nul_in_the_stored_time_is_no_schedule(tmp_path, stored):
    path = tmp_path / "schedule.json"
    path.write_text(json.dumps({"at": stored, "last": None}))
    store = schedule.Store(path)
    assert store.load() is None
    assert not deliver_schedule(make_service(), store, datetime(2026, 12, 21, 8, 5))


@pytest.mark.parametrize(
    ("stored", "expected"),
    [("08:00", time(8, 0)), ("08:00:30", time(8, 0, 30)), ("0800", time(8, 0))],
)
def test_plain_stored_times_are_still_read(tmp_path, stored, expected):
    path = tmp_path / "schedule.json"
    path.write_text(json.dumps({"at": stored, "last": None}))
    assert schedule.Store(path).load() == {"at": expected, "last": None}
