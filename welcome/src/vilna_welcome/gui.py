# SPDX-License-Identifier: GPL-3.0-or-later
"""The cards' window (GTK 4 + libadwaita).

"Skip" is on every card. Escape and the close button mean the same, and after
any of them the cards no longer open by themselves (state.py).
"""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gtk  # noqa: E402

from vilna_welcome import cards, state  # noqa: E402
from vilna_welcome.i18n import _  # noqa: E402

APP_ID = "io.github.stdenis1980.VilnaWelcome"


def _card(icon: str, heading: str, paragraphs: tuple[str, ...]) -> Gtk.Widget:
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, valign=Gtk.Align.CENTER)
    for side in ("top", "bottom", "start", "end"):
        getattr(box, f"set_margin_{side}")(24)
    image = Gtk.Image(
        icon_name=icon, pixel_size=64, accessible_role=Gtk.AccessibleRole.PRESENTATION
    )
    box.append(image)
    title = Gtk.Label(
        label=_(heading),
        wrap=True,
        justify=Gtk.Justification.CENTER,
        accessible_role=Gtk.AccessibleRole.HEADING,
    )
    title.add_css_class("title-1")
    box.append(title)
    for text in paragraphs:
        box.append(Gtk.Label(label=_(text), wrap=True, justify=Gtk.Justification.CENTER))
    return box


class Window(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application) -> None:
        super().__init__(
            application=app, title=_(cards.TITLE), default_width=560, default_height=520
        )
        self.number = 0
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.NONE, vexpand=True)
        for index, (icon, heading, paragraphs) in enumerate(cards.CARDS):
            self.stack.add_named(_card(icon, heading, paragraphs), str(index))

        self.progress = Gtk.Label()
        self.progress.add_css_class("dim-label")
        self.skip = Gtk.Button(label=_(cards.SKIP))
        self.skip.connect("clicked", lambda _b: self.close())
        self.back = Gtk.Button(label=_(cards.BACK))
        self.back.connect("clicked", lambda _b: self.show_card(self.number - 1))
        self.next = Gtk.Button()
        self.next.add_css_class("suggested-action")
        self.next.connect("clicked", self._forward)

        bar = Gtk.ActionBar()
        bar.pack_start(self.skip)
        bar.set_center_widget(self.progress)
        bar.pack_end(self.next)
        bar.pack_end(self.back)

        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        view.set_content(Gtk.ScrolledWindow(child=self.stack, vexpand=True))
        view.add_bottom_bar(bar)
        self.set_content(view)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._key)
        self.add_controller(keys)
        self.connect("close-request", self._closing)
        self.show_card(0)
        self.next.grab_focus()

    def show_card(self, number: int) -> None:
        self.number = max(0, min(number, len(cards.CARDS) - 1))
        self.stack.set_visible_child_name(str(self.number))
        total = len(cards.CARDS)
        self.progress.set_label(_(cards.PROGRESS).format(number=self.number + 1, total=total))
        self.back.set_visible(self.number > 0)
        last = self.number == total - 1
        self.next.set_label(_(cards.START if last else cards.NEXT))
        # The focus stays on the button, so a screen reader is told the new card.
        if hasattr(self, "announce") and self.get_mapped():
            _icon, heading, paragraphs = cards.CARDS[self.number]
            said = " ".join([self.progress.get_label(), _(heading), *map(_, paragraphs)])
            self.announce(said, Gtk.AccessibleAnnouncementPriority.MEDIUM)

    def _forward(self, _button: Gtk.Button) -> None:
        if self.number == len(cards.CARDS) - 1:
            self.close()
            return
        self.show_card(self.number + 1)
        self.next.grab_focus()

    def _key(self, _controller, keyval: int, _code: int, _state) -> bool:
        if keyval == Gdk.KEY_Escape:
            self.close()
            return True
        return False

    def _closing(self, _window: Gtk.Window) -> bool:
        state.seen()
        return False


def run() -> int:
    app = Adw.Application(application_id=APP_ID)

    def activate(app: Adw.Application) -> None:
        (app.get_active_window() or Window(app)).present()

    app.connect("activate", activate)
    return app.run([])
