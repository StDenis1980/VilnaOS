#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The guest half of the update gate (image/docs/update-gate.md). It runs
# inside the VM that image/tools/update_gate.py starts, as vilna-gate.service
# (a systemd credential of that VM), and it goes on after every reboot,
# one stage per boot, state in /var/lib/vilna-gate (/var is shared by all
# snapshots, so a rollback does not lose it).
#
#   first boot  -> stage "initial": record snapshot and packages
#   dup         -> stage "update":  transactional-update dup, reboot
#   new snapshot-> stage "updated": booted, no failed units, packages changed;
#                  roll back to the first snapshot, reboot
#   old snapshot-> stage "rolledback": same packages as before the update
#   optional    -> stage "autorollback": a snapshot whose health check always
#                  fails must hand back the old one by itself
#
# Every result is one line on the serial port:
#   VILNA-GATE <stage> PASS|FAIL|INFO <text>
# and the last one is VILNA-GATE-END PASS|FAIL. Nothing leaves the VM except
# those lines; the host reads them from its own serial log.

# Every check below runs inside if/||, so -e only catches a slip in the glue.
set -euo pipefail

STATE_DIR=/var/lib/vilna-gate
CONF=$STATE_DIR/gate.conf         # GATE_REPO=, GATE_AUTO=1, GATE_ALLOW_EMPTY=1
SERIAL=/dev/ttyS0
FAIL_ALLOW=${GATE_FAILED_ALLOW:-}  # extra unit names allowed to be failed

say() {  # say STAGE PASS|FAIL|INFO text...
    local stage=$1 kind=$2; shift 2
    echo "VILNA-GATE $stage $kind $*" | tee -a "$STATE_DIR/log" >"$SERIAL" 2>/dev/null ||
        echo "VILNA-GATE $stage $kind $*" >>"$STATE_DIR/log"
}

finish() {  # finish PASS|FAIL text
    echo "$1" >"$STATE_DIR/done"
    echo "VILNA-GATE-END $1 ${2:-}" >"$SERIAL" 2>/dev/null
    sync
    systemctl --no-block poweroff
    exit 0
}

# Why a command failed: the end of its output is often only the clean-up, so
# send the lines that name the problem, or a longer tail if none does.
say_why() {  # say_why STAGE LOGFILE
    local stage=$1 log=$2 lines line
    lines=$(grep -aiE 'problem|nothing provides|cannot be provided|conflicts with|solution [0-9]|error|fail|fatal' "$log" | head -n 30) || true
    [ -n "$lines" ] || lines=$(tail -n 30 "$log") || true
    while IFS= read -r line; do
        [ -z "$line" ] || say "$stage" INFO "output: ${line:0:300}"
    done <<<"$lines"
}

# The number of the snapshot that is the root now.
snapshot_now() {
    local src
    src=$(findmnt -no OPTIONS / | tr ',' '\n' | sed -n 's|^subvol=.*/\([0-9]\+\)/snapshot$|\1|p')
    echo "${src:-unknown}"
}

packages() { rpm -qa --qf '%{NAME} %{VERSION}-%{RELEASE}\n' | sort; }

failed_units() {
    local u
    systemctl --failed --no-legend --plain | awk '{print $1}' | while read -r u; do
        case " vilna-gate.service $FAIL_ALLOW " in *" $u "*) ;; *) echo "$u" ;; esac
    done
}

settle() {  # wait until boot jobs are over, so --failed is meaningful
    local i
    for i in $(seq 1 60); do
        [ "$(systemctl list-jobs --no-legend | grep -vc vilna-gate)" -eq 0 ] && break
        sleep 5
    done
}

# The domain a person's programs run in.
SESSION_CONTEXT=unconfined_u:unconfined_r:unconfined_t:s0-s0:c0.c1023

