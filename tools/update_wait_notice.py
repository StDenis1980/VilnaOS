#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""A plain-language reminder when automatic updates wait for a connection
without a data limit (#881).

This extends the read-only rule of tools/metered_update.py: it also takes the
time of the last successful update and keeps the time of the last reminder in
the user's state directory. The thresholds come from that module. It does
not show notifications or start updates itself.

Input is a JSON object:

    {"last_success": 1796000000, "waiting_since": 1796100000}

Each time is seconds since the epoch or an ISO 8601 date and time with a UTC
offset, or null. "waiting_since" null means that no update is waiting for
this reason. Optional fields: "last_notice" (the reminder of the previous
notifier) and "now" (default: the current time).

Rules:

* Notify once the update has waited at least 14 days, and not again until at
  least 7 days have passed since the last reminder. Days are 24 hours of
  elapsed time, also across daylight saving changes.
* A successful update at or after the start of the wait cancels the reminder.
  It does not cancel the weekly limit.
* If the clock is behind a known time, do not notify.
* A missing state file is a first run. A corrupt state file suppresses the
  reminder for 7 days, because the previous reminder time is unknown.

Switched off unless VILNA_UPDATE_WAIT_NOTICE=1. Exit codes: 0 no reminder,
1 a reminder is due, 2 invalid input, a state or file error, wrong usage, or
the tool is switched off.
"""

from __future__ import annotations

import argparse
import errno
import fcntl
import importlib.util
import json
import os
import re
import stat
import sys
import tempfile
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def _load_existing() -> Any:
    path = Path(__file__).resolve().with_name("metered_update.py")
    spec = importlib.util.spec_from_file_location("_update_wait_notice_base", path)
    if spec is None or spec.loader is None:
        raise ImportError("cannot load metered_update.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


base = _load_existing()

ENABLE_ENV = "VILNA_UPDATE_WAIT_NOTICE"
NOTICE_AFTER = base.NOTICE_AFTER
NOTICE_REPEAT = base.NOTICE_REPEAT
LANGUAGES = base.LANGUAGES
MAX_INPUT = 16 * 1024
MAX_STATE = 4 * 1024
MAX_PATH = 4096
MAX_TIME_TEXT = 64
STATE_NAME = "update-wait-notice.json"
LOCK_NAME = "update-wait-notice.lock"

_ISO = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(?::[0-9]{2}(?:\.[0-9]{1,6})?)?"
    r"(?:Z|[+-][0-9]{2}:[0-9]{2})"
)
_NUMBER = re.compile(r"[0-9]+(?:\.[0-9]+)?")

# kind -> (title, body). Bodies stay within the 200 characters of the notifier.
TEXTS = {
    "en": {
        "outdated": (
            "Your computer needs updating",
            "No update has succeeded for at least two weeks. To save internet data, updates "
            "are paused, including security fixes. Use unlimited Wi-Fi or run the update yourself.",
        ),
        "unknown": (
            "Your computer needs updating",
            "Updates have paused for at least two weeks to save internet data, including "
            "security fixes. Use unlimited Wi-Fi or run the update yourself to keep safe.",
        ),
    },
    "uk": {
        "outdated": (
            "Комп’ютеру потрібні оновлення",
            "Комп’ютер не оновлювався щонайменше два тижні: оновлення призупинено, щоб заощадити "
            "інтернет. Підключіться до безлімітного Wi-Fi або оновіть його вручну для захисту.",
        ),
        "unknown": (
            "Комп’ютеру потрібні оновлення",
            "Щонайменше два тижні оновлення призупинено, щоб заощадити інтернет, зокрема захисні "
            "оновлення. Підключіться до безлімітного Wi-Fi або оновіть комп’ютер вручну.",
        ),
    },
    "es": {
        "outdated": (
            "Tu ordenador necesita actualizarse",
            "No se ha actualizado desde hace al menos dos semanas. Las actualizaciones se pausaron "
            "para ahorrar datos. Usa un wifi ilimitado o actualiza tú para mantenerlo seguro.",
        ),
        "unknown": (
            "Tu ordenador necesita actualizarse",
            "Las actualizaciones, también las de seguridad, llevan al menos dos semanas en pausa "
            "para ahorrar datos. Usa un wifi ilimitado o actualiza tú para mantenerlo seguro.",
        ),
    },
}


class NoticeError(Exception):
    """The input is invalid or the state cannot be used safely."""


@dataclass(frozen=True)
class Decision:
    notify: bool
    reason: str
    kind: str | None = None
    title: str | None = None
    body: str | None = None
    warning: str | None = None


@dataclass(frozen=True)
class State:
    last_notice: float | None = None
    seen: float | None = None


def enabled(environment: Mapping[str, str] | None = None) -> bool:
    env = os.environ if environment is None else environment
    return env.get(ENABLE_ENV) == "1"


def _moment(value: Any, name: str, *, required: bool = False) -> float | None:
    """Seconds since the epoch. Convert aware times to UTC before comparing."""
    if value is None and not required:
        return None
    number: float | None = None
    try:
        if isinstance(value, datetime):
            if value.tzinfo is not None and value.utcoffset() is not None:
                number = base.parse_time(value.astimezone(UTC).timestamp())
        elif isinstance(value, str):
            if len(value) <= MAX_TIME_TEXT:
                text = value.rstrip("\n")
                if _NUMBER.fullmatch(text):
                    number = base.parse_time(text)
                elif _ISO.fullmatch(text):
                    offset = text[-6:]
                    if offset[0] in "+-" and (int(offset[1:3]) > 23 or int(offset[4:]) > 59):
                        raise ValueError("invalid UTC offset")
                    parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
                    number = base.parse_time(parsed.astimezone(UTC).timestamp())
        elif type(value) in (int, float):
            number = base.parse_time(value)
    except (ValueError, OverflowError, OSError):
        number = None
    if number is None:
        raise NoticeError(f'"{name}" is not a valid time')
    return number


def decide(
    last_success: Any,
    waiting_since: Any,
    last_notice: Any,
    now: Any,
    *,
    lang: str = "en",
    active: bool = False,
) -> Decision:
    """Pure decision: whether to remind the person and with which text."""
    if not active:
        return Decision(False, "disabled")
    if lang not in LANGUAGES:
        raise NoticeError("the language must be uk, en or es")
    current = _moment(now, "now", required=True)
    success = _moment(last_success, "last_success")
    since = _moment(waiting_since, "waiting_since")
    shown = _moment(last_notice, "last_notice")
    assert current is not None
    if since is None:
        return Decision(False, "not_waiting")
    if any(t is not None and t > current for t in (success, since, shown)):
        return Decision(False, "clock_back")
    if success is not None and success >= since:
        return Decision(False, "updated")
    if current - since < NOTICE_AFTER:
        return Decision(False, "waiting")
    if shown is not None and current - shown < NOTICE_REPEAT:
        return Decision(False, "recent")
    kind = "unknown" if success is None else "outdated"
    title, body = TEXTS[lang][kind]
    return Decision(True, "notice", kind, title, body)


def state_path(environment: Mapping[str, str] | None = None) -> Path:
    """$XDG_STATE_HOME/vilna/update-wait-notice.json; relative XDG paths are ignored."""
    env = os.environ if environment is None else environment
    home = env.get("XDG_STATE_HOME", "")
    if home and os.path.isabs(home):
        root = Path(home)
    else:
        user = env.get("HOME", "")
        if not user or not os.path.isabs(user):
            user = os.path.expanduser("~")
        if not os.path.isabs(user):
            raise NoticeError("cannot find the user's state directory")
        root = Path(user) / ".local" / "state"
    path = root / "vilna" / STATE_NAME
    if len(os.fsencode(path)) > MAX_PATH or "\x00" in str(path):
        raise NoticeError("the state path is invalid or too long")
    return path


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def _constant(name: str) -> Any:
    raise ValueError("non-finite number")


def _decode(data: bytes, limit: int) -> Any:
    if len(data) > limit:
        raise NoticeError(f"input is larger than {limit} bytes")
    try:
        return json.loads(data.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_constant)
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise NoticeError("input is not valid JSON") from None


def _read_fd(fd: int, limit: int) -> bytes:
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        raise NoticeError("not a regular file")
    data = b""
    while len(data) <= limit:
        chunk = os.read(fd, limit + 1 - len(data))
        if not chunk:
            break
        data += chunk
    if len(data) > limit:
        raise NoticeError(f"input is larger than {limit} bytes")
    return data


def validate(record: Any) -> dict[str, float | None]:
    if not isinstance(record, dict):
        raise NoticeError("the input is not a JSON object")
    required = {"last_success", "waiting_since"}
    allowed = required | {"last_notice", "now"}
    if not required <= record.keys():
        raise NoticeError('"last_success" and "waiting_since" are required (or null)')
    if record.keys() - allowed:
        raise NoticeError("the input has unknown fields")
    result = {name: _moment(record.get(name), name) for name in sorted(allowed - {"now"})}
    current = record["now"] if "now" in record else time.time()
    result["now"] = _moment(current, "now", required=True)
    return result


def read_input(path: str) -> dict[str, float | None]:
    if not path or len(os.fsencode(path)) > MAX_PATH or "\x00" in path:
        raise NoticeError("the input path is invalid or too long")
    try:
        if path == "-":
            data = sys.stdin.buffer.read(MAX_INPUT + 1)
        else:
            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
            try:
                data = _read_fd(fd, MAX_INPUT)
            finally:
                os.close(fd)
    except OSError as error:
        raise NoticeError(f"cannot read the input: {error.strerror}") from None
    return validate(_decode(data, MAX_INPUT))


def read_state(path: Path) -> tuple[State, str]:
    """The state and its condition: ok, missing or corrupt."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except FileNotFoundError:
        return State(), "missing"
    except OSError as error:
        if error.errno == errno.ELOOP:
            raise NoticeError("the state file is a symbolic link") from None
        raise NoticeError(f"cannot open the state: {error.strerror}") from None
    try:
        regular = stat.S_ISREG(os.fstat(fd).st_mode)
    except OSError as error:
        os.close(fd)
        raise NoticeError(f"cannot read the state: {error.strerror}") from None
    if not regular:
        os.close(fd)
        raise NoticeError("the state file is not a regular file")
    try:
        data = _read_fd(fd, MAX_STATE)
        record = _decode(data, MAX_STATE)
        if not isinstance(record, dict) or set(record) != {"version", "last_notice", "seen"}:
            return State(), "corrupt"
        if type(record["version"]) is not int or record["version"] != 1:
            return State(), "corrupt"
        values: dict[str, float | None] = {}
        for name in ("last_notice", "seen"):
            value = record[name]
            if value is not None and type(value) not in (int, float):
                return State(), "corrupt"
            values[name] = _moment(value, name)
        return State(values["last_notice"], values["seen"]), "ok"
    except NoticeError:
        return State(), "corrupt"
    except OSError as error:
        raise NoticeError(f"cannot read the state: {error.strerror}") from None
    finally:
        os.close(fd)


def write_state(path: Path, state: State) -> None:
    data = json.dumps(
        {"version": 1, "last_notice": state.last_notice, "seen": state.seen},
        separators=(",", ":"),
    )
    temporary: str | None = None
    try:
        fd, temporary = tempfile.mkstemp(prefix=".update-wait-", dir=path.parent)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(data + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        temporary = None
    except OSError as error:
        raise NoticeError(f"cannot write the state: {error.strerror}") from None
    finally:
        if temporary is not None:
            with suppress(FileNotFoundError):
                os.unlink(temporary)


@contextmanager
def _locked(path: Path) -> Iterator[None]:
    fd: int | None = None
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(
            path.with_name(LOCK_NAME),
            os.O_RDWR | os.O_CREAT | os.O_NONBLOCK | os.O_NOFOLLOW,
            0o600,
        )
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise NoticeError("the lock file is not a regular file")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise NoticeError("another check is running") from None
        yield
    except OSError as error:
        raise NoticeError(f"cannot use the state directory: {error.strerror}") from None
    finally:
        if fd is not None:
            os.close(fd)


def _latest(*values: float | None) -> float | None:
    known = [value for value in values if value is not None]
    return max(known) if known else None


def check(
    record: Mapping[str, Any],
    *,
    lang: str = "en",
    path: Path | None = None,
    dry_run: bool = False,
    deliver: Callable[[Decision], bool] | None = None,
    environment: Mapping[str, str] | None = None,
) -> Decision:
    """Decide with the stored state and record a due reminder.

    The reminder is recorded before it is returned or delivered, so a crash
    cannot cause a second one within the week. The deliver callback may return
    False when the desktop did not show it; the previous reminder time is kept.
    """
    if not enabled(environment):
        return Decision(False, "disabled")
    values = validate(dict(record) if isinstance(record, Mapping) else record)
    if lang not in LANGUAGES:
        raise NoticeError("the language must be uk, en or es")
    target = state_path(environment) if path is None else path

    def run() -> Decision:
        stored, condition = read_state(target)
        current = values["now"]
        assert current is not None
        previous = _latest(stored.last_notice, values["last_notice"])

        if condition == "corrupt":
            if not dry_run:
                write_state(target, State(current, current))
            return Decision(
                False,
                "state_corrupt",
                warning="corrupt state: reminders are paused for 7 days",
            )

        times = (previous, stored.seen, values["last_success"], values["waiting_since"])
        if any(t is not None and t > current for t in times):
            if not dry_run:
                # A reminder recorded while the clock was far ahead must not
                # silence reminders for years: restart its week now.
                fixed = current if previous is not None and previous > current else previous
                write_state(target, State(fixed, current))
            return Decision(False, "clock_back", warning="the clock is behind a recorded time")

        decision = decide(
            values["last_success"],
            values["waiting_since"],
            previous,
            current,
            lang=lang,
            active=True,
        )
        if dry_run:
            return decision
        if not decision.notify:
            updated = State(previous, current)
            if updated != stored:
                write_state(target, updated)
            return decision

        write_state(target, State(current, current))
        if deliver is not None and not deliver(decision):
            if condition == "missing":
                try:
                    target.unlink()
                except OSError as error:
                    raise NoticeError(f"cannot restore the state: {error.strerror}") from None
            else:
                write_state(target, State(previous, current))
            return replace(
                decision, notify=False, reason="not_delivered", kind=None, title=None, body=None
            )
        return decision

    if dry_run:
        return run()
    with _locked(target):
        return run()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Decide whether to remind the person about paused automatic updates.",
        allow_abbrev=False,
    )
    parser.add_argument("input", help="JSON input file, or - for standard input")
    parser.add_argument("--lang", choices=LANGUAGES, help="uk, en or es (default: from the locale)")
    parser.add_argument("--json", action="store_true", help="print the decision as JSON")
    parser.add_argument("--dry-run", action="store_true", help="decide without writing the state")
    args = parser.parse_args(argv)
    if not enabled():
        print(f"update_wait_notice: switched off (set {ENABLE_ENV}=1)", file=sys.stderr)
        return 2
    try:
        record = read_input(args.input)
        lang = base.language(args.lang, os.environ)
        decision = check(record, lang=lang, dry_run=args.dry_run)
    except (NoticeError, ValueError, OSError) as error:
        print(f"update_wait_notice: {error}", file=sys.stderr)
        return 2
    if decision.warning:
        print(f"update_wait_notice: {decision.warning}", file=sys.stderr)
    if args.json:
        print(
            json.dumps(
                {
                    "notify": decision.notify,
                    "reason": decision.reason,
                    "kind": decision.kind,
                    "title": decision.title,
                    "body": decision.body,
                    "warning": decision.warning,
                },
                ensure_ascii=False,
            )
        )
    elif decision.notify:
        print(decision.title)
        print(decision.body)
    return 1 if decision.notify else 0


if __name__ == "__main__":
    sys.exit(main())
