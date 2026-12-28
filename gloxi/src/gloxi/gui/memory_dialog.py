# SPDX-License-Identifier: GPL-3.0-or-later
"""The window "What Gloxi remembers about you" (ADR 0040).

It lists the facts the person asked Gloxi to remember, forgets one, or erases
all of them. It works even while ``[memory] enabled`` is off: what is on disk
can always be seen and erased. Everything goes through ``gloxi.memory.Memory``,
the same code as ``gloxi memory`` and the chat commands.
"""

from __future__ import annotations

from gettext import gettext as _

import gi

gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gtk  # noqa: E402

from gloxi import config, config_edit  # noqa: E402
from gloxi import memory as memory_store  # noqa: E402


class MemoryDialog:
    def __init__(self, parent: Gtk.Widget, store: memory_store.Memory | None = None) -> None:
        self.parent = parent
        self.store = store if store is not None else memory_store.Memory.for_user()
        self.dialog = Adw.PreferencesDialog(title=_("What Gloxi remembers about you"))
        page = Adw.PreferencesPage()
        switch_group = Adw.PreferencesGroup()
        self.switch = Adw.SwitchRow(
            title=_("Let Gloxi remember what I ask it to"),
            subtitle=_("It takes effect the next time Gloxi starts."),
        )
        self.switch.set_active(self._enabled())
        self._switch_handler = self.switch.connect("notify::active", self._on_switch)
        switch_group.add(self.switch)
        bring = Adw.ActionRow(title=_("Bring memory from another assistant"), activatable=True)
        bring.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
        bring.connect("activated", self._on_import)
        switch_group.add(bring)
        page.add(switch_group)
        self.group = Adw.PreferencesGroup(
            description=_(
                "Only what you asked Gloxi to remember. It is sealed on this computer, "
                "and you can forget any of it."
            )
        )
        self.erase_all = Gtk.Button(label=_("Erase everything"), valign=Gtk.Align.CENTER)
        self.erase_all.add_css_class("destructive-action")
        self.erase_all.connect("clicked", self._confirm_erase)
        self.group.set_header_suffix(self.erase_all)
        page.add(self.group)
        self.dialog.add(page)
        self._rows: list = []
        self.refresh()

    @staticmethod
    def _enabled() -> bool:
        try:
            return config.load_settings().memory_enabled
        except config.ConfigError:
            return False

    def _on_switch(self, *_args) -> None:
        try:
            config_edit.set_flag("memory", "enabled", self.switch.get_active())
        except config.ConfigError as exc:
            # Put the switch back and say why, rather than show a state that is not saved.
            self.switch.handler_block(self._switch_handler)
            self.switch.set_active(not self.switch.get_active())
            self.switch.handler_unblock(self._switch_handler)
            self.dialog.add_toast(Adw.Toast(title=str(exc)))

    def _on_import(self, *_args) -> None:
        from gloxi.gui.memory_import_dialog import MemoryImportDialog

        MemoryImportDialog(self.dialog, self.store, self.refresh).present()

    def present(self) -> None:
        self.dialog.present(self.parent)

    def refresh(self) -> None:
        for row in self._rows:
            self.group.remove(row)
        self._rows = []
        try:
            facts = self.store.facts()
            problem = ""
        except memory_store.MemoryFileError as exc:
            facts = []
            problem = self.store._file_outcome(exc).message
        except OSError:
            facts = []
            problem = memory_store.IO_ERROR
        if problem:
            # The message is English; it is shown as it is until it is translated.
            self._add_row(Adw.ActionRow(title=problem))
        elif not facts:
            self._add_row(Adw.ActionRow(title=_("Gloxi remembers nothing about you yet.")))
        for number, fact in enumerate(facts, start=1):
            # The words are the person's or an imported file's, not markup.
            row = Adw.ActionRow(use_markup=False, title_lines=0)
            row.set_title(fact)
            forget = Gtk.Button(
                icon_name="user-trash-symbolic",
                tooltip_text=_("Forget this"),
                valign=Gtk.Align.CENTER,
            )
            forget.add_css_class("flat")
            forget.update_property([Gtk.AccessibleProperty.LABEL], [_("Forget this")])
            forget.connect("clicked", lambda _b, n=number: self._forget(n))
            row.add_suffix(forget)
            self._add_row(row)
        self.erase_all.set_sensitive(bool(facts) or bool(problem))

    def _add_row(self, row) -> None:
        self.group.add(row)
        self._rows.append(row)

    def _forget(self, number: int) -> None:
        self.store.forget(str(number))
        self.refresh()

    def _confirm_erase(self, *_args) -> None:
        alert = Adw.AlertDialog(
            heading=_("Erase everything Gloxi remembers?"),
            body=_("This cannot be undone."),
        )
        alert.add_response("cancel", _("Cancel"))
        alert.add_response("erase", _("Erase everything"))
        alert.set_response_appearance("erase", Adw.ResponseAppearance.DESTRUCTIVE)
        alert.set_default_response("cancel")
        alert.set_close_response("cancel")

        def respond(_alert, response: str) -> None:
            if response == "erase":
                self.store.clear()
                self.refresh()

        alert.connect("response", respond)
        alert.present(self.dialog)
