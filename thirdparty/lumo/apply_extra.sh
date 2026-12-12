#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Runs once at install (and update) time inside the sandbox, without
# network, in /app/extra, where Flatpak has put Proton's .deb of Lumo as
# app.deb after checking its size and SHA-256. Lumo is a Tauri app: one
# program, usr/bin/lumo-desktop, and its icons; nothing else is needed.
set -eu
deb=app.deb
app_id="$(basename /app/share/applications/*.desktop .desktop)"

rm -rf deb app export
mkdir deb app
# A .deb is an ar archive; bsdtar (libarchive, in the runtime) reads it and
# whatever compression data.tar has.
bsdtar -xOf "$deb" 'data.tar.*' | bsdtar -xf - -C deb
rm -f "$deb"

if [ ! -f deb/usr/bin/lumo-desktop ]; then
  echo "apply_extra: no usr/bin/lumo-desktop in the package" >&2
  exit 1
fi
mv deb/usr/bin/lumo-desktop app/lumo-desktop
chmod 0755 app/lumo-desktop
# The name every wrapper here gives its main program (CI looks for it).
ln -s lumo-desktop app/.main

# Proton's icon, taken from the package on this computer (we do not ship
# it): Flatpak exports what is under /app/extra/export.
icon="$(find deb -path '*/icons/hicolor/128x128/apps/*.png' -type f | head -n 1)"
if [ -n "$icon" ]; then
  mkdir -p export/share/icons/hicolor/128x128/apps
  cp "$icon" "export/share/icons/hicolor/128x128/apps/$app_id.png"
fi

rm -rf deb
