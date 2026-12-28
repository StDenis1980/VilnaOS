# SPDX-License-Identifier: Apache-2.0
"""Recurring reminders (D310): the 31st of the month, 29 February, daylight saving
time, a change of time zone, a computer that was off, and cancelling one
occurrence or the whole series.

The program under test is `mcp/reminders` (`store.py`, `notify.py`, `server.py`).
Every moment is given by the test, the time zone is set with `TZ` and `tzset`,
and the notifier is called with a fake `show`, so nothing rings on a desktop and
no network is used. All texts are invented.

Tests marked xfail(strict=True) pin confirmed defects or missing behaviour on
unmodified main without weakening the assertion.
"""

from __future__ import annotations

import calendar
import json
import os
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from vilna_mcp_reminders import notify
from vilna_mcp_reminders.server import TOOLS, Reminders, Server
from vilna_mcp_reminders.store import Store

pytestmark = pytest.mark.skipif(not hasattr(time, "tzset"), reason="needs time.tzset")

MADRID = "Europe/Madrid"
KYIV = "Europe/Kyiv"


@pytest.fixture(autouse=True)
def _restore_tz() -> Iterator[None]:
    """Every test may change TZ; the next test gets the zone it started with."""
    old = os.environ.get("TZ")
    yield
    if old is None:
        os.environ.pop("TZ", None)
    else:
        os.environ["TZ"] = old
    time.tzset()


def use_tz(zone: str) -> None:
    os.environ["TZ"] = zone
    time.tzset()


def local(text: str) -> datetime:
    """A wall-clock time in the current zone, as the server stores a naive `at`."""
    return datetime.fromisoformat(text).astimezone()


