#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Points zypper at a Tumbleweed that a build can actually use, and brings the
# container to it. First the live repositories; when their -devel packages do
# not solve (published in pieces, or older than the container image), the dated
# snapshots of download.opensuse.org/history, newest first: one snapshot is one
# consistent set and never changes. TUMBLEWEED_SNAPSHOT=YYYYMMDD forces one.
set -eu

HISTORY=https://download.opensuse.org/history
# Packages whose dependency chains have broken builds before.
PROBE="glib2-devel systemd-devel polkit-devel dbus-1-glib-devel libfprint-devel gtk4-devel python3-devel rpm-build"

usable() {
    zypper -n --gpg-auto-import-keys refresh &&
        zypper -n dup --no-recommends --allow-downgrade &&
        # shellcheck disable=SC2086 # a list of package names
        zypper -n install --dry-run --no-recommends $PROBE >/dev/null
}

use_snapshot() {
    zypper -n removerepo --all
    zypper -n addrepo -f "$HISTORY/$1/tumbleweed/repo/oss/" "snapshot-$1"
    zypper -n clean --all
}

if [ -z "${TUMBLEWEED_SNAPSHOT:-}" ]; then
    usable && exit 0
    echo "::warning::the live Tumbleweed repositories cannot be used now, trying dated snapshots"
    dates=$(curl -fsSL --retry 5 "$HISTORY/list" | grep -E '^[0-9]{8}$' | head -n 4)
else
    dates=$TUMBLEWEED_SNAPSHOT
fi

for date in $dates; do
    use_snapshot "$date"
    if usable; then
        echo "::notice::building against the Tumbleweed snapshot $date"
        exit 0
    fi
done
echo "::error::no usable Tumbleweed: neither the live repositories nor the snapshots $dates" >&2
exit 1
