# SPDX-License-Identifier: GPL-3.0-or-later
"""The "Make a searchable PDF" window: ``vilna-pdf-search-gui FILE...``.

One page: the chosen files, the language of the document, one button.
"""

from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from vilna_pdf_search import core  # noqa: E402
from vilna_pdf_search.i18n import N_, _  # noqa: E402

APP_ID = "io.github.stdenis1980.VilnaPdfSearch"
TITLE = N_("Make a searchable PDF")


def _setting() -> Path:
    config = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(config) / "vilna" / "pdf-search-language"


def last_language() -> str:
    try:
        code = _setting().read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        code = ""
    return code if code in core.DOCUMENT_LANGUAGES else core.default_language()


def remember(code: str) -> None:
    try:
        _setting().parent.mkdir(parents=True, exist_ok=True)
        _setting().write_text(code + "\n", encoding="utf-8")
    except OSError:
        pass


class Window(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application, files: list[Path]) -> None:
        super().__init__(application=app, title=_(TITLE), default_width=480, default_height=420)
        self.job: core.Job | None = None
        self.stopped = False
        self.codes = list(core.DOCUMENT_LANGUAGES)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        for side in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{side}")(24)
        try:
            self.documents = core.documents(files)
            problem = ""
        except core.Failed as failed:
            self.documents, problem = [], failed.message()

        names = "\n".join(path.name for document in self.documents for path in document)
        if names:
            box.append(Gtk.Label(label=names, wrap=True, xalign=0))
        if any(len(document) > 1 for document in self.documents):
            note = _("The pictures become the pages of one PDF, in this order.")
            box.append(Gtk.Label(label=note, wrap=True, xalign=0))

        label = Gtk.Label(label=_("Language of the document"), xalign=0)
        self.language = Gtk.DropDown.new_from_strings(
            [name for name, _data in core.DOCUMENT_LANGUAGES.values()]
        )
        self.language.set_selected(self.codes.index(last_language()))
        label.set_mnemonic_widget(self.language)
        self.button = Gtk.Button(label=_(TITLE), halign=Gtk.Align.END)
        self.button.add_css_class("suggested-action")
        self.button.connect("clicked", self._start)
        self.spinner = Gtk.Spinner(visible=False)
        self.stop = Gtk.Button(label=_("Cancel"), halign=Gtk.Align.END, visible=False)
        self.stop.connect("clicked", self._cancel)
        self.result = Gtk.Label(wrap=True, xalign=0, accessible_role=Gtk.AccessibleRole.ALERT)
        self.results = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        if self.documents:
            for widget in (label, self.language, self.button, self.spinner, self.stop):
                box.append(widget)
        self.result.set_label(problem)
        box.append(self.result)
        box.append(self.results)

        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        view.set_content(Gtk.ScrolledWindow(child=box, vexpand=True))
        self.set_content(view)
        self.connect("close-request", self._closed)
        if self.documents:
            self.set_focus(self.button)

    def _busy(self, busy: bool) -> None:
        self.button.set_visible(not busy)
        self.language.set_sensitive(not busy)
        self.spinner.set_visible(busy)
        self.spinner.set_spinning(busy)
        self.stop.set_visible(busy)

    def _start(self, _button: Gtk.Button) -> None:
        code = self.codes[self.language.get_selected()]
        remember(code)
        while child := self.results.get_first_child():
            self.results.remove(child)
        self.stopped = False
        self._busy(True)
        self.result.set_label(_("Recognising the text. This may take a few minutes."))
        self.stop.grab_focus()

        def work() -> None:
            lines = []
            for files in self.documents:
                if self.stopped:
                    break
                self.job = core.Job(files, code)
                if self.stopped:  # cancelled between two documents
                    break
                try:
                    result = self.job.run()
                except core.Failed as problem:
                    lines.append((None, f"{files[0].name}: {problem.message()}"))
                except Exception:  # never leave the spinner turning
                    lines.append((None, f"{files[0].name}: {_(core.ERRORS['failed'])}"))
                else:
                    if result is not None:
                        lines.append((result, result.warning()))
            GLib.idle_add(self.finished, lines)

        # Not a daemon: after the window is closed it still removes the copies.
        threading.Thread(target=work).start()

    def _cancel(self, _button: Gtk.Button | None) -> None:
        self.stopped = True
        if self.job is not None:
            self.job.cancel()

    def _closed(self, _window) -> bool:
        self._cancel(None)
        return False

    def finished(self, lines: list[tuple[core.Result | None, str]]) -> bool:
        self._busy(False)
        made = sum(result is not None for result, _text in lines)
        if self.stopped:
            summary = _("Cancelled. The originals were not changed.")
        elif made:
            summary = _("Done. The originals were not changed.")
        else:
            summary = ""
        texts = [summary] + [text for result, text in lines if result is None]
        self.result.set_label("\n".join(t for t in texts if t))
        for result, warning in lines:
            if result is None:
                continue
            self.results.append(Gtk.Label(label=result.path.name, wrap=True, xalign=0))
            if warning:
                self.results.append(Gtk.Label(label=warning, wrap=True, xalign=0))
            row = Gtk.Box(spacing=6)
            for title, action in (
                (_("Open"), self._open),
                (_("Show in folder"), self._show),
            ):
                button = Gtk.Button(label=title)
                button.update_property(
                    [Gtk.AccessibleProperty.LABEL], [f"{title}: {result.path.name}"]
                )
                button.connect("clicked", action, result.path)
                row.append(button)
            self.results.append(row)
        return False

    def _open(self, _button: Gtk.Button, path: Path) -> None:
        Gtk.FileLauncher.new(Gio.File.new_for_path(str(path))).launch(self, None, None)

    def _show(self, _button: Gtk.Button, path: Path) -> None:
        launcher = Gtk.FileLauncher.new(Gio.File.new_for_path(str(path)))
        launcher.open_containing_folder(self, None, None)


def main() -> int:
    files = [Path(name).resolve() for name in sys.argv[1:]]
    app = Adw.Application(application_id=APP_ID, flags=Gio.ApplicationFlags.NON_UNIQUE)
    app.connect("activate", lambda app: Window(app, files).present())
    return app.run([sys.argv[0]])
