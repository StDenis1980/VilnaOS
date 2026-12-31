#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Install Debian packages on a CI runner, giving up on a mirror that hangs.

A job once sat in ``apt-get update`` for six hours. Each call here has a time
limit, and the update and the install are tried three times together.

Run: python3 tools/ci_apt.py [apt-get install options] PACKAGE ...
Exit code: 0 installed, 1 all tries failed, 2 wrong call.
"""

from __future__ import annotations

import subprocess
import sys
import time

TRIES = 3
PAUSE = 30
# Seconds for one `apt-get update` and one `apt-get install`.
UPDATE_LIMIT = 300
INSTALL_LIMIT = 600
NETWORK = [
    "-o", "Acquire::Retries=3",
    "-o", "Acquire::http::Timeout=30",
    "-o", "Acquire::https::Timeout=30",
]  # fmt: skip


def limited(seconds: int, *command: str) -> list[str]:
    # timeout runs under sudo, so that it may stop apt-get.
    return ["sudo", "timeout", "--kill-after=30", str(seconds), *command]


def install(packages: list[str], run=subprocess.run, sleep=time.sleep) -> int:
    steps = [
        limited(UPDATE_LIMIT, "apt-get", *NETWORK, "update"),
        limited(INSTALL_LIMIT, "apt-get", *NETWORK, "install", "-y", "-q", *packages),
    ]
    for attempt in range(1, TRIES + 1):
        if all(run(step).returncode == 0 for step in steps):
            return 0
        print(f"ci_apt: try {attempt} of {TRIES} failed", flush=True)
        if attempt < TRIES:
            sleep(PAUSE)
            # An install stopped halfway leaves dpkg to be finished first.
            run(limited(INSTALL_LIMIT, "dpkg", "--configure", "-a"))
    return 1


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__, file=sys.stderr)
        return 2
    return install(argv)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
