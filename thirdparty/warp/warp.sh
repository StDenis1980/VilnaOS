#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Starts Warp unpacked by apply_extra. Its sessions open the person's login
# shell on the system (host-shell.sh), not the runtime's shell without the
# person's tools. Warp's own updater cannot replace /app/extra: updates come
# with the Flatpak.
set -eu
export SHELL=/app/bin/host-shell
if [ -n "${WAYLAND_DISPLAY:-}" ]; then
  export WARP_ENABLE_WAYLAND=1
fi
exec /app/extra/app/.main "$@"
