#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Installs the speed test server (LibreSpeed backend) into the k3s of the
# Axarnet VPS. Run once: sudo bash install.sh   (after the DNS record
# speed.vilnaos.com -> 84.246.213.250 is live, or Let's Encrypt cannot issue).
set -euo pipefail
if [[ $EUID -ne 0 ]]; then echo "Run with sudo." >&2; exit 1; fi
export KUBECONFIG=/etc/rancher/k3s/k3s.yaml
HERE=$(cd "$(dirname "$0")" && pwd)
IP=84.246.213.250
got=$(getent ahostsv4 speed.vilnaos.com | awk 'NR==1{print $1}' || true)
if [[ "$got" != "$IP" ]]; then
  echo "WARNING: speed.vilnaos.com -> '${got:-nothing}', expected $IP." >&2
fi
kubectl apply -f "$HERE/speedtest.yaml"
kubectl -n speed rollout status deploy/librespeed --timeout=300s
echo "Image digest to pin in speedtest.yaml:"
kubectl -n speed get pod -l app=librespeed \
  -o jsonpath='{.items[0].status.containerStatuses[0].imageID}{"\n"}'
echo "Waiting for the certificate (up to 3 minutes)..."
kubectl -n speed wait --for=condition=Ready certificate/speed-tls --timeout=180s || true
echo
echo "Check:"
echo "  curl -s -o /dev/null -w '%{http_code}\n' https://speed.vilnaos.com/empty.php"
echo "  curl -s -o /dev/null -w '%{size_download}\n' 'https://speed.vilnaos.com/garbage.php?ckSize=4'"
