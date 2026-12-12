# SPDX-License-Identifier: GPL-3.0-or-later
"""When Gloxi may ask GNOME for its show-or-hide key (no GTK here, so it is testable)."""

from __future__ import annotations


def person_is_busy(typed: str, answering: bool) -> bool:
    """True while GNOME's key window would get in the way: text typed, an answer coming.

    The portal opens its own window, which takes the keyboard focus; text being
    typed then goes nowhere (VM check 2026-12-10). Gloxi asks for the key in a
    quiet moment instead.
    """
    return bool(typed.strip()) or answering
