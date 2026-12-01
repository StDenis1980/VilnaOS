#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Read-only look at a Windows disk next to Vilna (docs/adr/0035-windows-disk.md):
#
#   windisk-laptop-check.sh /run/media/<user>/<Windows disk>
#
# Shows whether the ntfs3 module is there and blacklisted, which driver and
# options the disk is mounted with, the reparse tag and attributes of the
# OneDrive and Dropbox folders, and the vilna-windisk report. It mounts
# nothing and writes nothing to the Windows disk. The report stays on this
# machine (./windisk-laptop-report.txt).

set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/../.." && pwd)
REPORT=${WINDISK_REPORT:-$PWD/windisk-laptop-report.txt}

die() { echo "windisk-laptop-check: $*" >&2; exit 1; }
log() { echo "$*" | tee -a "$REPORT"; }

windisk() {
    if command -v vilna-windisk >/dev/null; then
        vilna-windisk "$@"
    else
        PYTHONPATH="$REPO/src" python3 -m vilna_windisk "$@"
    fi
}

laptop() {
    local disk=${1:-}
    [ -n "$disk" ] && [ -d "$disk" ] || die "usage: $0 /run/media/<user>/<Windows disk>"
    : >"$REPORT"
    log "laptop, read-only, $(date -Is), kernel $(uname -r)"
    log "ntfs3 module: $(modinfo -F filename ntfs3 2>&1)"
    log "ntfs3 blacklist files: $(ls /usr/lib/modprobe.d/60-blacklist_fs-ntfs3.conf /etc/modprobe.d/60-blacklist_fs-ntfs3.conf 2>&1 | tr '\n' ' ')"
    log "mount: $(findmnt -no SOURCE,FSTYPE,OPTIONS "$disk")"
    local src; src=$(findmnt -no SOURCE "$disk" || true)
    udevadm info -q property -n "$src" | grep -E '^(ID_FS_TYPE|ID_BUS|UDISKS_)' | tee -a "$REPORT" || true
    for home in "$disk"/Users/*/; do
        for f in "$home"OneDrive* "$home"Dropbox*; do
            [ -e "$f" ] || [ -L "$f" ] || continue
            log "$f -> $(readlink "$f" 2>/dev/null || echo '(folder)')"
            python3 -I "$HERE/vmcheck.py" xattrs "$f" | tee -a "$REPORT"
        done
    done
    windisk check --json "$disk" | tee -a "$REPORT" || log "vilna-windisk check failed"
    log "nothing was written to $disk"
}

laptop "${1:-}"
