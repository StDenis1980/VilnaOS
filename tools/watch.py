#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Outside watch over the public parts of Vilna: sites, redirects, TLS, DNS, mail records.

    python3 tools/watch.py run    [--out results.json]   # exit 1 when a check is red
    python3 tools/watch.py report [--in results.json]    # open, update or close the issue
    python3 tools/watch.py quiet  [--at ISO-TIME]        # exit 0 inside the Saturday quiet time

`run` asks every public address from the outside, needs no secret and logs into no
server. Each check has a level: `crit` (K) and `warn` (B) are alerts; `info` (I) is only
written to the summary. A check must fail twice, 30 seconds apart, before it is red.

`report` keeps one open issue labelled `monitoring` (needs GH_TOKEN with issues: write
and GITHUB_REPOSITORY). It never writes during the quiet time (Friday sunset to Saturday
sunset in Valencia, plus a quarter of an hour either side, rule of the project): the
checks go on, the issue is opened or updated by the first run after the quiet time, so
Denys gets one message with the whole picture. No exceptions, also for `crit`.

Plan: infra/monitoring in the project folder (stage 0 of the monitoring plan).
Stdlib only, plus `dig` for the DNS checks (a check is red when `dig` is missing).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import shutil
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from zoneinfo import ZoneInfo

LAT, LON = 39.47, -0.376  # Valencia
MADRID = ZoneInfo("Europe/Madrid")
MARGIN = dt.timedelta(minutes=15)
TITLE = "Моніторинг: щось не працює"
LABEL = "monitoring"
TIMEOUT = 15

SITE = "https://vilnaos.com"
APEX_NS = {
    "desec": ["ns1.desec.io", "ns2.desec.org"],
    "bunny": ["kiki.bunny.net", "coco.bunny.net"],
}
TLS_HOSTS = [
    "vilnaos.com",
    "www.vilnaos.com",
    "reports.vilnaos.com",
    "speed.vilnaos.com",
    "flatpak.vilnaos.com",
    "chat.vilnaos.com",
    "account.vilnaos.com",
    "matrix.vilnaos.com",
]
# Names whose records must be the same at both DNS providers. The apex and www
# are left out: the failover of site-watch.yml may move them on purpose.
SAME_AT_BOTH = ["reports", "speed", "flatpak", "chat", "account", "matrix", "mrtc", "acme"]


@dataclass
class Result:
    id: str
    level: str  # crit | warn | info
    ok: bool
    detail: str


# --- the quiet time -------------------------------------------------------


def sunset_utc(day: dt.date) -> dt.datetime:
    """Sunset at Valencia in UTC (almanac algorithm, within a few minutes)."""
    n = day.timetuple().tm_yday
    lng_hour = LON / 15
    t = n + (18 - lng_hour) / 24
    m = 0.9856 * t - 3.289
    rad = math.radians
    lon_sun = (m + 1.916 * math.sin(rad(m)) + 0.020 * math.sin(rad(2 * m)) + 282.634) % 360
    ra = math.degrees(math.atan(0.91764 * math.tan(rad(lon_sun)))) % 360
    ra += math.floor(lon_sun / 90) * 90 - math.floor(ra / 90) * 90
    ra /= 15
    sin_dec = 0.39782 * math.sin(rad(lon_sun))
    cos_dec = math.cos(math.asin(sin_dec))
    cos_h = (math.cos(rad(90.833)) - sin_dec * math.sin(rad(LAT))) / (cos_dec * math.cos(rad(LAT)))
    cos_h = max(-1.0, min(1.0, cos_h))
    h = math.degrees(math.acos(cos_h)) / 15
    ut = (h + ra - 0.06571 * t - 6.622 - lng_hour) % 24
    midnight = dt.datetime(day.year, day.month, day.day, tzinfo=dt.timezone.utc)
    return midnight + dt.timedelta(hours=ut)


