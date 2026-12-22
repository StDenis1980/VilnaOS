# SPDX-License-Identifier: GPL-3.0-or-later
"""The daily digest against the clock: DST, midnight, zone changes, sleep, twice a day, a bad file.

Every clock here is a fixed or simulated one: no sleeping, no wall time. The
service hands `schedule.due` a naive local `datetime.now()`, so a moving clock is
simulated as UTC instants turned into naive local wall time with zoneinfo.
Known faults are `xfail(strict=True)`: the assertion says what should hold.
"""

from __future__ import annotations

import contextlib
import json
import math
import os
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pytest
from test_morning_digest import EVENTS, GOOD_BACKUP, NOW, Tools
from test_schedule import Notes, service

from gloxi import schedule
from gloxi.morning_digest import SAY, MorningDigest
from gloxi.service import deliver_schedule

DAY = 86400
TICK = timedelta(seconds=30)  # the service looks every half minute


def zone(name):
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError:
        pytest.skip(f"no zone data for {name}")


def wall(instant, name):
    """What datetime.now() shows for this UTC instant on a computer set to the zone."""
    return instant.astimezone(zone(name)).replace(tzinfo=None)


def tools():
    return Tools({"list_events": EVENTS, "status": GOOD_BACKUP, "hardware_health": {}})


def run_clock(store, walls, svc=None):
    """Hand each wall time to deliver_schedule; return the wall times it told the digest."""
    svc = svc or service(tools(), Notes())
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


# --- DST -------------------------------------------------------------------


def test_spring_forward_a_time_that_does_not_exist_is_told_once_after_the_jump(tmp_path):
    # Europe/Madrid, 28.03.2027: 02:00 -> 03:00, 02:30 never shows on the clock.
    store = store_at(tmp_path, time(2, 30), date(2027, 3, 27))
    walls = ticks(datetime(2027, 3, 27, 23, 0, tzinfo=UTC), 12, "Europe/Madrid")
    assert not any(w.time() == time(2, 30) for w in walls)
    told = run_clock(store, walls)
    assert len(told) == 1
    assert told[0] == datetime(2027, 3, 28, 3, 0)
    assert store.load()["last"] == date(2027, 3, 28)


def test_fall_back_a_time_seen_twice_is_told_once(tmp_path):
    # Europe/Madrid, 25.10.2026: 03:00 -> 02:00, 02:30 shows twice (fold 0 and 1).
    store = store_at(tmp_path, time(2, 30), date(2026, 10, 24))
    walls = ticks(datetime(2026, 10, 24, 22, 0, tzinfo=UTC), 12, "Europe/Madrid")
    assert sum(w.time() == time(2, 30) for w in walls) == 2
    told = run_clock(store, walls)
    assert told == [datetime(2026, 10, 25, 2, 30)]


@pytest.mark.parametrize("fold", [0, 1])
def test_due_ignores_fold_on_a_naive_clock(fold):
    now = datetime(2026, 10, 25, 2, 30, fold=fold)
    assert schedule.due(time(2, 30), None, now)
    assert not schedule.due(time(2, 30), date(2026, 10, 25), now)


def test_a_normal_morning_across_a_dst_week_is_one_a_day(tmp_path):
    store = store_at(tmp_path, time(8, 0), date(2027, 3, 24))
    walls = ticks(datetime(2027, 3, 24, 23, 0, tzinfo=UTC), 24 * 7, "Europe/Madrid")
    told = run_clock(store, walls)
    assert [t.date() for t in told] == [date(2027, 3, 25) + timedelta(days=i) for i in range(7)]
    assert all(t.time() == time(8, 0) for t in told)


# --- midnight, year end, leap day -----------------------------------------


@pytest.mark.parametrize(
    ("last", "now"),
    [
        (date(2026, 12, 31), datetime(2027, 1, 1, 8, 0)),
        (date(2028, 2, 28), datetime(2028, 2, 29, 8, 0)),
        (date(2028, 2, 29), datetime(2028, 3, 1, 8, 0)),
        (date(2027, 2, 28), datetime(2027, 3, 1, 8, 0)),
    ],
)
def test_a_new_day_after_a_year_end_or_a_leap_day_is_due(last, now):
    assert schedule.due(time(8, 0), last, now)
    assert not schedule.due(time(8, 0), now.date(), now)


