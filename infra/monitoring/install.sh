#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Installs the inside watch on the IONOS VPS (Debian 12/13, the server of
# reports.vilnaos.com): Uptime Kuma and ntfy in podman, behind the Caddy that is
# already there. Run as root from a checkout: sudo bash infra/monitoring/install.sh
# Safe to run again; it keeps the data and never writes a password or token.
set -euo pipefail
if [[ $EUID -ne 0 ]]; then echo "Run with sudo." >&2; exit 1; fi
HERE=$(cd "$(dirname "$0")" && pwd)

for name in monitor ntfy; do
  ip=$(getent ahostsv4 "$name.vilnaos.com" | awk 'NR==1{print $1}' || true)
  here_ip=$(getent ahostsv4 reports.vilnaos.com | awk 'NR==1{print $1}' || true)
  if [[ -z "$ip" || "$ip" != "$here_ip" ]]; then
    echo "WARNING: $name.vilnaos.com does not resolve to the address of reports.vilnaos.com;" >&2
    echo "         Let's Encrypt cannot issue until the DNS records of the monitoring PR are live." >&2
  fi
done

apt-get install -y --no-install-recommends podman caddy curl ca-certificates
install -d -m 0750 /var/lib/vilna-monitoring/kuma /var/lib/vilna-monitoring/ntfy /etc/ntfy /etc/caddy/sites
install -m 0644 "$HERE/ntfy-server.yml" /etc/ntfy/server.yml
install -m 0644 "$HERE/vilna-kuma.service" "$HERE/vilna-ntfy.service" /etc/systemd/system/
install -m 0644 "$HERE/monitor.caddy" /etc/caddy/sites/monitor.caddy
install -m 0644 "$HERE/ntfy.caddy" /etc/caddy/sites/ntfy.caddy

systemctl daemon-reload
systemctl enable --now vilna-ntfy.service vilna-kuma.service
caddy validate --config /etc/caddy/Caddyfile
systemctl reload caddy

echo
echo "Image digests to pin in vilna-kuma.service and vilna-ntfy.service:"
podman images --digests --format '{{.Repository}} {{.Digest}}' | grep -E 'uptime-kuma|ntfy' || true
echo
echo "Next (README.md): create the ntfy user, then open https://monitor.vilnaos.com."
