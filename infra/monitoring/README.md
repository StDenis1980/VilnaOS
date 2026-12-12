<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Inside watch (Uptime Kuma and ntfy)

Stage 1 of the monitoring plan. The outside checks are `tools/watch.py` and
`.github/workflows/watch.yml`; this is the part that runs on our own server and
sends push messages to the phone of the administrator. It lives on the IONOS VPS
(the server of reports.vilnaos.com) and watches the Axarnet VPS and everything else;
a silence of its heartbeat is noticed by an outside service (step 5).

Nothing here holds a password or token. They are made by hand on the server.

## Install (administrator, over SSH)

1. The DNS records `monitor` and `ntfy` (site/dns/vilnaos.com.toml) must be live.
2. `sudo bash infra/monitoring/install.sh` from a checkout of VilnaOS.
3. Create the ntfy user (asks for a password, nothing is written to a file):
   `sudo podman exec -it vilna-ntfy ntfy user add --role=admin <name>`
   then a token for Kuma: `sudo podman exec -it vilna-ntfy ntfy token add <name>`.
   Install the ntfy app on the phone, add the server `https://ntfy.vilnaos.com`, log in,
   subscribe to `vilna-critical` and `vilna-info`.
4. Open https://monitor.vilnaos.com, create the admin account, add a notification
   "ntfy" (server, topic `vilna-critical`, the token), and the monitors of the plan
   (infra/monitoring in the project folder, section 2).
5. Outside heartbeat: in a Healthchecks.io project make a check `ionos-kuma` with a
   10 minute period and 10 minute grace and a mail integration. Put its ping address
   (a secret, never in chat or a file of the repository) into
   `/etc/vilna-monitoring/pulse.conf` as `PING_URL=https://...` (mode 0600, made empty by
   install.sh), then `systemctl start vilna-pulse.service`. `vilna-pulse.timer` pings every
   5 minutes, and only while Kuma and ntfy answer here. The restic timer of the Axarnet
   VPS and the iapc backup task ping their own checks the same way (stage 2).
6. The images are pinned by digest in the units; to update, pull the new tag, check it,
   and change the digest in a PR.

## Quiet time

Kuma has no sunset rule, so the shabbat quiet time (no message from a quarter of an
hour before sunset on Friday to a quarter of an hour after sunset on Saturday, no
exceptions) is kept by ntfy: during that time the phone app is muted by the schedule
the administrator sets in it, and the summary after sunset comes from
`tools/watch.py report`. Stage 3 of the plan adds a script that holds the Kuma
notification itself and sends one summary.

## Memory

The VPS has 2 GB: Kuma is limited to 450 MB and ntfy to 128 MB. If `reports` or the
spare site start to starve, move Kuma to a third small VPS (plan, stage 4).

## Egress watch (which countries the server talks to)

`tools/egress_watch.py`, run every ten minutes by `vilna-egress.timer`, lists the public
addresses this server and its containers connect to, finds their countries (a DNS
question to Team Cymru about the address, nothing else leaves) and reports to a Kuma
push monitor: `down` when an address lies in a denied country (default RU BY CN HK MO IN
KP IR SY). To switch it on:

1. In Kuma add a monitor of type **Push**, name `egress`, heartbeat interval 900 s,
   retries 1. Copy its push URL (it looks like `https://monitor.vilnaos.com/api/push/<token>`).
2. On the server: `sudoedit /etc/vilna-monitoring/egress.conf` and write
   `PUSH_URL=<the URL without the part after ?>` (the file is 0600, never commit it).
   Optional lines: `DENY="RU BY CN ..."`, `IGNORE="<known fine addresses>"`.
3. `systemctl start vilna-egress.service`, then `python3 /opt/VilnaOS/tools/egress_watch.py report`
   to read the list of addresses and countries.
