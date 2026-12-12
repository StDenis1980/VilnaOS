# SPDX-License-Identifier: GPL-3.0-or-later
"""The first installer screen (GTK 4 + libadwaita), design 10.12.

    vilna-installer [--window] [--plan PATH] [--demo empty|windows]

Step 0 of image/docs/installer.md: no model yet. The person picks the
language (its own name, no flags), can turn on the screen reader, and goes
on with Gloxi or without the assistant. The screen writes the start of the
plan (``start.write_plan``). With Gloxi, the conversation window
(``chat.ChatWindow``, steps 1–13) follows in the same program; without the
assistant, the classic wizard (``wizard_window.WizardWindow``) does, with
the same plan and no model.

Exit status: 0 when the plan goes to the Sandro confirmation screen, 1 when
the window was closed before.

Under the greeting: the Blavet mark and the release name, on the Blavet
wallpaper (light by default, dark when the system is dark).
"""

from __future__ import annotations

import argparse
import faulthandler
import importlib
import json
import os
import signal
import sys
import threading
from collections.abc import Callable
from importlib import resources
from pathlib import Path
from typing import Any

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Adw, Gdk, GdkPixbuf, Gio, GLib, Gtk  # noqa: E402

from vilna_installer import start, style  # noqa: E402

APP_ID = "io.github.stdenis1980.VilnaInstaller"
BACKGROUNDS = Path(os.environ.get("VILNA_BACKGROUNDS", "/usr/share/backgrounds/vilna"))
A11Y_SCHEMA = "org.gnome.desktop.a11y.applications"

# The code of the next screens. On the live image it is read from the USB
# stick, and once the model loads every read waits behind it: importing the
# chat took 47 s after «Next with Gloxi» (VM test of Build6.2, 2026-11-12).
# So the first screen reads it while the person picks a language, and only
# then wakes the model.
# The model wakes this long after the code is read even if the window never
# gets the keyboard (no keyboard, another window has it).
SHOWN_TIMEOUT_S = 30

PRELOAD = (
    "vilna_installer.chat",
    "vilna_installer.conversation",
    "vilna_installer.wizard",
    "vilna_installer.wizard_window",
)


def preload(
    modules: tuple[str, ...] = PRELOAD, load: Callable[[str], object] = importlib.import_module
) -> None:
    """Import the next screens' code; a failure is only logged (the screen imports it again)."""
    for name in modules:
        try:
            load(name)
        except Exception as e:  # noqa: BLE001 - the real import later reports it
            print(f"vilna-installer: cannot preload {name}: {e}", file=sys.stderr)


CSS = """
.vilna-veil { background-image: radial-gradient(ellipse 55% 62% at 50% 52%,
    alpha(@window_bg_color, 0.94), alpha(@window_bg_color, 0.86) 60%,
    alpha(@window_bg_color, 0.30)); }
.vilna-welcome { font-size: 30pt; font-weight: 800; letter-spacing: -0.5px; }
.vilna-lead { font-size: 12.5pt; }
.vilna-chip { padding: 4px 14px 4px 4px; border-radius: 999px; font-weight: 700;
    background-color: alpha(@view_fg_color, 0.08); }
.vilna-lang { min-width: 132px; min-height: 40px; border-radius: 12px; font-weight: 700;
    background-color: alpha(@window_bg_color, 0.62);
    border: 1px solid alpha(@view_fg_color, 0.14); }
.vilna-glass { background-color: alpha(@window_bg_color, 0.72);
    border: 1px solid alpha(@view_fg_color, 0.14); font-weight: 700; padding: 10px 18px; }
/* The theme button sits over the ornament: opaque, so its beads do not show through. */
.vilna-theme.vilna-glass { background-color: @window_bg_color; padding: 10px; }
.vilna-lang:checked { background-color: @accent_bg_color; color: @accent_fg_color;
    border-color: transparent; }
.vilna-other { font-weight: 700; border-radius: 12px; padding: 6px 16px;
    background-color: alpha(@window_bg_color, 0.62); }
.vilna-other.chosen { background-color: @accent_bg_color; color: @accent_fg_color; }
.vilna-note { font-size: 10.5pt; }
"""


