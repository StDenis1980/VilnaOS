#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Moves vilnaos.com between its two hosts when the main one stops answering (ADR 0032).

    python3 tools/site_guard.py run      [--conf F] [--state F] [--hold F]
    python3 tools/site_guard.py status   [--state F]
    python3 tools/site_guard.py pause    [--hold F]     # no automatic moves until `resume`
    python3 tools/site_guard.py resume   [--hold F]

Run by a timer on the IONOS VPS every minute (infra/site-guard), not by GitHub Actions:
on 17.12.2026 the Actions queue held a job for more than twenty minutes while the site
was down. Each run asks both hosts by address (tools/site_dns.py probe, the same check
as site-watch.yml). Then:

- the main host (statichost) fails `FAILS` runs in a row, the spare host (this VPS)
  is fine, and the site is on statichost: `site_dns.py failover ionos --yes`;
- the site was moved by this script, the main host has been fine `RETURN_OKS` runs in
  a row and at least `MIN_DWELL` minutes have passed since the move (longer than the
  DNS TTL, so a short recovery cannot make the site jump back and forth): the same
  command back to statichost;
- at most `MAX_MOVES` moves in 24 hours; after that the script stops, says so and
  waits for a person;
- a move made by hand (site-watch.yml, "move to") is never undone by this script: it
  only returns what it moved itself;
- if the spare host fails too, nothing moves (there is nowhere better to go) and the
  gate gets a message once.

The touch file `pause` stops all of this, for maintenance. Every move and every stop
goes to the shabbat gate (tools/quiet_gate.py, POST /kuma) so that ntfy tells Denys, held
in the quiet time like any other alert; the move itself is not held.

