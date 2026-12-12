# SPDX-License-Identifier: GPL-3.0-or-later
"""GNOME's key window takes the focus: Gloxi asks for the key in a quiet moment."""

from gloxi.gui.quiet import person_is_busy


def test_the_key_is_asked_for_only_in_a_quiet_moment():
    assert person_is_busy("Знайди файл no", False)  # typing: the window would eat the text
    assert person_is_busy("", True)  # an answer is coming
    assert not person_is_busy("   ", False)
