# SPDX-License-Identifier: GPL-3.0-or-later
"""Step 13 on the screen: the engine's progress, then «Restart» (GTK 4 + libadwaita).

After the Sandro screen the conversation and the classic wizard call
``start``: it hands the plan's SHA-256 and the secrets in the ``Vault`` to
the engine (``vilna-installer-engine`` as root, one JSON line on its
standard input) and shows ``progress.json`` while the engine works. The
window has no button that stops the engine: half a layout is worse than
waiting a few minutes more.
"""

from __future__ import annotations

import contextlib
import os
import sys
from collections.abc import Callable
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from vilna_installer import a11y, confirm, release, style  # noqa: E402
from vilna_installer import engine as eng  # noqa: E402
from vilna_installer import start as start_screen  # noqa: E402
from vilna_installer.branch import Branch  # noqa: E402
from vilna_installer.vault import Vault  # noqa: E402

POLL_MS = 500

CSS = """
.vilna-done-veil { background-image: radial-gradient(ellipse 55% 62% at 50% 52%,
    alpha(@window_bg_color, 0.94), alpha(@window_bg_color, 0.86) 60%,
    alpha(@window_bg_color, 0.30)); }
.vilna-done-title { font-size: 30pt; font-weight: 800; letter-spacing: -0.5px; }
.vilna-done-chip { padding: 4px 14px 4px 10px; border-radius: 999px; font-weight: 700;
    background-color: alpha(@view_fg_color, 0.08); }
.vilna-done-chip.ok { background-color: alpha(@success_bg_color, 0.18);
    color: @success_color; }
.vilna-done-lead { font-size: 12.5pt; }
.vilna-done-button { min-width: 160px; padding: 10px 24px; font-weight: 700; }
"""
_css_loaded = False


def _load_css() -> None:
    global _css_loaded
    display = Gdk.Display.get_default()
    if _css_loaded or display is None:
        return
    provider = Gtk.CssProvider()
    provider.load_from_string(CSS)
    Gtk.StyleContext.add_provider_for_display(
        display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )
    _css_loaded = True


