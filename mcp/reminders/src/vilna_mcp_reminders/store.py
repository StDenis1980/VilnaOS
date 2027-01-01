# SPDX-License-Identifier: Apache-2.0
"""The reminders of one person: a small JSON file, written atomically, mode 0600.

A reminder is a short text and a moment. The file is the only state: the
server adds and removes entries, and the notifier (``notify.py``) shows the
ones that are due and removes them. Times are stored with their UTC offset.
"""

from __future__ import annotations

import calendar
import contextlib
import json
import os
import re
import tempfile
import unicodedata
from collections.abc import Iterator
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

FILE_NAME = "reminders.json"
MAX_REMINDERS = 100
MAX_TEXT = 200
MAX_AHEAD = timedelta(days=366)
# Occurrences of one series that the person skipped; older ones are forgotten.
MAX_SKIPS = 50
# Days of the week a repeating reminder rings on (Monday is 0).
_DAYS = {
    "daily": range(7),
    "weekdays": range(5),
    "weekends": range(5, 7),
}
# Repeats counted from the first ring: every so many weeks or months.
_WEEKS = {"weekly": 1, "fortnightly": 2}
_MONTHS = {"monthly": 1, "yearly": 12}
REPEATS = (*_DAYS, *_WEEKS, *_MONTHS)


class ReminderError(Exception):
    """A request that cannot be done; the text goes back to the caller."""


