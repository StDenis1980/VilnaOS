#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The shabbat gate between Uptime Kuma and ntfy.

Kuma posts every alert to this small local service (a "Webhook" notification). Outside the
quiet time it goes on to ntfy at once. In the quiet time (a quarter of an hour before Friday's
sunset to a quarter of an hour after Saturday's, Valencia; no exceptions) nothing is sent: the
alerts are kept in a file, and when the quiet time ends one summary goes to ntfy.

It listens on 127.0.0.1 only (Kuma runs on the host network). Config file
/etc/vilna-monitoring/gate.conf (mode 0600): NTFY_TOKEN (a secret), optional NTFY_URL
(default http://127.0.0.1:8088), TOPIC (default vilna-critical), PORT (default 8099).

Run: python3 tools/quiet_gate.py serve      (the service)
     python3 tools/quiet_gate.py status     (what waits in the queue)
     python3 tools/quiet_gate.py digest     (the weekly summary to ntfy; a timer runs it on Sunday morning)
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import watch  # the quiet time lives there  # noqa: E402

CONF = Path("/etc/vilna-monitoring/gate.conf")
QUEUE = Path("/var/lib/vilna-monitoring/gate-queue.jsonl")
LOG = Path("/var/lib/vilna-monitoring/gate-log.jsonl")  # every alert, for the weekly digest
KEEP = dt.timedelta(days=35)
DOWN, UP, PENDING, MAINTENANCE = 0, 1, 2, 3


def parse_conf(text: str) -> dict[str, str]:
    conf: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            conf[key.strip()] = value.strip().strip('"')
    return conf


def read_alert(payload: dict, now: dt.datetime) -> dict:
    """What matters of a Kuma webhook body. The test button sends no heartbeat."""
    beat = payload.get("heartbeat") or {}
    monitor = payload.get("monitor") or {}
    status = beat.get("status")
    return {
        "time": now.isoformat(timespec="seconds"),
        # Kuma sends monitor/heartbeat/msg; Beszel (a generic webhook) sends title/message
        "name": monitor.get("name") or payload.get("title") or "Kuma",
        "status": status if isinstance(status, int) else None,
        "msg": str(payload.get("msg") or beat.get("msg") or payload.get("message") or "")[:300],
    }


def message_for(alert: dict) -> dict:
    """One alert as an ntfy JSON message (down is urgent, up is a quiet note)."""
    if alert["status"] == DOWN:
        title, priority, tags = f"🔴 {alert['name']}", 5, ["rotating_light"]
    elif alert["status"] == UP:
        title, priority, tags = f"🟢 {alert['name']}", 3, ["white_check_mark"]
    else:
        title, priority, tags = f"{alert['name']}", 4, ["bell"]
    return {"title": title, "message": alert["msg"] or title, "priority": priority, "tags": tags}


def summary_message(alerts: list[dict]) -> dict:
    """One message for everything that came in the quiet time: the last state of each monitor."""
    last: dict[str, dict] = {}
    count: dict[str, int] = {}
    for alert in alerts:
        last[alert["name"]] = alert
        count[alert["name"]] = count.get(alert["name"], 0) + 1
    down = [n for n, a in last.items() if a["status"] == DOWN]
    lines = []
    for name, alert in last.items():
        mark = {DOWN: "🔴", UP: "🟢"}.get(alert["status"], "•")
        lines.append(f"{mark} {name}: {alert['msg'] or '—'} ({count[name]}×, останнє {alert['time'][11:16]} UTC)")
    head = "Тиша скінчилась. " + (f"Ще не працює: {', '.join(down)}." if down else "Усе, що було, відновилось.")
    return {
        "title": "Підсумок за час тиші",
        "message": head + "\n" + "\n".join(lines),
        "priority": 5 if down else 3,
        "tags": ["rotating_light"] if down else ["white_check_mark"],
    }


def load_queue(path: Path = QUEUE) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def publish(conf: dict[str, str], message: dict) -> None:
    body = dict(message, topic=conf.get("TOPIC", "vilna-critical"))
    request = urllib.request.Request(
        conf.get("NTFY_URL", "http://127.0.0.1:8088"),
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {conf['NTFY_TOKEN']}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=15) as resp:
        resp.read(256)


def handle(alert: dict, now: dt.datetime, conf: dict[str, str], queue: Path, send=publish, log: Path | None = None) -> str:
    """Send at once, or keep for the summary. A failed send is kept too, never lost."""
    if log is not None:
        with log.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(alert, ensure_ascii=False) + "\n")
    if not watch.in_quiet_time(now):
        try:
            send(conf, message_for(alert))
            return "sent"
        except Exception as exc:  # noqa: BLE001 - keep the alert whatever the reason
            print(f"ntfy refused or unreachable, kept: {exc}", file=sys.stderr)
    with queue.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(alert, ensure_ascii=False) + "\n")
    return "kept"


