#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Starts Lumo unpacked by apply_extra. Links such as proton-lumo:// (the
# sign-in coming back from the browser) arrive as the first argument, as
# with Proton's own .desktop file.
set -eu
exec /app/extra/app/lumo-desktop "$@"
