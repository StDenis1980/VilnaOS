#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Runs the extension inside a headless GNOME Shell (46 or newer) and checks
# it with the helper extension vilna-test@vilna.test.
#
#   tests/shell/run.sh        # user session: password fields in the Shell
#                             # and in a GTK window, lock screen, Gloxi above
#                             # other windows, the Gloxi strip, D-Bus
#   tests/shell/run.sh gdm    # login screen (needs root: fakes localed)
#
# Needs gnome-shell, gjs, the GTK 4 typelib, dbus-run-session and a system
# bus. Settings use the keyfile backend in a throwaway home.
set -euo pipefail

mode=${1:-user}
here=$(cd "$(dirname "$0")" && pwd)
extension=$(cd "$here/../../vilna@stdenis1980.github.io" && pwd)
work=$(mktemp -d)
cleanup() {
    [[ -n ${localed:-} ]] && kill "$localed" 2>/dev/null || true
    rm -rf -- "$work"
}
trap cleanup EXIT

extensions=$work/home/.local/share/gnome-shell/extensions
mkdir -p "$extensions"
cp -r "$extension" "$here/vilna-test@vilna.test" "$extensions/"
glib-compile-schemas --strict "$extensions/vilna@stdenis1980.github.io/schemas"
# The Shell knows a window's app by its desktop file (the panel's window button).
mkdir -p "$work/home/.local/share/applications"
printf '[Desktop Entry]\nType=Application\nName=Gloxi\nExec=true\n' \
    >"$work/home/.local/share/applications/io.github.stdenis1980.Gloxi.desktop"
# The Vilna icon themes, so the extension can switch between them.
mkdir -p "$work/home/.local/share/icons"
cp -r "$here/../../../docs/design/icons/system/"Vilna* "$work/home/.local/share/icons/"

if [[ $mode == gdm ]]; then
    gjs -m "$here/localed.js" >"$work/localed.log" 2>&1 &
    localed=$!
    sleep 1
    grep -q owned "$work/localed.log" || { echo "could not fake localed (run as root)" >&2; exit 2; }
fi

export HOME=$work/home GSETTINGS_BACKEND=keyfile VILNA_TEST_OUT=$work/result.txt
# Pictures of the Gloxi side panel, when VILNA_TEST_SHOTS names a folder.
export VILNA_TEST_SHOTS=${VILNA_TEST_SHOTS:-}
export VILNA_TEST_MODE=$mode VILNA_TEST_HERE=$here
# Widgets: the weather comes from this file instead of Open-Meteo. The clock
# is in Madrid, and there is still no weather until a town is chosen.
export VILNA_TEST_WEATHER_FILE=$here/weather.json TZ=Europe/Madrid
# Weather warnings: a synthetic feed, warning text and zone boundaries
# (alerts.atom, alert-cap.xml, geocodes.json) instead of MeteoAlarm.
export VILNA_TEST_ALERTS_FILE=$here/alerts.atom VILNA_TEST_CAP_FILE=$here/alert-cap.xml \
    VILNA_TEST_GEOCODES_FILE=$here/geocodes.json
# Gloxi's translations of warnings: the helper answers in place of gloxid.
export GLOXI_SERVICE_SOCKET=$work/gloxi.sock
dbus-run-session -- bash -c '
    set -u
    export XDG_RUNTIME_DIR=$(mktemp -d)
    gsettings set org.gnome.shell disable-user-extensions false
    gsettings set org.gnome.shell enabled-extensions "[\"vilna@stdenis1980.github.io\", \"vilna-test@vilna.test\"]"
    gsettings set org.gnome.shell welcome-dialog-last-shown-version "999"
    args=(--headless --wayland --no-x11 --virtual-monitor 1920x1080 --virtual-monitor 1280x1024)
    [[ $VILNA_TEST_MODE == gdm ]] && args+=(--mode=gdm)
    gnome-shell "${args[@]}" >"$HOME/shell.log" 2>&1 &
    shell=$!
    windows=no
    # 4 min (a slow runner needs more than 90 s), and more with the pictures for the design review.
    steps=2400
    [[ -n ${VILNA_TEST_SHOTS:-} ]] && steps=4800
    for _ in $(seq $steps); do
        grep -qs "^END" "$VILNA_TEST_OUT" && break
        # The helper asks for the windows once the Shell-only checks are done.
        if [[ $windows == no && -e $VILNA_TEST_OUT.windows ]]; then
            windows=yes
            for app in io.github.stdenis1980.Gloxi:plain io.github.stdenis1980.Gloxi.SandroDialog:plain org.example.Other:password; do
                WAYLAND_DISPLAY=wayland-0 GDK_BACKEND=wayland GSK_RENDERER=cairo \
                    gjs -m "$VILNA_TEST_HERE/window.js" "${app%%:*}" "${app##*:}" >/dev/null 2>&1 &
            done
        fi
        sleep 0.1
    done
    kill "$shell" 2>/dev/null; wait "$shell" 2>/dev/null
    true
'

if ! grep -qs "^END" "$VILNA_TEST_OUT"; then
    echo "no result from the Shell; what the checks wrote so far:" >&2
    grep "vilna-test:" "$HOME/shell.log" | tail -n 15 >&2 || true
    echo "its log:" >&2
    tail -n 60 "$HOME/shell.log" >&2
    exit 1
fi
grep -v "^END" "$VILNA_TEST_OUT"
if grep -q "^FAIL" "$VILNA_TEST_OUT"; then
    grep -E "JS ERROR|vilna" "$HOME/shell.log" >&2 || true
    exit 1
fi
echo "all passed ($mode)"
