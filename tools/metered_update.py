#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Should the automatic update wait for a connection that is not metered,
and is it time to tell the person? (#873, #881)

The installed system already does both: `vilna-not-metered` skips the
automatic update when NetworkManager says the connection is metered, and
`vilna-update-notice` tells the person after two weeks, at most once a
week. This tool answers the same questions from a recorded check (a
fixture), without NetworkManager, D-Bus or root, so the rules can be read
and tested on their own. It changes nothing on the computer.

A fixture is a JSON object (see tools/fixtures/metered_update/README.md)::

    {"metered": "u 3", "deferred_since": "1796790400\n", "last_said": null,
     "now": 1798000000}

Rules, as in the installed scripts:

* NMMetered 1 (yes) and 3 (guessed yes, a phone's hotspot): defer.
* 2 (no) and 4 (guessed no): run, and the wait starts again from zero.
* 0 (unknown), no answer or an answer that cannot be read: run, as before,
  and keep counting the wait.
* The person is told only while the connection is metered, when the update
  has waited at least 14 days, and not again within 7 days of the last time.

Clock changes follow the installed scripts too. A notice "shown" in the
future does not block a notice that is otherwise due, so a notice recorded
while the clock was far ahead does not silence the next one. A readable mark
of the wait is kept as it is, even when it is in the future.

Only a mark that cannot be read as a positive time is handled differently:
on a metered connection the wait starts again from now, whereas the
installed script keeps any non-empty mark.

It is switched off unless VILNA_METERED_UPDATE=1. Exit codes: 0 the
automatic update may run, 1 it is deferred, 2 the input cannot be read, the
usage is wrong or the tool is switched off.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import stat
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ENABLE_ENV = "VILNA_METERED_UPDATE"
DAY = 24 * 60 * 60
# #881: tell the person after 14 days of waiting, at most once a week.
NOTICE_AFTER = 14 * DAY
NOTICE_REPEAT = 7 * DAY
MAX_BYTES = 64 * 1024
MAX_DEPTH = 8
# Seconds since the epoch stay below this for a very long time.
MAX_TIME = 1e12

# NMMetered values.
NAMES = {0: "unknown", 1: "yes", 2: "no", 3: "guess-yes", 4: "guess-no"}
METERED = (1, 3)
UNMETERED = (2, 4)

LANGUAGES = ("uk", "en", "es")

# reason -> text, for the person or the log.
TEXT = {
    "en": {
        "run": "The connection is not metered: the automatic update may run.",
        "run_unknown": "NetworkManager does not say whether the connection is metered: "
        "the automatic update may run, as before.",
        "defer": "The connection is metered: the automatic update waits for a connection "
        "that is not metered.",
        "notice": "Updates are waiting. Your connection is metered, so for over two weeks "
        "your system has not updated itself, not even security fixes. An update can use "
        "a lot of data.",
        "recent": "The connection is metered. The person was told about the waiting update "
        "less than a week ago, so nothing is shown again.",
        "waiting": "The connection is metered. The update has waited less than two weeks, "
        "so the person is not told yet.",
    },
    "uk": {
        "run": "З’єднання не лімітне: автоматичне оновлення може запуститися.",
        "run_unknown": "NetworkManager не каже, чи з’єднання лімітне: автоматичне оновлення "
        "може запуститися, як і раніше.",
        "defer": "З’єднання лімітне: автоматичне оновлення чекає на з’єднання без ліміту.",
        "notice": "Оновлення чекають. Ваш інтернет лімітний, тому вже понад два тижні "
        "система не оновлювалася сама, навіть виправлення безпеки. Оновлення може забрати "
        "багато трафіку.",
        "recent": "З’єднання лімітне. Людині вже казали про оновлення, що чекає, менш ніж "
        "тиждень тому, тому вдруге нічого не показуємо.",
        "waiting": "З’єднання лімітне. Оновлення чекає менш ніж два тижні, тому людині ще "
        "нічого не кажемо.",
    },
    "es": {
        "run": "La conexión no es de uso medido: la actualización automática puede ejecutarse.",
        "run_unknown": "NetworkManager no indica si la conexión es de uso medido: la "
        "actualización automática puede ejecutarse, como antes.",
        "defer": "La conexión es de uso medido: la actualización automática espera una "
        "conexión sin límite de datos.",
        "notice": "Hay actualizaciones pendientes. Tu conexión es de uso medido, así que "
        "hace más de dos semanas que el sistema no se actualiza solo, ni siquiera con "
        "correcciones de seguridad. Actualizar puede gastar muchos datos.",
        "recent": "La conexión es de uso medido. Hace menos de una semana que se avisó de "
        "la actualización pendiente, así que no se vuelve a mostrar.",
        "waiting": "La conexión es de uso medido. La actualización lleva menos de dos "
        "semanas esperando, así que todavía no se avisa.",
    },
}


class InputError(Exception):
    """The fixture cannot be read or does not have the expected shape."""


@dataclass(frozen=True)
class Decision:
    metered: str  # yes, no, guess-yes, guess-no, unknown
    defer: bool
    notify: bool
    # What the mark should hold after this check: a time, or None for no mark.
    deferred_since: float | None
    reason: str  # key of TEXT


def parse_metered(value: Any) -> int | None:
    """The NMMetered number in a busctl answer such as "u 3", or None."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value in NAMES else None
    if not isinstance(value, str) or len(value) > 64:
        return None
    # As vilna-not-metered: the shell drops trailing newlines, the rest must match exactly.
    text = value.rstrip("\n")
    for state in NAMES:
        if text == f"u {state}":
            return state
    return None


def parse_time(value: Any) -> float | None:
    """A stored time: a number or the text of the mark file; None if unreadable."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str):
        if len(value) > 64:
            return None
        try:
            value = float(value.strip())
        except ValueError:
            return None
    if not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    if not math.isfinite(number) or not 0 < number < MAX_TIME:
        return None
    return number


def decide(record: Mapping[str, Any]) -> Decision:
    """Whether to defer the automatic update and whether to tell the person."""
    if not isinstance(record, Mapping):
        raise InputError("the fixture is not a JSON object")
    now = parse_time(record.get("now"))
    if now is None:
        raise InputError('"now" is missing or is not a positive time')
    state = parse_metered(record.get("metered"))
    name = NAMES.get(state, "unknown") if state is not None else "unknown"
    since = parse_time(record.get("deferred_since"))
    shown = parse_time(record.get("last_said"))

    if state in METERED:
        # The first skip starts the wait; a readable mark is kept, even one from the future.
        start = now if since is None else since
        notify = False
        reason = "waiting"
        if now - start >= NOTICE_AFTER:
            # As vilna-update-notice: only a notice shown within the last 7 days blocks.
            if shown is not None and 0 <= now - shown < NOTICE_REPEAT:
                reason = "recent"
            else:
                notify, reason = True, "notice"
        return Decision(name, True, notify, start, reason)
    if state in UNMETERED:
        return Decision(name, False, False, None, "run")
    return Decision(name, False, False, since, "run_unknown")


def _depth(value: Any, level: int = 0) -> int:
    if level > MAX_DEPTH:
        return level
    if isinstance(value, dict):
        return max((_depth(v, level + 1) for v in value.values()), default=level)
    if isinstance(value, list):
        return max((_depth(v, level + 1) for v in value), default=level)
    return level


def _no_constant(name: str) -> Any:
    raise InputError(f"{name} is not allowed in the fixture")


def load(path: str) -> Any:
    """Read a regular file of at most MAX_BYTES and parse it as JSON."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    except OSError as error:
        raise InputError(f"cannot open the fixture: {error.strerror}") from None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise InputError("the fixture is not a regular file")
        data = b""
        while len(data) <= MAX_BYTES:
            chunk = os.read(fd, MAX_BYTES + 1 - len(data))
            if not chunk:
                break
            data += chunk
    except OSError as error:
        raise InputError(f"cannot read the fixture: {error.strerror}") from None
    finally:
        os.close(fd)
    if len(data) > MAX_BYTES:
        raise InputError(f"the fixture is larger than {MAX_BYTES} bytes")
    try:
        record = json.loads(data.decode("utf-8"), parse_constant=_no_constant)
    except (UnicodeDecodeError, ValueError, RecursionError) as error:
        raise InputError(f"the fixture is not valid JSON: {error}") from None
    if _depth(record) > MAX_DEPTH:
        raise InputError("the fixture is nested too deeply")
    return record


def language(requested: str | None, environment: Mapping[str, str]) -> str:
    if requested:
        return requested
    locale = next(
        (environment[k] for k in ("LC_ALL", "LC_MESSAGES", "LANG") if environment.get(k)), ""
    )
    code = locale.split(".")[0].split("_")[0].split("@")[0].lower()
    return code if code in LANGUAGES else "en"


def report(decision: Decision, lang: str) -> str:
    words = TEXT[lang]
    lines = [
        f"connection: {decision.metered}",
        f"defer: {'yes' if decision.defer else 'no'}",
        f"notify: {'yes' if decision.notify else 'no'}",
        words[decision.reason],
    ]
    return "\n".join(lines)


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Any:
        self.print_usage(sys.stderr)
        print(f"{self.prog}: {message}", file=sys.stderr)
        raise SystemExit(2)


def main(argv: list[str] | None = None) -> int:
    parser = _Parser(
        description="Decide from a recorded NetworkManager check whether the "
        "automatic update waits and whether to tell the person."
    )
    parser.add_argument("fixture", help="JSON fixture, see tools/fixtures/metered_update")
    parser.add_argument("--lang", choices=LANGUAGES, help="uk, en or es (default: from the locale)")
    parser.add_argument("--json", action="store_true", help="print the decision as JSON")
    args = parser.parse_args(argv)
    if os.environ.get(ENABLE_ENV) != "1":
        print(f"metered_update: switched off (set {ENABLE_ENV}=1)", file=sys.stderr)
        return 2
    try:
        decision = decide(load(args.fixture))
    except InputError as error:
        print(f"metered_update: {Path(args.fixture).name}: {error}", file=sys.stderr)
        return 2
    lang = language(args.lang, os.environ)
    if args.json:
        print(
            json.dumps(
                {
                    "connection": decision.metered,
                    "defer": decision.defer,
                    "notify": decision.notify,
                    "deferred_since": decision.deferred_since,
                    "message": TEXT[lang][decision.reason],
                },
                ensure_ascii=False,
            )
        )
    else:
        print(report(decision, lang))
    return 1 if decision.defer else 0


if __name__ == "__main__":
    sys.exit(main())
