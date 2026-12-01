#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Cursor's terminal and agent run commands in $SHELL. Inside the Flatpak that
# would be the runtime's sh without git, compilers or the person's tools, so
# this opens the person's own login shell on the system instead (decision of
# Denys on Cursor's access, 2026-11-27, thirdparty/cursor/README.md).
set -eu
# At start the editor reads the person's environment by running its own
# binary as Node through $SHELL -i -l -c with ELECTRON_RUN_AS_NODE=1. That
# path exists only inside the sandbox; on the system it fails with code 127
# ("Unable to resolve your shell environment", VM check of PR #262,
# 2026-11-30), so that one call stays in the sandbox.
if [ -n "${ELECTRON_RUN_AS_NODE:-}" ]; then
  exec /bin/sh "$@"
fi
user_shell="$(flatpak-spawn --host getent passwd "$(id -un)" | cut -d: -f7)"
exec flatpak-spawn --host --watch-bus --env=TERM="${TERM:-xterm-256color}" \
  "${user_shell:-/bin/bash}" "$@"
