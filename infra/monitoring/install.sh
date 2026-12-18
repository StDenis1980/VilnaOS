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

# nftables: netavark (the network of podman) needs the nft program.
apt-get install -y --no-install-recommends podman nftables caddy curl ca-certificates python3 bind9-dnsutils
install -d -m 0750 /var/lib/vilna-monitoring/kuma /var/lib/vilna-monitoring/ntfy
install -d -m 0755 /etc/ntfy
# Caddy runs as its own user and must read this folder; `install -d -m` would
# also change the mode of a folder that exists, so it is 0755 here, not 0750.
install -d -m 0755 /etc/caddy/sites
install -m 0644 "$HERE/ntfy-server.yml" /etc/ntfy/server.yml
install -m 0644 "$HERE/vilna-kuma.service" "$HERE/vilna-ntfy.service" "$HERE/vilna-pulse.service" "$HERE/vilna-pulse.timer" "$HERE/vilna-egress.service" "$HERE/vilna-egress.timer" "$HERE/vilna-gate.service" "$HERE/vilna-digest.service" "$HERE/vilna-digest.timer" /etc/systemd/system/
# The configs hold secrets (a ping address, a push URL of Kuma): the folder is 0700, the
# files are created empty with mode 0600 and filled by hand (README.md).
install -d -m 0700 /etc/vilna-monitoring
[[ -e /etc/vilna-monitoring/pulse.conf ]] || install -m 0600 /dev/null /etc/vilna-monitoring/pulse.conf
[[ -e /etc/vilna-monitoring/egress.conf ]] || install -m 0600 /dev/null /etc/vilna-monitoring/egress.conf
[[ -e /etc/vilna-monitoring/gate.conf ]] || install -m 0600 /dev/null /etc/vilna-monitoring/gate.conf
install -m 0644 "$HERE/monitor.caddy" /etc/caddy/sites/monitor.caddy
install -m 0644 "$HERE/ntfy.caddy" /etc/caddy/sites/ntfy.caddy
install -m 0644 "$HERE/status.caddy" /etc/caddy/sites/status.caddy

systemctl daemon-reload
systemctl enable --now vilna-ntfy.service vilna-kuma.service vilna-pulse.timer vilna-egress.timer vilna-gate.service vilna-digest.timer
# Caddy's imports are read from its own folder; check as the user caddy would.
(cd / && caddy validate --config /etc/caddy/Caddyfile)
systemctl reload caddy

echo "Waiting for the services (the first start pulls the images)..."
for i in $(seq 1 60); do
  if curl -fsS http://127.0.0.1:8088/v1/health >/dev/null 2>&1 && curl -fsSI http://127.0.0.1:3001 >/dev/null 2>&1; then ok=1; break; fi
  sleep 5
done
[[ "${ok:-0}" = 1 ]] || echo "WARNING: ntfy or Kuma did not answer in 5 minutes: journalctl -u vilna-ntfy -u vilna-kuma" >&2
echo
echo "Image digests (the units pin them as image@sha256:...):"
podman images --digests --format '{{.Repository}} {{.Digest}}' | grep -E 'uptime-kuma|ntfy' || true
echo
echo "Next (README.md): create the ntfy user, then open https://monitor.vilnaos.com."
