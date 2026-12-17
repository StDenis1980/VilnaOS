# SPDX-License-Identifier: GPL-3.0-or-later
"""The risk level chip (R0-R4), one widget for every Sandro window.

Three signals together, never colour alone: the number of solid rhombi in the
icon (the Sandro mark's four rhombi, ``vilna-risk-N``), the words, and the
colour (``.vilna-risk.rN`` in docs/design/style/vilna.css). The icon is only
decoration for a screen reader: the words, or ``said``, carry the meaning.
"""

from __future__ import annotations

from sandro.dialog import RISK_ICONS


def risk_chip(level: str | None, text: str, said: str | None = None):
    """A chip showing ``text`` for ``level`` ("R0".."R4"; anything else is neutral).

    ``said`` is what a screen reader reads instead of ``text`` ("R2" alone
    means nothing aloud).
    """
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    chip = Gtk.Box(spacing=6, valign=Gtk.Align.CENTER)
    chip.add_css_class("vilna-risk")
    if level in RISK_ICONS:
        chip.add_css_class(level.lower())
        shape = Gtk.Image.new_from_icon_name(RISK_ICONS[level])
        shape.set_accessible_role(Gtk.AccessibleRole.PRESENTATION)
        chip.append(shape)
    else:
        chip.add_css_class("r0")
    label = Gtk.Label(label=text)
    if said:
        label.update_property([Gtk.AccessibleProperty.LABEL], [said])
    chip.append(label)
    return chip
