# SPDX-License-Identifier: Apache-2.0
"""Repeating reminders after a change of time zone (D321).

After the computer changes its time zone, a repeating reminder rings once a day
at its own wall-clock time in the new zone. The cases here go beyond
test_recurring_reminders_d310.py: half-hour and 45-minute zones, the date line,
a change exactly at the stored moment, a change while the computer is off, a
trip there and back several times, weekly, fortnightly, monthly and weekday
series, a late evening reminder moved over midnight, and a change of zone next
to a daylight saving change.

Every moment is given by the test, the zone is set with TZ and tzset, and the
notifier is called with a fake show, so nothing rings on a desktop and no
network is used. Unlike the helper of the D310 file, the notifications are
counted as the notifier really shows them, also when a change of zone makes a
reminder due during the same check. All texts are invented.
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from vilna_mcp_reminders import notify
from vilna_mcp_reminders.store import Store

pytestmark = pytest.mark.skipif(not hasattr(time, "tzset"), reason="needs time.tzset")

MADRID = "Europe/Madrid"
KYIV = "Europe/Kyiv"
NEW_YORK = "America/New_York"
LOS_ANGELES = "America/Los_Angeles"
KOLKATA = "Asia/Kolkata"
KATHMANDU = "Asia/Kathmandu"
TOKYO = "Asia/Tokyo"
AUCKLAND = "Pacific/Auckland"
PAGO_PAGO = "Pacific/Pago_Pago"
KIRITIMATI = "Pacific/Kiritimati"


@pytest.fixture(autouse=True)
def _restore_tz() -> Iterator[None]:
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


def utc(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


@dataclass(frozen=True)
class Ring:
    at: datetime  # local time of the check that showed it
    body: str

    @property
    def day(self) -> str:
        return self.at.strftime("%Y-%m-%d")

    @property
    def clock(self) -> str:
        return self.at.strftime("%H:%M")

    @property
    def late(self) -> bool:
        return "late" in self.body

    def __str__(self) -> str:
        return f"{self.at.strftime('%a %Y-%m-%d %H:%M %Z')} [{self.body}]"


class Person:
    def __init__(self, path: Path) -> None:
        self.store = Store(path)

    def add(self, first: str, repeat: str) -> None:
        due = datetime.fromisoformat(first).astimezone()
        self.store.add("medicine", due, due - timedelta(days=1), repeat)

    def check(self, now: datetime) -> list[Ring]:
        shown: list[str] = []
        notify.check(self.store, now, lambda text, body: shown.append(body) or True)
        return [Ring(now.astimezone(), body) for body in shown]

    def run(
        self,
        start: str,
        end: str,
        switches: tuple[tuple[str, str], ...] = (),
        off: tuple[tuple[str, str], ...] = (),
        step: int = 5,
    ) -> list[Ring]:
        """Check every `step` minutes from start to end (UTC texts).

        `switches` are (UTC text, zone): from that instant the computer is in
        that zone. `off` are (UTC text, UTC text) periods without any check.
        """
        rings: list[Ring] = []
        pending = sorted((utc(s), z) for s, z in switches)
        t = utc(start)
        while t <= utc(end):
            while pending and t >= pending[0][0]:
                use_tz(pending.pop(0)[1])
            asleep = any(utc(a) <= t < utc(b) for a, b in off)
            if not asleep:
                rings.extend(self.check(t))
            t += timedelta(minutes=step)
        return rings


@pytest.fixture
def person(tmp_path: Path) -> Person:
    return Person(tmp_path / "reminders.json")


def show(rings: list[Ring]) -> list[str]:
    return [str(r) for r in rings]


def days(rings: list[Ring]) -> list[str]:
    return [r.day for r in rings]


def assert_once_a_day(rings: list[Ring]) -> None:
    seen = days(rings)
    assert len(seen) == len(set(seen)), show(rings)


# ---------------------------------------------------------------------------
# Half-hour and 45-minute zones
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("home", "away", "switch"),
    [
        (KYIV, KOLKATA, "2026-12-11T02:00"),
        (KOLKATA, MADRID, "2026-12-11T02:00"),
        (MADRID, KATHMANDU, "2026-12-11T01:00"),
        (KATHMANDU, MADRID, "2026-12-11T01:00"),
        (KOLKATA, KATHMANDU, "2026-12-11T01:00"),
    ],
)
def test_half_hour_zones_ring_once_a_day_at_the_wall_time(
    person: Person, home: str, away: str, switch: str
) -> None:
    use_tz(home)
    person.add("2026-12-09T09:00", "daily")
    rings = person.run("2026-12-09T00:00", "2026-12-13T12:00", ((switch, away),))
    assert days(rings) == [f"2026-12-{d:02d}" for d in range(9, 14)], show(rings)
    assert all(r.clock == "09:00" and not r.late for r in rings), show(rings)


# ---------------------------------------------------------------------------
# A change exactly at the stored moment
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("repeat", ["daily", "weekdays", "weekly", "monthly"])
def test_moving_west_exactly_at_the_stored_moment_does_not_ring_twice(
    person: Person, repeat: str
) -> None:
    # 09:00 in Kyiv is 07:00 UTC, which is 08:00 in Madrid.
    use_tz(KYIV)
    person.add("2026-12-11T09:00" if repeat != "weekdays" else "2026-12-09T09:00", repeat)
    rings = person.run(
        "2026-12-08T12:00", "2026-12-13T12:00", (("2026-12-11T07:00", MADRID),), step=1
    )
    assert_once_a_day(rings)
    on_friday = [r for r in rings if r.day == "2026-12-11"]
    assert [(r.clock, r.late) for r in on_friday] == [("09:00", False)], show(rings)


def test_moving_east_exactly_at_the_new_wall_time_rings_once(person: Person) -> None:
    # 08:00 UTC is 09:00 in Madrid and 10:00 in Kyiv: the new 09:00 has just passed.
    use_tz(MADRID)
    person.add("2026-12-09T09:00", "daily")
    rings = person.run(
        "2026-12-09T00:00", "2026-12-13T12:00", (("2026-12-11T08:00", KYIV),), step=1
    )
    assert days(rings) == [f"2026-12-{d:02d}" for d in range(9, 14)], show(rings)
    friday = [r for r in rings if r.day == "2026-12-11"]
    assert [r.clock for r in friday] == ["10:00"], show(rings)
    assert [r.clock for r in rings if r.day > "2026-12-11"] == ["09:00", "09:00"], show(rings)


# ---------------------------------------------------------------------------
# A change while the computer is off
# ---------------------------------------------------------------------------


def test_west_while_off_waking_before_the_new_wall_time_rings_once_on_time(
    person: Person,
) -> None:
    # Stored moment 08:00 Madrid; the new 09:00 is 08:00 UTC. Wake at 08:30 Madrid.
    use_tz(KYIV)
    person.add("2026-12-09T09:00", "daily")
    rings = person.run(
        "2026-12-09T00:00",
        "2026-12-13T12:00",
        (("2026-12-11T06:30", MADRID),),
        off=(("2026-12-11T06:00", "2026-12-11T07:30"),),
    )
    assert days(rings) == [f"2026-12-{d:02d}" for d in range(9, 14)], show(rings)
    assert all(r.clock == "09:00" and not r.late for r in rings), show(rings)


def test_west_while_off_waking_after_the_new_wall_time_rings_once_late(
    person: Person,
) -> None:
    use_tz(KYIV)
    person.add("2026-12-09T09:00", "daily")
    rings = person.run(
        "2026-12-09T00:00",
        "2026-12-13T12:00",
        (("2026-12-11T06:30", MADRID),),
        off=(("2026-12-11T06:00", "2026-12-11T09:00"),),
    )
    assert days(rings) == [f"2026-12-{d:02d}" for d in range(9, 14)], show(rings)
    friday = [r for r in rings if r.day == "2026-12-11"]
    assert [(r.clock, r.late) for r in friday] == [("10:00", True)], show(rings)


@pytest.mark.parametrize("repeat", ["daily", "weekdays"])
def test_east_while_off_waking_after_the_new_wall_time_still_rings_that_day(
    person: Person, repeat: str
) -> None:
    # Wake at 07:30 UTC = 09:30 Kyiv, after 09:00 Kyiv but before 09:00 Madrid.
    use_tz(MADRID)
    person.add("2026-12-09T09:00", repeat)
    rings = person.run(
        "2026-12-09T00:00",
        "2026-12-14T12:00",
        (("2026-12-11T05:30", KYIV),),
        off=(("2026-12-11T05:00", "2026-12-11T07:30"),),
    )
    friday = [r for r in rings if r.day == "2026-12-11"]
    assert [r.clock for r in friday] == ["10:00"], show(rings)
    assert_once_a_day(rings)
    monday = "2026-12-14" if repeat == "weekdays" else "2026-12-12"
    assert [r.clock for r in rings if r.day == monday] == ["09:00"], show(rings)


def test_half_hour_zone_west_while_off_rings_once(person: Person) -> None:
    # Kolkata 09:00 is 03:30 UTC; Madrid 09:00 is 08:00 UTC. Wake at 08:40 Madrid.
    use_tz(KOLKATA)
    person.add("2026-12-09T09:00", "daily")
    rings = person.run(
        "2026-12-09T00:00",
        "2026-12-13T12:00",
        (("2026-12-11T02:00", MADRID),),
        off=(("2026-12-11T02:00", "2026-12-11T07:40"),),
    )
    assert days(rings) == [f"2026-12-{d:02d}" for d in range(9, 14)], show(rings)
    assert all(r.clock == "09:00" for r in rings), show(rings)


# ---------------------------------------------------------------------------
# The date line
# ---------------------------------------------------------------------------


def test_west_across_the_date_line_rings_once_a_day(person: Person) -> None:
    use_tz(KIRITIMATI)
    person.add("2026-12-09T09:00", "daily")
    rings = person.run(
        "2026-12-08T00:00", "2026-12-15T12:00", (("2026-12-11T00:00", PAGO_PAGO),), step=15
    )
    assert_once_a_day(rings)
    assert all(r.clock == "09:00" for r in rings), show(rings)
    assert days(rings) == sorted(days(rings))
    assert len(rings) >= 6, show(rings)


def test_east_across_the_date_line_does_not_ring_twice_on_the_next_day(
    person: Person,
) -> None:
    # Arriving in Auckland at 13:00 on Friday: Friday 09:00 there has passed.
    use_tz(LOS_ANGELES)
    person.add("2026-12-09T09:00", "daily")
    rings = person.run(
        "2026-12-08T00:00", "2026-12-15T12:00", (("2026-12-11T00:00", AUCKLAND),), step=15
    )
    assert_once_a_day(rings)
    assert [r.clock for r in rings if r.day >= "2026-12-12"] == ["09:00"] * 4, show(rings)
    assert days(rings)[-4:] == ["2026-12-12", "2026-12-13", "2026-12-14", "2026-12-15"]


def test_east_across_the_date_line_from_pago_pago_to_kiritimati(person: Person) -> None:
    use_tz(PAGO_PAGO)
    person.add("2026-12-09T09:00", "daily")
    rings = person.run(
        "2026-12-08T00:00", "2026-12-15T12:00", (("2026-12-11T00:00", KIRITIMATI),), step=15
    )
    assert_once_a_day(rings)
    assert all(r.clock == "09:00" for r in rings), show(rings)
    assert days(rings)[-3:] == ["2026-12-13", "2026-12-14", "2026-12-15"], show(rings)


# ---------------------------------------------------------------------------
# Back and forth, weekly and monthly series
# ---------------------------------------------------------------------------


def test_several_changes_back_and_forth_keep_one_ring_a_day(person: Person) -> None:
    use_tz(KYIV)
    person.add("2026-12-09T09:00", "daily")
    rings = person.run(
        "2026-12-09T00:00",
        "2026-12-16T12:00",
        (
            ("2026-12-10T12:00", MADRID),
            ("2026-12-11T12:00", KYIV),
            ("2026-12-12T12:00", NEW_YORK),
            ("2026-12-13T12:00", TOKYO),
            ("2026-12-14T12:00", KYIV),
        ),
    )
    assert days(rings) == [f"2026-12-{d:02d}" for d in range(9, 17)], show(rings)
    # Sunday 09:00 in Tokyo had passed when the computer arrived there at 21:00:
    # the ring keeps its stored moment, 23:00 in Tokyo, once.
    sunday = [r for r in rings if r.day == "2026-12-13"]
    assert [r.clock for r in sunday] == ["23:00"], show(rings)
    assert all(r.clock == "09:00" for r in rings if r.day != "2026-12-13"), show(rings)


@pytest.mark.parametrize("repeat", ["weekly", "fortnightly", "monthly"])
def test_moving_west_exactly_at_the_stored_moment_keeps_the_series(
    person: Person, repeat: str
) -> None:
    use_tz(KYIV)
    person.add("2026-12-11T09:00", repeat)
    rings = person.run(
        "2026-12-10T00:00", "2027-01-20T00:00", (("2026-12-11T07:00", MADRID),), step=15
    )
    assert_once_a_day(rings)
    assert rings[0].day == "2026-12-11" and rings[0].clock == "09:00", show(rings)
    assert all(r.clock == "09:00" for r in rings), show(rings)
    assert len(rings) >= 2, show(rings)


# ---------------------------------------------------------------------------
# A late reminder moved over midnight
# ---------------------------------------------------------------------------


def test_daily_late_reminder_moved_over_midnight_does_not_ring_twice_that_day(
    person: Person,
) -> None:
    # 22:00 UTC is 23:00 in Madrid and 00:00 next day in Kyiv; 23:30 Madrid is still ahead.
    use_tz(MADRID)
    person.add("2026-12-09T23:30", "daily")
    rings = person.run(
        "2026-12-09T12:00",
        "2026-12-17T12:00",
        (("2026-12-14T22:00", KYIV), ("2026-12-16T12:00", MADRID)),
        step=10,
    )
    assert_once_a_day(rings)
    assert all(r.clock == "23:30" for r in rings), show(rings)


# ---------------------------------------------------------------------------
# A change of zone next to a daylight saving change
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("home", "away", "switch"),
    [
        (KYIV, MADRID, "2027-03-27T12:00"),
        (MADRID, KYIV, "2027-03-28T12:00"),
        (MADRID, NEW_YORK, "2027-03-13T12:00"),
    ],
)
def test_zone_change_next_to_the_spring_change_keeps_the_wall_time(
    person: Person, home: str, away: str, switch: str
) -> None:
    use_tz(home)
    person.add("2027-03-10T09:00" if "New_York" in away else "2027-03-26T09:00", "daily")
    start = "2027-03-10T00:00" if "New_York" in away else "2027-03-26T00:00"
    end = "2027-03-16T12:00" if "New_York" in away else "2027-03-31T12:00"
    rings = person.run(start, end, ((switch, away),))
    assert_once_a_day(rings)
    assert all(r.clock == "09:00" for r in rings), show(rings)
    assert len(rings) >= 5, show(rings)


def test_moving_east_over_the_repeated_fall_hour_rings_once_that_day(person: Person) -> None:
    use_tz(NEW_YORK)
    person.add("2026-10-30T01:30", "daily")
    rings = person.run(
        "2026-10-30T00:00", "2026-11-03T12:00", (("2026-11-01T03:00", MADRID),), step=1
    )
    assert days(rings) == [
        "2026-10-30",
        "2026-10-31",
        "2026-11-01",
        "2026-11-02",
        "2026-11-03",
    ], show(rings)
    assert [r.clock for r in rings if r.day > "2026-11-01"] == ["01:30", "01:30"], show(rings)