def utc(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


def wall(moment: datetime) -> str:
    return moment.astimezone().strftime("%Y-%m-%d %H:%M")


@dataclass
class Fired:
    shown_at: datetime  # local time of the check that showed it
    due: datetime  # the stored moment, in local time
    text: str
    body: str

    @property
    def day(self) -> str:
        return self.shown_at.strftime("%Y-%m-%d")

    @property
    def clock(self) -> str:
        return self.shown_at.strftime("%H:%M")


class Person:
    """One reminders file, driven by a clock the test moves."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.store = Store(path)

    def add(self, text: str, first: str, repeat: str | None) -> dict:
        due = local(first)
        return self.store.add(text, due, due - timedelta(days=1), repeat)

    def take(self, now: datetime) -> list[Fired]:
        out = []
        for item in self.store.take_due(now):
            due = datetime.fromisoformat(item["due"]).astimezone()
            out.append(Fired(now.astimezone(), due, item["text"], ""))
        return out

    def waiting(self) -> list[dict]:
        return self.store.items()

    def next_due(self) -> datetime | None:
        items = self.store.items()
        return datetime.fromisoformat(items[0]["due"]).astimezone() if items else None

    def raw(self) -> dict:
        return json.loads(self.path.read_text(encoding="utf-8"))

    def ring_through(self, count: int) -> list[str]:
        """Let the reminder ring `count` times on time; the stored next moments after each."""
        seen = []
        for _ in range(count):
            due = self.next_due()
            assert due is not None, "the series ended"
            assert self.take(due + timedelta(minutes=1))
            nxt = self.next_due()
            seen.append(wall(nxt) if nxt else "ended")
        return seen

    def simulate(
        self,
        start: datetime,
        end: datetime,
        step: timedelta = timedelta(minutes=5),
        switches: tuple[tuple[datetime, str], ...] = (),
    ) -> list[Fired]:
        """Run the notifier every `step` from `start` to `end` (aware, any zone).

        `switches` are (instant, zone) pairs: at that instant the computer changes
        its time zone, as when the person travels.
        """
        fired: list[Fired] = []
        pending = sorted(switches, key=lambda s: s[0])
        t = start.astimezone(UTC)
        stop = end.astimezone(UTC)
        while t <= stop:
            while pending and t >= pending[0][0]:
                use_tz(pending.pop(0)[1])
            fired.extend(self.check_real(t.astimezone()))
            t += step
        return fired

    def check_real(self, now: datetime) -> list[Fired]:
        shown: list[tuple[str, str]] = []
        due_items = [i for i in self.store.items() if datetime.fromisoformat(i["due"]) <= now]
        notify.check(self.store, now, lambda text, body: shown.append((text, body)) or True)
        out = []
        for item, (text, body) in zip(due_items, shown, strict=False):
            due = datetime.fromisoformat(item["due"]).astimezone()
            out.append(Fired(now.astimezone(), due, text, body))
        return out


@pytest.fixture
def person(tmp_path: Path) -> Person:
    return Person(tmp_path / "reminders.json")


# ---------------------------------------------------------------------------
# 1. The 31st of the month (and the 29th and 30th) across February
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("first", "expected"),
    [
        (
            "2027-01-31T09:00",
            ["2027-02-28 09:00", "2027-03-31 09:00", "2027-04-30 09:00", "2027-05-31 09:00"],
        ),
        (
            "2028-01-31T09:00",  # leap year: February has 29 days
            ["2028-02-29 09:00", "2028-03-31 09:00", "2028-04-30 09:00", "2028-05-31 09:00"],
        ),
        (
            "2026-11-30T09:00",
            ["2026-12-30 09:00", "2027-01-30 09:00", "2027-02-28 09:00", "2027-03-30 09:00"],
        ),
        (
            "2026-12-29T09:00",
            ["2027-01-29 09:00", "2027-02-28 09:00", "2027-03-29 09:00", "2027-04-29 09:00"],
        ),
        (
            "2028-01-29T09:00",
            ["2028-02-29 09:00", "2028-03-29 09:00", "2028-04-29 09:00", "2028-05-29 09:00"],
        ),
        (
            "2027-08-31T09:00",  # August and July both have 31 days, then September 30
            ["2027-09-30 09:00", "2027-10-31 09:00", "2027-11-30 09:00", "2027-12-31 09:00"],
        ),
    ],
)
def test_monthly_on_a_late_day_comes_back_to_that_day_after_a_short_month(
    person: Person, first: str, expected: list[str]
) -> None:
    use_tz(MADRID)
    person.add("rent", first, "monthly")
    assert person.ring_through(len(expected)) == expected
    assert person.raw()["items"][0]["anchor"] == first


def test_monthly_on_the_31st_keeps_the_31st_for_two_years(person: Person) -> None:
    use_tz(MADRID)
    person.add("rent", "2027-01-31T18:30", "monthly")
    seen = person.ring_through(24)
    for moment in seen:
        day = datetime.fromisoformat(moment)
        last = calendar.monthrange(day.year, day.month)[1]
        assert day.day == min(31, last), moment
        assert (day.hour, day.minute) == (18, 30)
    assert "2028-02-29 18:30" in seen
    assert "2029-01-31 18:30" in seen


def test_monthly_on_the_31st_set_through_the_server_keeps_its_anchor(tmp_path: Path) -> None:
    use_tz(MADRID)
    store = Store(tmp_path / "reminders.json")
    reminders = Reminders(store, clock=lambda: local("2027-01-10T12:00"))
    made = reminders.set("rent", at="2027-01-31T09:00", repeat="monthly")
    assert made["due"].startswith("2027-01-31T09:00")
    p = Person(store.path)
    assert p.ring_through(3) == ["2027-02-28 09:00", "2027-03-31 09:00", "2027-04-30 09:00"]
    listed = reminders.list()["reminders"]
    assert listed[0]["repeat"] == "monthly"


# ---------------------------------------------------------------------------
# 2. 29 February, yearly
# ---------------------------------------------------------------------------


def test_yearly_on_29_february_rings_on_28_february_in_common_years_and_returns(
    person: Person,
) -> None:
    use_tz(MADRID)
    person.add("birthday", "2024-02-29T08:00", "yearly")
    assert person.ring_through(8) == [
        "2025-02-28 08:00",
        "2026-02-28 08:00",
        "2027-02-28 08:00",
        "2028-02-29 08:00",
        "2029-02-28 08:00",
        "2030-02-28 08:00",
        "2031-02-28 08:00",
        "2032-02-29 08:00",
    ]
    assert person.raw()["items"][0]["anchor"] == "2024-02-29T08:00"


def test_yearly_on_29_february_missed_for_years_comes_back_to_29_february(
    person: Person,
) -> None:
    use_tz(KYIV)
    person.add("birthday", "2024-02-29T08:00", "yearly")
    # Off from 2024 until the spring of 2027: shown once, next is 2028-02-29.
    shown = person.take(local("2027-03-01T10:00"))
    assert len(shown) == 1
    assert wall(person.next_due()) == "2028-02-29 08:00"  # type: ignore[arg-type]


def test_yearly_on_28_february_stays_on_28_february_in_a_leap_year(person: Person) -> None:
    use_tz(MADRID)
    person.add("report", "2027-02-28T08:00", "yearly")
    assert person.ring_through(3) == ["2028-02-28 08:00", "2029-02-28 08:00", "2030-02-28 08:00"]


def test_yearly_across_the_year_end_and_century_rules(person: Person) -> None:
    use_tz("UTC")
    person.add("new year plan", "2026-12-31T23:30", "yearly")
    assert person.ring_through(2) == ["2027-12-31 23:30", "2028-12-31 23:30"]


# ---------------------------------------------------------------------------
# 3. Daylight saving time
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("zone", "first", "gap_day", "moved_to"),
    [
        (MADRID, "2027-03-27T02:30", "2027-03-28", "03:30"),  # 02:00 -> 03:00
        (KYIV, "2027-03-27T03:30", "2027-03-28", "04:30"),  # 03:00 -> 04:00
        ("America/New_York", "2027-03-13T02:30", "2027-03-14", "03:30"),
    ],
)
def test_spring_forward_a_time_that_does_not_exist_rings_once_and_the_hour_comes_back(
    person: Person, zone: str, first: str, gap_day: str, moved_to: str
) -> None:
    use_tz(zone)
    person.add("pills", first, "daily")
    start = local(first) - timedelta(hours=3)
    fired = person.simulate(start, start + timedelta(days=4))
    days = [f.day for f in fired]
    assert len(days) == len(set(days)), days  # never twice on one day
    assert gap_day in days  # the day of the change is not skipped
    on_gap = [f for f in fired if f.day == gap_day]
    assert len(on_gap) == 1
    # The missing wall time has to ring at some real moment of that day. Where it
    # lands depends on how the Python version reads a wall time inside the gap:
    # 3.13 gives the first real moment after the jump (moved_to), 3.11 gives
    # the moment one gap earlier (moved_to minus two hours). Both ring once.
    hour, minute = (int(x) for x in moved_to.split(":"))
    earlier = f"{hour - 2:02d}:{minute:02d}"
    assert on_gap[0].clock in {moved_to, earlier}, on_gap[0].shown_at.isoformat()
    after = [f for f in fired if f.day > gap_day]
    assert after and all(f.clock == first[-5:] for f in after), [(f.day, f.clock) for f in after]
    assert len(fired) == 4


@pytest.mark.parametrize(
    ("zone", "first"),
    [
        (MADRID, "2026-10-24T02:30"),  # 03:00 -> 02:00, so 02:30 happens twice
        (KYIV, "2026-10-24T03:30"),  # 04:00 -> 03:00, so 03:30 happens twice
        ("America/New_York", "2026-10-31T01:30"),
    ],
)
def test_fall_back_an_hour_that_happens_twice_rings_once(
    person: Person, zone: str, first: str
) -> None:
    use_tz(zone)
    person.add("pills", first, "daily")
    start = local(first) - timedelta(hours=3)
    fired = person.simulate(start, start + timedelta(days=4), step=timedelta(minutes=1))
    days = [f.day for f in fired]
    assert len(days) == len(set(days)), [(f.day, f.clock) for f in fired]
    assert len(fired) == 4
    assert all(f.clock == first[-5:] for f in fired), [(f.day, f.clock) for f in fired]


@pytest.mark.parametrize(
    ("zone", "repeat", "first"),
    [
        (MADRID, "daily", "2027-03-26T09:00"),
        (MADRID, "daily", "2026-10-23T09:00"),
        (KYIV, "daily", "2027-03-26T09:00"),
        (KYIV, "daily", "2026-10-23T09:00"),
        (MADRID, "weekdays", "2027-03-26T07:15"),
        (MADRID, "weekly", "2027-03-21T21:45"),
        (MADRID, "monthly", "2027-02-28T09:00"),
    ],
)
def test_a_normal_wall_time_stays_the_same_across_both_clock_changes(
    person: Person, zone: str, repeat: str, first: str
) -> None:
    use_tz(zone)
    person.add("walk", first, repeat)
    start = local(first) - timedelta(hours=1)
    fired = person.simulate(start, start + timedelta(days=40), step=timedelta(minutes=10))
    assert len(fired) >= 2
    offsets = {f.shown_at.utcoffset() for f in fired}
    assert len(offsets) == 2, offsets  # the run really crossed a clock change
    assert all(f.clock == first[-5:] for f in fired), [(f.day, f.clock) for f in fired]
    days = [f.day for f in fired]
    assert len(days) == len(set(days))


def test_weekly_across_the_spring_change_keeps_its_weekday_and_hour(person: Person) -> None:
    use_tz(MADRID)
    person.add("call", "2027-03-21T10:00", "weekly")  # Sunday
    seen = person.ring_through(3)
    assert seen == ["2027-03-28 10:00", "2027-04-04 10:00", "2027-04-11 10:00"]
    assert all(datetime.fromisoformat(s).weekday() == 6 for s in seen)


# ---------------------------------------------------------------------------
# 4. A change of time zone
# ---------------------------------------------------------------------------


def _days_with_two_rings(fired: list[Fired]) -> list[str]:
    days = [f.day for f in fired]
    return sorted({d for d in days if days.count(d) > 1})


@pytest.mark.parametrize(
    ("home", "away", "switch_utc"),
    [
        pytest.param(KYIV, MADRID, "2026-12-10T10:00"),  # after the ring
        pytest.param(KYIV, MADRID, "2026-12-11T03:00"),  # before the ring
        pytest.param(MADRID, "America/New_York", "2026-12-10T12:00"),
        ("UTC", "Asia/Tokyo", "2026-12-10T12:00"),  # eastward: one ring, at 18:00 local
        pytest.param("Asia/Tokyo", "UTC", "2026-12-10T03:00"),
        (MADRID, KYIV, "2026-12-10T12:00"),  # eastward: one ring, at another hour
    ],
)
def test_after_a_change_of_zone_a_daily_reminder_rings_once_a_day(
    person: Person, home: str, away: str, switch_utc: str
) -> None:
    use_tz(home)
    person.add("medicine", "2026-12-09T09:00", "daily")
    fired = person.simulate(
        utc("2026-12-09T00:00"),
        utc("2026-12-14T12:00"),
        step=timedelta(minutes=5),
        switches=((utc(switch_utc), away),),
    )
    assert not _days_with_two_rings(fired), [(f.day, f.clock, f.body) for f in fired]


@pytest.mark.parametrize(
    ("home", "away", "switch_utc"),
    [
        pytest.param(KYIV, MADRID, "2026-12-10T10:00"),
        pytest.param(KYIV, MADRID, "2026-12-11T03:00"),
        pytest.param(MADRID, "America/New_York", "2026-12-10T12:00"),
        pytest.param("UTC", "Asia/Tokyo", "2026-12-10T12:00"),
        pytest.param("Asia/Tokyo", "UTC", "2026-12-10T03:00"),
    ],
)
def test_after_a_change_of_zone_a_daily_reminder_rings_at_its_wall_time(
    person: Person, home: str, away: str, switch_utc: str
) -> None:
    use_tz(home)
    person.add("medicine", "2026-12-09T09:00", "daily")
    switch = utc(switch_utc)
    fired = person.simulate(
        utc("2026-12-09T00:00"),
        utc("2026-12-14T12:00"),
        step=timedelta(minutes=5),
        switches=((switch, away),),
    )
    # README: a repeating reminder rings "at the same time by the local clock".
    late = [(f.day, f.clock) for f in fired if f.clock != "09:00"]
    assert not late, late


def test_a_trip_there_and_back_ends_at_the_home_wall_time(person: Person) -> None:
    use_tz(KYIV)
    person.add("medicine", "2026-12-09T09:00", "daily")
    fired = person.simulate(
        utc("2026-12-09T00:00"),
        utc("2026-12-16T12:00"),
        step=timedelta(minutes=5),
        switches=((utc("2026-12-10T12:00"), MADRID), (utc("2026-12-13T12:00"), KYIV)),
    )
    assert fired, "nothing rang"
    assert person.raw()["items"][0]["anchor"] == "2026-12-09T09:00"
    last = fired[-1]
    assert last.clock == "09:00"
    assert last.shown_at.utcoffset() == timedelta(hours=2)
    assert person.next_due() is not None  # the series did not stop


def test_a_change_of_zone_does_not_lose_the_series_or_crash(person: Person) -> None:
    use_tz("Pacific/Auckland")
    person.add("medicine", "2026-12-09T09:00", "weekly")
    fired = person.simulate(
        utc("2026-12-08T00:00"),
        utc("2027-01-10T00:00"),
        step=timedelta(minutes=30),
        switches=((utc("2026-12-15T00:00"), "America/Los_Angeles"),),
    )
    assert len(fired) >= 4
    assert person.next_due() is not None
    assert [i["id"] for i in person.waiting()] == ["r1"]


# ---------------------------------------------------------------------------
# 5. The computer was off or asleep
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("first", "repeat", "wake", "next_after"),
    [
        ("2026-12-10T09:00", "daily", "2026-12-10T15:00", "2026-12-11 09:00"),
        ("2026-12-10T09:00", "daily", "2026-12-17T15:00", "2026-12-18 09:00"),
        ("2026-12-10T09:00", "daily", "2026-12-17T08:00", "2026-12-17 09:00"),
        ("2027-01-15T09:00", "monthly", "2027-04-20T12:00", "2027-05-15 09:00"),
        ("2027-01-31T09:00", "monthly", "2027-04-15T12:00", "2027-04-30 09:00"),
        ("2026-12-07T09:00", "weekly", "2027-01-20T12:00", "2027-01-25 09:00"),
        ("2026-12-07T09:00", "fortnightly", "2027-01-20T12:00", "2027-02-01 09:00"),
        ("2026-12-11T07:00", "weekdays", "2026-12-19T12:00", "2026-12-21 07:00"),
        ("2026-12-12T10:00", "weekends", "2027-01-06T12:00", "2027-01-09 10:00"),
        ("2024-02-29T08:00", "yearly", "2027-06-01T12:00", "2028-02-29 08:00"),
    ],
)
def test_rings_missed_while_off_are_shown_once_and_the_next_future_one_is_scheduled(
    person: Person, first: str, repeat: str, wake: str, next_after: str
) -> None:
    use_tz(MADRID)
    person.add("missed", first, repeat)
    shown = person.check_real(local(wake))
    assert len(shown) == 1
    assert "late" in shown[0].body
    assert wall(person.next_due()) == next_after  # type: ignore[arg-type]
    # The next checks do not repeat the missed ring.
    assert person.check_real(local(wake) + timedelta(minutes=1)) == []
    nxt = person.next_due()
    assert nxt is not None and nxt > local(wake)


def test_a_long_sleep_does_not_show_a_pile_of_notifications(person: Person) -> None:
    use_tz(MADRID)
    person.add("daily", "2026-01-01T09:00", "daily")
    fired = person.simulate(local("2026-12-20T12:00"), local("2026-12-23T12:00"))
    # One late ring at wake-up, then one per day.
    assert len(fired) == 4, [(f.day, f.clock) for f in fired]
    assert sum("late" in f.body for f in fired) == 1
    assert [f.clock for f in fired[1:]] == ["09:00", "09:00", "09:00"]


def test_several_series_missed_together_are_each_shown_once(person: Person) -> None:
    use_tz(MADRID)
    person.add("a", "2026-12-01T08:00", "daily")
    person.add("b", "2026-12-01T09:00", "weekly")
    person.add("c", "2026-12-01T10:00", "monthly")
    shown = person.check_real(local("2026-12-20T12:00"))
    assert sorted(f.text for f in shown) == ["a", "b", "c"]
    assert person.check_real(local("2026-12-20T12:01")) == []
    assert len(person.waiting()) == 3


def test_a_missed_ring_the_bus_refused_is_kept_and_shown_later(person: Person) -> None:
    use_tz(MADRID)
    person.add("refused", "2026-12-10T09:00", "daily")
    before = person.waiting()[0]["due"]
    assert notify.check(person.store, local("2026-12-12T10:00"), lambda t, b: False) == 0
    assert person.waiting()[0]["due"] == before
    shown = person.check_real(local("2026-12-12T10:01"))
    assert len(shown) == 1
    assert wall(person.next_due()) == "2026-12-13 09:00"  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 6. Cancelling one occurrence or the whole series
# ---------------------------------------------------------------------------


def _server_tools() -> set[str]:
    return {t["name"] for t in TOOLS}


def test_cancel_removes_the_whole_series_and_nothing_rings_afterwards(tmp_path: Path) -> None:
    use_tz(MADRID)
    store = Store(tmp_path / "reminders.json")
    reminders = Reminders(store, clock=lambda: local("2026-12-09T12:00"))
    made = reminders.set("stretch", at="2026-12-10T09:00", repeat="daily")
    other = reminders.set("once", at="2026-12-10T10:00")
    gone = reminders.cancel(made["id"])
    assert gone["repeat"] == "daily"
    assert [i["id"] for i in store.items()] == [other["id"]]
    raw = json.loads(store.path.read_text(encoding="utf-8"))
    assert all(i["id"] != made["id"] for i in raw["items"])
    p = Person(store.path)
    fired = p.simulate(local("2026-12-09T12:00"), local("2026-12-15T12:00"))
    assert [f.text for f in fired] == ["once"]


def test_undo_of_cancel_brings_the_series_back_with_its_anchor(tmp_path: Path) -> None:
    use_tz(MADRID)
    store = Store(tmp_path / "reminders.json")
    reminders = Reminders(store, clock=lambda: local("2027-01-10T12:00"))
    made = reminders.set("rent", at="2027-01-31T09:00", repeat="monthly")
    store.take_due(local("2027-01-31T09:01"))
    gone = reminders.cancel(made["id"])
    reminders.restore(gone["undo_arguments"]["values"])
    back = store.items()
    assert [i["id"] for i in back] == [made["id"]]
    assert back[0]["anchor"] == "2027-01-31T09:00"
    assert back[0]["repeat"] == "monthly"
    p = Person(store.path)
    assert p.ring_through(2) == ["2027-03-31 09:00", "2027-04-30 09:00"]


def test_cancel_twice_and_cancel_an_unknown_id_fail_cleanly_and_change_nothing(
    tmp_path: Path,
) -> None:
    use_tz(MADRID)
    store = Store(tmp_path / "reminders.json")
    reminders = Reminders(store, clock=lambda: local("2026-12-09T12:00"))
    server = Server(reminders)
    made = reminders.set("stretch", at="2026-12-10T09:00", repeat="daily")
    keep = reminders.set("keep", at="2026-12-10T11:00", repeat="weekly")
    assert server.call("cancel", {"id": made["id"]})["isError"] is False
    snapshot = store.path.read_bytes()
    again = server.call("cancel", {"id": made["id"]})
    assert again["isError"] is True
    assert store.path.read_bytes() == snapshot
    for bad in ("r999", "r0", "", "x1", "../r1"):
        assert server.call("cancel", {"id": bad})["isError"] is True
    assert store.path.read_bytes() == snapshot
    assert [i["id"] for i in store.items()] == [keep["id"]]


def test_cancel_after_an_occurrence_already_rang_stops_the_rest(tmp_path: Path) -> None:
    use_tz(MADRID)
    store = Store(tmp_path / "reminders.json")
    reminders = Reminders(store, clock=lambda: local("2026-12-09T12:00"))
    made = reminders.set("stretch", at="2026-12-10T09:00", repeat="daily")
    p = Person(store.path)
    assert len(p.check_real(local("2026-12-10T09:00"))) == 1
    reminders.cancel(made["id"])
    fired = p.simulate(local("2026-12-10T09:05"), local("2026-12-14T12:00"))
    assert fired == []
    assert store.items() == []


def test_cancel_an_overdue_occurrence_before_it_is_shown_stops_the_series(
    tmp_path: Path,
) -> None:
    use_tz(MADRID)
    store = Store(tmp_path / "reminders.json")
    reminders = Reminders(store, clock=lambda: local("2026-12-09T12:00"))
    made = reminders.set("stretch", at="2026-12-10T09:00", repeat="daily")
    # The computer was off at 09:00 and the person cancels before the notifier runs.
    reminders.cancel(made["id"])
    p = Person(store.path)
    assert p.check_real(local("2026-12-10T18:00")) == []
    assert store.items() == []


def test_undo_of_set_removes_a_new_series(tmp_path: Path) -> None:
    use_tz(MADRID)
    store = Store(tmp_path / "reminders.json")
    reminders = Reminders(store, clock=lambda: local("2026-12-09T12:00"))
    made = reminders.set("stretch", at="2026-12-10T09:00", repeat="weekdays")
    reminders.restore(made["undo_arguments"]["values"])
    assert store.items() == []


@pytest.mark.xfail(
    strict=True,
    reason=(
        "mcp/reminders has no way to skip or cancel one occurrence of a repeating reminder: "
        "the tools are set, list, cancel and restore, cancel removes the whole series, and "
        "the stored item has no exception dates"
    ),
)
def test_one_occurrence_can_be_skipped_while_the_series_goes_on(tmp_path: Path) -> None:
    use_tz(MADRID)
    store = Store(tmp_path / "reminders.json")
    reminders = Reminders(store, clock=lambda: local("2026-12-09T12:00"))
    made = reminders.set("stretch", at="2026-12-10T09:00", repeat="daily")
    skip: Callable[..., object] | None = None
    for name in ("skip", "skip_occurrence", "cancel_occurrence"):
        skip = getattr(reminders, name, None)
        if callable(skip):
            break
    assert callable(skip) or _server_tools() & {"skip", "skip_occurrence", "cancel_occurrence"}, (
        "no operation skips a single occurrence"
    )
    if callable(skip):
        skip(made["id"])
    p = Person(store.path)
    fired = p.simulate(local("2026-12-09T12:00"), local("2026-12-12T12:00"))
    assert [f.day for f in fired] == ["2026-12-11", "2026-12-12"]


def test_cancelling_one_series_leaves_another_series_alone(tmp_path: Path) -> None:
    use_tz(MADRID)
    store = Store(tmp_path / "reminders.json")
    reminders = Reminders(store, clock=lambda: local("2026-12-09T12:00"))
    a = reminders.set("a", at="2026-12-10T09:00", repeat="daily")
    reminders.set("b", at="2026-12-10T09:30", repeat="daily")
    reminders.cancel(a["id"])
    p = Person(store.path)
    fired = p.simulate(local("2026-12-09T12:00"), local("2026-12-12T12:00"))
    assert [f.text for f in fired] == ["b", "b", "b"]


# ---------------------------------------------------------------------------
# 7. Stored format
# ---------------------------------------------------------------------------


def test_a_repeating_reminder_is_stored_with_offset_and_wall_clock_anchor(
    person: Person,
) -> None:
    use_tz(MADRID)
    item = person.add("rent", "2027-01-31T09:00", "monthly")
    assert item["due"] == "2027-01-31T09:00+01:00"
    assert item["anchor"] == "2027-01-31T09:00"
    assert item["repeat"] == "monthly"
    assert person.path.stat().st_mode & 0o077 == 0


def test_a_stored_anchor_that_is_not_a_wall_time_drops_the_item(person: Person) -> None:
    use_tz(MADRID)
    person.path.write_text(
        json.dumps(
            {
                "next_id": 3,
                "items": [
                    {
                        "id": "r1",
                        "text": "bad anchor",
                        "due": "2027-01-31T09:00+01:00",
                        "repeat": "monthly",
                        "anchor": "2027-01-31T09:00+01:00",
                    },
                    {
                        "id": "r2",
                        "text": "good",
                        "due": "2027-01-31T09:00+01:00",
                        "repeat": "monthly",
                        "anchor": "2027-01-31T09:00",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    assert [i["id"] for i in person.waiting()] == ["r2"]


def test_next_ring_never_returns_a_moment_that_is_not_after_now() -> None:
    use_tz(MADRID)
    from vilna_mcp_reminders.store import next_ring

    for repeat in ("daily", "weekdays", "weekends", "weekly", "fortnightly", "monthly", "yearly"):
        due = local("2026-03-29T02:30")
        now = local("2026-03-29T02:30")
        nxt = next_ring(due, repeat, now, "2026-03-29T02:30")
        assert nxt > now, repeat


@pytest.mark.parametrize(
    ("repeat", "switch_utc", "first_ring"),
    [
        # Well before the ring, just before it, and between the new and the old moment:
        # in the last case the ring keeps its old moment, already Tuesday in Kyiv.
        ("weekly", "2026-12-12T10:00", "2026-12-14"),
        ("weekly", "2026-12-14T21:00", "2026-12-14"),
        ("weekly", "2026-12-14T22:00", "2026-12-15"),
        ("monthly", "2026-12-12T10:00", "2026-12-14"),
    ],
)
def test_a_change_of_zone_keeps_the_day_of_a_late_reminder(
    person: Person, repeat: str, switch_utc: str, first_ring: str
) -> None:
    use_tz(MADRID)
    person.add("medicine", "2026-12-14T23:30", repeat)
    fired = person.simulate(
        utc("2026-12-11T00:00"),
        utc("2027-01-20T00:00"),
        step=timedelta(minutes=30),
        switches=((utc(switch_utc), KYIV), (utc("2026-12-16T12:00"), MADRID)),
    )
    days = [f.day for f in fired]
    series = ["2026-12-14", "2026-12-21", "2026-12-28", "2027-01-04", "2027-01-11", "2027-01-18"]
    wanted = series if repeat == "weekly" else ["2026-12-14", "2027-01-14"]
    # A ring moved past midnight by the trip still counts for its own day, once.
    assert days == [first_ring, *wanted[1:]], days
    assert all(f.clock == "23:30" for f in fired[1:]), [(f.day, f.clock) for f in fired]
