#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Which countries do our servers talk to? (monitoring plan, stage 2)

    python3 tools/egress_watch.py run     [--conf F] [--state F] [--conntrack F]
    python3 tools/egress_watch.py report  [--state F]

Run by a timer on the IONOS VPS every ten minutes (infra/monitoring). It reads the
connection table of the kernel (/proc/net/nf_conntrack), keeps the public addresses
that the server and its containers connect to, finds the country of each address
with a DNS question to Team Cymru (`<reversed ip>.origin.asn.cymru.com`, which sees
only the address asked about, nothing of our traffic), and tells an Uptime Kuma
"push" monitor `up`, or `down` with the addresses, when one of them lies in a
country of the deny list (default: Russia, Belarus, China with Hong Kong and Macao,
India, North Korea, Iran, Syria; the decision of Denys, 10.12.2026).

The config file is KEY=VALUE lines: PUSH_URL (the push URL of Kuma, secret, never in
the repository), DENY (country codes, space separated), IGNORE (addresses that are
known and fine). The state file keeps each address with its country and the times it
was first and last seen, so a short connection between two runs is still caught the
next time it appears. Needs `dig` (bind9-dnsutils) and root for the connection table.

Stdlib only.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable
from pathlib import Path

DEFAULT_DENY = "RU BY CN HK MO IN KP IR SY"
CONF = Path("/etc/vilna-monitoring/egress.conf")
STATE = Path("/var/lib/vilna-monitoring/egress-seen.json")
CONNTRACK = Path("/proc/net/nf_conntrack")


def parse_conf(text: str) -> dict[str, str]:
    conf: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            conf[key.strip()] = value.strip().strip('"')
    return conf


def is_public(addr: str) -> bool:
    return ipaddress.ip_address(addr).is_global


def outbound_addresses(table: str, local: Iterable[str], public: Callable[[str], bool] = is_public) -> set[str]:
    """Public destination addresses of connections that start on this machine or in its containers.

    `local` are address prefixes ("10.88." for podman, the host's own address). Only the
    first src/dst of a line are read: that is the direction in which the connection was
    opened.
    """
    prefixes = tuple(local)
    found: set[str] = set()
    for line in table.splitlines():
        first: dict[str, str] = {}  # the first src/dst is the direction in which it was opened
        for token in line.split():
            key, _, value = token.partition("=")
            if key in ("src", "dst") and key not in first:
                first[key] = value
        src, dst = first.get("src", ""), first.get("dst", "")
        if not src.startswith(prefixes):
            continue
        try:
            if public(dst):
                found.add(dst)
        except ValueError:
            continue
    return found


def cymru_country(ip: str) -> str | None:
    """Country code of the prefix that holds `ip`, or None when the question failed."""
    try:
        parts = ipaddress.ip_address(ip)
    except ValueError:
        return None
    if parts.version != 4:
        return None  # IPv6 is not used by our containers; left for later
    name = ".".join(reversed(ip.split("."))) + ".origin.asn.cymru.com"
    try:
        out = subprocess.run(["dig", "+short", "+time=4", "+tries=2", "TXT", name], capture_output=True, text=True, timeout=20, check=False).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    for line in out.splitlines():
        fields = [f.strip(' "') for f in line.split("|")]
        if len(fields) >= 3 and len(fields[2]) == 2:
            return fields[2].upper()
    return None


def update_state(state: dict[str, dict], seen: set[str], lookup: Callable[[str], str | None], now: float) -> None:
    for ip in sorted(seen):
        entry = state.get(ip)
        if entry is None:
            entry = {"country": None, "first": now, "last": now}
            state[ip] = entry
        entry["last"] = now
        if entry["country"] is None:
            entry["country"] = lookup(ip)  # stays None (and is asked again) when DNS failed


def denied(state: dict[str, dict], deny: set[str], ignore: set[str]) -> list[tuple[str, str]]:
    return sorted((ip, e["country"]) for ip, e in state.items() if e["country"] in deny and ip not in ignore)


def push(url: str, up: bool, message: str) -> None:
    # Kuma shows the Push URL with "?status=up&msg=OK&ping=" already on it; a second copy of
    # those parameters would make `status` a list and read as down, so the query is dropped.
    base = url.split("?", 1)[0]
    query = urllib.parse.urlencode({"status": "up" if up else "down", "msg": message[:200], "ping": ""})
    with urllib.request.urlopen(f"{base}?{query}", timeout=15) as resp:
        resp.read(256)


def host_prefixes() -> list[str]:
    out = subprocess.run(["ip", "-4", "-o", "addr", "show", "scope", "global"], capture_output=True, text=True, check=False).stdout
    own = [f.split("/")[0] for line in out.splitlines() for f in line.split() if "/" in f and f[0].isdigit()]
    return ["10.88."] + own  # 10.88.0.0/16 is the default network of podman


def load_state(path: Path) -> dict[str, dict]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def run(conf_path: Path, state_path: Path, conntrack: Path) -> int:
    conf = parse_conf(conf_path.read_text(encoding="utf-8")) if conf_path.exists() else {}
    deny = set(conf.get("DENY", DEFAULT_DENY).split())
    ignore = set(conf.get("IGNORE", "").split())
    state = load_state(state_path)
    update_state(state, outbound_addresses(conntrack.read_text(encoding="utf-8", errors="replace"), host_prefixes()), cymru_country, time.time())
    state_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = state_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1, sort_keys=True), encoding="utf-8")
    tmp.replace(state_path)
    bad = denied(state, deny, ignore)
    unknown = sum(1 for e in state.values() if e["country"] is None)
    message = "; ".join(f"{ip} {c}" for ip, c in bad[:5]) if bad else f"{len(state)} addresses, {unknown} country unknown"
    print(("DOWN: " if bad else "ok: ") + message)
    if conf.get("PUSH_URL"):
        try:
            push(conf["PUSH_URL"], not bad, message)
        except OSError as err:
            print(f"push failed: {err}", file=sys.stderr)
            return 1
    else:
        print("PUSH_URL is not set in the config: nothing is reported to Kuma.", file=sys.stderr)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_run = sub.add_parser("run")
    p_run.add_argument("--conf", type=Path, default=CONF)
    p_run.add_argument("--state", type=Path, default=STATE)
    p_run.add_argument("--conntrack", type=Path, default=CONNTRACK)
    p_rep = sub.add_parser("report")
    p_rep.add_argument("--state", type=Path, default=STATE)
    args = ap.parse_args(argv)
    if args.cmd == "run":
        return run(args.conf, args.state, args.conntrack)
    state = load_state(args.state)
    for ip, e in sorted(state.items(), key=lambda kv: (kv[1]["country"] or "~", kv[0])):
        print(f"{ip:<16} {e['country'] or '?':<3} first {time.strftime('%Y-%m-%d %H:%M', time.gmtime(e['first']))} last {time.strftime('%Y-%m-%d %H:%M', time.gmtime(e['last']))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
