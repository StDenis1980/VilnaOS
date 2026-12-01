#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Checks of vilna-windisk (docs/adr/0035-windows-disk.md) on a real Vilna:
# in a VM with a made-up Windows disk, and read-only on a laptop that has
# Windows next to Vilna. See README.md next to this file.
#
#   sudo windisk-vm-check.sh setup        VM without the vilna-windisk RPM: put the
#                                         modprobe file and the udev rule from this
#                                         checkout into /etc (cleanup removes them)
#   sudo windisk-vm-check.sh make-disk    build /var/tmp/windisk-test.img: GPT, one
#                                         NTFS partition, Users/Tester with OneDrive
#                                         (2 files only in the cloud, 1 on the disk)
#                                         and Dropbox (all on the disk)
#        windisk-vm-check.sh check        as the person in the GNOME session: attach
#                                         the image through udisks like a disk, mount,
#                                         check ntfs3 + ro, the folders, the report,
#                                         the notification; then ntfs-3g for contrast
#        windisk-vm-check.sh laptop PATH  read-only on a laptop: driver, mount, what
#                                         the cloud folders look like now
#   sudo windisk-vm-check.sh cleanup      remove what setup and make-disk added
#
# The image is ours and only it is written to. On a laptop nothing is
# written to the Windows disk: "laptop" reads attributes and links only.
# The report stays on this machine (./windisk-report.txt).

set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/../.." && pwd)            # windisk/
IMG=${WINDISK_IMG:-/var/tmp/windisk-test.img}
MARK=/etc/vilna-windisk-test-setup
REPORT=${WINDISK_REPORT:-$PWD/windisk-report.txt}
PASS=0
FAIL=0

die() { echo "windisk-vm-check: $*" >&2; exit 1; }
need_root() { [ "$(id -u)" -eq 0 ] || die "run this as root (sudo $0 $1)"; }
log() { echo "$*" | tee -a "$REPORT"; }
ok() { PASS=$((PASS + 1)); log "PASS  $*"; }
bad() { FAIL=$((FAIL + 1)); log "FAIL  $*"; }
check() { local what=$1; shift; if "$@" >/dev/null 2>&1; then ok "$what"; else bad "$what"; fi; }

windisk() {
    if command -v vilna-windisk >/dev/null; then
        vilna-windisk "$@"
    else
        PYTHONPATH="$REPO/src" python3 -m vilna_windisk "$@"
    fi
}

# Set an extended attribute (bytes given in hex) without the attr package.
setx() {
    python3 -I -c 'import os, sys; os.setxattr(sys.argv[1], sys.argv[2], bytes.fromhex(sys.argv[3]), follow_symlinks=False)' "$@"
}

setup() {
    need_root setup
    if rpm -q vilna-windisk >/dev/null 2>&1; then
        echo "vilna-windisk is installed; nothing to set up"
    else
        # What the RPM would install; /etc so that cleanup can take it back
        # without a new snapshot (the marker file says these are ours).
        install -Dm0644 "$REPO/data/60-blacklist_fs-ntfs3.conf" /etc/modprobe.d/60-blacklist_fs-ntfs3.conf
        install -Dm0644 "$REPO/data/61-vilna-windows-ntfs.rules" /etc/udev/rules.d/61-vilna-windows-ntfs.rules
        touch "$MARK"
        udevadm control --reload
        echo "added /etc/modprobe.d/60-blacklist_fs-ntfs3.conf and /etc/udev/rules.d/61-vilna-windows-ntfs.rules"
    fi
    modinfo -F filename ntfs3 || echo "ntfs3 is NOT in this kernel: udisks will fall back to ntfs-3g"
    if modprobe ntfs3; then grep -w ntfs3 /proc/filesystems; else echo "cannot load ntfs3"; fi
}