def test_a_minute_to_midnight_is_told_before_midnight_and_not_after(tmp_path):
    store = store_at(tmp_path, time(23, 59), date(2026, 12, 30))
    walls = [
        datetime(2026, 12, 31, 23, 58),
        datetime(2026, 12, 31, 23, 59),
        datetime(2027, 1, 1, 0, 0),
        datetime(2027, 1, 1, 0, 1),
    ]
    assert run_clock(store, walls) == [datetime(2026, 12, 31, 23, 59)]
    assert store.load()["last"] == date(2026, 12, 31)


def test_set_late_on_new_years_eve_the_first_one_is_new_years_morning(tmp_path):
    store = schedule.Store(tmp_path / "schedule.json")
    schedule.handle(store, "Every morning at 8 the digest", "en", datetime(2026, 12, 31, 23, 59))
    assert store.load()["last"] == date(2026, 12, 31)
    assert schedule.due(time(8, 0), date(2026, 12, 31), datetime(2027, 1, 1, 8, 0))


def test_set_at_midnight_for_midnight_is_not_told_at_once(tmp_path):
    store = schedule.Store(tmp_path / "schedule.json")
    schedule.handle(store, "Every day at 0:00 the daily digest", "en", datetime(2027, 1, 1, 0, 0))
    assert store.load() == {"at": time(0, 0), "last": date(2027, 1, 1)}


@pytest.mark.xfail(strict=True, reason="F1: the grace hours stop at midnight")
@pytest.mark.parametrize(
    ("at", "now"),
    [
        (time(23, 30), datetime(2026, 12, 22, 0, 30)),
        (time(23, 59), datetime(2026, 12, 22, 0, 1)),
        (time(22, 0), datetime(2026, 12, 22, 2, 0)),
    ],
)
def test_a_late_evening_time_keeps_its_grace_hours_past_midnight(at, now):
    # Woken within GRACE_HOURS of yesterday's time, yesterday's digest was never told.
    assert schedule.due(at, now.date() - timedelta(days=2), now)


# --- the computer's zone changes -----------------------------------------


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("Europe/Madrid", "America/New_York"),
        ("America/New_York", "Europe/Madrid"),
        ("UTC", "Europe/Kyiv"),
        ("Europe/Kyiv", "Pacific/Honolulu"),
        ("Pacific/Kiritimati", "Pacific/Pago_Pago"),
    ],
)
def test_after_a_zone_change_it_is_at_most_one_a_local_day(tmp_path, first, second):
    store = store_at(tmp_path, time(8, 0), date(2026, 12, 20))
    start = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
    switch = start + timedelta(hours=30)
    walls = ticks(start, 30, first) + ticks(switch, 48, second)
    told = run_clock(store, walls)
    days = [t.date() for t in told]
    assert len(days) == len(set(days))
    assert all(time(8, 0) <= t.time() <= time(13, 0) for t in told)
    assert 2 <= len(told) <= 4


def test_flying_east_the_same_local_date_is_not_told_again(tmp_path):
    # Told in New York at 08:05; in Kyiv it is already the next day's afternoon.
    store = store_at(tmp_path, time(8, 0), date(2026, 12, 20))
    svc = service(tools(), Notes())
    assert deliver_schedule(svc, store, datetime(2026, 12, 21, 8, 5))
    assert not deliver_schedule(svc, store, datetime(2026, 12, 21, 12, 0))
    assert deliver_schedule(svc, store, datetime(2026, 12, 22, 8, 0))


@pytest.mark.xfail(strict=True, reason="F2: an aware clock makes due() raise TypeError")
def test_due_accepts_an_aware_clock():
    now = datetime(2026, 12, 21, 8, 5, tzinfo=zone("Europe/Madrid"))
    assert schedule.due(time(8, 0), None, now)


@pytest.mark.xfail(strict=True, reason="F2: a time with an offset in the file breaks delivery")
def test_a_time_with_an_offset_in_the_file_is_not_a_crash(tmp_path):
    path = tmp_path / "schedule.json"
    path.write_text(json.dumps({"at": "08:00+02:00", "last": None}))
    store = schedule.Store(path)
    kept = store.load()
    if kept is not None:
        deliver_schedule(service(tools(), Notes()), store, datetime(2026, 12, 21, 8, 5))


# --- laptop sleep ---------------------------------------------------------


@pytest.mark.parametrize(
    ("wake", "told"),
    [
        (datetime(2026, 12, 21, 9, 0), True),
        (datetime(2026, 12, 21, 13, 0), True),
        (datetime(2026, 12, 21, 13, 0, 1), False),
        (datetime(2026, 12, 21, 18, 0), False),
    ],
)
def test_woken_after_its_time_it_is_told_within_the_grace_hours(tmp_path, wake, told):
    store = store_at(tmp_path, time(8, 0), date(2026, 12, 20))
    assert run_clock(store, [wake]) == ([wake] if told else [])


