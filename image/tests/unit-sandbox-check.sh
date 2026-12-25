#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Runs the sandboxed services of docs/unit-sandbox.md in a THROWAWAY Vilna VM.
# It adds and removes people and moves Sandro's state: never run it on a
# computer somebody uses.
#
#   unit-sandbox-check.sh <checkout> --throwaway-vm
#
# Run as root. The units from the checkout are copied to /etc/systemd, where
# they win over the packaged ones. Every result is one line: PASS, FAIL or SKIP.
set -euo pipefail

[ "${2:-}" = --throwaway-vm ] || { echo "usage: $0 <checkout> --throwaway-vm" >&2; exit 2; }
[ "$(id -u)" = 0 ] || { echo "run as root" >&2; exit 2; }
systemd-detect-virt -q || { echo "not a virtual machine, refusing" >&2; exit 2; }
src=$1
since=$(date '+%Y-%m-%d %H:%M:%S')
bad=0
pass() { echo "PASS $*"; }
fail() { echo "FAIL $*"; bad=1; }
check() { local what=$1; shift; if "$@" >/dev/null 2>&1; then pass "$what"; else fail "$what"; fi; }

system_units="gloxi/systemd/vilna-people-sync.service
sandro/systemd/vilna-home-setup.service
sandro/systemd/sandro-migrate.service
obs/packages/vilna-flatpak-defaults/vilna-flatpak-defaults.service"
user_units="cloudfolders/data/systemd/vilna-cloud-sync@.service
obs/packages/vilna-keyring-tpm/vilna-keyring-tpm.service
windisk/data/vilna-windisk.service"
# /etc wins over the packaged units in /usr, which is read-only on Vilna.
for u in $system_units; do install -m 0644 "$src/$u" /etc/systemd/system/ || exit 2; done
# The same for the user units.
for u in $user_units; do install -m 0644 "$src/$u" /etc/systemd/user/ || exit 2; done
systemctl daemon-reload

# A person added and removed: people-sync (useradd, userdel) and home-setup.
useradd -m vilnacheck || exit 2
uid=$(id -u vilnacheck)
check "people-sync starts" systemctl restart vilna-people-sync.service
check "people-sync made gloxi-$uid" id "gloxi-$uid"
check "people-sync listed the person" grep -q vilnacheck /etc/sandro/system.toml
check "home-setup starts" systemctl restart vilna-home-setup.service
home=$(getent passwd vilnacheck | cut -d: -f6)
check "home belongs to the person" test "$(stat -c %U "$home")" = vilnacheck
check "home is labelled" sh -c 'stat -c %C "$1" | grep -q user_home_dir_t' sh "$home"
check "person removed" userdel -r vilnacheck
check "people-sync after removal" systemctl restart vilna-people-sync.service
check "people-sync removed gloxi-$uid" sh -c "! id gloxi-$uid"

# sandro-migrate with a made-up old state; the real one waits aside.
if [ -e /var/lib/herkos ] || [ -e /var/lib/sandro.check ]; then
    echo "SKIP sandro-migrate: /var/lib/herkos or /var/lib/sandro.check exists"
else
    systemctl stop sandrod.socket sandrod.service || fail "sandrod stops"
    [ -e /var/lib/sandro ] && mv /var/lib/sandro /var/lib/sandro.check
    mkdir -p /var/lib/herkos && echo '{}' >/var/lib/herkos/check.json
    check "sandro-migrate starts" systemctl restart sandro-migrate.service
    check "old state moved" test -f /var/lib/sandro/check.json
    check "state belongs to sandro" test "$(stat -c %U /var/lib/sandro/check.json)" = sandro
    rm -rf /var/lib/sandro /var/lib/herkos
    [ -e /var/lib/sandro.check ] && mv /var/lib/sandro.check /var/lib/sandro
    systemctl start sandrod.socket || fail "sandrod.socket starts again"
fi

# Flatpak defaults: forget the stamps, so it installs again (needs network).
rm -f /var/lib/vilna/flatpak-defaults*.done
check "flatpak-defaults starts" systemctl restart vilna-flatpak-defaults.service
# Type=exec: "active" while the script runs, "activating" between retries.
for _ in $(seq 360); do
    [ -e /var/lib/vilna/flatpak-defaults-all.done ] && break
    case $(systemctl is-active vilna-flatpak-defaults.service) in active|activating) sleep 5 ;; *) break ;; esac
done
check "flatpak-defaults finished" test -e /var/lib/vilna/flatpak-defaults-all.done

# User units need the person's session: log in to the desktop first.
person=$(loginctl list-users --no-legend | awk '$1 >= 1000 { print $2; exit }')
if [ -z "$person" ]; then
    echo "SKIP user units: nobody is logged in"
else
    as() { systemctl --user -M "$person@" "$@"; }
    as daemon-reload || fail "user daemon-reload"
    for u in vilna-keyring-tpm.service vilna-windisk.service; do
        check "$u starts" as restart "$u"
        check "$u did not fail" sh -c "! systemctl --user -M $person@ is-failed $u"
    done
    # Without a cloud account: the same filters around the two programs it runs.
    props=()
    while IFS= read -r line; do props+=(-p "$line"); done < <(
        grep -E '^(NoNewPrivileges|Restrict|LockPersonality|SystemCallArchitectures)' \
            "$src/cloudfolders/data/systemd/vilna-cloud-sync@.service")
    for program in "onedrive --version" "vilna-cloud-folders --help"; do
        # shellcheck disable=SC2086
        check "cloud-sync filters: $program" \
            systemd-run --user -M "$person@" --wait --pipe "${props[@]}" $program
    done
fi

echo "--- SELinux denials and killed system calls since $since"
journalctl --since "$since" --no-pager | grep -E 'avc: +denied|SECCOMP|status=31/SYS' || echo "none"
exit "$bad"
