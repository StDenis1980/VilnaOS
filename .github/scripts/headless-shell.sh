#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Runs shell-extension/tests/shell/run.sh in a container (openSUSE) where there
# is no systemd and no running system bus: starts a system bus and moves the
# logind seat folder aside (the Shell crashes at start when logind is missing
# but the folder exists). Usage: headless-shell.sh user|gdm
set -euo pipefail

mode=${1:-user}
root=$(cd "$(dirname "$0")/../.." && pwd)

mkdir -p /run/dbus
if [[ ! -S /run/dbus/system_bus_socket ]]; then
    dbus-uuidgen --ensure
    dbus-daemon --system --fork
fi
[[ -d /run/systemd/seats ]] && mv /run/systemd/seats /run/systemd/seats.aside

cd "$root/shell-extension"
timeout 300 tests/shell/run.sh "$mode"
