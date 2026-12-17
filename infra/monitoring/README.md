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

## Quiet time (the gate)

Kuma has no sunset rule. The shabbat quiet time (no message from a quarter of an hour
before sunset on Friday to a quarter of an hour after sunset on Saturday, no exceptions)
is kept by a small local service, `vilna-gate` (`tools/quiet_gate.py`):

- Kuma posts every alert to it (a "Webhook" notification to `http://127.0.0.1:8099/kuma`).
  Kuma runs on the host network, listening on loopback only, so it can reach the gate.
- Outside the quiet time the alert goes on to ntfy at once. In the quiet time it is kept
  in `/var/lib/vilna-monitoring/gate-queue.jsonl`, and when the quiet time ends one
  summary goes to ntfy (what is still down, what recovered). A failed send is kept too.
- `vilna-digest.timer` sends one note every Sunday at 08:00 (Madrid): the week in numbers.
- The pulse (`pulse.sh`) also asks the gate for `/health`; if the gate is down no pulse
  goes out and Healthchecks.io writes.
- Not covered: the mail of Healthchecks.io (it exists for the day IONOS itself is down).
  Mute that mailbox on the phone by a schedule for shabbat.

Setting it up once (after `git pull && bash infra/monitoring/install.sh`):

1. Make an ntfy token for the gate and put it in `/etc/vilna-monitoring/gate.conf`
   (mode 0600, one line `NTFY_TOKEN=tk_...`; a secret, never in chat or a file of the repository):
   `sudo podman exec -it vilna-ntfy ntfy token add <name>`.
2. `sudo systemctl restart vilna-kuma vilna-gate` (Kuma restarts once to join the host network).
3. In Kuma: Settings → Notifications → set up a notification of type **Webhook**, name
   `gate`, URL `http://127.0.0.1:8099/kuma`, content type JSON, "Default enabled" and
   "Apply on all existing monitors" on. Press Test: the phone gets a note.
4. Delete the old notification `ntfy critical` (or switch it off on all monitors), so that
   nothing goes around the gate.
5. `python3 /opt/VilnaOS/tools/quiet_gate.py status` shows whether it is quiet time now and
   what waits.

## Public status page (status.vilnaos.com)

A page with a coloured light for each service, for testers and the public. It is the
status page feature of Uptime Kuma, shown on its own address. Caddy (`status.caddy`)
lets only the paths of that page through to Kuma (`/`, `/status/*`, `/api/status-page/*`,
assets, uploads, icons); everything else answers 404, so the login, the administrator API,
the socket and `/metrics` cannot be reached from `status.vilnaos.com`.

What the page shows is decided in Kuma, and nothing else is public: names and states of the
chosen monitors, no addresses, no ping or push URLs, no metrics. Do not put a monitor's
URL or hostname into its public name or description.

Setting it up once (after the DNS record `status` is live and `git pull && bash infra/monitoring/install.sh`):

1. In Kuma: Status Pages → New Status Page, name `Vilna`, slug `vilna`.
2. Groups and monitors (group names are public text): Site (Vilna), Flatpak, Chat and
   Matrix (Chat, Matrix), Speed, Reports. Leave out `Matrix SSH`, `egress` and all push
   monitors: they are for the administrator.
3. Domain Names: add `status.vilnaos.com`, so the address opens the page directly.
   Turn off "Show Powered By" if you like, keep "Show Tags" off, and set a short
   description such as "State of the Vilna services".
4. Save, then open https://status.vilnaos.com in a private window (not logged in) and check
   that the lights show and that https://status.vilnaos.com/dashboard answers 404.
5. If the page stays blank, open the browser console and send the name of the blocked path
   (not a screenshot of the Kuma admin): the list in `status.caddy` is then extended.

The page is `noindex` for now. Whether it is announced, and when, is decided before the
Chat pilot.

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