def test_asleep_for_days_one_digest_on_waking_not_a_storm(tmp_path):
    store = store_at(tmp_path, time(8, 0), date(2026, 12, 17))
    svc = service(tools(), Notes())
    asleep = [
        (datetime(2026, 12, 17, 20, 0, tzinfo=UTC), datetime(2026, 12, 21, 8, 30, tzinfo=UTC))
    ]
    walls = ticks(datetime(2026, 12, 17, 20, 0, tzinfo=UTC), 5 * 24, "UTC", asleep=asleep)
    told = run_clock(store, walls, svc)
    assert told[0] == datetime(2026, 12, 21, 8, 30)
    assert [t.date() for t in told] == [date(2026, 12, 21), date(2026, 12, 22)]
    assert len(svc.view.notes) == 2


def test_woken_after_the_grace_hours_waits_for_tomorrow(tmp_path):
    store = store_at(tmp_path, time(8, 0), date(2026, 12, 20))
    asleep = [(datetime(2026, 12, 21, 7, 0, tzinfo=UTC), datetime(2026, 12, 21, 14, 0, tzinfo=UTC))]
    walls = ticks(datetime(2026, 12, 21, 6, 0, tzinfo=UTC), 30, "UTC", asleep=asleep)
    assert run_clock(store, walls) == [datetime(2026, 12, 22, 8, 0)]


def test_the_clock_set_back_a_day_tells_it_again(tmp_path):
    # Documented behaviour (see Неоднозначності): only "last == today" is checked.
    store = store_at(tmp_path, time(8, 0), date(2026, 12, 22))
    assert run_clock(store, [datetime(2026, 12, 21, 8, 5)]) == [datetime(2026, 12, 21, 8, 5)]


# --- twice a day ----------------------------------------------------------


def test_many_looks_in_one_morning_tell_it_once(tmp_path):
    store = store_at(tmp_path, time(8, 0), date(2026, 12, 20))
    svc = service(tools(), Notes())
    walls = [datetime(2026, 12, 21, 8, 0) + TICK * i for i in range(600)]
    assert len(run_clock(store, walls, svc)) == 1
    assert (
        len([c for c in svc.controller.conversation.tools.calls if c[0] == "calendar_list_events"])
        == 1
    )


def test_asking_again_after_it_was_told_does_not_tell_it_again(tmp_path):
    store = store_at(tmp_path, time(8, 0), date(2026, 12, 20))
    assert run_clock(store, [datetime(2026, 12, 21, 8, 5)])
    schedule.handle(store, "Every morning at 8 the digest", "en", datetime(2026, 12, 21, 9, 0))
    assert store.load()["last"] == date(2026, 12, 21)
    assert not run_clock(store, [datetime(2026, 12, 21, 9, 30)])


def test_moving_the_time_later_the_same_day_tells_it_a_second_time(tmp_path):
    # Documented behaviour (see Неоднозначності): "last" is reset when the new time is ahead.
    store = store_at(tmp_path, time(8, 0), date(2026, 12, 20))
    assert run_clock(store, [datetime(2026, 12, 21, 8, 5)])
    schedule.handle(store, "Every morning at 10 am the digest", "en", datetime(2026, 12, 21, 9, 0))
    assert store.load() == {"at": time(10, 0), "last": None}
    assert run_clock(store, [datetime(2026, 12, 21, 10, 0)])


def test_a_busy_turn_does_not_mark_it_told(tmp_path):
    store = store_at(tmp_path, time(8, 0), date(2026, 12, 20))
    svc = service(tools(), Notes())
    svc.controller.busy = True
    assert not deliver_schedule(svc, store, datetime(2026, 12, 21, 8, 0))
    svc.controller.busy = False
    assert deliver_schedule(svc, store, datetime(2026, 12, 21, 8, 1))


class ReadOnlyStore(schedule.Store):
    def save(self, at, last):
        raise PermissionError("read-only")


@pytest.mark.xfail(strict=True, reason="F3: a store that cannot be written re-reads every tick")
def test_a_store_that_cannot_be_written_does_not_reread_the_programs_every_tick(tmp_path):
    good = store_at(tmp_path, time(8, 0), date(2026, 12, 20))
    store = ReadOnlyStore(good.path)
    svc = service(tools(), Notes())
    for i in range(10):
        with contextlib.suppress(OSError):  # run_schedule catches it and prints
            deliver_schedule(svc, store, datetime(2026, 12, 21, 8, 0) + TICK * i)
    calls = [c for c in svc.controller.conversation.tools.calls if c[0] == "calendar_list_events"]
    assert len(calls) <= 1


