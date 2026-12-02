#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Read-only look at a Windows disk next to Vilna (docs/adr/0035-windows-disk.md):
#
#        windisk-laptop-check.sh /run/media/<user>/<Windows disk>
#   sudo windisk-laptop-check.sh --ntfs3 /dev/<partition>
#
# Shows whether the ntfs3 module is there and blacklisted, which driver and
# options the disk is mounted with, the reparse tag and attributes of the
# OneDrive and Dropbox folders, and the vilna-windisk report. It mounts
# nothing and writes nothing to the Windows disk. The report stays on this
# machine (./windisk-laptop-report.txt).
#
# --ntfs3 shows the same disk as Vilna will with ntfs3. Eject the disk in Files
# first. The partition is first made read-only for the whole kernel (blockdev
# --setro, until the next restart), then mounted with ntfs3 and ro in a
# temporary folder, looked at and unmounted. Safe with a hibernated Windows.

set -euo pipefail
PATH=$PATH:/usr/sbin:/sbin                 # modinfo, blockdev for the person too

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
    local conf
    for conf in /usr/lib/modprobe.d/60-blacklist_fs-ntfs3.conf /etc/modprobe.d/60-blacklist_fs-ntfs3.conf; do
        if [ -f "$conf" ]; then log "$conf: $(grep -v '^#' "$conf" | tr '\n' ' ')"; fi
    done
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

with_ntfs3() {
    local dev=${1:-} mnt json first
    [ -b "$dev" ] || die "usage: sudo $0 --ntfs3 /dev/<partition>"
    [ "$(id -u)" -eq 0 ] || die "run this with sudo"
    [ "$(blkid -o value -s TYPE "$dev")" = ntfs ] || die "$dev is not NTFS"
    ! findmnt -n --source "$dev" >/dev/null || die "$dev is mounted: eject the disk in Files first"
    : >"$REPORT"
    blockdev --setro "$dev"
    log "ntfs3, read-only, $(date -Is), kernel $(uname -r); $dev read-only: $(blockdev --getro "$dev")"
    modprobe ntfs3 || die "cannot load ntfs3"
    mnt=$(mktemp -d)
    mount -t ntfs3 -o ro "$dev" "$mnt" || { rmdir "$mnt"; die "ntfs3 mount failed (dmesg | tail)"; }
    log "mount: $(findmnt -no FSTYPE,OPTIONS "$mnt")"
    for f in "$mnt"/Users/*/OneDrive* "$mnt"/Users/*/Dropbox*; do
        [ -e "$f" ] || [ -L "$f" ] || continue
        if [ -L "$f" ]; then log "${f#"$mnt"/}: link"; else log "${f#"$mnt"/}: folder, $(find "$f" -maxdepth 1 | wc -l) entries on top"; fi
    done
    json=$(windisk check --json "$mnt") || json='[]'
    echo "$json" >>"$REPORT"
    python3 -I -c 'import json,sys
for r in json.loads(sys.argv[1]): print(r["folder"].rsplit("/",1)[1], "cloud_only", r["cloud_only"], "local", r["local"], "unreadable", r["unreadable"] or r["unreadable_inside"], "complete", r["complete"])' "$json" | tee -a "$REPORT"
    first=$(python3 -I -c 'import json,sys
r=[r for r in json.loads(sys.argv[1]) if r["examples"] and r["cloud_only"]]
print(r[0]["folder"]+"/"+r[0]["examples"][0] if r else "")' "$json")
    if [ -n "$first" ]; then
        log "a file only in the cloud reads as zeros: $(head -c 4096 "$first" | tr -d '\0' | wc -c | sed 's/^0$/yes/;s/^[1-9].*/no/')"
    fi
    umount "$mnt"
    rmdir "$mnt"
    log "unmounted; nothing was written to $dev (it stays read-only until a restart)"
}

if [ "${1:-}" = --ntfs3 ]; then with_ntfs3 "${2:-}"; else laptop "${1:-}"; fi