The config file (mode 0600) is KEY=VALUE lines: DESEC_TOKEN and BUNNY_API_KEY (secrets,
read from the file only, never from the repository), optional FAILS, RETURN_OKS,
MIN_DWELL, MAX_MOVES, GATE_URL (default http://127.0.0.1:8099/kuma).

Stdlib only.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import site_dns  # noqa: E402

CONF = Path("/etc/vilna-site/guard.conf")
STATE = Path("/var/lib/vilna-site/guard.json")
HOLD = Path("/var/lib/vilna-site/guard.pause")
MAIN, SPARE = "statichost", "ionos"
DAY = 24 * 3600
RECHECK = 600  # seconds between reads of DNS while the site was moved by hand

DEFAULTS = {"FAILS": 3, "RETURN_OKS": 20, "MIN_DWELL": 65, "MAX_MOVES": 4}


def new_state() -> dict:
    return {
        "active": MAIN,  # where the site is, as far as this script knows
        "by_guard": False,  # the last move was this script's
        "fails": 0,  # runs in a row in which the main host failed
        "oks": 0,  # runs in a row in which the main host was fine
        "moved_at": 0.0,
        "moves": [],  # times of the moves of the last 24 hours
        "frozen": False,  # too many moves: a person decides
        "both_down_told": False,
        "checked_at": 0.0,  # when DNS was last read from the providers
    }


def parse_conf(text: str) -> dict[str, str]:
    conf: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            conf[key.strip()] = value.strip().strip('"')
    return conf


def limits(conf: dict[str, str]) -> dict[str, int]:
    out = dict(DEFAULTS)
    for key in DEFAULTS:
        try:
            out[key] = max(1, int(conf[key]))
        except (KeyError, ValueError):
            pass
    return out


def decide(state: dict, main_ok: bool, spare_ok: bool, now: float, lim: dict[str, int]) -> tuple[str | None, str | None]:
    """The next step for one run, and a message for the gate if there is one.

    Changes `state` (counters, the time of a move) but moves nothing itself. The
    first value is a host to move the site to, or None."""
    state["moves"] = [t for t in state["moves"] if now - t < DAY]
    state["fails"] = 0 if main_ok else state["fails"] + 1
    state["oks"] = state["oks"] + 1 if main_ok else 0
    if spare_ok:
        state["both_down_told"] = False

    if state["frozen"]:
        return None, None

    if not main_ok and not spare_ok and state["fails"] == lim["FAILS"] and not state["both_down_told"]:
        state["both_down_told"] = True
        return None, "Обидва хости сайту не відповідають (statichost і VPS): перемикати нікуди."

    want = None
    if state["active"] == MAIN and state["fails"] >= lim["FAILS"] and spare_ok:
        want = SPARE
    elif (
        state["active"] == SPARE
        and state["by_guard"]
        and main_ok
        and state["oks"] >= lim["RETURN_OKS"]
        and now - state["moved_at"] >= lim["MIN_DWELL"] * 60
    ):
        want = MAIN
    elif state["active"] == SPARE and not spare_ok and main_ok and state["by_guard"]:
        # the spare host broke while it carried the site, and the main one is back
        want = MAIN
    if want is None:
        return None, None
    if len(state["moves"]) >= lim["MAX_MOVES"]:
        state["frozen"] = True
        return None, f"Автоперемикання зупинено: {lim['MAX_MOVES']} переміщень за добу. Далі вручну (site-watch.yml, «move to»)."
    return want, None


def apply_move(state: dict, host: str, now: float) -> None:
    state["active"] = host
    state["by_guard"] = host == SPARE
    state["moved_at"] = now
    state["moves"].append(now)
    state["fails"] = 0
    state["oks"] = 0


def load_state(path: Path) -> dict:
    state = new_state()
    try:
        state.update(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    return state


def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    tmp.replace(path)


def probe_both(z: site_dns.Zone) -> tuple[bool, bool]:
    """(main fine, spare fine), each asked by its own address, IPv4 only."""
    result = site_dns.probe(z, ipv6=False)
    return (
        not any(result[MAIN].values()),
        not any(result[SPARE].values()),
    )


def move_site(z: site_dns.Zone, host: str) -> int:
    """The same code path as the manual failover, with --yes."""
    return site_dns.sync(z, None, False, yes=True, host=host)


def detect_active(z: site_dns.Zone) -> str | None:
    """Where the apex and www point now, read from the providers (needs the tokens).

    None if neither host matches (someone changed DNS by hand): the script then keeps
    what it knew."""
    for host in (MAIN, SPARE):
        if site_dns.sync(z, None, False, yes=None, host=host) == 0:
            return host
    return None


def tell(conf: dict[str, str], ok: bool, message: str) -> None:
    """One message to the shabbat gate, which decides when ntfy gets it. Never raises."""
    body = {"monitor": {"name": "Сайт (автоперемикання)"}, "heartbeat": {"status": 1 if ok else 0, "msg": message}}
    request = urllib.request.Request(
        conf.get("GATE_URL", "http://127.0.0.1:8099/kuma"),
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as resp:
            resp.read(64)
    except Exception as exc:  # noqa: BLE001 - the move matters more than the message
        print(f"gate unreachable: {exc}", file=sys.stderr)


def run(
    conf: dict[str, str],
    state_path: Path,
    hold: Path,
    zone: site_dns.Zone,
    probe: Callable[[site_dns.Zone], tuple[bool, bool]] = probe_both,
    mover: Callable[[site_dns.Zone, str], int] = move_site,
    teller: Callable[[dict[str, str], bool, str], None] = tell,
    now: float | None = None,
    detect: Callable[[site_dns.Zone], str | None] = detect_active,
) -> int:
    now = time.time() if now is None else now
    state = load_state(state_path)
    # Where the site is: trusted when this script moved it; otherwise (first run, or a
    # move by hand that this script cannot see) read from the providers every ten minutes.
    if not state["by_guard"] and now - state["checked_at"] >= RECHECK:
        try:
            found = detect(zone)
            state["active"] = found or state["active"]
            state["checked_at"] = now
        except Exception as exc:  # noqa: BLE001 - keep what we knew
            print(f"could not read DNS, keeping {state['active']}: {exc}", file=sys.stderr)
    main_ok, spare_ok = probe(zone)
    if hold.exists():
        # counters still run, so the state is right when the pause ends
        decide(state, main_ok, spare_ok, now, limits(conf))
        save_state(state_path, state)
        print("paused")
        return 0
    want, note = decide(state, main_ok, spare_ok, now, limits(conf))
    if note:
        teller(conf, False, note)
    if want:
        try:
            mover(zone, want)
        except Exception as exc:  # noqa: BLE001 - a half-written move is retried next run
            print(f"move to {want} failed: {exc}", file=sys.stderr)
            teller(conf, False, f"Не вдалося перемкнути сайт на {want}: {exc}")
            save_state(state_path, state)
            return 1
        apply_move(state, want, now)
        if want == SPARE:
            teller(conf, False, "statichost не відповідав: vilnaos.com і www перемкнено на запасний хост (VPS). Повернення — автоматичне, коли statichost стабільно працює.")
        else:
            teller(conf, True, "statichost знову працює стабільно: vilnaos.com і www повернено на нього.")
    save_state(state_path, state)
    print(f"active={state['active']} main_ok={main_ok} spare_ok={spare_ok} fails={state['fails']} oks={state['oks']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--conf", type=Path, default=CONF)
    ap.add_argument("--state", type=Path, default=STATE)
    ap.add_argument("--hold", type=Path, default=HOLD)
    ap.add_argument("cmd", choices=("run", "status", "pause", "resume"))
    args = ap.parse_args(argv)

    if args.cmd == "status":
        print(json.dumps(load_state(args.state), indent=2))
        print("paused" if args.hold.exists() else "running")
        return 0
    if args.cmd == "pause":
        args.hold.parent.mkdir(parents=True, exist_ok=True)
        args.hold.touch()
        return 0
    if args.cmd == "resume":
        args.hold.unlink(missing_ok=True)
        return 0

    try:
        conf = parse_conf(args.conf.read_text(encoding="utf-8"))
    except OSError as exc:
        print(f"{args.conf}: {exc}", file=sys.stderr)
        return 1
    for key in ("DESEC_TOKEN", "BUNNY_API_KEY"):
        if conf.get(key):
            os.environ[key] = conf[key]
    try:
        zone = site_dns.load()
    except site_dns.ZoneError as exc:
        print(exc, file=sys.stderr)
        return 1
    return run(conf, args.state, args.hold, zone)


if __name__ == "__main__":
    sys.exit(main())
