#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Outside heartbeat: if Kuma and ntfy on this server answer, ping the dead man's
# switch (a Healthchecks.io check). If this server, Kuma or ntfy is down, no ping
# goes out and the outside service sends the mail. The address is a secret and lives
# only in /etc/vilna-monitoring/pulse.conf (PING_URL=..., mode 0600).
set -eu
if [ -z "${PING_URL:-}" ]; then
  echo "PING_URL is not set in /etc/vilna-monitoring/pulse.conf: no pulse sent" >&2
  exit 0
fi
curl -fsS -m 10 -o /dev/null http://127.0.0.1:3001/ || { echo "Kuma does not answer: no pulse" >&2; exit 1; }
curl -fsS -m 10 -o /dev/null http://127.0.0.1:8088/v1/health || { echo "ntfy does not answer: no pulse" >&2; exit 1; }
# The shabbat gate, once it is configured: if it is down, alerts would be lost.
if [ -s /etc/vilna-monitoring/gate.conf ]; then
  curl -fsS -m 10 -o /dev/null http://127.0.0.1:8099/health || { echo "the gate does not answer: no pulse" >&2; exit 1; }
fi
curl -fsS -m 15 --retry 3 -o /dev/null "$PING_URL"