def in_quiet_time(now: dt.datetime) -> bool:
    """True from a quarter of an hour before Friday's sunset to a quarter after Saturday's."""
    local_day = now.astimezone(MADRID).date()
    for back in (0, 1, 2):
        friday = local_day - dt.timedelta(days=back)
        if friday.weekday() != 4:
            continue
        start = sunset_utc(friday) - MARGIN
        end = sunset_utc(friday + dt.timedelta(days=1)) + MARGIN
        if start <= now < end:
            return True
    return False


# --- single probes ----------------------------------------------------------


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # noqa: D401 - urllib hook
        return None


def fetch(url: str) -> tuple[int, dict[str, str], str]:
    opener = urllib.request.build_opener(_NoRedirect)
    req = urllib.request.Request(url, headers={"User-Agent": "vilna-watch/1"})
    try:
        with opener.open(req, timeout=TIMEOUT) as resp:
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read(65536).decode("utf-8", "replace")
    except urllib.error.HTTPError as err:
        return err.code, {k.lower(): v for k, v in err.headers.items()}, ""


def http_check(url: str, status=(200,), location: str = "", body: str = "") -> tuple[bool, str]:
    try:
        code, headers, text = fetch(url)
    except (urllib.error.URLError, OSError, ValueError) as err:
        return False, f"{url}: {err}"
    if code not in status:
        return False, f"{url}: HTTP {code}, expected {'/'.join(map(str, status))}"
    if location and location not in headers.get("location", ""):
        return False, f"{url}: Location is '{headers.get('location', '')}', expected '{location}'"
    if body and body not in text:
        return False, f"{url}: the answer lacks '{body}'"
    return True, f"{url}: HTTP {code}"


