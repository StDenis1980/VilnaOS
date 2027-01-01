#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Hold the upload to the test channel while a nightly check may promote it.

The gate notes the sources of the test project, runs for a while, and the
promotion refuses if they changed or OBS is building again. Uploads from merges
during that time would stop every promotion (31.12.2026), so ``obs.yml`` calls
this before it uploads. The environment gives GITHUB_REPOSITORY and GH_TOKEN
(``actions: read``). After ``--minutes`` the upload goes on with a warning:
a stuck run must not keep ``main`` out of the test channel.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone

WORKFLOW = "nightly-qemu.yml"
# Only these runs promote. A run of a pull request never does.
EVENTS = {"schedule", "workflow_dispatch"}
# A run is done well within this; older unfinished ones are stuck.
MAX_AGE = timedelta(hours=8)
POLL_SECONDS = 120


def running(runs: list[dict], now: datetime) -> list[int]:
    """The ids of the runs that may still promote."""
    return [
        r["id"]
        for r in runs
        if r["status"] != "completed"
        and r["event"] in EVENTS
        and r["head_branch"] == "main"
        and now - datetime.fromisoformat(r["created_at"].replace("Z", "+00:00"))
        < MAX_AGE
    ]


def fetch_runs() -> list[dict]:
    url = f"https://api.github.com/repos/{os.environ['GITHUB_REPOSITORY']}/actions/workflows/{WORKFLOW}/runs?branch=main&per_page=20"
    request = urllib.request.Request(
        url, headers={"Authorization": f"Bearer {os.environ['GH_TOKEN']}"}
    )
    with urllib.request.urlopen(request, timeout=60) as answer:
        return json.load(answer)["workflow_runs"]


def wait(
    minutes: float, fetch=fetch_runs, sleep=time.sleep, clock=time.monotonic
) -> bool:
    """True once no nightly run is unfinished; False when the time is up."""
    deadline = clock() + minutes * 60
    while True:
        try:
            ids = running(fetch(), datetime.now(timezone.utc))
            if not ids:
                return True
            why = "nightly check " + ", ".join(map(str, ids)) + " is not finished"
        except (OSError, ValueError, KeyError) as e:
            why = f"GitHub did not list the nightly runs: {e}"
        if clock() >= deadline:
            print(f"::warning::{why}; uploading all the same", flush=True)
            return False
        print(f"waiting: {why}", flush=True)
        sleep(POLL_SECONDS)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--minutes", type=float, default=240)
    wait(p.parse_args(argv).minutes)
    return 0


if __name__ == "__main__":
    sys.exit(main())