make_disk() {
    need_root make-disk
    command -v mkntfs >/dev/null || die "mkntfs is missing (ntfsprogs)"
    command -v ntfs-3g >/dev/null || die "ntfs-3g is missing"
    modprobe ntfs3 || die "cannot load ntfs3: run setup first"
    rm -f "$IMG"
    truncate -s 128M "$IMG"
    # One "Microsoft basic data" partition, as Windows makes.
    printf 'label: gpt\nstart=2048, type=EBD0A0A2-B9E5-4433-87C0-68B6B72699C7\n' | sfdisk -q "$IMG"
    local loop part mnt
    loop=$(losetup -fP --show "$IMG") || die "losetup failed"
    part=${loop}p1
    udevadm settle
    mkntfs -Q -L WINTEST "$part" >/dev/null || { losetup -d "$loop"; die "mkntfs failed"; }
    mnt=$(mktemp -d)

    # 1) ntfs-3g: folders and the Cloud Files reparse points (ntfs3 cannot set
    #    reparse data). Header: tag (le32), data length (le16), reserved, data.
    ntfs-3g "$part" "$mnt" || die "ntfs-3g mount failed"
    mkdir -p "$mnt/Users/Tester/Documents" "$mnt/Users/Tester/OneDrive" "$mnt/Users/Tester/Dropbox"
    echo "DOCUMENTS-OK" >"$mnt/Users/Tester/Documents/note.txt"
    ln -s /ProgramData "$mnt/Users/All Users"
    # 0x9000701a (OneDrive) and 0x9000301a, 8 bytes of zeros as data.
    setx "$mnt/Users/Tester/OneDrive" system.ntfs_reparse_data 1a700090080000000000000000000000 \
        || die "ntfs-3g refused the reparse point on OneDrive"
    setx "$mnt/Users/Tester/Dropbox" system.ntfs_reparse_data 1a300090080000000000000000000000 \
        || die "ntfs-3g refused the reparse point on Dropbox"
    ls -l "$mnt/Users/Tester"
    umount "$mnt"

    # 2) ntfs3: the files inside (ntfs3 opens those folders as folders) and
    #    their Windows attributes. RECALL_ON_DATA_ACCESS|ARCHIVE = 0x00400020.
    mount -t ntfs3 -o rw,sparse "$part" "$mnt" || die "ntfs3 mount failed"
    local od=$mnt/Users/Tester/OneDrive
    echo "LOCAL-OK" >"$od/kept.txt"
    mkdir -p "$od/Photos"
    truncate -s 2M "$od/Photos/cloud.jpg"
    truncate -s 300K "$od/cloud.docx"
    setx "$od/Photos/cloud.jpg" system.ntfs_attrib_be 00400020
    setx "$od/cloud.docx" system.ntfs_attrib_be 00400020
    echo "DROPBOX-OK" >"$mnt/Users/Tester/Dropbox/local.txt"
    sync
    umount "$mnt"
    rmdir "$mnt"
    losetup -d "$loop"
    if [ -n "${SUDO_USER:-}" ]; then chown "$SUDO_USER" "$IMG"; fi
    echo "made $IMG"
}

partition_of() {
    # The loop device udisks set up for the image, and its first partition.
    lsblk -rno NAME,TYPE "$1" | awk '$2=="part"{print "/dev/"$1; exit}'
}

mounted_type() { findmnt -no FSTYPE --source "$1" | head -1; }
mounted_opts() { findmnt -no OPTIONS --source "$1" | head -1; }
mount_point() { findmnt -no TARGET --source "$1" | head -1; }

