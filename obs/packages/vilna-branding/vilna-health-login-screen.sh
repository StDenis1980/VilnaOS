#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# health-checker plugin: can the person log in after the update?
#
# health-checker runs every plugin in /usr/libexec/health-checker with
# "check"; a failure of any of them ends in a rollback. The openSUSE plugins
# already cover the file systems, /etc, /tmp, logind and the RPM database.
# This one adds the message bus and the login screen.
#
# It asks systemd only, as the openSUSE plugins do, and fails only on an
# answer. SELinux runs plugins in health_checker_plugin_t, permissive for
# now; talking to the bus itself is denied there (VM test of PR #933), and a
# question that cannot be asked must not roll an update back.
#
# Only local things are required here. The network, Gloxi, the cloud,
# Flatpak, sound and Bluetooth never fail this check: a person offline, or a
# server that is down, must not undo a good update. Failed units are written
# to the journal as a warning and nothing more.
#
# The check is required only while the boot entry is still being tried (a
# new snapshot). On one that has already booted well there is nothing newer
# to take back, and a failure would mean a reboot and then an emergency
# shell, so it only warns there.

# A command that fails by surprise must not by itself undo an update.
set -euo pipefail

# Seconds: how long the login screen may take to start, and how long it has
# to stay up after that. Generous, for slow disks.
WAIT=${VILNA_HEALTH_WAIT:-180}
SETTLE=${VILNA_HEALTH_SETTLE:-20}
STEP=${VILNA_HEALTH_STEP:-2}

warn() { logger -p user.warning -t vilna-health "$*" || true; }

# systemd starts systemd-bless-boot.service only for an entry that still has a
# boot counter, and it waits for this check. Running systemd-bless-boot to ask
# is denied in the plugins' SELinux domain, so ask for that job.
trying_new_entry() {
    local job
    job=$(systemctl show -p Job --value systemd-bless-boot.service 2>/dev/null) || job=""
    [ -n "$job" ]
}

# Someone who boots to text mode, by setting or for one boot, has no login
# screen to check. Ask systemd whether this boot is on its way to (or already
# in) graphical.target: the kernel command line cannot be read in the
# plugins' SELinux domain.
graphical_boot() {
    local job state
    job=$(systemctl show -p Job --value graphical.target 2>/dev/null) || job=""
    state=$(systemctl show -p ActiveState --value graphical.target 2>/dev/null) || state=""
    [ -n "$job" ] || [ "$state" = active ]
}

dm() { systemctl show -p "$1" --value display-manager.service 2>/dev/null; }

login_screen_up() {
    local waited=0 state restarts
    while :; do
        state=$(dm ActiveState)
        if [ -z "$state" ]; then
            warn "cannot ask systemd about the login screen; not checked"
            return 0
        fi
        [ "$state" = active ] && break
        [ "$state" = failed ] && return 1
        [ "$waited" -ge "$WAIT" ] && return 1
        sleep "$STEP"
        waited=$((waited + STEP))
    done
    # A display manager that starts and crashes is "active" for a moment.
    restarts=$(dm NRestarts)
    sleep "$SETTLE"
    state=$(dm ActiveState)
    [ -z "$state" ] || { [ "$state" = active ] && [ "$(dm NRestarts)" = "$restarts" ]; }
}

check() {
    local problem="" failed
    failed=$(systemctl list-units --state=failed --plain --no-legend --no-pager 2>/dev/null |
        awk '{print $1}' | tr '\n' ' ') || failed=""
    [ -z "${failed// /}" ] || warn "failed units (not a reason to roll back by themselves): $failed"

    if [ "$(systemctl show -p ActiveState --value dbus.service 2>/dev/null)" = failed ]; then
        problem="the system message bus has failed"
    elif graphical_boot && ! login_screen_up; then
        problem="the login screen did not start or did not stay up"
    fi
    [ -n "$problem" ] || return 0

    if trying_new_entry; then
        logger -p user.err -t vilna-health "$problem" || true
        return 1
    fi
    warn "$problem; this state has booted well before, so no rollback"
    return 0
}

case ${1:-} in
check) check ;;
# Nothing to stop: the person needs what is left of the system to repair it.
stop) ;;
*)
    echo "Usage: $0 {check|stop}" >&2
    exit 1
    ;;
esac