def _wallpaper(path: Path) -> Gdk.Texture | None:
    """The Blavet wallpaper without its bottom-left corner (start.wallpaper_crop).

    The corner holds the Vilna mark: cut by the screen edge on 16:10 screens
    and under «Screen reader» on any screen (VM test of 2026-11-09), while
    the screen shows the Blavet mark itself.
    """
    try:
        full = GdkPixbuf.Pixbuf.new_from_file(str(path))
    except GLib.Error:
        return None
    x, y, width, height = start.wallpaper_crop(full.get_width(), full.get_height())
    return Gdk.Texture.new_for_pixbuf(full.new_subpixbuf(x, y, width, height))


def language_names() -> tuple[object, object]:
    """(own name, name in the screen's language) of a locale, as GNOME Settings
    and gnome-initial-setup show them (iso-codes); without GnomeDesktop, None."""
    try:
        gi.require_version("GnomeDesktop", "4.0")
        from gi.repository import GnomeDesktop
    except (ImportError, ValueError):
        return (lambda _loc: None), (lambda _loc, _ui: None)

    def lookup(loc: str, ui: str) -> str | None:
        # LANGUAGE outranks the locale GnomeDesktop switches to for the
        # translation (glibc gettext), so every name would come out in it.
        saved = os.environ.pop("LANGUAGE", None)
        try:
            return GnomeDesktop.get_language_from_locale(loc, ui)
        finally:
            if saved is not None:
                os.environ["LANGUAGE"] = saved

    def own(loc: str) -> str | None:
        return lookup(loc, loc)

    return own, lookup


def _data(name: str) -> str:
    return str(resources.files("vilna_installer.data") / name)