check_run() {
    [ "$(id -u)" -ne 0 ] || die "run check as the person in the GNOME session, not root"
    [ -f "$IMG" ] || die "no $IMG: run sudo $0 make-disk"
    : >"$REPORT"
    log "vilna-windisk check, $(date -Is), kernel $(uname -r)"
    log "udisks: $(rpm -q udisks2 2>&1)"
    check "ntfs3 is in the kernel" modinfo ntfs3

    local loop part mnt mon watcher=""
    loop=$(udisksctl loop-setup --no-user-interaction -f "$IMG" | sed -n 's/.* as \(\/dev\/loop[0-9]*\)\..*/\1/p') || true
    [ -n "$loop" ] || die "udisksctl loop-setup failed"
    sleep 2
    part=$(partition_of "$loop")
    log "image on $loop, partition $part"
    udevadm info -q property -n "$part" | grep -E '^(ID_FS_TYPE|ID_BUS|UDISKS_MOUNT_OPTIONS)' | tee -a "$REPORT" || true
    check "udev rule: drivers ntfs3,ntfs" sh -c "udevadm info -q property -n $part | grep -qx 'UDISKS_MOUNT_OPTIONS_NTFS_DRIVERS=ntfs3,ntfs'"
    check "udev rule: read-only" sh -c "udevadm info -q property -n $part | grep -qx 'UDISKS_MOUNT_OPTIONS_DEFAULTS=ro'"

    # The notification: watch the session bus while the disk is mounted.
    mon=$(mktemp)
    timeout 60 dbus-monitor --session "interface='org.freedesktop.Notifications',member='Notify'" >"$mon" 2>&1 &
    if ! systemctl --user is-active -q vilna-windisk.service 2>/dev/null; then
        log "vilna-windisk.service is not running: starting the watcher from this checkout"
        PYTHONPATH="$REPO/src" python3 -m vilna_windisk watch &
        watcher=$!
        sleep 2
    fi

    udisksctl mount --no-user-interaction -b "$part" | tee -a "$REPORT"
    mnt=$(mount_point "$part")
    log "mounted: $(mounted_type "$part") $(mounted_opts "$part") at $mnt"
    check "mounted with ntfs3" test "$(mounted_type "$part")" = ntfs3
    check "mounted read-only" sh -c "findmnt -no OPTIONS --source $part | tr , '\n' | grep -qx ro"
    check "OneDrive is a folder, not a link" sh -c "test -d '$mnt/Users/Tester/OneDrive' && test ! -L '$mnt/Users/Tester/OneDrive'"
    check "a file stored on the disk reads" sh -c "grep -qx LOCAL-OK '$mnt/Users/Tester/OneDrive/kept.txt'"
    check "Dropbox file reads" sh -c "grep -qx DROPBOX-OK '$mnt/Users/Tester/Dropbox/local.txt'"
    check "writing is refused" sh -c "! touch '$mnt/Users/Tester/Documents/x' 2>/dev/null"
    ls -la "$mnt/Users/Tester" "$mnt/Users/Tester/OneDrive" | tee -a "$REPORT"

    local json
    json=$(windisk check --json "$mnt") || json='[]'
    echo "$json" | tee -a "$REPORT"
    check "report: OneDrive has 2 files only in the cloud" python3 -I -c '
import json, sys
r = {x["folder"].rsplit("/", 1)[1]: x for x in json.loads(sys.argv[1])}
assert r["OneDrive"]["cloud_only"] == 2 and r["OneDrive"]["local"] >= 1
assert r["Dropbox"]["cloud_only"] == 0 and not r["Dropbox"]["unreadable"]
assert "Documents" not in r' "$json"

    sleep 15
    log "notifications seen on the session bus:"
    grep -A8 'member=Notify' "$mon" | grep 'string "' | tee -a "$REPORT" || true
    check "one notification about OneDrive" grep -q 'OneDrive' "$mon"
    check "no notification about Dropbox" sh -c "! grep -q 'string \".*Dropbox' '$mon'"

    # Contrast: the same disk with ntfs-3g, as Vilna opens it today.
    udisksctl unmount --no-user-interaction -b "$part" >/dev/null
    if udisksctl mount --no-user-interaction -b "$part" -t ntfs -o ro >/dev/null 2>&1; then
        mnt=$(mount_point "$part")
        log "ntfs-3g: $(readlink "$mnt/Users/Tester/OneDrive" 2>&1)"
        check "ntfs-3g shows OneDrive as an unreadable link (the bug)" sh -c "readlink '$mnt/Users/Tester/OneDrive' | grep -q '^unsupported reparse'"
        json=$(windisk check --json "$mnt") || json='[]'
        check "report under ntfs-3g says OneDrive is unreadable" python3 -I -c '
import json, sys
r = {x["folder"].rsplit("/", 1)[1]: x for x in json.loads(sys.argv[1])}
assert r["OneDrive"]["unreadable"]' "$json"
        udisksctl unmount --no-user-interaction -b "$part" >/dev/null
    else
        log "ntfs-3g mount through udisks refused; contrast skipped"
    fi

    if [ -n "$watcher" ]; then kill "$watcher" 2>/dev/null || true; fi
    udisksctl loop-delete --no-user-interaction -b "$loop" >/dev/null
    rm -f "$mon"
    log "result: $PASS passed, $FAIL failed (report: $REPORT)"
    [ "$FAIL" -eq 0 ]
}

laptop() {
    local disk=${1:-}
    [ -n "$disk" ] && [ -d "$disk" ] || die "usage: $0 laptop /run/media/<user>/<Windows disk>"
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
            python3 -I -c '
import os, sys
for name in ("system.ntfs_reparse_data", "system.ntfs_attrib_be"):
    try:
        v = os.getxattr(sys.argv[1], name, follow_symlinks=False)
        print(" ", name, v[:8].hex())
    except OSError as e:
        print(" ", name, "-", e.strerror)' "$f" | tee -a "$REPORT"
        done
    done
    windisk check --json "$disk" | tee -a "$REPORT" || log "vilna-windisk check failed"
    log "nothing was written to $disk"
}

cleanup() {
    need_root cleanup
    if [ -f "$MARK" ]; then
        rm -f /etc/modprobe.d/60-blacklist_fs-ntfs3.conf /etc/udev/rules.d/61-vilna-windows-ntfs.rules "$MARK"
        udevadm control --reload
        echo "removed the test files from /etc"
    fi
    rm -f "$IMG"
}

case "${1:-}" in
    setup) setup ;;
    make-disk) make_disk ;;
    check) check_run ;;
    laptop) laptop "${2:-}" ;;
    cleanup) cleanup ;;
    *) sed -n '4,22p' "$0"; exit 2 ;;
esac
