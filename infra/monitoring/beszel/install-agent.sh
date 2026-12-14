#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Beszel agent on a server of Vilna (IONOS and Axarnet). Run as root from a checkout:
#   sudo bash infra/monitoring/beszel/install-agent.sh
# It makes an empty /etc/vilna-monitoring/beszel-agent.env (mode 0600) that the administrator
# fills with the three lines the hub shows (README.md); the unit stays off until then.
set -euo pipefail
if [[ $EUID -ne 0 ]]; then echo "Run with sudo." >&2; exit 1; fi
HERE=$(cd "$(dirname "$0")" && pwd)

apt-get install -y --no-install-recommends podman nftables ca-certificates
install -d -m 0700 /etc/vilna-monitoring
install -d -m 0750 /var/lib/vilna-monitoring/beszel-agent
[[ -e /etc/vilna-monitoring/beszel-agent.env ]] || install -m 0600 /dev/null /etc/vilna-monitoring/beszel-agent.env
install -m 0644 "$HERE/vilna-beszel-agent.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now vilna-beszel-agent.service || true
echo "Next (README.md): put KEY=, TOKEN= and HUB_URL= in /etc/vilna-monitoring/beszel-agent.env, then: systemctl restart vilna-beszel-agent"
