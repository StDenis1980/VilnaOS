#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Starts Mistral Vibe in the Flatpak, with Vilna's two defaults:
#
# 1. Telemetry off. Vibe sends usage events, crash reports (Sentry) and
#    traces (OpenTelemetry) unless its config.toml says
#    enable_telemetry = false; all three follow that one setting. On the
#    first start it is written at the top of the person's config.toml (the
#    top-level table: a line at the end would land in the last [section]).
#    A person who sets it themselves, either way, is left alone.
# 2. The agent's commands run in the person's shell on the system, with
#    their tools, through the "bash" in /app/libexec/vilna-vibe (host-bash.sh).
set -eu
home="${VIBE_HOME:-$HOME/.vibe}"
config="$home/config.toml"
if ! grep -qsE '^[[:space:]]*enable_telemetry[[:space:]]*=' "$config"; then
  mkdir -p "$home"
  tmp="$(mktemp "$home/.config.toml.XXXXXX")"
  {
    echo "# Vilna: telemetry off by default; set to true to send Mistral usage data and crash reports."
    echo "enable_telemetry = false"
    if [ -f "$config" ]; then
      echo
      cat "$config"
    fi
  } > "$tmp"
  mv -f "$tmp" "$config"
fi
export PATH="/app/libexec/vilna-vibe:$PATH"
exec /app/bin/vibe "$@"