class Welcome(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application, plan_path: Path, language: str) -> None:
        super().__init__(application=app)
        self.plan_path = plan_path
        self.texts = start.Texts(language)
        start.gtk_language(language)
        self.locale: str | None = None  # set only by «Other languages»
        self.own_name, self.translated_name = language_names()
        self.others: list[tuple[str, str]] | None = None
        self.set_default_size(1280, 800)
        overlay = Gtk.Overlay()
        # The wallpaper and the release sign follow the theme (_show_theme).
        self.backdrop = Gtk.Picture(hexpand=True, vexpand=True)
        self.backdrop.set_content_fit(Gtk.ContentFit.COVER)
        overlay.set_child(self.backdrop)
        veil = Gtk.Box(hexpand=True, vexpand=True)
        veil.add_css_class("vilna-veil")
        overlay.add_overlay(veil)

        center = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=16,
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
        )
        # Blavet on a branch with cornflowers, above the title (wave 4);
        # the picture is 960 x 640, twice the size it is shown at.
        self.mark = mark = Gtk.DrawingArea(
            content_width=480,
            content_height=320,
            halign=Gtk.Align.CENTER,
            accessible_role=Gtk.AccessibleRole.PRESENTATION,
        )
        self.mark_pixbuf: GdkPixbuf.Pixbuf | None = None
        mark.set_draw_func(self._draw_mark)
        center.append(mark)
        self.title = Gtk.Label()
        self.title.add_css_class("vilna-welcome")
        center.append(self.title)

        chip = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER)
        chip.add_css_class("vilna-chip")
        self.small_mark = small = Gtk.Image()
        small.set_pixel_size(26)
        chip.append(small)
        self.chip = Gtk.Label()
        chip.append(self.chip)
        center.append(chip)

        self.lead = Gtk.Label(wrap=True, max_width_chars=48, justify=Gtk.Justification.CENTER)
        self.lead.add_css_class("vilna-lead")
        center.append(self.lead)

        grid = Gtk.Grid(column_spacing=8, row_spacing=8, halign=Gtk.Align.CENTER, margin_top=8)
        first = None
        self.buttons: dict[str, Gtk.ToggleButton] = {}
        for i, lang in enumerate(start.LANGUAGES):
            b = Gtk.ToggleButton(label=lang.name, active=lang.code == language)
            b.add_css_class("vilna-lang")
            # The name is in its own language; say so to the screen reader.
            b.update_property([Gtk.AccessibleProperty.LABEL], [lang.name])
            if first is None:
                first = b
            else:
                b.set_group(first)
            b.connect("toggled", self._on_language, lang.code)
            grid.attach(b, i % 5, i // 5, 1, 1)
            self.buttons[lang.code] = b
        center.append(grid)

        self.other = Gtk.Button(halign=Gtk.Align.CENTER)
        self.other.add_css_class("flat")
        self.other.add_css_class("vilna-other")
        self.other.connect("clicked", self._on_other)
        center.append(self.other)
        self.note = Gtk.Label(
            label=start.NOT_TRANSLATED,
            wrap=True,
            max_width_chars=60,
            visible=False,
            justify=Gtk.Justification.CENTER,
        )
        self.note.add_css_class("vilna-note")
        self.note.add_css_class("dim-label")
        center.append(self.note)
        overlay.add_overlay(center)

        self.reader = Gtk.ToggleButton(halign=Gtk.Align.START, valign=Gtk.Align.END)
        self.reader.set_margin_start(24)
        self.reader.set_margin_bottom(24)
        self.reader_label = Gtk.Label()
        reader_box = Gtk.Box(spacing=8)
        reader_box.append(Gtk.Image(icon_name="preferences-desktop-accessibility-symbolic"))
        reader_box.append(self.reader_label)
        self.reader.set_child(reader_box)
        self.reader.add_css_class("pill")
        self.reader.add_css_class("vilna-glass")
        self.reader.connect("toggled", self._on_reader)
        overlay.add_overlay(self.reader)

        # Light or dark theme, on every screen of the installer (style.py).
        self.theme = style.theme_button(lambda text: self.texts(text))
        self.theme.set_halign(Gtk.Align.END)
        self.theme.set_valign(Gtk.Align.START)
        self.theme.set_margin_top(24)
        self.theme.set_margin_end(24)
        self.theme.add_css_class("circular")
        self.theme.add_css_class("vilna-glass")
        overlay.add_overlay(self.theme)
        manager = Adw.StyleManager.get_default()
        handler = manager.connect("notify::dark", lambda *_a: self._show_theme())
        self.connect("destroy", lambda *_a: manager.disconnect(handler))
        self._show_theme()

        go = Gtk.Box(spacing=10, halign=Gtk.Align.END, valign=Gtk.Align.END)
        go.set_margin_end(24)
        go.set_margin_bottom(24)
        self.without = Gtk.Button()
        self.without.add_css_class("pill")
        self.without.add_css_class("vilna-glass")
        self.without.connect("clicked", lambda _b: self._finish(assistant=False))
        self.with_gloxi = Gtk.Button()
        self.with_gloxi.add_css_class("pill")
        self.with_gloxi.add_css_class("vilna-go")
        self.with_gloxi.connect("clicked", lambda _b: self._finish(assistant=True))
        go.append(self.without)
        go.append(self.with_gloxi)
        overlay.add_overlay(go)

        self.set_content(overlay)
        self.set_default_widget(self.with_gloxi)
        self._relabel()
        self.buttons[language].grab_focus()
        # Read every language of the system once the screen is up, so that
        # «Other languages…» opens at once (it took 1-2 s in the VM).
        GLib.timeout_add(500, self._load_others)
        self.leaving = False  # set when the person has said «Quit»
        self.connect("close-request", self._on_close_request)
        self.connect("map", self._on_map)

    preloaded: threading.Event | None = None
    woken = False

    def _on_map(self, _window: Gtk.Window) -> None:
        if self.preloaded is None:
            self.preloaded = threading.Event()
            threading.Thread(target=self._preload_then_wake, daemon=True).start()

    def _preload_then_wake(self, load: Callable[[], None] = preload) -> None:
        # Off the main thread: the screen answers while the code is read.
        try:
            load()
        finally:
            start.log("next screens loaded")
            if self.preloaded is not None:
                self.preloaded.set()
            GLib.idle_add(self._wake_when_shown)

    def _wake_when_shown(self) -> bool:
        # GTK maps the window before GNOME Shell draws it. On the live image
        # the shell showed it only 11 s after its first frame, and the model
        # woken meanwhile (at map) kept it off the screen (VM test of
        # Build6.4, 2026-11-12). The shell gives the window the keyboard
        # when it shows it; without a keyboard the model wakes anyway.
        if self.is_active():
            self._wake_soon()
        else:
            self.connect("notify::is-active", self._on_active)
            GLib.timeout_add_seconds(SHOWN_TIMEOUT_S, self._wake_soon)
        return GLib.SOURCE_REMOVE

    def _on_active(self, _window: Gtk.Window, _param: object) -> None:
        if self.is_active():
            self._wake_soon()

    def _wake_soon(self) -> bool:
        if not self.woken:
            self.woken = True
            start.log("first screen shown")
            GLib.timeout_add_seconds(start.MODEL_WAKE_DELAY_S, self._wake_model)
        return GLib.SOURCE_REMOVE

    def _when_loaded(self, then: Callable[[], None]) -> None:
        """Run ``then`` on the main thread once the next screens are read."""
        ready = self.preloaded
        if ready is None or ready.is_set():
            then()
            return

        def go() -> bool:
            then()
            return GLib.SOURCE_REMOVE

        def wait() -> None:
            ready.wait()
            GLib.idle_add(go)

        threading.Thread(target=wait, daemon=True).start()

    def _wake_model(self) -> bool:
        start.wake_model()
        return GLib.SOURCE_REMOVE

    def _load_others(self) -> bool:
        if self.others is None:
            self.others = start.other_languages(start.system_locales(), self.own_name)
        return GLib.SOURCE_REMOVE

    @property
    def language(self) -> str:
        return self.texts.code

    def _on_language(self, button: Gtk.ToggleButton, code: str) -> None:
        if button.get_active():
            self.locale = None
            self.texts = start.Texts(code)
            start.gtk_language(code)
            self._relabel()

    def _ui_locale(self) -> str:
        if self.locale is not None:
            return self.locale
        return next(lang.locale for lang in start.LANGUAGES if lang.code == self.language)

    def _on_other(self, _button: Gtk.Button) -> None:
        if self.others is None:
            self.others = start.other_languages(start.system_locales(), self.own_name)
        _ = self.texts
        dialog = Adw.Dialog(title=_(start.OTHER), content_width=460, content_height=560)
        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        for side in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{side}")(12)
        search = Gtk.SearchEntry(placeholder_text=_(start.SEARCH))
        search.update_property([Gtk.AccessibleProperty.LABEL], [_(start.SEARCH)])
        box.append(search)
        rows = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        rows.add_css_class("boxed-list")
        ui = self._ui_locale()
        for loc, name in self.others:
            row = Adw.ActionRow(title=name, activatable=True)
            local = self.translated_name(loc, ui) or ""
            if local and local != name:
                row.set_subtitle(local)
            row.locale, row.search = loc, f"{name} {local} {loc}".casefold()
            if loc == self.locale:
                row.add_suffix(Gtk.Image(icon_name="object-select-symbolic"))
            rows.append(row)
        rows.set_filter_func(lambda row: search.get_text().casefold() in row.search)
        search.connect("search-changed", lambda _s: rows.invalidate_filter())
        # The dialog opens where the person just clicked «Other languages…»:
        # a double click, or a second click a moment later, landed on a row
        # and chose a language by accident (VM tests of 2026-11-09). Rows
        # answer only start.PICK_GUARD_MS after the dialog is on screen
        # ("map"), not after it was built: building can take a second or two.
        shown: list[int] = []
        dialog.connect("map", lambda _d: shown.append(GLib.get_monotonic_time()))

        def on_row(_list: Gtk.ListBox, row: Gtk.ListBoxRow) -> None:
            if shown and start.pick_allowed(shown[0], GLib.get_monotonic_time()):
                self._pick_other(dialog, row.locale)

        rows.connect("row-activated", on_row)
        # Esc in the search field closes the dialog, as anywhere else.
        search.connect("stop-search", lambda _s: dialog.close())
        scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroll.set_child(rows)
        box.append(scroll)
        view.set_content(box)
        dialog.set_child(view)
        dialog.set_focus(search)
        dialog.present(self)

    def _pick_other(self, dialog: Adw.Dialog, loc: str) -> None:
        dialog.close()
        code = start.language_of(loc)
        for button in self.buttons.values():
            button.set_active(False)
        self.locale = loc
        self.texts = start.Texts(code)
        start.gtk_language(loc)  # GTK has words in more languages than ours
        self._relabel()

    def _on_close_request(self, *_args: Any) -> bool:
        """Alt+F4 and the close button ask first; the program closes the window with destroy()."""
        if self.leaving or not hasattr(Adw, "AlertDialog"):
            return False
        _ = self.texts
        dialog = Adw.AlertDialog(heading=_(start.QUIT_TITLE), body=_(start.QUIT_BODY))
        dialog.add_response("stay", _(start.QUIT_STAY))
        dialog.add_response("quit", _(start.QUIT_QUIT))
        dialog.set_default_response("stay")
        dialog.set_close_response("stay")
        dialog.connect("response", self._on_quit_answer)
        dialog.present(self)
        return True

    def _on_quit_answer(self, _dialog: Adw.AlertDialog, response: str) -> None:
        if response == "quit":
            self.leaving = True
            self.close()

    def _draw_mark(self, _area: Gtk.DrawingArea, cr, width: int, height: int) -> None:
        pixbuf = self.mark_pixbuf
        if pixbuf is None:
            return
        scale = min(width / pixbuf.get_width(), height / pixbuf.get_height())
        left = (width - pixbuf.get_width() * scale) / 2
        top = (height - pixbuf.get_height() * scale) / 2
        cr.translate(left, top)
        cr.scale(scale, scale)
        Gdk.cairo_set_source_pixbuf(cr, pixbuf, 0, 0)
        cr.paint()

    def _show_theme(self) -> None:
        variant = "dark" if Adw.StyleManager.get_default().get_dark() else "light"
        self.backdrop.set_paintable(_wallpaper(BACKGROUNDS / f"vilna-blavet-{variant}.jpg"))
        try:
            self.mark_pixbuf = GdkPixbuf.Pixbuf.new_from_file(
                _data(f"welcome/blavet-welcome-{variant}.png")
            )
        except GLib.Error:
            self.mark_pixbuf = None
        self.mark.queue_draw()
        self.small_mark.set_from_file(_data(f"blavet-mark-{variant}.svg"))

    def _relabel(self) -> None:
        _ = self.texts
        self.set_title(_(start.TITLE))
        self.title.set_label(_(start.WELCOME))
        self.chip.set_label(_(start.RELEASE_CHIP))
        self.lead.set_label(_(start.LEAD))
        self.reader_label.set_label(_(start.SCREEN_READER))
        # A button with an icon and a label inside has no name of its own.
        self.reader.update_property([Gtk.AccessibleProperty.LABEL], [_(start.SCREEN_READER)])
        self.theme.relabel()
        self.without.set_label(_(start.WITHOUT))
        self.with_gloxi.set_label(_(start.WITH_GLOXI))
        if self.locale is None:
            self.other.set_label(_(start.OTHER) + "\u2026")
            self.other.remove_css_class("chosen")
        else:
            name = self.own_name(self.locale) or self.locale
            self.other.set_label(name)
            self.other.update_property([Gtk.AccessibleProperty.LABEL], [name])
            self.other.add_css_class("chosen")
        self.note.set_visible(self.locale is not None and self.language not in start.CODES)

    def _on_reader(self, button: Gtk.ToggleButton) -> None:
        # Orca, as GNOME's own setting does it; without the schema only the plan knows.
        source = Gio.SettingsSchemaSource.get_default()
        if source is not None and source.lookup(A11Y_SCHEMA, True) is not None:
            Gio.Settings.new(A11Y_SCHEMA).set_boolean("screen-reader-enabled", button.get_active())

    def _finish(self, assistant: bool) -> None:
        if not self.get_sensitive():
            return  # already pressed: the screen stays until the chat shows
        self.set_sensitive(False)
        start.log("with Gloxi" if assistant else "without the assistant")
        plan = start.start_plan(
            self.language, self.reader.get_active(), assistant, locale=self.locale
        )
        start.write_plan(plan, self.plan_path)
        print(json.dumps(plan, ensure_ascii=False))
        app = self.get_application()
        if isinstance(app, InstallerApp) and not app.demo:
            follow_keyboard(self.language)
        if isinstance(app, InstallerApp):
            if assistant:
                self._when_loaded(lambda: app.open_chat(self))
            else:
                self._when_loaded(lambda: app.open_wizard(self))


KEYBOARD_SECOND_WRITE_MS = 500


def follow_region(language: str) -> None:
    """The chosen language's country for dates and the weather card of the live session."""
    source = Gio.SettingsSchemaSource.get_default()
    if source is None or source.lookup(start.LOCALE_SCHEMA, True) is None:
        return
    settings = Gio.Settings.new(start.LOCALE_SCHEMA)
    region = start.session_region(settings.get_string("region"), language)
    if region:
        settings.set_string("region", region)
        start.log(f"region: {region}")


def follow_keyboard(language: str) -> None:
    """The chosen language's layout in the live session at once, before the conversation."""
    follow_region(language)
    source = Gio.SettingsSchemaSource.get_default()
    if source is None or source.lookup(start.INPUT_SOURCES_SCHEMA, True) is None:
        return
    settings = Gio.Settings.new(start.INPUT_SOURCES_SCHEMA)
    current = [tuple(s) for s in settings.get_value("sources").unpack()]
    sources = start.session_input_sources(current, language)
    if sources is None:
        return
    # GNOME Shell keeps the layout in use when the list grows, so «us» would
    # stay active: the chosen layout alone first, which the shell switches
    # to, then the whole list a moment later, with it still in front.
    settings.set_value("sources", GLib.Variant("a(ss)", sources[:1]))

    def all_sources() -> bool:
        settings.set_value("sources", GLib.Variant("a(ss)", sources))
        start.log(f"keyboard layouts: {', '.join(name for _kind, name in sources)}")
        return False

    GLib.timeout_add(KEYBOARD_SECOND_WRITE_MS, all_sources)


def _once_mapped(welcome: Gtk.Window):
    """The first screen stays until the chat is on the screen: never a bare desktop."""
    done = False

    def on_map(_win: Gtk.Window) -> None:
        nonlocal done
        if done:
            return
        done = True
        start.log("chat window on the screen")
        welcome.destroy()

    return on_map


class InstallerApp(Adw.Application):
    def __init__(
        self, plan_path: Path, window: bool, language: str, demo: str | None = None
    ) -> None:
        super().__init__(application_id=APP_ID)
        self.plan_path, self.window, self.language = plan_path, window, language
        self.demo = demo
        self.exit_code = 1  # closed before the end
        self.close_tools = lambda: None

    def open_chat(self, welcome: Gtk.Window) -> None:
        """Steps 1–13: the conversation with Gloxi, or a note that it cannot start."""
        from vilna_installer import chat, conversation

        start.log("chat code loaded")

        style.install()
        css = Gtk.CssProvider()
        css.load_from_string(chat.CSS)
        display = Gdk.Display.get_default()
        if display is not None:
            Gtk.StyleContext.add_provider_for_display(
                display, css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )

        def starting() -> conversation.Conversation | None:
            # Runs off the main thread (ChatWindow): the window answers meanwhile.
            try:
                talk, self.close_tools = conversation.start_conversation(
                    self.plan_path, demo=self.demo
                )
            except conversation.ToolsError as e:
                print(f"vilna-installer: {e}", file=sys.stderr)
                return None
            start.log("tools started")
            return talk

        win = chat.ChatWindow(
            self,
            None,
            self.plan_path,
            demo=bool(self.demo),
            starting=starting,
            demo_kind=self.demo,
        )
        if not self.window:
            win.fullscreen()
        win.connect("map", _once_mapped(welcome))
        win.present()
        start.log("chat window presented")

    def open_wizard(self, previous: Gtk.Window, secrets: object | None = None) -> None:
        """The classic wizard: the same steps and plan, no model (installer.md 1.7)."""
        from vilna_installer import wizard, wizard_window

        wizard_window.install_css()
        win = wizard_window.WizardWindow(
            self,
            self.plan_path,
            wizard.machine_for(self.demo),
            secrets=secrets,
            demo=self.demo,
        )
        if not self.window:
            win.fullscreen()
        win.present()
        previous.destroy()
        # Gloxi is not needed any more: its tools stop, the model may keep running.
        self.close_tools()
        self.close_tools = lambda: None

    def do_shutdown(self) -> None:
        self.close_tools()
        Adw.Application.do_shutdown(self)

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        style.install()
        css = Gtk.CssProvider()
        css.load_from_string(CSS)
        display = Gdk.Display.get_default()
        if display is not None:
            Gtk.StyleContext.add_provider_for_display(
                display, css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )

    def do_activate(self) -> None:
        win = self.get_active_window() or Welcome(self, self.plan_path, self.language)
        if not self.window:
            win.fullscreen()
        win.present()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="vilna-installer")
    p.add_argument("--plan", type=Path, default=None, help="where to write the plan")
    p.add_argument("--window", action="store_true", help="a window, not the whole screen")
    p.add_argument("--language", choices=start.CODES, help="start in this language")
    p.add_argument("--demo", choices=("empty", "windows"), help="a synthetic computer")
    args = p.parse_args(sys.argv[1:] if argv is None else argv)
    if hasattr(signal, "SIGUSR1"):
        # kill -USR1 <pid> writes every thread's Python stack to the journal.
        faulthandler.register(signal.SIGUSR1, all_threads=True)
    start.log("started")
    language = args.language or start.default_language()
    app = InstallerApp(args.plan or start.default_plan_path(), args.window, language, args.demo)
    GLib.set_application_name("Vilna")
    app.run([sys.argv[0]])
    return app.exit_code


if __name__ == "__main__":
    sys.exit(main())
