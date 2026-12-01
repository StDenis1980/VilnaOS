# SPDX-License-Identifier: GPL-3.0-or-later
"""The window a double click on a .deb file opens (GTK 4 + libadwaita).

Four pages: what the package is and what installing it means; the work,
with the output of apt under "Details"; the result; or what went wrong. The
security layer's rules for asking hold here too (docs/adr/0029, 0034):

- "Install" and "Remove" count only a real press, from the keyboard or the
  pointer (``real_input``): another program of the person cannot press them
  over the accessibility bus;
- Enter presses the safe button ("Cancel"), never "Install";
- when the store has the program as a Flatpak, that comes first.

The logic is in :mod:`vilna_deb.service` and :mod:`vilna_deb.facts`, which
have the tests; this file only lays out what they say.
"""

from __future__ import annotations

import contextlib
import os
import threading
from collections.abc import Callable

from vilna_deb import facts, real_input
from vilna_deb.i18n import _
from vilna_deb.service import DebApps, Installed, OpError, Prepared

APP_ID = "io.github.stdenis1980.DebApps"
ICONS = {"block": "dialog-error-symbolic", "warn": "dialog-warning-symbolic"}
ICON_NOTE = "dialog-information-symbolic"
NOT_REAL = (
    "Press the button yourself, with the keyboard or the mouse: Vilna does not take presses "
    "from other programs."
)


def _style() -> None:
    # Vilna's colours and components, shared with the security layer's
    # windows; without them the window is plain libadwaita.
    with contextlib.suppress(Exception):
        from herkos import style  # type: ignore[import-not-found]

        style.install()