def flush(now: dt.datetime, conf: dict[str, str], queue: Path, send=publish) -> bool:
    """When the quiet time is over and something waits: one summary, then the file is emptied."""
    if watch.in_quiet_time(now):
        return False
    alerts = load_queue(queue)
    if not alerts:
        return False
    try:
        send(conf, summary_message(alerts))
    except Exception as exc:  # noqa: BLE001 - try again at the next tick
        print(f"summary not sent, will retry: {exc}", file=sys.stderr)
        return False
    queue.unlink()
    return True


def digest_message(alerts: list[dict], since: dt.datetime) -> dict:
    """The week in one note: per monitor, how many times it went down, and the last known state."""
    week = [a for a in alerts if dt.datetime.fromisoformat(a["time"]) >= since]
    if not week:
        return {"title": "Тиждень моніторингу", "message": "За тиждень не було жодного сповіщення.", "priority": 2, "tags": ["white_check_mark"]}
    downs: dict[str, int] = {}
    last: dict[str, dict] = {}
    for a in week:
        last[a["name"]] = a
        if a["status"] == DOWN:
            downs[a["name"]] = downs.get(a["name"], 0) + 1
    still = [n for n, a in last.items() if a["status"] == DOWN]
    lines = [f"{n}: {c}× падало" for n, c in sorted(downs.items(), key=lambda kv: -kv[1])]
    head = f"Усього сповіщень: {len(week)}. " + (f"Зараз не працює: {', '.join(still)}." if still else "Зараз усе працює.")
    return {
        "title": "Тиждень моніторингу",
        "message": head + ("\n" + "\n".join(lines) if lines else ""),
        "priority": 4 if still else 3,
        "tags": ["bar_chart"],
    }


def digest(now: dt.datetime, conf: dict[str, str], log: Path, send=publish) -> bool:
    """Send the weekly digest (never in the quiet time) and drop log lines older than 35 days."""
    if watch.in_quiet_time(now):
        return False
    alerts = load_queue(log)
    try:
        send(conf, digest_message(alerts, now - dt.timedelta(days=7)))
    except Exception as exc:  # noqa: BLE001
        print(f"digest not sent: {exc}", file=sys.stderr)
        return False
    keep = [a for a in alerts if dt.datetime.fromisoformat(a["time"]) >= now - KEEP]
    if log.exists():
        log.write_text("".join(json.dumps(a, ensure_ascii=False) + "\n" for a in keep), encoding="utf-8")
    return True


def serve(conf: dict[str, str]) -> int:
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # keep the journal short
            pass

        def _reply(self, code: int, text: str = "ok") -> None:
            data = text.encode()
            self.send_response(code)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):  # noqa: N802
            self._reply(200 if self.path == "/health" else 404)

        def do_POST(self):  # noqa: N802
            if self.path != "/kuma":
                return self._reply(404)
            try:
                length = min(int(self.headers.get("Content-Length", "0")), 65536)
                payload = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                return self._reply(400, "bad json")
            now = dt.datetime.now(dt.timezone.utc)
            with lock:
                result = handle(read_alert(payload if isinstance(payload, dict) else {}, now), now, conf, QUEUE, log=LOG)
            self._reply(200, result)

    def ticker() -> None:
        while True:
            time.sleep(60)
            with lock:
                flush(dt.datetime.now(dt.timezone.utc), conf, QUEUE)

    threading.Thread(target=ticker, daemon=True).start()
    server = ThreadingHTTPServer(("127.0.0.1", int(conf.get("PORT", "8099"))), Handler)
    print("quiet gate listening", file=sys.stderr)
    server.serve_forever()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["serve", "status", "digest"])
    args = parser.parse_args(argv)
    if args.command == "digest":
        conf = parse_conf(CONF.read_text(encoding="utf-8")) if CONF.exists() else {}
        if not conf.get("NTFY_TOKEN"):
            print(f"NTFY_TOKEN is not set in {CONF}", file=sys.stderr)
            return 1
        return 0 if digest(dt.datetime.now(dt.timezone.utc), conf, LOG) else 1
    if args.command == "status":
        alerts = load_queue()
        quiet = watch.in_quiet_time(dt.datetime.now(dt.timezone.utc))
        print(f"quiet time now: {'yes' if quiet else 'no'}; {len(alerts)} alert(s) wait")
        return 0
    conf = parse_conf(CONF.read_text(encoding="utf-8")) if CONF.exists() else {}
    if not conf.get("NTFY_TOKEN"):
        print(f"NTFY_TOKEN is not set in {CONF}", file=sys.stderr)
        return 1
    return serve(conf)


if __name__ == "__main__":
    raise SystemExit(main())
