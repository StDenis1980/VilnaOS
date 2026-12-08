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
