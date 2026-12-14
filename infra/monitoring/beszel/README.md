<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Beszel: disk, memory and temperature of the servers

Beszel (MIT) shows the load of the servers of Vilna and sends alerts at thresholds: a hub on
the IONOS VPS (`beszel.vilnaos.com`, a login of its own, not indexed) and an agent on each
server (IONOS, Axarnet). The agents connect out to the hub; no port is opened for them.
Images are pinned by digest (Beszel 0.21.2). The memory limits are 200 MB for the hub and 96 MB
for each agent; IONOS has 2 GB, shared with Kuma, ntfy and `reports`.

## Setting it up once

1. The DNS record `beszel` (`site/dns/vilnaos.com.toml`) must be live (PR merged, DNS workflow green).
2. On IONOS, as root, from the checkout: `bash infra/monitoring/beszel/install-hub.sh`.
   The hub listens on 127.0.0.1 only; the script stops if the port is open to the world.
3. Make the administrator account through a tunnel, so that nobody else can register first.
   On your computer: `ssh -L 8090:127.0.0.1:8090 root@reports.vilnaos.com`, then open
   http://127.0.0.1:8090 and create the account (a password in the password manager).
4. On IONOS: `bash infra/monitoring/beszel/install-hub.sh site` (puts the site behind Caddy;
   Let's Encrypt issues the certificate). Close the tunnel and sign in at https://beszel.vilnaos.com.
5. In the hub: Add System shows a public **key**, and Settings → Tokens a **universal token**
   (a secret: never in chat, a screenshot or a file of the repository). On IONOS and then on
   Axarnet run `bash infra/monitoring/beszel/install-agent.sh` and put three lines in
   `/etc/vilna-monitoring/beszel-agent.env` (mode 0600, made empty by the script):
   ```
   KEY=<the public key of the hub>
   TOKEN=<the universal token>
   HUB_URL=https://beszel.vilnaos.com
   ```
   then `systemctl restart vilna-beszel-agent`. The server appears in the hub by itself.
6. Alerts: in the hub, Settings → Notifications, a URL of the shabbat gate (see below), and
   for each system the thresholds: disk over 80 %, memory over 90 %, offline for 10 minutes.

## Alerts go through the shabbat gate

Beszel must not write to ntfy directly: that would go around the quiet time. Its notification
URL is the gate of `tools/quiet_gate.py` (README.md, "Quiet time"):
`generic://127.0.0.1:8099/kuma?template=json&disabletls=yes` (a JSON with `title` and
`message`; the gate reads those). The hub runs on the host network, so it reaches the gate.

## Axarnet

The agent runs in podman, which the installer adds next to k3s. It uses the host network only
to read the interfaces; it opens no port. If k3s and podman disagree about the firewall,
stop the agent first (`systemctl stop vilna-beszel-agent`) and tell the monitoring thread.
