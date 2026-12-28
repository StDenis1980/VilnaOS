# SPDX-License-Identifier: GPL-3.0-or-later
"""The "Erase everything" window (GTK 4 + libadwaita): ``vilna-erase-gui``.

One page: what will be erased and what stays, the computer's name to type, one
red button. The password window of polkit comes last, and closing it cancels.
"""

from __future__ import annotations

import socket
import sys
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from vilna_erase import messages  # noqa: E402
from vilna_erase.i18n import N_, _  # noqa: E402
from vilna_erase.plan import Plan, PlanError, read_plan  # noqa: E402

APP_ID = "io.github.stdenis1980.VilnaErase"
TITLE = N_("Erase everything")


class Window(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application, plan: Plan | None, names: list[str]) -> None:
        super().__init__(application=app, title=_(TITLE), default_width=560, default_height=620)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        for side in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{side}")(24)
        lines = [_(messages.UNKNOWN)] if plan is None else messages.describe(plan, names)
        for line in lines:
            box.append(Gtk.Label(label=line, wrap=True, xalign=0))

        self.name = socket.gethostname()
        self.entry: Gtk.Entry | None = None
        self.button: Gtk.Button | None = None
        self.result = Gtk.Label(wrap=True, xalign=0, accessible_role=Gtk.AccessibleRole.ALERT)
        if plan is not None and not plan.blockers:
            ask = Gtk.Label(label=_(messages.CONFIRM).format(name=self.name), wrap=True, xalign=0)
            self.entry = Gtk.Entry()
            ask.set_mnemonic_widget(self.entry)
            self.entry.connect("changed", self._typed)
            self.button = Gtk.Button(label=_(TITLE), sensitive=False, halign=Gtk.Align.END)
            self.button.add_css_class("destructive-action")
            self.button.connect("clicked", self._erase)
            for widget in (ask, self.entry, self.button):
                box.append(widget)
        box.append(self.result)

        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        view.set_content(Gtk.ScrolledWindow(child=box, vexpand=True))
        self.set_content(view)

    def _typed(self, entry: Gtk.Entry) -> None:
        self.button.set_sensitive(entry.get_text().strip() == self.name)

    def _erase(self, _button: Gtk.Button) -> None:
        typed = self.entry.get_text().strip()
        self.button.set_sensitive(False)
        self.entry.set_sensitive(False)
        self.result.set_label("")

        def work() -> None:
            GLib.idle_add(self._done, messages.run_helper(typed))

        threading.Thread(target=work, daemon=True).start()

    def _done(self, problem: str | None) -> bool:
        if problem is not None:
            self.result.set_label(problem)
            self.entry.set_sensitive(True)
            self._typed(self.entry)
        return False


def main() -> int:
    app = Adw.Application(application_id=APP_ID)

    def activate(app: Adw.Application) -> None:
        window = app.get_active_window()
        if window is None:
            try:
                plan = read_plan()
            except PlanError:
                plan = None
            window = Window(app, plan, messages.people())
        window.present()

    app.connect("activate", activate)
    return app.run(sys.argv[:1])
