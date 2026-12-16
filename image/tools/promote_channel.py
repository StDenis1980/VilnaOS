#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Move packages from the test channel to the stable one, only after a green gate.

Channels are two OBS projects: ``--test`` (everything from ``main`` lands
here) and ``--stable`` (what people's ``transactional-update dup`` reads).
``update_gate.py`` runs the update on the test channel in a VM and writes
``gate-result.json``. This tool refuses to promote unless that file says PASS,
is fresh, and describes exactly the sources that the test project has now.

    promote_channel.py sources --project home:X:vilna:test > sources.json
    promote_channel.py promote --result gate-out/gate-result.json \\
        --test home:X:vilna:test --stable home:X:vilna            # dry run
    promote_channel.py promote ... --yes                          # does it

``sources`` and ``promote --yes`` need ``osc`` with credentials. Without
``--yes`` nothing is written: the tool says what it would copy. Publishing is
a step that is hard to take back, so ``--yes`` is for the person who owns the
channel, or for a job that person has switched on.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path


class Refused(Exception):
    """The gate's result does not allow promotion."""


def check_result(result: dict, current: dict[str, str], now: datetime, max_age_hours: float = 36) -> list[str]:
    """The packages to promote, or raise ``Refused`` with the reason.

    ``current`` is ``{package: srcmd5}`` of the test project now. Every package
    that differs from what the gate tested, or that is new, blocks the
    promotion: an untested source must not slip in with a tested one.
    """
    if result.get("verdict") != "PASS":
        raise Refused(f"the gate did not pass: {result.get('reason', 'no reason given')}")
    tested = result.get("sources")
    if not tested:
        raise Refused("gate-result.json has no sources: run update_gate.py with --sources")
    try:
        finished = datetime.fromisoformat(result["finished"])
    except (KeyError, ValueError):
        raise Refused("gate-result.json has no valid finish time") from None
    if finished.tzinfo is None:
        finished = finished.replace(tzinfo=timezone.utc)
    if now - finished > timedelta(hours=max_age_hours):
        raise Refused(f"the result is older than {max_age_hours:g} hours")
    if finished - now > timedelta(minutes=5):
        raise Refused("the result is dated in the future")
    changed = sorted(p for p in current if tested.get(p) != current[p])
    if changed:
        raise Refused("the test channel changed after the gate ran: " + ", ".join(changed))
    gone = sorted(p for p in tested if p not in current)
    if gone:
        raise Refused("tested packages are gone from the test channel: " + ", ".join(gone))
    return sorted(current)


def osc(*args: str) -> str:
    return subprocess.run(["osc", *args], check=True, capture_output=True, text=True).stdout


def project_sources(project: str) -> dict[str, str]:
    """``{package: srcmd5}`` of an OBS project (expanded, so links count)."""
    listing = osc("api", f"/source/{project}")
    out: dict[str, str] = {}
    for name in re.findall(r'<entry name="([^"]+)"', listing):
        info = osc("api", f"/source/{project}/{name}?view=info")
        m = re.search(r'srcmd5="([0-9a-f]+)"', info)
        if not m:
            raise SystemExit(f"promote_channel: no srcmd5 for {project}/{name}")
        out[name] = m.group(1)
    return out


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sources", help="print {package: srcmd5} of a project as JSON")
    s.add_argument("--project", required=True)
    g = sub.add_parser("promote", help="copy the tested packages to the stable project")
    g.add_argument("--result", type=Path, required=True)
    g.add_argument("--test", required=True)
    g.add_argument("--stable", required=True)
    g.add_argument("--max-age-hours", type=float, default=36)
    g.add_argument("--yes", action="store_true", help="really copy (default: only say what would be copied)")
    args = p.parse_args(argv)

    if args.cmd == "sources":
        json.dump(project_sources(args.project), sys.stdout, indent=2, sort_keys=True)
        print()
        return 0
    try:
        result = json.loads(args.result.read_text())
        packages = check_result(result, project_sources(args.test), datetime.now(timezone.utc), args.max_age_hours)
    except (OSError, ValueError) as e:
        print(f"promote_channel: cannot read the result: {e}", file=sys.stderr)
        return 2
    except Refused as e:
        print(f"REFUSED: {e}", file=sys.stderr)
        return 1
    for name in packages:
        if not args.yes:
            print(f"would copy {args.test}/{name} -> {args.stable}/{name}")
            continue
        osc("copypac", "--expand", args.test, name, args.stable, name)
        print(f"copied {name}")
    if not args.yes:
        print("dry run: nothing was copied (add --yes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