class Flow:
    """One window; ``start`` fills it."""

    def __init__(self, title: str) -> None:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        from gi.repository import Adw, Gio, GLib, Gtk, Pango

        self.Adw, self.Gio, self.GLib, self.Gtk, self.Pango = Adw, Gio, GLib, Gtk, Pango
        self.title = title
        self.apps = DebApps()
        self.code = 1
        self.busy = False
        self.app = Adw.Application(application_id=APP_ID, flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.connect("activate", self._activate)
        self.win = None
        self.gate = real_input.RealInput()
        self.log = None
        self.live = None

    # --- building blocks ------------------------------------------------------

    def text(self, value: str, *classes: str, selectable: bool = False):
        label = self.Gtk.Label(label=value, xalign=0, wrap=True, selectable=selectable)
        label.set_wrap_mode(self.Pango.WrapMode.WORD_CHAR)
        label.set_max_width_chars(64)
        for c in classes:
            label.add_css_class(c)
        return label

    def page(self):
        box = self.Gtk.Box(orientation=self.Gtk.Orientation.VERTICAL, spacing=12)
        for side in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{side}")(20)
        return box

    def buttons(self, *items):
        row = self.Gtk.Box(spacing=8, halign=self.Gtk.Align.END)
        for b in items:
            row.append(b)
        return row

    def guarded(self, label: str, action: Callable[[], None], not_real):
        button = self.Gtk.Button(label=label)
        real_input.guard(button, self.gate)

        def clicked(b) -> None:
            if self.gate.allows(b):
                action()
            else:
                not_real.set_visible(True)
                self.announce(not_real.get_label(), not_real)

        button.connect("clicked", clicked)
        return button

    def announce(self, words: str, target=None) -> None:
        """A screen reader hears the change of page, not only the new focus.

        Said by a label of the page once the window shows it (GTK 4.14+):
        announcing through a window that is not on the screen yet crashed
        GTK 4.14 (broadway check, 2026-11-30).
        """
        label = target if target is not None else self.live

        def say() -> bool:
            if label is not None and label.get_mapped() and hasattr(label, "announce"):
                label.announce(words, self.Gtk.AccessibleAnnouncementPriority.MEDIUM)
            return False

        self.GLib.idle_add(say)

    def show(self, content, focus, words: str) -> None:
        # The first label of the page says the announcements.
        child = content.get_first_child()
        while child is not None and not isinstance(child, self.Gtk.Label):
            inner = child.get_first_child()
            child = inner if inner is not None else child.get_next_sibling()
        self.live = child
        scroller = self.Gtk.ScrolledWindow(propagate_natural_height=True)
        scroller.set_max_content_height(640)
        scroller.set_child(content)
        # A window that is on the screen keeps its height: the next page asks
        # for its own as a minimum, up to 640 px, and scrolls past that.
        natural = content.measure(self.Gtk.Orientation.VERTICAL, 560)[1]
        scroller.set_min_content_height(min(natural, 640))
        self.win.set_content(scroller)
        if focus is not None:
            self.win.set_default_widget(focus)
            focus.grab_focus()
        self.announce(words)

    def worker(self, job: Callable[[], object], done: Callable[[object], None]) -> None:
        """Runs ``job`` away from the window; ``done`` gets its result or error."""

        def run() -> None:
            try:
                result: object = job()
            except OpError as e:
                result = e
            except Exception as e:  # noqa: BLE001 - shown to the person, never a crash
                result = OpError("Something went wrong.", repr(e))
            self.GLib.idle_add(lambda: done(result) or False)

        self.busy = True
        threading.Thread(target=run, daemon=True).start()

    def progress(self, step, line) -> None:
        def show() -> bool:
            if step is not None:
                self.step_label.set_label(facts.tr(*step))
                self.announce(self.step_label.get_label(), self.step_label)
            if line is not None and self.log is not None:
                buf = self.log.get_buffer()
                buf.insert(buf.get_end_iter(), line + "\n")
                if buf.get_line_count() > 4000:
                    start = buf.get_start_iter()
                    buf.delete(start, buf.get_iter_at_line(1000)[1])
            return False

        self.GLib.idle_add(show)

    # --- pages ----------------------------------------------------------------

    def working(self, words: str) -> None:
        box = self.page()
        head = self.Gtk.Box(spacing=12)
        spinner = self.Gtk.Spinner(spinning=True)
        spinner.update_property([self.Gtk.AccessibleProperty.LABEL], [_("Working")])
        head.append(spinner)
        self.step_label = self.text(words, "title-4")
        head.append(self.step_label)
        box.append(head)
        self.log = self.Gtk.TextView(editable=False, monospace=True, cursor_visible=False)
        self.log.update_property([self.Gtk.AccessibleProperty.LABEL], [_("Details")])
        scroll = self.Gtk.ScrolledWindow(min_content_height=200)
        scroll.set_child(self.log)
        expander = self.Gtk.Expander(label=_("Details"))
        expander.set_child(scroll)
        box.append(expander)
        self.show(box, expander, words)

    def failed(self, error: OpError) -> None:
        self.busy = False
        box = self.page()
        words = facts.tr(error.msgid, error.args_)
        row = self.Gtk.Box(spacing=10)
        row.append(self.Gtk.Image.new_from_icon_name("dialog-error-symbolic"))
        row.append(self.text(words, "title-4"))
        box.append(row)
        if error.log:
            view = self.Gtk.TextView(editable=False, monospace=True, cursor_visible=False)
            view.get_buffer().set_text("\n".join(error.log.splitlines()[-200:]))
            view.update_property([self.Gtk.AccessibleProperty.LABEL], [_("Details")])
            scroll = self.Gtk.ScrolledWindow(min_content_height=200)
            scroll.set_child(view)
            expander = self.Gtk.Expander(label=_("Details"))
            expander.set_child(scroll)
            box.append(expander)
        close = self.Gtk.Button(label=_("Close"))
        close.connect("clicked", lambda *_a: self.win.close())
        box.append(self.buttons(close))
        self.code = 1
        self.show(box, close, words)

    def _activate(self, app) -> None:
        _style()
        self.win = self.Adw.Window(
            application=app,
            title=self.title,
            accessible_role=self.Gtk.AccessibleRole.DIALOG,
        )
        self.win.set_default_size(560, -1)
        self.win.connect("close-request", self._close)
        real_input.watch_window(self.win, self.gate)
        self.start()
        self.win.present()

    def _close(self, *_a) -> bool:
        if self.busy:
            # Closing in the middle stops apt; the next run finishes its work
            # (dpkg --configure -a), so nothing is left half installed.
            self.apps.runner.stop()
        return False

    def start(self) -> None:
        raise NotImplementedError

    def run(self) -> int:
        self.app.run([])
        return self.code


class InstallFlow(Flow):
    def __init__(self, path: str) -> None:
        super().__init__(_("Install a program"))
        self.path = path
        self.prepared: Prepared | None = None

    def start(self) -> None:
        self.working(_("Reading the package…"))
        self.worker(lambda: self.apps.prepare(self.path), self.ask)

    def ask(self, result) -> None:
        self.busy = False
        if isinstance(result, OpError):
            self.failed(result)
            return
        p: Prepared = result
        self.prepared = p
        Gtk = self.Gtk
        box = self.page()
        name = p.package.title
        warnings = facts.warnings(p)
        blocked = any(kind == "block" for kind, _line in warnings)
        if blocked:
            words = facts.tr("{name} cannot be installed", {"name": name})
        else:
            words = facts.tr("Install {name}?", {"name": name})
        box.append(self.text(words, "title-2"))
        if p.package.summary:
            box.append(self.text(p.package.summary, selectable=True))

        grid = Gtk.Grid(column_spacing=12, row_spacing=4)
        for row, (label, value) in enumerate(facts.about(p)):
            grid.attach(self.text(label, "dim-label"), 0, row, 1, 1)
            grid.attach(self.text(value, selectable=True), 1, row, 1, 1)
        box.append(grid)

        cancel = Gtk.Button(label=_("Cancel"))
        cancel.connect("clicked", lambda *_a: self.cancel())
        focus = cancel
        store = facts.store_text(p)
        if store:
            block = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            block.add_css_class("vilna-facts")
            block.append(self.text(store, "heading"))
            if p.suggestion and not p.suggestion.installed:
                open_store = Gtk.Button(label=_("Open in the store"), halign=Gtk.Align.START)
                open_store.add_css_class("suggested-action")
                open_store.connect("clicked", lambda *_a: self.open_store())
                block.append(open_store)
                focus = open_store
            box.append(block)

        for kind, line in warnings:
            row = Gtk.Box(spacing=10)
            icon = Gtk.Image.new_from_icon_name(ICONS.get(kind, ICON_NOTE))
            icon.set_valign(Gtk.Align.START)
            icon.set_accessible_role(Gtk.AccessibleRole.PRESENTATION)  # the words say it
            row.append(icon)
            row.append(self.text(line))
            if kind != "note":
                row.add_css_class("vilna-warning")
            box.append(row)

        not_real = self.text(_(NOT_REAL), "dim-label")
        not_real.set_visible(False)
        box.append(not_real)
        if blocked:
            cancel.set_label(_("Close"))
            box.append(self.buttons(cancel))
        else:
            install = self.guarded(_("Install"), self.install, not_real)
            box.append(self.buttons(cancel, install))
        self.show(box, focus, words)

    def cancel(self) -> None:
        if self.prepared is not None:
            self.apps.discard(self.prepared)
        self.win.close()

    def open_store(self) -> None:
        p = self.prepared
        if p is not None and p.suggestion is not None:
            with contextlib.suppress(Exception):
                self.Gio.AppInfo.launch_default_for_uri(p.suggestion.uri, None)
        self.cancel()

    def install(self) -> None:
        p = self.prepared
        if p is None:
            return
        self.working(facts.tr("Installing {name}…", {"name": p.package.title}))
        self.worker(lambda: self.apps.install(p, self.progress), self.finished)

    def finished(self, result) -> None:
        self.busy = False
        if isinstance(result, OpError):
            self.failed(result)
            return
        r: Installed = result
        Gtk = self.Gtk
        box = self.page()
        words = facts.tr("{name} is installed", {"name": r.title})
        row = Gtk.Box(spacing=10)
        row.append(Gtk.Image.new_from_icon_name("emblem-ok-symbolic"))
        row.append(self.text(words, "title-2"))
        box.append(row)
        for line in facts.done_lines(r):
            box.append(self.text(line))
        close = Gtk.Button(label=_("Close"))
        close.connect("clicked", lambda *_a: self.win.close())
        focus = close
        items = [close]
        if r.launchers:
            launch = Gtk.Button(label=facts.tr("Open {name}", {"name": r.title}))
            launch.add_css_class("suggested-action")
            launch.connect("clicked", lambda *_a: self.launch(r.launchers[0]))
            items.append(launch)
            focus = launch
        box.append(self.buttons(*items))
        self.code = 0
        self.show(box, focus, words)

    def launch(self, desktop: str) -> None:
        with contextlib.suppress(Exception):
            info = self.Gio.DesktopAppInfo.new_from_filename(desktop)
            if info is not None:
                info.launch([], None)
        self.win.close()


class RemoveFlow(Flow):
    def __init__(self, name: str) -> None:
        super().__init__(_("Remove a program"))
        self.name = name

    def start(self) -> None:
        Gtk = self.Gtk
        records = self.apps.installed()
        record = records.get(self.name)
        if record is None:
            self.failed(OpError("This program was not installed from a .deb file."))
            return
        title = record.get("title", self.name)
        box = self.page()
        words = facts.tr("Remove {name}?", {"name": title})
        box.append(self.text(words, "title-2"))
        box.append(
            self.text(
                _(
                    "The program and what it installed in the Debian container are removed. "
                    "Your own files in your home folder stay."
                )
            )
        )
        too = None
        if len(records) == 1:
            too = Gtk.CheckButton(
                label=_("Also remove the Debian container: this is the last such program")
            )
            box.append(too)
        not_real = self.text(_(NOT_REAL), "dim-label")
        not_real.set_visible(False)
        box.append(not_real)
        cancel = Gtk.Button(label=_("Cancel"))
        cancel.connect("clicked", lambda *_a: self.win.close())

        def remove() -> None:
            both = bool(too is not None and too.get_active())
            self.working(facts.tr("Removing {name}…", {"name": title}))
            self.worker(lambda: self.apps.remove(self.name, self.progress, both), self.removed)

        button = self.guarded(_("Remove"), remove, not_real)
        button.add_css_class("destructive-action")
        box.append(self.buttons(cancel, button))
        self.show(box, cancel, words)

    def removed(self, result) -> None:
        self.busy = False
        if isinstance(result, OpError):
            self.failed(result)
            return
        box = self.page()
        words = _("The program is removed.")
        box.append(self.text(words, "title-2"))
        close = self.Gtk.Button(label=_("Close"))
        close.connect("clicked", lambda *_a: self.win.close())
        box.append(self.buttons(close))
        self.code = 0
        self.show(box, close, words)


def install(path: str) -> int:
    return InstallFlow(os.path.abspath(path)).run()


def remove(name: str) -> int:
    return RemoveFlow(name).run()
