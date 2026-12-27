# SPDX-License-Identifier: GPL-3.0-or-later
"""``vilna-erase status`` shows what would be erased; ``vilna-erase now`` does it.

``now`` is for a person at a terminal: it refuses when there is no terminal, so
that a script or an agent cannot feed it the confirmation.
"""

from __future__ import annotations

import argparse
import socket
import sys
from collections.abc import Sequence

from vilna_erase import messages
from vilna_erase.i18n import N_, _
from vilna_erase.plan import PlanError, read_plan

NEEDS_TERMINAL = N_("Run this in a terminal yourself. Nothing was erased.")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="vilna-erase")
    parser.add_argument("command", choices=("status", "now"))
    command = parser.parse_args(argv).command
    try:
        plan = read_plan()
    except PlanError:
        print(_(messages.UNKNOWN), file=sys.stderr)
        return 1
    print("\n".join(messages.describe(plan, messages.people())))
    if plan.blockers:
        return 1
    if command == "status":
        return 0
    if not sys.stdin.isatty():
        print(_(NEEDS_TERMINAL), file=sys.stderr)
        return 2
    print(_(messages.CONFIRM).format(name=socket.gethostname()))
    try:
        typed = input("> ").strip()
    except (EOFError, KeyboardInterrupt):
        print(_(messages.CANCELLED), file=sys.stderr)
        return 1
    problem = messages.run_helper(typed)
    if problem is None:
        return 0
    print(problem, file=sys.stderr)
    return 1