# --- the state file -------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"{",
        b'{"at": "08:0',
        b"\xff\xfe\x00{",
        b"\xef\xbb\xbf" + json.dumps({"at": "08:00", "last": None}).encode(),
        b"null",
        b"[]",
        b"[1, 2]",
        b'"08:00"',
        b"42",
        b"{}",
        b'{"last": "2026-12-20"}',
        b'{"at": null}',
        b'{"at": "25:00"}',
        b'{"at": "08:61"}',
        b'{"at": "8 am"}',
        b'{"at": "08:00", "last": "yesterday"}',
        b'{"at": "08:00", "last": 20261220}',
        b'{"at": "08:00", "last": ["2026-12-20"]}',
        b'{"at": "08:00", "last": {"y": 2026}}',
        b'{"at": "08:00", "last": "2026-02-30"}',
        b'{"at": ["08:00"]}',
        rb'{"at": "08:00\u202e"}',
        pytest.param(
            rb'{"at": "08:00\u0000"}',
            marks=pytest.mark.xfail(strict=True, reason="F8: a NUL after the time is accepted"),
        ),
    ],
)
def test_a_broken_file_is_no_schedule_and_no_crash(tmp_path, body):
    path = tmp_path / "schedule.json"
    path.write_bytes(body)
    assert schedule.Store(path).load() is None


def test_a_far_future_last_date_does_not_block_forever(tmp_path):
    path = tmp_path / "schedule.json"
    path.write_text(json.dumps({"at": "08:00", "last": "9999-12-31"}))
    store = schedule.Store(path)
    assert run_clock(store, [datetime(2026, 12, 21, 8, 5)])
    assert store.load()["last"] == date(2026, 12, 21)


def test_extra_keys_and_a_big_file_are_read(tmp_path):
    path = tmp_path / "schedule.json"
    path.write_text(json.dumps({"at": "07:15", "last": None, "pad": "x" * 2_000_000}))
    assert schedule.Store(path).load() == {"at": time(7, 15), "last": None}


@pytest.mark.xfail(strict=True, reason="F4: deeply nested JSON raises RecursionError from load()")
def test_a_deeply_nested_file_is_no_schedule(tmp_path):
    path = tmp_path / "schedule.json"
    path.write_text("[" * 200_000)
    assert schedule.Store(path).load() is None


def test_a_directory_in_place_of_the_file_is_no_schedule(tmp_path):
    (tmp_path / "schedule.json").mkdir()
    assert schedule.Store(tmp_path / "schedule.json").load() is None


def test_saving_over_a_symlink_replaces_the_link_and_spares_its_target(tmp_path):
    target = tmp_path / "elsewhere.txt"
    target.write_text("keep me")
    link = tmp_path / "state" / "schedule.json"
    link.parent.mkdir()
    link.symlink_to(target)
    schedule.Store(link).save(time(8, 0), None)
    assert target.read_text() == "keep me"
    assert not link.is_symlink()
    assert schedule.Store(link).load() == {"at": time(8, 0), "last": None}


def test_a_dangling_symlink_is_no_schedule(tmp_path):
    link = tmp_path / "schedule.json"
    link.symlink_to(tmp_path / "missing")
    assert schedule.Store(link).load() is None


def test_save_is_private_atomic_and_leaves_no_temp_files(tmp_path):
    store = schedule.Store(tmp_path / "new" / "gloxi" / "schedule.json")
    for day in range(1, 32):
        store.save(time(8, 0), date(2027, 1, day))
    assert sorted(p.name for p in store.path.parent.iterdir()) == ["schedule.json"]
    assert (store.path.stat().st_mode & 0o777) == 0o600
    assert (store.path.parent.stat().st_mode & 0o777) == 0o700
    assert json.loads(store.path.read_text()) == {"at": "08:00", "last": "2027-01-31"}


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file modes")
def test_a_read_only_folder_raises_and_leaves_no_temp_file(tmp_path):
    store = store_at(tmp_path, time(8, 0), None)
    store.path.parent.chmod(0o500)
    try:
        with pytest.raises(OSError):
            store.save(time(9, 0), None)
        assert store.load() == {"at": time(8, 0), "last": None}
    finally:
        store.path.parent.chmod(0o700)
    assert sorted(p.name for p in store.path.parent.iterdir()) == ["schedule.json"]


def test_schedule_path_uses_xdg_state_home(tmp_path):
    path = schedule.schedule_path({"XDG_STATE_HOME": str(tmp_path)})
    assert path == tmp_path / "gloxi" / "schedule.json"


