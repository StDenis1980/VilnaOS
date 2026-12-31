<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Metered update fixtures (D352)

Invented records for `tools/metered_update.py`. Each `*.json` file is one
check of the automatic update:

| key | meaning |
|---|---|
| `metered` | what `busctl --system get-property org.freedesktop.NetworkManager /org/freedesktop/NetworkManager org.freedesktop.NetworkManager Metered` printed, for example `"u 3"`; `null` when it gave no answer |
| `deferred_since` | contents of `/var/lib/misc/vilna-update-deferred` (seconds since the epoch, written by `vilna-not-metered`), or `null` when there is no mark |
| `last_said` | contents of `~/.local/state/vilna-update-deferred-said`, or `null` when the notice was never shown |
| `now` | the time of the check, seconds since the epoch |

The expected answers are in `tools/test_metered_update_d352.py`.
