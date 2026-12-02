#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Starts Warp unpacked by apply_extra. Its sessions open the person's login
# shell on the system (host-shell.sh), not the runtime's shell without the
# person's tools. Warp's own updater cannot replace /app/extra: updates come
# with the Flatpak.
set -eu
# Warp picks its shell integration by the file name in $SHELL and falls back
# to the sandbox's shell for a name it does not know: SHELL=/app/bin/host-shell
# gave sandboxed tabs (VM check of PR #269, 2026-12-01). So $SHELL is a link
# named like the person's shell on the system (bash, zsh, fish) that leads to
# host-shell, which starts that shell there.
user_shell="$(flatpak-spawn --host getent passwd "$(id -un)" 2>/dev/null | cut -d: -f7 || true)"
case "${user_shell##*/}" in
  bash | zsh | fish) name="${user_shell##*/}" ;;
  *) name=bash ;;
esac
links="${XDG_CACHE_HOME:-$HOME/.cache}/vilna-host-shell"
mkdir -p "$links"
ln -sfn /app/bin/host-shell "$links/$name"
export SHELL="$links/$name"
if [ -n "${WAYLAND_DISPLAY:-}" ]; then
  export WARP_ENABLE_WAYLAND=1
fi
exec /app/extra/app/.main "$@"
