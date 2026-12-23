#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Beszel hub on the IONOS VPS (with Kuma and ntfy, infra/monitoring). Run as root from a checkout:
#   sudo bash infra/monitoring/beszel/install-hub.sh        # the hub on 127.0.0.1:8090 only
#   sudo bash infra/monitoring/beszel/install-hub.sh site   # then, after the admin exists: the public site
# Safe to run again; it keeps the data and never writes a password or token.
set -euo pipefail
if [[ $EUID -ne 0 ]]; then echo "Run with sudo." >&2; exit 1; fi
HERE=$(cd "$(dirname "$0")" && pwd)

apt-get install -y --no-install-recommends podman nftables caddy curl ca-certificates
install -d -m 0750 /var/lib/vilna-monitoring/beszel
install -m 0644 "$HERE/vilna-beszel.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now vilna-beszel.service
sleep 5
# The hub must listen on loopback only until Caddy fronts it.
if ss -ltn | grep -E ':8090\b' | grep -vq '127.0.0.1:8090'; then
  echo "WARNING: port 8090 is open on a public address. Stop it: systemctl stop vilna-beszel" >&2
  exit 1
fi

if [[ "${1:-}" = "site" ]]; then
  install -d -m 0755 /etc/caddy/sites
  install -m 0644 "$HERE/beszel.caddy" /etc/caddy/sites/beszel.caddy
  (cd / && caddy validate --config /etc/caddy/Caddyfile)
  systemctl reload caddy
  echo "Site installed: https://beszel.vilnaos.com (the DNS record 'beszel' must be live)."
else
  echo "The hub listens on 127.0.0.1:8090 only. Create the admin through a tunnel (README.md), then run again with 'site'."
fi