def cert_days(host: str) -> int:
    ctx = ssl.create_default_context()
    with socket.create_connection((host, 443), timeout=TIMEOUT) as sock:
        with ctx.wrap_socket(sock, server_hostname=host) as tls:
            cert = tls.getpeercert()
    end = ssl.cert_time_to_seconds(cert["notAfter"])
    return int((end - time.time()) // 86400)


def dig(name: str, rtype: str, server: str) -> list[str]:
    out = subprocess.run(
        ["dig", "+short", "+time=4", "+tries=2", rtype, name, f"@{server}"],
        capture_output=True, text=True, timeout=30, check=False,
    ).stdout
    return sorted(line.strip().lower() for line in out.splitlines() if line.strip())


# --- the checks -------------------------------------------------------------


def check_tls(host: str) -> tuple[str, bool, str]:
    try:
        days = cert_days(host)
    except (OSError, ssl.SSLError, KeyError) as err:
        return "crit", False, f"{host}: {err}"
    level = "crit" if days < 7 else "warn"
    return level, days >= 21, f"{host}: certificate valid for {days} more days"


def check_domain_expiry() -> tuple[str, bool, str]:
    try:
        _, _, text = fetch("https://rdap.verisign.com/com/v1/domain/vilnaos.com")
        events = json.loads(text)["events"]
        end = next(e["eventDate"] for e in events if e["eventAction"] == "expiration")
        days = (dt.datetime.fromisoformat(end.replace("Z", "+00:00")) - dt.datetime.now(dt.timezone.utc)).days
    except (OSError, ValueError, KeyError, StopIteration, urllib.error.URLError) as err:
        return "info", False, f"vilnaos.com expiry unknown: {err}"
    return ("crit" if days < 14 else "warn"), days >= 60, f"vilnaos.com registered for {days} more days"


def check_dns() -> list[Result]:
    if not shutil.which("dig"):
        return [Result("dns", "crit", False, "dig is not installed")]
    out: list[Result] = []
    for provider, servers in APEX_NS.items():
        for server in servers:
            soa = dig("vilnaos.com", "SOA", server)
            out.append(Result(f"dns:{server}", "crit", bool(soa), f"{server} ({provider}) {'answers' if soa else 'does not answer'}"))
    first = {p: s[0] for p, s in APEX_NS.items()}
    for label in SAME_AT_BOTH:
        name = f"{label}.vilnaos.com"
        rec = {p: (dig(name, "A", s), dig(name, "CNAME", s)) for p, s in first.items()}
        same = rec["desec"] == rec["bunny"] and any(rec["desec"])
        detail = f"{name} is the same at both providers" if same else f"{name} differs or is empty: desec={rec['desec']}, bunny={rec['bunny']}"
        out.append(Result(f"dns-same:{label}", "warn", same, detail))
    mx = dig("vilnaos.com", "MX", first["desec"])
    txt = " ".join(dig("vilnaos.com", "TXT", first["desec"]))
    dmarc = dig("_dmarc.vilnaos.com", "TXT", first["desec"])
    dkim = dig("MBO0001._domainkey.vilnaos.com", "CNAME", first["desec"])
    mail_ok = any("mailbox.org" in m for m in mx) and "mailbox.org" in txt and bool(dmarc) and bool(dkim)
    out.append(Result("mail-dns", "warn", mail_ok, "mail records (MX, SPF, DKIM, DMARC) present" if mail_ok else f"mail records missing: MX={mx}, SPF has mailbox.org={'mailbox.org' in txt}, DMARC={bool(dmarc)}, DKIM={bool(dkim)}"))
    return out


def definitions():
    """(id, level, callable returning (ok, detail)) for the HTTP checks."""
    return [
        ("site", "crit", lambda: http_check(f"{SITE}/", body="Vilna")),
        ("www", "warn", lambda: http_check("https://www.vilnaos.com/", status=(301, 308), location="vilnaos.com")),
        *[
            (f"redirect:{d}", "warn", lambda d=d: http_check(f"https://{d}/", status=(301, 302, 308), location="vilnaos.com"))
            for d in ("vilnaos.es", "vilnaos.eu", "vilnaos.online")
        ],
        *[
            (f"gloxi:{d}", "warn", lambda d=d: http_check(f"https://{d}/", status=(301,), location="vilnaos.com/gloxi"))
            for d in ("gloxi.eu", "gloxi.org", "gloxi.es", "gloxi.online")
        ],
        ("flatpak-summary", "crit", lambda: http_check("https://flatpak.vilnaos.com/repo/summary")),
        ("flatpak-config", "crit", lambda: http_check("https://flatpak.vilnaos.com/repo/config")),
        ("flatpak-repofile", "warn", lambda: http_check("https://flatpak.vilnaos.com/vilna.flatpakrepo")),
        ("reports", "warn", lambda: http_check("https://reports.vilnaos.com/healthz", body="ok")),
        ("speed", "warn", lambda: http_check("https://speed.vilnaos.com/empty.php")),
        ("chat", "warn", lambda: http_check("https://chat.vilnaos.com/")),
        ("account", "warn", lambda: http_check("https://account.vilnaos.com/", status=(200, 302))),
        ("matrix-versions", "warn", lambda: http_check("https://matrix.vilnaos.com/_matrix/client/versions", body="versions")),
        ("matrix-wellknown", "warn", lambda: http_check(f"{SITE}/.well-known/matrix/server", body="m.server")),
        ("huggingface", "info", lambda: http_check("https://huggingface.co/", status=(200, 301, 302))),
        ("open-meteo", "info", lambda: http_check("https://api.open-meteo.com/v1/forecast?latitude=39.47&longitude=-0.38&current=temperature_2m", body="current")),
    ]


def twice(fn) -> tuple[bool, str]:
    ok, detail = fn()
    if not ok:
        time.sleep(30)
        ok, detail = fn()
    return ok, detail


def run_all() -> list[Result]:
    results = [Result(i, lvl, *twice(fn)) for i, lvl, fn in definitions()]
    for host in TLS_HOSTS:
        level, ok, detail = check_tls(host)
        if not ok and level != "crit":  # one more look before a warning
            time.sleep(30)
            level, ok, detail = check_tls(host)
        results.append(Result(f"tls:{host}", level, ok, detail))
    level, ok, detail = check_domain_expiry()
    results.append(Result("domain:vilnaos.com", level, ok, detail))
    dns_first = check_dns()
    again = [r for r in dns_first if not r.ok]
    if again:
        time.sleep(30)
        dns_second = {r.id: r for r in check_dns()}
        dns_first = [dns_second.get(r.id, r) for r in dns_first]
    results.extend(dns_first)
    return results


# --- the issue --------------------------------------------------------------


def gh(*args: str, data: dict | None = None) -> object:
    cmd = ["gh", "api", *args]
    if data is not None:
        cmd += ["--input", "-"]
    out = subprocess.run(cmd, input=json.dumps(data) if data is not None else None, capture_output=True, text=True, check=True).stdout
    return json.loads(out) if out.strip() else None


def body_for(red: list[dict]) -> str:
    lines = ["Автоматична перевірка ззовні (tools/watch.py, workflow `watch.yml`). Червоне зараз:", ""]
    for r in sorted(red, key=lambda r: (r["level"] != "crit", r["id"])):
        mark = "К" if r["level"] == "crit" else "В"
        lines.append(f"- [{mark}] `{r['id']}`: {r['detail']}")
    lines += ["", "К — критично, В — важливо. Задача закриється сама, коли все стане зеленим."]
    return "\n".join(lines)


def report(results: list[dict], now: dt.datetime) -> int:
    red = [r for r in results if not r["ok"] and r["level"] in ("crit", "warn")]
    if in_quiet_time(now):
        print(f"Quiet time: {len(red)} red checks are kept for the first run after it; nothing is written.")
        return 0
    repo = os.environ["GITHUB_REPOSITORY"]
    open_issues = gh(f"repos/{repo}/issues?labels={LABEL}&state=open&per_page=10")
    issue = next((i for i in open_issues if "pull_request" not in i), None)
    if red and issue is None:
        gh(f"repos/{repo}/issues", data={"title": TITLE, "body": body_for(red), "labels": [LABEL]})
    elif red and issue is not None:
        if (issue.get("body") or "") != body_for(red):
            old = {line for line in (issue.get("body") or "").splitlines() if line.startswith("- [")}
            new = [line for line in body_for(red).splitlines() if line.startswith("- [") and line not in old]
            gh(f"repos/{repo}/issues/{issue['number']}", data={"body": body_for(red)})
            if new:
                gh(f"repos/{repo}/issues/{issue['number']}/comments", data={"body": "Нове:\n" + "\n".join(new)})
    elif issue is not None:
        gh(f"repos/{repo}/issues/{issue['number']}/comments", data={"body": "Усе знову зелене."})
        gh(f"repos/{repo}/issues/{issue['number']}", data={"state": "closed", "state_reason": "completed"})
    return 0


def summary(results: list[dict]) -> str:
    rows = ["| | рівень | перевірка | |", "|---|---|---|---|"]
    for r in results:
        rows.append(f"| {'✅' if r['ok'] else '❌'} | {r['level']} | `{r['id']}` | {r['detail']} |")
    return "\n".join(rows)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_run = sub.add_parser("run")
    p_run.add_argument("--out", default="results.json")
    p_rep = sub.add_parser("report")
    p_rep.add_argument("--in", dest="inp", default="results.json")
    p_q = sub.add_parser("quiet")
    p_q.add_argument("--at", default="")
    args = ap.parse_args(argv)
    if args.cmd == "quiet":
        at = dt.datetime.fromisoformat(args.at) if args.at else dt.datetime.now(dt.timezone.utc)
        return 0 if in_quiet_time(at.astimezone(dt.timezone.utc)) else 1
    if args.cmd == "run":
        results = [r.__dict__ for r in run_all()]
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(results, f, ensure_ascii=False, indent=1)
        text = summary(results)
        print(text)
        if os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
                f.write(text + "\n")
        return 1 if any(not r["ok"] and r["level"] != "info" for r in results) else 0
    with open(args.inp, encoding="utf-8") as f:
        return report(json.load(f), dt.datetime.now(dt.timezone.utc))


if __name__ == "__main__":
    sys.exit(main())