# Sandro's session agent must start under the image's policy (#818). The gate
# has no graphical session, and a user unit that restarts for ever never shows
# as failed, so start it the way a session does: from a shell in the person's
# domain, where the policy's own transition for the file applies. --help loads
# python and the agent's modules and connects to nothing. runcon from the gate,
# not systemd-run (the image refuses the transient unit: "Bad message"). The
# policy may not let the gate's service domain enter the session's (CI
# 24.12.2026); then the nearest domain that can be entered is used and named in
# the log, because that run says less about a real session.
agent_starts() {  # agent_starts STAGE
    local stage=$1 out context=""
    [ -e /usr/bin/sandro-agent ] || return 0
    local candidate
    for candidate in "$SESSION_CONTEXT" system_u:system_r:unconfined_t:s0; do
        if runcon "$candidate" /bin/sh -c true 2>/dev/null; then context=$candidate; break; fi
    done
    if [ -n "$context" ]; then
        say "$stage" INFO "sandro-agent started from $context"
        out=$(runcon "$context" /bin/sh -c '/usr/bin/sandro-agent --help' 2>&1) || {
            say "$stage" FAIL "sandro-agent does not start: $(printf '%s' "$out" | tail -n 3 | tr '\n' '|' | cut -c1-300) $(ls -Z /usr/bin/sandro-agent 2>/dev/null)"
            return 1
        }
    else
        say "$stage" INFO "cannot enter a session domain, sandro-agent started from $(id -Z 2>/dev/null)"
        out=$(/usr/bin/sandro-agent --help 2>&1) || {
            say "$stage" FAIL "sandro-agent does not start: $(printf '%s' "$out" | tail -n 3 | tr '\n' '|' | cut -c1-300)"
            return 1
        }
    fi
}

check_clean() {  # check_clean STAGE: no failed units, SELinux enforcing, the agent starts
    local stage=$1 bad
    bad=$(failed_units | tr '\n' ' ')
    if [ -n "$bad" ]; then say "$stage" FAIL "failed units: $bad"; return 1; fi
    if [ "$(getenforce 2>/dev/null)" != Enforcing ]; then
        say "$stage" FAIL "SELinux is $(getenforce 2>/dev/null)"; return 1
    fi
    agent_starts "$stage" || return 1
    say "$stage" INFO "snapshot $(snapshot_now), no failed units, SELinux Enforcing"
}

# Did the update take the packages of the test channel? zypper marks a package
# of that repository "installed", "not-installed" or "other-version". A dup
# that could not read the repository only warns, so this has to look.
check_channel() {
    local stage=$1 list other taken
    list=$(zypper --non-interactive --no-refresh --xmlout search --details --repo vilna-gate-test 2>&1) || {
        say "$stage" FAIL "cannot list the test channel: $(echo "$list" | tail -n 3 | tr '\n' '|' | cut -c1-300)"
        finish FAIL "test channel"
    }
    taken=$(echo "$list" | grep -c 'status="installed"') || true
    other=$(echo "$list" | grep 'status="other-version"' | sed -n 's/.* name="\([^"]*\)".*/\1/p' | tr '\n' ' ') || true
    if [ "$taken" -eq 0 ] || [ -n "$other" ]; then
        say "$stage" FAIL "the update did not take the test channel: $taken packages from it, not taken: ${other:-none}"
        finish FAIL "test channel not taken"
    fi
    say "$stage" INFO "$taken packages come from the test channel"
}

main() {
    mkdir -p "$STATE_DIR"
    [ -e "$STATE_DIR/done" ] && exit 0
    # shellcheck disable=SC1090
    [ -r "$CONF" ] && . "$CONF"
    local stage now base
    stage=$(cat "$STATE_DIR/stage" 2>/dev/null || echo initial)
    now=$(snapshot_now)
    base=$(cat "$STATE_DIR/base" 2>/dev/null || echo "")
    settle

    case $stage in
    initial)
        echo "$now" >"$STATE_DIR/base"
        packages >"$STATE_DIR/pkgs-before"
        check_clean initial || finish FAIL "the image is not clean before the update"
        say initial PASS "snapshot $now, $(wc -l <"$STATE_DIR/pkgs-before") packages"
        echo update >"$STATE_DIR/stage"
        exec "$0"
        ;;
    update)
        if [ -n "${GATE_REPO:-}" ]; then
            # The test channel is a repository of the VM only, never of an image.
            cat >/etc/zypp/repos.d/vilna-gate-test.repo <<REPO
