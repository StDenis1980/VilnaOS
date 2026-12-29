# SPDX-License-Identifier: GPL-3.0-or-later
"""``vilna-welcome`` opens the cards; ``--first-login`` (autostart) only once."""

from __future__ import annotations

import sys

from vilna_welcome import state


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if "--first-login" in args and not state.due():
        return 0
    from vilna_welcome import gui  # GTK only when there is something to show

    return gui.run()


if __name__ == "__main__":
    raise SystemExit(main())
