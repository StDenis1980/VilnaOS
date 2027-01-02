#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Move packages from the test channel to the stable one, only after a green gate.

Channels are two OBS projects: ``--test`` (everything from ``main`` lands
here) and ``--stable`` (what people's ``transactional-update dup`` reads).
``update_gate.py`` runs the update on the test channel in a VM and writes
``gate-result.json``; ``install_gate.py`` installs its newest ISO with Secure
Boot on and writes ``install-result.json``. This tool refuses to promote unless
every result it is given says PASS, is fresh, and describes exactly the sources
that the test project has now.

    promote_channel.py sources --project home:X:vilna:test > sources.json
    promote_channel.py promote --result gate-out/gate-result.json \\
        [--result install-out/install-result.json] --test home:X:vilna:test --stable home:X:vilna            # dry run
    promote_channel.py promote ... --yes                          # does it

Both commands read OBS through its public API, without credentials, and both
refuse while the test project is still building or has a failed package: then
its repository does not hold what its sources say. Only ``promote --yes``
writes, with ``osc copypac``, and needs ``osc`` with credentials. It holds the
stable project's publishing until every package is copied. Publishing is
a step that is hard to take back, so ``--yes`` is for the person who owns the
channel, or for a job that person has switched on (``nightly-qemu.yml``).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path


API = "https://api.opensuse.org/public"
# The repository that people update from; images are not part of an update.
REPOSITORY = "openSUSE_Tumbleweed"
# Where the ISO and the disk image are built; only a check of an ISO needs it.
IMAGES = "images"
# Package results that leave the published repository as the sources say.
BUILT = {"succeeded", "disabled", "excluded"}
POLL_SECONDS = 300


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
        raise Refused("the result has no sources: run the check with --sources")
    try:
        finished = datetime.fromisoformat(result["finished"])
    except (KeyError, ValueError):
        raise Refused("the result has no valid finish time") from None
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


def check_ready(results_xml: str, repository: str = REPOSITORY) -> None:
    """Raise ``Refused`` unless the project is fully built and published.

    ``results_xml`` is the answer of ``/build/<project>/_result``. While OBS
    builds, or when a package fails, the repository still holds the older
    binary, so a gate run would test something else than the sources.
    """
    results = [r for r in ET.fromstring(results_xml).findall("result") if r.get("repository") == repository]
    if not results:
        raise Refused(f"no build results for the repository {repository}")
    for r in results:
        if r.get("state") != "published" or r.get("dirty") == "true":
            raise Refused(f"the repository {repository} is not published yet (state {r.get('state')})")
        bad = sorted(f"{s.get('package')} ({s.get('code')})" for s in r.findall("status") if s.get("code") not in BUILT)
        if bad:
            raise Refused("packages are not built: " + ", ".join(bad))


def parse_sources(listing_xml: str) -> dict[str, dict[str, str]]:
    """``{package: {rev, srcmd5, verifymd5}}`` from ``/source/<project>?view=info``.

    ``srcmd5`` changes with every change inside one project; ``verifymd5``
    is the same in two projects that hold the same files.
    """
    out: dict[str, dict[str, str]] = {}
    for info in ET.fromstring(listing_xml).findall("sourceinfo"):
        name = info.get("package", "")
        entry = {k: info.get(k, "") for k in ("rev", "srcmd5", "verifymd5")}
        if not name or not all(entry.values()) or info.find("error") is not None:
            raise Refused(f"OBS has no complete source information for {name or 'a package'}")
        out[name] = entry
    if not out:
        raise Refused("the project lists no packages")
    return out


def outdated(test: dict[str, dict[str, str]], stable: dict[str, dict[str, str]]) -> list[str]:
    """The packages of the test project whose files the stable one does not have."""
    return sorted(p for p, t in test.items() if stable.get(p, {}).get("verifymd5") != t["verifymd5"])


def fetch(path: str) -> str:
    with urllib.request.urlopen(API + path, timeout=120) as answer:
        return answer.read().decode()


def project_sources(project: str) -> dict[str, dict[str, str]]:
    return parse_sources(fetch(f"/source/{project}?view=info"))


def ready_sources(project: str, wait_minutes: float = 0, images: bool = False) -> dict[str, dict[str, str]]:
    """The sources of a fully built project; while it is not one, ask again.

    Waiting never lowers the bar: after ``wait_minutes`` the refusal stands.
    """
    deadline = time.monotonic() + wait_minutes * 60
    while True:
        try:
            results = fetch(f"/build/{project}/_result")
            check_ready(results)
            if images:
                check_ready(results, IMAGES)
            return project_sources(project)
        except (Refused, OSError) as e:
            if time.monotonic() >= deadline:
                raise
            print(f"waiting for {project}: {e}", file=sys.stderr, flush=True)
            time.sleep(POLL_SECONDS)


def osc(*args: str) -> None:
    subprocess.run(["osc", *args], check=True)


def set_publish(project: str, on: bool) -> None:
    """Switch publishing of a project. Off, OBS keeps what it already published."""
    status = "enable" if on else "disable"
    osc("api", "-X", "POST", f"/source/{project}?cmd=set_flag&flag=publish&status={status}")


def copy_held(test_project: str, stable_project: str, test: dict[str, dict[str, str]], packages: list[str]) -> None:
    """Copy all ``packages`` with publishing off, so people never get half a set.

    A failed copy leaves publishing off; the next good run copies the rest and
    switches it on. So does a run that finds nothing left to copy.
    """
    if packages:
        set_publish(stable_project, False)
    for name in packages:
        # -r: exactly the revision that was compared, not what lands meanwhile.
        osc("copypac", "--expand", "-r", test[name]["rev"], test_project, name, stable_project, name)
        print(f"copied {name}")
    set_publish(stable_project, True)


def promote(args: argparse.Namespace) -> None:
    results = [(path.name, json.loads(path.read_text())) for path in args.result]
    test = ready_sources(args.test, args.wait)
    current = {p: e["srcmd5"] for p, e in test.items()}
    for name, result in results:
        try:
            check_result(result, current, datetime.now(timezone.utc), args.max_age_hours)
        except Refused as e:
            raise Refused(f"{name}: {e}") from None
    packages = outdated(test, project_sources(args.stable))
    if not packages:
        print("nothing to promote: the stable project has the same files")
    if args.yes:
        copy_held(args.test, args.stable, test, packages)
        return
    for name in packages:
        print(f"would copy {args.test}/{name} -> {args.stable}/{name}")
    print("dry run: nothing was copied (add --yes)")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sources", help="print {package: srcmd5} of a fully built project as JSON")
    s.add_argument("--project", required=True)
    s.add_argument("--images", action="store_true", help="the images must be built and published too")
    s.add_argument("--wait", type=float, default=0, help="minutes to wait for a build to finish")
    g = sub.add_parser("promote", help="copy the tested packages to the stable project")
    g.add_argument("--result", type=Path, action="append", required=True, help="a check's result; repeatable")
    g.add_argument("--test", required=True)
    g.add_argument("--stable", required=True)
    g.add_argument("--max-age-hours", type=float, default=36)
    g.add_argument("--wait", type=float, default=0, help="minutes to wait for a build to finish")
    g.add_argument("--yes", action="store_true", help="really copy (default: only say what would be copied)")
    args = p.parse_args(argv)

    try:
        if args.cmd == "sources":
            found = ready_sources(args.project, args.wait, args.images)
            json.dump({p: e["srcmd5"] for p, e in found.items()}, sys.stdout, indent=2, sort_keys=True)
            print()
        else:
            promote(args)
    except Refused as e:
        print(f"REFUSED: {e}", file=sys.stderr)
        return 1
    except (OSError, ValueError, urllib.error.URLError, ET.ParseError, subprocess.CalledProcessError) as e:
        print(f"promote_channel: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
