#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Web search for Gloxi testers on the IONOS VPS, next to reports and monitoring
# (Caddy and podman). Run as root from a checkout:
#   bash infra/searxng/vps/install.sh               # install or update
#   bash infra/searxng/vps/install.sh add tester-1  # new tester, prints the password once
#   bash infra/searxng/vps/install.sh remove tester-1
# Safe to run again; it keeps the secret and the testers.
set -euo pipefail
if [[ $EUID -ne 0 ]]; then echo "Run with sudo." >&2; exit 1; fi
HERE=$(cd "$(dirname "$0")" && pwd)
# One line per tester: header Authorization "Basic ..." # name
USERS=/etc/caddy/searxng-testers

site() {
	# Without a tester the matcher would be empty and match everyone: no site then.
	if grep -q '^header Authorization "Basic ' "$USERS" 2>/dev/null; then
		install -m 0644 "$HERE/searxng-testers.caddy" /etc/caddy/sites/searxng.caddy
	else
		rm -f /etc/caddy/sites/searxng.caddy
	fi
	(cd / && caddy validate --config /etc/caddy/Caddyfile)
	systemctl reload caddy
}

name=${2:-}
if [[ ${1:-} == add || ${1:-} == remove ]]; then
	[[ $name =~ ^[a-z0-9-]{1,32}$ ]] || { echo "Name: a-z, digits, '-' (no surname, no e-mail)." >&2; exit 1; }
	touch "$USERS"
	sed -i "/ # $name\$/d" "$USERS"
	if [[ $1 == add ]]; then
		password=$(openssl rand -base64 24)
		login=$(printf '%s:%s' "$name" "$password" | base64 -w0)
		printf 'header Authorization "Basic %s" # %s\n' "$login" "$name" >>"$USERS"
	fi
	chown root:caddy "$USERS"
	chmod 0640 "$USERS"
	site
	if [[ $1 == add ]]; then
		echo "For the tester, shown only now:  $name:$password"
	fi
	exit 0
fi

if [[ ! -f /etc/caddy/Caddyfile ]] || ! grep -q 'import .*sites/\*.caddy' /etc/caddy/Caddyfile; then
	echo "Install reports first (reports/deploy/install.sh): its Caddyfile imports the sites." >&2
	exit 1
fi
apt-get install -y --no-install-recommends podman nftables caddy openssl
install -d -m 0755 /etc/caddy/sites
install -d -m 0750 /etc/vilna-searxng /etc/vilna-searxng/config
install -m 0644 "$HERE/../core-config/limiter.toml" /etc/vilna-searxng/config/
# One client (Caddy) asks for everyone: SearXNG's limiter and its valkey stay off.
sed -e 's#^\( *url:\) valkey://valkey:6379/0#\1 false#' -e 's/^\( *limiter:\) true/\1 false/' \
	"$HERE/../core-config/settings.yml" >/etc/vilna-searxng/config/settings.yml
if [[ ! -s /etc/vilna-searxng/env ]]; then
	(umask 077; echo "SEARXNG_SECRET=$(openssl rand -hex 32)" >/etc/vilna-searxng/env)
fi
# The global log filter of the reports Caddyfile must drop the query: Caddy writes the
# request into its error log when SearXNG is down.
if ! grep -q 'delete q$' /etc/caddy/Caddyfile; then
	cp /etc/caddy/Caddyfile /etc/caddy/Caddyfile.before-search
	install -m 0644 "$HERE/../../../reports/deploy/Caddyfile" /etc/caddy/Caddyfile
fi
install -m 0644 "$HERE/vilna-searxng-testers.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable vilna-searxng-testers.service
systemctl restart vilna-searxng-testers.service
if [[ -f /etc/caddy/searxng-users ]]; then
	rm /etc/caddy/searxng-users
	echo "The first password list is gone: add every tester again (install.sh add NAME)."
fi
site
echo "SearXNG listens on 127.0.0.1:8095. Add testers with: install.sh add tester-1"
