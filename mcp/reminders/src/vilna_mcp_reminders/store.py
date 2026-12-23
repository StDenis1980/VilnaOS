# SPDX-License-Identifier: Apache-2.0
"""The reminders of one person: a small JSON file, written atomically, mode 0600.

A reminder is a short text and a moment. The file is the only state: the
server adds and removes entries, and the notifier (``notify.py``) shows the
ones that are due and removes them. Times are stored with their UTC offset.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import tempfile
import unicodedata
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

FILE_NAME = "reminders.json"
MAX_REMINDERS = 100
MAX_TEXT = 200
MAX_AHEAD = timedelta(days=366)
# Days of the week a repeating reminder rings on (Monday is 0).
REPEATS = {
    "daily": range(7),
    "weekdays": range(5),
    "weekends": range(5, 7),
}


class ReminderError(Exception):
    """A request that cannot be done; the text goes back to the caller."""


def default_path(env: dict[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    base = env.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "vilna" / FILE_NAME


def next_ring(due: datetime, repeat: str, now: datetime) -> datetime:
    """The next moment after ``now`` on a day the repeat allows, at the same wall time.

    The wall time is the person's own, so a reminder at 07:00 stays at 07:00
    when the clocks change.
    """
    days = REPEATS[repeat]
    try:
        local = due.astimezone()
        day: date = max(local.date(), now.astimezone().date())
        for _ in range(9):
            moment = datetime.combine(day, local.time().replace(tzinfo=None)).astimezone()
            if moment > now and day.weekday() in days:
                return moment.replace(second=0, microsecond=0)
            day += timedelta(days=1)
    except (OverflowError, ValueError):  # past the last date there is
        pass
    raise ReminderError("no such day")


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
        return {"next_id": next_id, "items": items}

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
        data["next_id"] += 1
        data["items"].append(item)
        self._write(data)
        return item

    def put_back(self, item: Any) -> None:
        """Put a removed reminder back under its old id (undo of a cancel)."""
        if not _valid(item):
            raise ReminderError("not a reminder")
        data = self._read()
        clean = {k: item[k] for k in ("id", "text", "due", "repeat") if k in item}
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

    def remove(self, id_: Any) -> dict:
        data = self._read()
        for item in data["items"]:
            if item["id"] == id_:
                data["items"].remove(item)
                self._write(data)
                return item
        raise ReminderError(f"no reminder {id_!r}")

    def take_due(self, now: datetime) -> list[dict]:
        """Remove and return the reminders whose moment has come."""
        data = self._read()
        due = [i for i in data["items"] if datetime.fromisoformat(i["due"]) <= now]
        if due:
            kept = []
            for i in data["items"]:
                if i not in due:
                    kept.append(i)
                elif "repeat" in i:
                    with contextlib.suppress(ReminderError):  # no next day: it ends
                        ring = next_ring(datetime.fromisoformat(i["due"]), i["repeat"], now)
                        kept.append({**i, "due": ring.isoformat(timespec="minutes")})
            data["items"] = kept
            self._write(data)
        return sorted(due, key=_when)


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
    try:
        if not isinstance(due, str) or "\0" in due:
            return False
        moment = datetime.fromisoformat(due)
        return moment.tzinfo is not None and 1 < moment.year < 9999
    except ValueError:
        return False
