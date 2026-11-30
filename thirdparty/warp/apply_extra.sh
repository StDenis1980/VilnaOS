#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Runs once at install (and update) time inside the sandbox, without network,
# in /app/extra, where Flatpak has put Warp's .deb as app.deb after checking
# its size and SHA-256. Unpacks Warp's program folder (/opt/warpdotdev/...)
# into /app/extra/app unchanged, and Warp's icon into /app/extra/export.
set -eu
app_id="$(basename /app/share/applications/*.desktop .desktop)"

rm -rf deb app export
mkdir deb
bsdtar -xOf app.deb 'data.tar.*' | bsdtar -xf - -C deb
rm -f app.deb

# The program folder: the one under /opt that holds the largest executable
# (Warp itself; whatever else is there is small).
main=""
largest=0
for f in $(find deb/opt -type f -perm -u+x 2>/dev/null); do
  size="$(stat -c %s "$f")"
  if [ "$size" -gt "$largest" ]; then
    largest="$size"
    main="$f"
  fi
done
if [ -z "$main" ]; then
  echo "apply_extra: no program under /opt in the package" >&2
  exit 1
fi
mv "$(dirname "$main")" app
ln -s "$(basename "$main")" app/.main

icon="$(find deb -path '*/icons/hicolor/256x256/apps/*.png' -type f | head -n 1)"
[ -n "$icon" ] || icon="$(find deb -path '*/icons/hicolor/*/apps/*.png' -type f | sort | tail -n 1)"
if [ -n "$icon" ]; then
  size="$(basename "$(dirname "$(dirname "$icon")")")"
  mkdir -p "export/share/icons/hicolor/$size/apps"
  cp "$icon" "export/share/icons/hicolor/$size/apps/$app_id.png"
fi

rm -rf deb