def default_path(env: dict[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    base = env.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "vilna" / FILE_NAME


def next_ring(due: datetime, repeat: str, now: datetime, anchor: str | None = None) -> datetime:
    """The next moment after ``now`` that the repeat allows, at the same wall time.

    The wall time is the person's own, so a reminder at 07:00 stays at 07:00
    when the clocks change. ``anchor`` is the wall time of the first ring: it
    keeps the hour after a night that had no such hour, and the day of the
    month after a month that is too short for it (31 January, 28 February,
    31 March).
    """
    try:
        local = due.astimezone().replace(tzinfo=None)
        first = datetime.fromisoformat(anchor) if anchor else local
        after = max(local.date(), now.astimezone().date())
        for day in _ring_days(repeat, first.date(), after):
            moment = datetime.combine(day, first.time()).astimezone()
            if moment > now and moment > due:
                return moment.replace(second=0, microsecond=0)
    except (OverflowError, ValueError):  # past the last date there is
        pass
    raise ReminderError("no such day")


def _ring_days(repeat: str, first: date, after: date) -> Iterator[date]:
    """The first few days from ``after`` on which the repeat rings."""
    if repeat in _DAYS:
        for ahead in range(9):
            day = after + timedelta(days=ahead)
            if day.weekday() in _DAYS[repeat]:
                yield day
    elif repeat in _WEEKS:
        step = 7 * _WEEKS[repeat]
        passed = max((after - first).days // step, 0)
        for n in range(passed, passed + 3):
            yield first + timedelta(days=n * step)
    else:
        step = _MONTHS[repeat]
        passed = max(((after.year - first.year) * 12 + after.month - first.month) // step, 0)
        for n in range(passed, passed + 3):
            years, month = divmod(first.month - 1 + n * step, 12)
            year = first.year + years
            yield date(year, month + 1, min(first.day, calendar.monthrange(year, month + 1)[1]))


def _series_day(repeat: str, first: date, around: date) -> date:
    """The day of the series that ``around`` stands for.

    A change of zone can have moved a late or early reminder over midnight, so
    the day before and the day after are looked at too.
    """
    for day in (around, around - timedelta(days=1), around + timedelta(days=1)):
        if day in _ring_days(repeat, first, day):
            return day
    return around


def clean_text(text: Any) -> str:
    if not isinstance(text, str):
        raise ReminderError("text must be a string")
    text = " ".join(text.split())
    if not text:
        raise ReminderError("text must not be empty")
    if len(text) > MAX_TEXT:
        raise ReminderError(f"text is longer than {MAX_TEXT} characters")
    if _has_control(text):
        raise ReminderError("text must not contain control characters")
    return text


def _has_control(text: str) -> bool:
    """A control character or half of a pair: it cannot be stored or shown."""
    return any(unicodedata.category(c) in ("Cc", "Cs") for c in text)


def _when(item: dict) -> tuple[datetime, str]:
    return datetime.fromisoformat(item["due"]), item["id"]


class Store:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def _read(self) -> dict:
        if self.path.is_symlink():  # never read through a link
            return {"next_id": 1, "items": []}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            return {"next_id": 1, "items": []}
        if not isinstance(data, dict) or not isinstance(data.get("items"), list):
            return {"next_id": 1, "items": []}
        items = [i for i in data["items"] if _valid(i)]
        next_id = data.get("next_id")
        if not isinstance(next_id, int) or isinstance(next_id, bool) or next_id < 1:
            next_id = 1
        # Other top-level fields, from a newer version or another program, stay.
        return {**data, "next_id": next_id, "items": items}

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".reminders-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(data, handle, ensure_ascii=False)
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            raise

    def items(self) -> list[dict]:
        return sorted(self._read()["items"], key=_when)

    def add(self, text: str, due: datetime, now: datetime, repeat: str | None = None) -> dict:
        if due.tzinfo is None or now.tzinfo is None:
            raise ReminderError("times must carry a UTC offset")
        if due <= now:
            raise ReminderError("that moment has already passed")
        if due - now > MAX_AHEAD:
            raise ReminderError("reminders can be set up to a year ahead")
        if repeat is not None and repeat not in REPEATS:
            raise ReminderError(f"repeat must be one of {sorted(REPEATS)}")
        data = self._read()
        if len(data["items"]) >= MAX_REMINDERS:
            raise ReminderError(f"there are already {MAX_REMINDERS} reminders")
        item = {
            "id": f"r{data['next_id']}",
            "text": clean_text(text),
            "due": due.isoformat(timespec="minutes"),
        }
        if repeat is not None:
            item["repeat"] = repeat
            item["anchor"] = due.astimezone().replace(tzinfo=None).isoformat(timespec="minutes")
        data["next_id"] += 1
        data["items"].append(item)
        self._write(data)
        return item

    def put_back(self, item: Any) -> None:
        """Put a removed reminder back under its old id (undo of a cancel)."""
        if not _valid(item):
            raise ReminderError("not a reminder")
        data = self._read()
        # Known fields as before; other fields of the item (skipped days, fields
        # of a newer version) come back with it.
        clean = {
            k: v for k, v in item.items() if k not in ("id", "text", "due", "repeat", "anchor")
        }
        clean.update({k: item[k] for k in ("id", "text", "due", "repeat", "anchor") if k in item})
        same = [i for i in data["items"] if i["id"] == item["id"]]
        if same and "repeat" in clean:
            # A repeating reminder the bus refused: its old moment comes back.
            data["items"][data["items"].index(same[0])] = clean
            self._write(data)
            return
        if same:
            return
        if len(data["items"]) >= MAX_REMINDERS:
            raise ReminderError(f"there are already {MAX_REMINDERS} reminders")
        data["items"].append(clean)
        data["next_id"] = max(data["next_id"], int(clean["id"][1:]) + 1)
        self._write(data)

    def skip_occurrence(
        self, id_: Any, occurrence: str | None, now: datetime
    ) -> tuple[dict, dict | None, str]:
        """Skip one occurrence of a repeating reminder; the series goes on.

        Without ``occurrence`` the next ring that is still waiting is skipped.
        With it, a date (``2026-12-11``) or a date and time names the day of the
        series. Returns the item before, the item after (None when the series
        had no later ring) and the skipped day.
        """
        data = self._read()
        if self._follow_zone(data, now):
            self._write(data)
        for index, item in enumerate(data["items"]):
            if item["id"] != id_:
                continue
            if "repeat" not in item:
                raise ReminderError(f"reminder {id_!r} does not repeat: cancel it instead")
            skips = _skips(item)
            pending = _pending_day(item)
            if occurrence is None:
                day = pending
            else:
                day = _occurrence_day(occurrence)
                if not _on_series(item, day):
                    raise ReminderError(f"reminder {id_!r} has no occurrence on {day.isoformat()}")
                if day < pending:
                    raise ReminderError(
                        f"the occurrence of {id_!r} on {day.isoformat()} has already passed"
                    )
            if day.isoformat() in skips:
                raise ReminderError(
                    f"the occurrence of {id_!r} on {day.isoformat()} is already skipped"
                )
            if len(skips) >= MAX_SKIPS:
                raise ReminderError(f"reminder {id_!r} already has {MAX_SKIPS} skipped occurrences")
            changed = {**item, "skip": sorted([*skips, day.isoformat()])}
            moved = _past_skips(changed, now)
            if moved is None:
                data["items"].pop(index)
            else:
                data["items"][index] = moved
            self._write(data)
            return item, moved, day.isoformat()
        raise ReminderError(f"no reminder {id_!r}")

    def remove(self, id_: Any) -> dict:
        data = self._read()
        for item in data["items"]:
            if item["id"] == id_:
                data["items"].remove(item)
                self._write(data)
                return item
        raise ReminderError(f"no reminder {id_!r}")

    def _follow_zone(self, data: dict, now: datetime) -> bool:
        """Move a repeating reminder whose stored offset is not the current zone's
        to its anchor wall time in the current zone. Returns whether anything changed.
        """
        changed = False
        for index, item in enumerate(data["items"]):
            if "repeat" not in item or "anchor" not in item:
                continue
            due = datetime.fromisoformat(item["due"])
            here = due.astimezone()
            if here.utcoffset() == due.utcoffset() and here.replace(tzinfo=None) == due.replace(
                tzinfo=None
            ):
                continue
            anchor = datetime.fromisoformat(item["anchor"])
            if here.replace(tzinfo=None).time() == anchor.time() and here.date() == due.date():
                # Same wall time already (only the offset text differs): just restamp.
                data["items"][index] = {**item, "due": here.isoformat(timespec="minutes")}
                changed = True
                continue
            try:
                # The pending ring belongs to one day of the series. Put it at the
                # anchor wall time of that day in the current zone.
                day = _series_day(item["repeat"], anchor.date(), due.date())
                ring = datetime.combine(day, anchor.time()).astimezone()
                if ring.date() != day and ring > now:
                    ring = next_ring(here, item["repeat"], now, item["anchor"])
                elif here > now and ring <= now:
                    # Moved east past the anchor time of that day, but the stored
                    # moment is still ahead: keep it, so the ring is shown once,
                    # unless that would put a second ring on a later ring day.
                    kept = here.date()
                    later_ring_day = kept > day and kept in _ring_days(
                        item["repeat"], anchor.date(), kept
                    )
                    ring = (
                        next_ring(here, item["repeat"], now, item["anchor"])
                        if later_ring_day
                        else here
                    )
            except ReminderError:
                continue
            data["items"][index] = {**item, "due": ring.isoformat(timespec="minutes")}
            changed = True
        return changed

    def take_due(self, now: datetime) -> list[dict]:
        """Remove and return the reminders whose moment has come."""
        data = self._read()
        moved = self._follow_zone(data, now)
        if _skip_past(data, now) or moved:
            self._write(data)
        due = [i for i in data["items"] if datetime.fromisoformat(i["due"]) <= now]
        if due:
            kept = []
            for i in data["items"]:
                if i not in due:
                    kept.append(i)
                elif "repeat" in i:
                    with contextlib.suppress(ReminderError):  # no next day: it ends
                        due_at = datetime.fromisoformat(i["due"])
                        ring = next_ring(due_at, i["repeat"], now, i.get("anchor"))
                        later = {**i, "due": ring.isoformat(timespec="minutes")}
                        # A skipped next ring is passed over, never shown.
                        later = _past_skips(later, now) if "skip" in later else later
                        if later is not None:
                            kept.append(later)
            data["items"] = kept
            self._write(data)
        return sorted(due, key=_when)


def _skips(item: dict) -> list[str]:
    """The skipped days of a series, as stored; anything malformed is ignored."""
    raw = item.get("skip")
    if not isinstance(raw, list):
        return []
    out = []
    for day in raw[:MAX_SKIPS]:
        if isinstance(day, str) and len(day) == 10 and "\0" not in day:
            with contextlib.suppress(ValueError):
                out.append(date.fromisoformat(day).isoformat())
    return sorted(set(out))


def _anchor_of(item: dict) -> datetime:
    if "anchor" in item:
        return datetime.fromisoformat(item["anchor"])
    return datetime.fromisoformat(item["due"]).astimezone().replace(tzinfo=None)


def _pending_day(item: dict) -> date:
    """The day of the series that the waiting ring belongs to."""
    due = datetime.fromisoformat(item["due"]).astimezone()
    return _series_day(item["repeat"], _anchor_of(item).date(), due.date())


def _on_series(item: dict, day: date) -> bool:
    first = _anchor_of(item).date()
    return day >= first and day in _ring_days(item["repeat"], first, day)


def _occurrence_day(text: Any) -> date:
    """The day named by ``2026-12-11`` or by a date and time, in the person's zone."""
    if not isinstance(text, str) or not text.strip() or len(text) > 40 or "\0" in text:
        raise ReminderError("occurrence must be a date like 2026-12-11")
    text = text.strip()
    try:
        if len(text) == 10:
            return date.fromisoformat(text)
        moment = datetime.fromisoformat(text)
    except ValueError:
        raise ReminderError("occurrence must be a date like 2026-12-11") from None
    if moment.tzinfo is not None:
        moment = moment.astimezone()
    return moment.date()


def _past_skips(item: dict, now: datetime) -> dict | None:
    """Move the waiting ring past skipped days; None when no later ring exists.

    Skipped days before the waiting ring are forgotten.
    """
    skips = _skips(item)
    if not skips:
        return item
    anchor = item.get("anchor")
    for _ in range(len(skips) + 1):
        day = _pending_day(item)
        if day.isoformat() not in skips:
            break
        due = datetime.fromisoformat(item["due"])
        try:
            ring = next_ring(due, item["repeat"], max(now, due), anchor)
        except ReminderError:
            return None
        item = {**item, "due": ring.isoformat(timespec="minutes")}
    else:
        return item
    pending = _pending_day(item).isoformat()
    kept = [d for d in skips if d >= pending]
    item = {**item, "skip": kept} if kept else {k: v for k, v in item.items() if k != "skip"}
    return item


def _skip_past(data: dict, now: datetime) -> bool:
    """Move every waiting ring that sits on a skipped day past it (after a
    change of zone, or a file written by hand). Returns whether anything changed."""
    changed = False
    kept = []
    for item in data["items"]:
        if "repeat" in item and "skip" in item:
            moved = _past_skips(item, now)
            if moved != item:
                changed = True
            if moved is not None:
                kept.append(moved)
            continue
        kept.append(item)
    if changed:
        data["items"] = kept
    return changed


def _valid(item: Any) -> bool:
    if not isinstance(item, dict):
        return False
    id_, text, due = item.get("id"), item.get("text"), item.get("due")
    if not (isinstance(id_, str) and len(id_) <= 20 and re.fullmatch(r"r[0-9]+", id_)):
        return False
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT or _has_control(text):
        return False
    if item.get("repeat", "daily") not in REPEATS:
        return False
    if "anchor" in item and not _is_wall_time(item["anchor"]):
        return False
    try:
        if not isinstance(due, str) or "\0" in due:
            return False
        moment = datetime.fromisoformat(due)
        return moment.tzinfo is not None and 1 < moment.year < 9999
    except ValueError:
        return False


def _is_wall_time(text: Any) -> bool:
    """A date and time without an offset, as ``anchor`` is stored."""
    if not isinstance(text, str) or len(text) != len("2026-12-09T18:00") or "\0" in text:
        return False
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return False
    return moment.tzinfo is None and 1 < moment.year < 9999