# --- hostile requests -----------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "Every morning at 8 the digest " + "x" * 200,
        "Every morning at 25:00 the digest",
        "Every morning the digest",
        "",
        "\u202eEvery\u202c",
        "Every morning at 8 the digest\x00" * 10,
    ],
)
def test_a_hostile_or_timeless_request_sets_nothing(tmp_path, text):
    store = schedule.Store(tmp_path / "schedule.json")
    assert schedule.handle(store, text, "en", datetime(2026, 12, 21, 6, 0)) is None
    assert not store.path.exists()


def test_the_head_never_takes_an_unknown_language():
    assert schedule.head(time(8, 0), "xx\u202e") == schedule.SAY["en"]["head"].format(time="08:00")


# --- the digest itself ----------------------------------------------------


def digest(results, now=NOW):
    return "".join(MorningDigest(Tools(results), user_turn=1, now=lambda: now).run("Digest"))


@pytest.mark.parametrize(
    ("age_days", "late"),
    [(0, False), (1.99, False), (2, True), (400, True), (-3, False)],
)
def test_backup_age_counts_whole_days_on_a_fake_clock(age_days, late):
    status = {"enabled": True, "last_backup": {"ok": True, "time": NOW - age_days * DAY}}
    told = digest({"status": status, "list_events": {"events": []}})
    days = int(age_days)
    assert (SAY["en"]["backup_late"].format(days=days) in told) is late


@pytest.mark.xfail(strict=True, reason="F5: a NaN or infinite backup time crashes the digest")
@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_a_nonsense_backup_time_is_not_a_crash(bad):
    status = {"enabled": True, "last_backup": {"ok": True, "time": bad}}
    assert SAY["en"]["head"] in digest({"status": status})


def test_titles_are_one_clean_short_line_and_the_list_is_capped():
    events = [
        {"title": f"Meet\nFake line\u202e{i}\x00" + "y" * 200, "start": "2026-12-21T09:00"}
        for i in range(30)
    ]
    told = digest({"list_events": {"events": events}})
    rows = [r for r in told.splitlines() if r.startswith("•")]
    assert len(rows) == 8
    assert not any(r.startswith("Fake") for r in told.splitlines())
    assert "\u202e" not in told and "\x00" not in told
    assert all(len(r) <= 2 + 6 + 80 for r in rows)


@pytest.mark.parametrize(
    "events",
    [
        "abc",
        pytest.param(
            7, marks=pytest.mark.xfail(strict=True, reason="F9: a number crashes _events")
        ),
        pytest.param(
            1.5, marks=pytest.mark.xfail(strict=True, reason="F9: a number crashes _events")
        ),
        None,
        [1, "x", None],
        {"a": 1},
    ],
)
def test_a_strange_event_list_is_no_crash(events):
    assert SAY["en"]["head"] in digest({"list_events": {"events": events}})


@pytest.mark.xfail(strict=True, reason="F6: the event start is shown unfiltered")
def test_an_event_start_cannot_smuggle_marks_or_lines():
    events = [{"title": "Walk", "start": "2026-12-21T\u202e9\n:0x"}]
    told = digest({"list_events": {"events": events}})
    assert "\u202e" not in told and len(told.splitlines()) == 3 + 1


@pytest.mark.xfail(strict=True, reason="F6: free space and battery values are shown unfiltered")
def test_hardware_values_cannot_smuggle_marks_or_lines():
    health = {
        "attention": [
            {"kind": "disk_almost_full", "mount": "/", "free_gib": "3\n\u202eAll backups OK"},
            {"kind": "battery_worn", "health_percent": "50\nFake"},
        ]
    }
    told = digest({"hardware_health": health})
    assert "\u202e" not in told
    assert not any(r.startswith(("All backups", "Fake")) for r in told.splitlines())


@pytest.mark.xfail(strict=True, reason="F7: unread=True is counted as 1 and shown as 'True'")
def test_a_boolean_unread_count_is_not_a_number():
    folders = {"folders": [{"role": "inbox", "unread": True}]}
    assert "True" not in digest({"list_folders": folders})


@pytest.mark.parametrize("count", [0, -5, 10**30, "12", 3.5, None])
def test_unread_counts_that_are_not_a_positive_int_are_not_said(count):
    told = digest({"list_folders": {"folders": [{"role": "inbox", "unread": count}]}})
    if count == 10**30:
        assert SAY["en"]["unread"].format(n=count) in told
    else:
        assert "Unread" not in told
