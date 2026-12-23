#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Sandro: a live check on a real Vilna (KLX) or a SUSE Factory VM. Read-only:
# it changes nothing and needs no password. Run it as the person, in the
# graphical session, then paste the output in the issue. See
# sandro/docs/live-checks.md for what each line must say.
set -eu
ok() { printf 'ok    %s\n' "$*"; }
bad() { printf 'FAIL  %s\n' "$*"; fails=$((fails + 1)); }
note() { printf 'info  %s\n' "$*"; }
fails=0

echo "== system"
. /etc/os-release 2>/dev/null && note "$PRETTY_NAME"
note "polkit: $(rpm -q polkit 2>/dev/null || pkaction --version 2>&1)"
note "selinux: $(getenforce 2>/dev/null || echo 'no getenforce')"

echo "== session agent (sandro-agent)"
show=$(systemctl --user show sandro-agent.service -p FragmentPath -p DropInPaths -p MainPID -p ActiveState 2>&1 || true)
echo "$show" | sed 's/^/      /'
case "$show" in *"ActiveState=active"*) ok "sandro-agent.service is active" ;; *) bad "sandro-agent.service is not active" ;; esac
case "$show" in *"FragmentPath=/usr/lib/systemd/user/sandro-agent.service"*) ok "the packaged unit is the one in use" ;; *) bad "FragmentPath is not the packaged unit" ;; esac
if echo "$show" | grep -q '^DropInPaths=$'; then ok "no drop-ins"; else note "drop-ins present (check they are yours)"; fi
pid=$(echo "$show" | sed -n 's/^MainPID=//p')
if [ -n "${pid:-}" ] && [ "$pid" != 0 ]; then
	cmd=$(tr "\0" " " </proc/"$pid"/cmdline || true)
	note "cmdline: $cmd"
	case "$cmd" in *"/usr/bin/sandro-agent "*) ok "command line is the packaged sandro-agent" ;; *) bad "command line is not /usr/bin/sandro-agent" ;; esac
	case "$cmd" in *" -I /usr/bin/sandro-agent "*) ok "the agent runs isolated (python -I)" ;; *) bad "the agent does not run with python -I (shebang of /usr/bin/sandro-agent)" ;; esac
	label=$(cat /proc/"$pid"/attr/current 2>/dev/null | tr -d "\0" || true)
	note "SELinux label of the agent: ${label:-none}"
	case "$label" in *:sandro_agent_t:*) bad "the agent is in sandro_agent_t, which cannot run it: update sandro-selinux (#818)" ;; esac
	restarts=$(systemctl --user show -p NRestarts --value sandro-agent.service 2>/dev/null || true)
	if [ "${restarts:-0}" -le 2 ]; then ok "the agent does not restart over and over (NRestarts ${restarts:-0})"; else bad "the agent restarts over and over (NRestarts $restarts; journalctl --user -u sandro-agent)"; fi
fi
python3 - <<'PY' && ok "sandrod answers on its socket" || bad "sandrod does not answer (journalctl -u sandrod)"
import json, socket, os
s = socket.socket(socket.AF_UNIX); s.settimeout(5)
s.connect("/run/sandro/sandro.sock")
f = s.makefile("rw")
def call(i, m, p):
    f.write(json.dumps({"jsonrpc": "2.0", "id": i, "method": m, "params": p}) + "\n"); f.flush()
    return json.loads(f.readline())
r = call(1, "sandro.hello", {"protocol": "0.1"})
raise SystemExit(0 if "result" in r else 1)
PY

echo "== socket of the agent bridge (/run/sandro-agents)"
ls -ldZ /run/sandro-agents /run/sandro-agents/agents.sock 2>&1 | sed 's/^/      /'
if [ -S /run/sandro-agents/agents.sock ]; then
	python3 - <<'PY' && ok "the socket accepts a connection from this session" || bad "connect to agents.sock failed (SELinux? check: sudo ausearch -m avc -ts recent)"
import socket
s = socket.socket(socket.AF_UNIX); s.settimeout(5)
s.connect("/run/sandro-agents/agents.sock")
PY
else
	note "agents.sock does not exist (agents are off or sandrod is not running)"
fi
if command -v ausearch >/dev/null 2>&1 && [ "$(id -u)" = 0 ]; then
	ausearch -m avc -ts recent 2>&1 | grep -i sandro | sed 's/^/      /'
fi

echo "== polkit"
for a in org.vilna.sandro.apps.change org.vilna.sandro.system.rollback org.vilna.sandro.network.weaken; do
	pkaction --action-id "$a" >/dev/null 2>&1 && ok "polkit knows $a" || bad "polkit does not know $a"
done
for r in 40-sandro-gloxi 50-sandro-actions 50-sandro; do
	[ -f /usr/share/polkit-1/rules.d/$r.rules ] && ok "$r.rules is installed" || bad "$r.rules is missing"
done
note "rule errors: journalctl -b -u polkit | grep -i -E 'error|syntax'"
journalctl -b -u polkit --no-pager 2>/dev/null | grep -i -E 'error|syntax|sandro' | tail -5 | sed 's/^/      /'

echo
[ "$fails" = 0 ] && echo "all checks passed" || echo "$fails check(s) failed"
exit "$fails"
