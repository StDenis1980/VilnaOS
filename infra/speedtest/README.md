<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Speed test server (speed.vilnaos.com)

The server that `mcp/speedtest` measures against. LibreSpeed (LGPL-3.0, free
software, no tracking) in backend mode on the Axarnet VPS next to Vilna Chat, in
the same k3s.

1. DNS: the `speed` A record next to `matrix` (`site/dns/vilnaos.com.toml`); merge the PR first.
2. On the server: `sudo bash install.sh` (from a clone of this folder).
3. The Sandro unit already sets `VILNA_SPEEDTEST_SERVER=https://speed.vilnaos.com`;
   `/etc/vilna/speedtest.env` overrides it (another server, or a test one).
4. Gloxi offers the test only with `[tools] speedtest = true`.

Limits: 10 requests per second per address (burst 40), 8 at once, one pod with at
most 1 CPU and 256 MB. No cookies, no logs of test bodies. The server sees the IP
address of the connection, as any web server does; say so in the privacy text
before the public alpha. Stop it with `kubectl delete ns speed`.

## Hardening and updating a running server

The web root shows no file list, Apache does not name its version, plain HTTP is
redirected to HTTPS, and HTTPS answers carry HSTS (one day for now; see
`speedtest.yaml`). On the server, from this folder of an up to date clone:

```sh
export KUBECONFIG=/etc/rancher/k3s/k3s.yaml
# backup of what runs now
sudo -E kubectl -n speed get deploy,svc,ingress,middleware,configmap -o yaml > ~/speed-backup-$(date +%F-%H%M).yaml
sudo -E kubectl apply --dry-run=server -f speedtest.yaml   # syntax check, changes nothing
sudo -E kubectl apply -f speedtest.yaml
sudo -E kubectl -n speed rollout status deploy/librespeed --timeout=300s
```

Check:

```sh
curl -sI http://speed.vilnaos.com/            # 301 or 308, Location: https://...
curl -sI https://speed.vilnaos.com/           # 403, "Server: Apache", Strict-Transport-Security, no X-Powered-By
curl -s -o /dev/null -w '%{http_code}\n' https://speed.vilnaos.com/empty.php                    # 200
curl -s -o /dev/null -w '%{size_download}\n' 'https://speed.vilnaos.com/garbage.php?ckSize=4'   # 4194304
```

Roll back (the old file applies the old settings; the new objects are removed by name):

```sh
git show 8e94035:infra/speedtest/speedtest.yaml | sudo -E kubectl apply -f -
sudo -E kubectl -n speed delete ingress/librespeed-http middleware/headers middleware/https-only configmap/apache-hardening --ignore-not-found
```

## TLS suites (all hosts of the server)

`tls.yaml` limits TLS 1.2 to AEAD suites for every host Traefik serves. Apply it
only if `kubectl get tlsoption -A` shows no other option named `default`. Roll
back with `kubectl -n default delete tlsoption default`.

```sh
# refused (no cipher): CBC
openssl s_client -connect speed.vilnaos.com:443 -servername speed.vilnaos.com -tls1_2 -cipher ECDHE-RSA-AES128-SHA </dev/null
# accepted
openssl s_client -connect speed.vilnaos.com:443 -servername speed.vilnaos.com -tls1_2 -cipher ECDHE-RSA-AES128-GCM-SHA256 </dev/null
```