[vilna-gate-test]
name=Vilna test channel (gate)
baseurl=$GATE_REPO
enabled=1
autorefresh=1
gpgcheck=0
priority=90
REPO
            # Only the test channel may offer Vilna packages: the update is
            # then what people get once these packages are the stable ones.
            if ! sed -i 's/^enabled=.*/enabled=0/' /etc/zypp/repos.d/vilna.repo; then
                say update FAIL "cannot switch the stable Vilna repository off"; finish FAIL "stable repository"
            fi
        fi
        local log=$STATE_DIR/dup.log
        if ! transactional-update --non-interactive dup >"$log" 2>&1; then
            # The failure of 11.12 (a broken %pre) ends up exactly here.
            say_why update "$log"
            say update FAIL "transactional-update dup failed: $(tail -n 8 "$log" | tr '\n' '|' | cut -c1-600)"
            finish FAIL "dup failed"
        fi
        local latest
        latest=$(snapper --no-dbus -c root list --columns number | awk '/^[0-9]+/ {n=$1} END {print n}')
        if [ -z "$latest" ] || [ "$latest" = "$base" ]; then
            say update FAIL "dup said OK but made no new snapshot"; finish FAIL "no snapshot"
        fi
        say update PASS "dup made snapshot $latest from snapshot $base"
        echo updated >"$STATE_DIR/stage"
        sync; systemctl --no-block reboot
        ;;
    updated)
        if [ "$now" = "$base" ]; then
            say updated FAIL "the machine came back on the old snapshot $now by itself"
            finish FAIL "unexpected rollback"
        fi
        check_clean updated || finish FAIL "the updated snapshot is not clean"
        packages >"$STATE_DIR/pkgs-after"
        if diff -q "$STATE_DIR/pkgs-before" "$STATE_DIR/pkgs-after" >/dev/null; then
            if [ "${GATE_ALLOW_EMPTY:-0}" = 1 ]; then
                say updated INFO "the update changed no package (allowed)"
            else
                say updated FAIL "the update changed no package: the gate tested nothing"
                finish FAIL "empty update"
            fi
        fi
        if [ -n "${GATE_REPO:-}" ]; then check_channel updated; fi
        if ! systemctl is-active --quiet health-checker.service &&
           [ "$(systemctl show -p Result --value health-checker.service)" != success ]; then
            say updated FAIL "health-checker did not finish OK"; finish FAIL "health-checker"
        fi
        say updated PASS "snapshot $now runs, $(diff "$STATE_DIR/pkgs-before" "$STATE_DIR/pkgs-after" | grep -c '^>') packages changed"
        if ! transactional-update --non-interactive rollback "$base" >"$STATE_DIR/rollback.log" 2>&1; then
            say updated FAIL "rollback to $base failed: $(tail -n 5 "$STATE_DIR/rollback.log" | tr '\n' '|' | cut -c1-400)"
            finish FAIL "rollback"
        fi
        echo rolledback >"$STATE_DIR/stage"
        sync; systemctl --no-block reboot
        ;;
    rolledback)
        if [ "$now" != "$base" ]; then
            say rolledback FAIL "snapshot $now runs, expected $base"; finish FAIL "wrong snapshot"
        fi
        check_clean rolledback || finish FAIL "the rolled-back system is not clean"
        packages >"$STATE_DIR/pkgs-rolled"
        if ! diff -q "$STATE_DIR/pkgs-before" "$STATE_DIR/pkgs-rolled" >/dev/null; then
            say rolledback FAIL "packages differ from before the update: $(diff "$STATE_DIR/pkgs-before" "$STATE_DIR/pkgs-rolled" | head -n 5 | tr '\n' '|')"
            finish FAIL "rollback is not exact"
        fi
        say rolledback PASS "snapshot $now, packages as before the update"
        if [ "${GATE_AUTO:-0}" != 1 ]; then finish PASS "update and rollback"; fi
        # Scenario S6: a snapshot that always fails its health check.
        if ! /var/lib/vilna-gate/update-rollback.sh break-next >"$STATE_DIR/break.log" 2>&1; then
            say autorollback FAIL "could not make the broken snapshot: $(tail -n 3 "$STATE_DIR/break.log" | tr '\n' '|')"
            finish FAIL "break-next"
        fi
        echo autorollback >"$STATE_DIR/stage"
        sync; systemctl --no-block reboot
        ;;
    autorollback)
        if [ "$now" != "$base" ]; then
            # The broken snapshot is up: health-checker must fail it and go back.
            say autorollback INFO "broken snapshot $now is running, waiting for health-checker"
            exit 0
        fi
        check_clean autorollback || finish FAIL "not clean after the automatic rollback"
        if [ ! -s /var/lib/misc/vilna-auto-rollback ]; then
            say autorollback FAIL "back on $now, but the rollback left no note for the person"
            finish FAIL "no notice"
        fi
        say autorollback PASS "health-checker returned snapshot $now by itself, the notice is written"
        finish PASS "update, rollback and automatic rollback"
        ;;
    *) say "$stage" FAIL "unknown stage"; finish FAIL "state file" ;;
    esac
}

main "$@"
