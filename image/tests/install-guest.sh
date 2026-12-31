#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The guest half of the install check (image/docs/install-gate.md). It runs as
# vilna-install-gate.service, a systemd credential of the VM that
# image/tools/install_gate.py starts, both on the live system and on the
# system it installed:
#
#   live system      -> stage "installed": the engine writes Vilna to the disk
#   installed, boot 1 -> stage "firstboot": it started with Secure Boot on
#   installed, boot 2 -> stage "rebooted": it starts again after the first
#                        boot's TPM enrollment
#
# Every result is one line on the serial port, as in the update gate:
#   VILNA-GATE <stage> PASS|FAIL|INFO <text>
# and the last one is VILNA-GATE-END PASS|FAIL.

set -euo pipefail

STATE_DIR=/var/lib/vilna-gate
SERIAL=/dev/ttyS0
ENGINE=/usr/bin/vilna-installer-engine

say() {  # say STAGE PASS|FAIL|INFO text...
    local stage=$1 kind=$2; shift 2
    echo "VILNA-GATE $stage $kind $*" >"$SERIAL"
}

finish() {  # finish PASS|FAIL text
    echo "VILNA-GATE-END $1 ${2:-}" >"$SERIAL"
    sync
    systemctl --no-block poweroff
    exit 0
}

# 1 when the firmware started this system with Secure Boot on. Read from the
# EFI variable: the live image and the installed one need not carry mokutil.
secure_boot() {
    od -An -tu1 /sys/firmware/efi/efivars/SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c 2>/dev/null |
        awk '{ last = $NF } END { print (last == 1) ? 1 : 0 }'
}

need_secure_boot() {  # need_secure_boot STAGE
    if [ "$(secure_boot)" != 1 ]; then
        say "$1" FAIL "Secure Boot is not on in this VM"
        finish FAIL "no Secure Boot"
    fi
}

install_vilna() {
    local log
    need_secure_boot installed
    mkdir -p "$STATE_DIR"
    say installed INFO "Secure Boot on in the live system, installing"
    say installed INFO "installer in the ISO: $(rpm -qf /usr/bin/vilna-installer-engine 2>&1)"
    if ! python3 "$STATE_DIR/install_plan.py" --plan "$STATE_DIR/plan.json" >"$STATE_DIR/request"; then
        say installed FAIL "no plan: see the journal line above"
        finish FAIL "plan"
    fi
    if ! "$ENGINE" --progress "$STATE_DIR/progress.json" <"$STATE_DIR/request"; then
        log=$(tail -n 30 "$STATE_DIR/engine.log" 2>/dev/null) || true
        while IFS= read -r line; do
            [ -z "$line" ] || say installed INFO "engine: ${line:0:300}"
        done <<<"$log"
        say installed FAIL "the engine stopped: $(python3 -c 'import json,sys;print(json.load(open(sys.argv[1])).get("error"))' "$STATE_DIR/progress.json" 2>/dev/null | cut -c1-300)"
        finish FAIL "engine"
    fi
    rm -f "$STATE_DIR/request"
    say installed PASS "the engine wrote Vilna to the disk"
    sync
    systemctl --no-block poweroff
}

check_boot() {  # check_boot STAGE
    local stage=$1 failed
    need_secure_boot "$stage"
    failed=$(systemctl --failed --no-legend --plain | awk '{print $1}' | grep -v '^vilna-install-gate' | tr '\n' ' ') || true
    [ -z "$failed" ] || say "$stage" INFO "failed units: $failed"
    say "$stage" INFO "SELinux $(getenforce 2>/dev/null), kernel $(uname -r)"
    say "$stage" PASS "the installed system started with Secure Boot on"
}

# The live system carries the image it writes; the installed one does not.
if [ -x "$ENGINE" ] && compgen -G '/usr/lib/tik/img/tik-osimage-Vilna*.raw' >/dev/null; then
    install_vilna
elif [ ! -e "$STATE_DIR/booted" ]; then
    mkdir -p "$STATE_DIR"
    check_boot firstboot
    touch "$STATE_DIR/booted"
    sync
    systemctl --no-block reboot
else
    check_boot rebooted
    finish PASS "installed and started twice"
fi