class InstallWindow(Adw.ApplicationWindow):
    def __init__(
        self,
        app: Adw.Application,
        plan_path: Path,
        *,
        texts: Callable[[str], str],
        on_end: Callable[[bool], None] = lambda _ok: None,
    ) -> None:
        super().__init__(application=app)
        self._ = _ = texts
        self.progress_path = plan_path.with_name("progress.json")
        self.on_end = on_end
        self.ended = False
        self.said: str | None = None  # the step last said to the screen reader
        _load_css()
        self.set_title(_(eng.TITLE))
        self.set_default_size(720, 560)
        self.connect("close-request", lambda *_a: not self.ended)

        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        for side in ("top", "bottom", "start", "end"):
            getattr(page, f"set_margin_{side}")(32)
        self.title = Gtk.Label(label=_(eng.TITLE), xalign=0, wrap=True)
        self.title.add_css_class("title-1")
        page.append(self.title)
        self.lead = Gtk.Label(label=_(eng.LEAD), xalign=0, wrap=True)
        page.append(self.lead)
        # Decorative: the branch grows with the percent; at the end the
        # release sign sits on it (branch.py, release.py).
        self.branch = Branch()
        page.append(self.branch)
        self.bar = Gtk.ProgressBar(show_text=True)
        self.bar.update_property([Gtk.AccessibleProperty.LABEL], [_(eng.TITLE)])
        page.append(self.bar)

        self.rows: dict[str, Gtk.Label] = {}
        self.steps = steps = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        for key in eng.PHASE_KEYS:
            label = Gtk.Label(xalign=0, wrap=True)
            self.rows[key] = label
            steps.append(label)
        page.append(steps)

        self.error = Gtk.Label(xalign=0, wrap=True, selectable=True, visible=False)
        self.error.add_css_class("monospace")
        page.append(self.error)

        buttons = Gtk.Box(spacing=12, halign=Gtk.Align.END, valign=Gtk.Align.END, vexpand=True)
        self.close_button = Gtk.Button(label=_(eng.CLOSE), visible=False)
        self.close_button.connect("clicked", lambda *_a: self._end(False))
        buttons.append(self.close_button)
        page.append(buttons)
        # «Done» (the designer's screen, wave 4): the Blavet wallpaper under a
        # veil, the whole branch with the kingfisher, two chips, the title and
        # the two buttons, all in the middle. Built now, shown at the end.
        self.backdrop = Gtk.Picture(hexpand=True, vexpand=True, visible=False)
        self.backdrop.set_content_fit(Gtk.ContentFit.COVER)
        self.backdrop.set_accessible_role(Gtk.AccessibleRole.PRESENTATION)
        self.veil = Gtk.Box(hexpand=True, vexpand=True, visible=False)
        self.veil.add_css_class("vilna-done-veil")
        self.page = page
        self.done_box = self._build_done()
        self.restart = self.done_restart  # shown only on the «Done» screen
        # The theme button stays in the corner while the installation runs.
        overlay = Gtk.Overlay(child=self.backdrop)
        overlay.add_overlay(self.veil)
        overlay.add_overlay(page)
        overlay.add_overlay(self.done_box)
        theme = style.theme_button(_)
        theme.set_halign(Gtk.Align.END)
        theme.set_valign(Gtk.Align.START)
        theme.set_margin_top(12)
        theme.set_margin_end(12)
        theme.add_css_class("flat")
        overlay.add_overlay(theme)
        self.set_content(overlay)
        manager = Adw.StyleManager.get_default()
        handler = manager.connect("notify::dark", lambda *_a: self._show_theme())
        self.connect("destroy", lambda *_a: manager.disconnect(handler))
        self.show_state(None)

    def _build_done(self) -> Gtk.Box:
        _ = self._
        box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=14,
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
            visible=False,
        )
        self.done_slot = Gtk.Box(halign=Gtk.Align.CENTER)  # the branch moves in here
        box.append(self.done_slot)
        chips = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER, margin_top=8)
        ok = Gtk.Box(spacing=6)
        ok.add_css_class("vilna-done-chip")
        ok.add_css_class("ok")
        ok.append(Gtk.Image(icon_name="emblem-ok-symbolic", pixel_size=16))
        ok.append(Gtk.Label(label=_(eng.DONE_CHIP)))
        chips.append(ok)
        sign = Gtk.Box(spacing=8)
        sign.add_css_class("vilna-done-chip")
        self.small_mark = Gtk.Image(pixel_size=22)
        sign.append(self.small_mark)
        sign.append(Gtk.Label(label=_(start_screen.RELEASE_CHIP)))
        chips.append(sign)
        box.append(chips)
        self.done_title = Gtk.Label(label=_(eng.DONE), justify=Gtk.Justification.CENTER, wrap=True)
        self.done_title.add_css_class("vilna-done-title")
        box.append(self.done_title)
        self.done_lead = Gtk.Label(
            label=_(eng.DONE_LEAD), wrap=True, max_width_chars=52, justify=Gtk.Justification.CENTER
        )
        self.done_lead.add_css_class("vilna-done-lead")
        box.append(self.done_lead)
        buttons = Gtk.Box(spacing=16, halign=Gtk.Align.CENTER, margin_top=14)
        self.done_close = Gtk.Button(label=_(eng.CLOSE))
        self.done_close.add_css_class("pill")
        self.done_close.add_css_class("vilna-done-button")
        self.done_close.connect("clicked", lambda *_a: self._end(False))
        self.done_restart = Gtk.Button(label=_(eng.RESTART))
        self.done_restart.add_css_class("pill")
        self.done_restart.add_css_class("vilna-go")
        self.done_restart.add_css_class("vilna-done-button")
        self.done_restart.connect("clicked", self._on_restart)
        buttons.append(self.done_close)
        buttons.append(self.done_restart)
        box.append(buttons)
        return box

    def _show_theme(self) -> None:
        """The wallpaper and the release sign of «Done» follow the theme."""
        from vilna_installer import welcome  # late: welcome loads the next screens

        variant = "dark" if Adw.StyleManager.get_default().get_dark() else "light"
        self.backdrop.set_paintable(
            welcome._wallpaper(welcome.BACKGROUNDS / f"vilna-blavet-{variant}.jpg")
        )
        self.small_mark.set_from_file(str(release.mark(variant == "dark")))

    # what the engine wrote

    def show_state(self, data: dict | None) -> str:
        _ = self._
        state = (data or {}).get("state", "running")
        phase = (data or {}).get("phase", "check")
        percent = int((data or {}).get("percent", 0))
        self.bar.set_fraction(max(0, min(100, percent)) / 100)
        self.branch.set_fraction(max(0, min(100, percent)) / 100)
        self.bar.set_text(f"{percent} %")
        reached = False
        for key in eng.PHASE_KEYS:
            text = _(eng.PHASE_TEXT[key])
            if state == "done" or (not reached and key != phase):
                mark = "✓"
            elif key == phase and state == "running":
                mark, reached = "…", True
                if self.said != key:  # each step once, as it begins
                    self.said = key
                    a11y.announce(self.rows[key], text)
            elif key == phase:
                mark, reached = "✗", True
            else:
                mark = "·"
            self.rows[key].set_label(f"{mark}  {text}")
        if state == "done":
            self._finished(_(eng.DONE), _(eng.DONE_LEAD), ok=True)
        elif state == "failed":
            touched = bool((data or {}).get("disk_changed"))
            self._finished(
                _(eng.FAILED), _(eng.FAILED_TOUCHED if touched else eng.FAILED_LEAD), ok=False
            )
            error = eng.printable(str((data or {}).get("error") or ""))
            self.error.set_label(f"{_(eng.WHAT_HAPPENED)}\n{error}")
            self.error.set_visible(True)
        return state

    def _finished(self, title: str, lead: str, *, ok: bool) -> None:
        if self.ended:
            return
        self.ended = True
        self.title.set_label(title)
        self.lead.set_label(lead)
        self.close_button.set_visible(not ok)
        if ok:
            self._show_done()
        (self.done_restart if ok else self.close_button).grab_focus()
        spoken = self.done_lead if ok else self.lead  # the one that is on the screen
        if hasattr(spoken, "announce"):  # GTK 4.14+
            spoken.announce(f"{title}. {lead}", Gtk.AccessibleAnnouncementPriority.HIGH)

    def _show_done(self) -> None:
        """The designer's «Done» screen in place of the progress page."""
        self.branch.finish()
        self.page.remove(self.branch)
        # Big where there is room (the live image runs fullscreen), else as wide as the window.
        width = max(640, min(880, (self.get_width() or 720) - 64))
        self.branch.set_content_width(width)
        self.branch.set_content_height(round(width * 3 / 8))
        self.done_slot.append(self.branch)
        self.page.set_visible(False)
        self.backdrop.set_visible(True)
        self.veil.set_visible(True)
        self.done_box.set_visible(True)
        self._show_theme()

    def poll(self) -> bool:
        state = self.show_state(eng.read_progress(self.progress_path))
        return state == "running"

    def engine_ended(self, ok: bool) -> None:
        """The engine's process is gone: its last word is in progress.json."""
        data = eng.read_progress(self.progress_path)
        if not ok and (data is None or data.get("state") == "running"):
            data = {"state": "failed", "phase": (data or {}).get("phase", "check"),
                    "error": "the engine stopped without a word", "disk_changed": True}  # fmt: skip
        self.show_state(data)

    def _on_restart(self, *_a) -> None:
        try:
            Gio.Subprocess.new(
                ["systemctl", "--no-ask-password", "reboot"], Gio.SubprocessFlags.NONE
            )
        except GLib.Error as e:
            print(f"vilna-installer: restart failed: {e.message}", file=sys.stderr)
        self._end(True)

    def _end(self, ok: bool) -> None:
        self.on_end(ok)
        self.close()


