#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Starts Warp unpacked by apply_extra. Its sessions open the person's login
# shell on the system (host-shell.sh), not the runtime's shell without the
# person's tools. Warp's own updater cannot replace /app/extra: updates come
# with the Flatpak.
set -eu
# Warp takes the default shell from /etc/passwd, which in the sandbox is
# /bin/sh, so $SHELL alone gave sandboxed tabs (VM checks of 2026-12-01 and
# 2026-12-02). A shell chosen in Warp's settings is used instead. Warp runs
# that path twice: first in the sandbox, then again from inside the shell it
# started, which by then is on the system. So the chosen shell is a small
# script in the app's cache (in the home folder, the same path on both
# sides): in the sandbox it starts host-shell, on the system the person's
# own shell. It is named like that shell, which Warp reads for its
# integration.
user_shell="$(flatpak-spawn --host getent passwd "$(id -un)" 2>/dev/null | cut -d: -f7 || true)"
case "${user_shell##*/}" in
  bash | zsh | fish) name="${user_shell##*/}" ;;
  *) name=bash user_shell=/bin/bash ;;
esac
dir="${XDG_CACHE_HOME:-$HOME/.cache}/vilna-host-shell"
mkdir -p "$dir"
rm -f "$dir/$name"
cat > "$dir/$name" <<SCRIPT
#!/bin/sh
if [ -e /.flatpak-info ]; then
  exec /app/bin/host-shell "\$@"
fi
exec $user_shell "\$@"
SCRIPT
chmod 0755 "$dir/$name"
export SHELL="$dir/$name"
# The first start chooses that shell in Warp's settings; a shell the person
# chose there later is left alone.
settings="${XDG_CONFIG_HOME:-$HOME/.config}/warp-terminal/settings.toml"
if ! grep -qs 'new_session_shell_override' "$settings"; then
  mkdir -p "${settings%/*}"
  printf '\n[session.new_session_shell_override]\ncustom = "%s"\n' "$dir/$name" >> "$settings"
fi
if [ -n "${WAYLAND_DISPLAY:-}" ]; then
  export WARP_ENABLE_WAYLAND=1
fi
exec /app/extra/app/.main "$@"
