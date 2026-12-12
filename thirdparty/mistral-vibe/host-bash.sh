#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Mistral Vibe runs the agent's commands with the first of zsh, bash and sh
# on PATH. Inside the Flatpak that would be the runtime's shell without git,
# compilers or the person's tools, so this "bash" runs bash on the system,
# in the same folder, with the settings Vibe gives non-interactive commands.
set -eu
exec flatpak-spawn --host --watch-bus --directory="$PWD" \
  --env=TERM="${TERM:-dumb}" \
  --env=CI="${CI:-}" \
  --env=NONINTERACTIVE="${NONINTERACTIVE:-}" \
  --env=NO_TTY="${NO_TTY:-}" \
  --env=PAGER="${PAGER:-cat}" \
  --env=GIT_PAGER="${GIT_PAGER:-cat}" \
  --env=LESS="${LESS:--FX}" \
  --env=DEBIAN_FRONTEND="${DEBIAN_FRONTEND:-noninteractive}" \
  --env=LC_CTYPE="${LC_CTYPE:-C.UTF-8}" \
  bash "$@"