def start(
    parent: Gtk.Window,
    plan_path: Path,
    outcome: confirm.Outcome,
    vault: Vault,
    *,
    texts: Callable[[str], str],
    demo: bool = False,
    on_end: Callable[[bool], None] = lambda _ok: None,
) -> InstallWindow:
    """Start the engine for the confirmed plan and show its progress instead of ``parent``."""
    progress = plan_path.with_name("progress.json")
    progress.unlink(missing_ok=True)
    win = InstallWindow(parent.get_application(), plan_path, texts=texts, on_end=on_end)
    if parent.is_fullscreen():
        win.fullscreen()
    line = eng.request_line(plan_path, outcome.plan_sha256 or "", vault, os.getuid())
    try:
        proc = Gio.Subprocess.new(
            eng.command(demo=demo, progress=progress), Gio.SubprocessFlags.STDIN_PIPE
        )
    except GLib.Error as e:
        print(f"vilna-installer: the engine did not start: {e.message}", file=sys.stderr)
        win.show_state({"state": "failed", "error": e.message, "disk_changed": False})
        win.present()
        parent.set_visible(False)
        return win

    def written(p: Gio.Subprocess, result: Gio.AsyncResult) -> None:
        with contextlib.suppress(GLib.Error):
            p.communicate_utf8_finish(result)
        p.wait_check_async(None, lambda q, r: win.engine_ended(_ok(q, r)))

    def _ok(q: Gio.Subprocess, r: Gio.AsyncResult) -> bool:
        try:
            return q.wait_check_finish(r)
        except GLib.Error:
            return False

    proc.communicate_utf8_async(line + "\n", None, written)
    GLib.timeout_add(POLL_MS, win.poll)
    win.present()
    parent.set_visible(False)
    return win
