# SPDX-License-Identifier: Apache-2.0
"""Show the reminders that are due, as desktop notifications.

    vilna-reminders-notify            # run until stopped (a user service)
    vilna-reminders-notify --once     # show what is due now and exit

It checks the reminders file every half minute. A reminder is removed from the
file when it is shown, so it is shown once; one missed while the computer was
off is shown at the next start, marked as late. The notification goes through
``gdbus`` to org.freedesktop.Notifications: the text is passed as one
argument, never through a shell.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import datetime, timedelta

from vilna_mcp_reminders.store import Store, default_path

INTERVAL_SECONDS = 30
LATE = timedelta(minutes=5)


def send(summary: str, body: str) -> bool:
    """One notification; False if the bus did not take it."""
    cmd = [
        "gdbus", "call", "--session",
        "--dest", "org.freedesktop.Notifications",
        "--object-path", "/org/freedesktop/Notifications",
        "--method", "org.freedesktop.Notifications.Notify",
        "Vilna", "0", "alarm-symbolic", summary, body, "[]", "{}", "0",
    ]  # fmt: skip
    try:
        return subprocess.run(cmd, capture_output=True, timeout=10, check=False).returncode == 0
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def check(
    store: Store,
    now: datetime,
    show: Callable[[str, str], bool] = send,
    late_label: str = "late",
) -> int:
    """Show every reminder that is due; put back any the bus refused."""
    shown = 0
    for item in store.take_due(now):
        due = datetime.fromisoformat(item["due"])
        body = due.strftime("%H:%M")
        if now - due > LATE:
            body = f"{body} ({late_label})"
        if show(item["text"], body):
            shown += 1
        else:
            store.put_back(item)
    return shown


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="vilna-reminders-notify")
    p.add_argument("--once", action="store_true")
    p.add_argument("--file", help="the reminders file (for tests)")
    args = p.parse_args(argv)
    store = Store(args.file or default_path())
    while True:
        check(store, datetime.now().astimezone())
        if args.once:
            return 0
        time.sleep(INTERVAL_SECONDS)


if __name__ == "__main__":
    sys.exit(main())
