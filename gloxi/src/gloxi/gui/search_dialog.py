# SPDX-License-Identifier: GPL-3.0-or-later
"""The window "Web search": turn it on and say where to search (#415).

The person's own SearXNG instance, such as the one for Vilna's testers, or their
own Brave Search key. Stored by ``gloxi.search_access`` in GNOME Keyring; the
password and the key are never shown again.
"""

from __future__ import annotations

import threading
from gettext import gettext as _

import gi

gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from gloxi import config, config_edit, search_access  # noqa: E402
from gloxi.tools import websearch_enabled  # noqa: E402

_SEARXNG, _BRAVE = 0, 1


class SearchDialog:
    def __init__(self, parent: Gtk.Widget) -> None:
        self.parent = parent
        self.dialog = Adw.PreferencesDialog(title=_("Web search"))
        page = Adw.PreferencesPage()

        switch_group = Adw.PreferencesGroup()
        self.switch = Adw.SwitchRow(
            title=_("Let Gloxi search the web"),
            subtitle=_("It takes effect the next time Gloxi starts."),
        )
        self.switch.set_active(websearch_enabled())
        self._switch_handler = self.switch.connect("notify::active", self._on_switch)
        switch_group.add(self.switch)
        page.add(switch_group)

        self.status = Adw.PreferencesGroup(title=_("Where to search"))
        self.service = Adw.ComboRow(
            title=_("Service"),
            model=Gtk.StringList.new([_("A SearXNG server"), _("Brave Search, with your own key")]),
        )
        self.status.add(self.service)
        self.address = Adw.EntryRow(title=_("Address"), text=search_access.TESTERS_URL)
        self.name = Adw.EntryRow(title=_("Name"))
        self.password = Adw.PasswordEntryRow(title=_("Password"))
        self.key = Adw.PasswordEntryRow(title=_("API key"))
        for row in (self.address, self.name, self.password, self.key):
            self.status.add(row)
        page.add(self.status)

        buttons = Gtk.Box(spacing=12, halign=Gtk.Align.END)
        self.remove = Gtk.Button(label=_("Remove"), sensitive=False)
        self.remove.connect("clicked", self._on_remove)
        self.save = Gtk.Button(label=_("Save"))
        self.save.add_css_class("suggested-action")
        self.save.connect("clicked", self._on_save)
        buttons.append(self.remove)
        buttons.append(self.save)
        actions = Adw.PreferencesGroup()
        actions.add(buttons)
        page.add(actions)
        self.dialog.add(page)

        self.service.connect("notify::selected", lambda *_a: self._show_fields())
        self._show_fields()
        self._run(lambda: None)

    def present(self) -> None:
        self.dialog.present(self.parent)

    def _show_fields(self) -> None:
        searxng = self.service.get_selected() == _SEARXNG
        for row in (self.address, self.name, self.password):
            row.set_visible(searxng)
        self.key.set_visible(not searxng)
        note = (
            _(
                "Testers: enter the name and password you were given. "
                "This server gets your searches."
            )
            if searxng
            else _("Brave gets your searches and keeps them for up to 90 days.")
        )
        address = search_access.system_address()
        if address:
            note += " " + _(
                "The administrator of this computer set the address {url}; it is used instead."
            ).format(url=address)
        self.status.set_description(GLib.markup_escape_text(note))

    def _on_switch(self, *_args) -> None:
        try:
            config_edit.set_flag("tools", "websearch", self.switch.get_active())
        except config.ConfigError as exc:
            # Put the switch back and say why, rather than show a state that is not saved.
            self.switch.handler_block(self._switch_handler)
            self.switch.set_active(not self.switch.get_active())
            self.switch.handler_unblock(self._switch_handler)
            self._say(str(exc))

    def _on_save(self, *_args) -> None:
        if self.service.get_selected() == _SEARXNG:
            values = (self.address.get_text(), self.name.get_text(), self.password.get_text())
            self._run(lambda: search_access.save_searxng(*values), _("Saved."))
        else:
            key = self.key.get_text()
            self._run(lambda: search_access.save_brave(key), _("Saved."))

    def _on_remove(self, *_args) -> None:
        self._run(search_access.forget, _("Removed."))

    def _run(self, change, done: str = "") -> None:
        """The keyring may ask the person to unlock it: never on the UI thread."""
        self.save.set_sensitive(False)
        self.remove.set_sensitive(False)

        def job() -> None:
            message = done
            try:
                change()
            except search_access.SearchAccessError as exc:
                message = str(exc)
            try:
                stored = search_access.saved()
            except search_access.SearchAccessError as exc:
                stored, message = ("", ""), str(exc)
            GLib.idle_add(lambda: self._show(stored, message, message == done) and False)

        threading.Thread(target=job, daemon=True).start()

    def _show(self, stored: tuple[str, str], message: str, ok: bool) -> None:
        service, url = stored
        self.save.set_sensitive(True)
        self.remove.set_sensitive(bool(service))
        if ok:  # a mistake stays in the fields, to be corrected
            self.password.set_text("")
            self.key.set_text("")
        if service and ok:
            self.service.set_selected(_BRAVE if service == "brave" else _SEARXNG)
            if url:
                self.address.set_text(url)
        if message:
            self._say(message)

    def _say(self, message: str) -> None:
        self.dialog.add_toast(Adw.Toast(title=GLib.markup_escape_text(message)))
