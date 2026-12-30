# SPDX-License-Identifier: GPL-3.0-or-later
"""The window of the "Big and simple" switch (GTK 4 + libadwaita)."""

from __future__ import annotations

import shutil

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from vilna_welcome import comfort  # noqa: E402
from vilna_welcome.i18n import _  # noqa: E402

APP_ID = "io.github.stdenis1980.VilnaComfort"


class Window(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application, backend: comfort.Backend | None = None) -> None:
        super().__init__(
            application=app, title=_(comfort.TITLE), default_width=560, default_height=640
        )
        self.backend = backend or comfort.GioBackend()

        self.switch = Adw.SwitchRow(
            title=_(comfort.TITLE),
            subtitle=_(comfort.SUMMARY),
            active=comfort.is_on(),
            use_markup=False,
        )
        self._handler = self.switch.connect("notify::active", self._toggled)
        top = Adw.PreferencesGroup()
        top.add(self.switch)
        self.message = Gtk.Label(wrap=True, xalign=0, visible=False)
        self.message.set_margin_top(12)
        top.add(self.message)

        changes = Adw.PreferencesGroup(title=_(comfort.WHAT))
        for text, _keys in comfort.CHANGES:
            changes.add(Adw.ActionRow(title=_(text), use_markup=False))

        rest = Adw.PreferencesGroup(description=_(comfort.UNTOUCHED))
        if shutil.which("gnome-control-center"):
            button = Gtk.Button(label=_(comfort.OPEN_SETTINGS), halign=Gtk.Align.CENTER)
            button.connect("clicked", self._open_settings)
            rest.add(button)

        page = Adw.PreferencesPage()
        for group in (top, changes, rest):
            page.add(group)
        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        view.set_content(page)
        self.set_content(view)
        self.switch.grab_focus()

    def _toggled(self, row: Adw.SwitchRow, _spec) -> None:
        try:
            if row.get_active():
                comfort.turn_on(self.backend)
                self._say(_(comfort.ON))
            else:
                kept = comfort.turn_off(self.backend)
                said = _(comfort.OFF)
                if kept:
                    said += " " + _(comfort.KEPT).format(names=", ".join(_(text) for text in kept))
                self._say(said)
        except (comfort.ComfortError, OSError):
            # The switch shows what is really the case.
            with row.handler_block(self._handler):
                row.set_active(comfort.is_on())
            self._say(_(comfort.FAILED))

    def _say(self, text: str) -> None:
        self.message.set_label(text)
        self.message.set_visible(True)
        if hasattr(self, "announce") and self.get_mapped():
            self.announce(text, Gtk.AccessibleAnnouncementPriority.MEDIUM)

    def _open_settings(self, _button: Gtk.Button) -> None:
        try:
            Gio.Subprocess.new(
                ["gnome-control-center", "universal-access"], Gio.SubprocessFlags.NONE
            )
        except GLib.Error:
            self._say(_(comfort.FAILED))


def main() -> int:
    app = Adw.Application(application_id=APP_ID)

    def activate(app: Adw.Application) -> None:
        (app.get_active_window() or Window(app)).present()

    app.connect("activate", activate)
    return app.run([])


if __name__ == "__main__":
    raise SystemExit(main())
