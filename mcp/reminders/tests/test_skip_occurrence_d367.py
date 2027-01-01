# SPDX-License-Identifier: Apache-2.0
"""Skipping one occurrence of a repeating reminder (D367).

One occurrence can be skipped and the series goes on; cancelling still removes
the whole series; an occurrence that does not exist is refused with a clear
error; skipped days hold across daylight saving changes and a change of zone.
A file written by the older version, and fields it does not know, are kept.

Every moment is given by the test, the zone is set with TZ and tzset, and no
network is used. All texts are invented.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from vilna_mcp_reminders.server import TOOLS, Reminders, Server
from vilna_mcp_reminders.store import Store

pytestmark = pytest.mark.skipif(not hasattr(time, "tzset"), reason="needs time.tzset")

MADRID = "Europe/Madrid"
KYIV = "Europe/Kyiv"
NEW_YORK = "America/New_York"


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


def local(text: str) -> datetime:
    return datetime.fromisoformat(text).astimezone()


def wall(item: dict) -> str:
    return datetime.fromisoformat(item["due"]).astimezone().strftime("%Y-%m-%d %H:%M")


class Clock:
    def __init__(self, text: str) -> None:
        self.now = local(text)

    def __call__(self) -> datetime:
        return self.now


def setup(tmp_path: Path, now: str, zone: str = MADRID) -> tuple[Store, Reminders, Server, Clock]:
    use_tz(zone)
    store = Store(tmp_path / "reminders.json")
    clock = Clock(now)
    reminders = Reminders(store, clock=clock)
    return store, reminders, Server(reminders), clock


def rings(store: Store, count: int) -> list[str]:
    """Let the waiting reminder ring `count` times on time; the moments shown."""
    shown = []
    for _ in range(count):
        items = store.items()
        assert items, "the series ended"
        due = datetime.fromisoformat(items[0]["due"]).astimezone()
        taken = store.take_due(due + timedelta(minutes=1))
        shown.extend(wall(i) for i in taken)
    return shown


def raw(store: Store) -> dict:
    return json.loads(store.path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# Skipping one occurrence, the series goes on
# ---------------------------------------------------------------------------


def test_skip_without_a_day_skips_the_next_ring_only(tmp_path: Path) -> None:
    store, reminders, _, _ = setup(tmp_path, "2026-12-09T12:00")
    made = reminders.set("stretch", at="2026-12-10T09:00", repeat="daily")
    answer = reminders.skip(made["id"])
    assert answer["skipped"] == "2026-12-10"
    assert [i["id"] for i in store.items()] == [made["id"]]
    assert rings(store, 3) == ["2026-12-11 09:00", "2026-12-12 09:00", "2026-12-13 09:00"]


def test_skip_through_the_server_tool(tmp_path: Path) -> None:
    store, reminders, server, _ = setup(tmp_path, "2026-12-09T12:00")
    made = reminders.set("stretch", at="2026-12-10T09:00", repeat="daily")
    assert "skip" in {t["name"] for t in TOOLS}
    reply = server.call("skip", {"id": made["id"], "occurrence": "2026-12-11"})
    assert reply["isError"] is False
    assert rings(store, 3) == ["2026-12-10 09:00", "2026-12-12 09:00", "2026-12-13 09:00"]


def test_a_later_occurrence_can_be_skipped_by_its_day(tmp_path: Path) -> None:
    store, reminders, _, _ = setup(tmp_path, "2026-12-07T12:00")
    made = reminders.set("bins", at="2026-12-08T20:00", repeat="weekly")
    reminders.skip(made["id"], "2026-12-22")
    assert wall(store.items()[0]) == "2026-12-08 20:00"
    assert rings(store, 4) == [
        "2026-12-08 20:00",
        "2026-12-15 20:00",
        "2026-12-29 20:00",
        "2027-01-05 20:00",
    ]


def test_a_day_with_its_time_names_the_same_occurrence(tmp_path: Path) -> None:
    store, reminders, _, _ = setup(tmp_path, "2026-12-07T12:00")
    made = reminders.set("bins", at="2026-12-08T20:00", repeat="weekly")
    answer = reminders.skip(made["id"], "2026-12-15T20:00")
    assert answer["skipped"] == "2026-12-15"
    assert rings(store, 3) == ["2026-12-08 20:00", "2026-12-22 20:00", "2026-12-29 20:00"]


def test_two_occurrences_can_be_skipped_one_after_the_other(tmp_path: Path) -> None:
    store, reminders, _, _ = setup(tmp_path, "2026-12-09T12:00")
    made = reminders.set("stretch", at="2026-12-10T09:00", repeat="daily")
    reminders.skip(made["id"])
    reminders.skip(made["id"])  # the next one waiting is now 12-11
    reminders.skip(made["id"], "2026-12-13")
    assert rings(store, 2) == ["2026-12-12 09:00", "2026-12-14 09:00"]


def test_monthly_on_the_31st_skips_the_short_month_day(tmp_path: Path) -> None:
    store, reminders, _, _ = setup(tmp_path, "2027-01-10T12:00")
    made = reminders.set("rent", at="2027-01-31T09:00", repeat="monthly")
    reminders.skip(made["id"], "2027-02-28")  # February rings on its last day
    assert rings(store, 3) == ["2027-01-31 09:00", "2027-03-31 09:00", "2027-04-30 09:00"]


def test_weekdays_skip_moves_to_the_next_weekday(tmp_path: Path) -> None:
    store, reminders, _, _ = setup(tmp_path, "2026-12-10T12:00")  # Thursday
    made = reminders.set("standup", at="2026-12-11T08:30", repeat="weekdays")
    reminders.skip(made["id"], "2026-12-11")
    assert rings(store, 2) == ["2026-12-14 08:30", "2026-12-15 08:30"]


def test_an_overdue_occurrence_not_yet_shown_can_be_skipped(tmp_path: Path) -> None:
    store, reminders, _, clock = setup(tmp_path, "2026-12-09T12:00")
    made = reminders.set("stretch", at="2026-12-10T09:00", repeat="daily")
    clock.now = local("2026-12-10T11:00")  # the computer was off at 09:00
    reminders.skip(made["id"])
    assert store.take_due(local("2026-12-10T11:01")) == []
    assert rings(store, 1) == ["2026-12-11 09:00"]


def test_skipping_does_not_touch_another_series(tmp_path: Path) -> None:
    store, reminders, _, _ = setup(tmp_path, "2026-12-09T12:00")
    a = reminders.set("a", at="2026-12-10T09:00", repeat="daily")
    b = reminders.set("b", at="2026-12-10T09:30", repeat="daily")
    reminders.skip(a["id"])
    other = [i for i in store.items() if i["id"] == b["id"]][0]
    assert wall(other) == "2026-12-10 09:30"
    assert "skip" not in other


def test_undo_of_skip_brings_the_occurrence_back(tmp_path: Path) -> None:
    store, reminders, _, _ = setup(tmp_path, "2026-12-09T12:00")
    made = reminders.set("stretch", at="2026-12-10T09:00", repeat="daily")
    answer = reminders.skip(made["id"])
    reminders.restore(answer["undo_arguments"]["values"])
    assert rings(store, 2) == ["2026-12-10 09:00", "2026-12-11 09:00"]
    assert "skip" not in store.items()[0]


def test_a_skipped_day_is_forgotten_once_it_has_passed(tmp_path: Path) -> None:
    store, reminders, _, _ = setup(tmp_path, "2026-12-09T12:00")
    made = reminders.set("stretch", at="2026-12-10T09:00", repeat="daily")
    reminders.skip(made["id"], "2026-12-11")
    assert store.items()[0]["skip"] == ["2026-12-11"]
    rings(store, 2)
    assert "skip" not in store.items()[0]


# ---------------------------------------------------------------------------
# Must not: skipping one occurrence never cancels the series; cancel still does
# ---------------------------------------------------------------------------


def test_skipping_one_occurrence_does_not_cancel_the_series(tmp_path: Path) -> None:
    store, reminders, _, _ = setup(tmp_path, "2026-12-09T12:00")
    made = reminders.set("stretch", at="2026-12-10T09:00", repeat="daily")
    reminders.skip(made["id"])
    items = store.items()
    assert len(items) == 1
    assert items[0]["repeat"] == "daily"
    assert items[0]["anchor"] == "2026-12-10T09:00"
    assert len(rings(store, 5)) == 5


def test_cancel_still_removes_the_whole_series_after_a_skip(tmp_path: Path) -> None:
    store, reminders, _, _ = setup(tmp_path, "2026-12-09T12:00")
    made = reminders.set("stretch", at="2026-12-10T09:00", repeat="daily")
    keep = reminders.set("once", at="2026-12-10T10:00")
    reminders.skip(made["id"])
    gone = reminders.cancel(made["id"])
    assert [i["id"] for i in store.items()] == [keep["id"]]
    assert store.take_due(local("2026-12-13T12:00"))[0]["id"] == keep["id"]
    assert store.items() == []
    reminders.restore(gone["undo_arguments"]["values"])
    # Undo of cancel brings the series back with its skipped day.
    assert rings(store, 2) == ["2026-12-11 09:00", "2026-12-12 09:00"]


def test_cancel_of_a_series_without_skips_is_unchanged(tmp_path: Path) -> None:
    store, reminders, server, _ = setup(tmp_path, "2026-12-09T12:00")
    made = reminders.set("stretch", at="2026-12-10T09:00", repeat="daily")
    assert server.call("cancel", {"id": made["id"]})["isError"] is False
    assert store.items() == []
    assert server.call("cancel", {"id": made["id"]})["isError"] is True


# ---------------------------------------------------------------------------
# An occurrence that does not exist: a clear error and no change
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("occurrence", "words"),
    [
        ("2026-12-09", "no occurrence on 2026-12-09"),  # a Wednesday; it rings on Tuesdays
        ("2026-12-01", "no occurrence on 2026-12-01"),  # a Tuesday before the first ring
        ("2026-12-15", "already skipped"),
        ("2026-02-30", "occurrence must be a date"),
        ("next tuesday", "occurrence must be a date"),
        ("", "occurrence must be a date"),
    ],
)
def test_an_occurrence_that_does_not_exist_is_refused_and_nothing_changes(
    tmp_path: Path, occurrence: str, words: str
) -> None:
    store, reminders, server, _ = setup(tmp_path, "2026-12-07T12:00")
    made = reminders.set("bins", at="2026-12-08T20:00", repeat="weekly")
    reminders.skip(made["id"], "2026-12-15")
    before = store.path.read_bytes()
    reply = server.call("skip", {"id": made["id"], "occurrence": occurrence})
    assert reply["isError"] is True
    assert words in reply["content"][0]["text"]
    assert store.path.read_bytes() == before


def test_an_unknown_id_and_a_reminder_that_does_not_repeat_are_refused(tmp_path: Path) -> None:
    store, reminders, server, _ = setup(tmp_path, "2026-12-09T12:00")
    once = reminders.set("once", at="2026-12-10T10:00")
    before = store.path.read_bytes()
    for args, words in (
        ({"id": "r999"}, "no reminder"),
        ({"id": once["id"]}, "does not repeat"),
    ):
        reply = server.call("skip", args)
        assert reply["isError"] is True
        assert words in reply["content"][0]["text"]
    assert store.path.read_bytes() == before


def test_bad_arguments_of_skip_are_refused(tmp_path: Path) -> None:
    store, reminders, server, _ = setup(tmp_path, "2026-12-09T12:00")
    made = reminders.set("stretch", at="2026-12-10T09:00", repeat="daily")
    before = store.path.read_bytes()
    for args in ({}, {"id": made["id"], "occurrence": 5}, {"id": made["id"], "day": "x"}):
        assert server.call("skip", args)["isError"] is True
    assert store.path.read_bytes() == before


# ---------------------------------------------------------------------------
# Daylight saving time and time zones
# ---------------------------------------------------------------------------


def test_skip_across_the_spring_change_keeps_the_wall_time(tmp_path: Path) -> None:
    store, reminders, _, _ = setup(tmp_path, "2027-03-26T12:00")
    made = reminders.set("pills", at="2027-03-27T07:00", repeat="daily")
    reminders.skip(made["id"], "2027-03-28")  # the night the clocks go forward
    assert rings(store, 3) == ["2027-03-27 07:00", "2027-03-29 07:00", "2027-03-30 07:00"]


def test_skip_the_day_of_the_spring_change_itself(tmp_path: Path) -> None:
    store, reminders, _, clock = setup(tmp_path, "2027-03-26T12:00")
    made = reminders.set("pills", at="2027-03-27T02:30", repeat="daily")
    assert rings(store, 1) == ["2027-03-27 02:30"]
    clock.now = local("2027-03-27T12:00")
    reminders.skip(made["id"])  # 02:30 does not exist on 28 March
    shown = rings(store, 2)
    assert [s[:10] for s in shown] == ["2027-03-29", "2027-03-30"]
    assert all(s.endswith("02:30") for s in shown)


def test_skip_across_the_autumn_change_rings_once_a_day(tmp_path: Path) -> None:
    store, reminders, _, _ = setup(tmp_path, "2026-10-23T12:00")
    made = reminders.set("pills", at="2026-10-24T02:30", repeat="daily")
    reminders.skip(made["id"], "2026-10-25")  # 02:30 happens twice that night
    assert rings(store, 3) == ["2026-10-24 02:30", "2026-10-26 02:30", "2026-10-27 02:30"]


def test_a_skipped_day_holds_after_a_trip_to_another_zone(tmp_path: Path) -> None:
    store, reminders, _, clock = setup(tmp_path, "2026-12-09T12:00")
    made = reminders.set("call", at="2026-12-10T23:30", repeat="daily")
    reminders.skip(made["id"], "2026-12-11")
    use_tz(KYIV)
    clock.now = local("2026-12-10T12:00")
    shown = rings(store, 3)
    assert [s[:10] for s in shown] == ["2026-12-10", "2026-12-12", "2026-12-13"]


def test_skip_in_a_zone_west_of_madrid(tmp_path: Path) -> None:
    store, reminders, _, _ = setup(tmp_path, "2026-12-09T12:00", NEW_YORK)
    made = reminders.set("call", at="2026-12-10T00:30", repeat="daily")
    reminders.skip(made["id"])
    assert rings(store, 2) == ["2026-12-11 00:30", "2026-12-12 00:30"]


def test_an_occurrence_that_already_rang_is_refused_as_passed(tmp_path: Path) -> None:
    store, reminders, server, _ = setup(tmp_path, "2026-12-09T12:00")
    made = reminders.set("stretch", at="2026-12-10T09:00", repeat="daily")
    assert rings(store, 1) == ["2026-12-10 09:00"]
    before = store.path.read_bytes()
    reply = server.call("skip", {"id": made["id"], "occurrence": "2026-12-10"})
    assert reply["isError"] is True
    assert "already passed" in reply["content"][0]["text"]
    assert store.path.read_bytes() == before


# ---------------------------------------------------------------------------
# Compatibility: an old file and unknown fields
# ---------------------------------------------------------------------------

OLD_FILE = {
    "next_id": 4,
    "items": [
        {"id": "r1", "text": "once", "due": "2026-12-10T10:00+01:00"},
        {
            "id": "r2",
            "text": "rent",
            "due": "2027-01-31T09:00+01:00",
            "repeat": "monthly",
            "anchor": "2027-01-31T09:00",
        },
        {
            "id": "r3",
            "text": "stretch",
            "due": "2026-12-10T09:00+01:00",
            "repeat": "daily",
            "anchor": "2026-12-10T09:00",
        },
    ],
}


def test_an_old_format_file_loads_without_loss_and_can_skip(tmp_path: Path) -> None:
    store, reminders, _, _ = setup(tmp_path, "2026-12-09T12:00")
    store.path.write_text(json.dumps(OLD_FILE), encoding="utf-8")
    assert store.items() == sorted(OLD_FILE["items"], key=lambda i: (i["due"], i["id"]))
    reminders.skip("r3")
    items = {i["id"]: i for i in raw(store)["items"]}
    assert items["r1"] == OLD_FILE["items"][0]
    assert items["r2"] == OLD_FILE["items"][1]
    assert items["r3"]["anchor"] == "2026-12-10T09:00"
    assert raw(store)["next_id"] == 4
    # Round trip: reading again gives the same items.
    assert sorted(Store(store.path).items(), key=lambda i: i["id"]) == sorted(
        items.values(), key=lambda i: i["id"]
    )


def test_unknown_fields_survive_skip_cancel_undo_and_ringing(tmp_path: Path) -> None:
    store, reminders, _, _ = setup(tmp_path, "2026-12-09T12:00")
    data = json.loads(json.dumps(OLD_FILE))
    data["written_by"] = {"version": 2}
    data["items"][2]["colour"] = "blue"
    data["items"][1]["note"] = [1, 2]
    store.path.write_text(json.dumps(data), encoding="utf-8")
    reminders.skip("r3")
    rings_before = {i["id"]: i for i in raw(store)["items"]}
    assert rings_before["r3"]["colour"] == "blue"
    assert raw(store)["written_by"] == {"version": 2}
    gone = reminders.cancel("r2")
    reminders.restore(gone["undo_arguments"]["values"])
    items = {i["id"]: i for i in raw(store)["items"]}
    assert items["r2"]["note"] == [1, 2]
    store.take_due(local("2026-12-10T09:30"))
    items = {i["id"]: i for i in raw(store)["items"]}
    assert items["r3"]["colour"] == "blue"
    assert raw(store)["written_by"] == {"version": 2}


def test_a_malformed_skip_field_is_ignored_and_the_series_rings(tmp_path: Path) -> None:
    store, _, _, _ = setup(tmp_path, "2026-12-09T12:00")
    data = json.loads(json.dumps(OLD_FILE))
    data["items"][2]["skip"] = ["soon", 5, None, "2026-13-01"]
    store.path.write_text(json.dumps(data), encoding="utf-8")
    assert [i["id"] for i in store.items()] == ["r3", "r1", "r2"]
    taken = store.take_due(local("2026-12-10T09:01"))
    assert [i["id"] for i in taken] == ["r3"]
