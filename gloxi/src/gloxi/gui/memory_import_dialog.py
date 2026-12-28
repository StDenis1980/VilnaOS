# SPDX-License-Identifier: GPL-3.0-or-later
"""The window that brings memory from another assistant (ADR 0040).

The person pastes text or picks a file, sees every entry and ticks the ones to
keep. Nothing is ticked in advance. Reading is ``gloxi.memory_import``, saving
is ``Memory.add_many``: the same code as ``gloxi memory import``.
"""

from __future__ import annotations

from collections.abc import Callable
from gettext import gettext as _
from pathlib import Path

import gi

gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from gloxi import memory as memory_store  # noqa: E402
from gloxi import memory_import  # noqa: E402


class MemoryImportDialog:
    def __init__(
        self,
        parent: Gtk.Widget,
        store: memory_store.Memory,
        saved: Callable[[], None],
    ) -> None:
        self.parent = parent
        self.store = store
        self.saved = saved
        self._checks: list[tuple[Gtk.CheckButton, str]] = []
        self._groups: list = []

        self.dialog = Adw.PreferencesDialog(title=_("Bring memory from another assistant"))
        self.dialog.set_content_height(720)
        page = Adw.PreferencesPage()
        source = Adw.PreferencesGroup(
            description=_(
                "Ask your old assistant to write out what it remembers about you and your "
                "instructions to it, then paste the answer here. Or choose its memory export "
                "file. Everything stays on this computer."
            )
        )
        copy = Gtk.Button(label=_("Copy the request"), valign=Gtk.Align.CENTER)
        copy.connect("clicked", self._copy_request)
        source.set_header_suffix(copy)
        self.text = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, accepts_tab=False)
        for side in ("top", "bottom", "left", "right"):
            getattr(self.text, f"set_{side}_margin")(8)
        self.text.update_property([Gtk.AccessibleProperty.LABEL], [_("Pasted text")])
        scroll = Gtk.ScrolledWindow(min_content_height=120, child=self.text)
        scroll.add_css_class("card")
        source.add(scroll)
        buttons = Gtk.Box(spacing=8, halign=Gtk.Align.END, margin_top=8)
        choose = Gtk.Button(label=_("Choose a file…"))
        choose.connect("clicked", self._choose_file)
        show = Gtk.Button(label=_("Show entries"))
        show.add_css_class("suggested-action")
        show.connect("clicked", self._show_pasted)
        buttons.append(choose)
        buttons.append(show)
        source.add(buttons)
        page.add(source)
        self.page = page
        self.dialog.add(page)

    def present(self) -> None:
        self.dialog.present(self.parent)

    def _toast(self, text: str) -> None:
        # A toast reads its title as markup.
        self.dialog.add_toast(Adw.Toast(title=GLib.markup_escape_text(text)))

    def _copy_request(self, button: Gtk.Button) -> None:
        button.get_clipboard().set(
            _(
                "Write out everything you remember about me and the instructions I gave you. "
                "One short fact per line, as a list, in my words where you can. "
                "Leave out passwords, card numbers and other secrets."
            )
        )
        self._toast(_("Copied."))

    def _known(self) -> list[str]:
        try:
            return self.store.facts()
        except (memory_store.MemoryFileError, OSError):
            return []  # saving will say what is wrong

    def _show_pasted(self, *_args) -> None:
        buffer = self.text.get_buffer()
        text = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False)
        self._show(lambda: memory_import.parse_text(text, self._known()))

    def _choose_file(self, *_args) -> None:
        chooser = Gtk.FileDialog(title=_("Choose a file…"))

        def chosen(dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
            try:
                path = dialog.open_finish(result).get_path()
            except GLib.Error:
                return  # closed without a choice
            self._show(lambda: memory_import.read_file(Path(path or ""), self._known()))

        chooser.open(self.dialog.get_root(), None, chosen)

    def _show(self, read: Callable[[], memory_import.Found]) -> None:
        for group in self._groups:
            self.page.remove(group)
        self._groups = []
        self._checks = []
        try:
            found = read()
        except memory_import.ImportProblem as exc:
            self._toast(
                {
                    "unreadable": _("Gloxi cannot read that file."),
                    "too_big": _("That is too large for a memory export."),
                    "history": _("That is a chat history. It cannot be imported yet."),
                    "empty": _("Gloxi found nothing to remember there."),
                }[exc.code]
            )
            return
        group = Adw.PreferencesGroup(
            title=_("Tick what Gloxi should remember"),
            description=_(
                "Gloxi keeps at most 50 facts. A small model is given only as many as fit."
            ),
        )
        save = Gtk.Button(label=_("Save ticked"), valign=Gtk.Align.CENTER, sensitive=False)
        save.add_css_class("suggested-action")
        save.connect("clicked", self._save)
        group.set_header_suffix(save)
        notes = {
            memory_import.TOO_LONG: _("Too long to remember"),
            memory_import.ALREADY: _("Already remembered"),
            memory_import.SECRET: _("A password or secret: never saved"),
            memory_import.CARD: _("A card number: never saved"),
            memory_import.IBAN: _("An IBAN: never saved"),
            memory_import.ID_NUMBER: _("A passport or ID number: never saved"),
        }

        def update(*_args) -> None:
            save.set_sensitive(any(check.get_active() for check, _text in self._checks))

        for entry in found.entries:
            note = notes.get(entry.problem, "")
            if not note and entry.suspicious:
                note = _("Reads like an order to the assistant: check it")
            row = Adw.ActionRow(use_markup=False, title_lines=0, subtitle_lines=0)
            row.set_title(entry.text or note)
            row.set_subtitle(note if entry.text else "")
            if entry.savable:
                check = Gtk.CheckButton(valign=Gtk.Align.CENTER)
                check.update_property([Gtk.AccessibleProperty.LABEL], [entry.text])
                check.connect("toggled", update)
                row.add_prefix(check)
                row.set_activatable_widget(check)
                self._checks.append((check, entry.text))
            group.add(row)
        self.page.add(group)
        self._groups.append(group)
        if self._checks:
            # The entries are below the fold: focus brings them into view.
            GLib.idle_add(lambda: self._checks and self._checks[0][0].grab_focus() and False)
        if found.cut or found.skipped_files:
            self._toast(_("Not everything in the file could be shown."))

    def _save(self, *_args) -> None:
        picked = [text for check, text in self._checks if check.get_active()]
        outcomes = self.store.add_many(picked)
        self.saved()
        failed = next((o for o in outcomes if not o.ok), None)
        if failed is not None:
            # English, as the other memory messages still are.
            self._toast(failed.message)
            return
        self.dialog.close()
